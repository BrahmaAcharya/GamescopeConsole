"""The 4K slice (8 Oct 2026, agreed with the user: "specific to the 4k videos. One camera at a time with a start and
end ... in the slice section just have one place where I can select this and download"; no length limit; greyed out
once the hub's 4K is gone).

The 720p proxies cannot show a far number. The ingest's 4K window cuts can: every window of every camera is a
lossless stream copy of the GoPro chapters, kept in the hub (matches/<match>/windows/<window>/<camera>.mp4) for the
bucket's 30 days. This job pulls one camera's stretch of a processed run out of them -- byte ranges only, nothing
re-encoded, nothing re-run -- as ONE continuous 4K video of what that camera recorded.

THE CLOCK. The user picks the stretch on the part's clock (the half frames the Slice bars, the data and inspect_rig
use). Each window's world was built on its own MEASURED frame-lock (7a2 moved camera_02 -3..-5 f in most c19 windows,
-12 in c19_h1aw04), so the camera frame for half frame h is the one the OWNING window's lock names (the join's
overlap-midpoint split, as clip_inspect.frame_plan does): f = S_w(h - off_w), recording frame R = rec_start_w + f. The
video is the continuous recording from the keyframe at or before the first such R to the last one -- never a frame
skipped or repeated -- and every video frame carries its half frame as a SUBTITLE line ("m12345 . 06:51.6", the frame
inspect_rig shows for this camera; each cue starts at or before its frame, never after), plus frames.csv. Where two
windows' locks disagree at a seam the line says both (a backward step: "m12340 / m12352"); a frame no measured lock
names is an estimate ("m12345~": a forward step, the lead before the part's start). The lead before the stretch is
named by ITS owning window's lock (the labels run 90 frames wider than the stretch).

THE LOCK, cheaply. A window's measured lock is read where it already is -- the app's pulled windows, the laptop's
pulls -- else as ONE member of the fusion unit's checkpoint in the hub (out/fusion/<w>_chain/sync_used.json, then
calib/sync_<w>.json; the tar's index names its byte range; a re-run's checkpoints first). No window world is pulled.
A window whose measured lock cannot be found falls back to its plan's own (said in the log, SLICE.txt and slice.json).

THE CUT. The window files are one recording cut on the plan lock (window frame f = recording rec_start + f; every file
starts at a keyframe), so the stretch is: the first covering file from its keyframe at or before the start, then each
next window file from its own first frame, stream-copied piece by piece (pipeline.match_ingest.cut_cmd) and joined
with the ingest's own concat listing (exact durations) straight into the final file together with the subtitle track
(one ffmpeg run, no joined intermediate), every piece and the whole proved by its frame count. The 4K files are
mirrored SPARSE in the app's cache keyed by the full object key (every window's file is called camera_0N.mp4) and
stamped with the object's size + ETag (a re-uploaded object is fetched again); a download cut short resumes; the
store is rebuilt every few minutes (role credentials last an hour under a longer sign-in).

The slice lands in the slices folder as <run>/<run>_<part>_<mm>m<ss>-<mm>m<ss>_m<first>-m<last>_<camera>_4k/ (the exact
half frames, so two different stretches never share a folder) holding <camera>_4k.mp4, frames.csv, SLICE.txt and
slice.json (written last; kind "4k"), built in a hidden .making- folder and renamed into place. An earlier slice of
the same stretch is checked for a viewer holding it BEFORE the download; one that a viewer grabs later leaves the new
build beside it as <name>_new-<token>, never deleted.
"""
from __future__ import annotations

import bisect
import collections
import csv
import datetime as dt
import json
import os
import secrets
import shutil
import struct
import subprocess
import time
from pathlib import Path

from .. import config, cv, models

DOWNLOAD_STEP = 64 << 20          # bytes fetched between two progress lines (and two cancel / sign-in checks)
STORE_REFRESH_S = 240             # rebuild the hub client this often (SsoSource refreshes role keys < 5 min before)
LABEL_PAD = 90                    # the labels run this many half frames before the stretch (the keyframe lead)
CHECK_PAD = 90                    # the plan-lock check pads the stretch this much (the measured locks sit -12..+4)
MAKING = ".making-"               # a 4K slice being built: <run>/.making-<name>-<token>, never listed
STAGES = {"checking": "Checking the 4K videos in the hub",
          "windows": "Reading the frame-lock of the windows",
          "fetching": "Downloading the 4K",
          "cutting": "Cutting and joining the 4K",
          "labelling": "Labelling the video"}


class K4Error(RuntimeError):
    """One line for the operator (a missing file, a gap in the recording ...)."""


def video_name(cam: str) -> str:
    return f"{cam}_4k.mp4"


def folder_name(run: str, word: str, f0: int, f1: int, cam: str) -> str:
    """The 720p name's readable mm:ss + the EXACT half frames (first and last, the m<frame> inspect_rig shows) + the
    camera: two stretches share a folder only when they are the same frames of the same camera."""
    from . import slices
    return f"{slices.folder_name(run, word, f0, f1)}_m{int(f0)}-m{int(f1) - 1}_{cam}_4k"


def window_key(match: str, window: str, cam: str) -> str:
    return f"{match}/windows/{window}/{cam}.mp4"


def _hmmss(h: int) -> str:
    """A half frame as mm:ss.s on the part's clock, TRUNCATED to the tenth (integer arithmetic): never 'mm:60.0',
    never later than the frame -- typed back into the start box it lands on this frame or up to two before."""
    md = cv.mod("match_deliver")
    h = int(h)
    if h < 0:                                        # a lead frame before the part's first: -mm:ss.s, rounded AWAY
        tenths = -(-(-h) * md.DELTA * 10 // md.TIMESCALE)
        m, t = divmod(tenths, 600)
        return f"-{m:02d}:{t // 10:02d}.{t % 10}"
    tenths = h * md.DELTA * 10 // md.TIMESCALE
    m, t = divmod(tenths, 600)
    return f"{m:02d}:{t // 10:02d}.{t % 10}"


# ── the files and the lock (pure) ────────────────────────────────────────────────────────────

def camera_files(plans: list, phase: str, cam: str) -> list[dict]:
    """Every window file of the camera in the part, across the plan chain, by recording start:
    {match, window, key, rec (recording frame of its frame 0), n (its frames)}. Absent cameras are left out."""
    md = cv.mod("match_deliver")
    out = []
    for p in plans:
        for w in p["windows"]:
            if md.phase_of(w["half"]) != phase:
                continue
            ce = (w.get("cams") or {}).get(cam) or {}
            if ce.get("status") == "absent" or "rec_start" not in ce or "frames" not in ce:
                continue
            out.append({"match": p["match"], "window": w["name"], "key": window_key(p["match"], w["name"], cam),
                        "rec": int(ce["rec_start"]), "n": int(ce["frames"])})
    out.sort(key=lambda x: (x["rec"], x["window"]))
    return out


def plan_recording(plans: list, phase: str, cam: str, f0: int, f1: int) -> tuple[int, int]:
    """The recording frames [a, b) the PLAN lock puts under half frames [f0, f1) -- the app's 720p clock; the measured
    lock sits within a few frames of it (the check stage pads it)."""
    md = cv.mod("match_deliver")
    H0 = md.half_clock(plans)[phase][0]
    off = int(plans[0]["offsets"][cam])
    return H0 + off + f0, H0 + off + f1


def owners(plans: list, phase: str, f0: int, f1: int) -> list[dict]:
    """The windows whose OWNED half frames (the join's overlap-midpoint split) meet [f0, f1): {name, match}."""
    fc = cv.mod("fetch_clip")
    owner = {w["name"]: p["match"] for p in plans for w in p["windows"]}
    return [{"name": n, "match": owner.get(n) or n.split("_h")[0], "lo": int(lo), "hi": int(hi)}
            for n, lo, hi in fc.windows_of(plans, phase, max(0, int(f0)), int(f1))]


def lock_frames(plans: list, phase: str, cam: str, f0: int, f1: int, syncs: dict) -> dict:
    """Half frames [f0, f1) -> the camera's recording frames on each OWNING window's lock (clip_inspect.frame_plan's
    rule). syncs = {window: MultiCamSync} (a window missing there uses its plan's own sync, marked 'plan').
    -> {"rows": [(h, R | None, window)], "lock": {window: "measured" | "plan"}, "shift": {window: [R - R_plan ...]}}."""
    md, mj, ci, fl = cv.mod("match_deliver"), cv.mod("match_join"), cv.mod("clip_inspect"), cv.mod("fusion_links")
    clock = md.half_clock(plans)
    H0, H1 = clock[phase]
    ws = mj.half_windows(plans, Path("."), phase, clock)
    if not ws:
        raise K4Error(f"the part {phase} has no windows")
    cuts = ci.owner_cuts(ws, H1 - H0)
    byname = {w["name"]: w for p in plans for w in p["windows"]}
    off_c = int(plans[0]["offsets"][cam])
    rows, lock, shift = [], {}, collections.defaultdict(set)
    plan_syncs = {}
    for h in range(max(0, int(f0)), int(f1)):
        i = max(0, min(bisect.bisect_right(cuts, h) - 1, len(ws) - 1))
        w = ws[i]
        name = w["name"]
        ce = (byname[name].get("cams") or {}).get(cam) or {}
        if ce.get("status") == "absent" or "rec_start" not in ce:
            rows.append((h, None, name))
            continue
        s = syncs.get(name)
        if s is None:
            if name not in plan_syncs:
                plan_syncs[name] = fl.MultiCamSync.from_dict(byname[name]["sync"])
            s = plan_syncs[name]
            lock[name] = "plan"
        else:
            lock.setdefault(name, "measured")
        if cam != s.reference and cam not in s.fmaps:
            rows.append((h, None, name))
            continue
        f = int(round(s.from_ref(cam, h - w["off"])))
        if not 0 <= f < int(ce.get("frames", 1 << 62)):
            rows.append((h, None, name))
            continue
        R = int(ce["rec_start"]) + f
        rows.append((h, R, name))
        shift[name].add(R - (H0 + off_c + h))
    return {"rows": rows, "lock": lock, "shift": {k: sorted(v) for k, v in shift.items()}}


def labels(rows: list, start: int, end: int) -> list[dict]:
    """Recording frames [start, end) -> one label each: {R, hs (the half frames whose owning lock names R), est (the
    half frame estimated from the nearest named frame, when none does), windows}."""
    by_r = collections.defaultdict(list)
    for h, R, w in rows:
        if R is not None:
            by_r[R].append((h, w))
    named = sorted(by_r)
    out = []
    for R in range(start, end):
        hit = by_r.get(R)
        if hit:
            out.append({"R": R, "hs": [h for h, _ in sorted(hit)], "est": None,
                        "windows": sorted({w for _, w in hit})})
            continue
        j = bisect.bisect_left(named, R)
        if j > 0:
            Rp = named[j - 1]
            est = max(h for h, _ in by_r[Rp]) + (R - Rp)
        elif named:
            Rn = named[0]
            est = min(h for h, _ in by_r[Rn]) - (Rn - R)
        else:
            est = None
        out.append({"R": R, "hs": [], "est": est, "windows": []})
    return out


def label_text(lab: dict) -> str:
    if lab["hs"]:
        return " / ".join(f"m{h}" for h in lab["hs"]) + f"  .  {_hmmss(lab['hs'][0])}"
    if lab["est"] is None:
        return ""
    return f"m{lab['est']}~  .  {_hmmss(lab['est'])}"


def pieces(files: list, start_hint: int, end: int, keyframes) -> dict:
    """The stream-copy pieces for recording frames [start, end): the latest window file holding start_hint, from its
    keyframe at or before it; then, while the stretch runs past the current file, the next file that BEGINS inside it
    and runs past its end, from its own first frame (a keyframe) -- never mid-GOP, never into a file nested inside the
    current one. keyframes(file) -> that file's keyframe frame indices.
    -> {"start": recording frame of the video's first frame, "pieces": [{file, a, b}] (file frames [a, b))}."""
    cover = [f for f in files if f["rec"] <= start_hint < f["rec"] + f["n"]]
    if not cover:
        raise K4Error(f"no 4K window file holds recording frame {start_hint:,} of this camera")
    # never START in a file another covering file contains (a nested or same-start shorter file ends early)
    cover = [f for f in cover if not any(g is not f and g["rec"] <= f["rec"] and g["rec"] + g["n"] >= f["rec"] + f["n"]
                                         and (g["rec"], g["n"]) != (f["rec"], f["n"]) for g in cover)] or cover
    cur = max(cover, key=lambda f: (f["rec"], f["n"], f["window"]))
    rel = start_hint - cur["rec"]
    kf = [k for k in (keyframes(cur) or [0]) if k <= rel]
    a = max(kf) if kf else 0
    start = cur["rec"] + a
    out, pos = [], start
    while True:
        cur_end = cur["rec"] + cur["n"]
        nxts = [f for f in files if cur["rec"] < f["rec"] <= cur_end and f["rec"] + f["n"] > cur_end]
        nxt = min(nxts, key=lambda f: (f["rec"], f["window"])) if nxts else None
        stop = min(end, cur_end)
        if nxt is not None and nxt["rec"] < stop:
            stop = nxt["rec"]
        out.append({"file": cur, "a": pos - cur["rec"], "b": stop - cur["rec"]})
        pos = stop
        if pos >= end:
            break
        if nxt is None:
            later = [f["rec"] for f in files if f["rec"] > pos]
            raise K4Error(f"the 4K of this camera has a gap: recording frames {pos:,}.."
                          f"{(min(later) if later else end) - 1:,} are in no window file")
        kn = keyframes(nxt) or [0]
        if 0 not in kn:
            raise K4Error(f"{nxt['window']}: its 4K file does not start on a keyframe -- cannot join it")
        cur = nxt
    return {"start": start, "pieces": out}


# ── availability (per part, per camera, per window) ──────────────────────────────────────────

def _objects(store, prefix: str) -> dict:
    """{key: (size, LastModified UTC)} under a prefix -- one listing (S3) or a folder walk (a LocalStore)."""
    out = {}
    if hasattr(store, "s3"):
        full = f"{store.prefix}/{prefix}" if getattr(store, "prefix", "") else prefix
        strip = len(store.prefix) + 1 if getattr(store, "prefix", "") else 0
        for page in store.s3.get_paginator("list_objects_v2").paginate(Bucket=store.bucket, Prefix=full):
            for o in page.get("Contents", []):
                lm = o["LastModified"]
                out[o["Key"][strip:]] = (int(o["Size"]), lm if lm.tzinfo else lm.replace(tzinfo=dt.timezone.utc))
        return out
    for k in store.list(prefix):
        try:
            st = store._p(k).stat()
        except OSError:
            continue
        out[k] = (st.st_size, dt.datetime.fromtimestamp(st.st_mtime, dt.timezone.utc))
    return out


def availability(store, plans: list) -> dict:
    """{phase: {available, problems, available_until, cams: {cam: {available, problem, bytes_per_frame, windows}}}}.
    Each camera's windows are listed on the part's clock -- {window, match, lo, hi, present, until} -- so the page
    judges the stretch typed against the windows it touches (one window gone or past its 30 days greys THAT stretch,
    not the part). A camera is available while any of its windows is; available_until = the earliest date of a
    present window (the part's summary)."""
    from . import slices
    md = cv.mod("match_deliver")
    clock = md.half_clock(plans)
    cams = sorted(plans[0]["offsets"])
    objs = {}
    for p in plans:
        objs.update(_objects(store, f"{p['match']}/windows/"))
    now = models.now()
    keep = dt.timedelta(days=slices.KEEP_DAYS)
    out = {}
    for phase in clock:
        H0 = clock[phase][0]
        per, untils = {}, []
        for c in cams:
            files = camera_files(plans, phase, c)
            off_c = int(plans[0]["offsets"][c])
            wins, size, frames = [], 0, 0
            for f in files:
                o = objs.get(f["key"])
                until = o[1] + keep if o else None
                ok = o is not None and until >= now
                lo = f["rec"] - H0 - off_c          # the FILE's span on the plan half clock (the job's own check)
                hi = lo + f["n"]
                wins.append({"window": f["window"], "match": f["match"], "lo": lo, "hi": hi, "present": o is not None,
                             "until": until.isoformat() if until else None, "ok": ok})
                if o is not None:
                    size, frames = size + o[0], frames + f["n"]
                    untils.append(until)
            good = [w for w in wins if w["ok"]]
            if not files:
                prob = f"{c} recorded nothing in this part"
            elif not good:
                prob = f"the 4K of {c} is no longer in the hub for this part"
            else:
                bad = [w["window"] for w in wins if not w["ok"]]
                prob = (f"the 4K of {c} is gone for {len(bad)} of its {len(wins)} windows ({', '.join(bad[:3])}"
                        f"{' ...' if len(bad) > 3 else ''}): a stretch there cannot be taken") if bad else None
            per[c] = {"available": bool(good), "problem": prob, "bytes_per_frame": (size / frames) if frames else None,
                      "windows": wins}
        problems = []
        if not any(v["available"] for v in per.values()):
            past = [u for u in untils if u < now]
            problems.append(f"the 4K videos expired on {max(past):%d %b %Y} (the hub keeps a match {slices.KEEP_DAYS} "
                            f"days)" if past else "the hub holds no 4K video of this part")
        live = [u for u in untils if u >= now]
        out[phase] = {"available": not problems, "problems": problems,
                      "available_until": min(live).isoformat() if live else None, "cams": per}
    return out


# ── the lock of each window, without pulling a world ─────────────────────────────────────────

def _sync_in(md_dir: Path, window: str):
    fl = cv.mod("fusion_links")
    world = md_dir / "out" / "fusion" / f"{window}_chain"
    for p in (world / "sync_used.json", md_dir / "calib" / f"sync_{window}.json"):
        if p.exists():
            return fl.load_sync(p), p
    return None, None


def _hub_sync_bytes(store, match: str, window: str, rerun: int | None) -> tuple[bytes, str] | tuple[None, None]:
    """The measured lock as ONE member of the fusion unit's checkpoints: the chain world's sync_used.json, else the
    calib sync 7a2 wrote; a re-run's checkpoints first, the newest tar holding it wins; only its byte range is read
    (the tar's index). (None, None) when no checkpoint index holds it."""
    mw = cv.mod("match_worker")
    fuse = mw.unit_id("fusion", window)
    uids = ([mw.rerun_uid(fuse, {"id": rerun})] if rerun else []) + [fuse]
    names = [f"out/fusion/{window}_chain/sync_used.json", f"calib/sync_{window}.json"]
    tars = {}
    for name in names:
        for uid in uids:
            if uid not in tars:
                tars[uid] = sorted((k for k in store.list(mw.k_ckpt_prefix(match, uid)) if k.endswith(".tar")),
                                   reverse=True)
            for key in tars[uid]:
                raw = store.get_bytes(mw.idx_key(key))
                if not raw:
                    continue
                for e in json.loads(raw):
                    if e[0] == name:
                        data = store.get_range(key, int(e[1]), int(e[1]) + int(e[2]))
                        if len(data) == int(e[2]):
                            return data, f"{key}:{name}"
    return None, None


def lock_syncs(job, wins: list, store_fn) -> dict:
    """{window: (MultiCamSync | None, where)} for the windows: the app's pulled copy (the same run or re-run), else
    the laptop's pulls (never for a window a re-run replaced), else the hub checkpoint member (cached on the app's
    disk under sync4k/). Nothing is pulled or linked."""
    from . import slices
    fl = cv.mod("fusion_links")
    root = config.slice_work_dir() / "windows"
    cache = config.slice_work_dir() / "sync4k"
    pulls = Path(job.env.pulls_root) if getattr(job.env, "pulls_root", None) else None
    if pulls is not None and not pulls.is_dir():
        pulls = None
    out = {}
    for w in wins:
        if job.cancel_asked.is_set():
            raise slices.Cancelled()
        name, m = w["name"], w["match"]
        rr = job.reruns.get(name) if m == job.run else None
        s = where = None
        had = slices._sources(root, m).get(name)
        if had and had.get("rerun") == rr and slices._complete(root, m, name):
            s, where = _sync_in(root / m / name / "match", name)
        if s is None and rr is None and pulls is not None and slices._complete(pulls, m, name):
            s, where = _sync_in(pulls / m / name / "match", name)
        if s is None:
            cp = cache / m / (f"{name}@r{rr}.json" if rr else f"{name}.json")
            if cp.exists():
                s, where = fl.load_sync(cp), cp
            else:
                data, where = _hub_sync_bytes(store_fn(), m, name, rr)
                if data is not None:
                    cp.parent.mkdir(parents=True, exist_ok=True)
                    tmp = cp.with_name(cp.name + ".tmp")
                    tmp.write_bytes(data)
                    os.replace(tmp, cp)
                    s = fl.load_sync(cp)
        if s is not None and s.reference != job.plans[0]["reference"]:
            raise K4Error(f"{name}: its frame-lock's reference {s.reference} is not the plan's "
                          f"{job.plans[0]['reference']}")
        out[name] = (s, str(where) if where else None)
    return out


# ── the 4K files ─────────────────────────────────────────────────────────────────────────────

def _stamp(store, key: str):
    """(size, ETag) of a hub object -- (size, mtime) for a LocalStore; None when it is not there."""
    if hasattr(store, "s3"):
        k = f"{store.prefix}/{key}" if getattr(store, "prefix", "") else key
        try:
            h = store.s3.head_object(Bucket=store.bucket, Key=k)
        except Exception as e:     # noqa: BLE001
            code = str(getattr(e, "response", {}).get("Error", {}).get("Code", ""))
            if code in ("404", "NoSuchKey", "NotFound"):
                return None
            raise
        return [int(h["ContentLength"]), str(h.get("ETag", ""))]
    try:
        st = store._p(key).stat()
    except OSError:
        return None
    return [st.st_size, st.st_mtime_ns]


def _drop_mirror(local: Path) -> None:
    for p in (local, local.with_name(local.name + ".have.json"), local.with_name(local.name + ".src.json")):
        p.unlink(missing_ok=True)


def _mirror(job, store, f: dict, root: Path | None = None):
    """The sparse mirror of one 4K window file, keyed by its whole object key, its index read, its frame count proved
    against the plan. A mirror whose recorded object (size + ETag) is not the hub's now is dropped first -- a re-upload
    never mixes with old bytes -- and one whose index will not parse is dropped and fetched once more. `root` = the
    mirrors' folder (default the slices' cache4k; the Verify tab keeps its own, so it never writes a mirror a running
    slice is filling -- RangeMirror has no file lock)."""
    fc, mi = cv.mod("fetch_clip"), cv.mod("mp4_index")
    local = (root or config.slice_work_dir() / "cache4k") / f["key"]
    src_p = local.with_name(local.name + ".src.json")
    st = _stamp(store, f["key"])
    if st is None:
        raise K4Error(f"{f['key']} is not in the hub any more")
    try:
        rec = json.loads(src_p.read_text()) if src_p.exists() else None
    except (OSError, ValueError):
        rec = None
    if rec != st:
        _drop_mirror(local)
    for attempt in (1, 2):
        m = fc.RangeMirror(store, f["key"], local, log=job.log)
        try:
            m.open()
            local.parent.mkdir(parents=True, exist_ok=True)
            src_p.write_text(json.dumps(st))
            m.ensure_index()
            idx = mi.video_index(m.local)
        except FileNotFoundError as e:
            raise K4Error(f"{f['key']} is not in the hub any more") from e
        except (ValueError, OSError, IndexError, KeyError, struct.error) as e:
            if attempt == 2:
                raise K4Error(f"{f['key']}: its index cannot be read ({type(e).__name__}: {e})") from e
            _drop_mirror(local)
            continue
        break
    if idx["frames"] != f["n"]:
        raise K4Error(f"{f['key']}: the file holds {idx['frames']:,} frames, the plan says {f['n']:,}")
    if idx.get("reordered"):
        raise K4Error(f"{f['key']}: B-frames -- a stream copy would not be frame-exact")
    return m, idx


def _work_list(plan_pieces: list, mirrors: dict) -> tuple[list, int]:
    """[(mirror, a, b)] still to fetch in DOWNLOAD_STEP pieces + the bytes the cut pieces will hold."""
    mi = cv.mod("mp4_index")
    fps = cv.mod("fetch_clip").FPS
    work, piece_bytes = [], 0
    for pc in plan_pieces:
        m, _idx = mirrors[pc["file"]["key"]]
        spans = mi.sample_spans(m.local, [(pc["a"] / fps, pc["b"] / fps)])
        piece_bytes += sum(b - a for a, b in spans)
        for a, b in spans:
            for x, y in m._missing(max(0, a), min(m.size, b)):
                for c in range(x, y, DOWNLOAD_STEP):
                    work.append((m, c, min(y, c + DOWNLOAD_STEP)))
    return work, piece_bytes


def _free(path: Path) -> int | None:
    try:
        path.mkdir(parents=True, exist_ok=True)
        return shutil.disk_usage(path).free
    except OSError:
        return None


def _check_space(work: list, piece_bytes: int) -> None:
    """Refuse in plain words when the app's disk or the slices folder clearly cannot hold the job: the download still
    to come + the cut pieces on the app's disk, the finished video in the slices folder (+5 % and 256 MB headroom)."""
    gb = lambda n: f"{n / 1e9:,.1f} GB"                          # noqa: E731
    head = 256 << 20
    need_work = sum(b - a for _m, a, b in work) + int(piece_bytes * 1.05) + head
    need_out = int(piece_bytes * 1.05) + head
    fw, fo = _free(config.slice_work_dir()), _free(config.slices_dir())
    try:
        same = os.stat(config.slice_work_dir()).st_dev == os.stat(config.slices_dir()).st_dev
    except OSError:
        same = False
    if same:                                         # one disk holds both: the download, the pieces AND the video
        need_work, need_out, fo = need_work + need_out - head, 0, None
    short = []
    if fw is not None and fw < need_work:
        short.append(f"{gb(need_work)} on the app's disk ({gb(fw)} free -- Clear the slice cache frees the downloads)")
    if fo is not None and fo < need_out:
        short.append(f"{gb(need_out)} in the slices folder ({gb(fo)} free)")
    if short:
        raise K4Error("not enough room for this 4K stretch: it needs " + " and ".join(short)
                      + " -- free some space or pick a shorter stretch")


def _download(job, work: list, mirrors: dict) -> int:
    """Fetch the work list DOWNLOAD_STEP at a time: a progress line between steps (the cancel point), the sign-in
    checked before each, the hub client rebuilt every STORE_REFRESH_S (and once more when the role keys behind a live
    sign-in lapse mid-step). -> bytes fetched."""
    from . import slices
    total = sum(b - a for _m, a, b in work)
    if total == 0:
        job.note("  every byte is already in the app's cache")
        return 0
    job.log(f"  {total / 1e6:,.0f} MB to download")
    got, store, built = 0, None, 0.0
    for m, a, b in work:
        if not job.session.alive:
            raise slices.SessionExpired(slices.EXPIRED)
        if store is None or time.monotonic() - built > STORE_REFRESH_S:
            store, built = slices.job_store(job), time.monotonic()
        m.store = store
        try:
            m.ensure([(a, b)])
        except Exception as e:     # noqa: BLE001
            if not (slices.expired(e) and job.session.alive):
                raise
            store, built = slices.job_store(job), time.monotonic()      # the role keys lapsed, the sign-in did not
            m.store = store
            m.ensure([(a, b)])
        got += b - a
        job.log(f"  downloaded {got / 1e6:,.0f} of {total / 1e6:,.0f} MB ({100 * got / total:.0f} %)")
    return got


# ── the outputs ──────────────────────────────────────────────────────────────────────────────

def _run_ff(cmd: list, what: str) -> None:
    r = subprocess.run([str(x) for x in cmd], capture_output=True, text=True)
    if r.returncode != 0:
        raise K4Error(f"{what} failed: {(r.stderr or '').strip()[-400:]}")


def _srt_time(v: int) -> str:
    """Frame v's start, FLOORED to the millisecond: a cue never starts after its frame's pts (v x 1001/30000 s), so
    every frame shows its own line (rounding to the nearest ms showed the previous frame's on about half of them)."""
    md = cv.mod("match_deliver")
    ms = v * md.DELTA * 1000 // md.TIMESCALE
    h, r = divmod(ms, 3_600_000)
    m, r = divmod(r, 60_000)
    s, r = divmod(r, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{r:03d}"


def write_srt(path: Path, labs: list, cam: str) -> None:
    out = []
    for v, lab in enumerate(labs):
        t = label_text(lab)
        if not t:
            continue
        out.append(f"{len(out) + 1}\n{_srt_time(v)} --> {_srt_time(v + 1)}\n{cam}  {t}\n")
    path.write_text("\n".join(out), encoding="utf-8")


def write_frames_csv(path: Path, labs: list, src: list) -> None:
    """One row per video frame: the recording frame, the half frame(s) (estimated ones marked), the window whose lock
    named it, and the 4K window file + frame it was copied from."""
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["video_frame", "recording_frame", "half_frame", "estimated", "lock_window", "source_file",
                    "source_frame"])
        for v, lab in enumerate(labs):
            hs = "|".join(str(h) for h in lab["hs"]) if lab["hs"] else ("" if lab["est"] is None else str(lab["est"]))
            w.writerow([v, lab["R"], hs, 0 if lab["hs"] else 1, "|".join(lab["windows"]), src[v][0], src[v][1]])


def mux_cmd(ff: str, listing: Path, srt: Path, dst: Path) -> list:
    """The pieces (the concat listing) and the half-frame subtitles straight into the final mp4: the video stream-copied
    onto the exact 1001/30000 grid (as the ingest's concat_cmd), the subtitle track default-on."""
    md = cv.mod("match_deliver")
    return [ff, "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", listing,
            "-f", "srt", "-i", srt, "-map", "0:v:0", "-map", "1:0", "-c:v", "copy", "-c:s", "mov_text",
            "-video_track_timescale", md.TIMESCALE, "-bsf:v", f"setts=ts=N*{md.DELTA}",
            "-disposition:s:0", "default", "-metadata:s:s:0", "language=eng", "-f", "mp4", dst]


# ── the job ──────────────────────────────────────────────────────────────────────────────────

def _probe_aside(job, d: Path) -> None:
    """An earlier slice of the SAME stretch is replaced at the end: make sure now (before the download) that no viewer
    holds it -- renamed away and straight back under the slices lock; Windows refuses the rename whole."""
    from . import slices
    if not d.exists():
        return
    tomb = d.parent / f"{slices.TOMB}{d.name}-{secrets.token_hex(6)}"
    with slices._LOCK:
        try:
            os.rename(d, tomb)
        except FileNotFoundError:
            return
        except OSError as e:
            raise slices.Reslice(f"the earlier {d.name} is open in another program -- close the player on it, then "
                                 "get the 4K again (nothing was changed)") from e
        os.rename(tomb, d)


def _rename_retry(src: Path, dst: Path, tries: int = 5) -> None:
    """os.rename, retried with a short backoff (an indexer / antivirus / thumbnailer holding a file for a moment) --
    the sleeps never under the slices lock."""
    for i in range(tries):
        try:
            os.rename(src, dst)
            return
        except FileNotFoundError:
            raise
        except OSError:
            if i == tries - 1:
                raise
            time.sleep(0.5 * (i + 1))


def _place(job, making: Path, d: Path, meta: dict) -> Path:
    """Into place: the earlier same-stretch slice set aside under the slices lock (job.tomb, so the job's finally
    restores it on any failure), then the build renamed in (retried, outside the lock; job.placing guards <name>
    meanwhile). If the earlier one cannot be set aside now (a viewer took it during the job) or the rename keeps
    failing, the earlier slice goes back and the finished build stays VISIBLE beside it as <name>_new-<token> --
    never deleted -- and K4Error says where; if even that rename fails, the build stays where it is and K4Error says
    that. -> the folder it landed in."""
    from . import slices
    with slices._LOCK:
        job.placing = True
    try:
        try:
            with slices._LOCK:
                job.tomb = slices._set_aside(job, d)
            _rename_retry(making, d)
            return d
        except (slices.Reslice, OSError) as e:
            cause = e
        if job.tomb is not None and job.tomb.exists() and not d.exists():
            try:
                os.rename(job.tomb, d)
                job.tomb = None
            except OSError:
                pass                                 # the job's finally tries again (_put_back)
        why = (f"the earlier {d.name} is open in another program" if isinstance(cause, slices.Reslice)
               else f"the new 4K could not be renamed into place ({cause})")
        alt = d.parent / f"{d.name}_new-{secrets.token_hex(3)}"
        try:
            _rename_retry(making, alt)
        except OSError:
            job.kept = making                        # never deleted by this job
            raise K4Error(f"{why}, and the finished 4K could not be moved beside it either: it is in the hidden "
                          f"folder {slices.host_path(job.run, making.name)} -- copy {video_name(job.camera)} out "
                          f"of it before the next 4K slice (which clears it)") from cause
        job.kept = alt
        try:
            full = json.loads((alt / "slice.json").read_text(encoding="utf-8"))
            video = full.get("video") or video_name(job.camera)
            full.update(name=alt.name, host_path=slices.host_path(job.run, alt.name),
                        video_host_path=slices.host_path(job.run, alt.name, video))
            slices._write_whole(alt / "slice.json", json.dumps(full, indent=1))
        except (OSError, ValueError):
            pass
        raise K4Error(f"{why}, so the new 4K was kept beside it as {alt.name} -- close the player and use that "
                      f"one") from cause
    finally:
        job.placing = False


def run(job) -> None:
    """The 4K job (slices._run hands a kind '4k' job here): check -> lock -> download -> cut -> label -> into place.
    Every failure leaves the slices folder as it was (or, after a finished build, the build beside it); nothing that
    can fail runs before the state is set."""
    from . import slices
    job.state, job.started = "running", models.now()
    d = making = tmp = None
    placed = False
    job.tomb, job.kept = None, None
    try:
        fc, md, mi, mg = cv.mod("fetch_clip"), cv.mod("match_deliver"), cv.mod("mp4_index"), cv.mod("match_ingest")
        slices.sweep_orphans()                       # what a restart left (one job at a time: nothing else is live)
        root = config.slices_dir() / job.run
        d = root / job.name
        making = root / f"{MAKING}{job.name}-{secrets.token_hex(6)}"
        tmp = config.slice_work_dir() / "tmp4k" / job.id
        cam = job.camera
        # ── checking: the camera's 4K files over the stretch (the plan lock, padded) are in the hub; an earlier slice
        #    of this stretch is not held by a viewer
        slices._stage(job, "checking")
        store = slices.job_store(job)
        files = camera_files(job.plans, job.phase, cam)
        if not files:
            raise K4Error(f"{cam} recorded nothing in {job.label}")
        pa, pb = plan_recording(job.plans, job.phase, cam, job.from_f, job.to_f)
        near = [f for f in files if f["rec"] < pb + CHECK_PAD and f["rec"] + f["n"] > pa - CHECK_PAD]
        gone = [f["window"] for f in near if _stamp(store, f["key"]) is None]      # 404 only; a refusal raises
        if gone:
            raise K4Error(f"the 4K of {cam} is no longer in the hub for {', '.join(gone)} (the hub keeps a match "
                          f"{slices.KEEP_DAYS} days)")
        job.note(f"  {cam}: {len(near)} 4K window file(s) cover the stretch")
        _probe_aside(job, d)
        # ── the lock: every window owning the stretch, and the lead before it
        slices._stage(job, "windows")
        wins = owners(job.plans, job.phase, job.from_f - LABEL_PAD, job.to_f)
        sy = lock_syncs(job, wins, lambda: slices.job_store(job))
        syncs = {w: s for w, (s, _where) in sy.items() if s is not None}
        for w in wins:
            s, where = sy[w["name"]]
            job.note(f"  {w['name']}: " + (f"measured lock ({Path(where).name if where else '?'})" if s is not None
                                           else "no measured lock found -- the plan's own lock"))
        lk = lock_frames(job.plans, job.phase, cam, job.from_f, job.to_f, syncs)
        rs = [R for _h, R, _w in lk["rows"] if R is not None]
        if not rs:
            raise K4Error(f"{cam} has no frame in this stretch (absent from its windows)")
        holes = sum(1 for _h, R, _w in lk["rows"] if R is None)
        for w, how in sorted(lk["lock"].items()):
            sh = lk["shift"].get(w) or [0]
            job.note(f"  {w}: {how} lock, {cam} {sh[0]:+d}" + (f"..{sh[-1]:+d}" if len(sh) > 1 else "")
                     + " f from the app's 720p video")
        if holes:
            job.note(f"  {holes} half frame(s) of the stretch have no {cam} frame (absent from a window)")
        r0, r1 = min(rs), max(rs) + 1
        # labels: 90 frames wider, so the lead is named by ITS owning window; a lead frame only a plan lock names
        # stays an estimate
        wide = lock_frames(job.plans, job.phase, cam, job.from_f - LABEL_PAD, job.to_f, syncs)
        lab_rows = [(h, R, w) for h, R, w in wide["rows"] if h >= job.from_f or wide["lock"].get(w) == "measured"]
        # ── fetching: index every file the cut may touch, then the bytes the pieces read
        slices._stage(job, "fetching")
        store = slices.job_store(job)
        mirrors = {}
        cand = [f for f in files if f["rec"] <= r1 and f["rec"] + f["n"] > r0]
        for f in cand:
            mirrors[f["key"]] = _mirror(job, store, f)
        pp = pieces(cand, r0, r1, lambda f: mirrors[f["key"]][1]["keyframes"] or list(range(f["n"])))
        start = pp["start"]
        job.note(f"  {len(pp['pieces'])} piece(s): " + ", ".join(
            f"{p['file']['window']} f{p['a']}..f{p['b'] - 1}" for p in pp["pieces"])
            + (f"; {r0 - start} lead frame(s) from the keyframe" if r0 > start else ""))
        work, piece_bytes = _work_list(pp["pieces"], mirrors)
        _check_space(work, piece_bytes)
        got = _download(job, work, mirrors)
        # ── cutting: piece by piece, then pieces + the half-frame line into the final file in one run
        slices._stage(job, "cutting", need_session=False)
        ff = md.ffmpeg_exe()
        slices.remove_tree(tmp)
        tmp.mkdir(parents=True, exist_ok=True)
        parts = []
        for i, p in enumerate(pp["pieces"]):
            n = p["b"] - p["a"]
            dst = tmp / f"piece{i:02d}.mp4"
            m, _idx = mirrors[p["file"]["key"]]
            _run_ff(mg.cut_cmd(ff, m.local, p["a"], n, dst, audio=False), f"cutting {p['file']['window']}")
            k = mi.video_index(dst)["frames"]
            if k != n:
                raise K4Error(f"{p['file']['window']}: the cut holds {k} frames, expected {n}")
            parts.append((dst, n))
            job.log(f"  cut {p['file']['window']}: {n:,} frames")
        N = r1 - start
        labs = labels(lab_rows, start, r1)
        src = []
        for p in pp["pieces"]:
            src += [(p["file"]["window"], j) for j in range(p["a"], p["b"])]
        listing = tmp / "join.txt"
        listing.write_text(mg.concat_listing(parts), encoding="utf-8")
        srt = tmp / "frames.srt"
        write_srt(srt, labs, cam)
        slices.remove_tree(making)
        making.mkdir(parents=True)
        out = making / video_name(cam)
        job.log("  joining the pieces with the half-frame line (a subtitle track)")
        r = subprocess.run([str(x) for x in mux_cmd(ff, listing, srt, out)], capture_output=True, text=True)
        subs = r.returncode == 0 and out.exists()
        if not subs:
            job.note(f"  the subtitle track could not be added ({(r.stderr or '').strip()[-200:]}): the half frames "
                     f"go beside the video as {Path(video_name(cam)).stem}.srt")
            out.unlink(missing_ok=True)
            _run_ff(mg.concat_cmd(ff, listing, out, audio=False), "joining the pieces")
            (making / f"{Path(video_name(cam)).stem}.srt").write_bytes(srt.read_bytes())
        try:
            slices.remove_tree(tmp)                  # the pieces are in the final file: free the app's disk now
        except OSError as e:
            job.note(f"  the pieces stay until the end of the job: {e}")
        vi = mi.video_index(out)
        if vi["frames"] != N:
            raise K4Error(f"{out.name} holds {vi['frames']:,} frames, expected {N:,}")
        write_frames_csv(making / "frames.csv", labs, src)
        # ── labelling: SLICE.txt + slice.json (last), then into place
        slices._stage(job, "labelling", need_session=False)
        meta = _label(job, making, d.name, cam, start, r1, r0, pp, lk, wins, sy, N, out, subs, got)
        _place(job, making, d, meta)
        placed = True
        job.result = meta
        job.state, job.stage = "done", "done"
        job.note(f"done: {meta['video_host_path']}")
    except slices.Cancelled:
        job.state = "cancelled"
        job.note("cancelled -- nothing was kept in the slices folder; the cache keeps what was downloaded")
    except BaseException as e:     # noqa: BLE001 -- a job thread must always end in a state the page can show
        try:
            if isinstance(e, (K4Error, slices.Reslice)):
                why = str(e)
            elif slices.expired(e) and getattr(job.session, "alive", False):
                why = ("the AWS credentials behind your sign-in lapsed mid-download -- get the 4K again (what was "
                       "downloaded is cached)")
            else:
                why = slices.plain_error(e)
        except Exception:          # noqa: BLE001
            why = f"{type(e).__name__}: {e}"
        job.state, job.error = "failed", why
        job.note(f"failed: {why}")
    finally:
        try:
            if making is not None and not placed and getattr(job, "kept", None) is None:
                slices.remove_tree(making)
            if tmp is not None:
                slices.remove_tree(tmp)
        except OSError as e:
            job.note(f"  could not tidy up: {e}")
        if d is not None and getattr(job, "tomb", None) is not None:
            slices._put_back(job, d, job.tomb, placed)
        slices._audit_end(job)
        job.ended = models.now()


def _label(job, making: Path, name: str, cam: str, start: int, r1: int, r0: int, pp: dict, lk: dict, wins: list,
           sy: dict, N: int, out: Path, subs: bool, got: int) -> dict:
    from . import slices
    fc, md = cv.mod("fetch_clip"), cv.mod("match_deliver")
    h0 = md.half_clock(job.plans)[job.phase][0]
    host = slices.host_path(job.run, name)
    vhost = slices.host_path(job.run, name, out.name)
    ref = job.plans[0].get("reference")
    made = models.now().isoformat()
    size = out.stat().st_size
    used = [{"name": w["name"], "match": w["match"], "lock": "measured" if sy[w["name"]][0] is not None else "plan",
             "from": sy[w["name"]][1]} for w in wins]
    meta = {"kind": "4k", "name": name, "run": job.run, "role": job.role, "part": job.label, "phase": job.phase,
            "camera": cam, "from_f": job.from_f, "to_f": job.to_f, "from": slices._mmss(job.from_f),
            "to": slices._mmss(job.to_f, True), "seconds": round((job.to_f - job.from_f) / fc.FPS, 1),
            "reference": ref, "reference_from_f": h0 + job.from_f, "reference_to_f": h0 + job.to_f,
            "video": out.name, "frames": N, "lead": r0 - start, "recording": [start, r1],
            "subtitles": subs, "lock": lk["lock"], "shift": lk["shift"],
            "pieces": [{"window": p["file"]["window"], "match": p["file"]["match"], "from": p["a"], "to": p["b"]}
                       for p in pp["pieces"]],
            "windows": used, "size_bytes": size, "downloaded_bytes": got,
            "host_path": host, "video_host_path": vhost, "made": made, "made_by": job.actor}
    role = {"sample": "the sample", "full": "the full game", "clip": "a clip"}.get(job.role or "", "the game")

    def lock_word(w, how):
        sh = lk["shift"].get(w)
        return f"{w} ({how}" + ("" if sh in (None, [0]) else " " + "/".join(f"{s:+d}" for s in sh) + " f") + ")"
    locks = ", ".join(lock_word(w, how) for w, how in sorted(lk["lock"].items())) or "none"
    plan_only = sorted(w for w, how in lk["lock"].items() if how == "plan")
    txt = [f"Gamescope 4K slice -- {name}", "",
           f"Run        {job.run} ({role})",
           f"Part       {job.label}",
           f"Camera     {cam}",
           f"Stretch    {meta['from']} - {meta['to']} on the part's clock (half frames m{job.from_f} - m{job.to_f - 1}, "
           f"{meta['seconds']:g} s)",
           f"Video      {out.name}: {N:,} frames of 4K, {size / 1e6:,.0f} MB -- the camera's own recording, "
           f"stream-copied (nothing re-encoded)",
           f"Lead       {r0 - start} frame(s) before the start (a cut begins on a keyframe)",
           f"Recording  {cam} frames {start:,} - {r1 - 1:,}",
           f"Lock       {locks}",
           f"From       " + ", ".join(f"{p['file']['window']} (frames {p['a']:,}-{p['b'] - 1:,})" for p in pp["pieces"]),
           f"Made       {made} by {(job.actor or '?').rsplit('/', 1)[-1]}", ""]
    if plan_only:
        txt += [f"NOTE: no measured frame-lock was found for {', '.join(plan_only)}: those frames are labelled on the",
                "plan's lock (the app's 720p clock), which can sit a few frames off what inspect_rig shows.", ""]
    txt += ["Each frame's half frame (the m<frame> inspect_rig shows for this camera, on the window worlds' measured",
            "frame-lock) is " + ("the video's subtitle line" if subs else f"in {Path(out.name).stem}.srt beside it")
            + " and in frames.csv. 'm12345~' = estimated (a frame no measured lock",
            "names: a forward step at a seam); 'm12340 / m12352' = a frame two windows' locks both name.", "",
            "The video is HEVC: VLC plays it (the Windows player needs the HEVC extension)."]
    (making / "SLICE.txt").write_text("\r\n".join(txt), encoding="utf-8")
    slices._write_whole(making / "slice.json", json.dumps(meta, indent=1))      # last: the slice is finished
    return {"kind": "4k", "name": name, "host_path": host, "video_host_path": vhost, "camera": cam, "frames": N,
            "size_bytes": size, "subtitles": subs, "inspect": False, "commands": None}
