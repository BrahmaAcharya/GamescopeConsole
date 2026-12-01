"""THE AUTO CALIBRATION IN THE CONSOLE (autocal-1, 1 Dec 2026; GamescopeCalib's docs/main_thread_autocalib_in_pipeline.md).

GamescopeCalib's own calibration tool runs INSIDE this container, on the laptop's calibration folder
(D:\\Gamescope\\calibration mounted at /calibration: the folder card 2's script filled and card 3's outlines were
clicked in):

1. the start: the box's work (sway + boxes) unpacked into the folder from the hub when it is not there yet, a pitch
   size typed here written to calib/pitch_dims.json, then the tool (``python -m calibtool`` through
   scripts/gscalib_tool.py) with its auto run started at once -- the same call as the tool page's "Auto calibrate";
2. the run: its state read off the tool's own API (``GET /api/auto``) -- the solve, the verdict, and the NAMES DOOR: a
   camera it cannot place alone asks for named clicks (2 with the GoPro's gravity, 4 without) in the tool's page at
   http://127.0.0.1:8766 (published on the laptop only); the page's Continue goes on;
3. the export: on PASS, ``tools/export_cv.py --write`` puts fixed_lines.json, the maps, camera_pose.json and the
   frame-lock into the folder's calib/ (CV docs/calib_thread_export_to_cv.md), the near end at the camera the user
   names; flat maps over the export's limits are written only with the user's reason (``--accept-flat``);
4. the bundle: rig.json + calib/** of the folder through the upload's own check and bundling (card 5's path).

GamescopeCalib's work (sessions, plates, saved rigs, the export's staging, the tool's log) stays on the data volume
(<data>/gscalib); nothing is written into the GamescopeCalib checkout (mounted read-only). One tool at a time (one
published port).
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path, PureWindowsPath

from .. import config
from . import calibration as calsvc

FLAT_WORDS = "the flat map misses the rig's ground"   # export_cv's words for its one overridable refusal
EXPORT_TIMEOUT_S = 30 * 60
OPEN_GRACE_S = 180                                    # the tool scans the folder before its API answers


class AutoError(RuntimeError):
    """Plain words for the page; ``status`` the HTTP status."""

    def __init__(self, msg: str, status: int = 409):
        super().__init__(msg)
        self.status = status


# ── where things are ───────────────────────────────────────────────────────────────────────────────────────────────

def work_root() -> Path:
    """GamescopeCalib's work on the data volume: work/ (sessions), calib/ (saved rigs), export/, logs/."""
    p = config.data_dir() / "gscalib"
    p.mkdir(parents=True, exist_ok=True)
    return p


def tool_url() -> str:
    return f"http://127.0.0.1:{config.gscalib_port()}/"


def available() -> str | None:
    """None when the auto run can work here, else why not (in words)."""
    if config.gscalib_repo() is None:
        return ("GamescopeCalib is not mounted (docker-compose: GSCALIB_REPO, default D:/Gamescope/GamescopeCalib at "
                "/gscalib) -- use the hand route below")
    if config.calib_dir() is None:
        return ("the calibration folders are not mounted (docker-compose: CALIB_ROOT, default D:/Gamescope/calibration "
                "at /calibration) -- use the hand route below")
    return None


def here(laptop: str) -> Path | None:
    """A laptop path under the calibration root (CONSOLE_CALIB_HOST) -> this process's path; None outside it."""
    root = config.calib_dir()
    if root is None or not laptop:
        return None
    try:
        rel = PureWindowsPath(str(laptop)).relative_to(PureWindowsPath(config.calib_host()))
    except ValueError:
        return None
    return root.joinpath(*rel.parts)


def same_path(a, b) -> bool:
    return PureWindowsPath(str(a)) == PureWindowsPath(str(b))


def laptop_folder(prep_folder: Path | None, page_folder: str | None, slug: str) -> str:
    """The calibration folder on the laptop: the outlines upload's rig.json (data_root) first -- it is the folder the
    outlines were clicked in -- else the page's folder field, else the default."""
    if prep_folder is not None:
        try:
            d = json.loads((prep_folder / "rig.json").read_text(encoding="utf-8-sig"))
            if d.get("data_root"):
                return str(d["data_root"]).rstrip("\\/")
        except (OSError, ValueError):
            pass
    return (page_folder or str(PureWindowsPath(config.calib_host()) / slug)).rstrip("\\/")


def read_rig(folder: Path) -> dict:
    try:
        return json.loads((folder / "rig.json").read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise AutoError(f"no rig.json in the folder -- unzip setup.zip there (card 2)") from None
    except ValueError as e:
        raise AutoError(f"rig.json is not valid JSON: {e}") from None


def layout_problem(rig: dict, laptop: str) -> str | None:
    """The auto run and the export read the folder by its layout (calib\\, out\\, out\\fusion\\cache\\ under it);
    a rig.json pointing elsewhere would hand them other files than the pipeline uses."""
    want = {"calib_root": f"{laptop}\\calib", "out_root": f"{laptop}\\out", "cache_dir": f"{laptop}\\out\\fusion\\cache"}
    bad = [k for k, v in want.items() if rig.get(k) and not same_path(rig[k], v)]
    if bad:
        return ("rig.json's " + ", ".join(f"{k} is {rig[k]}" for k in bad) + f" -- the auto run reads {laptop}\\calib, "
                "\\out and \\out\\fusion\\cache; fix rig.json or use the hand route")
    return None


def match_id(folder: Path) -> str:
    """GamescopeCalib's name for the match (calibtool.session.match_id_for)."""
    return folder.name.lower().replace(" ", "_")


def session_dir(folder: Path, clip: str) -> Path:
    """The tool's session folder for this clip (calibtool.session.session_dir_for, its rule)."""
    mw = work_root() / "work" / match_id(folder)
    legacy = mw / "session.json"
    if legacy.is_file():
        try:
            old = json.loads(legacy.read_text(encoding="utf-8")).get("clip")
        except (OSError, ValueError, AttributeError):
            old = None
        if old is None or str(old) == clip:
            return mw
    return mw / clip


# ── the folder: what the run needs ────────────────────────────────────────────────────────────────────────────────

def read_dims(folder: Path) -> dict | None:
    try:
        d = json.loads((folder / "calib" / "pitch_dims.json").read_text(encoding="utf-8-sig"))
        return {"length": float(d["length"]), "width": float(d["width"])}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def prep_since(prep: dict | None) -> float | None:
    """When the latest prep box started (epoch s): box work in the folder older than this is an earlier box's."""
    from datetime import datetime
    t = (prep or {}).get("started_at")
    try:
        return datetime.fromisoformat(str(t)).timestamp() if t else None
    except ValueError:
        return None


def box_work_missing(folder: Path, cams: list[str], clip: str, since: float | None = None) -> list[str]:
    """Cameras whose box work (the sway file the export needs, the mapless boxes the run uses) is not in the folder,
    or is older than the latest prep box (``since``: the unpack keeps the box's own file times)."""
    out = []
    for c in cams:
        sway = folder / "calib" / c / f"sway_{clip}.json"
        boxes = folder / "out" / "fusion" / "cache" / f"{c}_{clip}_mapless.json"
        if not sway.exists() or not boxes.exists() or (since is not None and sway.stat().st_mtime < since):
            out.append(c)
    return out


def checks(folder: Path, rig: dict, cams: list[str], clip: str, prep_ready: bool,
           since: float | None = None) -> list[dict]:
    """What the auto run needs from the folder. state: ok | missing | warn (warn = the start takes care of it)."""
    out = []

    def add(key, label, state, detail=""):
        out.append({"key": key, "label": label, "state": state, "detail": detail})

    add("autocalib", "rig.json is an autocalib rig", "ok" if rig.get("autocalib") else "missing",
        '"autocalib": true' if rig.get("autocalib") else 'rig.json has no "autocalib": true -- unzip setup.zip again')
    for c in cams:
        v = folder / c / f"{clip}.mp4"
        add(f"clip:{c}", f"{c}: the calibration clip", "ok" if v.exists() else "missing",
            f"{c}\\{clip}.mp4" + ("" if v.exists() else " -- run card 2's download script"))
        add(f"roi:{c}", f"{c}: pitch outline", "ok" if (folder / "calib" / c / "roi.json").exists() else "missing",
            f"calib\\{c}\\roi.json")
        if (folder / "calib" / c / "homography_corrected.json").exists():
            add(f"corr:{c}", f"{c}: no older corrected map", "missing",
                f"calib\\{c}\\homography_corrected.json would hide the exported map -- move it out of the folder")
    miss = box_work_missing(folder, cams, clip, since)
    if not miss:
        add("box", "The box's work (sway and boxes)", "ok", "in the folder")
    else:
        add("box", "The box's work (sway and boxes)", "warn" if prep_ready else "missing",
            ("not in the folder (or an earlier box's) for " + ", ".join(miss) + " -- the start fetches it from the hub")
            if prep_ready else "prepare on a box first (card 3)")
    dims = read_dims(folder)
    add("dims", "Pitch size", "ok" if dims else "warn",
        f"{dims['length']:g} x {dims['width']:g} m (calib\\pitch_dims.json)" if dims else "type it below")
    return out


def exported_sync(folder: Path, clip: str) -> bool:
    """True when the folder's frame-lock was written by an export (its entries' source "gscalib frame lock ..."): a
    run again on this clip trusts it and does not search (GamescopeCalib's rule for any non-coarse sync file)."""
    try:
        cams = json.loads((folder / "calib" / f"sync_{clip}.json").read_text(encoding="utf-8-sig")).get("cams") or {}
    except (OSError, ValueError, AttributeError):
        return False
    return any(str((e or {}).get("source", "")).startswith("gscalib") for e in cams.values())


def write_dims(folder: Path, laptop: str, length: float, width: float) -> bool:
    """calib/pitch_dims.json = the typed size (the old file kept as .bak) and rig.json's "dims" pointing at it, so the
    run, the export's size check and the pipeline read one size (ein16 had 65 in the file and 66 typed). True when
    anything changed."""
    if not (40 <= length <= 130 and 25 <= width <= 100) or length < width:
        raise AutoError("the pitch is 40-130 m long and 25-100 m wide, the length at least the width", 400)
    changed = False
    p = folder / "calib" / "pitch_dims.json"
    old = read_dims(folder)
    if not old or abs(old["length"] - length) > 1e-6 or abs(old["width"] - width) > 1e-6:
        if p.exists():
            shutil.copy2(p, p.with_name(p.name + ".bak"))
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"length": length, "width": width,
                                 "_note": "measured pitch, typed on the Console's auto calibration"}, indent=2))
        changed = True
    rj = folder / "rig.json"
    rig = read_rig(folder)
    want = f"{laptop}\\calib\\pitch_dims.json"
    if not rig.get("dims") or not same_path(rig["dims"], want):
        shutil.copy2(rj, rj.with_name("rig.json.bak"))
        rig["dims"] = want
        rj.write_text(json.dumps(rig, indent=2))
        changed = True
    return changed


def unpack_box_work(tar: Path, folder: Path, laptop: str, log=print) -> dict:
    """The prep box's tar into the folder (CV calib_prep.unpack_result, mtimes kept) -- its roots read from a copy of
    rig.json with this process's paths (the folder's own rig.json holds the laptop's)."""
    from .. import cv
    cp = cv.mod("calib_prep")
    rig = read_rig(folder)
    tmp = Path(tempfile.mkdtemp(prefix="gsunpack_", dir=work_root()))
    try:
        rig.update(calib_root=str(folder / "calib"), out_root=str(folder / "out"),
                   cache_dir=str(folder / "out" / "fusion" / "cache"), data_root=str(folder))
        (tmp / "rig.json").write_text(json.dumps(rig))
        return cp.unpack_result(tar, tmp, log=log)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def folder_files(folder: Path) -> list[tuple[str, Path]]:
    """rig.json + calib/** of the folder, filtered exactly as an upload (calibration.safe_rel)."""
    out = []
    if (folder / "rig.json").is_file():
        out.append(("rig.json", folder / "rig.json"))
    calib = folder / "calib"
    if calib.is_dir():
        for p in sorted(calib.rglob("*")):
            if p.is_file():
                rel = calsvc.safe_rel("calib/" + p.relative_to(calib).as_posix())
                if rel:
                    out.append((rel, p))
    return out


# ── the tool process ──────────────────────────────────────────────────────────────────────────────────────────────

_LOCK = threading.Lock()
_TOOL: dict | None = None          # {"slug", "proc", "folder", "clip", "log", "started"}


class ToolDown(RuntimeError):
    pass


def _request(method: str, path: str, body: dict | None = None, timeout: float = 5.0) -> dict:
    url = f"http://127.0.0.1:{config.gscalib_port()}{path}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json"} if data is not None else {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode("utf-8")).get("error") or str(e)
        except (ValueError, OSError):
            msg = str(e)
        raise AutoError(f"the calibration tool says: {msg}", 409 if e.code in (409, 503) else 400) from None
    except (urllib.error.URLError, OSError, TimeoutError) as e:
        raise ToolDown(str(e)) from None


def tool_get(path: str) -> dict:
    return _request("GET", path)


def tool_post(path: str, body: dict) -> dict:
    return _request("POST", path, body, timeout=30.0)


def _alive() -> bool:
    return _TOOL is not None and _TOOL["proc"].poll() is None


def log_path(slug: str) -> Path:
    p = work_root() / "logs"
    p.mkdir(parents=True, exist_ok=True)
    return p / f"{slug}.log"


def log_tail(slug: str, n: int = 40) -> str:
    try:
        return "\n".join(log_path(slug).read_text(encoding="utf-8", errors="replace").splitlines()[-n:])
    except OSError:
        return ""


def launch_cmd(folder: Path, clip: str, opts: dict | None) -> list[str]:
    repo = config.gscalib_repo()
    launcher = Path(__file__).resolve().parents[3] / "scripts" / "gscalib_tool.py"
    cmd = [sys.executable, "-B", str(launcher), "--gscalib", str(repo)]
    if opts is not None:
        cmd += ["--auto", json.dumps(opts)]
    root = work_root()
    return cmd + ["--match-dir", str(folder), "--clip", clip, "--port", str(config.gscalib_port()), "--no-browser",
                  "--work-root", str(root / "work"), "--rig-root", str(root), "--quiet"]


def tool_state(slug: str) -> dict:
    with _LOCK:
        t = _TOOL
        if t is None:
            return {"running": False, "url": tool_url()}
        code = t["proc"].poll()
        st = {"running": code is None, "slug": t["slug"], "mine": t["slug"] == slug, "url": tool_url(),
              "pid": t["proc"].pid, "started": t["started"], "clip": t["clip"]}
        if code is not None:
            st["exit"] = code
        return st


def start_tool(slug: str, folder: Path, clip: str, opts: dict | None, popen=subprocess.Popen) -> dict:
    """The tool on the folder; with ``opts`` its auto run starts at once (a run waiting at the names door goes on
    from the door). A tool already open for this game takes the start through its API instead."""
    global _TOOL
    with _LOCK:
        if _alive():
            if _TOOL["slug"] != slug:
                raise AutoError(f"the calibration tool is open for {_TOOL['slug']} -- close it there first")
            if opts is not None:
                try:
                    tool_post("/api/auto", {"op": "start", **opts})
                except ToolDown:
                    raise AutoError("the calibration tool is still opening -- try again in a moment") from None
            return {"reused": True}
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONUNBUFFERED="1",
                   GSCALIB_BIND="0.0.0.0" if os.name != "nt" else "127.0.0.1")
        env.pop("PYTHONPATH", None)
        logf = open(log_path(slug), "a", encoding="utf-8")
        logf.write(f"\n==== {time.strftime('%Y-%m-%d %H:%M:%S')} the tool on {folder} clip {clip}"
                   f"{' + the auto run ' + json.dumps(opts) if opts is not None else ''}\n")
        logf.flush()
        proc = popen(launch_cmd(folder, clip, opts), cwd=str(config.gscalib_repo()), env=env, stdout=logf,
                     stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        logf.close()
        _TOOL = {"slug": slug, "proc": proc, "folder": str(folder), "clip": clip, "log": str(log_path(slug)),
                 "started": time.time()}
        return {"reused": False, "pid": proc.pid}


def close_tool(slug: str | None = None, wait_s: float = 15.0) -> bool:
    """Stop the tool (all of it: a run in it ends; its session and any names-door state stay on disk). Only this
    game's tool when ``slug`` is given. True when one was stopped."""
    global _TOOL
    with _LOCK:
        t = _TOOL
        if t is None or (slug is not None and t["slug"] != slug):
            return False
        p = t["proc"]
        if p.poll() is None:
            try:
                p.send_signal(signal.SIGINT if os.name != "nt" else signal.SIGTERM)    # the tool's own clean stop
                p.wait(wait_s)
            except (subprocess.TimeoutExpired, OSError):
                p.kill()
                try:
                    p.wait(5)
                except subprocess.TimeoutExpired:
                    pass
        _TOOL = None
        return True


def run_status(slug: str, folder: Path, clip: str) -> dict | None:
    """The auto run: live from the tool when it is open for this game, else the last report on disk."""
    ts = tool_state(slug)
    if ts.get("running") and ts.get("mine"):
        try:
            st = tool_get("/api/auto")
            st["source"] = "tool"
            return st
        except (ToolDown, AutoError):
            if time.time() - (ts.get("started") or 0) < OPEN_GRACE_S:
                return {"state": "opening", "source": "tool"}
            return {"state": "unreachable", "source": "tool",
                    "error": "the tool runs but does not answer -- close it and start again"}
    rep = session_dir(folder, clip) / "auto_report.json"
    if rep.exists():
        try:
            d = json.loads(rep.read_text(encoding="utf-8"))
            d["source"] = "report"
            d["report_at"] = rep.stat().st_mtime
            if (session_dir(folder, clip) / "auto_state.json").exists() and d.get("state") == "needs clicks":
                d["resumable"] = True
            return d
        except (OSError, ValueError):
            return None
    return None


def verdict(st: dict | None) -> str | None:
    return ((st or {}).get("result") or {}).get("verdict")


def rig_path(st: dict | None) -> str | None:
    return (((st or {}).get("result") or {}).get("rig") or {}).get("path")


# ── the export ────────────────────────────────────────────────────────────────────────────────────────────────────

def export_cmd(rig: str, folder: Path, session: Path, near: str, stage: Path, accept_flat: str | None) -> list[str]:
    repo = config.gscalib_repo()
    cmd = [sys.executable, "-B", str(repo / "tools" / "export_cv.py"), "--rig", str(rig),
           "--match-dir", str(folder), "--session", str(session), "--near-camera", near,
           "--cv-root", str(config.cv_repo()), "--stage", str(stage), "--sync-constant", "--write"]
    if accept_flat:
        cmd += ["--accept-flat", accept_flat]
    return cmd


def flat_only(refused: list[str]) -> bool:
    """True when every refusal is the flat-map limit, the one the user may override with a reason."""
    return bool(refused) and all(FLAT_WORDS in r for r in refused)


def run_export(slug: str, folder: Path, clip: str, rig: str, near: str, accept_flat: str | None = None,
               run=subprocess.run) -> dict:
    """export_cv.py --write. Returns {code, refused, accepted, written, flat_only, ...}; nothing is written into the
    folder when anything is refused (the exporter's own rule)."""
    stage = work_root() / "export" / match_id(folder)
    rep_p = stage / "export_report.json"
    if rep_p.exists():
        rep_p.unlink()
    cmd = export_cmd(rig, folder, session_dir(folder, clip), near, stage, accept_flat)
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONUNBUFFERED="1")
    env.pop("PYTHONPATH", None)
    try:
        r = run(cmd, cwd=str(config.gscalib_repo()), env=env, capture_output=True, text=True, timeout=EXPORT_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise AutoError(f"the export did not finish in {EXPORT_TIMEOUT_S // 60} min") from None
    out = ((r.stdout or "") + (r.stderr or "")).strip()
    with open(log_path(slug), "a", encoding="utf-8") as f:
        f.write(f"\n==== {time.strftime('%Y-%m-%d %H:%M:%S')} export ({' '.join(cmd[2:])}) -> exit {r.returncode}\n"
                f"{out}\n")
    res = {"code": r.returncode, "near_camera": near, "accept_flat": accept_flat or None, "at": time.time(),
           "output": "\n".join(out.splitlines()[-30:])}
    rep = {}
    if rep_p.exists():
        try:
            rep = json.loads(rep_p.read_text(encoding="utf-8"))
        except ValueError:
            rep = {}
    refused = list(rep.get("refused") or [])
    if r.returncode != 0 and not refused:
        line = next((ln for ln in reversed(out.splitlines()) if ln.startswith("REFUSED:")), "")
        refused = [line[len("REFUSED:"):].strip() if line else (out.splitlines()[-1] if out else f"exit {r.returncode}")]
    res.update(refused=refused, accepted=list(rep.get("accepted_over_limits") or []),
               written=list(rep.get("written") or []), flat_only=flat_only(refused),
               report={k: rep.get(k) for k in ("version", "reference", "near_end", "pitch_dims", "rig_size",
                                                 "rig_verdict", "sync", "fixed_lines", "flat_override") if k in rep})
    res["ok"] = r.returncode == 0 and not refused
    return res
