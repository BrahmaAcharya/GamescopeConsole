"""Parse a unit's run_clip log into step runs (pure).

    [2026-09-29 08:56:53] STEP 9a [gpu] export tracklets + warm the position cache (missing)
    [2026-09-29 08:59:32] STEP 9a done
    [2026-09-29 09:04:26] STEP 9a [gpu] export tracklets + warm the position cache (stale)     <- the 2nd run of 9a
    [2026-09-29 08:52:05] SCOPE DONE (...)

The box clock is UTC. Lines are often written twice (the worker tees run_clip's output): exact repeats are folded.
A step that loops (9a -> 9a2 -> 7a2 -> 9a ...) gets seq 1, 2, ...
"""
from __future__ import annotations

import datetime as dt
import re

LINE = re.compile(r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\] STEP (\S+) (.*)$")
SCOPE = re.compile(r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\] (SCOPE DONE|ALL DONE|DONE)\b")


def ts(s: str) -> dt.datetime:
    return dt.datetime.strptime(s, "%Y-%m-%d %H:%M:%S").replace(tzinfo=dt.timezone.utc)


def parse(text: str) -> list[dict]:
    """[{step, seq, state, started, ended}] in order. state: done | failed | running."""
    runs: list[dict] = []
    open_: dict[str, dict] = {}
    seq: dict[str, int] = {}
    prev = None
    for line in text.splitlines():
        if line == prev:
            continue
        prev = line
        m = LINE.match(line)
        if not m:
            continue
        t, step, rest = ts(m.group(1)), m.group(2), m.group(3)
        if rest.startswith("done"):
            r = open_.pop(step, None)
            if r:
                r["ended"], r["state"] = t, "done"
            continue
        if rest.startswith("FAILED") or rest.startswith("failed"):
            r = open_.pop(step, None)
            if r:
                r["ended"], r["state"] = t, "failed"
            else:
                seq[step] = seq.get(step, 0) + 1
                runs.append({"step": step, "seq": seq[step], "state": "failed", "started": t, "ended": t})
            continue
        if rest.startswith("[") or rest.startswith("ran "):
            if step in open_:                 # a restart without a 'done' (an interrupted attempt): close it
                open_[step]["state"] = "failed"
                open_[step]["ended"] = t
                open_.pop(step)
            seq[step] = seq.get(step, 0) + 1
            r = {"step": step, "seq": seq[step], "state": "running", "started": t, "ended": None}
            runs.append(r)
            open_[step] = r
    return runs


def tail(text: str, n: int = 30) -> str:
    lines, prev = [], None
    for line in text.splitlines():
        if line != prev:
            lines.append(line)
        prev = line
    return "\n".join(lines[-n:])


BOX_LINE = re.compile(r"^\[(ingest|deliver) (\d\d:\d\d:\d\d)\] (.*)$")
# rclone --stats-one-line: "1.234 GiB / 11.900 GiB, 10%, 85.1 MiB/s, ETA 2m3s"
RCLONE_STATS = re.compile(r"[\d.]+ [KMGT]i?B / [\d.]+ [KMGT]i?B, \d+%, [\d.]+ [KMGT]i?B/s, ETA \S+")

INGEST_MARKERS = [
    ("census", ("census", "Drive token", "a listing")),
    ("copy", ("copy", "fetch", "mirror")),
    ("cut", ("halves", "windows", "census + plan + halves")),
    ("push", ("push to the hub",)),
    ("queue", ("enqueue",)),
    ("videos", ("videos:", "720p")),
]


def box_progress(text: str, kind: str = "ingest") -> dict:
    """Stage + milestones from an ingest / delivery box log ("[ingest 08:12:44] census + plan ...")."""
    milestones, stage, ended, failed = [], None, False, None
    transfer = None
    for line in text.splitlines():
        m = BOX_LINE.match(line)
        if not m:
            s = line.strip()
            if s.startswith("copy ") or s.startswith("sample ") or s.startswith("pushed "):
                milestones.append({"t": "", "msg": s[:240]})
            elif RCLONE_STATS.search(s):
                transfer = RCLONE_STATS.search(s).group(0)
            continue
        msg = m.group(3)
        milestones.append({"t": m.group(2), "msg": msg[:240]})
        low = msg.lower()
        if kind == "ingest":
            if low.startswith("prep:"):            # the calibration prep box (CV calib_prep.say)
                rest = low[5:].strip()
                if rest.startswith("kit colours"):
                    stage = "kits"
                elif rest.startswith("anti-wobble"):
                    stage = "sway"
                elif rest.startswith("boxes"):
                    stage = "boxes"
                elif rest.startswith(("pack", "done")):
                    stage = "pack"
                elif stage in (None, "census", "fetch"):
                    stage = "fetch"
            elif low.startswith("copy:"):
                stage = "copy"
            elif low.startswith("sample:"):
                stage = "cut"
            elif "plan only" in low:
                stage = "census"
            elif low.startswith("census + plan + halves"):
                stage = "cut"
            elif low.startswith("push to the hub"):
                stage = "push"
            elif low.startswith("enqueue"):
                stage = "queue"
            elif low.startswith("videos:"):
                stage = "videos"
            elif "drive token" in low or low.startswith("rig bundle") or low.startswith("match "):
                stage = stage or "census"
            elif low.startswith("copy") or "copying" in low:
                stage = "copy"
        else:
            if low.startswith("proxies:"):
                stage = "proxies"
            elif low.startswith("data:"):
                stage = "data"
            elif low.startswith("upload"):
                stage = "upload"
            elif low.startswith("match "):
                stage = stage or "plan"
        if low.startswith("exit "):
            code = low.split()[1] if len(low.split()) > 1 else "?"
            ended = True
            if code != "0":
                failed = f"exited with code {code}"
        if "videos failed" in low:
            failed = failed or None
    done_flags = {"ingest_done": any("INGEST DONE" in x["msg"] for x in milestones),
                  "videos_done": any("VIDEOS DONE" in x["msg"] for x in milestones),
                  "plan_only_done": any("PLAN ONLY done" in x["msg"] for x in milestones),
                  "copy_done": any("COPY DONE" in x["msg"] for x in milestones),
                  "sample_done": any("SAMPLE DONE" in x["msg"] for x in milestones),
                  "prep_done": any("PREP DONE" in x["msg"] for x in milestones),
                  "delivery_done": any("DELIVERY DONE" in x["msg"] for x in milestones)}
    copy = [x["msg"] for x in milestones if x["msg"].startswith("copy ") and " GB in " in x["msg"]]
    if copy:
        done_flags["copy_last"] = copy[-1]
        done_flags["files_copied"] = len(copy)
    if transfer:
        done_flags["transfer"] = transfer
    return {"stage": stage, "ended": ended, "failed": failed, "milestones": milestones[-60:], **done_flags}
