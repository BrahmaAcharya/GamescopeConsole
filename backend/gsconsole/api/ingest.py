"""Copy the footage, preview the plan, cut it -- each one an ingest box the console launches and follows."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import models
from ..deps import audit, environment_for, fail_audit, game_by_slug, get_db, require_session
from ..services import fleet, matchcfg

router = APIRouter(tags=["ingest"])


class IngestIn(BaseModel):
    mode: str                           # copy | plan | cut
    videos: bool = True
    itype: str | None = None
    vol_gb: int | None = None
    keep_box: bool = False
    push_code: bool = True


@router.get("/api/games/{slug}/ingest")
def ingest_state(slug: str, _=Depends(require_session), s: Session = Depends(get_db)):
    g = game_by_slug(s, slug)
    runs = (s.query(models.Run).filter(models.Run.game_id == g.id, models.Run.kind.in_(("ingest", "sample")))
            .order_by(models.Run.id.desc()).all())
    src = s.query(models.Source).filter_by(game_id=g.id, active=True).order_by(models.Source.id.desc()).first()
    files = []
    if src:
        files = [models.as_dict(f) for f in s.query(models.SourceFile).filter_by(source_id=src.id)
                 .order_by(models.SourceFile.camera, models.SourceFile.chapter_index)]
    return {"runs": [models.as_dict(r) for r in runs], "copied": bool(matchcfg.copy_done(s, g)),
            "source": models.as_dict(src) if src else None, "files": files}


@router.post("/api/games/{slug}/ingest")
def start_ingest(slug: str, body: IngestIn, cs=Depends(require_session), s: Session = Depends(get_db)):
    g = game_by_slug(s, slug)
    env = environment_for(s, g.environment_id)
    sess = cs.aws(env.region)
    if body.mode not in ("copy", "plan", "cut"):
        raise HTTPException(400, "mode is copy, plan or cut")
    try:
        if body.mode == "copy":
            mc = matchcfg.copy_config(s, g)
            r = fleet.launch_box_mode(env, sess, g.slug, mc, itype=body.itype or "c6i.4xlarge", vol_gb=body.vol_gb or 100,
                                      keep=body.keep_box, push=body.push_code)
            label = "Copy footage"
        else:
            mc = matchcfg.build(s, g)
            cal = (s.query(models.Calibration).filter_by(game_id=g.id, active=True, state="ready")
                   .order_by(models.Calibration.id.desc()).first())
            bundle = _bundle_from_hub(env, sess, cal)
            r = fleet.launch_ingest(env, sess, g.slug, mc, bundle, plan_only=body.mode == "plan", videos=body.videos,
                                    itype=body.itype or fleet.INGEST_TYPE, vol_gb=body.vol_gb or 500, keep=body.keep_box,
                                    push=body.push_code)
            label = "Plan preview" if body.mode == "plan" else "Cut halves and windows"
    except (ValueError, RuntimeError) as e:
        fail_audit(f"ingest.{body.mode}", cs, e, entity="game", entity_id=g.id, game_id=g.id)
        raise HTTPException(400, str(e)) from e
    params = {"mode": body.mode, "plan_only": body.mode == "plan", "no_videos": not body.videos,
              "match_config": r.get("match_config") or mc}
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
    sess.client("s3", region_name=env.region).download_file(env.bucket, cal.bundle_key, str(tmp))
    return tmp, cal.bundle_hash
