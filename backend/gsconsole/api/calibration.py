"""Calibration: cut the sample, hand it to your machine, take the calibrated folder back as a rig bundle."""
from __future__ import annotations

import io
import json
import tarfile
import zipfile
from pathlib import Path

from botocore.exceptions import ClientError
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import cv, models
from ..deps import audit, environment_for, fail_audit, game_by_slug, get_db, require_session
from ..services import calibration as calsvc
from ..services import boxes, fleet, journey, matchcfg, runs

router = APIRouter(tags=["calibration"])
FPS = 30000 / 1001


def _active(s: Session, g: models.Game) -> models.Calibration | None:
    return s.query(models.Calibration).filter_by(game_id=g.id, active=True).order_by(models.Calibration.id.desc()).first()


def _view(cal: models.Calibration | None) -> dict | None:
    return models.as_dict(cal) if cal else None


@router.get("/api/games/{slug}/calibration")
def get_cal(slug: str, _=Depends(require_session), s: Session = Depends(get_db)):
    g = runs.calibration_holder(s, game_by_slug(s, slug))
    cal = _active(s, g)
    others = []
    for x in s.query(models.Game).filter(models.Game.id != g.id, models.Game.archived.is_(False)).order_by(models.Game.id.desc()):
        xc = _active(s, x)
        if xc and xc.state == "ready":
            others.append({"slug": x.slug, "name": x.name, "venue": x.venue, "played_on": x.played_on.isoformat() if x.played_on else None,
                           "fitted_on": (xc.sample or {}).get("clip"), "kept": bool(xc.library_key)})
    return {"calibration": _view(cal), "clip": calsvc.sample_name(g.slug), "reuse_candidates": others,
            "history": [models.as_dict(c) for c in s.query(models.Calibration).filter_by(game_id=g.id).order_by(models.Calibration.id.desc())]}


class SampleIn(BaseModel):
    after_kickoff: str = "2:00"          # how far into the first half the sample starts
    seconds: int = 120
    reuse_from: str | None = None
    itype: str = "c6i.4xlarge"


@router.post("/api/games/{slug}/calibration/sample")
def cut_sample(slug: str, body: SampleIn, cs=Depends(require_session), s: Session = Depends(get_db)):
    g = runs.calibration_holder(s, game_by_slug(s, slug))
    env = environment_for(s, g.environment_id)
    src = runs.source_of(s, g)
    if not src:
        raise HTTPException(409, "connect a footage source first")
    kos = {m.camera: m for m in journey.active_marks(s, g) if m.mark == "ko1"}
    cams = sorted((src.cams or {}).keys())
    missing = [c for c in cams if c not in kos]
    if missing:
        raise HTTPException(409, "mark one shared moment on every camera, e.g. the first kick-off (it gives the "
                                 "calibration clip's coarse clock): missing "
                                 + ", ".join(missing))
    try:
        offset = matchcfg.parse_time(body.after_kickoff)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    if not 30 <= body.seconds <= 600:
        raise HTTPException(400, "the sample is 30 s to 10 min long")
    clip = calsvc.sample_name(g.slug)
    start = {c: [kos[c].chapter, round(kos[c].time_s + offset, 3)] for c in cams}
    ref = g.reference_camera or (cams[2] if len(cams) > 2 else cams[0])
    sample = {"clip": clip, "seconds": body.seconds, "frames": int(round(body.seconds * FPS / 30) * 30), "start": start,
              "reference": ref, "reuse_from": body.reuse_from}
    mc = {"match": g.slug, "mode": "sample", "sample": sample, "reference": ref,
          "cams": {c: {"dir": v.get("dir", c), "chapters": v.get("chapters", [])} for c, v in (src.cams or {}).items()},
          "drive": _source_block(s, g, src), "source_root": "set-by-the-box", "work": "set-by-the-box",
          "lock": {"pending": "calibration"}, "marks": {"pending": "calibration"}}
    for c in [x for x in s.query(models.Calibration).filter_by(game_id=g.id, active=True)]:
        c.active = False
    cal = models.Calibration(game_id=g.id, state="sample_running", sample=sample, created_by=cs.identity.arn,
                             reused_from=None)
    s.add(cal)
    s.flush()
    sess = cs.aws(env.region)
    try:
        r = fleet.launch_box_mode(env, sess, g.slug, mc, itype=body.itype, vol_gb=200)
    except Exception as e:         # noqa: BLE001
        cal.state = "new"
        fail_audit("calibration.sample", cs, e, entity="game", entity_id=g.id, game_id=g.id)
        raise HTTPException(400, "could not start the sample cut: "
                            + boxes.explain(s, sess.client("ec2", region_name=env.region), e)) from e
    run = models.Run(game_id=g.id, kind="sample", match=g.slug, label="Calibration sample", state="running",
                     instance_id=r["instance_id"], started_at=models.now(),
                     params={"sample": sample, "previous_log": r.get("previous_log")},
                     code_key=(r.get("code") or {}).get("key"), created_by=cs.identity.arn)
    s.add(run)
    audit(s, cs, "calibration.sample", entity="calibration", entity_id=cal.id, game_id=g.id,
          details={"sample": sample, "instance": r["instance_id"]})
    return {"calibration": _view(cal), "run": models.as_dict(run)}


def _source_block(s: Session, g: models.Game, src: models.Source) -> dict:
    return matchcfg.source_block(s, g, src)


@router.get("/api/games/{slug}/calibration/download")
def download(slug: str, folder: str | None = None, cs=Depends(require_session), s: Session = Depends(get_db)):
    """Presigned links to every camera's sample + a PowerShell script that lays the folder out (the page's folder
    written in)."""
    g = runs.calibration_holder(s, game_by_slug(s, slug))
    env = environment_for(s, g.environment_id)
    cal = _active(s, g)
    if not cal or cal.state not in ("sample_ready", "uploaded", "ready"):
        raise HTTPException(409, "the sample is not cut yet")
    clip = cal.sample["clip"]
    s3 = cs.aws(env.region).client("s3", region_name=env.region)
    pre = env.store_prefix.strip("/")
    urls = {}
    for cam in sorted(cal.sample["start"]):
        key = f"{pre}/{g.slug}/sample/{cam}.mp4"
        urls[cam] = s3.generate_presigned_url("get_object", Params={"Bucket": env.bucket, "Key": key}, ExpiresIn=6 * 3600)
    folder = folder or f"D:\\Gamescope\\calibration\\{g.slug}"
    audit(s, cs, "calibration.download", entity="calibration", entity_id=cal.id, game_id=g.id, details={"cameras": list(urls)})
    return {"clip": clip, "urls": urls, "expires_hours": 6, "script": calsvc.links_script(urls, folder, clip),
            "setup_zip": f"/api/games/{slug}/calibration/setup.zip"}


@router.get("/api/games/{slug}/calibration/setup.zip")
def setup_zip(slug: str, folder: str = r"D:\Gamescope\calibration", length: float | None = None, width: float | None = None,
              cs=Depends(require_session), s: Session = Depends(get_db)):
    g = runs.calibration_holder(s, game_by_slug(s, slug))
    env = environment_for(s, g.environment_id)
    cal = _active(s, g)
    if not cal or not cal.sample:
        raise HTTPException(409, "cut the sample first")
    clip = cal.sample["clip"]
    store = cv.hub_store(env, cs.aws(env.region))
    cut = store.get_bytes(f"{g.slug}/sample/sync_cut_{clip}.json")
    dims = None
    if length and width:
        if not (40 <= length <= 130 and 25 <= width <= 100):
            raise HTTPException(400, "pitch length 40-130 m and width 25-100 m")
        dims = json.dumps({"length": length, "width": width, "_note": f"measured pitch for {g.slug} (console)"}).encode()
    buf = io.BytesIO()
    cams = sorted(cal.sample["start"])
    rig = calsvc.rig_template(g.slug, cams, cal.sample["reference"], folder, json.loads(dims) if dims else None)
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("rig.json", json.dumps(rig, indent=2))
        if cut:
            z.writestr(f"calib/sync_cut_{clip}.json", cut)
        if dims:
            z.writestr("calib/pitch_dims.json", dims)
        if cal.sample.get("reuse_from"):
            old = s.query(models.Game).filter_by(slug=cal.sample["reuse_from"]).one_or_none()
            oc = _active(s, old) if old else None
            if oc:
                tar = _bundle_bytes(env, cs, oc)
                if not tar:
                    raise HTTPException(409, f"the calibration of {old.slug} is no longer in the hub (match data expires "
                                             "after 30 days and it was not kept) -- calibrate this game instead")
                with tarfile.open(fileobj=io.BytesIO(tar)) as t:
                    for m in t.getmembers():
                        if m.isfile() and calsvc.is_rig_file(m.name):
                            z.writestr(m.name, t.extractfile(m).read())
    audit(s, cs, "calibration.setup_zip", entity="calibration", entity_id=cal.id, game_id=g.id, details={"folder": folder})
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{clip}_setup.zip"'})


def _bundle_bytes(env: models.Environment, cs, cal: models.Calibration) -> bytes | None:
    """A calibration's bundle: the kept library copy first, else the run copy (gone after the 30-day expiry)."""
    s3 = cs.aws(env.region).client("s3")
    for key in (cal.library_key, cal.bundle_key):
        if not key:
            continue
        try:
            return s3.get_object(Bucket=env.bucket, Key=key)["Body"].read()
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") not in ("NoSuchKey", "404", "NotFound"):
                raise
    return None


@router.post("/api/games/{slug}/calibration/keep")
def keep(slug: str, cs=Depends(require_session), s: Session = Depends(get_db)):
    """Copy the ready calibration's bundle into the library (rigs/, never expires) -- for calibrations made before the
    library existed, e.g. c19's, whose only copy sits under matches/ and expires with the match."""
    g = runs.calibration_holder(s, game_by_slug(s, slug))
    env = environment_for(s, g.environment_id)
    cal = _active(s, g)
    if not cal or cal.state != "ready" or not cal.bundle_key or not cal.bundle_hash:
        raise HTTPException(409, "there is no ready calibration bundle to keep")
    if cal.library_key:
        return {"library_key": cal.library_key, "copied": False}
    lib = calsvc.library_key(g.slug, cal.bundle_hash)
    try:
        cs.aws(env.region).client("s3").copy_object(Bucket=env.bucket, Key=lib,
                                                     CopySource={"Bucket": env.bucket, "Key": cal.bundle_key})
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") in ("NoSuchKey", "404", "NotFound"):
            raise HTTPException(409, f"{cal.bundle_key} is no longer in the hub -- it expired with the match") from None
        raise
    cal.library_key = lib
    audit(s, cs, "calibration.keep", entity="calibration", entity_id=cal.id, game_id=g.id,
          details={"from": cal.bundle_key, "to": lib})
    return {"library_key": lib, "copied": True}


async def _save_upload(rels: list, files: list[UploadFile], folder: Path) -> tuple[list, int]:
    """rig.json + calib/** of a picked folder into `folder` (cleared first); anything else is dropped."""
    if len(rels) != len(files):
        raise HTTPException(400, "paths and files do not match")
    calsvc.clear(folder)
    folder.mkdir(parents=True, exist_ok=True)
    kept, total = [], 0
    for rel, f in zip(rels, files):
        r = calsvc.safe_rel(rel)
        data = await f.read()
        if not r:
            continue
        total += len(data)
        if total > 200 * 2 ** 20:
            raise HTTPException(413, "calibration uploads stop at 200 MB -- pick only rig.json and calib/")
        p = folder / r
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        kept.append({"path": r, "size": len(data)})
    if not (folder / "rig.json").exists():
        raise HTTPException(400, "rig.json was not in the upload -- pick the sample folder (the one holding rig.json)")
    return kept, total


def _prep_cal(s: Session, g: models.Game) -> models.Calibration:
    cal = _active(s, g)
    if not cal or cal.state not in ("sample_ready", "uploaded", "ready") or not (cal.sample or {}).get("start"):
        raise HTTPException(409, "cut the calibration clip first")
    if (cal.sample or {}).get("imported"):
        raise HTTPException(409, "this game runs on an imported rig -- nothing to prepare")
    return cal


@router.post("/api/games/{slug}/calibration/outlines")
async def upload_outlines(slug: str, paths: str = Form(...), files: list[UploadFile] = File(...),
                          cs=Depends(require_session), s: Session = Depends(get_db)):
    """The pitch outlines (+ kit colours if you have them) for the box prep: rig.json + calib/** of the calibration
    folder, every camera's roi.json required. Stored in the hub as <match>/calibration/prep/outlines.tar."""
    g = runs.calibration_holder(s, game_by_slug(s, slug))
    env = environment_for(s, g.environment_id)
    cal = _prep_cal(s, g)
    if (cal.prep or {}).get("state") == "running":
        raise HTTPException(409, "the box is preparing the clip now -- wait for it (or shut it down) before new outlines")
    folder = calsvc.prep_dir(g.slug, cal.id)
    kept, total = await _save_upload(json.loads(paths), files, folder)
    try:
        rig = json.loads((folder / "rig.json").read_text(encoding="utf-8-sig"))
    except ValueError as e:
        raise HTTPException(400, f"rig.json is not valid JSON: {e}") from e
    cams = sorted(cal.sample["start"])
    checks = calsvc.outline_checks(folder, cams)
    missing = [c for c in checks if c["state"] == "missing"]
    if missing:
        raise HTTPException(400, "every camera needs its pitch outline before the box can run: missing "
                            + ", ".join(c["detail"] for c in missing))
    cp = cv.mod("calib_prep")
    cv.hub_store(env, cs.aws(env.region)).put_bytes(f"{g.slug}/{cp.OUTLINES_KEY}", cp.outlines_tar(folder, rig))
    cal.prep = {"state": "outlines", "files": kept, "cams": cams, "checks": checks, "kits": (folder / "calib" / "kits.json").exists(),
                "outlines_at": models.now().isoformat(), "by": cs.identity.arn}
    audit(s, cs, "calibration.outlines", entity="calibration", entity_id=cal.id, game_id=g.id,
          details={"files": len(kept), "bytes": total, "kits": cal.prep["kits"]})
    return {"calibration": _view(cal)}


class PrepIn(BaseModel):
    itype: str = calsvc.PREP_TYPE


@router.post("/api/games/{slug}/calibration/prep")
def start_prep(slug: str, body: PrepIn, cs=Depends(require_session), s: Session = Depends(get_db)):
    """One GPU box runs 8 (kit colours, only when none was uploaded) + 8b (anti-wobble) + 9c (boxes) of the
    calibration clip on the uploaded outlines (ingest_box.sh mode prep -> CV calib_prep.py box)."""
    g = runs.calibration_holder(s, game_by_slug(s, slug))
    env = environment_for(s, g.environment_id)
    cal = _prep_cal(s, g)
    prep = dict(cal.prep or {})
    if prep.get("state") not in ("outlines", "ready", "failed"):
        raise HTTPException(409, "upload the outlines first" if not prep else "the box is preparing the clip now")
    if body.itype not in calsvc.PREP_TYPES:
        raise HTTPException(400, f"the prep runs on {' or '.join(calsvc.PREP_TYPES)} (the image's engines are built for the A10G)")
    cp = cv.mod("calib_prep")
    mc = {"match": g.slug, "mode": "prep", "prep": {"clip": cal.sample["clip"], "cams": prep.get("cams") or sorted(cal.sample["start"]),
                                                   "outlines": cp.OUTLINES_KEY, "result": cp.RESULT_KEY}}
    sess = cs.aws(env.region)
    try:
        r = fleet.launch_box_mode(env, sess, g.slug, mc, itype=body.itype, vol_gb=200)
    except Exception as e:         # noqa: BLE001
        fail_audit("calibration.prep", cs, e, entity="game", entity_id=g.id, game_id=g.id)
        raise HTTPException(400, "could not start the prep box: "
                            + boxes.explain(s, sess.client("ec2", region_name=env.region), e)) from e
    run = models.Run(game_id=g.id, kind="prep", match=g.slug, label="Calibration prep on a box", state="running",
                     instance_id=r["instance_id"], started_at=models.now(),
                     params={"prep": mc["prep"], "itype": body.itype, "previous_log": r.get("previous_log")},
                     code_key=(r.get("code") or {}).get("key"), created_by=cs.identity.arn)
    s.add(run)
    s.flush()
    prep.update(state="running", run_id=run.id, started_at=models.now().isoformat(), itype=body.itype)
    for k in ("error", "summary", "ready_at"):
        prep.pop(k, None)
    cal.prep = prep
    audit(s, cs, "calibration.prep", entity="calibration", entity_id=cal.id, game_id=g.id,
          details={"instance": r["instance_id"], "itype": body.itype})
    return {"calibration": _view(cal), "run": models.as_dict(run)}


@router.get("/api/games/{slug}/calibration/prep/download")
def prep_download(slug: str, folder: str | None = None, cs=Depends(require_session), s: Session = Depends(get_db)):
    """A presigned link to the box's work + the PowerShell that unpacks it into the calibration folder."""
    g = runs.calibration_holder(s, game_by_slug(s, slug))
    env = environment_for(s, g.environment_id)
    cal = _active(s, g)
    if not cal or (cal.prep or {}).get("state") != "ready":
        raise HTTPException(409, "the box has not finished preparing the clip")
    cp = cv.mod("calib_prep")
    clip = cal.sample["clip"]
    key = f"{env.store_prefix.strip('/')}/{g.slug}/{cp.RESULT_KEY}".lstrip("/")
    url = cs.aws(env.region).client("s3", region_name=env.region).generate_presigned_url(
        "get_object", Params={"Bucket": env.bucket, "Key": key}, ExpiresIn=6 * 3600)
    folder = folder or f"D:\\Gamescope\\calibration\\{g.slug}"
    audit(s, cs, "calibration.prep_download", entity="calibration", entity_id=cal.id, game_id=g.id, details={"folder": folder})
    return {"clip": clip, "url": url, "expires_hours": 6, "script": calsvc.prep_script(url, folder, clip)}


@router.post("/api/games/{slug}/calibration/upload")
async def upload(slug: str, paths: str = Form(...), files: list[UploadFile] = File(...), cs=Depends(require_session),
                 s: Session = Depends(get_db)):
    """rig.json + calib/** from the calibrated folder (the page filters the folder to these before sending)."""
    g = runs.calibration_holder(s, game_by_slug(s, slug))
    env = environment_for(s, g.environment_id)
    cal = _active(s, g)
    if not cal:
        cal = models.Calibration(game_id=g.id, state="new", created_by=cs.identity.arn,
                                 sample={"clip": calsvc.sample_name(g.slug), "start": {}})
        s.add(cal)
        s.flush()
    folder = calsvc.work_dir(g.slug, cal.id)
    kept, total = await _save_upload(json.loads(paths), files, folder)
    try:
        rig = json.loads((folder / "rig.json").read_text(encoding="utf-8-sig"))
    except ValueError as e:
        raise HTTPException(400, f"rig.json is not valid JSON: {e}") from e
    clip = (cal.sample or {}).get("clip") or calsvc.sample_name(g.slug)
    cams = sorted((cal.sample or {}).get("start", {}).keys()) or rig.get("cams", [])
    rig2 = calsvc.reroot(rig, folder / "calib")
    checks = calsvc.checklist(folder, rig2, cams, clip)
    cal.files, cal.checks, cal.rig_template = kept, checks, rig
    cal.state = "uploaded"
    missing = [c for c in checks if c["state"] == "missing"]
    out = {"calibration": None, "missing": missing}
    if not missing:
        (folder / "rig.json").write_text(json.dumps(rig2, indent=2))
        tar, digest = fleet.make_bundle(folder)
        key = f"{g.slug}/rig/rig-{digest}.tar"
        cv.hub_store(env, cs.aws(env.region)).put_file(tar, key)
        cal.bundle_key, cal.bundle_hash = f"{env.store_prefix}/{key}", digest
        lib = calsvc.library_key(g.slug, digest)
        cs.aws(env.region).client("s3").upload_file(str(tar), env.bucket, lib)
        cal.library_key = lib
        chapters = {c: v[0] for c, v in (cal.sample or {}).get("start", {}).items()}
        sj = cv.hub_store(env, cs.aws(env.region)).get_bytes(f"{g.slug}/sample/sample.json")
        if sj:
            used = json.loads(sj).get("cams", {})
            chapters.update({c: v["chapter"] for c, v in used.items() if v.get("chapter")})
        cal.lock = calsvc.lock_block(clip, chapters)
        cal.state = "ready"
        g.reference_camera = rig.get("ref_cam") or g.reference_camera
        if g.stage in ("calibration", "copy"):
            g.stage = "plan"
    audit(s, cs, "calibration.upload", entity="calibration", entity_id=cal.id, game_id=g.id,
          details={"files": len(kept), "bytes": total, "missing": [m["key"] for m in missing], "bundle": cal.bundle_key})
    out["calibration"] = _view(cal)
    return out
