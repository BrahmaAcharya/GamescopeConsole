"""Fleet: capacity, the suggestion, start / scale / stop, the code version."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import cv, models
from ..deps import audit, environment_for, fail_audit, game_by_slug, get_db, require_session
from ..services import envcheck, fleet, provision

router = APIRouter(tags=["fleet"])


@router.get("/api/fleet")
def fleet_state(environment_id: int | None = None, cs=Depends(require_session), s: Session = Depends(get_db)):
    env = environment_for(s, environment_id or cs.environment_id)
    sess = cs.aws(env.region)
    events = (s.query(models.FleetEvent).filter_by(environment_id=env.id).order_by(models.FleetEvent.id.desc()).limit(30))
    return {"environment": {"id": env.id, "name": env.name, "region": env.region, "asg": env.asg_name,
                            "max_boxes": env.max_boxes, "types": env.worker_types, "auto_topup": env.auto_topup},
            "asg": fleet.asg_state(env, sess), "queues": fleet.queue_depths(env, sess),
            "code": fleet.current_code(env, sess), "events": [models.as_dict(e) for e in events]}


@router.get("/api/fleet/dead-letters")
def dead_letters(environment_id: int | None = None, cs=Depends(require_session), s: Session = Depends(get_db)):
    """The units the queues gave up on. A letter whose unit has since finished is a stale copy: `done`, nothing to send."""
    env = environment_for(s, environment_id or cs.environment_id)
    sess = cs.aws(env.region)
    try:
        rows = fleet.dead_letters(env, sess)
    except Exception as e:         # noqa: BLE001
        return {"letters": [], "error": f"could not read the dead-letter queue: {str(e)[:300]}"}
    mw, store = cv.mod("match_worker"), cv.hub_store(env, sess) if rows else None
    out = []
    for r in rows:
        b = r["body"]
        uid = mw.unit_key(b) if b.get("kind") and b.get("window") else None
        out.append({"id": r["id"], "sent_at": r["sent_at"], "match": b.get("match"), "kind": b.get("kind"), "window": b.get("window"),
                    "camera": b.get("cam"), "rerun": (b.get("rerun") or {}).get("id"), "uid": uid,
                    "done": bool(uid and store.exists(mw.k_unit(b.get("match"), uid, "done.json")))})
    return {"letters": out}


@router.post("/api/fleet/dead-letters/{message_id}/resend")
def resend_dead_letter(message_id: str, environment_id: int | None = None, cs=Depends(require_session), s: Session = Depends(get_db)):
    env = environment_for(s, environment_id or cs.environment_id)
    try:
        r = fleet.resend_dead_letter(env, cs.aws(env.region), message_id)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e
    audit(s, cs, "fleet.dead_letter.resend", entity="environment", entity_id=env.id, details={"id": message_id, **r})
    return {"ok": True, **r}


@router.post("/api/fleet/dead-letters/{message_id}/discard")
def discard_dead_letter(message_id: str, environment_id: int | None = None, cs=Depends(require_session), s: Session = Depends(get_db)):
    env = environment_for(s, environment_id or cs.environment_id)
    try:
        fleet.discard_dead_letter(env, cs.aws(env.region), message_id)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e
    audit(s, cs, "fleet.dead_letter.discard", entity="environment", entity_id=env.id, details={"id": message_id})
    return {"ok": True}


@router.get("/api/fleet/capacity")
def capacity(environment_id: int | None = None, target: int = 24, cs=Depends(require_session), s: Session = Depends(get_db)):
    env = environment_for(s, environment_id or cs.environment_id)
    sess = cs.aws(env.region)
    types = list(env.worker_types)
    out = {"types": []}
    try:
        out["quotas"] = envcheck.quotas(sess, env.region)
    except Exception as e:         # noqa: BLE001
        out["quotas"] = {"error": str(e)[:200]}
    try:
        spot = fleet.spot_prices(env, sess, types)
    except Exception as e:         # noqa: BLE001
        spot, out["spot_error"] = {}, str(e)[:200]
    od = fleet.on_demand_prices(env, sess, types)
    for t in types:
        out["types"].append({"type": t, "vcpus": fleet.TYPE_VCPUS.get(t), "spot": spot.get(t), "on_demand": od.get(t),
                             "score": fleet.placement_scores(env, sess, [t], target)})
    return out


class SuggestIn(BaseModel):
    type: str = "g6.2xlarge"
    target_minutes: float | None = 150
    spot_price: float | None = None
    on_demand_price: float | None = None
    spot_quota_vcpus: float | None = None
    on_demand_quota_vcpus: float | None = None


@router.post("/api/games/{slug}/provision/suggest")
def suggest(slug: str, body: SuggestIn, cs=Depends(require_session), s: Session = Depends(get_db)):
    g = game_by_slug(s, slug)
    env = environment_for(s, g.environment_id)
    return provision.suggest(s, g, itype=body.type, spot_price=body.spot_price,
                             od_price=body.on_demand_price or fleet.OD_PRICE.get(body.type),
                             quota_vcpus=body.spot_quota_vcpus, od_quota_vcpus=body.on_demand_quota_vcpus,
                             target_minutes=body.target_minutes, max_boxes=env.max_boxes or 48)


class UpIn(BaseModel):
    boxes: int
    types: list[str] | None = None
    on_demand_base: int | None = None
    push_code: bool = True
    game: str | None = None
    estimate: dict | None = None


@router.post("/api/fleet/up")
def up(body: UpIn, environment_id: int | None = None, cs=Depends(require_session), s: Session = Depends(get_db)):
    env = environment_for(s, environment_id or cs.environment_id)
    sess = cs.aws(env.region)
    game = game_by_slug(s, body.game) if body.game else None
    try:
        code = fleet.push_code(env, sess) if body.push_code else {"key": fleet.current_code(env, sess)}
        r = fleet.fleet_up(env, sess, body.boxes, body.types, body.on_demand_base)
    except (ValueError, RuntimeError) as e:
        fail_audit("fleet.up", cs, e, entity="environment", entity_id=env.id, game_id=game.id if game else None)
        raise HTTPException(400, str(e)) from e
    s.add(models.FleetEvent(environment_id=env.id, kind="up", desired=r["desired"], on_demand_base=r["on_demand_base"],
                            types=r["types"], reason=f"started from the console{' for ' + game.slug if game else ''}",
                            actor=cs.identity.arn))
    if game:
        run = (s.query(models.Run).filter(models.Run.game_id == game.id, models.Run.kind.in_(("process", "rerun")))
               .order_by(models.Run.id.desc()).first())
        if run:
            run.estimate = body.estimate or run.estimate
            run.code_key = code.get("key")
            if run.state == "planned":
                run.state = "running"
                run.started_at = run.started_at or models.now()
    audit(s, cs, "fleet.up", entity="environment", entity_id=env.id, game_id=game.id if game else None,
          details={**r, "code": code, "estimate": body.estimate})
    return {**r, "code": code}


class ScaleIn(BaseModel):
    boxes: int


@router.post("/api/fleet/scale")
def scale(body: ScaleIn, environment_id: int | None = None, cs=Depends(require_session), s: Session = Depends(get_db)):
    env = environment_for(s, environment_id or cs.environment_id)
    try:
        r = fleet.fleet_scale(env, cs.aws(env.region), body.boxes)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    s.add(models.FleetEvent(environment_id=env.id, kind="scale", desired=body.boxes, actor=cs.identity.arn,
                            reason="scaled from the console"))
    audit(s, cs, "fleet.scale", entity="environment", entity_id=env.id, details=r)
    return r


@router.post("/api/fleet/down")
def down(environment_id: int | None = None, cs=Depends(require_session), s: Session = Depends(get_db)):
    env = environment_for(s, environment_id or cs.environment_id)
    r = fleet.fleet_down(env, cs.aws(env.region))
    s.add(models.FleetEvent(environment_id=env.id, kind="down", desired=0, actor=cs.identity.arn,
                            reason="stopped from the console"))
    audit(s, cs, "fleet.down", entity="environment", entity_id=env.id, details=r)
    return r


@router.post("/api/fleet/push-code")
def push(environment_id: int | None = None, cs=Depends(require_session), s: Session = Depends(get_db)):
    env = environment_for(s, environment_id or cs.environment_id)
    try:
        r = fleet.push_code(env, cs.aws(env.region))
    except Exception as e:         # noqa: BLE001
        fail_audit("fleet.push_code", cs, e, entity="environment", entity_id=env.id)
        raise HTTPException(400, f"could not push the code: {e}") from e
    audit(s, cs, "fleet.push_code", entity="environment", entity_id=env.id, details=r)
    return r
