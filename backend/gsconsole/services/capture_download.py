"""DOWNLOAD A PHONES SESSION TO THE LAPTOP (capture-5, docs/THREAD.md): every file the capture app uploaded for one
session -- every camera, every recording, session.json -- copied from the capture bucket into a folder of the
laptop's phones folder (D:\\Gamescope\\MobileRecordings, mounted at /phones), for a match or a test upload alike.

The folder: <phones>/<Home>_v_<Away>_<DD_Mon>_<session>/  (a test upload's name starts TEST_), inside it the bucket's
layout with each camera's id replaced by its camera name: camera_01/<runId>/<file>, ..., session.json at the top,
and download.json (each key, where it went, its size). A file is written as <name>.part and renamed when whole; a file
already there at the right size is not fetched again, so Download again after a stop or a restart carries on. The
job runs in a thread of its own on the operator's sign-in: it stops when the sign-in ends (Download again then).
Nothing in the bucket is changed.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
import time
from pathlib import Path

from .. import config, db, models
from . import capture

log = logging.getLogger("gsconsole.capture")

MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
SAVE_EVERY_S = 2.0


class Cancelled(Exception):
    pass


def phones_dir() -> Path:
    """The laptop's phones folder mounted at /phones (CONSOLE_PHONES_DIR), else a folder on the data volume."""
    return Path(os.environ.get("CONSOLE_PHONES_DIR", "").strip() or config.data_dir() / "phones")


def phones_host() -> str:
    """phones_dir() as the laptop sees it (D:\\Gamescope\\MobileRecordings)."""
    return os.environ.get("CONSOLE_PHONES_HOST", "").strip() or str(phones_dir())


def _word(x) -> str:
    return re.sub(r"_+", "_", re.sub(r"[^A-Za-z0-9]+", "_", str(x or ""))).strip("_")


def folder_name(row: models.CaptureSession) -> str:
    doc = row.doc or {}
    team = lambda k: _word((doc.get(k) or {}).get("name") if isinstance(doc.get(k), dict) else None)    # noqa: E731
    parts = [p for p in (team("home"), "v" if team("home") and team("away") else "", team("away")) if p]
    k = str(doc.get("kickoff") or "")
    if len(k) >= 10 and k[5:7].isdigit() and 1 <= int(k[5:7]) <= 12:
        parts.append(f"{k[8:10]}_{MONTHS[int(k[5:7]) - 1]}")
    parts.append(_word(row.session_id)[:12] or str(row.id))
    return ("TEST_" if row.test else "") + "_".join(parts)


def plan(s3, env: models.Environment, row: models.CaptureSession) -> list[dict]:
    """Every key under the session, where it goes (relative to the session's folder) and its size."""
    names = {c["camera_id"]: c["camera"] for c in capture.cameras_of(row.doc, row.manifests)}
    out = []
    for o in capture._keys(s3, env.capture_bucket, row.prefix):
        rest = o["Key"][len(row.prefix):]
        if not rest or rest.endswith("/"):
            continue
        parts = rest.split("/")
        if len(parts) > 1 and parts[0] in names:
            parts[0] = names[parts[0]]
        if any(p in ("", ".", "..") for p in parts):
            continue
        out.append({"key": o["Key"], "path": "/".join(parts), "size": int(o.get("Size") or 0)})
    out.sort(key=lambda f: (f["path"].count("/") > 0, f["path"]))
    return out


def _have(p: Path, size: int) -> bool:
    try:
        return p.stat().st_size == size
    except OSError:
        return False


def start(s, env: models.Environment, row: models.CaptureSession, s3, actor: str, *, wait: bool = False) -> dict:
    """List the session, check the disk, record the job on the row and start its thread (`wait`: run it here)."""
    with capture._lock:
        if row.id in capture._downloading:
            raise ValueError("this session is being downloaded already")
    files = plan(s3, env, row)
    if not files:
        raise ValueError("nothing uploaded under this session yet")
    folder = phones_dir() / folder_name(row)
    total = sum(f["size"] for f in files)
    todo = sum(f["size"] for f in files if not _have(folder / f["path"], f["size"]))
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise ValueError(f"cannot write the phones folder ({phones_host()}): {e}") from e
    free = shutil.disk_usage(folder).free
    if todo > free:
        raise ValueError(f"not enough room on the laptop: {todo / 1e9:.1f} GB to fetch, {free / 1e9:.1f} GB free")
    row.download = {"state": "running", "folder": f"{phones_host().rstrip('/')}/{folder.name}", "files": len(files),
                    "files_done": 0, "bytes": total, "bytes_done": 0, "current": None, "error": None,
                    "started_at": models.now().isoformat(), "ended_at": None, "by": actor}
    s.flush()
    stop = threading.Event()
    with capture._lock:
        capture._downloading[row.id] = stop

    def work():
        try:
            run(row.id, env.capture_bucket, folder, files, s3, stop)
        finally:
            with capture._lock:
                capture._downloading.pop(row.id, None)

    s.commit()
    if wait:
        work()
    else:
        threading.Thread(target=work, name=f"capture-download-{row.id}", daemon=True).start()
    return row.download


def cancel(row_id: int) -> bool:
    with capture._lock:
        ev = capture._downloading.get(row_id)
    if ev is None:
        return False
    ev.set()
    return True


def _save(row_id: int, **kw) -> None:
    with db.session() as s:
        row = s.get(models.CaptureSession, row_id)
        row.download = {**(row.download or {}), **kw}


def run(row_id: int, bucket: str, folder: Path, files: list[dict], s3, stop: threading.Event) -> str:
    """Fetch every file not already whole in the folder; the row carries the progress. Returns the end state."""
    done_files = done_bytes = 0
    last = [time.time()]
    try:
        for f in files:
            if stop.is_set():
                raise Cancelled()
            dest = folder / f["path"]
            if not _have(dest, f["size"]):
                dest.parent.mkdir(parents=True, exist_ok=True)
                part = dest.with_name(dest.name + ".part")
                _save(row_id, current=f["path"])
                got = [0]

                def tick(n, base=done_bytes):
                    if stop.is_set():
                        raise Cancelled()
                    got[0] += n
                    if time.time() - last[0] >= SAVE_EVERY_S:
                        last[0] = time.time()
                        _save(row_id, bytes_done=base + got[0])

                s3.download_file(bucket, f["key"], str(part), Callback=tick)
                if part.stat().st_size != f["size"]:
                    raise RuntimeError(f"{f['path']}: {part.stat().st_size} bytes fetched, the bucket says {f['size']}")
                os.replace(part, dest)
            done_files += 1
            done_bytes += f["size"]
            _save(row_id, files_done=done_files, bytes_done=done_bytes)
        (folder / "download.json").write_text(json.dumps(
            {"bucket": bucket, "files": files, "at": models.now().isoformat()}, indent=1), encoding="utf-8")
    except Exception as e:         # noqa: BLE001 -- the row carries the reason; Download again carries on
        cancelled = isinstance(e, Cancelled) or stop.is_set()
        _save(row_id, state="cancelled" if cancelled else "failed", current=None, ended_at=models.now().isoformat(),
              error=None if cancelled else str(e)[:2000])
        if not cancelled:
            log.warning("capture download of session %s failed: %s", row_id, e)
        return "cancelled" if cancelled else "failed"
    _save(row_id, state="done", current=None, ended_at=models.now().isoformat())
    return "done"
