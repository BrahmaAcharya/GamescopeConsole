"""Where a game stands: the journey's stages worked out from the database (never a hand-set flag)."""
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
    ("ship", "Ship"),
]
MARKS = ("ko1", "ht", "ko2", "ft")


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


def overview(s: Session, game: models.Game) -> dict:
    src = s.query(models.Source).filter_by(game_id=game.id, active=True).order_by(models.Source.id.desc()).first()
    marks = active_marks(s, game)
    cal = s.query(models.Calibration).filter_by(game_id=game.id, active=True).order_by(models.Calibration.id.desc()).first()
    runs = s.query(models.Run).filter_by(game_id=game.id).order_by(models.Run.id).all()
    ingest = [r for r in runs if r.kind == "ingest"]
    process = [r for r in runs if r.kind in ("process", "rerun")]
    units = unit_counts(s, game)
    n_units = sum(units.values())
    deliveries = s.query(models.Delivery).filter_by(game_id=game.id).all()
    marks_n = s.query(models.ReviewMark).filter_by(game_id=game.id, superseded=False).count()

    st: dict[str, dict] = {}

    def put(key, state, what):
        st[key] = {"state": state, "what": what}

    imported = game.imported
    if src and (src.tested_at or imported):
        put("source", "done", ("Google Drive" if src.kind == "drive" else "S3") + (f" · {len(src.cams or {})} cameras" if src.cams else ""))
    elif src:
        put("source", "now", "connected, not tested yet")
    else:
        put("source", "now", "choose Google Drive or S3")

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

    if imported or (cal and cal.state == "ready"):
        put("calibration", "done", "bundle uploaded" if cal else "from the rig")
    elif cal:
        put("calibration", "now", {"sample_running": "cutting the sample", "sample_ready": "sample ready to download",
                                   "uploaded": "checking the upload"}.get(cal.state, cal.state))
    else:
        put("calibration", "todo", "cut a sample, calibrate, upload")

    if game.plan:
        w = len(game.plan.get("windows", []))
        put("plan", "done", f"{w} windows")
    else:
        put("plan", "todo", "plan and cut after calibration")

    if n_units and units.get("done", 0) == n_units:
        put("process", "done", f"{n_units} of {n_units} units done")
    elif n_units:
        bad = units.get("failed", 0)
        put("process", "warn" if bad else "now", f"{units.get('done', 0)} of {n_units} units done" + (f" · {bad} failed" if bad else ""))
    elif process:
        put("process", "now", "starting")
    else:
        put("process", "todo", "start the fleet")

    proc_done = st["process"]["state"] == "done"
    put("review", "now" if proc_done else "todo", f"{marks_n} marks" if marks_n else ("queue ready" if proc_done else "after processing"))

    halves = sorted({w.get("half", "")[:2] for w in (game.plan or {}).get("windows", []) if w.get("half")})
    shipped = {d.half for d in deliveries if d.state == "done"}
    if halves and set(halves) <= shipped:
        put("ship", "done", f"{len(shipped)} halves in the app")
    elif deliveries:
        un = [d for d in deliveries if d.state in ("unconfirmed", "partial")]
        put("ship", "warn" if un else "now", f"{len(shipped)} of {len(halves) or '?'} halves shipped" + (" · unconfirmed" if un else ""))
    else:
        put("ship", "todo", "after review")

    stages = [{"key": k, "name": n, **st[k]} for k, n in STAGES]
    current = next((x["key"] for x in stages if x["state"] in ("now", "warn")),
                   next((x["key"] for x in stages if x["state"] == "todo"), "ship"))
    return {"stages": stages, "current": current, "units": units, "runs": len(runs), "review_marks": marks_n}


def public_game(g: models.Game) -> dict:
    d = models.as_dict(g, exclude=("plan",))
    d["has_plan"] = bool(g.plan)
    d["windows"] = len((g.plan or {}).get("windows", []))
    return d
