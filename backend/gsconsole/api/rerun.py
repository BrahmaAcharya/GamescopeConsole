"""Re-run from a step: change the code, pick the step, run that step and everything after it, ship the next version.

Mechanism (pipeline/match_worker.py, the `rerun` message field): each unit restores only the checkpoints from before
the chosen step, so the pipeline finds the later steps missing and runs them; outputs go under a new run id
(units/<uid>@r<run>/...), the original run stays as it was. A camera step re-runs that window's fusion too.
Review marks ride along: each window's hitl_labels.json is uploaded for the chain step ("Name every player").
"""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import catalog, cv, models
from ..deps import audit, environment_for, fail_audit, game_by_slug, get_db, require_session
from ..services import fleet, review, timing

router = APIRouter(tags=["rerun"])


class RerunIn(BaseModel):
    from_step: str
    windows: list[str] | None = None          # None = every window
    apply_marks: bool = True
    push_code: bool = True
    note: str | None = None


def _plan(s: Session, g: models.Game, body: RerunIn) -> dict:
    if body.from_step not in catalog.CAMERA_STEPS + catalog.FUSION_STEPS:
        raise HTTPException(400, f"pick a step: {', '.join(catalog.CAMERA_STEPS + catalog.FUSION_STEPS)}")
    if not g.plan:
        raise HTTPException(409, "the game has no plan -- nothing to re-run")
    wins = [w for w in g.plan.get("windows", []) if not body.windows or w["name"] in body.windows]
    if not wins:
        raise HTTPException(400, "none of those windows are in the plan")
    cam_side = body.from_step in catalog.CAMERA_STEPS
    tm = timing.build(s)
    units, minutes = [], 0.0
    for w in wins:
        cams = sorted(c for c, v in (w.get("cams") or {}).items() if v.get("status") != "absent")
        if cam_side:
            for c in cams:
                i = catalog.CAMERA_STEPS.index(body.from_step)
                m = sum(tm.step(x, "g6.2xlarge", w["frames"]) for x in catalog.CAMERA_STEPS[i:]) + catalog.OVERHEAD_MIN["camera"]
                units.append({"uid": f"cam/{w['name']}/{c}", "kind": "camera", "window": w["name"], "from": body.from_step, "minutes": round(m, 1)})
                minutes += m
        first = "9a" if cam_side else body.from_step
        i = catalog.FUSION_STEPS.index(first)
        m = sum(tm.step(x, "g6.2xlarge", w["frames"]) for x in catalog.FUSION_STEPS[i:]) + catalog.OVERHEAD_MIN["fusion"]
        units.append({"uid": f"fuse/{w['name']}", "kind": "fusion", "window": w["name"], "from": first, "minutes": round(m, 1)})
        minutes += m
    halves = sorted({str(w["half"])[:2] for w in wins})
    steps = (catalog.CAMERA_STEPS[catalog.CAMERA_STEPS.index(body.from_step):] + catalog.FUSION_STEPS) if cam_side \
        else catalog.FUSION_STEPS[catalog.FUSION_STEPS.index(body.from_step):]
    return {"from_step": body.from_step, "from_name": catalog.step_info(body.from_step)["name"],
            "steps": [{"code": c, "name": catalog.step_info(c)["name"]} for c in steps],
            "windows": [w["name"] for w in wins], "units": units, "halves": halves,
            "unit_hours": round(minutes / 60, 2), "then": "each affected half's dataset is rebuilt as the next version"}


@router.post("/api/games/{slug}/rerun/preview")
def preview(slug: str, body: RerunIn, _=Depends(require_session), s: Session = Depends(get_db)):
    g = game_by_slug(s, slug)
    p = _plan(s, g, body)
    if body.apply_marks:
        labels = review.labels_by_window(s, g)
        p["marks"] = {w: len(labels.get(w, [])) for w in p["windows"] if labels.get(w)}
    p["supported"] = rerun_supported()
    return p


def rerun_supported() -> bool:
    try:
        return bool(getattr(cv.mod("match_worker"), "RERUN_SUPPORTED", False))
    except Exception:              # noqa: BLE001
        return False


@router.post("/api/games/{slug}/rerun")
def start(slug: str, body: RerunIn, cs=Depends(require_session), s: Session = Depends(get_db)):
    g = game_by_slug(s, slug)
    env = environment_for(s, g.environment_id)
    p = _plan(s, g, body)
    if not rerun_supported():
        raise HTTPException(409, "the pipeline checkout does not support re-runs yet (match_worker.RERUN_SUPPORTED)")
    sess = cs.aws(env.region)
    run = models.Run(game_id=g.id, kind="rerun", match=g.slug, label=f"Re-run from {p['from_name']}", state="planned",
                     from_step=body.from_step, windows=p["windows"], params={"plan": p, "note": body.note},
                     created_by=cs.identity.arn)
    s.add(run)
    s.flush()
    try:
        code = fleet.push_code(env, sess) if body.push_code else {"key": fleet.current_code(env, sess)}
        run.code_key = code.get("key")
        store = cv.hub_store(env, sess)
        marks = review.labels_by_window(s, g) if body.apply_marks else {}
        for w in p["windows"]:
            if marks.get(w):
                store.put_bytes(f"{g.slug}/reruns/r{run.id}/marks/{w}/hitl_labels.json",
                                json.dumps({"labels": marks[w]}, indent=1).encode())
        mw = cv.mod("match_worker")
        spec = {"id": run.id, "from_step": body.from_step, "windows": p["windows"], "code": code.get("key"),
                "marks": sorted(w for w in p["windows"] if marks.get(w))}
        store.put_bytes(f"{g.slug}/reruns/r{run.id}/rerun.json", json.dumps(spec, indent=1).encode())
        cam_q = cv.hub_queue(env.queue_camera, env, sess)
        fuse_q = cv.hub_queue(env.queue_fuse, env, sess)
        sent = mw.enqueue_rerun(store, g.plan, spec, cam_q, fuse_q)
    except HTTPException:
        raise
    except Exception as e:         # noqa: BLE001
        run.state, run.error = "failed", str(e)[:2000]
        fail_audit("rerun.start", cs, e, entity="run", entity_id=run.id, game_id=g.id)
        raise HTTPException(400, f"could not start the re-run: {e}") from e
    run.state = "running"
    run.started_at = models.now()
    if body.apply_marks:
        for m in s.query(models.ReviewMark).filter_by(game_id=g.id, superseded=False, verdict="number"):
            if m.window in p["windows"]:
                m.applied_run_id = run.id
    audit(s, cs, "rerun.start", entity="run", entity_id=run.id, game_id=g.id,
          details={"from_step": body.from_step, "windows": p["windows"], "messages": sent, "code": run.code_key})
    return {"run": models.as_dict(run), "messages": sent}
