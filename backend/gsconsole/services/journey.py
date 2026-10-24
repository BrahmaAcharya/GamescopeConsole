"""Where a game stands: the journey's stages worked out from the database (never a hand-set flag).

Three shapes (the 5 Oct design): a GAME (footage, copy, calibration, kit colours, its runs), a RUN (marks, cut,
process, check, review, ship), and a game made before runs existed (the original eight stages, unchanged).
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from .. import models

STAGES = [
    ("source", "Footage source"),
    ("marks", "Phase marks"),
    ("copy", "Copy footage"),
    ("calibration", "Calibration"),
    ("plan", "Plan and cut"),
    ("process", "Process"),
    ("review", "Review names"),
    ("verify", "Verify events"),
    ("ship", "Ship"),
]
GAME_STAGES = [("source", "Footage"), ("copy", "Copy footage"), ("calibration", "Calibration"),
               ("kits", "Kit colours"), ("runs", "Runs")]
RUN_STAGES = [("marks", "Marks"), ("plan", "Cut"), ("process", "Process"), ("check", "Check"),
              ("review", "Review names"), ("verify", "Verify events"), ("ship", "Ship")]
MARKS = ("ko1", "ht", "ko2", "ft")
RUN_ROLES = ("sample", "full", "clip")


def active_marks(s: Session, game: models.Game) -> list[models.PhaseMark]:
    return (s.query(models.PhaseMark).filter_by(game_id=game.id, superseded=False)
            .order_by(models.PhaseMark.id).all())


def marks_complete(marks: list[models.PhaseMark]) -> str | None:
    """The camera whose four marks are all set, else None."""
    by: dict[str, set] = {}
    for m in marks:
        by.setdefault(m.camera, set()).add(m.mark)
    for cam, got in by.items():
        if set(MARKS) <= got:
            return cam
    return None


def unit_counts(s: Session, game: models.Game, kinds=("camera", "fusion")) -> dict:
    out: dict[str, int] = {}
    q = (s.query(models.Unit.state).join(models.Run, models.Run.id == models.Unit.run_id)
         .filter(models.Unit.game_id == game.id, models.Unit.kind.in_(kinds), models.Run.kind.in_(("process", "rerun"))))
    for (st,) in q:
        out[st] = out.get(st, 0) + 1
    return out


def _finish(st: dict, order: list) -> dict:
    stages = [{"key": k, "name": n, **st[k]} for k, n in order]
    current = next((x["key"] for x in stages if x["state"] in ("now", "warn")),
                   next((x["key"] for x in stages if x["state"] == "todo"), order[-1][0]))
    return {"stages": stages, "current": current}


def _source_state(src, imported, copied: bool = False) -> tuple[str, str]:
    """Footage is done once the source is proved: the console's own test at connect, an imported game, or a FINISHED
    COPY -- the copy box read every chapter through the source. The existing-token route (the SSM rclone token) is
    never tested by the console, which never reads that secret, so before this the first game connected that way
    (cob, 24 Oct) could never open its Runs tab."""
    if src and (src.tested_at or imported or copied):
        what = ("Google Drive" if src.kind == "drive" else "S3") + (f" · {len(src.cams or {})} cameras" if src.cams else "")
        return "done", what + (" · proved by the copy" if copied and not (src.tested_at or imported) else "")
    if src:
        return "now", "connected, not tested yet"
    return "now", "choose Google Drive or S3"


def _calibration_state(cal, imported) -> tuple[str, str]:
    if imported or (cal and cal.state == "ready"):
        return "done", "bundle uploaded" if cal else "from the rig"
    if cal:
        prep = (getattr(cal, "prep", None) or {}).get("state")
        if cal.state == "sample_ready" and prep:
            return "now", {"outlines": "outlines uploaded -- prepare on a box", "running": "a box is preparing the clip",
                           "ready": "the box's work is ready -- download it, then autocalib_mark",
                           "failed": "the prep box failed -- see the Calibration tab"}.get(prep, prep)
        return "now", {"sample_running": "cutting the calibration clip", "sample_ready": "calibration clip ready to download",
                       "uploaded": "checking the upload"}.get(cal.state, cal.state)
    return "todo", "cut a calibration clip, calibrate, upload"


def _process_state(units: dict, process_runs: list) -> tuple[str, str]:
    n = sum(units.values())
    if n and units.get("done", 0) == n:
        return "done", f"{n} of {n} units done"
    if n:
        bad = units.get("failed", 0)
        return ("warn" if bad else "now"), f"{units.get('done', 0)} of {n} units done" + (f" · {bad} failed" if bad else "")
    if process_runs:
        return "now", "starting"
    return "todo", "start the fleet"


def _verify_state(s: Session, game: models.Game, proc_done: bool) -> tuple[str, str]:
    """The Verify events stage from the database + the tab's last summary (no hub read here)."""
    if game.role == "sample":
        return "done", "a sample is not verified"
    vs = s.query(models.EventVerdict).filter_by(game_id=game.id, superseded=False).all()
    from . import events
    summ = events.summary_of(game.slug) or {}
    n_goals = summ.get("goals")
    lost = summ.get("lost") or 0
    pending = sum(1 for v in vs if v.applied_version is None)
    if lost:
        return "warn", f"{lost} verdict(s) missing from the newest data -- apply again"
    if n_goals is None:
        if vs:
            return "now", f"{len(vs)} verdict(s)" + (f" · {pending} to apply" if pending else "")
        return ("now", "open the tab to list the goals") if proc_done else ("todo", "after review")
    judged = summ.get("judged", len(vs))
    what = f"{min(judged, n_goals)} of {n_goals} goals judged" + (f" · {pending} to apply" if pending else "")
    if n_goals and judged >= n_goals and not pending:
        return "done", what
    return "now", what


def overview(s: Session, game: models.Game) -> dict:
    if game.role == "game":
        return _game_overview(s, game)
    if game.role in RUN_ROLES:
        return _run_overview(s, game)
    return _legacy_overview(s, game)


def _game_overview(s: Session, game: models.Game) -> dict:
    from . import runs as rs
    children = rs.runs_of(s, game)
    # a game grouped after its runs were made (the Sep-19 history) holds nothing itself: its runs hold it
    src = rs.source_of(s, game) or next((x for x in (rs.source_of(s, r) for r in children) if x), None)
    cal = rs.calibration_of(s, game) or next((x for x in (rs.calibration_of(s, r) for r in children) if x), None)
    imported = game.imported or any(r.imported for r in children)
    st: dict[str, dict] = {}

    def put(key, state, what):
        st[key] = {"state": state, "what": what}

    copies = [r for r in s.query(models.Run).filter_by(game_id=game.id, kind="ingest").order_by(models.Run.id)
              if (r.params or {}).get("mode") == "copy"]
    put("source", *_source_state(src, imported, copied=any(r.state == "done" for r in copies)))
    if imported and not copies:
        put("copy", "done", "footage in S3")
    elif src and src.kind == "s3":
        put("copy", "done", "read where it is (S3)")
    elif copies and copies[-1].state == "done":
        put("copy", "done", "footage copied to S3")
    elif copies and copies[-1].state == "running":
        put("copy", "now", (copies[-1].progress or {}).get("stage_name") or "copying")
    elif copies and copies[-1].state == "failed":
        put("copy", "warn", "the copy failed -- see the log")
    else:
        put("copy", "todo", "optional: copy the originals to S3 first")
    put("calibration", *_calibration_state(cal, imported))
    has_kits_file = bool(cal and any((f.get("path") or "").replace("\\", "/").endswith("calib/kits.json")
                                     for f in (cal.files or [])))
    if game.kits:
        put("kits", "done", "set for this opponent" + (f" · {len(game.keepers)} keeper rule(s)" if game.keepers else ""))
    elif has_kits_file or imported:
        put("kits", "done", "measured on the calibration clip" if has_kits_file else "in the imported calibration")
    else:
        put("kits", "todo", "this opponent's kit colours")
    if game.kind == "clip":
        clips = [r for r in children if r.role == "clip"]
        done = sum(1 for r in clips if _run_overview(s, r)["stages"][2]["state"] == "done")
        put("runs", "done" if clips and done == len(clips) else ("now" if clips else "todo"),
            f"{done} of {len(clips)} clips processed" if clips else "add a clip")
    else:
        samples = [r for r in children if r.role == "sample"]
        full = next((r for r in children if r.role == "full"), None)
        ok = rs.sample_ok(s, game)
        if full:
            fs = _run_overview(s, full)["stages"][2]
            put("runs", "done" if fs["state"] == "done" else "now", "full game: " + fs["what"])
        elif ok:
            put("runs", "now", "sample OK -- process the rest")
        elif samples:
            v = (samples[-1].verdict or {}).get("state")
            put("runs", "warn" if v == "no_go" else "now", "sample marked no-go" if v == "no_go" else "sample: check it, then OK")
        else:
            put("runs", "todo", "start with the 5 + 5 sample")
    out = _finish(st, GAME_STAGES)
    out["runs"] = [{"slug": r.slug, "name": r.name, "role": r.role, "verdict": r.verdict,
                    "stage": _run_overview(s, r)["current"]} for r in children]
    return out


def _run_overview(s: Session, game: models.Game) -> dict:
    from . import check
    marks = active_marks(s, game)
    runs = s.query(models.Run).filter_by(game_id=game.id).order_by(models.Run.id).all()
    ingest = [r for r in runs if r.kind == "ingest"]
    process = [r for r in runs if r.kind in ("process", "rerun")]
    units = unit_counts(s, game)
    deliveries = s.query(models.Delivery).filter_by(game_id=game.id).all()
    marks_n = s.query(models.ReviewMark).filter_by(game_id=game.id, superseded=False).count()
    st: dict[str, dict] = {}

    def put(key, state, what):
        st[key] = {"state": state, "what": what}

    if game.imported:
        put("marks", "done", "from the match config")
    elif game.role == "full":
        whistles = {m.mark for m in marks if m.mark in MARKS}
        put("marks", "done" if marks_complete(marks) else "now",
            "the four whistles" if marks_complete(marks) else f"{len(whistles)} of 4 whistles")
    else:
        n = sum(1 for m in marks if m.mark in ("r1s", "r2s"))
        put("marks", "done" if n else "now", f"{n} stretch{'es' if n != 1 else ''}" if n else "mark the stretch")
    last = ingest[-1] if ingest else None
    if game.plan:
        put("plan", "done", f"{len(game.plan.get('windows', []))} windows cut")
    elif game.imported:
        put("plan", "warn", "imported: its plan is not on this machine")
    elif last and last.state == "running":
        put("plan", "now", (last.progress or {}).get("stage_name") or "cutting")
    elif last and last.state == "failed":
        put("plan", "warn", "the cut failed -- see the log")
    else:
        put("plan", "todo", "cut after the marks")
    put("process", *_process_state(units, process))
    wins = s.query(models.Window).filter_by(game_id=game.id, match=game.slug).all()
    fus = {u.window: u for u in s.query(models.Unit).join(models.Run, models.Run.id == models.Unit.run_id)
           .filter(models.Unit.game_id == game.id, models.Run.match == game.slug, models.Run.kind == "process",
                   models.Unit.kind == "fusion")}
    now = models.now()
    judged = [check.judge_window(w.metrics, getattr(fus.get(w.name), "state", None),
                                 getattr(fus.get(w.name), "ended_at", None), now) for w in wins]
    have = [j for j in judged if j["state"] != "pending"]
    v = (game.verdict or {}).get("state")
    if v == "ok":
        put("check", "done", "OK given")
    elif v == "no_go":
        put("check", "warn", "marked no-go")
    elif have:
        bad = sum(1 for j in have if j["state"] in ("look", "fail"))
        put("check", "now", f"{len(have)} of {len(wins)} windows checked" + (f" · {bad} to look at" if bad else ""))
    else:
        put("check", "todo", "after processing")
    proc_done = st["process"]["state"] == "done"
    put("review", "now" if proc_done else "todo", f"{marks_n} marks" if marks_n else ("queue ready" if proc_done else "after processing"))
    put("verify", *_verify_state(s, game, proc_done))
    if game.role == "sample":
        put("ship", "done", "a sample never ships")
    else:
        halves = sorted({w.get("half", "")[:2] for w in (game.plan or {}).get("windows", []) if w.get("half")})
        shipped = {d.half for d in deliveries if d.state == "done"}
        what = "clip" if game.role == "clip" else "halves"
        if halves and set(halves) <= shipped:
            put("ship", "done", "in the app" if game.role == "clip" else f"{len(shipped)} halves in the app")
        elif deliveries:
            un = [d for d in deliveries if d.state in ("unconfirmed", "partial")]
            put("ship", "warn" if un else "now", f"{len(shipped)} of {len(halves) or '?'} {what} shipped" + (" · unconfirmed" if un else ""))
        else:
            put("ship", "todo", "after review")
    # a sample never ships, so it is never verified: no Verify stage on it
    out = _finish(st, [x for x in RUN_STAGES if not (game.role == "sample" and x[0] == "verify")])
    out.update(units=units, runs=len(runs), review_marks=marks_n)
    return out


def _legacy_overview(s: Session, game: models.Game) -> dict:
    src = s.query(models.Source).filter_by(game_id=game.id, active=True).order_by(models.Source.id.desc()).first()
    marks = active_marks(s, game)
    cal = s.query(models.Calibration).filter_by(game_id=game.id, active=True).order_by(models.Calibration.id.desc()).first()
    runs = s.query(models.Run).filter_by(game_id=game.id).order_by(models.Run.id).all()
    ingest = [r for r in runs if r.kind == "ingest"]
    process = [r for r in runs if r.kind in ("process", "rerun")]
    units = unit_counts(s, game)
    deliveries = s.query(models.Delivery).filter_by(game_id=game.id).all()
    marks_n = s.query(models.ReviewMark).filter_by(game_id=game.id, superseded=False).count()

    st: dict[str, dict] = {}

    def put(key, state, what):
        st[key] = {"state": state, "what": what}

    imported = game.imported
    put("source", *_source_state(src, imported, copied=any(r.state == "done" and (r.params or {}).get("mode") == "copy"
                                                            for r in ingest)))

    cam = marks_complete(marks)
    if cam or (imported and game.plan):
        put("marks", "done", f"timed on {cam}" if cam else "from the match config")
    else:
        put("marks", "todo", f"{len({m.mark for m in marks})} of 4 set")

    last_ing = ingest[-1] if ingest else None
    if imported or (last_ing and last_ing.state == "done" and not (last_ing.params or {}).get("plan_only")):
        put("copy", "done", "footage in S3")
    elif last_ing and last_ing.state == "running":
        put("copy", "now", (last_ing.progress or {}).get("stage_name") or "copying")
    elif last_ing and last_ing.state == "failed":
        put("copy", "warn", "the copy failed -- see the log")
    else:
        put("copy", "todo", "waiting for the source and marks")

    put("calibration", *_calibration_state(cal, imported))

    if game.plan:
        w = len(game.plan.get("windows", []))
        put("plan", "done", f"{w} windows")
    else:
        put("plan", "todo", "plan and cut after calibration")

    put("process", *_process_state(units, process))

    proc_done = st["process"]["state"] == "done"
    put("review", "now" if proc_done else "todo", f"{marks_n} marks" if marks_n else ("queue ready" if proc_done else "after processing"))
    put("verify", *_verify_state(s, game, proc_done))

    halves = sorted({w.get("half", "")[:2] for w in (game.plan or {}).get("windows", []) if w.get("half")})
    shipped = {d.half for d in deliveries if d.state == "done"}
    if halves and set(halves) <= shipped:
        put("ship", "done", f"{len(shipped)} halves in the app")
    elif deliveries:
        un = [d for d in deliveries if d.state in ("unconfirmed", "partial")]
        put("ship", "warn" if un else "now", f"{len(shipped)} of {len(halves) or '?'} halves shipped" + (" · unconfirmed" if un else ""))
    else:
        put("ship", "todo", "after review")

    out = _finish(st, STAGES)
    out.update(units=units, runs=len(runs), review_marks=marks_n)
    return out


def public_game(g: models.Game) -> dict:
    d = models.as_dict(g, exclude=("plan",))
    d["has_plan"] = bool(g.plan)
    d["windows"] = len((g.plan or {}).get("windows", []))
    return d
