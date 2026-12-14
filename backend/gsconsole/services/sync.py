"""S3 -> database: the fleet writes status files, the console mirrors them into rows.

The same code serves the live poll (the hub through the operator's session) and the offline backfill (a local
folder of pulled unit files): both hand in a store with get_bytes(key).
"""
from __future__ import annotations

import datetime as dt
import json
import logging

from sqlalchemy import and_, or_
from sqlalchemy.orm import Session

from .. import cv, db, models
from ..auth import STORE
from . import sources, steplog

log = logging.getLogger("gsconsole.sync")
ACTIVE = ("planned", "running")


def _live():
    """the runs the sync reads: planned or running -- and an edge process run marked failed with no end time (twocam-26:
    one unit set aside used to fail the whole run while its boxes worked on; its next sync sets it running again)"""
    return or_(models.Run.state.in_(ACTIVE),
               and_(models.Run.kind.in_(("edge_proc", "phones_proc")), models.Run.state == "failed", models.Run.ended_at.is_(None)))


LOST_AFTER_S = 180   # a box beats every 60 s; the worker's own DUP_S (150 s) calls the owner dead before this


def box_lost(st: dict, now=None) -> bool:
    """THE DEAD BOX (eve2s2-33): a status file says what its box last wrote, and a box that dies writes nothing more, so
    eve2f's h2aw06 read 'running' 37 minutes after its last heartbeat with no box in the fleet. Running, with a heartbeat
    older than LOST_AFTER_S, is lost. A status with no heartbeat at all says nothing about its box."""
    if st.get("state") != "running":
        return False
    last = _iso(st.get("heartbeat"))
    return last is not None and ((now or models.now()) - last).total_seconds() > LOST_AFTER_S


def _iso(v):
    if not v:
        return None
    try:
        t = dt.datetime.fromisoformat(v)
        return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)
    except (TypeError, ValueError):
        return None


def _json(store, key):
    b = store.get_bytes(key)
    if not b:
        return None
    try:
        return json.loads(b)
    except ValueError:
        return None


def k_unit(match: str, uid: str, name: str) -> str:
    return f"{match}/units/{uid}/{name}"


def plan_units(plan: dict) -> list[dict]:
    """Every unit of a plan: camera + fusion from plan['units'], one data unit per half."""
    out = [dict(u) for u in plan.get("units", [])]
    halves = sorted({str(w["half"])[:2] for w in plan.get("windows", [])})
    for h in halves:
        out.append({"id": f"data/{h}", "kind": "data", "window": h, "deps": [u["id"] for u in out if u["kind"] == "fusion"
                                                                         and _half_of(plan, u["window"]) == h]})
    return out


def rerun_units(plan: dict, run) -> list[dict]:
    """A re-run's units (pipeline/match_worker.py RERUN): <uid>@r<run id>, from the run's own plan."""
    sfx = f"@r{run.id}"
    p = (run.params or {}).get("plan") or {}
    out, fusion_by_half = [], {}
    cam_side = any(u["kind"] == "camera" for u in p.get("units", []))
    for u in p.get("units", []):
        uid = u["uid"] + sfx
        cam = u["uid"].split("/")[2] if u["kind"] == "camera" else None
        deps = []
        if u["kind"] == "fusion" and cam_side:
            deps = [x["uid"] + sfx for x in p["units"] if x["kind"] == "camera" and x["window"] == u["window"]]
        out.append({"id": uid, "kind": u["kind"], "window": u["window"], "cam": cam, "deps": deps})
        if u["kind"] == "fusion":
            fusion_by_half.setdefault(_half_of(plan, u["window"]), []).append(uid)
    for h in sorted(x for x in fusion_by_half if x):
        out.append({"id": f"data/{h}{sfx}", "kind": "data", "window": h, "deps": fusion_by_half[h]})
    return out


def _half_of(plan: dict, window: str) -> str | None:
    for w in plan.get("windows", []):
        if w["name"] == window:
            return str(w["half"])[:2]
    return None


def upsert_windows(s: Session, game: models.Game, match: str, plan: dict) -> dict:
    have = {w.name: w for w in s.query(models.Window).filter_by(game_id=game.id, match=match)}
    for w in plan.get("windows", []):
        row = have.get(w["name"])
        cams = sorted(c for c, v in (w.get("cams") or {}).items() if v.get("status") != "absent")
        if not row:
            row = models.Window(game_id=game.id, match=match, name=w["name"], half=str(w["half"]), idx=int(w.get("index", 0)),
                                ref_start=int(w["ref_start"]), frames=int(w["frames"]), cams=cams)
            s.add(row)
            have[w["name"]] = row
        else:
            row.half, row.idx, row.ref_start, row.frames, row.cams = str(w["half"]), int(w.get("index", 0)), int(w["ref_start"]), int(w["frames"]), cams
    return have


def sync_process(s: Session, game: models.Game, run: models.Run, store, *, markets: dict | None = None,
                 force_logs: bool = False) -> dict:
    """Mirror a processing run's units + step runs. Returns a small summary."""
    plan = _json(store, f"{run.match}/plan.json")
    if not plan:
        return {"plan": False}
    if run.match == game.slug and game.plan != plan:
        game.plan = plan
        game.reference_camera = plan.get("reference")
        game.cameras = sorted({c for w in plan.get("windows", []) for c in (w.get("cams") or {})})
    windows = upsert_windows(s, game, run.match, plan)
    frames_of = {n: w.frames for n, w in windows.items()}
    have = {u.uid: u for u in s.query(models.Unit).filter_by(run_id=run.id)}
    from .check import MISSING_GRACE_S
    states: dict[str, str] = {}
    summary = {"units": 0, "logs": 0, "done": 0, "running": 0, "failed": 0}
    units = rerun_units(plan, run) if run.kind == "rerun" else plan_units(plan)
    waiting_acc = 0                  # done fusion units whose acceptance.json has not landed yet (within the grace)
    for pu in units:
        uid = pu["id"]
        st = _json(store, k_unit(run.match, uid, "status.json")) or {}
        row = have.get(uid)
        if not row:
            row = models.Unit(run_id=run.id, game_id=game.id, uid=uid, kind=pu["kind"], window=pu.get("window"),
                              camera=pu.get("cam"))
            s.add(row)
            s.flush()
            have[uid] = row
        prev_state, prev_updated = row.state, row.last_synced
        state = "lost" if box_lost(st) else st.get("state")
        if not state:
            deps_done = all(states.get(d) == "done" for d in pu.get("deps", []))
            state = "queued" if (not pu.get("deps") or deps_done) and pu["kind"] == "camera" else \
                    ("queued" if deps_done else "waiting")
        states[uid] = state
        row.state = state
        row.attempt = st.get("attempt", row.attempt)
        row.instance_id = st.get("instance") or row.instance_id
        row.itype = st.get("itype") or row.itype
        row.started_at = _iso(st.get("started")) or row.started_at
        row.ended_at = _iso(st.get("ended")) if state in ("done", "failed") else None
        row.heartbeat_at = _iso(st.get("heartbeat")) or row.heartbeat_at
        row.current_step = ((st.get("step") or "").replace("STEP ", "").split(" ")[0] or None) if state == "running" else None
        mem = st.get("mem") or {}
        row.peak_mem_mb = mem.get("peak_used_mb", row.peak_mem_mb)
        row.total_mem_mb = mem.get("total_mb", row.total_mem_mb)
        row.code_key = st.get("code") or row.code_key
        row.error = st.get("error") or None
        if st.get("log_tail"):
            row.log_tail = st.get("log_tail")
        if markets and row.instance_id in markets:
            row.market = markets[row.instance_id]
        if state == "done" and pu["kind"] == "data":
            done = _json(store, k_unit(run.match, uid, "done.json")) or {}
            row.zip_key = done.get("zip") or row.zip_key
        win = windows.get(pu.get("window")) if pu["kind"] == "fusion" else None
        held = (win.metrics or {}) if win is not None else {}
        # the Check's numbers (fusion units): fetched until the window holds THIS unit's record -- the box writes the
        # file AFTER status 'done' (a re-run window held the original's numbers for good when the first tick missed
        # it; review of CV c3c9d65) -- and an older record never replaces a newer one (an original run still active
        # beside its re-run). `made` is ISO-8601 UTC, so the strings order in time.
        if win is not None and state == "done" and (held.get("unit") != uid or prev_state != state or force_logs):
            acc = _json(store, k_unit(run.match, uid, "acceptance.json"))
            if acc and (not held or acc.get("unit") == held.get("unit")
                        or str(acc.get("made") or "") >= str(held.get("made") or "")):
                win.metrics = acc
            if (win.metrics or {}).get("unit") != uid and row.ended_at is not None \
                    and (models.now() - row.ended_at).total_seconds() <= MISSING_GRACE_S:
                waiting_acc += 1     # the run stays active until the file lands (or the grace runs out)
        need_log = state == "running" or force_logs or (state in ("done", "failed", "lost") and prev_state != state)
        if need_log and st:
            text = (store.get_bytes(k_unit(run.match, uid, "log.txt")) or b"").decode("utf-8", "replace")
            if text:
                summary["logs"] += 1
                _upsert_steps(s, row, steplog.parse(text), frames_of.get(row.window))
                if state != "done":
                    row.log_tail = steplog.tail(text, 40)
        row.last_synced = models.now()
        summary["units"] += 1
        summary[state] = summary.get(state, 0) + 1
        _ = prev_updated
    total = len(units)
    if summary.get("done", 0) == total and total and not waiting_acc:
        if run.state != "done":
            run.state = "done"
            fleet_ends = [u.ended_at for u in have.values() if u.ended_at and u.kind != "data"]
            ends = fleet_ends or [u.ended_at for u in have.values() if u.ended_at]
            run.ended_at = max(ends) if ends else models.now()
    elif summary.get("running", 0) or summary.get("done", 0):
        run.state = "running"
        starts = [u.started_at for u in have.values() if u.started_at]
        run.started_at = run.started_at or (min(starts) if starts else None)
    run.last_synced = models.now()
    return summary


def _upsert_steps(s: Session, unit: models.Unit, runs: list[dict], frames: int | None):
    have = {(r.step, r.seq): r for r in s.query(models.StepRun).filter_by(unit_id=unit.id)}
    for r in runs:
        row = have.get((r["step"], r["seq"]))
        if not row:
            row = models.StepRun(unit_id=unit.id, step=r["step"], seq=r["seq"])
            s.add(row)
        row.state = r["state"]
        row.started_at = r["started"]
        row.ended_at = r["ended"]
        row.duration_s = (r["ended"] - r["started"]).total_seconds() if r["ended"] else None
        row.itype = unit.itype
        row.frames = frames


# ── box runs (ingest / delivery) ────────────────────────────────────────────────────────────────

LOG_KEYS = {"ingest": "ingest/ingest.log", "plan": "ingest/ingest.log", "sample": "ingest/ingest.log",
            "prep": "ingest/ingest.log", "deliver": "delivery/deliver.log"}


def sync_box_run(s: Session, run: models.Run, store, ec2=None) -> dict:
    key = f"{run.match}/{LOG_KEYS.get(run.kind, 'ingest/ingest.log')}"
    text = (store.get_bytes(key) or b"").decode("utf-8", "replace")
    kind = "deliver" if run.kind == "deliver" else "ingest"
    prog = steplog.box_progress(text, kind) if text else {"stage": None, "milestones": []}
    inst_state = None
    if ec2 is not None and run.instance_id:
        try:
            r = ec2.describe_instances(InstanceIds=[run.instance_id])
            inst = r["Reservations"][0]["Instances"][0]
            inst_state = inst["State"]["Name"]
        except Exception:          # noqa: BLE001
            inst_state = "unknown"
    prog["instance_state"] = inst_state
    prog["log_tail"] = steplog.tail(text, 40) if text else ""
    from .. import catalog
    stages = (catalog.DELIVER_STAGES if kind == "deliver" else catalog.PREP_STAGES if run.kind == "prep"
              else catalog.INGEST_STAGES)
    names = dict((c, n) for c, n, _ in stages)
    prog["stage_name"] = names.get(prog.get("stage") or "", None)
    if kind == "ingest" and run.kind != "prep":
        plan_txt = (store.get_bytes(f"{run.match}/ingest/plan.txt") or b"").decode("utf-8", "replace")
        if plan_txt:
            prog["plan_txt"] = plan_txt[-20000:]
    run.progress = prog
    finished = (prog.get("ingest_done") or prog.get("plan_only_done") or prog.get("delivery_done")
                or prog.get("copy_done") or prog.get("sample_done") or prog.get("prep_done"))
    if prog.get("failed"):
        run.state, run.error = "failed", prog["failed"]
        if kind == "ingest" and sources.drive_refused(text):
            run.error = sources.refusal_words(text)
            run.params = {**(run.params or {}), "drive_refused": True}
        run.ended_at = run.ended_at or models.now()
    elif finished and (run.kind != "ingest" or prog.get("videos_done") or prog.get("ended") or
                       (run.params or {}).get("no_videos") or prog.get("plan_only_done")):
        run.state = "done"
        run.ended_at = run.ended_at or models.now()
    elif inst_state in ("terminated", "stopped", "shutting-down") and not finished:
        run.state, run.error = "failed", f"the box is {inst_state} and the log shows no finish"
        run.ended_at = run.ended_at or models.now()
    elif text or inst_state in ("pending", "running"):
        run.state = "running"
    run.last_synced = models.now()
    return prog


def instance_markets(ec2, ids: list[str]) -> dict:
    out = {}
    ids = [i for i in ids if i]
    for k in range(0, len(ids), 100):
        try:
            r = ec2.describe_instances(InstanceIds=ids[k:k + 100])
        except Exception:          # noqa: BLE001 -- a terminated id can make the batch fail; markets are a nicety
            continue
        for res in r.get("Reservations", []):
            for i in res.get("Instances", []):
                out[i["InstanceId"]] = "spot" if i.get("InstanceLifecycle") == "spot" else "on-demand"
    return out


def sync_game(s: Session, game: models.Game, sess, *, force_logs: bool = False) -> dict:
    env = s.get(models.Environment, game.environment_id)
    if not env or not env.bucket:
        return {"skipped": "no environment"}
    store = cv.hub_store(env, sess)
    ec2 = sess.client("ec2", region_name=env.region)
    out = {}
    runs = s.query(models.Run).filter(models.Run.game_id == game.id, _live()).all()
    for run in runs:
        if run.kind in ("process", "rerun"):
            ids = [u.instance_id for u in s.query(models.Unit).filter_by(run_id=run.id, state="running")]
            out[run.id] = sync_process(s, game, run, store, markets=instance_markets(ec2, ids), force_logs=force_logs)
        elif run.kind in ("edge_prep", "edge_proc", "phones_proc"):      # an edge record (CV-TwoCamera's worker)
            from . import edge
            out[run.id] = edge.sync_edge(s, game, run, store, force_logs=force_logs, ec2=ec2)
        elif run.kind in LOG_KEYS:
            out[run.id] = {"stage": sync_box_run(s, run, store, ec2).get("stage")}
            if run.kind == "ingest" and run.state == "done":
                _after_ingest(s, game, run, store)
            if run.kind == "sample" and run.state == "done":
                cal = (s.query(models.Calibration).filter_by(game_id=game.id, active=True)
                       .order_by(models.Calibration.id.desc()).first())
                if cal and cal.state == "sample_running":
                    cal.state = "sample_ready"
                    game.stage = "calibration"
            if run.kind == "sample" and run.state == "failed":
                cal = (s.query(models.Calibration).filter_by(game_id=game.id, active=True)
                       .order_by(models.Calibration.id.desc()).first())
                if cal and cal.state == "sample_running":
                    cal.state = "new"
            if run.kind == "prep" and run.state in ("done", "failed"):
                _after_prep(s, game, run, store)
    return out


def _after_prep(s: Session, game: models.Game, run: models.Run, store):
    """The calibration whose prep this run was: ready (+ the box's summary) or failed (+ why)."""
    for cal in s.query(models.Calibration).filter_by(game_id=game.id, active=True):
        prep = dict(cal.prep or {})
        if prep.get("run_id") != run.id or prep.get("state") != "running":
            continue
        if run.state == "done":
            from .. import cv
            prep.update(state="ready", ready_at=models.now().isoformat(),
                        summary=_json(store, f"{run.match}/{cv.mod('calib_prep').SUMMARY_KEY}"))
        else:
            prep.update(state="failed", error=run.error or "the box failed")
        cal.prep = prep


def _after_ingest(s: Session, game: models.Game, run: models.Run, store):
    """Once the plan exists the processing run exists (the ingest box queued its camera units itself)."""
    mode = (run.params or {}).get("mode")
    if mode == "copy":
        man = _json(store, f"{run.match}/source/copy_manifest.json") or {}
        src = s.query(models.Source).filter_by(game_id=game.id, active=True).order_by(models.Source.id.desc()).first()
        if src:
            for f in s.query(models.SourceFile).filter_by(source_id=src.id):
                m = (man.get("files") or {}).get(f"{f.camera}/{f.name}")
                if m:
                    f.copy_key, f.copy_checksum = m.get("key"), m.get("md5") or m.get("check")
                    f.copied_at = f.copied_at or models.now()
                    f.size_bytes = f.size_bytes or m.get("size")
        return
    if (run.params or {}).get("plan_only") or mode == "plan":
        plan = _json(store, f"{run.match}/ingest/plan_preview.json")
        if plan:
            run.progress = {**(run.progress or {}), "plan_preview": True}
        return
    if not s.query(models.Run).filter_by(game_id=game.id, kind="process", match=run.match).first():
        s.add(models.Run(game_id=game.id, kind="process", match=run.match, label="Processing", state="planned",
                         created_by=run.created_by))


def tick():
    """One background pass: every game with an active run, through the most recent signed-in session."""
    cs = STORE.latest()
    if cs is None or db.engine() is None:
        return
    with db.session() as s:
        games = (s.query(models.Game).join(models.Run, models.Run.game_id == models.Game.id)
                 .filter(_live()).distinct().all())
        envs = set()
        for g in games:
            try:
                env = s.get(models.Environment, g.environment_id)
                sync_game(s, g, cs.aws(env.region if env else None))
                if env:
                    envs.add(env.id)
            except Exception as e:     # noqa: BLE001
                log.warning("sync %s failed: %s", g.slug, e)
        from . import provision
        for eid in envs:
            env = s.get(models.Environment, eid)
            try:
                provision.watchdog(s, env, cs.aws(env.region))
            except Exception as e:     # noqa: BLE001
                log.warning("top-up check for %s failed: %s", env.name, e)
        from . import capture                                 # the phones' uploads (capture-2)
        for env in s.query(models.Environment).filter(models.Environment.capture_bucket.isnot(None)).all():
            try:
                capture.tick(s, env, cs.aws(env.region))
            except Exception as e:     # noqa: BLE001
                s.rollback()
                log.warning("the phones' uploads of %s: %s", env.name, e)
            from . import autopilot                              # ... and their matches by themselves (capture-9)
            try:
                autopilot.tick(s, env, cs)
            except Exception as e:     # noqa: BLE001
                s.rollback()
                log.warning("the autopilot of %s: %s", env.name, e)
