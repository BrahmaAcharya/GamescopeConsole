"""A match filmed by 2 to 4 phones, processed from one click (capture-8, services/phones.py): what is missing, what the app did not
send, the boxes, the units and the result."""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import cv, models
from ..deps import audit, environment_for, game_by_slug, get_db, require_session
from ..services import capture, edge, phones
from .edge import LaunchIn, _copied, _launch, _run_view, _runs

router = APIRouter(tags=["phones"])


def _game(s: Session, slug: str) -> models.Game:
    g = game_by_slug(s, slug)
    if g.role != "phones":
        raise HTTPException(409, "this game was not made from the phones' uploads")
    return g


def _session(s: Session, g) -> models.CaptureSession:
    row = s.query(models.CaptureSession).filter_by(game_id=g.id).one_or_none()
    if row is None:
        raise HTTPException(409, "this game has no capture session")
    return row


def _doc(store, row, g, rules: dict):
    extras = edge._json(store, phones.extras_key(g.slug)) or {}
    cams = capture.cameras_of(row.doc, row.manifests)
    doc, missing, write = phones.match_doc(g.slug, row.doc, cams, extras, rules)
    minutes = max([(r["duration_s"] or 0) / 60 for c in cams for r in c["recordings"]] or [0])
    return doc, missing, write, extras, minutes


def _units(s: Session, run) -> list[dict]:
    if not run:
        return []
    us = s.query(models.Unit).filter_by(run_id=run.id).order_by(models.Unit.id).all()
    steps: dict[int, list] = {}
    for st in (s.query(models.StepRun).filter(models.StepRun.unit_id.in_([u.id for u in us])).order_by(models.StepRun.id) if us else []):
        steps.setdefault(st.unit_id, []).append(st)
    return [edge.unit_view(s, u, steps.get(u.id, [])) for u in us]


@router.get("/api/games/{slug}/phones")
def get_phones(slug: str, cs=Depends(require_session), s: Session = Depends(get_db)):
    g = _game(s, slug)
    env = environment_for(s, g.environment_id)
    store = cv.hub_store(env, cs.aws(env.region))
    doc, missing, _, extras, minutes = _doc(store, _session(s, g), g, {})
    run = (_runs(s, g, phones.RUN_KIND) or [None])[-1]
    us = _units(s, run)
    n = len(capture.cameras_of(_session(s, g).doc, _session(s, g).manifests))
    return {"copied": _copied(s, g), "missing": missing, "title": doc["title"], "colours": doc["colours"], "fixtures": doc["fixtures"],
            "phones": sorted(doc["phones"]), "cameras": n, "extras": sorted(extras), "process": _run_view(run), "units": us,
            "open_units": phones.open_units(us, n, minutes) if n else 0, "max_boxes": int(env.max_boxes or 48), "types": list(edge.PROCESS_TYPES)}


@router.put("/api/games/{slug}/phones/extras")
def put_extras(slug: str, body: dict, cs=Depends(require_session), s: Session = Depends(get_db)):
    """what the app did not send, in the app's own words (services/phones.py); every key sent replaces the one kept, null takes it away"""
    g = _game(s, slug)
    known = ("teamSheet", "home", "away", "fixtures", "kickoff", "points")
    if bad := [k for k in body if k not in known]:
        raise HTTPException(400, f"not known here: {', '.join(bad)} -- the keys are {', '.join(known)}")
    env = environment_for(s, g.environment_id)
    store = cv.hub_store(env, cs.aws(env.region))
    extras = {**(edge._json(store, phones.extras_key(g.slug)) or {}), **body}
    store.put_bytes(phones.extras_key(g.slug), json.dumps({k: v for k, v in extras.items() if v}, indent=1).encode())
    audit(s, cs, "phones.extras", entity="game", entity_id=g.id, game_id=g.id, details={"keys": sorted(body)})
    return {"missing": _doc(store, _session(s, g), g, {})[1]}


@router.post("/api/games/{slug}/phones/process")
def process(slug: str, body: LaunchIn, cs=Depends(require_session), s: Session = Depends(get_db)):
    """the match's file to the hub, then the boxes: they do the rest -- or more boxes for a match already at work"""
    g = _game(s, slug)
    if not _copied(s, g):
        raise HTTPException(409, "the recordings are not in the hub yet (the Footage tab)")
    env = environment_for(s, g.environment_id)
    store = cv.hub_store(env, cs.aws(env.region))
    row = _session(s, g)
    run = (_runs(s, g, phones.RUN_KIND) or [None])[-1]
    if run is not None and run.state == "done":
        raise HTTPException(409, "this match is processed")
    try:
        rules = edge.rules_doc(body.rules, body.slow_link, body.colour_v3)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    doc, missing, write, _, minutes = _doc(store, row, g, rules)
    if run is None:
        if missing:
            raise HTTPException(409, "not yet: " + "; ".join(missing))
        for k, v in write.items():
            store.put_bytes(k, json.dumps(v).encode())
        store.put_bytes(f"{g.slug}/edge/match.json", json.dumps(doc, indent=1).encode())
    need = phones.open_units(_units(s, run), len(doc["phones"]), minutes)
    r = _launch(s, cs, g, "match", body, need=max(1, need))
    if run is None:
        run = models.Run(game_id=g.id, kind=phones.RUN_KIND, match=g.slug, label="Process: every phone, then the match", state="running",
                         started_at=models.now(), params={**r, "rules": rules}, code_key=(r.get("code") or {}).get("key"), created_by=cs.identity.arn)
        s.add(run)
        if not row.test:
            try:
                capture.write_processing(cs.aws(env.region).client("s3", region_name=env.region), env, row, "running", "Being analysed")
            except Exception as e:     # noqa: BLE001 -- the boxes are up; the phones read it at the next change
                row.error = f"processing.json: {e}"[:2000]
    else:
        old = run.params or {}
        mk = {m: (old.get("markets") or {}).get(m, 0) + r["markets"][m] for m in ("spot", "on-demand")}
        run.params = {**old, "instances": [*old.get("instances", []), *r["instances"]], "markets": mk, "notes": r["notes"],
                      "boxes_placed": [*old.get("boxes_placed", []), *r["boxes_placed"]], "spot": old.get("spot") or r["spot"]}
        run.state, run.ended_at, run.error = "running", None, None
    s.flush()
    audit(s, cs, "phones.process", entity="run", entity_id=run.id, game_id=g.id, details=r)
    return {**_run_view(run), "launched": {k: r.get(k) for k in ("boxes", "asked", "need")}}


@router.get("/api/games/{slug}/phones/files")
def files(slug: str, cs=Depends(require_session), s: Session = Depends(get_db)):
    """the finished files, a 6-hour link each"""
    g = _game(s, slug)
    env = environment_for(s, g.environment_id)
    store = cv.hub_store(env, cs.aws(env.region))
    return {"files": phones.links(store, g.slug, phones.result(store, g.slug))}
