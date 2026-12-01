"""Console settings: environment variables first, then the data volume's settings file.

The database connection string is the one bootstrap value the app cannot keep in its own database. It is read
from CONSOLE_DATABASE_URL when set (the container way); otherwise the first-launch screen asks for it and it is
written to <data dir>/settings.json with owner-only permissions. Short-term by the user's ruling (1 Oct 2026):
the long-term home is IAM database sign-in, after which no password exists anywhere.
"""
from __future__ import annotations

import json
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

VERSION = "0.1.0"


def data_dir() -> Path:
    p = Path(os.environ.get("CONSOLE_DATA_DIR", "/data" if os.name != "nt" else str(Path.home() / ".gamescope-console")))
    p.mkdir(parents=True, exist_ok=True)
    return p


def settings_path() -> Path:
    return data_dir() / "settings.json"


def _read_file() -> dict:
    p = settings_path()
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_file(d: dict) -> None:
    p = settings_path()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=2), encoding="utf-8")
    try:
        os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass
    os.replace(tmp, p)


@dataclass
class DbSetting:
    url: str | None
    source: str          # "env" | "file" | "none"
    schema: str | None = None   # None = the database user's default search path (normally public)


SCHEMA_RE = re.compile(r"[a-z_][a-z0-9_]{0,62}")


def check_schema(name: str | None) -> str | None:
    """'' / None -> None (public); else a plain lower-case Postgres name, or ValueError. Plain names only, so the
    name means the same thing quoted or not and can never smuggle SQL into SET search_path."""
    name = (name or "").strip()
    if not name:
        return None
    if not SCHEMA_RE.fullmatch(name) or name.startswith("pg_"):
        raise ValueError(f"schema {name!r}: lower-case letters, digits and _ only, starting with a letter or _ "
                         "(not pg_...), at most 63 characters")
    return name


def database_setting() -> DbSetting:
    """CONSOLE_DATABASE_URL + CONSOLE_DB_SCHEMA (the container way), else the data volume's settings file. The
    schema environment variable wins wherever it is set; the file's schema goes only with the file's URL."""
    env_schema = os.environ.get("CONSOLE_DB_SCHEMA", "").strip() or None
    url = os.environ.get("CONSOLE_DATABASE_URL")
    if url:
        return DbSetting(normalize_db_url(url), "env", env_schema)
    f = _read_file()
    url = f.get("database_url")
    if url:
        return DbSetting(normalize_db_url(url), "file", env_schema or f.get("database_schema") or None)
    return DbSetting(None, "none", env_schema)


def save_database_url(url: str, schema: str | None = None) -> None:
    d = _read_file()
    d["database_url"] = url
    if schema:
        d["database_schema"] = schema
    else:
        d.pop("database_schema", None)
    _write_file(d)


def normalize_db_url(url: str) -> str:
    """postgres:// and postgresql:// -> the psycopg 3 driver; anything else (sqlite for tests) untouched.

    A password pasted raw is percent-encoded: generated RDS passwords carry '@', and a URL ends the password at its
    FIRST '@' -- the rest of the password became the host (1 Oct, the first container start). The host is whatever
    follows the LAST '@'. Idempotent: an encoded password holds no raw '@' or stray '%'."""
    url = url.strip()
    for pre in ("postgres://", "postgresql://", "postgresql+psycopg://"):
        if url.startswith(pre):
            return "postgresql+psycopg://" + _encode_password(url[len(pre):])
    return url


def _encode_password(rest: str) -> str:
    cred, sep, host = rest.rpartition("@")
    user, colon, pw = cred.partition(":")
    if sep and colon and ("@" in pw or re.search(r"%(?![0-9A-Fa-f]{2})", pw)):
        pw = quote(pw, safe="")
    return f"{user}{colon}{pw}{sep}{host}" if sep else rest


def redact_db_url(url: str | None) -> str | None:
    """postgresql+psycopg://user:****@host:5432/db -- never echo a password back to a page."""
    if not url:
        return url
    head, sep, rest = url.partition("://")
    if not sep or "@" not in rest:
        return url
    cred, _, host = rest.rpartition("@")
    user = cred.split(":", 1)[0]
    return f"{head}://{user}:****@{host}"


def cv_repo() -> Path | None:
    """The CV pipeline checkout the app drives (mounted read-only at /cv in the container)."""
    p = os.environ.get("CONSOLE_CV_REPO") or ("/cv" if Path("/cv/pipeline").exists() else r"D:\Gamescope\CV")
    p = Path(p)
    return p if (p / "pipeline").is_dir() else None


def twocam_repo() -> Path | None:
    """The CV-TwoCamera checkout (mounted read-only at /twocam in the container): an edge record's boxes run its code
    (pushed to code/twocam-*.tar) and its cloud/boot.sh is their user-data."""
    p = os.environ.get("CONSOLE_TWOCAM_REPO") or ("/twocam" if Path("/twocam/cloud").exists() else r"D:\Gamescope\CV-TwoCamera")
    p = Path(p)
    return p if (p / "cloud" / "edge_worker.py").is_file() else None


def gscalib_repo() -> Path | None:
    """GamescopeCalib (mounted read-only at /gscalib in the container): its calibration tool and exporter run here for
    the Calibration tab's auto run (autocal-1). None when absent -- the tab then shows the hand route only."""
    p = os.environ.get("CONSOLE_GSCALIB_REPO") or ("/gscalib" if Path("/gscalib/calibtool").exists()
                                                   else r"D:\Gamescope\GamescopeCalib")
    p = Path(p)
    return p if (p / "calibtool" / "auto.py").is_file() and (p / "tools" / "export_cv.py").is_file() else None


def calib_host() -> str:
    """The laptop's calibration folders as the laptop sees them (rig.json's paths are the laptop's)."""
    return os.environ.get("CONSOLE_CALIB_HOST", "").strip() or r"D:\Gamescope\calibration"


def calib_dir() -> Path | None:
    """The same folders as this process sees them (mounted at /calibration in the container; the folder itself on a
    Windows dev run): the auto run reads the clips, outlines and the box's work there and the export writes the maps
    back. None when not mounted."""
    p = os.environ.get("CONSOLE_CALIB_DIR", "").strip()
    if not p:
        p = "/calibration" if Path("/calibration").is_dir() else (calib_host() if os.name == "nt" else "")
    return Path(p) if p and Path(p).is_dir() else None


def gscalib_port() -> int:
    """The calibration tool's port: the same number inside the container and on the laptop (docker-compose publishes
    127.0.0.1:8766 -- not the tool's own default 8765, which a tool opened on the laptop may hold), so the page the browser opens answers to its own address."""
    return int(os.environ.get("CONSOLE_GSCALIB_PORT", "8766"))


def cv_host() -> str:
    """The same CV checkout as the HOST sees it (D:\\Gamescope\\CV): the Slice page prints the commands that open
    inspect_rig / scrubviz, and the user runs them outside the container. '' when no checkout is known."""
    h = os.environ.get("CONSOLE_CV_HOST", "").strip()
    if h:
        return h
    p = cv_repo()
    return str(p) if p else ""


def slices_dir() -> Path:
    """Where finished slices land: the laptop folder mounted at /slices in the container (CONSOLE_SLICES_DIR), else a
    folder on the data volume. Only finished slices go here -- the caches and pulled windows stay in slice_work_dir()."""
    p = Path(os.environ.get("CONSOLE_SLICES_DIR", "").strip() or data_dir() / "slices_out")
    try:
        p.mkdir(parents=True, exist_ok=True)
    except OSError:                # a missing mount: the slice job names the folder when it cannot write there
        pass
    return p


def slices_host() -> str:
    """slices_dir() as the HOST sees it (D:\\Gamescope\\Slices): every path a finished slice names is rewritten onto
    it, so inspect_rig / scrubviz open the folder on the laptop."""
    return os.environ.get("CONSOLE_SLICES_HOST", "").strip() or str(slices_dir())


def slice_work_dir() -> Path:
    """The slice job's own disk on the data volume: cache/ (the delivered zips + the sparse 720p mirrors) and
    windows/ (the window worlds inspect_rig needs, lean-pulled once or linked from the laptop's pulls)."""
    p = data_dir() / "slices"
    p.mkdir(parents=True, exist_ok=True)
    return p


def static_dir() -> Path | None:
    p = Path(os.environ.get("CONSOLE_STATIC_DIR", Path(__file__).resolve().parents[2] / "frontend" / "dist"))
    return p if (p / "index.html").exists() else None


def poll_seconds() -> int:
    return int(os.environ.get("CONSOLE_POLL_S", "15"))
