"""Verify events (events thread 3): the goals the events layer found, each judged on its goal camera's 720p, a 4K
close-up and the candidates' square-on crops; verdicts in the database; Apply = a previewed re-event of the newest
zip uploaded as the next version. Routes live under /api/games/{slug}/events/... (POST /api/games/{slug}/verdict is
the sample's OK / no-go)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..deps import audit, environment_for, game_by_slug, get_db, require_session
from ..services import events as ev

router = APIRouter(tags=["events"])


def _ctx(s: Session, slug: str, cs):
    g = game_by_slug(s, slug)
    try:
        plans = ev.plans_or_404(s, g)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    env = environment_for(s, g.environment_id)
    store = ev.hub_for(env, cs)
    return g, plans, env, store


def _hv(store, slug: str, half: str):
    try:
        return ev.half_view(store, slug, half)
    except FileNotFoundError as e:
        raise HTTPException(409, str(e)) from e


@router.get("/api/games/{slug}/events")
def get_events(slug: str, cs=Depends(require_session), s: Session = Depends(get_db)):
    """Both parts' goals in match order, the running score, each goal's verdict state (open / to apply / carried by
    the newest zip / lost by a newer one); the apply job; the media worker's queue."""
    g, plans, _env, store = _ctx(s, slug, cs)
    try:
        out = ev.match_view(s, g, store, plans)
    except FileNotFoundError as e:
        raise HTTPException(409, str(e)) from e
    j = ev.latest_job(g.slug)
    out["job"] = j.view() if j else None
    return out


@router.post("/api/games/{slug}/events/warm")
def warm(slug: str, first: str = "", cs=Depends(require_session), s: Session = Depends(get_db)):
    """Build every goal's 720p and crops in match order (the given card first), in the background."""
    g, plans, env, store = _ctx(s, slug, cs)
    cs.aws(env.region)
    return {"queued": ev.warm(s, g, env, cs, store, plans, first=first or None)}


@router.get("/api/games/{slug}/events/{half}/{eid}")
def get_card(slug: str, half: str, eid: str, cs=Depends(require_session), s: Session = Depends(get_db)):
    g, plans, env, store = _ctx(s, slug, cs)
    if half not in ev.phases(plans):
        raise HTTPException(404, f"no part {half}")
    try:
        c = ev.card_view(s, g, store, plans, half, eid)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    hv = _hv(store, g.slug, half)
    card = ev.find_goal(hv, eid)
    if card is not None:                         # this card first: its clip (goal camera) and crops
        st = c["media"]
        if c["goal_cam"] and ev.needs(st["clips"].get(c["goal_cam"])):
            ev.enqueue(ev.task_for("clip", s, g, env, cs, plans, hv, card, c["goal_cam"]), 0)
        if ev.needs(st["crops"]):
            ev.enqueue(ev.task_for("crops", s, g, env, cs, plans, hv, card, None), 1)
        c["media"] = ev.media_state(g.slug, half, eid)
    return c


@router.get("/api/games/{slug}/events/{half}/{eid}/media")
def get_media(slug: str, half: str, eid: str, _=Depends(require_session), s: Session = Depends(get_db)):
    g = game_by_slug(s, slug)
    return ev.media_state(g.slug, half, eid)


class ClipIn(BaseModel):
    camera: str


@router.post("/api/games/{slug}/events/{half}/{eid}/clip")
def make_clip(slug: str, half: str, eid: str, body: ClipIn, cs=Depends(require_session),
              s: Session = Depends(get_db)):
    """Another camera's 720p of the same goal (the goal camera is chosen for you)."""
    g, plans, env, store = _ctx(s, slug, cs)
    if body.camera not in (plans[0].get("offsets") or {}):
        raise HTTPException(400, f"no camera {body.camera!r}")
    hv = _hv(store, g.slug, half)
    card = ev.find_goal(hv, eid)
    if card is None:
        raise HTTPException(404, f"{eid} is not a goal of the newest {half} zip")
    ev.enqueue(ev.task_for("clip", s, g, env, cs, plans, hv, card, body.camera), 0)
    return ev.media_state(g.slug, half, eid)


class CloseupIn(BaseModel):
    camera: str
    u: float
    v: float
    zoom: int = 3
    at: int | None = None


@router.post("/api/games/{slug}/events/{half}/{eid}/closeup")
def closeup(slug: str, half: str, eid: str, body: CloseupIn, cs=Depends(require_session),
            s: Session = Depends(get_db)):
    """The 4K close-up around the point clicked on the 720p (u, v = 0..1 across the picture; `at` = the half frame
    on screen when clicked)."""
    g, plans, env, store = _ctx(s, slug, cs)
    if body.camera not in (plans[0].get("offsets") or {}):
        raise HTTPException(400, f"no camera {body.camera!r}")
    if not (0 <= body.u <= 1 and 0 <= body.v <= 1) or body.zoom not in ev.ZOOMS:
        raise HTTPException(400, "the zoom point is u, v in 0..1 and a zoom of 2 or 3")
    hv = _hv(store, g.slug, half)
    card = ev.find_goal(hv, eid)
    if card is None:
        raise HTTPException(404, f"{eid} is not a goal of the newest {half} zip")
    cs.aws(env.region)
    roi = {"u": body.u, "v": body.v, "zoom": body.zoom, "at": body.at}
    ev.enqueue(ev.task_for("k4", s, g, env, cs, plans, hv, card, body.camera, roi=roi), 0)
    audit(s, cs, "events.closeup", entity="event", entity_id=eid, game_id=g.id,
          details={"half": half, "camera": body.camera, **roi})
    return ev.media_state(g.slug, half, eid)


@router.get("/api/games/{slug}/events/media")
def media(slug: str, p: str, _=Depends(require_session), s: Session = Depends(get_db)):
    """A goal's clip (Range requests: the player seeks) -- path-guarded under the game's media folder."""
    g = game_by_slug(s, slug)
    f = ev.media_path(g.slug, p)
    if f is None:
        raise HTTPException(404, "not found")
    mt = "video/mp4" if f.suffix.lower() == ".mp4" else "image/jpeg"
    return FileResponse(f, media_type=mt, headers={"Cache-Control": "private, max-age=3600"})


class VerdictIn(BaseModel):
    by: str
    scorer: str = ""
    assist: str = ""
    note: str = ""
    not_goal: bool = False
    watched: bool = False
    name_body: dict | None = None             # {gid, field: scorer | assist} -- the opt-in Review mark


@router.post("/api/games/{slug}/events/{half}/{eid}/verdict")
def save_verdict(slug: str, half: str, eid: str, body: VerdictIn, cs=Depends(require_session),
                 s: Session = Depends(get_db)):
    g, plans, _env, store = _ctx(s, slug, cs)
    if half not in ev.phases(plans):
        raise HTTPException(404, f"no part {half}")
    try:
        v = ev.save(s, g, store, half, eid, body.model_dump(), cs.identity.arn)
    except ev.EventsError as e:
        raise HTTPException(400, str(e)) from e
    audit(s, cs, "events.verdict", entity="event", entity_id=eid, game_id=g.id,
          details={"half": half, **{k: v[k] for k in ("scorer", "assist", "note", "not_goal", "by", "watched",
                                                     "marks")}})
    return {"verdict": v}


@router.post("/api/games/{slug}/events/{half}/{eid}/clear")
def clear_verdict(slug: str, half: str, eid: str, cs=Depends(require_session), s: Session = Depends(get_db)):
    g = game_by_slug(s, slug)
    n = ev.clear(s, g, half, eid)
    if not n:
        raise HTTPException(404, f"no verdict on {eid}")
    audit(s, cs, "events.clear", entity="event", entity_id=eid, game_id=g.id, details={"half": half})
    return {"cleared": n}


class ImportIn(BaseModel):
    half: str
    doc: dict
    source: str = ""


@router.post("/api/games/{slug}/events/import")
def import_verdicts(slug: str, body: ImportIn, cs=Depends(require_session), s: Session = Depends(get_db)):
    """A laptop events_hitl.json (the confirm page's file) into the database -- its by + at kept."""
    g, plans, _env, store = _ctx(s, slug, cs)
    if body.half not in ev.phases(plans):
        raise HTTPException(400, f"no part {body.half}")
    hv = _hv(store, g.slug, body.half)
    if hv.status != "ok":
        raise HTTPException(409, hv.message or f"the newest {body.half} zip has no goals to match")
    try:
        r = ev.import_doc(s, g, body.half, body.doc, cs.identity.arn, body.source, rows=hv.rows, zip_name=hv.name)
    except ev.EventsError as e:
        raise HTTPException(400, str(e)) from e
    audit(s, cs, "events.import", entity="game", entity_id=g.id, game_id=g.id,
          details={"half": body.half, "source": body.source, **r})
    return r


class PreviewIn(BaseModel):
    halves: list[str] | None = None
    by: str


@router.post("/api/games/{slug}/events/preview", status_code=202)
def preview(slug: str, body: PreviewIn, cs=Depends(require_session), s: Session = Depends(get_db)):
    """Re-event each part's newest zip with its verdicts and list what changes -- nothing is written to the hub."""
    g, plans, env, _store = _ctx(s, slug, cs)
    if not body.by.strip():
        raise HTTPException(400, "say who is applying (your name, at the top of the tab)")
    cs.aws(env.region)
    try:
        job = ev.start_preview(s, g, env, cs, plans, body.halves or [], body.by.strip())
    except ev.EventsError as e:
        raise HTTPException(400, str(e)) from e
    except ev.Busy as e:
        raise HTTPException(409, str(e)) from e
    audit(s, cs, "events.preview.start", entity="events", entity_id=job.id, game_id=g.id,
          details={"halves": job.asked, "by": job.by})
    return {"job": job.view()}


def _job(job_id: str) -> ev.ApplyJob:
    j = ev.get_job(job_id)
    if j is None:
        raise HTTPException(404, "no such apply job (jobs live until the console restarts)")
    return j


@router.get("/api/events/jobs/{job_id}")
def get_job(job_id: str, _=Depends(require_session)):
    return _job(job_id).view()


class ApplyIn(BaseModel):
    confirm_drift: bool = False


@router.post("/api/events/jobs/{job_id}/apply")
def apply_job(job_id: str, body: ApplyIn, cs=Depends(require_session), s: Session = Depends(get_db)):
    j = _job(job_id)
    from .. import models
    g = s.get(models.Game, j.game_id)
    busy = ev.live_runs(s, g) if g else []
    if busy:
        raise HTTPException(409, "a run is making or shipping this game's data (" + "; ".join(busy[:3]) + ") -- "
                                 "apply when it is done")
    try:
        ev.apply(j, body.confirm_drift)
    except ev.EventsError as e:
        raise HTTPException(400, str(e)) from e
    audit(s, cs, "events.apply.start", entity="events", entity_id=j.id, game_id=j.game_id,
          details={"confirm_drift": body.confirm_drift, "parts": [p["phase"] for p in j.parts]})
    return j.view()


@router.post("/api/events/jobs/{job_id}/cancel")
def cancel_job(job_id: str, cs=Depends(require_session), s: Session = Depends(get_db)):
    j = ev.cancel(_job(job_id))
    audit(s, cs, "events.cancel", entity="events", entity_id=j.id, game_id=j.game_id, details={"state": j.state})
    return j.view()
