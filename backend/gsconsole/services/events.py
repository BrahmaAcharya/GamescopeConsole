"""Verify events (events thread 3, 8 Oct 2026; the user's five decisions in CV docs/EVENTS_THREAD_PROMPT.md § THREAD 3):
the goals the events layer found, judged in the app -- the scorer, the assist, not a goal -- and applied to the
delivered data as its next version.

WHAT A GOAL SHOWS. The newest data zip of each part (fetch_clip.latest_zip, cached beside the Slice's zips) is read
with the confirm page's own logic (pipeline/events_hitl.world_view over the zip's events/): the goals in match order,
the running score, the machine's scorer / assist / alternatives / confidence. Each goal's media is built ON DEMAND on
the app's disk, warmed in match order when the tab opens (card 1 first), and kept there (it outlives the hub's 30
days):
  * the GOAL CAMERA's 720p -- the camera whose measured centre (the zip's calib/<cam>/camera_pose.json) is nearest the
    goal the scoring side attacks -- cut from the hub's proxy (fetch_clip.cut_camera, its own sparse mirrors, never the
    Slice's: RangeMirror has no file lock) and re-encoded with the HALF FRAME burned into every frame, strike - 3 s ->
    arrival + 1 s (no strike seen: arrival - 6 s);
  * the 4K CLOSE-UP the operator asks for by clicking the zoom point on the 720p: that camera's own 4K over
    strike - 1 s .. arrival + 1 s on the window worlds' measured lock (the 4K slice's lock + mirror code, its own
    mirrors), cropped to 1280x720 around the point, the half frame burned in, H.264 (the 4K source is HEVC: no browser
    plays it);
  * the square-on CROPS of the machine's candidates (scorer, assist, alternatives -- delivered players) through the
    Review's own machinery (hitl_queue.side_detail over the pulled window worlds) -- each box with the detection a
    Review mark would land on.

VERDICTS live in the database (models.EventVerdict: the events_hitl schema, `by` = the operator's own name, nothing
deleted). A verdict keys on the GOAL (id + arrival; a rebuilt goal is matched within +-150 f, one to one), never a
derived row. A card may also name a body the roster lacks (an opt-in Review mark: it rides the next Review re-run).

APPLY is a button that shows the diff first (decision 3): a PREVIEW job re-events each part's newest zip with the
part's verdicts (CV pipeline/events_reship.py: no windows, no fleet; a changed score chains into the next part) and
lists every events.csv row that changed -- rows inside a judged goal's span (30 s before its arrival to the kick-off)
green, any other row red (the app's code is not the code that built the zip: drift), which blocks the upload until
the operator confirms. APPLY then writes the hub's verdict file (<match>/events_hitl/<match>_<part>.json: every later
fleet build of that part reads it) and puts each new zip as the next free version -- refused while a re-run or a data
unit of the game is live, and re-checked just before the put (a data unit fixes its version at enqueue).

THE SURVIVAL CHECK: a live verdict is CARRIED by a zip when its events_meta lists the goal under attribution.hitl
applied (a not-a-goal under not_goal_pass_a) and the row says what the verdict says. The tab shows it per goal; Ship
refuses a part whose newest zip does not carry every live verdict.
"""
from __future__ import annotations

import collections
import copy
import csv
import datetime as dt
import io
import itertools
import json
import logging
import os
import queue
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy.orm import Session

from .. import config, cv, models

log = logging.getLogger("gsconsole.events")

LEAD_F = 90              # the goal clip opens 3 s before the strike (the user's rule, events-2h)
TAIL_F = 30              # ... and runs 1 s past the arrival in the mouth
NO_STRIKE_F = 180        # no strike seen: 6 s before the arrival
MAX_CLIP_F = 600         # 20 s at most
K4_LEAD_F = 30           # the 4K close-up: strike - 1 s ...
K4_MAX_F = 450           # ... at most 15 s
ZONE_BACK_F = 900        # a verdict touches the rows from 30 s before its arrival (the assist lookback) ...
ZONE_AFTER_F = 30        # ... to 1 s past the kick-off
CROPS_N = 8
MAX_CANDIDATES = 6
ZOOMS = {3: (1280, 720), 2: (1920, 1080)}     # 3x = native 4K pixels; 2x = a wider look, scaled
OUT_SIZE = (1280, 720)
LOG_LINES = 300


class EventsError(RuntimeError):
    """One line for the operator."""


class Busy(RuntimeError):
    pass


def root() -> Path:
    p = config.data_dir() / "events"
    p.mkdir(parents=True, exist_ok=True)
    return p


def media_dir(slug: str, half: str, eid: str) -> Path:
    return root() / slug / "media" / half / eid


def _safe(name: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_.\-]+", str(name or "")) or ".." in str(name):
        raise EventsError(f"not a plain name: {name!r}")
    return str(name)


def _write_json(p: Path, doc) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + f".{secrets.token_hex(4)}.tmp")
    tmp.write_text(json.dumps(doc, indent=1, default=str), encoding="utf-8")
    os.replace(tmp, p)


def _read_json(p: Path):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


# ── the newest zip of each part, read as the confirm page reads a world ────────────────────────

_ZLOCK = threading.Lock()
_VIEWS: dict = {}
_VLOCK = threading.Lock()


def zip_local(store, match: str, key: str) -> Path:
    """The zip on the app's disk, beside the Slice's cached zips (cache/<match>/<name>); downloaded whole when absent
    or of another size, through a temporary name (a slice reading it never sees half a file)."""
    p = config.slice_work_dir() / "cache" / match / Path(key).name
    with _ZLOCK:
        want = store.size(key)
        if want is None:
            raise FileNotFoundError(f"{key} is not in the hub")
        if p.exists() and p.stat().st_size == want:
            return p
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + f".{secrets.token_hex(4)}.part")
        try:
            if not store.get_file(key, tmp):
                raise FileNotFoundError(f"{key} vanished from the hub while fetching it")
            os.replace(tmp, p)
        finally:
            tmp.unlink(missing_ok=True)
    return p


_XLOCK = threading.Lock()


def _extract(zpath: Path, vdir: Path) -> None:
    """events/*, meta.json, global_players.csv and calib/ (dims + camera poses) of a zip -> vdir (atomic). One at a
    time: the page's poll and an apply's read-back meet on a new version (found in the preview: the second rename
    failed onto the folder the first had just put in place)."""
    with _XLOCK:
        if (vdir / ".done").exists():
            return
        _extract_locked(zpath, vdir)


def _extract_locked(zpath: Path, vdir: Path) -> None:
    tmp = vdir.with_name(vdir.name + f".{secrets.token_hex(4)}.tmp")
    tmp.mkdir(parents=True)
    try:
        with zipfile.ZipFile(zpath) as z:
            for info in z.infolist():
                n = info.filename
                if n.endswith("/"):
                    continue
                if n.startswith("events/"):
                    dst = tmp / n[len("events/"):]
                elif n in ("meta.json", "global_players.csv") or (n.startswith("calib/") and n.endswith(".json")):
                    dst = tmp / "zip" / n
                else:
                    continue
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(z.read(info))
        (tmp / ".done").write_text(zpath.name, encoding="utf-8")
        if vdir.exists():
            shutil.rmtree(vdir, ignore_errors=True)
        os.replace(tmp, vdir)
    finally:
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)


@dataclass
class HalfView:
    phase: str
    key: str | None = None
    name: str | None = None
    version: int | None = None
    dir: Path | None = None
    status: str = "missing"            # ok | no-events | missing | error
    message: str = ""
    view: dict = field(default_factory=dict)
    meta: dict = field(default_factory=dict)          # the zip's meta.json
    events_meta: dict = field(default_factory=dict)
    rows: list = field(default_factory=list)          # the zip's raw goal rows (events.csv)
    players: dict = field(default_factory=dict)       # gid -> roster row
    poses: dict = field(default_factory=dict)         # cam -> [x, y, z]


def _zip_version(key) -> int | None:
    m = re.search(r"_data_v(\d+)\.zip$", str(key or ""))
    return int(m.group(1)) if m else None


def half_view(store, match: str, phase: str) -> HalfView:
    """The newest zip of a part, extracted once per version and read with events_hitl.world_view."""
    fc, eh = cv.mod("fetch_clip"), cv.mod("events_hitl")
    hv = HalfView(phase=phase)
    try:
        hv.key = fc.latest_zip(store, match, phase)
    except FileNotFoundError:
        hv.status, hv.message = "missing", f"no {match}_{phase} data zip in the hub yet"
        return hv
    hv.name, hv.version = Path(hv.key).name, _zip_version(hv.key)
    mk = (match, phase, hv.name)
    with _VLOCK:
        hit = _VIEWS.get(mk)
    if hit is not None:
        return hit
    zpath = zip_local(store, match, hv.key)
    vdir = root() / match / phase / f"v{hv.version}"
    _extract(zpath, vdir)
    hv.dir = vdir
    hv.meta = _read_json(vdir / "zip" / "meta.json") or {}
    if not (vdir / "events.csv").exists():
        hv.status = "no-events"
        hv.message = (f"{hv.name} carries no events/ (built before the events layer) -- rebuild the part's data "
                      "before its goals can be verified")
    else:
        hv.view = eh.world_view(vdir)
        hv.status = "ok" if hv.view.get("status") == "ok" else "error"
        hv.message = hv.view.get("message", "")
        hv.events_meta = _read_json(vdir / "events_meta.json") or {}
        ev = eh.load_events(vdir)
        hv.rows = [r for r in ev.get("rows", []) if r["type"] == "goal"]
    pp = vdir / "zip" / "global_players.csv"
    if pp.exists():
        with open(pp, newline="", encoding="utf-8-sig") as fh:
            hv.players = {r["gid"]: r for r in csv.DictReader(fh)}
    for p in (vdir / "zip" / "calib").glob("*/camera_pose.json"):
        c = (_read_json(p) or {}).get("C")
        if isinstance(c, list) and len(c) >= 2:
            hv.poses[p.parent.name] = [float(x) for x in c]
    with _VLOCK:
        _VIEWS[mk] = hv
    return hv


def hub_for(env, cs):
    from . import slices
    return slices.hub_for(env, cs)


def plans_or_404(s: Session, game: models.Game) -> list:
    from . import slices
    plans = slices.plans_of(s, game)
    if plans is None:
        raise LookupError(slices.no_plan(s, game))
    return plans


def phases(plans: list) -> list:
    return list(cv.mod("match_deliver").half_clock(plans))


# ── verdicts ───────────────────────────────────────────────────────────────────────────────────

def live(s: Session, game: models.Game, half: str | None = None) -> list:
    q = s.query(models.EventVerdict).filter_by(game_id=game.id, superseded=False)
    if half:
        q = q.filter_by(half=half)
    return q.order_by(models.EventVerdict.id).all()


def at_text(v: models.EventVerdict) -> str:
    """The verdict's time as the zip's rows quote it ('HITL verdict <id> (id) by <by> at <at>'): an imported verdict
    keeps its file's own text, a console one is UTC to the second -- never re-rendered, or a re-ship would rewrite
    the row of a verdict it already carries."""
    t = (v.extra or {}).get("at_text")
    if t:
        return str(t)
    return v.at.astimezone(dt.timezone.utc).isoformat(timespec="seconds") if v.at else ""


def vdict(v: models.EventVerdict) -> dict:
    """A verdict in the events_hitl file's schema."""
    d = {"scorer": v.scorer or "", "assist": v.assist or "", "note": v.note or "", "by": v.by or "",
         "at": at_text(v), "type": v.type or "goal", "m_key": v.m_key}
    if v.not_goal:
        d["not_goal"] = True
    return d


def public(v: models.EventVerdict | None) -> dict | None:
    if v is None:
        return None
    x = v.extra or {}
    return {"id": v.id, "event_id": v.event_id, "half": v.half, "m_key": v.m_key, "scorer": v.scorer,
            "assist": v.assist, "note": v.note, "not_goal": v.not_goal, "by": v.by,
            "at": v.at.isoformat() if v.at else None, "zip_version": v.zip_version,
            "applied_version": v.applied_version, "watched": x.get("watched"), "imported": bool(x.get("imported")),
            "marks": x.get("marks") or [], "superseded": v.superseded}


def doc_for(s: Session, game: models.Game, half: str) -> dict:
    return {"version": 1, "world": f"{game.slug}_{half}",
            "verdicts": {v.event_id: vdict(v) for v in live(s, game, half)}}


def assign(rows: list, vs: list) -> dict:
    """{goal row id: verdict row} one to one (events_hitl.assign_verdicts: ids first, then the nearest arrival)."""
    eh = cv.mod("events_hitl")
    by = {v.event_id: v for v in vs}
    got = eh.assign_verdicts([{"id": r["id"], "type": "goal", "m_key": r["m_key"]} for r in rows],
                             {v.event_id: vdict(v) for v in vs})
    return {rid: by[vid] for rid, (vid, _v, _how) in got.items()}


def carries(hv: HalfView, v: models.EventVerdict, row: dict | None) -> bool:
    """Does the part's zip carry THIS verdict? Its goal listed as applied (a not-a-goal: listed as applied in pass A,
    no goal left within +-150 f), the row reading what the verdict says and naming the verdict itself (pass B writes
    'by <by> at <at>' into the goal's detail: an answer edited since -- a new note -- is not carried yet)."""
    eh = cv.mod("events_hitl")
    h = ((hv.events_meta.get("attribution") or {}).get("hitl")) or {}
    if v.not_goal:
        near = [r for r in hv.rows if r["m_key"] is not None and v.m_key is not None
                and abs(r["m_key"] - v.m_key) <= eh.MATCH_TOL]
        return v.event_id in (h.get("not_goal_pass_a") or []) and not near
    if row is None or row["id"] not in (h.get("applied") or []) or row.get("confirmed") != "user":
        return False
    if v.scorer:
        want = eh.canon(v.scorer)
        if (row.get("player") or "") != ("" if want == "unknown" else want):
            return False
    if v.assist:
        want = eh.canon(v.assist)
        if (row.get("player2") or "") != ("" if want in ("unknown", "none") else want):
            return False
    return f"by {v.by or '?'} at {at_text(v) or '?'}" in (row.get("detail") or "")


def state_of(hv: HalfView, v: models.EventVerdict | None, row: dict | None) -> str:
    """open | carried | to_apply | lost (applied once, missing from the newest zip)."""
    if v is None:
        return "open"
    if hv.status == "ok" and carries(hv, v, row):
        return "carried"
    if v.applied_version is not None and hv.version is not None and hv.version > v.applied_version:
        return "lost"
    return "to_apply"


def adopt_applied(s: Session, game: models.Game, hv: HalfView) -> None:
    """A live verdict the newest zip carries but the database does not know as applied (made by hand on the laptop,
    or imported) gets that zip's version."""
    if hv.status != "ok":
        return
    vs = live(s, game, hv.phase)
    a = assign(hv.rows, [v for v in vs if not v.not_goal])
    row_of = {v.id: next((r for r in hv.rows if r["id"] == rid), None) for rid, v in a.items()}
    for v in vs:
        if v.applied_version is None and carries(hv, v, row_of.get(v.id)):
            v.applied_version = hv.version


def survival(s: Session, game: models.Game, hv: HalfView) -> list:
    """The live verdicts of the part the zip does NOT carry: [{event_id, why}]."""
    vs = live(s, game, hv.phase)
    if not vs:
        return []
    if hv.status != "ok":
        return [{"event_id": v.event_id, "why": hv.message or "the zip has no events"} for v in vs]
    a = assign(hv.rows, [v for v in vs if not v.not_goal])
    row_of = {v.id: next((r for r in hv.rows if r["id"] == rid), None) for rid, v in a.items()}
    out = []
    for v in vs:
        if carries(hv, v, row_of.get(v.id)):
            continue
        why = ("applied to v%s, missing from this newer zip" % v.applied_version) if v.applied_version is not None \
            else "saved, not applied yet"
        out.append({"event_id": v.event_id, "why": why})
    return out


def ship_check(s: Session, game: models.Game, store, half: str) -> None:
    """Ship refuses a part whose newest zip does not carry every live verdict (EventsError with the list)."""
    if not live(s, game, half):
        return
    hv = half_view(store, game.slug, half)
    miss = survival(s, game, hv)
    if miss:
        lines = "; ".join(f"{m['event_id']} ({m['why']})" for m in miss[:6])
        raise EventsError(f"the newest {half} dataset ({hv.name or 'none'}) does not carry {len(miss)} event "
                          f"verdict(s): {lines} -- apply them on the Verify tab first")


# ── the list and the card ──────────────────────────────────────────────────────────────────────

def _goal_meta(hv: HalfView, gid: str) -> dict:
    for g in ((hv.events_meta.get("attribution") or {}).get("goals") or []):
        if g.get("id") == gid:
            return g
    return {}


def strike_of(hv: HalfView, card: dict) -> int | None:
    g = _goal_meta(hv, card["id"])
    st = g.get("strike")
    if isinstance(st, (int, float)):
        return int(st)
    ms, mk = card.get("m_start"), card.get("m_key")
    return int(ms) if ms is not None and mk is not None and ms < mk else None


def clip_span(strike, arrival: int, length: int | None) -> tuple[int, int]:
    """[f0, f1) of the goal clip: strike - 3 s -> arrival + 1 s (no strike: arrival - 6 s), at most 20 s."""
    f1 = arrival + TAIL_F + 1
    f0 = (strike - LEAD_F) if strike is not None else (arrival - NO_STRIKE_F)
    f0 = max(0, max(f0, f1 - MAX_CLIP_F))
    if length:
        f1 = min(f1, int(length))
    return f0, f1


def k4_span(strike, arrival: int, at: int | None, length: int | None) -> tuple[int, int]:
    """[f0, f1) of the 4K close-up: strike - 1 s .. arrival + 1 s, widened to hold the clicked frame +- 1 s, at most
    15 s (kept around the clicked frame)."""
    a = (strike if strike is not None else arrival - NO_STRIKE_F // 2) - K4_LEAD_F
    b = arrival + TAIL_F + 1
    if at is not None:
        a, b = min(a, at - 30), max(b, at + 31)
    if b - a > K4_MAX_F:
        c = at if at is not None else (a + b) // 2
        a, b = c - K4_MAX_F // 2, c + K4_MAX_F // 2
    a = max(0, a)
    if length:
        b = min(b, int(length))
    return a, b


def goal_camera(hv: HalfView, card: dict) -> tuple[str | None, str]:
    """The camera whose measured centre is nearest the goal the scoring side attacks (the events' attack directions;
    else the end the ball arrived at). -> (camera, why)."""
    if not hv.poses:
        return None, "the zip carries no camera poses"
    att = (hv.events_meta.get("attack") or {}).get(card.get("team") or "")
    dims = hv.events_meta.get("dims") or hv.meta.get("pitch_dims_m") or {}
    L = float(dims.get("length") or 105.0)
    if att in ("+y", "-y"):
        gy, how = (L if att == "+y" else 0.0), f"{card.get('team')} attacks {att}"
    else:
        xy = card.get("xy") or []
        y = xy[1] if len(xy) > 1 and xy[1] is not None else None
        if y is None:
            return sorted(hv.poses)[0], "no attack direction nor arrival point: the first camera"
        gy, how = (L if y > L / 2 else 0.0), "the end the ball arrived at"
    cam = min(hv.poses, key=lambda c: (hv.poses[c][0] ** 2 + (hv.poses[c][1] - gy) ** 2, c))
    d = ((hv.poses[cam][0]) ** 2 + (hv.poses[cam][1] - gy) ** 2) ** 0.5
    return cam, f"nearest the y={gy:g} goal ({how}): {d:.0f} m from its centre"


def source_lines(plans: list, phase: str, cams: list, strike, arrival) -> dict:
    """CV ein16-events-6 (the user: "the original camera's file name and timestamp"): per camera the recording file and
    the time in it at the strike and the arrival, from the run's own clock (CV pipeline/video_sources.py), e.g.
    {"camera_02": "GX020026.MP4 · strike 4:03.1 · arrival 4:05.5"}. {} when the CV checkout predates it or the plans
    give no clock; a camera with no file at those frames is left out."""
    try:
        vs = cv.mod("video_sources")
        doc = vs.build(plans, phase)
    except Exception:                  # noqa: BLE001 -- an older CV, plans without halves: the card just lacks the line
        return {}
    out = {}
    for cam in cams:
        a = vs.locate(doc, cam, int(arrival)) if arrival is not None else None
        s = vs.locate(doc, cam, int(strike)) if strike is not None else None
        if a and s and a[0] == s[0]:
            out[cam] = f"{a[0]} · strike {vs.clock_text(s[1])} · arrival {vs.clock_text(a[1])}"
        elif a or s:
            out[cam] = " · ".join(f"{w} {x[0]} {vs.clock_text(x[1])}" for w, x in (("strike", s), ("arrival", a)) if x)
    return out


def _length(plans: list, phase: str) -> int:
    h0, h1 = cv.mod("match_deliver").half_clock(plans)[phase]
    return h1 - h0


def _snapshot(card: dict, hv: HalfView) -> dict:
    keep = ("id", "team", "m_key", "m_start", "m_end", "ref", "player", "player2", "confidence", "grade", "xy")
    return {**{k: card.get(k) for k in keep}, "half": hv.phase, "zip": hv.name, "strike": strike_of(hv, card)}


def match_view(s: Session, game: models.Game, store, plans: list) -> dict:
    """Every part's goals in match order with the running score and each goal's verdict state; adopts verdicts a zip
    already carries; writes the summary the journey reads."""
    from . import slices
    eh = cv.mod("events_hitl")
    role = slices.effective_role(s, game, plans)
    halves, goals = [], []
    machine_end = None
    for ph in phases(plans):
        label, _w = slices.part_label(role, ph)
        hv = half_view(store, game.slug, ph)
        adopt_applied(s, game, hv)
        vs = live(s, game, ph)
        fps = (hv.view or {}).get("fps") or cv.mod("fetch_clip").FPS
        hrow = {"phase": ph, "label": label, "zip": {"name": hv.name, "version": hv.version}, "status": hv.status,
                "message": hv.message, "fps": fps, "goals": 0, "judged": 0, "to_apply": 0, "lost": 0,
                "score_start": None, "score_end": None,
                "orphans": [public(v) for v in vs if not v.not_goal]}     # replaced below when the zip has goals
        if hv.status == "ok":
            m = hv.view.get("meta") or {}
            hrow["score_start"], hrow["score_end"] = m.get("score_start"), m.get("score_end")
            machine_end = m.get("score_machine") or machine_end
            a = assign(hv.rows, [v for v in vs if not v.not_goal])
            held = {v.id for v in a.values()}
            hrow["orphans"] = [public(v) for v in vs if not v.not_goal and v.id not in held]
            for c in hv.view.get("goals", []):
                v = a.get(c["id"])
                row = next((r for r in hv.rows if r["id"] == c["id"]), None)
                st = state_of(hv, v, row)
                before = dict(c["score_after"])
                if c["team"] in before:
                    before[c["team"]] -= 1
                g = _goal_meta(hv, c["id"])
                goals.append({"half": ph, "label": label, "id": c["id"], "m_key": c["m_key"], "m_start": c["m_start"],
                              "m_end": c["m_end"], "clock": eh.fmt_time(c["m_key"], fps), "team": c["team"],
                              "score_before": before, "score_after": c["score_after"],
                              "machine": {"scorer": g.get("machine_scorer", c["player"]),
                                          "assist": g.get("machine_assist", c["player2"]),
                                          "confidence": g.get("machine_confidence", c["confidence"])},
                              "shipped": {"scorer": (row or {}).get("player", ""),
                                          "assist": (row or {}).get("player2", ""),
                                          "confirmed": (row or {}).get("confirmed", "")},
                              "state": st, "verdict": public(v), "not_goal_gone": False})
                hrow["goals"] += 1
                hrow["judged"] += bool(v)
                hrow["to_apply"] += st == "to_apply"
                hrow["lost"] += st == "lost"
        # a not-a-goal the zip applied: its goal is gone from the zip -- listed from the verdict's snapshot
        for v in vs:
            if not v.not_goal:
                continue
            if any(g["verdict"] and g["verdict"]["id"] == v.id for g in goals):
                continue
            st = state_of(hv, v, None)
            snap = (v.extra or {}).get("goal") or {}
            goals.append({"half": ph, "label": label, "id": v.event_id, "m_key": v.m_key,
                          "m_start": snap.get("m_start"), "m_end": snap.get("m_end"),
                          "clock": eh.fmt_time(v.m_key, fps), "team": snap.get("team", ""),
                          "score_before": None, "score_after": None,
                          "machine": {"scorer": snap.get("player", ""), "assist": snap.get("player2", ""),
                                      "confidence": snap.get("confidence", "")},
                          "shipped": None, "state": st, "verdict": public(v), "not_goal_gone": True})
            hrow["judged"] += 1
            hrow["to_apply"] += st == "to_apply"
            hrow["lost"] += st == "lost"
        halves.append(hrow)
    order = {h["phase"]: i for i, h in enumerate(halves)}
    goals.sort(key=lambda g: (order.get(g["half"], 99), g["m_key"] if g["m_key"] is not None else -1))
    for i, g in enumerate(goals):
        g["n"] = i + 1
    summary = {"at": models.now().isoformat(), "goals": len([g for g in goals if not g["not_goal_gone"]]),
               "judged": sum(h["judged"] for h in halves), "to_apply": sum(h["to_apply"] for h in halves),
               "lost": sum(h["lost"] for h in halves),
               "halves": {h["phase"]: {"version": h["zip"]["version"], "goals": h["goals"], "status": h["status"]}
                          for h in halves}}
    try:
        _write_json(root() / game.slug / "summary.json", summary)
    except OSError:
        pass
    return {"match": game.slug, "role": role, "halves": halves, "goals": goals, "score_machine": machine_end,
            "summary": summary}


def summary_of(slug: str) -> dict | None:
    return _read_json(root() / slug / "summary.json")


def find_goal(hv: HalfView, eid: str) -> dict | None:
    return next((c for c in (hv.view or {}).get("goals", []) if c["id"] == eid), None)


def card_view(s: Session, game: models.Game, store, plans: list, half: str, eid: str) -> dict:
    eh = cv.mod("events_hitl")
    from . import slices
    hv = half_view(store, game.slug, half)
    c = find_goal(hv, eid) if hv.status == "ok" else None
    vs = live(s, game, half)
    v = None
    if c is not None:
        v = assign(hv.rows, [x for x in vs if not x.not_goal]).get(eid)
        if v is None:
            v = next((x for x in vs if x.not_goal and x.event_id == eid), None)
    else:
        v = next((x for x in vs if x.event_id == eid), None)
        if v is None:
            raise LookupError(f"{eid} is not a goal of the newest {half} zip ({hv.name}) -- reload the tab")
        snap = (v.extra or {}).get("goal") or {}
        c = {**snap, "id": eid, "type": "goal", "scorer_options": [], "assist_options": [], "hints": [],
             "detail": "", "alternatives": "", "gone": True}
    row = next((r for r in hv.rows if r["id"] == eid), None)
    fps = (hv.view or {}).get("fps") or cv.mod("fetch_clip").FPS
    L = _length(plans, half)
    strike = strike_of(hv, c) if not c.get("gone") else c.get("strike")
    arrival = int(c["m_key"])
    f0, f1 = clip_span(strike, arrival, L)
    cam, why = goal_camera(hv, c)
    hist = s.query(models.EventVerdict).filter_by(game_id=game.id, half=half, event_id=eid) \
        .order_by(models.EventVerdict.id.desc()).limit(20).all()
    role = slices.effective_role(s, game, plans)
    label, _w = slices.part_label(role, half)
    k0, k1 = k4_span(strike, arrival, None, L)
    return {"half": half, "label": label, "id": eid, "zip": {"name": hv.name, "version": hv.version}, "card": c,
            "machine": _goal_meta(hv, eid), "row": row, "fps": fps, "strike": strike, "arrival": arrival,
            "kickoff": c.get("m_end"), "clock": eh.fmt_time(arrival, fps),
            "strike_clock": eh.fmt_time(strike, fps) if strike is not None else None,
            "clip_span": [f0, f1], "k4_span": [k0, k1], "verdict": public(v),
            "state": state_of(hv, v, row) if not c.get("gone") else state_of(hv, v, None),
            "history": [public(x) for x in hist if v is None or x.id != v.id],
            "cams": sorted(plans[0].get("offsets") or {}), "goal_cam": cam, "goal_cam_why": why,
            "source": source_lines(plans, half, sorted(plans[0].get("offsets") or {}), strike, arrival),
            "team_display": hv.meta.get("team_display") or {},
            "media": media_state(game.slug, half, eid),
            "scrubviz_frame": max(0, (strike if strike is not None else arrival) - LEAD_F),
            "slice720": {"phase": half, "from_f": max(0, f0 - 150), "to_f": min(L, f1 + 150)},
            "slice4k": {"phase": half, "camera": cam, "from_f": f0, "to_f": f1}}


# ── saving a verdict ───────────────────────────────────────────────────────────────────────────

def save(s: Session, game: models.Game, store, half: str, eid: str, body: dict, actor: str | None) -> dict:
    """Validate (events_hitl.clean_verdict on the goal's team), supersede the goal's live verdict, add the new one;
    an opt-in Review mark names a body the roster lacks. -> the new verdict."""
    eh = cv.mod("events_hitl")
    by = str(body.get("by") or "").strip()
    if not by or len(by) > 120:
        raise EventsError("say who is answering (your name, at the top of the tab) -- it is recorded on the verdict")
    hv = half_view(store, game.slug, half)
    c = find_goal(hv, eid) if hv.status == "ok" else None
    vs = live(s, game, half)
    old = []
    if c is None:
        prev = [x for x in vs if x.event_id == eid]
        if not prev:
            raise EventsError(f"{eid} is not a goal of the newest {half} zip ({hv.name}) -- reload the tab")
        c = {**((prev[-1].extra or {}).get("goal") or {}), "id": eid}
        old = prev
    else:
        cur = assign(hv.rows, [x for x in vs if not x.not_goal]).get(eid)
        old = [x for x in vs if x.event_id == eid or (cur is not None and x.id == cur.id)]
    try:
        clean = eh.clean_verdict({k: body.get(k) for k in ("scorer", "assist", "note", "not_goal")},
                                 {"team": c.get("team") or ""})
    except eh.VerdictError as e:
        raise EventsError(str(e)) from e
    marks = []
    nb = body.get("name_body")
    if nb and not clean.get("not_goal"):
        marks = _name_body(s, game, half, eid, clean, nb, actor)
    for x in old:
        x.superseded = True
    extra = {"watched": bool(body.get("watched")), "goal": _snapshot(c, hv) if hv.status == "ok" and not c.get("gone")
             else (c if isinstance(c, dict) else {}), "marks": marks}
    v = models.EventVerdict(game_id=game.id, half=half, event_id=eid, type="goal", m_key=int(c["m_key"]),
                            scorer=clean["scorer"], assist=clean["assist"], note=clean["note"],
                            not_goal=bool(clean.get("not_goal")), zip_version=hv.version, by=by, at=models.now(),
                            extra=extra, created_by=actor)
    s.add(v)
    s.flush()
    return public(v)


def clear(s: Session, game: models.Game, half: str, eid: str) -> int:
    n = 0
    for x in live(s, game, half):
        if x.event_id == eid:
            x.superseded = True
            n += 1
    return n


def _name_body(s: Session, game: models.Game, half: str, eid: str, clean: dict, nb: dict, actor) -> list:
    """The opt-in 'also name this body' (decision 4): a Review mark per detection of a CANDIDATE BODY the roster has
    no number for, carrying the number the verdict gives it -- it rides the next Review re-run ("Name every player"),
    never a re-run of its own. A body the roster already names is the Review tab's to correct, never a verdict's."""
    eh = cv.mod("events_hitl")
    field_ = nb.get("field") if nb.get("field") in ("scorer", "assist") else "scorer"
    lab = eh.parse_label(clean.get(field_) or "")
    if not lab or lab["kind"] != "player":
        raise EventsError(f"name the body with a player's number in the {field_} field (b#18, y#2, own:y#7)")
    gid = str(nb.get("gid") or "")
    crops = _read_json(media_dir(game.slug, half, eid) / "crops.json") or {}
    cand = next((x for x in crops.get("candidates") or [] if str(x.get("gid")) == gid), None)
    if cand is None:
        raise EventsError(f"no candidate body g{gid} on this card")
    if cand.get("named"):
        raise EventsError(f"{cand.get('label')} is named in the roster -- correcting a roster name is the Review "
                          f"tab's job, not a verdict's")
    dets = [b["detection"] for b in cand.get("boxes") or [] if b.get("detection")]
    if not dets:
        raise EventsError(f"g{gid} has no box on this goal's frames to mark")
    card = f"event:{half}:{eid}"
    for old in s.query(models.ReviewMark).filter_by(game_id=game.id, card=card, piece="0", superseded=False):
        old.superseded = True
    out = []
    for det in dets:
        m = models.ReviewMark(game_id=game.id, match=det.get("match") or game.slug, card=card, piece="0",
                              kind="event", verdict="number", team=lab["team"], number=str(lab["number"]),
                              window=det.get("window"), camera=det.get("cam"), track_id=det.get("track_id"),
                              native_frame=det.get("native_frame"), half_frame=det.get("half_frame"),
                              master_frame=det.get("frame"), detection=det, created_by=actor)
        s.add(m)
        out.append({"window": det.get("window"), "cam": det.get("cam"), "box": det.get("track_id"),
                    "half_frame": det.get("half_frame"), "label": lab["label"]})
    return out


def import_doc(s: Session, game: models.Game, half: str, doc: dict, actor: str | None, source: str = "",
               rows: list | None = None, zip_name: str = "") -> dict:
    """A laptop verdict file (events_hitl.json) into the database: each verdict as its own row, by + at kept; one the
    database already holds alike is skipped; a different live verdict of the same goal is superseded. `rows` = the
    part's goals in its newest zip: a verdict no goal there matches (by id or within +-150 f) is skipped -- a file of
    the other part would otherwise hold Ship back with a verdict no goal can carry."""
    eh = cv.mod("events_hitl")
    if not isinstance(doc, dict) or not isinstance(doc.get("verdicts"), dict):
        raise EventsError("not an events_hitl file: no 'verdicts' object")
    added, skipped = [], []
    for vid, v in doc["verdicts"].items():
        t, k = eh.verdict_anchor(vid, v)
        if t != "goal" or k is None:
            skipped.append(f"{vid} (not a goal verdict)")
            continue
        if rows is not None and not any(r["id"] == vid or (r["m_key"] is not None and abs(r["m_key"] - k) <= eh.MATCH_TOL)
                                        for r in rows):
            skipped.append(f"{vid} (no such goal in {zip_name or 'the newest zip'} -- the other part's file?)")
            continue
        try:
            clean = eh.clean_verdict(v)
        except eh.VerdictError as e:
            skipped.append(f"{vid} ({e})")
            continue
        same = [x for x in live(s, game, half) if x.event_id == vid]
        if any(x.scorer == clean["scorer"] and x.assist == clean["assist"] and x.note == clean["note"]
               and x.not_goal == bool(clean.get("not_goal")) for x in same):
            skipped.append(f"{vid} (already here)")
            continue
        for x in same:
            x.superseded = True
        try:
            at = dt.datetime.fromisoformat(str(v.get("at"))) if v.get("at") else models.now()
            at = at.astimezone(dt.timezone.utc) if at.tzinfo else at.replace(tzinfo=dt.timezone.utc)
        except ValueError:
            at = models.now()
        s.add(models.EventVerdict(game_id=game.id, half=half, event_id=vid, type="goal", m_key=int(k),
                                  scorer=clean["scorer"], assist=clean["assist"], note=clean["note"],
                                  not_goal=bool(clean.get("not_goal")), by=str(v.get("by") or "?")[:120], at=at,
                                  extra={"imported": True, "source": source[:300],
                                         "at_text": str(v.get("at") or "")}, created_by=actor))
        added.append(vid)
    s.flush()
    return {"added": added, "skipped": skipped}


# ── media: one worker app-wide, match order, card first ─────────────────────────────────────────

_TASKS: dict = {}
_TLOCK = threading.Lock()
_Q: "queue.PriorityQueue" = queue.PriorityQueue()
_SEQ = itertools.count()
_WORKER = {"thread": None}


@dataclass(eq=False)
class Task:
    kind: str                          # clip | crops | k4
    slug: str
    half: str
    eid: str
    cam: str | None
    goal: dict                         # id, team, m_key, m_start, m_end, strike, xy
    zip_dir: str                       # the extracted zip view (players, poses)
    plans: list
    env: SimpleNamespace
    session: object
    reruns: dict
    roi: dict | None = None            # k4: {u, v, zoom, at}
    state: str = "queued"
    error: str | None = None
    lines: collections.deque = field(default_factory=lambda: collections.deque(maxlen=40))
    cancel_asked: threading.Event = field(default_factory=threading.Event)

    @property
    def key(self) -> tuple:
        return (self.slug, self.half, self.eid, self.kind, self.cam if self.kind != "crops" else None)

    @property
    def run(self) -> str:              # the slice4k lock reader's job surface
        return self.slug

    def note(self, msg="") -> None:
        for line in str(msg).splitlines() or [""]:
            self.lines.append(line)

    def log(self, msg="", *_a) -> None:
        self.note(msg)


def clip_file(cam: str) -> str:
    return f"clip_{_safe(cam)}.mp4"


def needs(entry) -> bool:
    """A media piece to (re)build: never made, or its last try failed (a failure is retried when the card or the tab
    is opened again -- an expired sign-in, a hub hiccup)."""
    return entry is None or entry.get("state") == "failed"


def media_state(slug: str, half: str, eid: str) -> dict:
    """What the card's media stands at: each clip by camera, the 4K close-up, the crops."""
    d = media_dir(slug, half, eid)
    out = {"clips": {}, "k4": None, "crops": None}
    if d.exists():
        for p in d.glob("clip_*.json"):
            j = _read_json(p) or {}
            if (d / j.get("file", "")).exists():
                out["clips"][j.get("cam")] = {"state": "done", **j, "url": _url(slug, half, eid, j["file"])}
        j = _read_json(d / "k4.json")
        if j and (d / j.get("file", "")).exists():
            out["k4"] = {"state": "done", **j, "url": _url(slug, half, eid, j["file"])}
        j = _read_json(d / "crops.json")
        if j:
            out["crops"] = {"state": "done", **j}
    with _TLOCK:
        mine = [t for k, t in _TASKS.items() if k[:3] == (slug, half, eid)]
    for t in mine:
        if t.state == "done":
            continue
        st = {"state": t.state, "error": t.error, "log": list(t.lines)[-3:]}
        if t.kind == "clip":
            if t.state != "failed" or t.cam not in out["clips"]:
                out["clips"].setdefault(t.cam, {}).update(st, cam=t.cam)
        elif t.kind == "k4":
            out["k4"] = {**(out["k4"] or {}), **st, "pending_roi": t.roi}
        else:
            out["crops"] = {**(out["crops"] or {}), **st}
    return out


def _url(slug, half, eid, name) -> str:
    return f"/api/games/{slug}/events/media?p={half}/{eid}/{name}"


def media_path(slug: str, rel: str) -> Path | None:
    """A media file under the game's media folder (path-guarded) or None."""
    base = (root() / slug / "media").resolve()
    p = (base / rel).resolve()
    if base not in p.parents or not p.is_file() or p.suffix.lower() not in (".mp4", ".jpg"):
        return None
    return p


def enqueue(task: Task, prio: int) -> bool:
    """Queue a media task unless the same one is queued / running (or done: the file is there)."""
    with _TLOCK:
        cur = _TASKS.get(task.key)
        if cur is not None and cur.state in ("queued", "running") and task.kind != "k4":
            return False
        if cur is not None and cur.state in ("queued", "running") and task.kind == "k4":
            cur.cancel_asked.set()                 # a new zoom point replaces the one still waiting
        _TASKS[task.key] = task
    _Q.put((prio, next(_SEQ), task))
    _start_worker()
    return True


def _start_worker() -> None:
    with _TLOCK:
        t = _WORKER["thread"]
        if t is not None and t.is_alive():
            return
        t = threading.Thread(target=_work, name="events-media", daemon=True)
        _WORKER["thread"] = t
    t.start()


def _work() -> None:
    while True:
        try:
            _prio, _n, task = _Q.get(timeout=60)
        except queue.Empty:
            return
        if task.cancel_asked.is_set():
            task.state = "cancelled"
            continue
        with _TLOCK:
            if _TASKS.get(task.key) is not task:
                continue                           # replaced while waiting
        task.state = "running"
        try:
            if not getattr(task.session, "alive", False):
                raise EventsError("your sign-in expired -- sign in again and reopen the tab")
            store = cv.hub_store(task.env, task.session.aws(task.env.region))
            {"clip": build_clip, "crops": build_crops, "k4": build_k4}[task.kind](task, store)
            task.state = "done"
        except BaseException as e:     # noqa: BLE001 -- a worker never dies on one task
            from . import slices
            try:
                why = str(e) if isinstance(e, (EventsError,)) else slices.plain_error(e)
            except Exception:          # noqa: BLE001
                why = f"{type(e).__name__}: {e}"
            task.state, task.error = "failed", why
            task.note(f"failed: {why}")
            log.warning("events media %s %s %s: %s", task.kind, task.half, task.eid, why)


def task_for(kind: str, s: Session, game: models.Game, env, cs, plans: list, hv: HalfView, card: dict,
             cam: str | None, roi: dict | None = None) -> Task:
    from . import slices
    env_snap = SimpleNamespace(id=env.id, bucket=env.bucket, store_prefix=env.store_prefix, region=env.region,
                               pulls_root=env.pulls_root)
    goal = {"id": card["id"], "team": card.get("team"), "m_key": int(card["m_key"]), "m_start": card.get("m_start"),
            "m_end": card.get("m_end"), "strike": strike_of(hv, card), "xy": card.get("xy"),
            "player": card.get("player"), "player2": card.get("player2"),
            "machine": _goal_meta(hv, card["id"]), "alternatives": card.get("alternatives", ""),
            "length": _length(plans, hv.phase)}
    return Task(kind=kind, slug=game.slug, half=hv.phase, eid=card["id"], cam=cam, goal=goal, zip_dir=str(hv.dir),
                plans=copy.deepcopy(plans), env=env_snap, session=cs, reruns=slices.reruns_of(s, game), roi=roi)


def warm(s: Session, game: models.Game, env, cs, store, plans: list, first: str | None = None) -> int:
    """Queue every goal's clip (its goal camera) and crops in match order -- the asked card first. -> tasks queued."""
    n = 0
    order = 0
    for ph in phases(plans):
        hv = half_view(store, game.slug, ph)
        if hv.status != "ok":
            continue
        for c in hv.view.get("goals", []):
            order += 1
            prio = 0 if c["id"] == first else 10 + order
            cam, _why = goal_camera(hv, c)
            st = media_state(game.slug, ph, c["id"])
            if cam and needs(st["clips"].get(cam)):
                n += enqueue(task_for("clip", s, game, env, cs, plans, hv, c, cam), prio)
            if needs(st["crops"]):
                n += enqueue(task_for("crops", s, game, env, cs, plans, hv, c, None), prio + 1)
    return n


# ── building a goal's 720p ─────────────────────────────────────────────────────────────────────

def _bar(img, text: str) -> None:
    import cv2
    h, w = img.shape[:2]
    cv2.rectangle(img, (0, h - 30), (min(w, 18 + 13 * len(text)), h), (0, 0, 0), -1)
    cv2.putText(img, text, (8, h - 9), cv2.FONT_HERSHEY_SIMPLEX, 0.62, (255, 255, 255), 1, cv2.LINE_AA)


def _encoder(ff: str, w: int, h: int, dst: Path, crf: int = 23):
    md = cv.mod("match_deliver")
    return subprocess.Popen([ff, "-y", "-hide_banner", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24",
                             "-s", f"{w}x{h}", "-r", f"{md.TIMESCALE}/{md.DELTA}", "-i", "-", "-c:v", "libx264",
                             "-preset", "veryfast", "-crf", str(crf), "-g", "30", "-bf", "0", "-pix_fmt", "yuv420p",
                             "-movflags", "+faststart", str(dst)], stdin=subprocess.PIPE, stderr=subprocess.PIPE)


def _finish(proc, what: str) -> None:
    try:
        proc.stdin.close()
    except OSError:
        pass
    err = proc.stderr.read().decode(errors="replace")
    proc.wait()
    if proc.returncode != 0:
        raise EventsError(f"{what}: the encode failed ({err.strip()[-300:]})")


def burn_720(src: Path, lead: int, frames: int, dst: Path, label) -> int:
    """The cut read IN ORDER (the keyframe lead skipped, never a seek), every frame labelled with label(i) in a bar,
    encoded H.264 (browser-safe, keyframe every second, no B-frames). -> frames written."""
    import cv2
    ff = cv.mod("match_deliver").ffmpeg_exe()
    cap = cv2.VideoCapture(str(src))
    for _ in range(lead):
        cap.grab()
    proc, n = None, 0
    try:
        for i in range(frames):
            ok, fr = cap.read()
            if not ok:
                break
            if proc is None:
                proc = _encoder(ff, fr.shape[1], fr.shape[0], dst)
            _bar(fr, label(i))
            proc.stdin.write(fr.tobytes())
            n += 1
    finally:
        cap.release()
        if proc is not None:
            _finish(proc, dst.name)
    if n == 0:
        raise EventsError(f"{src.name}: no frame could be read")
    return n


def build_clip(task: Task, store) -> None:
    fc, md, eh = cv.mod("fetch_clip"), cv.mod("match_deliver"), cv.mod("events_hitl")
    g = task.goal
    f0, f1 = clip_span(g["strike"], g["m_key"], g["length"])
    cam = task.cam
    key = f"{task.slug}/delivery/proxies/{cam}_{task.half}.mp4"
    d = media_dir(task.slug, task.half, task.eid)
    d.mkdir(parents=True, exist_ok=True)
    cut = d / f".cut_{cam}.{secrets.token_hex(3)}.mp4"
    part = d / f".{clip_file(cam)}.{secrets.token_hex(3)}.part.mp4"
    try:
        task.note(f"cutting {cam} m{f0}..m{f1 - 1} from the 720p")
        _p, K, got = fc.cut_camera(store, key, root() / "mirror" / task.slug, f0, f1, cut, md.ffmpeg_exe(),
                                   log=task.log)
        fps = fc.FPS
        n = burn_720(cut, f0 - K, f1 - f0, part,
                     lambda i: f"{cam}  m{f0 + i}  {eh.fmt_time(f0 + i, fps)}  {task.half}")
        os.replace(part, d / clip_file(cam))
        _write_json(d / f"clip_{cam}.json", {"cam": cam, "file": clip_file(cam), "f0": f0, "f1": f0 + n,
                                             "frames": n, "strike": g["strike"], "arrival": g["m_key"], "fps": fps,
                                             "fetched_bytes": got, "made": models.now().isoformat()})
    finally:
        cut.unlink(missing_ok=True)
        part.unlink(missing_ok=True)


# ── the candidates' square-on crops ─────────────────────────────────────────────────────────────

_LABEL_RE = re.compile(r"(?<![A-Za-z0-9])(?P<t>[by])#(?P<n>\d{1,2})(?!\d)", re.I)
_UNNAMED_RE = re.compile(r"(?<![A-Za-z0-9])(?P<t>[by])\(g(?P<g>\d+)\)", re.I)
TEAM = {"b": "blue", "y": "yellow"}


def candidates(goal: dict, players: dict) -> list:
    """The machine's own candidates for a goal, delivered players only: its scorer, its assist, the shipped scorer /
    assist when a verdict changed them, every alternative it names -- [{gid, label, role, named}] (P1; the bodies the
    zip leaves out are P2)."""
    by_label = {}
    for gid, r in players.items():
        t, j = (r.get("team") or ""), (r.get("jersey") or "").strip()
        if t in ("blue", "yellow") and j:
            by_label.setdefault(f"{t[0]}#{int(j)}", gid)
    out, seen = [], set()

    def add(gid, role, label=""):
        gid = str(gid or "").strip()
        if not gid or gid in seen or gid not in players:
            return
        r = players[gid]
        j = (r.get("jersey") or "").strip()
        lab = f"{(r.get('team') or '?')[0]}#{int(j)}" if j else (label or f"{(r.get('team') or '?')[0]}(g{gid})")
        seen.add(gid)
        out.append({"gid": gid, "label": lab, "role": role, "named": bool(j), "team": r.get("team") or ""})
    m = goal.get("machine") or {}
    add(m.get("machine_scorer_gid"), "machine scorer")
    add(m.get("machine_assist_gid"), "machine assist")
    for txt, role in ((goal.get("player") or "", "shipped scorer"), (goal.get("player2") or "", "shipped assist")):
        for x in _LABEL_RE.finditer(txt):
            add(by_label.get(f"{x.group('t').lower()}#{int(x.group('n'))}"), role)
        for x in _UNNAMED_RE.finditer(txt):
            add(x.group("g"), role)
    for alt in [a.strip() for a in str(goal.get("alternatives") or "").split(";") if a.strip()]:
        for x in _LABEL_RE.finditer(alt):
            add(by_label.get(f"{x.group('t').lower()}#{int(x.group('n'))}"), f"alternative: {alt}")
        for x in _UNNAMED_RE.finditer(alt):
            add(x.group("g"), f"alternative: {alt}")
    return out[:MAX_CANDIDATES]


def window_root(task: Task, match: str, window: str) -> tuple[Path | None, str]:
    """Where a window's world is on this machine: the laptop's pulls (never for a window a re-run replaced -- which
    run the laptop pulled is not known), else the Slice's windows (when its record says it is the right run).
    Nothing is pulled here: (None, why) when neither holds it."""
    from . import slices
    mj = cv.mod("match_join")
    rr = task.reruns.get(window) if match == task.slug else None
    pulls = Path(task.env.pulls_root) if task.env.pulls_root else None
    if rr is None and pulls is not None and pulls.is_dir() and \
            (mj.world_dir(pulls, match, window) / "global_assoc.csv").exists():
        return pulls, "the laptop's pulls"
    sw = config.slice_work_dir() / "windows"
    rec = slices._sources(sw, match).get(window)
    if rec and rec.get("rerun") == rr and (mj.world_dir(sw, match, window) / "global_assoc.csv").exists():
        return sw, "the app's slice windows"
    why = (f"{window} (re-run r{rr}) is not on this machine -- make a Slice over this goal (it pulls the window)"
           if rr else f"{window} is not on this machine -- pull it, or make a Slice over this goal")
    return None, why


def build_crops(task: Task, store) -> None:
    from . import review
    fc, md, mj, hq = cv.mod("fetch_clip"), cv.mod("match_deliver"), cv.mod("match_join"), cv.mod("hitl_queue")
    g = task.goal
    players = {}
    pp = Path(task.zip_dir) / "zip" / "global_players.csv"
    if pp.exists():
        with open(pp, newline="", encoding="utf-8-sig") as fh:
            players = {r["gid"]: r for r in csv.DictReader(fh)}
    cands = candidates(g, players)
    f0, f1 = clip_span(g["strike"], g["m_key"], g["length"])
    clock = md.half_clock(task.plans)
    owners = [n for n, _lo, _hi in fc.windows_of(task.plans, task.half, f0, f1)]
    owner_of = {w["name"]: p["match"] for p in task.plans for w in p["windows"]}
    ws = {w["name"]: (i, w) for i, w in enumerate(mj.half_windows(task.plans, Path("."), task.half, clock))}
    out = []
    for c in cands:
        task.note(f"crops of {c['label']} (g{c['gid']})")
        ent = {}
        for part in (players.get(c["gid"], {}).get("windows") or "").split("|"):
            if ":g" in part:
                w_, gg = part.split(":g", 1)
                ent[w_] = gg
        win = next((n for n in owners if n in ent), None)
        if win is None:
            win = next((n for n in ent if n in ws and ws[n][1]["lo"] < f1 and ws[n][1]["hi"] > f0), None)
        item = {**c, "window": win, "boxes": [], "note": ""}
        if win is None:
            item["note"] = "not in any window over this goal's frames"
            out.append(item)
            continue
        m = owner_of.get(win) or win.split("_h")[0]
        wroot, why = window_root(task, m, win)
        if wroot is None:
            item["note"] = why
            out.append(item)
            continue
        i, w = ws[win]
        w = dict(w, match=m)
        world = mj.world_dir(wroot, m, win)
        wgid = ent[win]
        item["wgid"] = wgid
        wp = world / "global_players.csv"
        if wp.exists():
            with open(wp, newline="", encoding="utf-8-sig") as fh:
                wr = next((r for r in csv.DictReader(fh) if r.get("gid") == wgid), None)
            if wr is not None and c["named"]:
                wl = f"{(wr.get('team') or '?')[0]}#{int(wr['jersey'])}" if (wr.get("jersey") or "").strip() else ""
                if wl and wl != c["label"]:
                    item["note"] = (f"the window world on this machine calls g{wgid} {wl}, the zip {c['label']}: it "
                                    "may be older than the zip")
        lo, hi = f0 - w["off"], f1 - w["off"]
        try:
            boxes = hq.seam_boxes(world, wgid, lo, hi, margin=30, top=2, min_frames=5)
        except (OSError, KeyError, ValueError) as e:
            item["note"] = f"the window world could not be read ({type(e).__name__}: {e})"
            out.append(item)
            continue
        for cam, box in boxes:
            side = hq._side(w, i, cam, box, lo, hi, name=c["label"])
            dd = hq.side_detail(store, side, wroot, review.crop_cache(), CROPS_N, log=task.log)
            item["boxes"].append({"ref": dd["ref"], "cam": dd["cam"], "box": dd["box"], "tiles": dd["tiles"],
                                  "vote": [[a, round(b, 1)] for a, b in dd["vote"]], "note": dd["note"],
                                  "widened": dd["widened"], "detection": dd["detection"]})
        if not item["boxes"] and not item["note"]:
            item["note"] = "no box carries this body over the goal's frames"
        out.append(item)
    _write_json(media_dir(task.slug, task.half, task.eid) / "crops.json",
                {"candidates": out, "span": [f0, f1], "made": models.now().isoformat()})


# ── the 4K close-up ─────────────────────────────────────────────────────────────────────────────

def _frame_size(ff: str, path: Path) -> tuple[int, int]:
    r = subprocess.run([ff, "-hide_banner", "-i", str(path)], capture_output=True, text=True)
    m = re.search(r"Video:.*?\b(\d{2,5})x(\d{2,5})\b", r.stderr or "")
    if not m:
        raise EventsError(f"{path.name}: its frame size could not be read")
    return int(m.group(1)), int(m.group(2))


def roi_box(u: float, v: float, zoom: int, W: int, H: int) -> tuple[int, int, int, int]:
    """(x, y, w, h) of the close-up in the 4K frame: centred on the clicked point (u, v in 0..1 of the picture),
    1280x720 native pixels at 3x, 1920x1080 at 2x, kept inside the frame."""
    cw, ch = ZOOMS.get(int(zoom), ZOOMS[3])
    cw, ch = min(cw, W), min(ch, H)
    x = int(round(min(max(u * W - cw / 2, 0), W - cw)))
    y = int(round(min(max(v * H - ch / 2, 0), H - ch)))
    return x - x % 2, y - y % 2, cw, ch


def build_k4(task: Task, store) -> None:
    """That camera's 4K over the close-up's span on the window worlds' measured lock (the 4K slice's code, the Verify
    tab's own mirrors), cropped around the clicked point, every frame labelled with its half frame, H.264 1280x720."""
    from . import slice4k, slices
    md, mi, mg = cv.mod("match_deliver"), cv.mod("mp4_index"), cv.mod("match_ingest")
    g, roi, cam = task.goal, task.roi or {}, task.cam
    f0, f1 = k4_span(g["strike"], g["m_key"], roi.get("at"), g["length"])
    d = media_dir(task.slug, task.half, task.eid)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / f".k4_{secrets.token_hex(4)}"
    tmp.mkdir()
    try:
        files = slice4k.camera_files(task.plans, task.half, cam)
        if not files:
            raise EventsError(f"{cam} recorded nothing in {task.half}")
        task.note(f"the 4K of {cam}, m{f0}..m{f1 - 1}: reading the windows' frame-lock")
        wins = slice4k.owners(task.plans, task.half, f0 - slice4k.LABEL_PAD, f1)
        sy = slice4k.lock_syncs(task, wins, lambda: cv.hub_store(task.env, task.session.aws(task.env.region)))
        syncs = {w: s for w, (s, _where) in sy.items() if s is not None}
        lk = slice4k.lock_frames(task.plans, task.half, cam, f0, f1, syncs)
        rs = [R for _h, R, _w in lk["rows"] if R is not None]
        if not rs:
            raise EventsError(f"{cam} has no frame in this stretch")
        r0, r1 = min(rs), max(rs) + 1
        wide = slice4k.lock_frames(task.plans, task.half, cam, f0 - slice4k.LABEL_PAD, f1, syncs)
        lab_rows = [(h, R, w) for h, R, w in wide["rows"] if h >= f0 or wide["lock"].get(w) == "measured"]
        cand = [f for f in files if f["rec"] <= r1 and f["rec"] + f["n"] > r0]
        gone = [f["window"] for f in cand if slice4k._stamp(store, f["key"]) is None]
        if gone:
            raise EventsError(f"the 4K of {cam} is no longer in the hub for {', '.join(gone)} (the hub keeps a match "
                              f"{slices.KEEP_DAYS} days)")
        mirrors = {f["key"]: slice4k._mirror(task, store, f, root=root() / "mirror4k") for f in cand}
        pp = slice4k.pieces(cand, r0, r1, lambda f: mirrors[f["key"]][1]["keyframes"] or list(range(f["n"])))
        start = pp["start"]
        work, _bytes = slice4k._work_list(pp["pieces"], mirrors)
        task.note(f"downloading {sum(b - a for _m, a, b in work) / 1e6:,.0f} MB of 4K")
        slice4k._download(task, work, mirrors)
        ff = md.ffmpeg_exe()
        parts = []
        for i, p in enumerate(pp["pieces"]):
            n = p["b"] - p["a"]
            dst = tmp / f"piece{i:02d}.mp4"
            m, _idx = mirrors[p["file"]["key"]]
            slice4k._run_ff(mg.cut_cmd(ff, m.local, p["a"], n, dst, audio=False), f"cutting {p['file']['window']}")
            if mi.video_index(dst)["frames"] != n:
                raise EventsError(f"{p['file']['window']}: the 4K cut is short")
            parts.append((dst, n))
        listing = tmp / "join.txt"
        listing.write_text(mg.concat_listing(parts), encoding="utf-8")
        joined = tmp / "joined.mp4"
        slice4k._run_ff(mg.concat_cmd(ff, listing, joined, audio=False), "joining the 4K pieces")
        W, H = _frame_size(ff, joined)
        x, y, cw, ch = roi_box(float(roi.get("u", 0.5)), float(roi.get("v", 0.5)), int(roi.get("zoom", 3)), W, H)
        labs = slice4k.labels(lab_rows, start, r1)
        lead = r0 - start
        N = r1 - start
        task.note(f"cropping {cw}x{ch} at ({x}, {y}) of {W}x{H}, {N - lead} frames")
        dec = subprocess.Popen([ff, "-hide_banner", "-loglevel", "error", "-i", str(joined), "-vf",
                                f"crop={cw}:{ch}:{x}:{y},scale={OUT_SIZE[0]}:{OUT_SIZE[1]}", "-f", "rawvideo",
                                "-pix_fmt", "bgr24", "-"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        import numpy as np
        fsz = OUT_SIZE[0] * OUT_SIZE[1] * 3
        name = f"k4_{cam}_{secrets.token_hex(3)}.mp4"
        part = tmp / name
        enc = _encoder(ff, OUT_SIZE[0], OUT_SIZE[1], part, crf=20)
        n = 0
        first_h = last_h = None
        try:
            for v in range(N):
                buf = dec.stdout.read(fsz)
                if len(buf) < fsz:
                    break
                if v < lead:
                    continue
                img = np.frombuffer(buf, np.uint8).reshape(OUT_SIZE[1], OUT_SIZE[0], 3).copy()
                txt = slice4k.label_text(labs[v]) if v < len(labs) else ""
                _bar(img, f"{cam} 4K  {txt}  {task.half}")
                enc.stdin.write(img.tobytes())
                n += 1
                h = labs[v]["hs"][0] if v < len(labs) and labs[v]["hs"] else None
                if h is not None:
                    first_h = h if first_h is None else first_h
                    last_h = h
        finally:
            dec.stdout.close()
            dec.wait()
            _finish(enc, name)
        if n == 0:
            raise EventsError("the 4K could not be decoded")
        os.replace(part, d / name)
        old = _read_json(d / "k4.json") or {}
        _write_json(d / "k4.json", {"file": name, "cam": cam, "f0": first_h, "f1": last_h, "frames": n,
                                    "roi": {"u": roi.get("u"), "v": roi.get("v"), "zoom": roi.get("zoom", 3),
                                            "at": roi.get("at"), "box": [x, y, cw, ch], "of": [W, H]},
                                    "lock": lk["lock"], "made": models.now().isoformat()})
        if old.get("file") and old["file"] != name:
            (d / old["file"]).unlink(missing_ok=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── apply: preview (re-event + diff) -> the operator's yes -> put ───────────────────────────────

@dataclass(eq=False)
class ApplyJob:
    id: str
    slug: str
    game_id: int
    asked: list
    plans: list
    env: SimpleNamespace
    session: object
    actor: str | None
    by: str
    state: str = "queued"             # queued | running | ready | nothing | applying | done | failed | cancelled
    stage: str = "queued"
    error: str | None = None
    parts: list = field(default_factory=list)
    created: dt.datetime = field(default_factory=models.now)
    ended: dt.datetime | None = None
    lines: collections.deque = field(default_factory=lambda: collections.deque(maxlen=LOG_LINES))
    cancel_asked: threading.Event = field(default_factory=threading.Event)
    work: Path | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def note(self, msg="") -> None:
        with self._lock:
            for line in str(msg).splitlines() or [""]:
                self.lines.append(line)

    def log(self, msg="", *_a) -> None:
        self.note(msg)
        if self.cancel_asked.is_set():
            raise Cancelled()

    def view(self) -> dict:
        with self._lock:
            lines = list(self.lines)
        parts = [{k: v for k, v in p.items() if k not in ("zip_path", "doc")} for p in self.parts]
        return {"id": self.id, "slug": self.slug, "state": self.state, "stage": self.stage, "error": self.error,
                "asked": self.asked, "parts": parts, "log": lines, "by": self.by,
                "created": self.created.isoformat(), "ended": self.ended.isoformat() if self.ended else None,
                "drift": sum(p.get("n_red", 0) for p in self.parts)}


class Cancelled(BaseException):
    pass


_JOBS: dict = {}
_JLOCK = threading.Lock()


def get_job(job_id: str) -> ApplyJob | None:
    with _JLOCK:
        return _JOBS.get(job_id)


def latest_job(slug: str) -> ApplyJob | None:
    with _JLOCK:
        mine = [j for j in _JOBS.values() if j.slug == slug]
    return max(mine, key=lambda j: j.created) if mine else None


def live_runs(s: Session, game: models.Game) -> list:
    """What makes or ships this game's zips right now: a process / re-run / data / delivery run, or a data unit."""
    out = [f"{r.kind} run {r.id} ({r.state})" for r in s.query(models.Run).filter(
        models.Run.game_id == game.id, models.Run.kind.in_(("process", "rerun", "data", "deliver")),
        models.Run.state.in_(("planned", "running")))]
    n = s.query(models.Unit).filter(models.Unit.game_id == game.id, models.Unit.kind == "data",
                                    models.Unit.state.in_(("waiting", "queued", "running", "interrupted", "lost"))).count()
    if n:
        out.append(f"{n} data unit(s) not finished")
    return out


def start_preview(s: Session, game: models.Game, env, cs, plans: list, asked: list, by: str) -> ApplyJob:
    ph = phases(plans)
    asked = [h for h in ph if h in (asked or ph)]
    if not asked:
        raise EventsError("pick a part to apply")
    env_snap = SimpleNamespace(id=env.id, bucket=env.bucket, store_prefix=env.store_prefix, region=env.region,
                               pulls_root=env.pulls_root)
    job = ApplyJob(id=secrets.token_hex(6), slug=game.slug, game_id=game.id, asked=asked, plans=copy.deepcopy(plans),
                   env=env_snap, session=cs, actor=cs.identity.arn if getattr(cs, "identity", None) else None,
                   by=by)
    with _JLOCK:
        live_ = [j for j in _JOBS.values() if j.state in ("queued", "running", "applying")]
        if live_:
            raise Busy(f"another apply is under way ({live_[0].slug}, {live_[0].state}) -- wait for it")
        for j in list(_JOBS.values()):           # a preview waiting for its yes is replaced by this one
            if j.state == "ready" and j.slug == game.slug:
                j.state = "cancelled"
                _drop_work(j)
        _JOBS[job.id] = job
    threading.Thread(target=_preview, args=(job,), name=f"events-preview-{job.id}", daemon=True).start()
    return job


def _drop_work(job: ApplyJob) -> None:
    if job.work is not None:
        shutil.rmtree(job.work, ignore_errors=True)


def _verdict_zones(hv: HalfView, vs: list) -> list:
    """[(a, b)] half frames a verdict that CHANGES the zip touches: 30 s before the goal's arrival (the assist's
    lookback) to 1 s past its kick-off -- for every goal whose verdict the zip does not carry yet, and every goal the
    zip shows confirmed with no live verdict (a cleared one)."""
    zones = []
    a = assign(hv.rows, [v for v in vs if not v.not_goal])
    by_row = {v.id: rid for rid, v in a.items()}
    rows = {r["id"]: r for r in hv.rows}
    for v in vs:
        rid = by_row.get(v.id)
        row = rows.get(rid) if rid else None
        if carries(hv, v, row):
            continue
        snap = (v.extra or {}).get("goal") or {}
        key = (row or {}).get("m_key") or v.m_key
        end = (row or {}).get("m_end") or snap.get("m_end") or key
        if key is not None:
            zones.append((int(key) - ZONE_BACK_F, int(end) + ZONE_AFTER_F))
    held = set(by_row.values())
    for r in hv.rows:
        if r.get("confirmed") == "user" and r["id"] not in held and r["m_key"] is not None:
            zones.append((int(r["m_key"]) - ZONE_BACK_F, int(r.get("m_end") or r["m_key"]) + ZONE_AFTER_F))
    return zones


def classify(rows: list, zones: list) -> list:
    """Each changed row green (inside a verdict's span: the verdict did it) or red (elsewhere: code drift)."""
    out = []
    for d in rows:
        keys = [k for k in (d.get("m_key"), d.get("m_start")) if k is not None]
        inside = any(a <= k <= b for k in keys for a, b in zones)
        out.append({**{k: d[k] for k in ("id", "change", "type", "m_key", "m_start", "m_end", "cols")},
                    "player_old": (d.get("old") or {}).get("player", ""), "player_new": (d.get("new") or {}).get("player", ""),
                    "verdict": inside})
    return out


def _preview(job: ApplyJob) -> None:
    job.state = "running"
    from . import runs, slices
    er, md = cv.mod("events_reship"), cv.mod("match_deliver")
    try:
        job.work = root() / "jobs" / job.id
        job.work.mkdir(parents=True, exist_ok=True)
        from .. import db
        # best-view-1 (CV pipeline/best_view.py): the game's calibration, so a zip without camera views gets
        # best_viewed_on on every event row (the reship makes the views from its maps + outlines)
        calib_dir = run_calibration(lambda: slices.job_store(job), job.plans, job.work, job.note)
        order = phases(job.plans)
        todo = list(job.asked)
        new_end = {}                            # phase -> the score its new zip ends on
        i = 0
        while i < len(todo):
            ph = todo[i]
            i += 1
            if job.cancel_asked.is_set():
                raise Cancelled()
            job.stage = f"reship {ph}"
            job.note(f"== {ph}: the newest zip")
            store = slices.job_store(job)
            hv = half_view(store, job.slug, ph)
            if hv.status != "ok":
                raise EventsError(f"{ph}: {hv.message or 'no events in its newest zip'}")
            with db.session() as s:
                game = s.get(models.Game, job.game_id)
                vs = live(s, game, ph)
                doc = doc_for(s, game, ph)
                zones = _verdict_zones(hv, vs)
                changed = bool(zones)
                kits, _keepers = runs.kits_of(s, game)
            score = None
            k = order.index(ph)
            if k > 0:
                prev = order[k - 1]
                if prev in new_end:
                    score = new_end[prev]
                else:
                    pv = half_view(store, job.slug, prev)
                    score = (pv.events_meta or {}).get("score_end") if pv.status == "ok" else None
            base_start = (hv.events_meta or {}).get("score_start")
            zpath = zip_local(store, job.slug, hv.key)
            # stats-4 (CV, user: "any changes that I did upgraded the version"): a zip that lacks what a delivery built
            # today carries (players/stats.json) is a change too -- the next version rebuilds it, and Ship sends that
            # cob-analysis-3: so is a display colour the Kits tab names and the zip does not carry, and player files
            # from before the per-player possession keys -- the next version rebuilds them
            disp = team_display_of(kits)
            with zipfile.ZipFile(zpath) as zf:
                refresh = list(refresh_needed(er, zf, disp, views=calib_dir is not None,
                                              sources=bool(job.plans) and _takes(er.reship, "plans")))
            if ph in job.asked and not changed and not refresh and (score is None or score == base_start):
                job.note(f"  {ph}: its newest zip ({hv.name}) carries every verdict -- nothing to apply")
                continue
            clip = f"{job.slug}_{ph}"
            ver = md.next_zip_version(store, job.slug, clip)
            if refresh:
                job.note(f"  {hv.name} lacks {', '.join(refresh)}: the next version adds it")
            job.note(f"  {hv.name} + {len(doc['verdicts'])} verdict(s) -> {er.zip_name(clip, ver)}")
            kw = {"calib": calib_dir} if calib_dir is not None and _takes(er.reship, "calib") else {}
            if job.plans and _takes(er.reship, "plans"):
                kw["plans"] = job.plans         # CV ein16-events-6: best_view_source from the run's own clock
            r = er.reship(zpath, job.work / ph, ver, doc, score_start=score, work=job.work / f"w_{ph}",
                          python=sys.executable, repo=config.cv_repo(), log=job.log, team_display=disp, **kw)
            rows = classify(er.diff_rows(r["base_events_csv"], r["events_csv"]), zones)
            end = r["score_end"]
            base_end = (hv.events_meta or {}).get("score_end")
            new_end[ph] = end
            h = r["hitl"] or {}
            part = {"phase": ph, "base": hv.name, "base_version": hv.version, "base_key": hv.key, "new": r["zip"].name,
                    "version": ver, "zip_path": str(r["zip"]), "doc": doc, "verdicts": len(doc["verdicts"]),
                    "applied": h.get("applied") or [], "unmatched": h.get("unmatched") or [],
                    "not_goal": (r["events_meta"].get("attribution") or {}).get("hitl", {}).get("not_goal_pass_a")
                    or [], "errors": h.get("errors") or [],
                    "score": {"start": r["score_start"], "end": end, "base_start": base_start, "base_end": base_end},
                    "possession": r["possession"], "rows": rows, "n_green": sum(1 for x in rows if x["verdict"]),
                    "n_red": sum(1 for x in rows if not x["verdict"]), "seconds": r["seconds"],
                    "chained": ph not in job.asked, "refresh": refresh}
            job.parts.append(part)
            job.note(f"  {len(rows)} row(s) differ: {part['n_green']} from the verdicts, {part['n_red']} elsewhere")
            nxt = order[k + 1] if k + 1 < len(order) else None
            if nxt and end != base_end and nxt not in todo:
                job.note(f"  the score now ends {er.score_text(end)} (was {er.score_text(base_end)}): {nxt} is "
                         f"re-evented from it too")
                todo.append(nxt)
        if not job.parts:
            job.state, job.stage = "nothing", "nothing"
            job.note("nothing to apply: every zip already carries its verdicts")
        else:
            job.state, job.stage = "ready", "ready"
            job.note("ready: look at the changes, then apply")
    except Cancelled:
        job.state = "cancelled"
        _drop_work(job)
    except BaseException as e:     # noqa: BLE001
        job.state, job.error = "failed", _why(e)
        job.note(f"failed: {job.error}")
        _drop_work(job)
    finally:
        if job.state != "ready":
            job.ended = models.now()
            _audit(job, "events.preview")


def team_display_of(kits) -> dict | None:
    """{slot: hex} the game draws its teams with, from the Kits tab's kits.json (CV pipeline.team_display.from_kits:
    a slot's own `display` hex, else the first arc of its bands; cob-analysis-3 -- cob's zips told the app to draw
    the blue slot green). None when the game holds no kits: the zip keeps the colours it shipped with (the
    calibration clip's own measurement, which the console does not hold)."""
    if not kits:
        return None
    try:
        return dict(cv.mod("team_display").from_kits(kits))
    except ImportError:                                  # an older CV checkout: the zip keeps its colours
        return None


def _takes(fn, name: str) -> bool:
    """Does the CV function take this keyword? (an older CV checkout keeps working without it)"""
    import inspect
    try:
        return name in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False


CALIB_KEEP = ("homography.json", "homography_corrected.json", "roi.json", "camera_pose.json")


def run_calibration(store_of, plans: list, work: Path, note) -> Path | None:
    """best-view-1: the game's calibration for the reship's camera views -- the run's rig bundle (plan.json `rig.key`,
    calib/** + rig.template.json as the fleet reads it), each camera's map, outline and position unpacked to
    work/rig/calib; `store_of()` = the hub, asked only when a plan names a bundle. None (said once) when no plan
    names one or the hub cannot give it: best_viewed_on then stays as the zip has it and Preview counts no change
    for it. A failed read is said, never a failed preview."""
    import tarfile
    key = next(((p.get("rig") or {}).get("key") for p in plans or [] if (p.get("rig") or {}).get("key")), None)
    if not key:
        note("  best_viewed_on: no calibration bundle in the plan -- the events keep the cameras the zip has")
        return None
    calib = work / "rig" / "calib"
    tar = work / "rig.tar"
    try:
        if not store_of().get_file(key, tar):
            note(f"  best_viewed_on: {key} is not in the hub -- the events keep the cameras the zip has")
            return None
        with tarfile.open(tar) as tf:
            for m in tf.getmembers():
                parts = Path(m.name).parts
                if (m.isfile() and len(parts) == 3 and parts[0] == "calib" and parts[1].startswith("camera_")
                        and parts[2] in CALIB_KEEP):
                    dst = calib / parts[1] / parts[2]
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    dst.write_bytes(tf.extractfile(m).read())
    except Exception as e:     # noqa: BLE001 -- the hub, the tar: said, never a failed preview
        note(f"  best_viewed_on: the calibration {key} could not be read ({e}) -- the events keep the cameras the "
             f"zip has")
        return None
    finally:
        tar.unlink(missing_ok=True)
    if not calib.is_dir():
        note(f"  best_viewed_on: {key} holds no camera files -- the events keep the cameras the zip has")
        return None
    note(f"  best_viewed_on: camera views from the game's calibration ({Path(key).name})")
    return calib


def refresh_needed(er, zf, disp, views: bool = False, sources: bool = False) -> list:
    """What a new version changes beyond the verdicts: CV events_reship.refresh_needed (the display colours, the
    per-player possession keys, stats.json; with `views` events without best_viewed_on; with `sources` events without
    best_view_source, CV ein16-events-6); an older checkout answers missing_current (stats.json alone)."""
    fn = getattr(er, "refresh_needed", None)
    if fn is not None:
        kw = {k: v for k, v in (("views", views), ("sources", sources)) if _takes(fn, k)}
        return list(fn(zf, disp, **kw) if kw else fn(zf, disp))
    missing = getattr(er, "missing_current", lambda names: [])
    return list(missing(zf.namelist()))


def _why(e: BaseException) -> str:
    from . import slices
    er = cv.mod("events_reship")
    if isinstance(e, (EventsError, er.ReshipError)):
        return str(e)
    try:
        return slices.plain_error(e)
    except Exception:              # noqa: BLE001
        return f"{type(e).__name__}: {e}"


def apply(job: ApplyJob, confirm_drift: bool) -> ApplyJob:
    if job.state != "ready":
        raise EventsError(f"this apply is {job.state} -- preview again")
    if job.view()["drift"] and not confirm_drift:
        raise EventsError("rows outside the verdicts' goals changed (red): confirm them to upload")
    job.state = "applying"
    threading.Thread(target=_apply, args=(job,), name=f"events-apply-{job.id}", daemon=True).start()
    return job


def _apply(job: ApplyJob) -> None:
    from . import slices
    from .. import db
    md = cv.mod("match_deliver")
    try:
        job.stage = "checking"
        store = slices.job_store(job)
        with db.session() as s:
            game = s.get(models.Game, job.game_id)
            busy = live_runs(s, game)
        if busy:
            raise EventsError("a run is making or shipping this game's data (" + "; ".join(busy[:3]) + ") -- apply "
                              "when it is done (a data unit fixes its zip version when it is queued)")
        fc = cv.mod("fetch_clip")
        for p in job.parts:
            now_key = fc.latest_zip(store, job.slug, p["phase"])
            if now_key != p["base_key"]:
                raise EventsError(f"{p['phase']}: a newer zip ({Path(now_key).name}) landed since the preview -- "
                                  "preview again")
        for p in job.parts:
            job.stage = f"upload {p['phase']}"
            key = f"{job.slug}/delivery/zips/{p['new']}"
            hk = md.events_hitl_key(job.slug, p["phase"])
            store.put_bytes(hk, json.dumps(p["doc"], indent=1, ensure_ascii=False).encode("utf-8"))
            job.note(f"  {hk}: {p['verdicts']} verdict(s)")
            if store.exists(key):
                raise EventsError(f"{key} appeared in the hub meanwhile (a data unit?) -- preview again")
            store.put_file(p["zip_path"], key)
            job.note(f"  {key}: uploaded")
            cache = config.slice_work_dir() / "cache" / job.slug / p["new"]
            cache.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p["zip_path"], cache)
            p["uploaded"] = True
            # the new zip read back the way the tab reads it: every live verdict it carries is applied to it (the
            # survival check's own rule -- a verdict changed during the preview stays 'to apply'). The upload is done:
            # a read-back that fails is said, never a failed job (the tab's next look adopts them the same way)
            try:
                hv = half_view(store, job.slug, p["phase"])
                with db.session() as s:
                    game = s.get(models.Game, job.game_id)
                    adopt_applied(s, game, hv)
                    p["carried"] = len(live(s, game, p["phase"])) - len(survival(s, game, hv))
                job.note(f"  {p['new']} carries {p['carried']} of {p['verdicts']} verdict(s)")
            except Exception as e:     # noqa: BLE001
                job.note(f"  {p['new']} is in the hub; reading it back failed ({_why(e)}) -- the tab checks it")
        job.state, job.stage = "done", "done"
        job.note("done: the new versions are in the hub -- Ship sends the newest")
    except BaseException as e:     # noqa: BLE001
        job.state, job.error = "failed", _why(e)
        job.note(f"failed: {job.error}")
    finally:
        job.ended = models.now()
        _audit(job, "events.apply")
        if job.state == "done":
            _drop_work(job)


def cancel(job: ApplyJob) -> ApplyJob:
    if job.state in ("queued", "running"):
        job.cancel_asked.set()
        job.note("cancel asked")
    elif job.state == "ready":
        job.state = "cancelled"
        job.ended = models.now()
        _drop_work(job)
    return job


def _audit(job: ApplyJob, action: str) -> None:
    if not config.database_setting().url:
        return
    try:
        from .. import db
        from ..deps import audit
        with db.session() as s:
            audit(s, job.actor, f"{action}.{job.state}", entity="events", entity_id=job.id, game_id=job.game_id,
                  details={"by": job.by, "parts": [{k: p.get(k) for k in ("phase", "base", "new", "verdicts",
                                                                            "n_green", "n_red", "uploaded")}
                                                   for p in job.parts]},
                  outcome="error" if job.state == "failed" else "ok", error=job.error)
    except Exception:              # noqa: BLE001
        pass
