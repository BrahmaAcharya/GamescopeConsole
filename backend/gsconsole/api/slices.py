"""Slice: a section of a processed run (a half, a sample stretch, the clip) pulled to the laptop folder to look at in
inspect_rig / scrubviz -- no reprocessing. One slice at a time; the page shows the job's progress and, when it is
done, the commands the user runs to open it (the app never opens a viewer)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..deps import audit, environment_for, game_by_slug, get_db, require_session
from ..services import slices

router = APIRouter(tags=["slices"])


@router.get("/api/games/{slug}/slices")
def get_slices(slug: str, cs=Depends(require_session), s: Session = Depends(get_db)):
    """The run's parts (bars) labelled by its role (a legacy game's from its plans; `role` says which), whether each
    can be sliced now, the run's slices (finished ones with their commands; incomplete ones -- a restart or a crash
    cut them short -- with Delete only; never the folder the live job is making), the newest job."""
    g = game_by_slug(s, slug)
    plans = slices.plans_of(s, g)
    if plans is None:
        raise HTTPException(404, slices.no_plan(s, g))
    tl = slices.timeline(s, g, plans)
    env = environment_for(s, g.environment_id)
    av = slices.availability_for(cs, env, g, plans)
    for p in tl["parts"]:
        p.update(av.get(p["phase"]) or {"available": False, "problems": ["the hub holds nothing for this part"],
                                        "zip_version": None, "available_until": None})
    tl["slices"] = slices.list_slices(g.slug)
    j = slices.latest_job(g.slug)
    tl["job"] = j.view() if j else None
    return tl


class SliceIn(BaseModel):
    phase: str
    from_f: int
    to_f: int
    kind: str = "720p"             # "4k" = one camera's 4K video (camera required)
    camera: str | None = None


@router.post("/api/games/{slug}/slices", status_code=202)
def create_slice(slug: str, body: SliceIn, cs=Depends(require_session), s: Session = Depends(get_db)):
    g = game_by_slug(s, slug)
    env = environment_for(s, g.environment_id)
    try:
        job = slices.prepare(s, g, env, cs, body.phase, body.from_f, body.to_f, kind=body.kind, camera=body.camera)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    cs.aws(env.region)             # a dead or development session fails here (the sign-in page), not in the job
    try:
        slices.launch(job)
    except slices.Busy as e:
        raise HTTPException(409, str(e)) from e
    audit(s, cs, "slice.start", entity="slice", entity_id=job.id, game_id=g.id,
          details={"phase": job.phase, "part": job.label, "from_f": job.from_f, "to_f": job.to_f, "name": job.name,
                   "kind": job.kind, "camera": job.camera})
    return {"job": job.view()}


def _job(job_id: str) -> slices.Job:
    j = slices.get_job(job_id)
    if j is None:
        raise HTTPException(404, "no such slice job (jobs live until the console restarts)")
    return j


@router.get("/api/slices/jobs/{job_id}")
def get_job(job_id: str, _=Depends(require_session)):
    return _job(job_id).view()


@router.post("/api/slices/jobs/{job_id}/cancel")
def cancel_job(job_id: str, cs=Depends(require_session), s: Session = Depends(get_db)):
    j = slices.cancel(_job(job_id))
    audit(s, cs, "slice.cancel", entity="slice", entity_id=j.id, game_id=j.game_id,
          details={"phase": j.phase, "name": j.name, "state": j.state})
    return j.view()


@router.delete("/api/games/{slug}/slices/{name}")
def delete_slice(slug: str, name: str, cs=Depends(require_session), s: Session = Depends(get_db)):
    """A finished or incomplete slice folder. 409 while the live job makes it, or while a viewer holds a file in it
    (nothing is removed then)."""
    g = game_by_slug(s, slug)
    try:
        slices.delete_slice(g.slug, name)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except slices.Busy as e:
        raise HTTPException(409, str(e)) from e
    audit(s, cs, "slice.delete", entity="slice", entity_id=name, game_id=g.id, details={"name": name})
    return {"deleted": name}


@router.post("/api/slices/cache/clear")
def clear_cache(cs=Depends(require_session), s: Session = Depends(get_db)):
    try:
        freed = slices.clear_cache()
    except slices.Busy as e:
        raise HTTPException(409, str(e)) from e
    audit(s, cs, "slice.cache_clear", entity="slice", details={"freed_bytes": freed})
    return {"freed_bytes": freed}
