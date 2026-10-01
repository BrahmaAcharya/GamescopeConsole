"""Provisioning: how many boxes, which type, what it costs, when it finishes.

A game's work is a fixed number of unit-hours: more boxes finish sooner at roughly the same cost; the cost moves with
the box type and the spot price. The suggestion simulates the queue (eta.simulate) for a range of box counts.
"""
from __future__ import annotations

import datetime as dt
import math

from sqlalchemy.orm import Session

from .. import eta, models
from . import fleet, timing

INGEST_HOURS = 1.2           # c19: Drive fetch + cuts + the 720p videos on a c6i.8xlarge (~56 min of it the videos)


def plan_units(game: models.Game, s: Session) -> list[dict]:
    """[{uid, kind, window, half, frames}] from the game's plan, or an estimate from its phase marks."""
    plan = game.plan
    out = []
    if plan:
        frames = {w["name"]: int(w["frames"]) for w in plan.get("windows", [])}
        halves = {w["name"]: str(w["half"])[:2] for w in plan.get("windows", [])}
        for u in plan.get("units", []):
            out.append({"uid": u["id"], "kind": u["kind"], "window": u["window"], "half": halves.get(u["window"]),
                        "frames": frames.get(u["window"])})
        for h in sorted(set(halves.values())):
            out.append({"uid": f"data/{h}", "kind": "data", "window": h, "half": h, "frames": None})
        return out
    # no plan yet: ~90 minutes of play, 5-minute windows (c19's grid: 8,730 frames, 4 cameras)
    cams = len(game.cameras or []) or 4
    n_per_half = 9
    for h in ("h1", "h2"):
        for i in range(1, n_per_half + 1):
            w = f"{game.slug}_{h}w{i:02d}"
            for c in range(1, cams + 1):
                out.append({"uid": f"cam/{w}/camera_0{c}", "kind": "camera", "window": w, "half": h, "frames": 8730})
            out.append({"uid": f"fuse/{w}", "kind": "fusion", "window": w, "half": h, "frames": 8730})
        out.append({"uid": f"data/{h}", "kind": "data", "window": h, "half": h, "frames": None})
    return out


def sim_factory(units: list[dict], tm: timing.TimeModel, itype: str):
    def make():
        out = []
        for i, u in enumerate(units):
            state = "queued" if u["kind"] == "camera" else "waiting"
            out.append(eta.SimUnit(uid=u["uid"], kind=u["kind"], window=u["window"], half=u["half"], state=state,
                                   minutes=tm.unit(u["kind"], itype, u["frames"]), order=i))
        return out
    return make


def suggest(s: Session, game: models.Game, *, itype: str, spot_price: float | None, od_price: float | None,
            quota_vcpus: float | None, od_quota_vcpus: float | None, target_minutes: float | None = None,
            max_boxes: int = 48) -> dict:
    tm = timing.build(s)
    units = plan_units(game, s)
    make = sim_factory(units, tm, itype)
    vcpu = fleet.TYPE_VCPUS.get(itype, 4)
    cap = max_boxes
    if quota_vcpus:
        cap = min(cap, int(quota_vcpus // vcpu))
    cap = max(1, cap)
    unit_hours = sum(u.minutes for u in make()) / 60.0
    curve = []
    seen = set()
    for n in sorted({1, 2, 4, 6, 8, 12, 16, 20, 24, 32, 40, 48, 64, cap}):
        if n > cap or n in seen:
            continue
        seen.add(n)
        r = eta.simulate(make(), n)
        idle_tail = max(0.0, n * (r.finish or 0) / 60.0 - unit_hours)
        curve.append({"boxes": n, "finish_min": round(r.finish, 1) if r.finish is not None else None,
                      "box_hours": round(unit_hours, 2), "idle_hours": round(idle_tail, 2),
                      "cost_spot": round(unit_hours * spot_price, 2) if spot_price else None,
                      "cost_on_demand": round(unit_hours * od_price, 2) if od_price else None})
    target = target_minutes or 150.0
    n, fin = eta.boxes_for(make, target, cap)
    floor = _critical_path(units, tm, itype)
    rec = {"boxes": n, "finish_min": round(fin, 1) if fin is not None else None, "type": itype,
           "on_demand_base": 0, "target_min": target, "shortest_min": round(floor, 1),
           "cost_spot": round(unit_hours * spot_price, 2) if spot_price else None,
           "cost_on_demand": round(unit_hours * od_price, 2) if od_price else None,
           "cost_ingest": round(INGEST_HOURS * (fleet.OD_PRICE.get("c6i.8xlarge") or 1.36), 2),
           "on_demand_cap": int(od_quota_vcpus // vcpu) if od_quota_vcpus else None}
    if spot_price and od_price:
        rec["cost_range"] = [round(unit_hours * spot_price + rec["cost_ingest"], 2),
                             round(unit_hours * od_price + rec["cost_ingest"], 2)]
    return {"units": len(units), "camera_units": sum(1 for u in units if u["kind"] == "camera"),
            "fusion_units": sum(1 for u in units if u["kind"] == "fusion"), "unit_hours": round(unit_hours, 2),
            "planned": bool(game.plan), "curve": curve, "recommendation": rec, "quota_cap": cap,
            "per_unit": {"camera": round(tm.unit("camera", itype, 8730), 1), "fusion": round(tm.unit("fusion", itype, 8730), 1)}}


def _critical_path(units, tm, itype) -> float:
    cam = max((tm.unit("camera", itype, u["frames"]) for u in units if u["kind"] == "camera"), default=0)
    fus = max((tm.unit("fusion", itype, u["frames"]) for u in units if u["kind"] == "fusion"), default=0)
    dat = tm.unit("data", itype)
    return cam + fus + dat


# ── the on-demand top-up (spot first, on-demand when short) ────────────────────────────────────

TOPUP_AFTER_MIN = 10
TOPUP_SHARE = 0.5


def watchdog(s: Session, env: models.Environment, sess) -> dict | None:
    """If spot has given less than half the boxes asked for 10 minutes after the last Start, raise the on-demand
    floor up to the on-demand quota. Records every decision as a fleet event."""
    if not env.auto_topup:
        return None
    last_up = (s.query(models.FleetEvent).filter(models.FleetEvent.environment_id == env.id,
                                                 models.FleetEvent.kind.in_(("up", "scale", "topup")))
               .order_by(models.FleetEvent.id.desc()).first())
    if not last_up or not last_up.desired:
        return None
    age = (models.now() - last_up.at).total_seconds() / 60
    if age < TOPUP_AFTER_MIN or age > 24 * 60:
        return None
    st = fleet.asg_state(env, sess)
    if not st["exists"] or st["desired"] == 0:
        return None
    running = st["running_spot"] + st["running_on_demand"]
    if running >= TOPUP_SHARE * st["desired"]:
        return None
    if last_up.kind == "topup" and age < TOPUP_AFTER_MIN:
        return None
    types = st["types"] or list(env.worker_types)
    vcpu = max(fleet.TYPE_VCPUS.get(t, 4) for t in types[:1])
    try:
        from . import envcheck
        od_cap = int(envcheck.quotas(sess, env.region)["ondemand_vcpus"] // vcpu)
    except Exception:              # noqa: BLE001
        od_cap = 2
    want = min(st["desired"] - st["running_spot"], od_cap)
    if want <= st["on_demand_base"]:
        return None
    fleet.set_on_demand_base(env, sess, want)
    ev = models.FleetEvent(environment_id=env.id, kind="topup", desired=st["desired"], on_demand_base=want,
                           running_spot=st["running_spot"], running_on_demand=st["running_on_demand"], types=types,
                           reason=f"spot gave {running} of {st['desired']} boxes after {age:.0f} min; on-demand floor raised to {want} (quota allows {od_cap})",
                           actor="console (auto top-up)")
    s.add(ev)
    return {"on_demand_base": want}


def utc_in(minutes: float | None) -> str | None:
    if minutes is None:
        return None
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=minutes)).isoformat()


def ceil(x: float) -> int:
    return int(math.ceil(x))
