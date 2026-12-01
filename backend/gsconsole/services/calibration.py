"""Calibration hand-off: a sample to calibrate on your machine, then the calibrated folder back into a rig bundle.

The sample: every camera cut on the same instant (the kick-offs you marked give a coarse clock) -- the box writes
<match>/sample/<camera>.mp4 + sync_cut_<clip>.json. You click the outlines (define_roi), a box prepares the clip, then
the auto calibration (services/autocal.py: GamescopeCalib in this container, autocal-1) exports the maps and the
frame-lock into the folder and takes it -- or, the hand route, run_calib W + autocalib_mark F and upload rig.json +
calib/. Either way the console checks the doors' outputs, re-roots the paths, bundles it exactly as
match_worker.bundle does, and writes the frame-lock block of the match config:
  lock = {cut: calib/sync_cut_<clip>.json, sync: calib/sync_<clip>.json, chapter: {camera: chapter}}
"""
from __future__ import annotations

import io
import json
import shutil
from pathlib import Path

from .. import config

BUNDLE_SKIP = (".bak", ".bak2", ".tmp")


def sample_name(slug: str) -> str:
    return f"{slug}_cal"


def work_dir(slug: str, cal_id: int) -> Path:
    p = config.data_dir() / "games" / slug / "calibration" / str(cal_id)
    p.mkdir(parents=True, exist_ok=True)
    return p


def uploaded_kits(slug: str, cal_id: int) -> dict | None:
    """The kits.json of a calibration's upload: what every run uses until the game sets its own. None when there is
    none or it cannot be read (a calibration reused from another game keeps its file in the hub only)."""
    p = config.data_dir() / "games" / slug / "calibration" / str(cal_id) / "calib" / "kits.json"
    try:
        d = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) else None


def safe_rel(rel: str) -> str | None:
    """Keep rig.json and calib/** only; refuse anything that walks out of the folder."""
    rel = rel.replace("\\", "/").lstrip("/")
    parts = [p for p in rel.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts) or not parts:
        return None
    # the picked folder's own name comes first in webkitRelativePath: drop it when rig.json / calib follow
    if len(parts) > 1 and (parts[1] == "rig.json" or parts[1] == "calib"):
        parts = parts[1:]
    if parts == ["rig.json"] or (parts[0] == "calib" and len(parts) > 1 and not parts[-1].endswith(BUNDLE_SKIP)
                                 and ".bak" not in parts[-1]):
        return "/".join(parts)
    return None


def reroot(rig: dict, new_calib: Path) -> dict:
    """calib_root -> the uploaded copy; dims (when it lived under the old calib root) follows it."""
    from .. import cv
    mw = cv.mod("match_worker")
    rig = dict(rig)
    old = rig.get("calib_root") or ""
    if rig.get("dims") and old:
        p, base = mw._laptop_path(rig["dims"]), mw._laptop_path(old)
        try:
            rig["dims"] = str(new_calib.joinpath(*p.relative_to(base).parts))
        except ValueError:
            rig["dims"] = str(new_calib / p.name)
    rig["calib_root"] = str(new_calib)
    return rig


def checklist(folder: Path, rig: dict, cams: list[str], clip: str) -> list[dict]:
    """What the doors leave behind. state: ok | missing | warn."""
    out = []
    calib = folder / "calib"

    def add(key, label, ok, detail="", warn=False):
        out.append({"key": key, "label": label, "state": "ok" if ok else ("warn" if warn else "missing"), "detail": detail})

    add("rig", "rig.json names the cameras and reference", bool(rig.get("cams")) and bool(rig.get("ref_cam")),
        f"cameras {', '.join(rig.get('cams', []))}, reference {rig.get('ref_cam')}")
    missing_cams = [c for c in cams if c not in rig.get("cams", [])]
    if missing_cams:
        add("rig_cams", "rig.json covers every camera of the game", False, "missing " + ", ".join(missing_cams))
    for c in rig.get("cams", []):
        add(f"roi:{c}", f"{c}: pitch outline (ROI)", (calib / c / "roi.json").exists(), "calib/%s/roi.json" % c)
        h = calib / c / "homography.json"
        ok = h.exists()
        det = "calib/%s/homography.json" % c
        if ok:
            try:
                hj = json.loads(h.read_text(encoding="utf-8-sig"))
                det += " (fitted by autocalib)" if hj.get("_autocalib") else ""
            except ValueError:
                ok, det = False, det + " is not valid JSON"
        add(f"map:{c}", f"{c}: ground map", ok, det)
        # the maps are fitted in the sway reference's pose: a map without its reference runs with no sway correction
        add(f"sway:{c}", f"{c}: sway reference",
            (calib / c / "sway_ref.jpg").exists() and (calib / c / "sway_ref.json").exists(),
            "calib/%s/sway_ref.jpg + .json (the anti-wobble step captures them on the calibration clip)" % c,
            warn=not ok)
    sync = calib / f"sync_{clip}.json"
    if sync.exists():
        try:
            sj = json.loads(sync.read_text(encoding="utf-8-sig"))
            ent = sj.get("cams", {})
            assumed = [c for c, e in ent.items() if e.get("assumed") or e.get("coarse")]
            need = [c for c in rig.get("cams", []) if c != rig.get("ref_cam") and c not in ent]
            add("framelock", "Frame-lock", not assumed and not need,
                ("still assumed / coarse: " + ", ".join(assumed) if assumed else "") +
                (" missing: " + ", ".join(need) if need else "") or "measured for every camera")
        except ValueError:
            add("framelock", "Frame-lock", False, f"calib/sync_{clip}.json is not valid JSON")
    else:
        add("framelock", "Frame-lock", False, f"calib/sync_{clip}.json not found -- the auto calibration's export "
                                              "writes it (the hand route: W in run_calib)")
    add("cut", "Sample cut record", (calib / f"sync_cut_{clip}.json").exists(), f"calib/sync_cut_{clip}.json (from the sample download)")
    add("kits", "Team kit colours", (calib / "kits.json").exists(), "calib/kits.json", warn=True)
    dims = rig.get("dims")
    add("dims", "Pitch dimensions", bool(dims) and Path(dims).exists() if dims else
        any((calib / n).exists() for n in ("pitch_dims.json", "pitch_dims_measured.json")), str(dims or "calib/pitch_dims.json"))
    if rig.get("autocalib"):
        add("lines", "Painted-line clicks (autocalib)", (calib / "fixed_lines.json").exists() or (calib / "fixed_points.json").exists(),
            "calib/fixed_lines.json / fixed_points.json")
    return out


RIG_CAMERA_FILES = {"roi.json", "near.json", "homography.json", "homography_corrected.json", "sway_ref.jpg",
                    "sway_ref.json", "ownership.json"}
RIG_TOP_FILES = {"fixed_lines.json", "fixed_points.json", "pitch_dims.json", "pitch_dims_measured.json", "zones.json"}


def is_rig_file(name: str) -> bool:
    """A calibration file that stays true until a camera moves -- the only kind reused by another game.

    Kept: outlines, maps (+ lens), painted-line clicks, pitch size, and the sway REFERENCE the maps were fitted in
    (without it preflight drops the sway step and the maps run uncorrected). Never reused: frame-locks, per-clip
    sway, kit colours (the opponent's), camera positions and ground corrections (measured per window), backups."""
    parts = name.replace("\\", "/").split("/")
    if not parts or parts[0] != "calib" or any(".bak" in p or p.startswith("_") for p in parts):
        return False
    if len(parts) == 2:
        return parts[1] in RIG_TOP_FILES
    return len(parts) == 3 and parts[2] in RIG_CAMERA_FILES


def compose_bundle(tar_path: Path, digest: str, kits: dict | None, keepers: list, team_sheet: dict | None = None,
                   pose_crop: bool = False) -> tuple[Path, str]:
    """The box bundle of one run = the calibration bundle + this game's kit colours, keeper specs, team sheet and
    number-reader choice.

    Same layout and hash recipe as match_worker.make_rig_bundle (calib/** + rig.template.json, mtimes kept --
    preflight's freshness runs on them). kits.json is stamped one second newer than every pitch outline, so the
    kits step (its only input is roi.json) reads OK and is never re-measured on a box. team_sheet = the teams that
    have numbers (runs.sheet_used) -> calib/team_sheet.json, which gives the run the pipeline's step 9b3 (an
    off-sheet read becomes the sheet's number); pose_crop -> the rig key that makes 9b read the pose-guided torso
    crop. Nothing to add = the calibration bundle unchanged."""
    import hashlib
    import tarfile
    if kits is None and not keepers and not team_sheet and not pose_crop:
        return tar_path, digest
    files: dict[str, tuple[bytes, float]] = {}
    with tarfile.open(tar_path) as t:
        for m in t.getmembers():
            if m.isfile():
                files[m.name] = (t.extractfile(m).read(), m.mtime)
    rig = json.loads(files["rig.template.json"][0])
    if keepers:
        rig["era_chain_keepers"] = list(keepers)
    if pose_crop:
        rig["pose_crop"] = True
    roi = [mt for n, (_, mt) in files.items() if n.startswith("calib/") and n.endswith("/roi.json")]
    if kits is not None:
        old = files.get("calib/kits.json", (b"", 0))[1]
        files["calib/kits.json"] = (json.dumps(kits, indent=2).encode(), max(roi + [old]) + 1)
    if team_sheet:
        # a calib file like the others: step 9b3's input, older than anything a unit computes
        files["calib/team_sheet.json"] = (json.dumps(team_sheet, indent=2).encode(), max(roi + [0]) + 1)
    calib = sorted(n for n in files if n.startswith("calib/"))
    h = hashlib.sha256(json.dumps(rig, sort_keys=True).encode())
    for n in calib:
        h.update(n[len("calib/"):].encode())
        h.update(files[n][0])
    new = h.hexdigest()[:12]
    out = tar_path.parent / f"rig-{new}.tar"
    tmpl = json.dumps(rig, indent=2).encode()
    with tarfile.open(out, "w") as t:
        for n in calib + ["rig.template.json"]:
            data, mtime = (tmpl, files["rig.template.json"][1]) if n == "rig.template.json" else files[n]
            ti = tarfile.TarInfo(n)
            ti.size, ti.mtime, ti.mode = len(data), mtime, 0o644
            t.addfile(ti, io.BytesIO(data))
    return out, new


LIBRARY_PREFIX = "rigs"          # bucket root, outside matches/: fleet.ps1's 30-day expiry rule covers matches/ only


def library_key(slug: str, digest: str) -> str:
    """Where a calibration bundle is KEPT. The boxes read the run copy under matches/ (their role reads matches/* only);
    the console reads and writes this one (the operator role holds the bucket)."""
    return f"{LIBRARY_PREFIX}/{slug}/rig-{digest}.tar"


def lock_block(clip: str, chapters: dict) -> dict:
    return {"cut": f"calib/sync_cut_{clip}.json", "sync": f"calib/sync_{clip}.json", "chapter": dict(chapters)}


def rig_template(slug: str, cams: list[str], ref: str, folder_hint: str, dims_json: dict | None) -> dict:
    """rig.json for the downloaded sample folder (Windows paths under the folder the user picks).

    ocr_backend none + ground_fit + an absolute cache_dir: c19's rig had all three and eve's was hand-fixed
    (nextgame-1b) -- without cache_dir preflight's default is relative to wherever you run it (the CV checkout), and
    the fleet keeps ocr_backend / ground_fit from the uploaded rig.json."""
    base = folder_hint.rstrip("\\/")
    rig = {"data_root": base, "out_root": f"{base}\\out", "calib_root": f"{base}\\calib", "cams": cams,
           "ref_cam": ref, "autocalib": True, "era_chain": True, "kits": "auto", "videos": False, "box_law": True,
           "ocr_backend": "none", "ground_fit": True, "cache_dir": f"{base}\\out\\fusion\\cache",
           "_note": f"Gamescope console: calibration sample for {slug}. Click the outlines, prepare on a box, then "
                    f"the Calibration tab's auto calibration (the hand route: W, autocalib_mark F, upload rig.json + "
                    f"calib/)."}
    if dims_json:
        rig["dims"] = f"{base}\\calib\\pitch_dims.json"
    return rig


def ps_quote(s: str) -> str:
    """A PowerShell single-quoted literal."""
    return "'" + str(s).replace("'", "''") + "'"


def links_script(urls: dict, folder: str, clip: str) -> str:
    """The calibration clip's download script, the folder written in (a Read-Host swallowed the next pasted line on
    eve) and the progress bar off (Invoke-WebRequest's bar slows a 700 MB download several-fold)."""
    lines = ["$ErrorActionPreference = 'Stop'", "$ProgressPreference = 'SilentlyContinue'",
             f"$Dest = {ps_quote(folder)}", "New-Item -ItemType Directory -Force $Dest | Out-Null"]
    for cam, u in urls.items():
        lines += [f"New-Item -ItemType Directory -Force (Join-Path $Dest '{cam}') | Out-Null",
                  f"Write-Host 'downloading {cam} ...'",
                  f"Invoke-WebRequest -Uri '{u}' -OutFile (Join-Path $Dest '{cam}\\{clip}.mp4')"]
    lines += ["Write-Host 'Done. Unzip setup.zip into the same folder (rig.json + calib/), then click the outlines.'"]
    return "\r\n".join(lines)


# ── the box prep (Option A): the outlines up, 8 + 8b + 9c on a GPU box, the results back ──────────────────────────

PREP_TYPES = ("g5.2xlarge", "g5.xlarge")       # the image's TensorRT engines are built for the A10G (g5)
PREP_TYPE = PREP_TYPES[0]                       # two 4K extractions at once want more than g5.xlarge's 16 GB


def prep_dir(slug: str, cal_id: int) -> Path:
    """Beside the calibration's upload folder (that one is cleared by every upload)."""
    p = config.data_dir() / "games" / slug / "calibration" / f"{cal_id}-prep"
    p.mkdir(parents=True, exist_ok=True)
    return p


def outline_checks(folder: Path, cams: list[str]) -> list[dict]:
    """What the box needs from the outlines upload: every camera's roi.json (missing = refused); near.json and the
    kit colours are optional (without kits.json the box measures a proposal, step 8)."""
    calib = folder / "calib"
    out = []
    for c in cams:
        out.append({"key": f"roi:{c}", "label": f"{c}: pitch outline (ROI)",
                    "state": "ok" if (calib / c / "roi.json").exists() else "missing", "detail": f"calib/{c}/roi.json"})
    kits = (calib / "kits.json").exists()
    out.append({"key": "kits", "label": "Team kit colours", "state": "ok" if kits else "warn",
                "detail": "calib/kits.json" if kits else "none uploaded -- the box measures a proposal (step 8)"})
    return out


def prep_script(url: str, folder: str, clip: str) -> str:
    """The box's work into the calibration folder: download, then calib_prep.py unpack (from the CV checkout)."""
    return "\r\n".join([
        "$ErrorActionPreference = 'Stop'", "$ProgressPreference = 'SilentlyContinue'",
        f"$Folder = {ps_quote(folder)}",
        f"$Tar = Join-Path $Folder 'prep_{clip}.tar.gz'",
        "Write-Host 'downloading the box''s work ...'",
        f"Invoke-WebRequest -Uri '{url}' -OutFile $Tar",
        "if (Test-Path .\\calib_prep.py) {",
        "    python calib_prep.py unpack --tar $Tar --folder $Folder",
        "} else {",
        "    Write-Host 'Downloaded. Now, from the CV checkout:'",
        "    Write-Host ('  python calib_prep.py unpack --tar \"' + $Tar + '\" --folder \"' + $Folder + '\"')",
        "    Write-Host 'It prints the next doors: the frame-lock first if it is not measured yet (run_calib, W --'",
        "    Write-Host 'autocalib_mark refuses without it), then autocalib_mark (F fits the maps), then the upload.'",
        "}"])


def clear(folder: Path):
    shutil.rmtree(folder, ignore_errors=True)
