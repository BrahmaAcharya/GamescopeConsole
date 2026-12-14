"""Where a game stands: the journey's stages worked out from the database (never a hand-set flag).

Three shapes (the 5 Oct design): a GAME (footage, copy, calibration, kit colours, its runs), a RUN (marks, cut,
process, check, review, ship), and a game made before runs existed (the original eight stages, unchanged).

Every overview is computed from a `snapshot.Snapshot` -- the rows of every table it reads, fetched in ONE
round trip for a whole set of games (27 Oct: the dashboard asked 77 questions for one game with four runs) -- and
each run's overview is worked out once per snapshot, however many times a game's own overview asks for it.
`overview(session, game)` keeps the old signature for single-game callers: it loads that game's snapshot (still one
statement) and computes from it.
"""
from __future__ import annotations

import datetime as dt

from sqlalchemy.orm import Session

from .. import models
from . import snapshot as snap_mod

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


def marks_complete(marks: list) -> str | None:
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
        what = {"drive": "Google Drive", "capture": "the phone's upload"}.get(src.kind, "S3") + (f" · {len(src.cams)} camera{'s' if len(src.cams) != 1 else ''}" if src.cams else "")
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
                           "ready": "the box's work is ready -- auto calibrate on the Calibration tab",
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


def _verify_state(snap: snap_mod.Snapshot, game, proc_done: bool) -> tuple[str, str]:
    """The Verify events stage from the snapshot + the tab's last summary (a file on the app's disk; no hub read)."""
    if game.role == "sample":
        return "done", "a sample is not verified"
    vs = snap.verdicts(game)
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
    """One game's overview (one statement for its snapshot) -- the single-game routes."""
    snap = snap_mod.load_for(s, game)
    return overview_of(snap, snap.game(game.id))


def overview_of(snap: snap_mod.Snapshot, game: snap_mod.Row) -> dict:
    """The overview of a game or run of the snapshot; each run's is worked out once per snapshot."""
    if game.role == "game":
        return _game_overview(snap, game)
    if game.role in RUN_ROLES:
        return _run_overview(snap, game)
    if game.role == "edge":
        return _edge_overview(snap, game)
    if game.role == "phones":
        return _phones_overview(snap, game)
    return _legacy_overview(snap, game)


PHONE_STAGES = [("source", "Footage"), ("copy", "Copy"), ("process", "Process")]


def _phones_overview(snap: snap_mod.Snapshot, game) -> dict:
    """A full game from 2 to 4 phones (capture-2, services/capture.py): the session, its copy into the hub, and everything after it
    from one click (capture-8, services/phones.py)."""
    src = snap.source_of(game)
    copies = [r for r in snap.runs(game) if r.kind == "capture_copy"]
    st: dict[str, dict] = {}

    def put(key, state, what):
        st[key] = {"state": state, "what": what}

    put("source", "done" if src else "now", f"the phones' uploads · {len(src.cams or {})} cameras" if src else "no session")
    c = copies[-1] if copies else None
    if c and c.state == "done":
        put("copy", "done", f"{c.p_files or 0} files in the hub, sizes checked")
    elif c and c.state == "failed":
        put("copy", "warn", "the copy failed -- see Footage")
    elif c and c.state == "running":
        put("copy", "now", f"{c.p_files_done or 0} of {c.p_files or '?'} files")
    else:
        put("copy", "now" if c else "todo", "starting" if c else "after the session is ready")
    p = next((r for r in reversed(snap.runs(game)) if r.kind == "phones_proc"), None)
    if p is None:
        put("process", "now" if c and c.state == "done" else "todo", "start the boxes")
    elif p.state == "done":
        put("process", "done", "every phone, then the match -- its checks on the Process tab")
    else:
        put("process", "warn" if p.state == "failed" else "now", f"{p.p_done or 0} of {p.p_units or '?'} units")
    return _finish(st, PHONE_STAGES)


def _edge_overview(snap: snap_mod.Snapshot, game) -> dict:
    """An edge record (CV-TwoCamera, services/edge.py): footage, copy, whistles, kit, process, clips -- from the
    snapshot's rows only (the runs carry an edge run's unit counts)."""
    from .edge import STAGES
    src = snap.source_of(game)
    rs = snap.runs(game)
    copies = [r for r in rs if r.kind == "capture_copy"                          # the phones' upload (capture-6)
              or (r.kind == "ingest" and (r.params or {}).get("mode") == "copy")]
    preps = [r for r in rs if r.kind == "edge_prep"]
    procs = [r for r in rs if r.kind == "edge_proc"]
    whistles = {m.mark for m in snap.marks(game) if m.mark in MARKS}
    labelled = isinstance(game.kits, dict) and bool(game.kits.get("groups"))
    st: dict[str, dict] = {}

    def put(key, state, what):
        st[key] = {"state": state, "what": what}

    copied = bool(copies) and copies[-1].state == "done"
    put("source", *_source_state(src, game.imported, copied=copied))
    if copied:
        put("copy", "done", "the record is in S3")
    elif copies and copies[-1].state == "running":
        put("copy", "now", (copies[-1].progress or {}).get("stage_name")
            or (f"{copies[-1].p_files_done or 0} of {copies[-1].p_files} files" if copies[-1].p_files else "copying"))
    elif copies and copies[-1].state == "failed":
        put("copy", "warn", "the copy failed -- see the Copy tab")
    else:
        put("copy", "now" if copies else "todo", "starting" if copies else "copy the record to S3")
    put("marks", "done" if len(whistles) == 4 else ("now" if copied else "todo"),
        "the four whistles" if len(whistles) == 4 else f"{len(whistles)} of 4 whistles")
    p = preps[-1] if preps else None
    if p and p.state == "done":
        put("kit", "done" if labelled else "now", "the kit groups labelled" if labelled else "label the kit groups")
    elif p and p.state == "running":
        put("kit", "now", "the prepare box is at work")
    elif p and p.state == "failed":
        put("kit", "warn", "the prepare box failed -- see its log")
    else:
        put("kit", "todo", "prepare: the plan and the kit groups")
    r = procs[-1] if procs else None
    pr = (r.progress or {}) if r else {}
    if r and r.state == "done":
        put("process", "done", f"{pr.get('units') or 0} units")
        put("clips", "now", "download the clips")
    elif r and r.state == "failed":
        put("process", "warn", "a unit failed three times -- see Process")
        put("clips", "todo", "after the process")
    elif r:
        put("process", "now", f"{pr.get('done') or 0} of {pr.get('units') or '?'} units")
        put("clips", "todo", "after the process")
    else:
        put("process", "todo", "boxes for the chunks")
        put("clips", "todo", "after the process")
    return _finish(st, STAGES)


def _game_overview(snap: snap_mod.Snapshot, game) -> dict:
    children = snap.children(game)
    # a game grouped after its runs were made (the Sep-19 history) holds nothing itself: its runs hold it
    src = snap.source_of(game) or next((x for x in (snap.source_of(r) for r in children) if x), None)
    cal = snap.calibration_of(game) or next((x for x in (snap.calibration_of(r) for r in children) if x), None)
    imported = game.imported or any(r.imported for r in children)
    st: dict[str, dict] = {}

    def put(key, state, what):
        st[key] = {"state": state, "what": what}

    copies = [r for r in snap.runs(game) if r.kind == "ingest" and (r.params or {}).get("mode") == "copy"]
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
        done = sum(1 for r in clips if _run_overview(snap, r)["stages"][2]["state"] == "done")
        put("runs", "done" if clips and done == len(clips) else ("now" if clips else "todo"),
            f"{done} of {len(clips)} clips processed" if clips else "add a clip")
    else:
        samples = [r for r in children if r.role == "sample"]
        full = next((r for r in children if r.role == "full"), None)
        ok = snap.sample_ok(game)
        if full:
            fs = _run_overview(snap, full)["stages"][2]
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
                    "stage": _run_overview(snap, r)["current"]} for r in children]
    return out


def _run_overview(snap: snap_mod.Snapshot, game) -> dict:
    """Once per run per snapshot: the game's overview asks for it two or three times."""
    cache = snap.__dict__.setdefault("_overviews", {})
    if game.id not in cache:
        cache[game.id] = _run_overview_build(snap, game)
    return cache[game.id]


def _run_overview_build(snap: snap_mod.Snapshot, game) -> dict:
    from . import check
    marks = snap.marks(game)
    runs = snap.runs(game)
    ingest = [r for r in runs if r.kind == "ingest"]
    process = [r for r in runs if r.kind in ("process", "rerun")]
    units = snap.unit_counts(game)
    deliveries = snap.deliveries(game)
    marks_n = snap.review_mark_count(game)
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
    if game.n_windows is not None:
        put("plan", "done", f"{game.n_windows} windows cut")
    elif game.imported:
        put("plan", "warn", "imported: its plan is not on this machine")
    elif last and last.state == "running":
        put("plan", "now", (last.progress or {}).get("stage_name") or "cutting")
    elif last and last.state == "failed":
        put("plan", "warn", "the cut failed -- see the log")
    else:
        put("plan", "todo", "cut after the marks")
    put("process", *_process_state(units, process))
    wins = snap.windows(game)
    fus = snap.fusion_units(game)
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
    put("verify", *_verify_state(snap, game, proc_done))
    if game.role == "sample":
        put("ship", "done", "a sample never ships")
    else:
        halves = sorted(set(game.plan_halves))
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


def _legacy_overview(snap: snap_mod.Snapshot, game) -> dict:
    src = snap.source_of(game)
    marks = snap.marks(game)
    cal = snap.calibration_of(game)
    runs = snap.runs(game)
    ingest = [r for r in runs if r.kind == "ingest"]
    process = [r for r in runs if r.kind in ("process", "rerun")]
    units = snap.unit_counts(game)
    deliveries = snap.deliveries(game)
    marks_n = snap.review_mark_count(game)

    st: dict[str, dict] = {}

    def put(key, state, what):
        st[key] = {"state": state, "what": what}

    imported = game.imported
    put("source", *_source_state(src, imported, copied=any(r.state == "done" and (r.params or {}).get("mode") == "copy"
                                                            for r in ingest)))

    cam = marks_complete(marks)
    if cam or (imported and game.n_windows is not None):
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

    if game.n_windows is not None:
        put("plan", "done", f"{game.n_windows} windows")
    else:
        put("plan", "todo", "plan and cut after calibration")

    put("process", *_process_state(units, process))

    proc_done = st["process"]["state"] == "done"
    put("review", "now" if proc_done else "todo", f"{marks_n} marks" if marks_n else ("queue ready" if proc_done else "after processing"))
    put("verify", *_verify_state(snap, game, proc_done))

    halves = sorted(set(game.plan_halves))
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


def public_row(g: snap_mod.Row) -> dict:
    """public_game for a snapshot row: the same keys and values, the plan's window count in place of the plan."""
    d = {}
    for c in snap_mod.GAME_COLUMNS:
        v = getattr(g, c.name, None)
        if isinstance(v, (dt.datetime, dt.date)):
            v = v.isoformat()
        d[c.name] = v
    d["has_plan"] = g.n_windows is not None
    d["windows"] = g.n_windows or 0
    return d                                  # plan_halves stays inside: the page never saw the plan
