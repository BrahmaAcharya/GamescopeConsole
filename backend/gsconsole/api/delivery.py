"""Ship: the half's 720p videos + dataset to the club's app, one fixture per half, with receipts."""
from __future__ import annotations

import json
import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import cv, models
from ..deps import audit, environment_for, fail_audit, game_by_slug, get_db, require_session
from ..services import boxes, fleet

router = APIRouter(tags=["delivery"])
UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def hub_view(store, match: str) -> dict:
    """What the hub holds for delivery: proved proxies, zips, receipts."""
    keys = store.list(f"{match}/delivery/")
    proxies, zips, receipts = {}, {}, {}
    for k in keys:
        name = k.rsplit("/", 1)[-1]
        if "/proxies/" in k and name.endswith(".mp4"):
            proxies.setdefault(name, {})["key"] = k
            proxies[name]["size"] = store.size(k)
        elif "/proxies/" in k and name.endswith(".proof.json"):
            proxies.setdefault(name[:-len(".proof.json")], {})["proved"] = True
        elif "/zips/" in k and name.endswith(".zip"):
            m = re.match(rf"{re.escape(match)}_(h\d+)_data_v(\d+)\.zip$", name)
            if m:
                zips.setdefault(m.group(1), []).append({"key": k, "name": name, "version": int(m.group(2)), "size": store.size(k)})
        elif name.startswith("receipts_") and name.endswith(".json"):
            receipts[name[len("receipts_"):-5]] = json.loads(store.get_bytes(k) or b"{}")
    for v in zips.values():
        v.sort(key=lambda z: z["version"])
    return {"proxies": proxies, "zips": zips, "receipts": receipts}


def sync_receipts(s: Session, g: models.Game, hub: dict):
    """Mirror each fixture's receipts into the delivery rows."""
    for d in s.query(models.Delivery).filter_by(game_id=g.id):
        rec = (hub["receipts"].get(d.fixture_id or "") or {}).get("done", {})
        want_videos = [n for n in hub["proxies"] if n.endswith(f"_{d.half}.mp4")]
        zips = hub["zips"].get(d.half, [])
        want_zip = zips[-1]["name"] if zips else None
        have = {i.name: i for i in s.query(models.DeliveryItem).filter_by(delivery_id=d.id)}
        for name in want_videos + ([want_zip] if want_zip else []):
            kind = "zip" if name.endswith(".zip") else "video"
            it = have.get(name) or models.DeliveryItem(delivery_id=d.id, kind=kind, name=name)
            if name not in have:
                s.add(it)
                have[name] = it
            r = rec.get(f"{kind}:{name}")
            if r:
                it.state, it.receipt, it.at = "confirmed", r, models.now()
            elif d.state in ("failed", "partial", "done") and it.state == "pending":
                it.state = "unconfirmed" if d.state != "done" else it.state
        items = list(have.values())
        if items and all(i.state == "confirmed" for i in items) and d.state != "done":
            d.state = "done"


@router.get("/api/games/{slug}/delivery")
def get_delivery(slug: str, cs=Depends(require_session), s: Session = Depends(get_db)):
    g = game_by_slug(s, slug)
    env = environment_for(s, g.environment_id)
    store = cv.hub_store(env, cs.aws(env.region))
    hub = hub_view(store, g.slug)
    sync_receipts(s, g, hub)
    rows = []
    for d in s.query(models.Delivery).filter_by(game_id=g.id).order_by(models.Delivery.id.desc()):
        rows.append({**models.as_dict(d), "items": [models.as_dict(i) for i in s.query(models.DeliveryItem).filter_by(delivery_id=d.id)]})
    halves = sorted({str(w["half"])[:2] for w in (g.plan or {}).get("windows", [])}) or sorted(hub["zips"])
    runs = [models.as_dict(r) for r in s.query(models.Run).filter_by(game_id=g.id, kind="deliver").order_by(models.Run.id.desc())]
    return {"halves": halves, "hub": hub, "deliveries": rows, "runs": runs,
            "app_ui": env.app_ui_base, "club": env.app_club_id}


class FixturesIn(BaseModel):
    password: str


@router.post("/api/games/{slug}/delivery/fixtures")
def pending_fixtures(slug: str, body: FixturesIn, cs=Depends(require_session), s: Session = Depends(get_db)):
    """The club's fixtures waiting for videos (the app password is used for this one call and not kept)."""
    g = game_by_slug(s, slug)
    env = environment_for(s, g.environment_id)
    fu = cv.mod("fixture_upload")
    email = env.app_login_email or fu.LOGIN_EMAIL
    club = env.app_club_id or fu.PARENT_CLUB_ID
    try:
        client = fu.GamescopeClient(email, body.password, api_base=env.app_api_base or fu.API_BASE)
        client.login()
        fx = client.pending_fixtures(club)
    except Exception as e:         # noqa: BLE001
        fail_audit("delivery.fixtures", cs, e, entity="game", entity_id=g.id, game_id=g.id)
        raise HTTPException(400, f"the app refused: {e}") from e
    audit(s, cs, "delivery.fixtures", entity="game", entity_id=g.id, game_id=g.id, details={"count": len(fx)})
    return {"fixtures": fx}


class UploadIn(BaseModel):
    half: str
    fixture_id: str
    fixture_title: str | None = None
    itype: str = "m6i.large"
    push_code: bool = True


@router.post("/api/games/{slug}/delivery/upload")
def upload(slug: str, body: UploadIn, cs=Depends(require_session), s: Session = Depends(get_db)):
    g = game_by_slug(s, slug)
    env = environment_for(s, g.environment_id)
    if g.role == "sample":
        raise HTTPException(409, "a sample never ships -- it is the check before the full game")
    if not UUID.match(body.fixture_id.strip()):
        raise HTTPException(400, "the fixture id is the match uuid from the app's fixture page (Copy ID)")
    if not re.fullmatch(r"h\d+", body.half):
        raise HTTPException(400, "half is h1 or h2")
    if g.role == "clip" and body.half != "h1":
        raise HTTPException(400, "a clip ships as one dataset (h1) on its own fixture, as a full game")
    fid = body.fixture_id.strip().lower()
    other = s.query(models.Delivery).filter(models.Delivery.fixture_id == fid,
                                            ~((models.Delivery.game_id == g.id) & (models.Delivery.half == body.half))).first()
    if other:
        held = s.get(models.Game, other.game_id)
        raise HTTPException(409, f"that fixture already holds {held.slug if held else '?'} {other.half}: "
                                 "the app keeps one dataset per fixture")
    sess = cs.aws(env.region)
    store = cv.hub_store(env, sess)
    hub = hub_view(store, g.slug)
    if not hub["zips"].get(body.half):
        raise HTTPException(409, f"no {body.half} dataset in the hub yet -- the fleet builds it when the half's last window is fused")
    from ..services import events
    try:                           # the survival check: the newest zip carries every live event verdict of the half
        events.ship_check(s, g, store, body.half)
    except events.EventsError as e:
        fail_audit("delivery.upload", cs, e, entity="game", entity_id=g.id, game_id=g.id)
        raise HTTPException(409, str(e)) from e
    try:
        r = fleet.launch_deliver(env, sess, g.slug, mode="upload", fixture=fid, halves=body.half, itype=body.itype,
                                 push=body.push_code)
    except (RuntimeError, ValueError) as e:
        fail_audit("delivery.upload", cs, e, entity="game", entity_id=g.id, game_id=g.id)
        raise HTTPException(400, boxes.explain(s, sess.client("ec2", region_name=env.region), e)) from e
    zipv = hub["zips"][body.half][-1]
    run = models.Run(game_id=g.id, kind="deliver", match=g.slug, label=f"Upload {body.half}", state="running",
                     instance_id=r["instance_id"], started_at=models.now(),
                     params={"half": body.half, "fixture": fid, "zip": zipv["name"]}, code_key=(r.get("code") or {}).get("key"),
                     created_by=cs.identity.arn)
    s.add(run)
    s.flush()
    d = models.Delivery(game_id=g.id, half=body.half, fixture_id=fid, fixture_title=body.fixture_title,
                        dataset_key=zipv["key"], dataset_version=zipv["version"], state="uploading", run_id=run.id,
                        created_by=cs.identity.arn)
    s.add(d)
    s.flush()
    audit(s, cs, "delivery.upload", entity="delivery", entity_id=d.id, game_id=g.id,
          details={"half": body.half, "fixture": fid, "zip": zipv["name"], "instance": r["instance_id"]})
    return {"delivery": models.as_dict(d), "run": models.as_dict(run)}


class LoginIn(BaseModel):
    password: str


@router.put("/api/environments/{env_id}/app-login")
def store_app_login(env_id: int, body: LoginIn, cs=Depends(require_session), s: Session = Depends(get_db)):
    """Write the app password where the delivery box reads it (SSM SecureString today). Write-only: never read back."""
    env = s.get(models.Environment, env_id)
    if not env:
        raise HTTPException(404, "no such environment")
    if len(body.password) < 6:
        raise HTTPException(400, "that does not look like a password")
    ssm = cs.aws(env.region).client("ssm", region_name=env.region)
    ssm.put_parameter(Name="/gamescope/app-login", Value=body.password, Type="SecureString", Overwrite=True)
    env.app_login_secret = "ssm:/gamescope/app-login"
    audit(s, cs, "environment.app_login", entity="environment", entity_id=env.id, details={"where": env.app_login_secret})
    return {"ok": True, "where": env.app_login_secret}
