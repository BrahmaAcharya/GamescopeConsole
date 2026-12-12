"""The phones' uploads (capture-2, services/capture.py): the sessions the capture app put in S3, the operator's
confirm / process now / delete from the Console (capture-4), a look at the bucket now, and a phones game's footage and
copy. A test upload (capture-test/) is shown, never processed."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import models
from ..deps import audit, environment_for, fail_audit, game_by_slug, get_db, require_session
from ..services import capture, capture_download

router = APIRouter(tags=["capture"])


def _views(s: Session, rows) -> list[dict]:
    slugs = dict(s.query(models.Game.id, models.Game.slug).filter(
        models.Game.id.in_([r.game_id for r in rows if r.game_id])).all()) if any(r.game_id for r in rows) else {}
    return [capture.view(r, slugs.get(r.game_id)) for r in rows]


@router.get("/api/capture/sessions")
def sessions(_=Depends(require_session), s: Session = Depends(get_db)):
    rows = (s.query(models.CaptureSession, models.Game.slug)
            .outerjoin(models.Game, models.Game.id == models.CaptureSession.game_id)
            .order_by(models.CaptureSession.seen_at.desc()).all())                # one statement
    envs = [{"id": e.id, "name": e.name, "bucket": e.capture_bucket, "queue": e.capture_queue, "test": e.capture_test}
            for e in s.query(models.Environment).order_by(models.Environment.id)]
    return {"sessions": [capture.view(r, slug) for r, slug in rows], "environments": envs,
            "configured": any(e["bucket"] for e in envs)}


@router.get("/api/capture/sessions/{sid}")
def one_session(sid: int, _=Depends(require_session), s: Session = Depends(get_db)):
    row = s.get(models.CaptureSession, sid)
    if row is None:
        raise HTTPException(404, "no such session")
    return _views(s, [row])[0]


class ReadyIn(BaseModel):
    how: str = "confirmed"            # confirmed (a probable session) | process_now (any session)


@router.post("/api/capture/sessions/{sid}/ready")
def ready(sid: int, body: ReadyIn, cs=Depends(require_session), s: Session = Depends(get_db)):
    if body.how not in ("confirmed", "process_now"):
        raise HTTPException(400, "how is confirmed or process_now")
    row = s.get(models.CaptureSession, sid)
    if row is None:
        raise HTTPException(404, "no such session")
    if row.game_id:
        raise HTTPException(409, "this session has its game already")
    if row.test:
        raise HTTPException(409, "a test upload (capture-test/) is only shown; it is never processed")
    if row.deleted_at is not None:
        raise HTTPException(409, "this session was deleted from the Console: restore it first")
    if body.how == "confirmed" and row.state != "probable":
        raise HTTPException(409, "only a session that is probably complete is confirmed; use Process now")
    env = environment_for(s, row.environment_id)
    try:
        g = capture.mark_ready(s, env, row, body.how, cs.identity.arn)
        s3 = cs.aws(env.region).client("s3", region_name=env.region)
        try:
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


def _phones_game(s: Session, slug: str) -> models.Game:
    g = game_by_slug(s, slug)
    if g.role != "phones":
        raise HTTPException(409, "this game was not made from the phones' uploads")
    return g


@router.get("/api/games/{slug}/capture")
def game_capture(slug: str, _=Depends(require_session), s: Session = Depends(get_db)):
    g = _phones_game(s, slug)
    row = s.query(models.CaptureSession).filter_by(game_id=g.id).one_or_none()
    run = (s.query(models.Run).filter_by(game_id=g.id, kind=capture.COPY_KIND).order_by(models.Run.id.desc()).first())
    src = s.query(models.Source).filter_by(game_id=g.id, active=True).order_by(models.Source.id.desc()).first()
    files = [models.as_dict(f) for f in s.query(models.SourceFile).filter_by(source_id=src.id)
             .order_by(models.SourceFile.camera, models.SourceFile.chapter_index)] if src else []
    return {"session": capture.view(row, g.slug) if row else None, "copy": models.as_dict(run) if run else None,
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
