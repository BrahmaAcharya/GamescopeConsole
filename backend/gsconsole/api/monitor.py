"""The monitor: every run of a game, every window, unit and step, with time spent and time left."""
from __future__ import annotations

import datetime as dt
import json

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import catalog, cv, eta, models
from ..deps import audit, game_by_slug, get_db, require_session
from ..services import steplog, sync, timing

router = APIRouter(tags=["monitor"])


def _mins(a: dt.datetime | None, b: dt.datetime | None = None) -> float | None:
    if not a:
        return None
    b = b or models.now()
    return round((b - a).total_seconds() / 60.0, 2)


def _iso(t):
    return t.isoformat() if t else None


def unit_view(u: models.Unit, steps: list[models.StepRun], tm: timing.TimeModel, frames: int | None) -> dict:
    kind = u.kind
    codes = catalog.CAMERA_STEPS if kind == "camera" else catalog.FUSION_STEPS if kind == "fusion" else ["data"]
    by_code: dict[str, list] = {}
    for r in sorted(steps, key=lambda r: (r.started_at or models.now(), r.seq)):
        by_code.setdefault(r.step, []).append(r)
    step_rows = []
    cur, cur_elapsed = None, 0.0
    for c in codes:
        info = catalog.step_info(c)
        rs = by_code.get(c, [])
        last = rs[-1] if rs else None
        state = last.state if last else ("waiting" if u.state != "done" else "skipped")
        if u.state == "done" and last and last.state == "running":
            state = "done"
        dur = sum((r.duration_s or 0) for r in rs if r.duration_s) / 60.0 if rs else None
        if last and last.state == "running":
            cur = c
            cur_elapsed = _mins(last.started_at) or 0.0
            dur = (dur or 0.0) + cur_elapsed
        step_rows.append({"code": c, "name": info["name"], "what": info["what"], "state": state, "runs": len(rs),
                          "minutes": round(dur, 2) if dur is not None else None,
                          "expected": round(tm.step(c, u.itype, frames), 2),
                          "started_at": _iso(rs[0].started_at) if rs else None,
                          "ended_at": _iso(last.ended_at) if last else None})
    expected = tm.unit(kind, u.itype, frames)
    elapsed = _mins(u.started_at, u.ended_at if u.state in ("done", "failed") else None)
    remaining = None
    if u.state == "running":
        done_codes = [r["code"] for r in step_rows if r["state"] == "done"]
        remaining = round(tm.remaining(kind, u.itype, frames, done_codes, cur or u.current_step, cur_elapsed), 2)
    late = u.state == "lost" or bool(cur and cur_elapsed > 1.6 * tm.step(cur, u.itype, frames) + 2)
    return {"id": u.id, "uid": u.uid, "kind": kind, "window": u.window, "camera": u.camera, "state": u.state,
            "itype": u.itype, "market": u.market, "instance_id": u.instance_id, "attempt": u.attempt,
            "started_at": _iso(u.started_at), "ended_at": _iso(u.ended_at), "heartbeat_at": _iso(u.heartbeat_at),
            "elapsed": elapsed, "expected": round(expected, 2), "remaining": remaining,
            "current_step": cur or u.current_step, "current_name": catalog.step_info(cur or u.current_step or "")["name"] if (cur or u.current_step) else None,
            "current_elapsed": round(cur_elapsed, 2) if cur else None, "late": late,
            "peak_mem_gb": round(u.peak_mem_mb / 1024, 1) if u.peak_mem_mb else None,
            "total_mem_gb": round(u.total_mem_mb / 1024, 1) if u.total_mem_mb else None,
            "error": u.error, "zip_key": u.zip_key, "steps": step_rows}


def process_view(s: Session, game: models.Game, run: models.Run, boxes: int | None = None) -> dict:
    tm = timing.build(s)
    units = s.query(models.Unit).filter_by(run_id=run.id).order_by(models.Unit.id).all()
    steps = s.query(models.StepRun).filter(models.StepRun.unit_id.in_([u.id for u in units] or [-1])).all()
    by_unit: dict[int, list] = {}
    for r in steps:
        by_unit.setdefault(r.unit_id, []).append(r)
    wins = {w.name: w for w in s.query(models.Window).filter_by(game_id=game.id, match=run.match).order_by(models.Window.ref_start)}
    plan_windows = {w["name"]: w for w in (game.plan or {}).get("windows", [])} if run.match == game.slug else {}
    views = {u.uid: unit_view(u, by_unit.get(u.id, []), tm, wins[u.window].frames if u.window in wins else None) for u in units}

    # time left: simulate the remaining work on the boxes running now
    running_boxes = {u.instance_id for u in units if u.state == "running" and u.instance_id}
    n_boxes = boxes if boxes is not None else len(running_boxes)
    order = {u.uid: i for i, u in enumerate(units)}
    sim_units = []
    for u in units:
        v = views[u.uid]
        half = None
        if u.window in wins:
            half = wins[u.window].half[:2]
        elif u.kind == "data":
            half = u.window
        sim_units.append(eta.SimUnit(uid=u.uid, kind=u.kind, window=u.window, half=half, state=u.state,
                                     minutes=v["expected"], remaining=v["remaining"], order=order[u.uid]))
    res = eta.simulate(sim_units, n_boxes)
    now = models.now()
    for uid, (a, b) in res.units.items():
        if views[uid]["state"] != "done":
            views[uid]["eta_start"] = (now + dt.timedelta(minutes=a)).isoformat()
            views[uid]["eta_end"] = (now + dt.timedelta(minutes=b)).isoformat()

    by_kw = {(u.kind, u.window, u.camera or None): views[u.uid] for u in units}
    windows = []
    for name, w in wins.items():
        cams = [by_kw[("camera", name, c)] for c in (w.cams or []) if ("camera", name, c) in by_kw]
        fusion = by_kw.get(("fusion", name, None))
        if not cams and not fusion:
            continue                                   # a re-run covers only some windows
        state = fusion["state"] if fusion else "waiting"
        if fusion and fusion["state"] != "done" and any(c["state"] == "running" for c in cams):
            state = "running"
        pw = plan_windows.get(name, {})
        windows.append({"name": name, "half": w.half, "index": w.idx, "frames": w.frames, "ref_start": w.ref_start,
                        "time": pw.get("time"), "state": state, "cams": cams, "fusion": fusion,
                        "ready_eta": (now + dt.timedelta(minutes=res.windows[name])).isoformat() if name in res.windows else None})
    data = [v for v in views.values() if v["kind"] == "data"]
    totals: dict[str, int] = {}
    for v in views.values():
        totals[v["state"]] = totals.get(v["state"], 0) + 1
    started = run.started_at or min((u.started_at for u in units if u.started_at), default=None)
    ended = run.ended_at if run.state == "done" else None
    unit_hours = sum(((u.ended_at or now) - u.started_at).total_seconds() for u in units if u.started_at) / 3600
    return {"run": models.as_dict(run), "state": run.state, "started_at": _iso(started), "ended_at": _iso(ended),
            "elapsed": _mins(started, ended), "unit_hours": round(unit_hours, 2),
            "eta": {"boxes": n_boxes, "finish_in": round(res.finish, 1) if res.finish is not None else None,
                    "finish_at": (now + dt.timedelta(minutes=res.finish)).isoformat() if res.finish is not None and run.state != "done" else None,
                    "box_minutes_left": round(res.busy_minutes, 1)},
            "totals": totals, "windows": windows, "data": data,
            "boxes": sorted(running_boxes)}


@router.get("/api/games/{slug}/monitor")
def monitor(slug: str, boxes: int | None = None, _=Depends(require_session), s: Session = Depends(get_db)):
    g = game_by_slug(s, slug)
    runs = s.query(models.Run).filter_by(game_id=g.id).order_by(models.Run.id).all()
    proc = [r for r in runs if r.kind in ("process", "rerun")]
    out = {"game": g.slug, "runs": [], "process": None, "box_runs": []}
    for r in runs:
        d = models.as_dict(r, exclude=("params",))
        d["elapsed"] = _mins(r.started_at or r.created_at, r.ended_at)
        out["runs"].append(d)
        if r.kind not in ("process", "rerun"):
            out["box_runs"].append({**d, "params": r.params})
    if proc:
        sel = [r for r in proc if r.state in ("running", "planned")] or proc
        out["process"] = process_view(s, g, sel[-1], boxes)
    out["catalog"] = catalog.public()
    return out


@router.post("/api/games/{slug}/sync")
def sync_now(slug: str, cs=Depends(require_session), s: Session = Depends(get_db)):
    g = game_by_slug(s, slug)
    env = s.get(models.Environment, g.environment_id)
    r = sync.sync_game(s, g, cs.aws(env.region if env else None), force_logs=True)
    return {"ok": True, "runs": r}


@router.get("/api/units/{unit_id}/log")
def unit_log(unit_id: int, lines: int = 400, cs=Depends(require_session), s: Session = Depends(get_db)):
    u = s.get(models.Unit, unit_id)
    if not u:
        raise HTTPException(404, "no such unit")
    run = s.get(models.Run, u.run_id)
    g = s.get(models.Game, u.game_id)
    env = s.get(models.Environment, g.environment_id)
    store = cv.hub_store(env, cs.aws(env.region))
    text = (store.get_bytes(sync.k_unit(run.match, u.uid, "log.txt")) or b"").decode("utf-8", "replace")
    return {"uid": u.uid, "text": steplog.tail(text, min(lines, 5000)) if text else (u.log_tail or "")}


def rerun_of(run: models.Run, u: models.Unit) -> dict | None:
    """The re-run block of a unit's message, as the pipeline's own enqueue writes it (match_worker enqueue_rerun,
    maybe_enqueue_fusion, maybe_enqueue_data_rerun). Without it a retried re-run unit IS the original unit, done long ago:
    the worker drops it and nothing runs, while the page says 'Back on the queue' (eve2s2-33)."""
    if run.kind != "rerun":
        return None
    if u.kind == "data":
        return {"id": run.id}
    if u.kind == "fusion" and run.from_step in catalog.CAMERA_STEPS:
        return {"id": run.id, "from_step": catalog.FUSION_STEPS[0], "cams_rerun": True, "cam_from": run.from_step}
    return {"id": run.id, "from_step": run.from_step}


@router.post("/api/units/{unit_id}/retry")
def retry_unit(unit_id: int, cs=Depends(require_session), s: Session = Depends(get_db)):
    """Put a failed, interrupted or lost unit back on its queue (the fleet's own message shape)."""
    u = s.get(models.Unit, unit_id)
    if not u:
        raise HTTPException(404, "no such unit")
    if u.state not in ("failed", "interrupted", "lost"):
        raise HTTPException(409, f"the unit is {u.state}; only a failed, interrupted or lost unit is retried")
    run = s.get(models.Run, u.run_id)
    g = s.get(models.Game, u.game_id)
    env = s.get(models.Environment, g.environment_id)
    sess = cs.aws(env.region)
    store = cv.hub_store(env, sess)
    key = sync.k_unit(run.match, u.uid, "status.json")
    st = json.loads(store.get_bytes(key) or b"{}")
    if st.get("state") == "running" and not sync.box_lost(st):
        raise HTTPException(409, "its box has come back: the unit is running")
    if u.kind == "camera":
        body, qurl = {"match": run.match, "kind": "camera", "window": u.window, "cam": u.camera}, env.queue_camera
    elif u.kind == "fusion":
        body, qurl = {"match": run.match, "kind": "fusion", "window": u.window}, env.queue_fuse
    else:
        mw = cv.mod("match_worker")
        body, qurl = mw.data_message(store, run.match, u.window), env.queue_fuse
    if not qurl:
        raise HTTPException(409, "the environment has no queue URL -- run the environment check")
    rr = rerun_of(run, u)
    if rr:
        body["rerun"] = rr
    mid = cv.hub_queue(qurl, env, sess).send(body)
    if st:                     # queued until a box claims it: the next read of the status file must not call it lost again
        st.update(state="queued", heartbeat="", instance="", updated=models.now().isoformat(timespec="seconds"))
        store.put_bytes(key, json.dumps(st, indent=1).encode())
    audit(s, cs, "unit.retry", entity="unit", entity_id=u.id, game_id=g.id, details={"uid": u.uid, "message": body, "id": mid})
    u.state = "queued"
    return {"ok": True, "message_id": mid, "body": json.loads(json.dumps(body))}
