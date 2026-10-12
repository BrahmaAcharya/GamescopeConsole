"""Slice: a section of a processed run, pulled to the laptop to look at -- no reprocessing (5 Oct 2026, agreed with
the user: "Yes. Let's build it").

Any processed run -- a full game, a 5 + 5 sample, a 1-2 minute clip -- shows one bar per PART of its plan (a half, a
sample stretch, the clip), labelled by the run's role. The operator picks a start and an end (at most 10 minutes) and
the app pulls exactly that section with the pipeline's own fetch_clip.fetch(): the four cameras' 720p stretch
(stream-copy cuts from the delivered proxies), the data sliced from the delivered zip, the window worlds inspect_rig
needs, the inspect world. Nothing re-runs.

Disks: the zips, the sparse 720p mirrors and the pulled windows stay on the app's data volume (slice_work_dir(): cache/
+ windows/) and are reused by the next slice; only the finished slice lands in the laptop folder mounted at /slices
(slices_dir()), as <run>/<run>_<part word>_<mm>m<ss>-<mm>m<ss>/ with a SLICE.txt saying what it is. Every path inside
it is rewritten onto the host's folder (fetch(host_root=)), so the user opens it from the commands the page prints --
the app never opens a viewer.

Windows: the ones the slice owns (the join's overlap-midpoint split, fetch_clip.windows_of) are reused when the app
already holds them complete, else LINKED from the laptop's own pulls (the environment's pulls root, read-only) when
complete there, else lean-pulled from the hub (match_worker.pull_window) -- from the newest finished re-run of this
run when one covers the window, since the newest delivered zip was built from it.

Jobs: in this process's memory (like the signed-in sessions), one running at a time app-wide, one thread each, holding
the requesting operator's session: before every stage that reads the hub the session's expiry is checked (never after
fetch() has returned -- the labelling reads nothing), and every hub read uses that operator's credentials. Cancel is
soft: the job's log callback raises at the CV's next log line, and fetch() removes a half-built clip folder on any
exception.

The slices folder: slice.json, written LAST by the labelling, marks a finished slice; any other folder of a run (a slice
a restart or a crash cut short) is listed incomplete, with Delete. Delete renames the folder to a hidden tombstone
first, so a slice open in a viewer is refused whole (409) instead of half-removed; Clear the slice cache sweeps any
tombstone left behind.
"""
from __future__ import annotations

import collections
import copy
import datetime as dt
import json
import logging
import math
import os
import re
import secrets
import stat
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy.orm import Session

from .. import config, cv, models

log = logging.getLogger("gsconsole.slices")

MAX_FRAMES = round(600 * 30000 / 1001)          # 10 minutes on the 1001/30000 clock
FULL_PART_FRAMES = 36000                        # 20 minutes: a legacy game whose every part is this long is a full game
KEEP_DAYS = 30                                  # the hub keeps a match's data 30 days (the bucket's rule)
LOG_LINES = 200
KEEP_JOBS = 50
EXPIRED = "your AWS sign-in expired -- sign in again and slice again (what was fetched is cached)"
EXPIRED_CODES = ("ExpiredToken", "ExpiredTokenException", "UnrecognizedClientException", "InvalidClientTokenId",
                 "InvalidToken")
STAGES = {"checking": "Checking the delivered videos and data",
          "windows": "Getting the window worlds inspect_rig needs",
          "fetching": "Cutting the videos and slicing the data",
          "labelling": "Labelling the slice"}
STAGE_WORDS = {"queued": "Waiting to start", "done": "Done"}
SOURCES = ".slice_sources.json"                 # beside a match's pulled windows: where each came from
MARKERS = ("slice.json", "clip.json")           # a slice folder's done marker, then its clip: removed LAST, in order
TOMB = ".deleting-"                             # a slice being deleted: <run>/.deleting-<name>-<token>, never listed


# ── parts and their labels ───────────────────────────────────────────────────────────────────

def part_label(role: str | None, phase: str) -> tuple[str, str]:
    """(label, folder word) of one part of a run's plan, by the run's role (effective_role: None = not known, so the
    neutral 'Part N' -- a smoke window is no half)."""
    m = re.fullmatch(r"h(\d+)", str(phase or ""))
    n = int(m.group(1)) if m else None
    if role == "sample" and n in (1, 2):
        return ("Stretch 1 (early)", "stretch1-early") if n == 1 else ("Stretch 2 (late)", "stretch2-late")
    if role == "clip" and n == 1:
        return "The clip", "clip"
    if role in ("full", "game") and n in (1, 2):
        return ("First half", "first-half") if n == 1 else ("Second half", "second-half")
    if n is not None:
        return f"Part {n}", f"part{n}"
    return f"Part {phase}", f"part-{phase}"


def effective_role(s: Session, run: models.Game, plans: list | None = None) -> str | None:
    """The run's role. A game made before runs existed has none (NULL): its plans say what it is -- a run another
    game's plan was cut around is a 'sample' (c19's plan `done` names smp; or another game's done_matches does), a
    run whose own plan was cut around others (it has a `done` key) or whose every part is >= 20 minutes is a 'full'
    game; else None, and the parts get neutral labels (Part 1 / part1 -- the smoke windows)."""
    if run.role is not None:
        return run.role
    for g in s.query(models.Game).filter(models.Game.id != run.id):
        done = {d.get("match") for d in ((g.plan or {}).get("done") or []) if isinstance(d, dict)}
        if run.slug in done or run.slug in (g.done_matches or []):
            return "sample"
    if "done" in (run.plan or {}):
        return "full"
    plans = plans if plans is not None else plans_of(s, run)
    if plans:
        clock = cv.mod("match_deliver").half_clock(plans)
        if clock and all(h1 - h0 >= FULL_PART_FRAMES for h0, h1 in clock.values()):
            return "full"
    return None


def plans_of(s: Session, run: models.Game) -> list | None:
    """The run's plan first, then the plan of every match it was cut around (fetch_clip's plan_chain, from the
    console's snapshots). The plan's own `done` list names them (what the fleet joins); a plan without the key
    falls back to the run's done_matches. None when the run or any of those matches has no plan here."""
    if not run.plan:
        return None
    if "done" in run.plan:
        done = sorted({d["match"] for d in run.plan.get("done") or []})
    else:
        done = sorted(set(run.done_matches or []))
    plans = [copy.deepcopy(run.plan)]
    for slug in done:
        g = s.query(models.Game).filter_by(slug=slug).one_or_none()
        if g is None or not g.plan:
            return None
        plans.append(copy.deepcopy(g.plan))
    return plans


def no_plan(s: Session, run: models.Game) -> str:
    if not run.plan:
        return f"{run.slug} has no plan yet -- nothing to slice"
    return f"{run.slug} was cut around a match whose plan is not in the console -- nothing to slice"


def _mmss(frames: float, end: bool = False) -> str:
    """mm:ss on the 1001/30000 clock; a START rounds down, an END to the nearest second (the folder name's rule)."""
    s = max(0.0, frames) / cv.mod("fetch_clip").FPS
    sec = int(round(s)) if end else int(math.floor(s))
    return f"{sec // 60:02d}:{sec % 60:02d}"


def folder_name(run: str, word: str, f0: int, f1: int) -> str:
    """<run>_<part word>_<mm>m<ss>-<mm>m<ss>: the start rounded DOWN, the end to the nearest second (clip_name's
    rule, on the part's clock)."""
    fps = cv.mod("fetch_clip").FPS

    def mm(sec):
        m, s = divmod(int(sec), 60)
        return f"{m:02d}m{s:02d}"
    return f"{run}_{word}_{mm(math.floor(f0 / fps))}-{mm(round(f1 / fps))}"


def _parts(run: models.Game, plans: list, role: str | None) -> list[dict]:
    fc, md = cv.mod("fetch_clip"), cv.mod("match_deliver")
    clock = md.half_clock(plans)
    owner = {w["name"]: p["match"] for p in plans for w in p["windows"]}
    marks = plans[0].get("marks_ref") or {}
    out = []
    for phase, (h0, h1) in clock.items():
        L = h1 - h0
        label, word = part_label(role, phase)
        mr = marks.get(phase) or [None, None]
        wins = []
        for name, lo, hi in fc.windows_of(plans, phase, 0, L):
            m = owner.get(name) or name.split("_h")[0]
            wins.append({"name": name, "match": m, "lo": int(lo), "hi": int(hi), "own": m == run.slug})
        out.append({"phase": phase, "label": label, "word": word, "frames": int(L), "h0": int(h0),
                    "kickoff": int(mr[0]) - h0 if mr[0] is not None else None,
                    "end_mark": int(mr[1]) - h0 if mr[1] is not None else None, "windows": wins})
    return out


def timeline(s: Session, run: models.Game, plans: list | None = None) -> dict:
    """The run's parts from its plan chain -- no S3. LookupError when there is nothing to slice."""
    plans = plans if plans is not None else plans_of(s, run)
    if plans is None:
        raise LookupError(no_plan(s, run))
    role = effective_role(s, run, plans)
    parts = _parts(run, plans, role)
    for p in parts:
        p.pop("h0")
    return {"run": run.slug, "role": role, "fps": cv.mod("fetch_clip").FPS, "max_frames": MAX_FRAMES,
            "reference": plans[0].get("reference"), "cameras": sorted(plans[0].get("offsets") or {}), "parts": parts}


# ── what the hub holds ───────────────────────────────────────────────────────────────────────

def hub_for(env, cs):
    """The fleet's hub through the operator's credentials (the tests swap this)."""
    return cv.hub_store(env, cs.aws(env.region))


def _last_modified(store, key: str) -> dt.datetime | None:
    """An object's LastModified (S3), or the file's mtime (a LocalStore); None on any error."""
    try:
        if hasattr(store, "s3"):
            k = f"{store.prefix}/{key}" if getattr(store, "prefix", "") else key
            lm = store.s3.head_object(Bucket=store.bucket, Key=k)["LastModified"]
            return lm if lm.tzinfo else lm.replace(tzinfo=dt.timezone.utc)
        return dt.datetime.fromtimestamp(store._p(key).stat().st_mtime, dt.timezone.utc)
    except Exception:              # noqa: BLE001 -- the date is a courtesy; presence is checked by size
        return None


def _zip_version(key: str | None) -> int | None:
    m = re.search(r"_data_v(\d+)\.zip$", str(key or ""))
    return int(m.group(1)) if m else None


def _whose(run_slug: str, match: str) -> str:
    return "this run's" if match == run_slug else f"the sample's ({match})"


def availability(store, run: models.Game, plans: list) -> dict:
    """{phase: {available, problems, zip_version, available_until}}: the newest data zip, every camera's 720p video,
    the chain's plans still in the hub -- and until when (the oldest of the chain's plan.json + the zip, + 30 days).
    Each missing piece is one plain problem line; available = no problem."""
    fc, md = cv.mod("fetch_clip"), cv.mod("match_deliver")
    clock = md.half_clock(plans)
    cams = sorted(plans[0]["offsets"])
    ages, gone = [], []
    for p in plans:
        k = f"{p['match']}/plan.json"
        if store.size(k) is None:
            gone.append(p["match"])
            continue
        lm = _last_modified(store, k)
        if lm:
            ages.append((lm, p["match"]))
    now = models.now()
    out = {}
    for phase in clock:
        problems, zv, dates = [], None, list(ages)
        for m in gone:
            problems.append(f"{_whose(run.slug, m)} files are no longer in the hub (it keeps a match {KEEP_DAYS} days)")
        try:
            zkey = fc.latest_zip(store, run.slug, phase)
            zv = _zip_version(zkey)
            lm = _last_modified(store, zkey)
            if lm:
                dates.append((lm, run.slug))
        except FileNotFoundError:
            problems.append("no data zip yet: the part is still processing")
        missing = [c for c in cams if store.size(f"{run.slug}/delivery/proxies/{c}_{phase}.mp4") is None]
        if missing:
            problems.append(f"the 720p videos are missing for {', '.join(missing)}")
        until = None
        if dates:
            lm, m = min(dates)
            until = lm + dt.timedelta(days=KEEP_DAYS)
            if until < now:
                problems.append(f"{_whose(run.slug, m)} files expired on {until:%d %b %Y} (the hub keeps a match "
                                f"{KEEP_DAYS} days)")
        out[phase] = {"available": not problems, "problems": problems, "zip_version": zv,
                      "available_until": until.isoformat() if until else None}
    return out


_AV_CACHE: dict = {}
_AV_LOCK = threading.Lock()
AV_TTL_S = 15                                   # the page polls while a job runs; the hub need not answer each poll


def availability_for(cs, env, run: models.Game, plans: list) -> dict:
    """availability() through the operator's session (a good answer is kept AV_TTL_S seconds). An expired session
    is raised (the page goes to sign-in); a development preview or a hub that cannot be read makes every part
    unavailable with the reason."""
    phases = list(cv.mod("match_deliver").half_clock(plans))
    key = (getattr(env, "id", None), run.slug, tuple(p["match"] for p in plans))
    with _AV_LOCK:
        hit = _AV_CACHE.get(key)
    if hit and hit[0] > time.monotonic():
        return copy.deepcopy(hit[1])
    try:
        store = hub_for(env, cs)
        av = availability(store, run, plans)
        from . import slice4k
        k4 = slice4k.availability(store, plans)          # one listing per match: the 4K window files, until when
        for ph, a in av.items():
            a["k4"] = k4.get(ph) or {"available": False, "problems": ["the hub holds no 4K video of this part"],
                                     "available_until": None, "cams": {}}
        with _AV_LOCK:
            _AV_CACHE[key] = (time.monotonic() + AV_TTL_S, av)
        return copy.deepcopy(av)
    except PermissionError as e:
        if "development sign-in" not in str(e):
            raise
        why = "this development preview has no AWS credentials: whether the part can be sliced is not known"
    except Exception as e:         # noqa: BLE001
        if expired(e):
            raise
        why = f"the hub could not be read: {plain_error(e)}"
    return {ph: {"available": False, "problems": [why], "zip_version": None, "available_until": None,
                 "k4": {"available": False, "problems": [why], "available_until": None, "cams": {}}} for ph in phases}


def expired(e: BaseException) -> bool:
    if isinstance(e, SessionExpired):
        return True
    if isinstance(e, PermissionError) and "expired" in str(e):
        return True
    name = type(e).__name__
    if name in ("NoCredentialsError", "PartialCredentialsError"):
        return True
    if name == "ClientError":
        return str(getattr(e, "response", {}).get("Error", {}).get("Code", "")) in EXPIRED_CODES
    return False


def plain_error(e: BaseException) -> str:
    """One line the operator acts on: a refusal of fetch_clip (the missing pieces), an AWS trouble, else the error."""
    if expired(e):
        return EXPIRED
    fc = cv.mod("fetch_clip")
    if isinstance(e, fc.ClipError):
        return str(e)
    name = type(e).__name__
    if name == "ClientError":
        er = getattr(e, "response", {}).get("Error", {})
        code, op = str(er.get("Code", "")), getattr(e, "operation_name", "") or "a read"
        if code in ("AccessDenied", "AccessDeniedException", "403", "Forbidden"):
            return f"AWS refused {op}: your role lacks a permission the slice needs ({code})"
        return f"AWS {op} failed: {code}: {str(er.get('Message', ''))[:300]}"
    if isinstance(e, PermissionError) and "development sign-in" in str(e):
        return "this development preview has no AWS credentials: slicing is switched off"
    hint = fc.aws_problem(e)
    if hint:
        return hint
    if name == "UnitError":
        return str(e)
    return f"{name}: {e}"


# ── host paths and commands ──────────────────────────────────────────────────────────────────

def _windowsish(p: str) -> bool:
    return bool(re.match(r"^[A-Za-z]:", p)) or "\\" in p


def host_path(*parts: str) -> str:
    """A path under slices_host() as the host spells it (backslashes on a Windows host)."""
    base = config.slices_host()
    if _windowsish(base):
        return "\\".join([base.replace("/", "\\").rstrip("\\"), *parts])
    return "/".join([base.rstrip("/"), *parts])


def commands(host: str, name: str) -> dict:
    """The PowerShell lines that open the slice on the laptop (the user runs them; the app never opens a viewer)."""
    cvh = config.cv_host()
    if _windowsish(cvh) or _windowsish(host):
        cvh, sep = cvh.replace("/", "\\").rstrip("\\"), "\\"
        py = f'& "{cvh}\\.venv\\Scripts\\python.exe"'
    else:
        cvh, sep = cvh.rstrip("/"), "/"
        py = f'"{cvh}/.venv/bin/python"'
    return {"inspect_rig": f'{py} "{cvh}{sep}inspect_rig.py" --config "{host}{sep}inspect.json" --clip {name}',
            "scrubviz": f'{py} "{cvh}{sep}scrub_server.py" --config "{host}{sep}rig.json" '
                        f'--fusion-dir "{host}{sep}out{sep}fusion{sep}{name}" --clip {name}'}


# ── the job ──────────────────────────────────────────────────────────────────────────────────

class Cancelled(BaseException):
    """The operator pressed Cancel. A BaseException, so no `except Exception` in the CV code (the inspect build
    never costs the clip) swallows it."""


class SessionExpired(RuntimeError):
    pass


class Busy(RuntimeError):
    """One slice at a time, app-wide (the cache and the windows folder are shared) -> 409."""


@dataclass(eq=False)
class Job:
    id: str
    run: str
    role: str | None
    game_id: int
    phase: str
    label: str
    word: str
    from_f: int
    to_f: int
    name: str
    plans: list
    reruns: dict
    env: SimpleNamespace
    session: object
    actor: str | None
    state: str = "queued"
    stage: str = "queued"
    error: str | None = None
    result: dict | None = None
    created: dt.datetime = field(default_factory=models.now)
    started: dt.datetime | None = None
    ended: dt.datetime | None = None
    lines: collections.deque = field(default_factory=lambda: collections.deque(maxlen=LOG_LINES))
    cancel_asked: threading.Event = field(default_factory=threading.Event)
    touched: bool = False                       # fetch() was called: the slice folder may hold a half-made slice
    prior_clip: tuple | None = None             # an earlier slice of this name before fetch(): its clip.json stamp
    kind: str = "720p"                          # "720p" = the four cameras + data + inspect world; "4k" = slice4k
    camera: str | None = None                   # a 4K slice's one camera
    placing: bool = False                       # a 4K job is swapping its build into place (under _LOCK)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def note(self, msg="") -> None:
        with self._lock:
            for line in (str(msg).splitlines() or [""]):
                self.lines.append(line)

    def log(self, msg="", *_a) -> None:
        """The CV's log callback: the line lands in the job, then a requested cancel stops the work."""
        self.note(msg)
        if self.cancel_asked.is_set():
            raise Cancelled()

    def view(self) -> dict:
        with self._lock:
            lines = list(self.lines)
        iso = lambda t: t.isoformat() if t else None      # noqa: E731
        return {"id": self.id, "run": self.run, "phase": self.phase, "label": self.label, "name": self.name,
                "kind": self.kind, "camera": self.camera,
                "from_f": self.from_f, "to_f": self.to_f, "state": self.state, "stage": self.stage,
                "stage_label": stage_label(self.stage, self.kind), "log": lines, "error": self.error,
                "result": self.result, "started": iso(self.started), "ended": iso(self.ended)}


def _stages(kind: str | None) -> dict:
    if kind == "4k":
        from . import slice4k
        return slice4k.STAGES
    return STAGES


def stage_label(stage: str | None, kind: str | None = None) -> str:
    """A stage key in the operator's words (the page shows this; `stage` stays the machine key)."""
    return _stages(kind).get(stage) or STAGE_WORDS.get(stage) or str(stage or "")


_JOBS: dict[str, Job] = {}
_LOCK = threading.Lock()
_CLEARING = {"on": False}


def _live_locked() -> Job | None:
    return next((j for j in _JOBS.values() if j.state in ("queued", "running")), None)


def running() -> Job | None:
    with _LOCK:
        return _live_locked()


def get_job(job_id: str) -> Job | None:
    with _LOCK:
        return _JOBS.get(job_id)


def latest_job(run: str) -> Job | None:
    with _LOCK:
        mine = [j for j in _JOBS.values() if j.run == run]
    return max(mine, key=lambda j: j.created) if mine else None


def _busy_line(j: Job) -> str:
    what = f"the 4K of {j.camera}, " if j.kind == "4k" else ""
    return (f"another slice is running ({what}{j.run} {j.label} {_mmss(j.from_f)}-{_mmss(j.to_f, True)}) -- one at a "
            "time: wait for it or cancel it")


def reruns_of(s: Session, run: models.Game) -> dict[str, int]:
    """{window: id of the newest FINISHED re-run of this run that covers it} -- the newest zip was built from it."""
    out: dict[str, int] = {}
    for r in s.query(models.Run).filter_by(game_id=run.id, kind="rerun", state="done").order_by(models.Run.id):
        for w in r.windows or []:
            out[w] = r.id
    return out


def prepare(s: Session, run: models.Game, env, cs, phase: str, from_f: int, to_f: int, kind: str = "720p",
            camera: str | None = None) -> Job:
    """A validated job, not started. LookupError (nothing to slice) / ValueError (the range) -> 404 / 400.
    kind "4k" = one camera's 4K video (slice4k): any length inside the part (the user's ruling: no cap)."""
    if kind not in ("720p", "4k"):
        raise ValueError(f"no slice kind {kind!r} -- 720p or 4k")
    plans = plans_of(s, run)
    if plans is None:
        raise LookupError(no_plan(s, run))
    role = effective_role(s, run, plans)
    parts = {p["phase"]: p for p in _parts(run, plans, role)}
    part = parts.get(phase)
    if part is None:
        raise ValueError(f"{run.slug} has no part {phase!r} -- it holds {', '.join(parts) or 'none'}")
    from_f, to_f = int(from_f), int(to_f)
    if to_f <= from_f:
        raise ValueError("the slice ends before it starts")
    if from_f < 0 or to_f > part["frames"]:
        raise ValueError(f"the slice must lie inside {part['label']} (00:00 - {_mmss(part['frames'])})")
    if kind == "4k":
        cams = sorted(plans[0].get("offsets") or {})
        if camera not in cams:
            raise ValueError(f"no camera {camera!r} in {run.slug} -- it has {', '.join(cams) or 'none'}")
        from . import slice4k
        name = slice4k.folder_name(run.slug, part["word"], from_f, to_f, camera)
    else:
        if to_f - from_f > MAX_FRAMES:
            raise ValueError(f"a slice is at most 10 minutes -- this one is {_mmss(to_f - from_f)}")
        camera, name = None, folder_name(run.slug, part["word"], from_f, to_f)
    env_snap = SimpleNamespace(id=env.id, bucket=env.bucket, store_prefix=env.store_prefix, region=env.region,
                               pulls_root=env.pulls_root)
    return Job(id=secrets.token_hex(6), run=run.slug, role=role, game_id=run.id, phase=phase,
               label=part["label"], word=part["word"], from_f=from_f, to_f=to_f,
               name=name, plans=plans, reruns=reruns_of(s, run),
               env=env_snap, session=cs, actor=cs.identity.arn if getattr(cs, "identity", None) else None,
               kind=kind, camera=camera)


def launch(job: Job) -> Job:
    """Register + start the job's thread; Busy when another slice (or a cache clear) is under way."""
    with _LOCK:
        if _CLEARING["on"]:
            raise Busy("the slice cache is being cleared -- slice again in a moment")
        live = _live_locked()
        if live is not None:
            raise Busy(_busy_line(live))
        _JOBS[job.id] = job
        done = sorted((j for j in _JOBS.values() if j.state not in ("queued", "running")), key=lambda j: j.created)
        for j in done[:max(0, len(_JOBS) - KEEP_JOBS)]:
            _JOBS.pop(j.id, None)
    threading.Thread(target=_run, args=(job,), name=f"slice-{job.id}", daemon=True).start()
    return job


def cancel(job: Job) -> Job:
    if job.state in ("queued", "running"):
        job.cancel_asked.set()
        job.note("cancel asked -- stopping at the next step")
    return job


def job_store(job: Job):
    """The hub through the job's operator session -- rebuilt per stage, so refreshed credentials are used."""
    if not job.session.alive:
        raise SessionExpired(EXPIRED)
    return cv.hub_store(job.env, job.session.aws(job.env.region))


def _stage(job: Job, name: str, need_session: bool = True) -> None:
    """The next stage: a requested cancel stops here, and an expired session too when the stage reads the hub."""
    if job.cancel_asked.is_set():
        raise Cancelled()
    if need_session and not job.session.alive:
        raise SessionExpired(EXPIRED)
    job.stage = name
    job.note(f"== {_stages(job.kind).get(name, name)}")


def _clip_stamp(d: Path) -> tuple | None:
    """A slice folder's clip.json as the mount shows it (mtime, size) -- one clock, the mount's; None when absent."""
    try:
        st = (d / "clip.json").stat()
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size


class Reslice(RuntimeError):
    """An earlier slice of the same span is open in a viewer: it cannot be set aside, so nothing is touched."""


def _set_aside(job: Job, d: Path) -> Path | None:
    """An earlier slice of this span is RENAMED to a hidden tombstone before fetch() (which would otherwise rmtree it
    in place and stop half-way at a file a viewer holds, leaving a folder that still has its slice.json). Windows
    refuses the rename whole while a viewer holds a file in it (Reslice: nothing touched). -> the tombstone, or None."""
    if not d.exists():
        return None
    tomb = d.parent / f"{TOMB}{d.name}-{secrets.token_hex(6)}"
    try:
        os.rename(d, tomb)
    except OSError as e:
        raise Reslice(f"the earlier slice {d.name} is open in another program -- close inspect_rig / scrubviz / the "
                      "player on it, then slice again (nothing was changed)") from e
    job.note(f"  the earlier {d.name} is set aside; it comes back if this slice fails")
    return tomb


def _put_back(job: Job, d: Path, tomb: Path | None, ok: bool) -> None:
    """After the job: a finished slice drops the earlier one it replaced; a failed or cancelled one restores it."""
    if tomb is None or not tomb.exists():
        return
    try:
        if ok:
            remove_tree(tomb)
        elif not d.exists():
            os.rename(tomb, d)
            job.note(f"  the earlier {d.name} is back as it was")
    except OSError as e:
        log.warning("slice %s/%s: %s stays for the next cache clear: %s", job.run, d.name, tomb.name, e)


def _run(job: Job) -> None:
    if job.kind == "4k":
        try:
            from . import slice4k
            slice4k.run(job)
        except BaseException as e:  # noqa: BLE001 -- the belt: a job thread never ends 'queued' / 'running'
            if job.state in ("queued", "running"):
                job.state, job.error = "failed", f"{type(e).__name__}: {e}"
                job.note(f"failed: {job.error}")
                _audit_end(job)
                job.ended = models.now()
        return
    d = config.slices_dir() / job.run / job.name
    job.state, job.started = "running", models.now()
    fetched, tomb = False, None
    try:
        fc = cv.mod("fetch_clip")
        _stage(job, "checking")
        chk = fc.check_inputs(job_store(job), job.run, job.phase, job.from_f / fc.FPS, job.to_f / fc.FPS)
        zv = _zip_version(chk["zkey"])
        job.note(f"  data {Path(chk['zkey']).name}, the 720p videos of {', '.join(chk['cams'])}")
        _stage(job, "windows")
        used = _windows(job)
        _stage(job, "fetching")
        root = config.slices_dir() / job.run
        root.mkdir(parents=True, exist_ok=True)
        work = config.slice_work_dir()
        tomb = _set_aside(job, d)
        job.prior_clip = _clip_stamp(d)
        job.touched = True
        got = fc.fetch(job_store(job), job.run, job.phase, job.from_f / fc.FPS, job.to_f / fc.FPS, root, version=zv,
                       ff=cv.mod("match_deliver").ffmpeg_exe(), windows_root=work / "windows", name=job.name,
                       cache_root=work / "cache", host_root=host_path(job.run), log=job.log)
        d = Path(got)
        fetched = True
        _stage(job, "labelling", need_session=False)        # SLICE.txt + slice.json: no AWS call
        job.result = label_slice(job, d, used)
        job.state, job.stage = "done", "done"
        job.note(f"done: {job.result['host_path']}")
    except Cancelled:
        job.state = "cancelled"
        job.note("cancelled -- nothing was kept in the slices folder; the cache keeps what was fetched")
        _drop_half_made(job, d)
    except BaseException as e:     # noqa: BLE001 -- a job thread must always end in a state the page can show
        try:
            why = str(e) if isinstance(e, Reslice) else plain_error(e)
        except Exception:          # noqa: BLE001 -- e.g. the CV checkout gone: never leave the job 'running'
            why = f"{type(e).__name__}: {e}"
        job.state, job.error = "failed", why
        job.note(f"failed: {job.error}")
        if fetched and expired(e):      # a belt: nothing after fetch() reads the hub, so no expiry may cost the slice
            job.note(f"  {d.name} was fetched before the sign-in expired: it stays in the slices folder")
        else:
            _drop_half_made(job, d)
    finally:
        _put_back(job, d, tomb, job.state == "done" or (fetched and d.exists() and (d / "slice.json").exists()))
        _audit_end(job)
        job.ended = models.now()


def _drop_half_made(job: Job, d: Path) -> None:
    """A cancelled or failed slice leaves no folder behind (fetch removes its own half-built clip; a cancel during
    the inspect build or the labelling leaves a complete-looking folder that is not the slice asked for). A slice of
    the same name made EARLIER stays: fetch refused before replacing it -- its clip.json is still the one there before
    this job (the same stamp, read through the same mount: never the container's clock against the host's)."""
    if not (job.touched and d.exists()):
        return
    try:
        if job.prior_clip is not None and _clip_stamp(d) == job.prior_clip:
            return
        remove_tree(d)
    except OSError as e:
        job.note(f"  could not remove {d.name}: {e}")


def _audit_end(job: Job) -> None:
    if not config.database_setting().url:
        return
    try:
        from .. import db
        from ..deps import audit
        with db.session() as s:
            audit(s, job.actor, f"slice.{job.state}", entity="slice", entity_id=job.id, game_id=job.game_id,
                  details={"phase": job.phase, "from_f": job.from_f, "to_f": job.to_f, "name": job.name,
                           "kind": job.kind, "camera": job.camera, "result": job.result},
                  outcome="error" if job.state == "failed" else "ok",
                  error=job.error)
    except Exception:              # noqa: BLE001 -- auditing must never mask the job's own state
        pass


# ── the windows ──────────────────────────────────────────────────────────────────────────────

def _complete(root: Path, match: str, window: str) -> bool:
    return (cv.mod("match_join").world_dir(root, match, window) / "global_assoc.csv").exists()


def _sources(root: Path, match: str) -> dict:
    p = root / match / SOURCES
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _set_source(root: Path, match: str, window: str, how: str, rerun: int | None) -> None:
    d = _sources(root, match)
    d[window] = {"from": how, "rerun": rerun, "at": models.now().isoformat()}
    p = root / match / SOURCES
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(d, indent=1), encoding="utf-8")


def _drop_source(root: Path, match: str, window: str) -> None:
    """Forget where a window came from BEFORE it is linked or pulled again: a link or pull cut short (a restart
    mid-extract) then leaves no record, and the next slice fetches it again instead of trusting a partial world."""
    d = _sources(root, match)
    if window in d:
        d.pop(window)
        (root / match / SOURCES).write_text(json.dumps(d, indent=1), encoding="utf-8")


def _windows(job: Job) -> list[dict]:
    """The windows the slice owns, ready under slice_work_dir()/windows: reused when already complete there (from
    the same run or re-run, by its source record -- written only once the link or pull finished), else linked from
    the laptop's pulls when complete there (never for a window a re-run replaced -- which run the laptop pulled is not
    known), else lean-pulled from the hub."""
    fc, mw = cv.mod("fetch_clip"), cv.mod("match_worker")
    root = config.slice_work_dir() / "windows"
    root.mkdir(parents=True, exist_ok=True)
    owner = {w["name"]: p["match"] for p in job.plans for w in p["windows"]}
    plan_of = {p["match"]: p for p in job.plans}
    pulls = Path(job.env.pulls_root) if job.env.pulls_root else None
    if pulls is not None and not pulls.is_dir():
        pulls = None
    used = []
    for name, lo, hi in fc.windows_of(job.plans, job.phase, job.from_f, job.to_f):
        if job.cancel_asked.is_set():
            raise Cancelled()
        m = owner.get(name) or name.split("_h")[0]
        rr = job.reruns.get(name) if m == job.run else None
        dst = root / m / name
        had = _sources(root, m).get(name)
        if had and _complete(root, m, name) and had.get("rerun") == rr:
            how = "reused"
        elif rr is None and pulls is not None and _complete(pulls, m, name):
            _drop_source(root, m, name)
            remove_tree(dst)
            dst.parent.mkdir(parents=True, exist_ok=True)
            link_dir(pulls / m / name, dst)
            src_plan = pulls / m / "plan.json"
            if src_plan.is_file():
                (root / m / "plan.json").write_bytes(src_plan.read_bytes())
            else:
                (root / m / "plan.json").write_text(json.dumps(plan_of.get(m) or {}, indent=1))
            how = "linked"
        else:
            # never let a pull clear the laptop's window through a link, nor trip on a half-pulled copy
            _drop_source(root, m, name)
            remove_tree(dst)
            job.note(f"  {name}: pulling its world from the hub" + (f" (re-run r{rr})" if rr else "") + " ...")
            # eve-9 (CV 3d45f9e): SLIM = only what a slice / the Verify tab read (about half a lean pull), the
            # checkpoints downloaded SLICE_JOBS at a time, one log line per checkpoint
            mw.pull_window(job_store(job), m, name, root, log=job.log, lean=True, slim=True, jobs=mw.SLICE_JOBS,
                           rerun={"id": rr} if rr else None)
            how = "pulled"
        _set_source(root, m, name, how, rr)
        job.note(f"  {name} ({m}): {how}" + (f" from re-run r{rr}" if rr else ""))
        used.append({"name": name, "match": m, "lo": int(lo), "hi": int(hi), "from": how, "rerun": rr})
    return used


# ── links and safe removal (never follow a link into /pulls) ─────────────────────────────────

def is_link(p) -> bool:
    try:
        st = os.lstat(p)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    return bool(getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)   # a Windows junction


def link_dir(src: Path, dst: Path) -> None:
    try:
        os.symlink(src, dst, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        import _winapi                         # Windows without the symlink right: a junction needs none
        _winapi.CreateJunction(str(src), str(dst))


def _unlink_link(p: Path) -> None:
    if os.name == "nt":
        try:
            os.rmdir(p)                        # a directory symlink or junction: the link goes, the target stays
            return
        except OSError:
            pass
    os.unlink(p)


def remove_tree(p) -> int:
    """Remove p and everything under it; a link (symlink / junction) is unlinked, never followed; what vanishes
    meanwhile (another remover) is skipped. In every folder slice.json and then clip.json go LAST, so a removal cut
    short (a file held open) leaves a folder the listing still shows and Delete can finish. -> bytes freed."""
    p = Path(p)
    try:
        if is_link(p):
            _unlink_link(p)
            return 0
        st = p.stat()
    except FileNotFoundError:
        return 0
    if not stat.S_ISDIR(st.st_mode):
        try:
            p.unlink()
        except FileNotFoundError:
            return 0
        return st.st_size
    try:
        with os.scandir(p) as it:
            entries = [Path(e.path) for e in it]
    except FileNotFoundError:
        return 0
    last = {m: i + 1 for i, m in enumerate(MARKERS)}
    entries.sort(key=lambda e: last.get(e.name, 0))        # stable: the rest in folder order, then the markers
    freed = 0
    for e in entries:
        freed += remove_tree(e)
    try:
        p.rmdir()
    except FileNotFoundError:
        pass
    return freed


# ── the label ────────────────────────────────────────────────────────────────────────────────

def _write_whole(p: Path, text: str) -> None:
    """Write p in one step (a temporary beside it, then a rename): a reader never sees half a file."""
    tmp = p.with_name(f".{p.name}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, p)


def label_slice(job: Job, d: Path, used: list) -> dict:
    """SLICE.txt (what the folder is, for the person who finds it) + slice.json (the same, for the page). slice.json
    is the LAST file written into the slice: the listing takes it as the mark of a finished slice."""
    fc, md = cv.mod("fetch_clip"), cv.mod("match_deliver")
    h0 = md.half_clock(job.plans)[job.phase][0]
    try:
        info = json.loads((d / "clip.json").read_text())
    except (OSError, ValueError):
        info = {}
    zname = info.get("zip")
    host = host_path(job.run, d.name)
    cmd = commands(host, d.name)
    inspect = (d / "inspect.json").exists()
    ref = job.plans[0].get("reference")
    made = models.now().isoformat()
    meta = {"name": d.name, "run": job.run, "role": job.role, "part": job.label, "phase": job.phase,
            "from_f": job.from_f, "to_f": job.to_f, "from": _mmss(job.from_f), "to": _mmss(job.to_f, True),
            "seconds": round((job.to_f - job.from_f) / fc.FPS, 1), "reference": ref,
            "reference_from_f": h0 + job.from_f, "reference_to_f": h0 + job.to_f,
            "reference_from": _mmss(h0 + job.from_f), "reference_to": _mmss(h0 + job.to_f, True),
            "zip": zname, "zip_version": _zip_version(zname), "windows": used, "inspect": inspect,
            "host_path": host, "commands": cmd, "made": made, "made_by": job.actor}
    role ={"sample": "the sample", "full": "the full game", "clip": "a clip"}.get(job.role or "", "the game")
    wl = ", ".join(f"{w['name']} ({w['match']}, {w['from']}" + (f" r{w['rerun']}" if w["rerun"] else "") + ")"
                   for w in used) or "none"
    txt = [f"Gamescope slice -- {d.name}", "",
           f"Run        {job.run} ({role})",
           f"Part       {job.label}",
           f"Slice      {meta['from']} - {meta['to']} on the part's clock (frames {job.from_f:,} - {job.to_f:,}, "
           f"{meta['seconds']:g} s)",
           f"Reference  {ref}'s recording {meta['reference_from']} - {meta['reference_to']} "
           f"(frames {h0 + job.from_f:,} - {h0 + job.to_f:,})",
           f"Data       {zname or '?'}" + (f" (version {meta['zip_version']})" if meta["zip_version"] else ""),
           f"Windows    {wl}",
           f"Inspect    {'built' if inspect else 'not built (scrubviz opens the slice; the log says why)'}",
           f"Made       {made} by {(job.actor or '?').rsplit('/', 1)[-1]}", "",
           "Nothing was reprocessed: the videos are cut from the delivered 720p proxies, the data is the delivered",
           "zip's rows for these frames, the inspect world comes from the window worlds the zip was joined from.", "",
           "Open it (PowerShell):"] + ([f"  {cmd['inspect_rig']}"] if inspect else []) + [f"  {cmd['scrubviz']}", ""]
    (d / "SLICE.txt").write_text("\r\n".join(txt), encoding="utf-8")
    _write_whole(d / "slice.json", json.dumps(meta, indent=1))           # last: the slice is finished
    return {"name": d.name, "host_path": host, "inspect": inspect, "commands": cmd}


# ── the slices folder ────────────────────────────────────────────────────────────────────────

def _size(d: Path) -> int:
    """The bytes under d; a link is never followed, and what vanishes mid-walk (a job's own cleanup, a delete)
    counts 0 -- the listing never fails on it."""
    n, todo = 0, [Path(d)]
    while todo:
        p = todo.pop()
        try:
            with os.scandir(p) as it:
                entries = list(it)
        except OSError:
            continue
        for e in entries:
            try:
                if is_link(e.path):
                    continue
                if e.is_dir(follow_symlinks=False):
                    todo.append(Path(e.path))
                elif e.is_file(follow_symlinks=False):
                    n += e.stat(follow_symlinks=False).st_size
            except OSError:
                pass
    return n


def _subdirs(p: Path) -> list[Path]:
    """p's direct child folders, sorted: never a link, never a dot-folder (a delete under way); [] when p is gone."""
    try:
        with os.scandir(p) as it:
            entries = list(it)
    except OSError:
        return []
    out = []
    for e in entries:
        try:
            if not e.name.startswith(".") and not is_link(e.path) and e.is_dir(follow_symlinks=False):
                out.append(Path(e.path))
        except OSError:
            pass
    return sorted(out)


def _utc_mtime(p: Path) -> str | None:
    try:
        return dt.datetime.fromtimestamp(p.stat().st_mtime, dt.timezone.utc).isoformat()
    except OSError:
        return None


def _when(iso) -> dt.datetime:
    """An ISO time to sort by (a zone-less one read as UTC); the oldest possible when there is none."""
    try:
        t = dt.datetime.fromisoformat(str(iso))
    except (TypeError, ValueError):
        return dt.datetime.min.replace(tzinfo=dt.timezone.utc)
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def _seconds(f0, f1, fps: float) -> float | None:
    try:
        return round((f1 - f0) / fps, 1)
    except TypeError:
        return None


def _slice_row(run: str, d: Path, fps: float) -> dict | None:
    """One row of the listing: a finished slice (it holds slice.json) with the commands that open it, else an
    INCOMPLETE folder -- no commands, Delete only. 'made' is slice.json's (UTC), never clip.json's zone-less
    'fetched'; an incomplete folder's is its own mtime. None when the folder vanished meanwhile."""
    host = host_path(run, d.name)
    try:
        meta = json.loads((d / "slice.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        meta = None
    kind, camera, video = "720p", None, None
    if isinstance(meta, dict):
        f0, f1 = meta.get("from_f"), meta.get("to_f")
        label, phase, made = meta.get("part") or "", meta.get("phase"), meta.get("made") or _utc_mtime(d / "slice.json")
        if meta.get("kind") == "4k":            # one camera's 4K video: no viewer lines, the video's path instead
            kind, camera = "4k", meta.get("camera")
            video = host_path(run, d.name, meta.get("video") or "")
            inspect, cmd, incomplete = False, None, False
        else:
            inspect, cmd, incomplete = (d / "inspect.json").exists(), commands(host, d.name), False
    else:
        try:
            info = json.loads((d / "clip.json").read_text())
        except (OSError, ValueError):
            info = {}
        info = info if isinstance(info, dict) else {}
        fr = info.get("frames")
        f0, f1 = (fr[0], fr[1]) if isinstance(fr, list) and len(fr) == 2 else (None, None)
        label, phase, made = "", info.get("half"), _utc_mtime(d)
        inspect, cmd, incomplete = False, None, True
        if made is None:
            return None
    return {"run": run, "name": d.name, "label": label, "phase": phase, "from_f": f0, "to_f": f1,
            "seconds": _seconds(f0, f1, fps), "size_bytes": _size(d), "made": made, "inspect": inspect,
            "host_path": host, "commands": cmd, "incomplete": incomplete, "kind": kind, "camera": camera,
            "video_host_path": video}


def list_slices(run: str | None = None) -> list[dict]:
    """The slices of one run, or of every run, newest first. A folder holding slice.json (label_slice writes it last,
    after the paths were rewritten onto the host) is a finished slice; the folder the live job is making is left
    out; any other folder of the run (clip.json but no slice.json, or what a restart or a crash left) is listed
    incomplete -- no commands, Delete allowed. Dot-folders (a delete under way) never show."""
    base = config.slices_dir()
    runs = [run] if run else [p.name for p in _subdirs(base)]
    live = running()
    fps = cv.mod("fetch_clip").FPS
    out = []
    for r in runs:
        for d in _subdirs(base / r):
            if _guards(live, r, d.name):
                continue
            row = _slice_row(r, d, fps)
            if row is not None:
                out.append(row)
    out.sort(key=lambda x: _when(x["made"]), reverse=True)
    return out


def delete_slice(run: str, name: str) -> Path:
    """Remove one slice folder: any folder directly under slices_dir()/<run>, finished or incomplete, but the one the
    live job is making (Busy) -- never a dot-folder or a link (LookupError). The folder is first RENAMED to a hidden
    tombstone, which Windows refuses whole while a viewer holds a file in it (Busy: nothing was removed, the slice
    stays listed); then the tombstone is removed, and what cannot go yet is logged and left for the next cache
    clear, never raised."""
    base = config.slices_dir().resolve()
    root = (base / run).resolve()
    p = root / name
    d = p.resolve()
    if root.parent != base or d.parent != root or d.name.startswith(".") or is_link(p) or not d.is_dir():
        raise LookupError(f"no slice {name!r} in {run}")
    with _LOCK:
        live = _live_locked()
        if _guards(live, run, d.name):
            raise Busy(f"{name} is being made right now -- cancel the slice first")
        tomb = root / f"{TOMB}{d.name}-{secrets.token_hex(6)}"
        try:
            os.rename(d, tomb)
        except FileNotFoundError as e:
            raise LookupError(f"no slice {name!r} in {run}") from e
        except OSError as e:
            raise Busy(f"{name} is open in another program -- close inspect_rig / scrubviz / the player on this "
                       "slice, then delete again") from e
    try:
        remove_tree(tomb)
    except OSError as e:
        log.warning("slice %s/%s: %s is left for the next cache clear: %s", run, d.name, tomb.name, e)
    return d


def _guards(live, run: str, name: str) -> bool:
    """The live job owns this folder: a 720p job rebuilds <name> in place for its whole run; a 4K job builds in a
    hidden .making- folder and touches <name> only while it swaps its build in (job.placing) -- until then the earlier
    slice of the same stretch stays listed and deletable."""
    return (live is not None and live.run == run and live.name == name
            and (live.kind != "4k" or bool(getattr(live, "placing", False))))


def _sweep(prefixes: tuple) -> int:
    freed = 0
    for rd in _subdirs(config.slices_dir()):
        try:
            with os.scandir(rd) as it:
                tombs = [Path(e.path) for e in it if e.name.startswith(prefixes)]
        except OSError:
            continue
        for t in tombs:
            try:
                freed += remove_tree(t)
            except OSError as e:
                log.warning("slice leftover %s/%s stays: %s", rd.name, t.name, e)
    return freed


def sweep_orphans(include_tombs: bool = False) -> int:
    """What a restart left: every <slices>/<run>/.making-* (a 4K slice cut short -- its thread died with the process)
    and everything under slice_work_dir()/tmp4k; with include_tombs, the .deleting-* tombstones too. Never the
    caches or the pulled windows (a retry resumes from them). Call it only while no slice job is live: at startup,
    at a 4K job's start (one job at a time), from Clear the slice cache. -> bytes freed."""
    from .slice4k import MAKING
    freed = _sweep((MAKING, TOMB) if include_tombs else (MAKING,))
    try:
        freed += remove_tree(config.slice_work_dir() / "tmp4k")
    except OSError as e:
        log.warning("slice tmp4k stays: %s", e)
    return freed


def _sweep_tombstones() -> int:
    """Remove every <slices>/<run>/.deleting-* a delete could not finish, and what a restart left (sweep_orphans);
    one still held open stays (logged)."""
    return sweep_orphans(include_tombs=True)


def clear_cache() -> int:
    """Empty the slice cache (zips, 720p mirrors) and the pulled windows; links into the laptop's pulls are
    unlinked, never followed. Also sweeps the tombstones a delete could not finish. Busy while a slice runs or
    another clear is under way. -> bytes freed."""
    with _LOCK:
        if _CLEARING["on"]:
            raise Busy("the slice cache is already being cleared")
        live = _live_locked()
        if live is not None:
            raise Busy(_busy_line(live))
        _CLEARING["on"] = True
    try:
        work = config.slice_work_dir()
        return (remove_tree(work / "cache") + remove_tree(work / "cache4k") + remove_tree(work / "sync4k")
                + remove_tree(work / "windows") + _sweep_tombstones())
    finally:
        with _LOCK:
            _CLEARING["on"] = False
