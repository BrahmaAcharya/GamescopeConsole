"""The phones' uploads (capture-2, services/capture.py): the sessions the capture app put in S3, the operator's
confirm / process now / delete from the Console (capture-4), the edge stage on one recording (capture-6), a look at the
bucket now, and a phones game's footage and copy. A test upload (capture-test/) is shown, never processed as a match."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session, aliased

from .. import models
from ..deps import audit, environment_for, fail_audit, game_by_slug, get_db, require_session
from ..services import capture, capture_download

router = APIRouter(tags=["capture"])


def _views(s: Session, rows) -> list[dict]:
    slugs = dict(s.query(models.Game.id, models.Game.slug).filter(
        models.Game.id.in_([r.game_id for r in rows if r.game_id])).all()) if any(r.game_id for r in rows) else {}
    return [capture.view(r, slugs.get(r.game_id), capture.edge_games(s, r)) for r in rows]


@router.get("/api/capture/sessions")
def sessions(_=Depends(require_session), s: Session = Depends(get_db)):
    C, Src, Edge = models.CaptureSession, aliased(models.Source), aliased(models.Game)
    edge_of = (select(Src.s3_prefix, Edge.slug).join(Edge, Edge.id == Src.game_id)
               .where(Src.kind == "capture", Src.active.is_(True), Edge.role == "edge", Edge.archived.is_(False))
               .subquery())
    got = (s.query(C, models.Game.slug, edge_of.c.s3_prefix, edge_of.c.slug)
           .outerjoin(models.Game, models.Game.id == C.game_id)
           .outerjoin(edge_of, func.substr(edge_of.c.s3_prefix, 1, func.length(C.prefix)) == C.prefix)
           .order_by(C.seen_at.desc(), C.id).all())           # one statement: a row per session and edge game of it
    rows: dict[int, tuple] = {}
    for r, slug, pre, eslug in got:
        edges = rows.setdefault(r.id, (r, slug, {}))[2]
        if pre:
            edges[pre[len(r.prefix):].strip("/")] = eslug
    envs = [{"id": e.id, "name": e.name, "bucket": e.capture_bucket, "queue": e.capture_queue, "test": e.capture_test,
             "auto": e.auto_phones}
            for e in s.query(models.Environment).order_by(models.Environment.id)]
    return {"sessions": [capture.view(*x) for x in rows.values()], "environments": envs,
            "configured": any(e["bucket"] for e in envs)}


@router.get("/api/capture/sessions/{sid}")
def one_session(sid: int, _=Depends(require_session), s: Session = Depends(get_db)):
    row = s.get(models.CaptureSession, sid)
    if row is None:
        raise HTTPException(404, "no such session")
    return _views(s, [row])[0]


class AutoIn(BaseModel):
    on: bool


@router.put("/api/capture/auto")
def auto(body: AutoIn, cs=Depends(require_session), s: Session = Depends(get_db)):
    """phone matches by themselves, on or off (capture-9, services/autopilot.py)"""
    env = environment_for(s, cs.environment_id)
    env.auto_phones = body.on
    audit(s, cs, "capture.auto", entity="environment", entity_id=env.id, details={"on": body.on})
    return {"auto": env.auto_phones}


class ReadyIn(BaseModel):
    how: str = "confirmed"            # confirmed (a probable session) | process_now (any session) | try_out (a test upload)


@router.post("/api/capture/sessions/{sid}/ready")
def ready(sid: int, body: ReadyIn, cs=Depends(require_session), s: Session = Depends(get_db)):
    if body.how not in ("confirmed", "process_now", "try_out"):
        raise HTTPException(400, "how is confirmed, process_now or try_out")
    row = s.get(models.CaptureSession, sid)
    if row is None:
        raise HTTPException(404, "no such session")
    if row.game_id:
        raise HTTPException(409, "this session has its game already")
    if row.test and body.how != "try_out":
        raise HTTPException(409, "a test upload (capture-test/) is only shown; it is never processed")
    if body.how == "try_out" and not row.test:
        raise HTTPException(409, "only a test upload is tried out; use Process now")
    if row.deleted_at is not None:
        raise HTTPException(409, "this session was deleted from the Console: restore it first")
    if body.how == "confirmed" and row.state != "probable":
        raise HTTPException(409, "only a session that is probably complete is confirmed; use Process now")
    env = environment_for(s, row.environment_id)
    try:
        g = capture.mark_ready(s, env, row, body.how, cs.identity.arn)
        s3 = cs.aws(env.region).client("s3", region_name=env.region)
        try:
            if not row.test:
                capture.write_processing(s3, env, row, "waiting", "Uploaded; being copied for analysis")
        except Exception as e:     # noqa: BLE001 -- the game stands; the copy still runs
            row.error = f"processing.json: {e}"[:2000]
    except ValueError as e:
        fail_audit(f"capture.{body.how}", cs, e, entity="capture_session", entity_id=row.id)
        raise HTTPException(400, str(e)) from e
    audit(s, cs, f"capture.{body.how}", entity="capture_session", entity_id=row.id, game_id=g.id,
          details={"session": row.session_id, "prefix": row.prefix, "game": g.slug})
    s.commit()
    capture.start_copy(env.id, g.id, s3)
    return {**_views(s, [row])[0], "game": g.slug}


class EdgeIn(BaseModel):
    camera_id: str
    run: str


@router.post("/api/capture/sessions/{sid}/edge")
def run_edge(sid: int, body: EdgeIn, cs=Depends(require_session), s: Session = Depends(get_db)):
    """The edge stage on one recording (a match or a test upload): its edge game, the record's copy started."""
    row = s.get(models.CaptureSession, sid)
    if row is None:
        raise HTTPException(404, "no such session")
    env = environment_for(s, row.environment_id)
    try:
        g = capture.make_edge_game(s, env, row, body.camera_id, body.run, cs.identity.arn)
    except ValueError as e:
        fail_audit("capture.edge", cs, e, entity="capture_session", entity_id=row.id)
        raise HTTPException(409, str(e)) from e
    audit(s, cs, "capture.edge", entity="capture_session", entity_id=row.id, game_id=g.id,
          details={"session": row.session_id, "prefix": row.prefix, "test": row.test, "camera": g.cameras[0],
                   "run": body.run, "game": g.slug})
    s3 = cs.aws(env.region).client("s3", region_name=env.region)
    s.commit()
    capture.start_copy(env.id, g.id, s3)
    return {**_views(s, [row])[0], "edge_game": g.slug}


@router.post("/api/capture/sessions/{sid}/delete")
def delete(sid: int, cs=Depends(require_session), s: Session = Depends(get_db)):
    """Off the Console's lists; the files in the capture bucket are not touched."""
    row = s.get(models.CaptureSession, sid)
    if row is None:
        raise HTTPException(404, "no such session")
    try:
        capture.delete(row, cs.identity.arn)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e
    audit(s, cs, "capture.delete", entity="capture_session", entity_id=row.id,
          details={"session": row.session_id, "prefix": row.prefix, "test": row.test})
    s.commit()
    return _views(s, [row])[0]


@router.post("/api/capture/sessions/{sid}/restore")
def restore(sid: int, cs=Depends(require_session), s: Session = Depends(get_db)):
    row = s.get(models.CaptureSession, sid)
    if row is None:
        raise HTTPException(404, "no such session")
    capture.restore(row)
    audit(s, cs, "capture.restore", entity="capture_session", entity_id=row.id,
          details={"session": row.session_id, "prefix": row.prefix})
    s.commit()
    return _views(s, [row])[0]


@router.post("/api/capture/sessions/{sid}/download")
def download(sid: int, cs=Depends(require_session), s: Session = Depends(get_db)):
    """Every file of the session into the laptop's phones folder (a match or a test upload alike)."""
    row = s.get(models.CaptureSession, sid)
    if row is None:
        raise HTTPException(404, "no such session")
    env = environment_for(s, row.environment_id)
    try:
        s3 = cs.aws(env.region).client("s3", region_name=env.region)
        d = capture_download.start(s, env, row, s3, cs.identity.arn)
    except ValueError as e:
        fail_audit("capture.download", cs, e, entity="capture_session", entity_id=row.id)
        raise HTTPException(409, str(e)) from e
    audit(s, cs, "capture.download", entity="capture_session", entity_id=row.id,
          details={"session": row.session_id, "prefix": row.prefix, "folder": d["folder"], "files": d["files"],
                   "bytes": d["bytes"]})
    s.commit()
    return _views(s, [row])[0]


@router.post("/api/capture/sessions/{sid}/download/cancel")
def download_cancel(sid: int, cs=Depends(require_session), s: Session = Depends(get_db)):
    row = s.get(models.CaptureSession, sid)
    if row is None:
        raise HTTPException(404, "no such session")
    if not capture_download.cancel(row.id):
        raise HTTPException(409, "no download of this session is running")
    audit(s, cs, "capture.download_cancel", entity="capture_session", entity_id=row.id)
    s.commit()
    return {"cancelling": True}


@router.post("/api/capture/look")
def look(cs=Depends(require_session), s: Session = Depends(get_db)):
    """The queue and a full listing now, for every environment with a capture bucket."""
    out = {}
    for env in s.query(models.Environment).filter(models.Environment.capture_bucket.isnot(None)):
        try:
            out[env.name] = capture.tick(s, env, cs.aws(env.region), force_list=True)
        except Exception as e:     # noqa: BLE001
            fail_audit("capture.look", cs, e)
            raise HTTPException(400, f"could not read the capture bucket of {env.name}: {e}") from e
    if not out:
        raise HTTPException(409, "no environment names a capture bucket -- add it in Settings")
    return out


def _source(s: Session, g) -> models.Source | None:
    return s.query(models.Source).filter_by(game_id=g.id, active=True).order_by(models.Source.id.desc()).first()


def _phones_game(s: Session, slug: str) -> models.Game:
    """a game whose footage is the phones' uploads: the full game, or the edge game of one recording"""
    g = game_by_slug(s, slug)
    if g.role != "phones" and not (g.role == "edge" and (src := _source(s, g)) is not None and src.kind == "capture"):
        raise HTTPException(409, "this game was not made from the phones' uploads")
    return g


@router.get("/api/games/{slug}/capture")
def game_capture(slug: str, _=Depends(require_session), s: Session = Depends(get_db)):
    g = _phones_game(s, slug)
    row = s.query(models.CaptureSession).filter_by(game_id=g.id).one_or_none()
    src = _source(s, g)
    if row is None and src is not None and src.s3_prefix:                   # the edge game of one recording
        row = s.query(models.CaptureSession).filter_by(prefix="/".join(src.s3_prefix.split("/")[:3]) + "/").one_or_none()
    run = (s.query(models.Run).filter_by(game_id=g.id, kind=capture.COPY_KIND).order_by(models.Run.id.desc()).first())
    files = [models.as_dict(f) for f in s.query(models.SourceFile).filter_by(source_id=src.id)
             .order_by(models.SourceFile.camera, models.SourceFile.chapter_index)] if src else []
    return {"session": capture.view(row, g.slug if row.game_id == g.id else None) if row else None, "copy": models.as_dict(run) if run else None,
            "files": files, "copying": g.id in capture._copying}


@router.post("/api/games/{slug}/capture/copy")
def copy_again(slug: str, cs=Depends(require_session), s: Session = Depends(get_db)):
    g = _phones_game(s, slug)
    env = environment_for(s, g.environment_id)
    run = capture.retry_copy(s, g, cs.identity.arn)
    audit(s, cs, "capture.copy", entity="run", entity_id=run.id, game_id=g.id)
    s.commit()
    started = capture.start_copy(env.id, g.id, cs.aws(env.region).client("s3", region_name=env.region))
    return {"run": models.as_dict(run), "started": started}
