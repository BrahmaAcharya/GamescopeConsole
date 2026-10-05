"""The match config the ingest box reads (the shape of D:\\Gamescope\\Cobham-19-Sep\\match_c19.json), built from rows."""
from __future__ import annotations

import re

from sqlalchemy.orm import Session

from .. import models
from . import journey, runs

TIME_RE = re.compile(r"^(?:(\d+):)?(\d{1,2}):(\d{2}(?:\.\d+)?)$")
FPS = 30000 / 1001


def parse_time(t: str) -> float:
    """'10:25' / '1:02:03' / '10:25.5' -> seconds."""
    m = TIME_RE.match(t.strip())
    if not m:
        raise ValueError(f"{t!r} is not a time like 10:25")
    h, mm, ss = int(m.group(1) or 0), int(m.group(2)), float(m.group(3))
    if mm >= 60 or ss >= 60:
        raise ValueError(f"{t!r}: minutes and seconds run 0-59")
    return h * 3600 + mm * 60 + ss


def fmt_time(sec: float) -> str:
    sec = max(0.0, sec)
    h, rem = divmod(int(round(sec)), 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def validate_marks(cams: dict, camera: str, marks: dict, durations: dict | None = None) -> list[str]:
    """Problems with a set of marks {ko1: (chapter, seconds), ...}; [] = fine."""
    probs = []
    chapters = (cams.get(camera) or {}).get("chapters") or []
    if not chapters:
        return [f"{camera} has no chapters in the source"]
    order = []
    for k in journey.MARKS:
        if k not in marks:
            probs.append(f"{k} is missing")
            continue
        ch, sec = marks[k]
        if ch not in chapters:
            probs.append(f"{k}: {ch} is not one of {camera}'s chapters")
            continue
        dur = (durations or {}).get((camera, ch))
        if dur and sec > dur + 0.5:
            probs.append(f"{k}: {fmt_time(sec)} is past the end of {ch} ({fmt_time(dur)})")
        order.append((k, chapters.index(ch), sec))
    for (ka, ca, sa), (kb, cb, sb) in zip(order, order[1:]):
        if (ca, sa) >= (cb, sb):
            probs.append(f"{kb} must come after {ka}")
    return probs


RANGES = {"r1": ("r1s", "r1e"), "r2": ("r2s", "r2e")}       # a run's stretches: start / end marks on one camera
RANGE_MARKS = tuple(k for pair in RANGES.values() for k in pair)
CLIP_DELIVERY = {"h1": {"match_time": 3, "word": "full game"}}   # a clip ships as one fixture, like the 1-minute clips


def validate_ranges(cams: dict, camera: str, marks: dict, need: int, durations: dict | None = None) -> list[str]:
    """Problems with a run's stretches {r1s: (chapter, seconds), r1e: ..., r2s: ...}; need = how many stretches."""
    chapters = (cams.get(camera) or {}).get("chapters") or []
    if not chapters:
        return [f"{camera} has no chapters in the source"]
    probs, spans = [], []
    for i, (name, (a, b)) in enumerate(RANGES.items()):
        have = [k for k in (a, b) if k in marks]
        if not have:
            if i < need:
                probs.append(f"stretch {i + 1} is missing")
            continue
        if len(have) == 1:
            probs.append(f"stretch {i + 1} needs both a start and an end")
            continue
        pts = []
        for k in (a, b):
            ch, sec = marks[k]
            if ch not in chapters:
                probs.append(f"stretch {i + 1}: {ch} is not one of {camera}'s chapters")
                break
            dur = (durations or {}).get((camera, ch))
            if dur and sec > dur + 0.5:
                probs.append(f"stretch {i + 1}: {fmt_time(sec)} is past the end of {ch} ({fmt_time(dur)})")
            pts.append((chapters.index(ch), sec))
        if len(pts) == 2:
            if pts[0] >= pts[1]:
                probs.append(f"stretch {i + 1}: the end must come after the start")
            spans.append(pts)
    if len(spans) == 2 and spans[1][0] < spans[0][1]:
        probs.append("stretch 2 must start after stretch 1 ends")
    return probs


def run_marks(s: Session, game: models.Game) -> tuple[str, dict]:
    """(camera, {h1: [[chapter, time], [chapter, time]], h2: ...}) -- the four whistles on a full or older game, the
    stretches on a sample (one or two) or a clip (one)."""
    marks = journey.active_marks(s, game)
    if game.role in ("sample", "clip"):
        need = 1
        by_cam: dict[str, dict] = {}
        for m in marks:
            if m.mark in RANGE_MARKS:
                by_cam.setdefault(m.camera, {})[m.mark] = m
        cam = next((c for c, got in by_cam.items() if "r1s" in got and "r1e" in got), None)
        if not cam:
            raise ValueError("mark the start and end of the stretch first")
        by = by_cam[cam]
        out = {}
        for h, (name, (a, b)) in zip(("h1", "h2"), RANGES.items()):
            if a in by and b in by and (game.role == "sample" or h == "h1"):
                out[h] = [[by[a].chapter, fmt_time(by[a].time_s)], [by[b].chapter, fmt_time(by[b].time_s)]]
        if len(out) < need:
            raise ValueError("mark the start and end of the stretch first")
        return cam, out
    cam = journey.marks_complete(marks)
    if not cam:
        raise ValueError("set all four phase marks first")
    by = {m.mark: m for m in marks if m.camera == cam}
    return cam, {"h1": [[by["ko1"].chapter, fmt_time(by["ko1"].time_s)], [by["ht"].chapter, fmt_time(by["ht"].time_s)]],
                 "h2": [[by["ko2"].chapter, fmt_time(by["ko2"].time_s)], [by["ft"].chapter, fmt_time(by["ft"].time_s)]]}


def copy_done(s: Session, game: models.Game) -> models.Run | None:
    for r in s.query(models.Run).filter_by(game_id=game.id, kind="ingest", state="done").order_by(models.Run.id.desc()):
        if (r.params or {}).get("mode") == "copy":
            return r
    return None


def source_block(s: Session, game: models.Game, src: models.Source) -> dict:
    """The box's `drive` block: where it reads chapter bytes from. A Drive game whose originals were already copied
    reads the S3 copy (in-region, no Drive quota); otherwise the source itself."""
    cp = copy_done(s, game) if src.kind == "drive" else None
    if cp and src.destination_bucket:
        return {"remote": "s3src", "kind": "s3", "root_path": f"{src.destination_bucket}/{src.destination_prefix}".rstrip("/"),
                "region": None, "from_copy": True}
    if src.kind == "drive":
        out = {"remote": src.drive_remote or "gdrive", "root_folder_id": src.drive_root_folder_id}
    else:
        out = {"remote": "s3src", "kind": "s3", "root_path": f"{src.s3_bucket}/{src.s3_prefix}".rstrip("/"),
               "region": src.s3_region}
        if src.s3_role_arn:
            out.update(role_arn=src.s3_role_arn, external_id=src.s3_external_id)
    if src.secret_ref and not src.secret_ref.startswith("ssm:"):
        out["secret_id"] = src.secret_ref
    return out


def copy_config(s: Session, game: models.Game) -> dict:
    """The config of a COPY run: the source's chapters -> the destination prefix, nothing cut."""
    src = runs.source_of(s, game)
    if not src:
        raise ValueError("connect a footage source first")
    if src.kind != "drive":
        raise ValueError("an S3 source is read where it is; there is nothing to copy")
    if not src.destination_bucket:
        raise ValueError("choose where the copy goes")
    return {"match": game.slug, "mode": "copy", "drive": source_block(s, game, src),
            "cams": {c: {"dir": v.get("dir", c), "chapters": list(v.get("chapters", []))} for c, v in (src.cams or {}).items()},
            "copy": {"bucket": src.destination_bucket, "prefix": src.destination_prefix},
            "source_root": "set-by-the-box", "work": "set-by-the-box",
            "lock": {"pending": "calibration"}, "marks": {"pending": "calibration"}, "reference": game.reference_camera or ""}


def build(s: Session, game: models.Game, *, done: list[str] | None = None, window_frames: int = 9000,
          overlap_frames: int = 900, pad_frames: int = 150) -> dict:
    src = runs.source_of(s, game)
    if not src:
        raise ValueError("connect a footage source first")
    cam, spans = run_marks(s, game)
    cal = runs.calibration_of(s, game, ready=True)
    if not cal or not cal.lock:
        raise ValueError("finish calibration first (the windows are cut on the frame-lock it sets)")
    cams = {c: {"dir": v.get("dir", c), "chapters": list(v.get("chapters", []))} for c, v in (src.cams or {}).items()}
    source = source_block(s, runs.home(s, game), src)
    ref = (cal.rig_template or {}).get("ref_cam") or game.reference_camera
    if not ref:
        raise ValueError("the calibration names no reference camera")
    cfg = {
        "match": game.slug,
        "reference": ref,
        "drive": source,
        "source_root": "set-by-the-box",
        "work": "set-by-the-box",
        "cams": cams,
        "lock": cal.lock,
        "marks": {"camera": cam, **spans},
        "window_frames": window_frames,
        "overlap_frames": overlap_frames,
        "pad_frames": pad_frames,
    }
    if done or game.done_matches:
        cfg["done"] = list(done or game.done_matches)
    if game.role == "clip":
        cfg["delivery"] = CLIP_DELIVERY
    return cfg
