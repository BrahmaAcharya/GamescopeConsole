"""Copy the footage, preview the plan, cut it -- each one an ingest box the console launches and follows."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import models
from ..deps import audit, environment_for, fail_audit, game_by_slug, get_db, require_session
from ..services import calibration as calsvc
from ..services import boxes, fleet, matchcfg, runs
from ..services import sources as src

router = APIRouter(tags=["ingest"])


class IngestIn(BaseModel):
    mode: str                           # copy | plan | cut
    videos: bool = True
    itype: str | None = None
    vol_gb: int | None = None
    keep_box: bool = False
    push_code: bool = True
    drive_anyway: bool = False          # the operator went past the Drive check's stop


@router.get("/api/games/{slug}/ingest")
def ingest_state(slug: str, _=Depends(require_session), s: Session = Depends(get_db)):
    g = game_by_slug(s, slug)
    h = runs.source_holder(s, g)
    rows = (s.query(models.Run).filter(models.Run.game_id.in_({g.id, h.id}), models.Run.kind.in_(("ingest", "sample", "prep")))
            .order_by(models.Run.id.desc()).all())
    src = runs.source_of(s, g)
    files = []
    if src:
        files = [models.as_dict(f) for f in s.query(models.SourceFile).filter_by(source_id=src.id)
                 .order_by(models.SourceFile.camera, models.SourceFile.chapter_index)]
    return {"runs": [models.as_dict(r) for r in rows], "copied": bool(matchcfg.copy_done(s, h)),
            "source": models.as_dict(src) if src else None, "files": files}


@router.post("/api/games/{slug}/ingest")
def start_ingest(slug: str, body: IngestIn, cs=Depends(require_session), s: Session = Depends(get_db)):
    g = game_by_slug(s, slug)
    if body.mode not in ("copy", "plan", "cut"):
        raise HTTPException(400, "mode is copy, plan or cut")
    if body.mode == "copy":
        g = runs.source_holder(s, g)                        # the footage belongs to the game, not to one run
    elif runs.is_game(g):
        raise HTTPException(409, "plan and cut a run of this game: the sample, the full game or a clip")
    env = environment_for(s, g.environment_id)
    sess = cs.aws(env.region)
    if body.mode == "copy" and not body.drive_anyway:
        chk = runs.drive_status(s, g, env, sess)
        if chk["state"] in src.DRIVE_STOPS:
            raise HTTPException(409, f"{chk['why']} The steps are on the Copy tab.")
    launch: dict = {}
    try:
        if body.mode == "copy":
            mc = matchcfg.copy_config(s, g)
            r = fleet.launch_box_mode(env, sess, g.slug, mc, itype=body.itype or "c6i.4xlarge", vol_gb=body.vol_gb or 200,
                                      keep=body.keep_box, push=body.push_code)
            label = "Copy footage"
        else:
            mc = matchcfg.build(s, g)
            cal = runs.calibration_of(s, g, ready=True)
            kits, keepers = runs.kits_of(s, g)
            sheet, pose = runs.sheet_of(s, g)
            launch = {"calibration_hash": cal.bundle_hash if cal else None, "kits_hash": runs.kits_hash(kits, keepers),
                      "lock": cal.lock if cal else None}
            sh = runs.sheet_hash(sheet, pose)
            if sh:
                launch["sheet_hash"] = sh                    # absent = no sheet and the strips, as before
            if g.role == "full":
                _guard_full(s, g, launch)
            bundle = calsvc.compose_bundle(*_bundle_from_hub(env, sess, cal), kits, keepers,
                                           runs.sheet_used(sheet), pose)
            launch["bundle_hash"] = bundle[1]
            r = fleet.launch_ingest(env, sess, g.slug, mc, bundle, plan_only=body.mode == "plan", videos=body.videos,
                                    itype=body.itype or fleet.INGEST_TYPE, vol_gb=body.vol_gb or 500, keep=body.keep_box,
                                    push=body.push_code)
            label = "Plan preview" if body.mode == "plan" else "Cut halves and windows"
    except (ValueError, RuntimeError) as e:
        fail_audit(f"ingest.{body.mode}", cs, e, entity="game", entity_id=g.id, game_id=g.id)
        raise HTTPException(400, boxes.explain(s, sess.client("ec2", region_name=env.region), e)) from e
    params = {"mode": body.mode, "plan_only": body.mode == "plan", "no_videos": not body.videos,
              "match_config": r.get("match_config") or mc, "previous_log": r.get("previous_log"), **launch}
    run = models.Run(game_id=g.id, kind="ingest", match=g.slug, label=label, state="running", instance_id=r["instance_id"],
                     started_at=models.now(), params=params, code_key=(r.get("code") or {}).get("key"),
                     created_by=cs.identity.arn)
    s.add(run)
    if body.mode == "cut" and not s.query(models.Run).filter_by(game_id=g.id, kind="process", match=g.slug).first():
        s.add(models.Run(game_id=g.id, kind="process", match=g.slug, label="Processing", state="planned",
                         created_by=cs.identity.arn))
    s.flush()
    audit(s, cs, f"ingest.{body.mode}", entity="run", entity_id=run.id, game_id=g.id,
          details={"instance": r["instance_id"], "code": r.get("code"), "videos": body.videos})
    return models.as_dict(run)


def _bundle_from_hub(env, sess, cal):
    """The calibration's bundle tar, fetched back from the hub (the ingest launch re-uploads it under the match)."""
    import tempfile
    from pathlib import Path
    if not cal or not cal.bundle_key or not cal.bundle_hash:
        raise ValueError("finish calibration first")
    tmp = Path(tempfile.mkdtemp(prefix="gsrig_")) / f"rig-{cal.bundle_hash}.tar"
    s3 = sess.client("s3", region_name=env.region)
    for key in (cal.library_key, cal.bundle_key):          # the kept copy first: the match copy expires
        if not key:
            continue
        try:
            s3.download_file(env.bucket, key, str(tmp))
            return tmp, cal.bundle_hash
        except Exception as e:                               # noqa: BLE001 -- try the next copy, then say why
            last = e
    raise ValueError(f"the calibration bundle is no longer in the hub ({last}) -- keep calibrations permanently "
                     "(Calibration page) or calibrate again")


def _guard_full(s, g, launch: dict) -> None:
    """The full game is cut around its OK'd sample, so both must stand on the same calibration, kit colours and
    frame-lock -- else the sample's windows would join the rest on another rig (the done check compares the lock
    offsets only, never the calibration or the kits)."""
    for slug in g.done_matches or []:
        sm = s.query(models.Game).filter_by(slug=slug).one_or_none()
        if not sm:
            raise ValueError(f"the sample {slug} is not in the console")
        if (sm.verdict or {}).get("state") != "ok":
            raise ValueError(f"the sample {slug} has no OK yet -- check it first")
        cut = next((r for r in s.query(models.Run).filter_by(game_id=sm.id, kind="ingest").order_by(models.Run.id.desc())
                    if (r.params or {}).get("mode") == "cut"), None)
        was = (cut.params or {}) if cut else {}
        diffs = [label for k, label in (("calibration_hash", "calibration"), ("kits_hash", "kit colours"),
                                        ("lock", "frame-lock"), ("sheet_hash", "team sheet or number reader"))
                 if was.get(k) != launch.get(k)]
        if diffs:
            raise ValueError(f"the sample {slug} was processed on a different " + ", ".join(diffs) +
                             " -- reprocess the sample, or process the full game without it")
