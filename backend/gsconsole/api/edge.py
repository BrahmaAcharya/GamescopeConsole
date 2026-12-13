"""An edge record's own routes (CV-TwoCamera twocam-23; services/edge.py says what an edge record is). Footage, Copy
and Whistles are the existing routes (the source, the copy box, the four marks on proxy.mp4); here: the Kit
(Prepare box, the groups, the labels), Process (the boxes, the units) and the Clips."""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import cv, models
from ..deps import audit, environment_for, fail_audit, game_by_slug, get_db, require_session
from ..services import boxes, edge, journey, runs

router = APIRouter(tags=["edge"])


def _edge_game(s: Session, slug: str) -> models.Game:
    g = game_by_slug(s, slug)
    if not edge.is_edge(g):
        raise HTTPException(409, "this is not an edge record")
    return g


def _runs(s: Session, g, kind: str) -> list[models.Run]:
    return s.query(models.Run).filter_by(game_id=g.id, kind=kind).order_by(models.Run.id).all()


def _copied(s: Session, g) -> bool:
    return any((r.params or {}).get("mode") == "copy" and r.state == "done" for r in _runs(s, g, "ingest")) or \
        any(r.state == "done" for r in _runs(s, g, "capture_copy"))            # the phones' upload (capture-6)


def _run_view(r: models.Run | None) -> dict | None:
    if not r:
        return None
    return {"id": r.id, "kind": r.kind, "state": r.state, "label": r.label, "progress": r.progress or {},
            "instances": (r.params or {}).get("instances", []), "itype": (r.params or {}).get("itype"),
            "spot": (r.params or {}).get("spot"), "markets": (r.params or {}).get("markets"),
            "notes": (r.params or {}).get("notes") or [], "slots": (r.params or {}).get("slots"),
            "rules": (r.params or {}).get("rules"), "relinks": (r.params or {}).get("relinks") or [],
            "started_at": r.started_at.isoformat() if r.started_at else None,
            "ended_at": r.ended_at.isoformat() if r.ended_at else None, "error": r.error}


@router.get("/api/games/{slug}/edge")
def get_edge(slug: str, _=Depends(require_session), s: Session = Depends(get_db)):
    """the Kit and Process tabs' state: the runs, the units and their steps (three statements), the plan's halves"""
    g = _edge_game(s, slug)
    src = runs.source_of(s, g)
    prep = (_runs(s, g, "edge_prep") or [None])[-1]
    proc = (_runs(s, g, "edge_proc") or [None])[-1]
    units = []
    for r in (prep, proc):
        if not r:
            continue
        us = s.query(models.Unit).filter_by(run_id=r.id).order_by(models.Unit.id).all()
        steps: dict[int, list] = {}
        for st in (s.query(models.StepRun).filter(models.StepRun.unit_id.in_([u.id for u in us]))
                   .order_by(models.StepRun.id) if us else []):
            steps.setdefault(st.unit_id, []).append(st)
        for u in us:
            v = edge.unit_view(s, u, steps.get(u.id, []))
            v["run"] = r.kind
            units.append(v)
    plan = g.plan or {}
    marks = {m.mark: {"chapter": m.chapter, "seconds": m.time_s} for m in journey.active_marks(s, g)}
    rec = None
    if src and src.cams:
        cam = next(iter(src.cams.values()))
        rec = {"dir": cam.get("dir"), "files": cam.get("chapters", [])}
    return {"record": rec, "copied": _copied(s, g), "marks": marks,
            "marks_ok": all(k in marks for k in ("ko1", "ht", "ko2", "ft")),
            "prep": _run_view(prep), "process": _run_view(proc),
            "units": [u for u in units if u["run"] == "edge_proc"], "prep_units": [u for u in units if u["run"] == "edge_prep"],
            "time_left_min": edge.time_left([u for u in units if u["run"] == "edge_proc"]),
            "open_units": edge.open_units(plan, {u["uid"]: u["state"] for u in units if u["run"] == "edge_proc"})
            if plan else None,                       # what a new box could take (twocam-43): no more slots are started
            "plan": {"halves": [{"name": h["name"], "window": h["window"], "chunks": len(h["chunks"]), "clip": h["clip"]}
                                for h in plan.get("halves", [])], "kit_stretches": plan.get("kit_stretches")} if plan else None,
            "labels": g.kits if isinstance(g.kits, dict) and "groups" in g.kits else None,
            "types": {"prep": list(edge.PREP_TYPES), "process": list(edge.PROCESS_TYPES)},
            "occ_rules": [{"name": n, "label": t} for n, t in edge.OCC_RULES],
            "link_rules": list(edge.LINK_RULES),
            "roles": list(edge.ROLES), "colour_words": list(edge.COLOUR_WORDS)}


class LaunchIn(BaseModel):
    itype: str | None = None             # one type (older pages); `types` is the list, tried in order
    types: list[str] | None = None
    boxes: int = 1
    spot: bool = False                   # older pages: every box spot; `on_demand` is the floor (twocam-32)
    on_demand: int | None = None
    slots: int = 2                       # units at once on a process box (twocam-32)
    push_code: bool = True
    rules: list[str] | None = None       # the occlusion rules on (twocam-40); None = all of them
    slow_link: bool | None = None        # the number steps once over the half; None = yes
    colour_v3: bool | None = None        # the V3 shirt colour (twocam-49); None = yes


def _launch(s: Session, cs, g, mode: str, body: LaunchIn, need: int | None = None) -> dict:
    env = environment_for(s, g.environment_id)
    sess = cs.aws(env.region)
    allowed = edge.PREP_TYPES if mode == "prep" else edge.PROCESS_TYPES
    types = list(body.types or ([body.itype] if body.itype else allowed))
    bad = [t for t in types if t not in allowed]
    if bad or not types:
        raise HTTPException(400, "the instance types are among " + ", ".join(allowed))
    n = 1 if mode == "prep" else int(body.boxes)
    if not 1 <= n <= int(env.max_boxes or 48):
        raise HTTPException(400, f"1 to {int(env.max_boxes or 48)} boxes")
    floor = body.on_demand if body.on_demand is not None else (0 if body.spot else n)
    slots = 1 if mode == "prep" else max(1, min(int(body.slots), 4))
    try:
        r = edge.launch(env, sess, g.slug, mode, n, types, floor, slots, push=body.push_code, need=need)
    except (ValueError, RuntimeError) as e:
        fail_audit(f"edge.{mode}", cs, e, entity="game", entity_id=g.id, game_id=g.id)
        raise HTTPException(400, boxes.explain(s, sess.client("ec2", region_name=env.region), e)) from e
    markets = {m: sum(1 for b in r["boxes"] if b["market"] == m) for m in ("spot", "on-demand")}
    return {"instances": r["instance_ids"], "boxes_placed": r["boxes"], "notes": r["notes"][-20:], "code": r["code"],
            "types": types, "itype": r["boxes"][0]["type"], "spot": markets["spot"] > 0, "markets": markets,
            "on_demand_floor": floor, "slots": slots, "boxes": len(r["boxes"]), "asked": n, "need": need}


@router.post("/api/games/{slug}/edge/prepare")
def prepare(slug: str, body: LaunchIn, cs=Depends(require_session), s: Session = Depends(get_db)):
    """the job (the record's keys, the whistles, the clips' names) to the hub, then one PREPARE box"""
    g = _edge_game(s, slug)
    if any(r.state in ("planned", "running") for r in _runs(s, g, "edge_prep")):
        raise HTTPException(409, "a prepare box is already at work")
    if _runs(s, g, "edge_proc"):
        raise HTTPException(409, "the process has begun on this plan: a new plan would not match its chunks")
    if not _copied(s, g):
        raise HTTPException(409, "copy the record to S3 first (the Copy tab)")
    src = runs.source_of(s, g)
    try:
        job = edge.job_for(g, src, journey.active_marks(s, g))
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    env = environment_for(s, g.environment_id)
    store = cv.hub_store(env, cs.aws(env.region))
    store.put_bytes(f"{g.slug}/edge/job.json", json.dumps(job, indent=1).encode())
    r = _launch(s, cs, g, "prep", body)
    run = models.Run(game_id=g.id, kind="edge_prep", match=g.slug, label="Prepare: the plan and the kit groups",
                     state="running", started_at=models.now(), params={"job": job, **r},
                     code_key=(r.get("code") or {}).get("key"), created_by=cs.identity.arn)
    s.add(run)
    s.flush()
    audit(s, cs, "edge.prepare", entity="run", entity_id=run.id, game_id=g.id, details={"job": job, **r})
    return _run_view(run)


@router.get("/api/games/{slug}/edge/kit")
def get_kit(slug: str, cs=Depends(require_session), s: Session = Depends(get_db)):
    g = _edge_game(s, slug)
    env = environment_for(s, g.environment_id)
    gs = edge.groups(cv.hub_store(env, cs.aws(env.region)), g.slug)
    return {"groups": gs, "labels": g.kits if isinstance(g.kits, dict) and "groups" in g.kits else None}


@router.get("/api/games/{slug}/edge/kit/sheet")
def kit_sheet(slug: str, cs=Depends(require_session), s: Session = Depends(get_db)):
    g = _edge_game(s, slug)
    env = environment_for(s, g.environment_id)
    b = cv.hub_store(env, cs.aws(env.region)).get_bytes(f"{g.slug}/edge/kit/sheet.jpg")
    if not b:
        raise HTTPException(404, "no sheet yet: the prepare box makes it")
    return Response(b, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=300"})


class KitIn(BaseModel):
    groups: dict[str, str]                 # group -> class ("" = leave the group out: a mixed one)
    roles: dict[str, str]                  # class -> A | B | keeper | official | other


@router.put("/api/games/{slug}/edge/kit")
def put_kit(slug: str, body: KitIn, cs=Depends(require_session), s: Session = Depends(get_db)):
    g = _edge_game(s, slug)
    env = environment_for(s, g.environment_id)
    store = cv.hub_store(env, cs.aws(env.region))
    try:
        labels = edge.check_labels(body.model_dump(), [x["group"] for x in edge.groups(store, g.slug)])
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    if any(r.state == "done" for r in _runs(s, g, "edge_proc")) or \
            any(u.state == "done" for r in _runs(s, g, "edge_proc") for u in s.query(models.Unit).filter_by(run_id=r.id, kind="kit")):
        raise HTTPException(409, "the kit table is made already: the labels can no longer change this match")
    store.put_bytes(f"{g.slug}/edge/kit_labels.json", json.dumps(labels, indent=1).encode())
    g.kits = labels
    audit(s, cs, "edge.kit", entity="game", entity_id=g.id, game_id=g.id, details=labels)
    return {"labels": labels}


class RelinkIn(LaunchIn):
    halves: list[str] | None = None      # the halves to link again; None = every half


@router.post("/api/games/{slug}/edge/relink")
def relink(slug: str, body: RelinkIn, cs=Depends(require_session), s: Session = Depends(get_db)):
    """LINK A PROCESSED MATCH AGAIN (CV-TwoCamera twocam-51): the halves' link units run again on the chunks as they
    are, with the rules chosen here -- a new round, <m>/edge/relink-r<N>.json; its clips are <clip>_r<N> and every
    earlier round's are kept. Only the number steps' rules (LINK_RULES) change anything in a link."""
    g = _edge_game(s, slug)
    run = (_runs(s, g, "edge_proc") or [None])[-1]
    if run is None:
        raise HTTPException(409, "process the match first: a re-link runs the links again on its chunks")
    plan = g.plan or {}
    names = [h["name"] for h in plan.get("halves", [])]
    bad = [h for h in (body.halves or []) if h not in names]
    halves = names if body.halves is None else [h for h in names if h in body.halves]
    if bad or not halves:
        raise HTTPException(400, "the halves are among " + ", ".join(names))
    env = environment_for(s, g.environment_id)
    store = cv.hub_store(env, cs.aws(env.region))
    missing = [f"{h['name']}/{c['name']}" for h in plan["halves"] if h["name"] in halves for c in h["chunks"]
               if not store.exists(f"{g.slug}/units/edge/{h['name']}/{c['name']}/done.json")]
    if missing:
        raise HTTPException(409, "a re-link needs every chunk of the half done; not done: " + ", ".join(missing))
    rounds = edge.relink_rounds(store, g.slug)
    if rounds:
        last = rounds[-1]
        busy = [u.uid for u in s.query(models.Unit).filter_by(run_id=run.id)
                if u.kind == "link" and u.uid.split("/", 1)[-1] in (last.get("halves") or []) and u.state == "running"]
        if busy:
            raise HTTPException(409, f"re-link round {last['round']} is still at work: {', '.join(busy)}")
    try:
        rules = edge.rules_doc(body.rules, body.slow_link)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    n = (rounds[-1]["round"] if rounds else 1) + 1
    doc = {"round": n, "halves": halves, "rules": {"occlusion": rules["occlusion"], "slow_link": rules["slow_link"]},
           "at": models.now().isoformat(timespec="seconds")}
    store.put_bytes(f"{g.slug}/edge/relink-r{n}.json", json.dumps(doc, indent=1).encode())
    r = _launch(s, cs, g, "process", body, need=len(halves))
    old = run.params or {}
    mk = {m: (old.get("markets") or {}).get(m, 0) + r["markets"][m] for m in ("spot", "on-demand")}
    run.params = {**old, "instances": [*old.get("instances", []), *r["instances"]], "markets": mk,
                  "boxes_placed": [*old.get("boxes_placed", []), *r["boxes_placed"]], "notes": r["notes"],
                  "spot": old.get("spot") or r["spot"], "relinks": [*(old.get("relinks") or []), doc]}
    run.state, run.ended_at, run.error = "running", None, None
    s.flush()
    audit(s, cs, "edge.relink", entity="run", entity_id=run.id, game_id=g.id, details={**r, "relink": doc})
    return {**_run_view(run), "relink": doc, "launched": {k: r.get(k) for k in ("boxes", "asked", "need")}}


@router.post("/api/games/{slug}/edge/process")
def process(slug: str, body: LaunchIn, cs=Depends(require_session), s: Session = Depends(get_db)):
    """N boxes for the kit table, the chunks and the links -- or more boxes for the process already at work"""
    g = _edge_game(s, slug)
    if not any(r.state == "done" for r in _runs(s, g, "edge_prep")):
        raise HTTPException(409, "prepare first (the Kit tab): the plan and the kit groups")
    if not (isinstance(g.kits, dict) and "groups" in g.kits):
        raise HTTPException(409, "label the kit groups first (the Kit tab)")
    live = next((r for r in _runs(s, g, "edge_proc") if r.state in ("planned", "running", "failed")), None)
    # no more slots than units a new box could take (twocam-43): the live run's units as last seen, else all waiting
    states = {u.uid: u.state for u in s.query(models.Unit).filter_by(run_id=live.id)} if live is not None else {}
    need = edge.open_units(g.plan, states) if g.plan else None
    if need == 0:
        raise HTTPException(409, "nothing for a new box to take: every unit is done or at work on a box (a half's link "
                                 "starts on the box that ends its last chunk)")
    rules = None
    if live is None:            # the match's rules, once, before its first boxes (twocam-40); more boxes keep them
        try:
            rules = edge.rules_doc(body.rules, body.slow_link, body.colour_v3)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        env = environment_for(s, g.environment_id)
        cv.hub_store(env, cs.aws(env.region)).put_bytes(f"{g.slug}/edge/rules.json", json.dumps(rules, indent=1).encode())
    if live is not None and live.state == "failed":
        live.state = "running"                  # more boxes for a process whose boxes all left: it carries on
    r = _launch(s, cs, g, "process", body, need=need)
    if rules is not None:
        r["rules"] = rules
    if live:
        old = live.params or {}
        mk = {m: (old.get("markets") or {}).get(m, 0) + r["markets"][m] for m in ("spot", "on-demand")}
        live.params = {**old, "instances": [*old.get("instances", []), *r["instances"]], "markets": mk,
                       "boxes_placed": [*old.get("boxes_placed", []), *r["boxes_placed"]],
                       "notes": r["notes"], "spot": old.get("spot") or r["spot"]}
        live.error = None
        run = live
    else:
        run = models.Run(game_id=g.id, kind="edge_proc", match=g.slug, label="Process: the chunks and the halves",
                         state="running", started_at=models.now(), params=r, code_key=(r.get("code") or {}).get("key"),
                         created_by=cs.identity.arn)
        s.add(run)
    s.flush()
    audit(s, cs, "edge.process", entity="run", entity_id=run.id, game_id=g.id, details=r)
    return {**_run_view(run), "launched": {k: r.get(k) for k in ("boxes", "asked", "need")}}


@router.get("/api/games/{slug}/edge/clips")
def clips(slug: str, dest: str = r"D:\Gamescope\EdgeClips", cs=Depends(require_session), s: Session = Depends(get_db)):
    """each half's viewer clip: 6-hour links, the PowerShell lines that fetch them, and how to open them"""
    g = _edge_game(s, slug)
    env = environment_for(s, g.environment_id)
    cl = edge.clip_links(cv.hub_store(env, cs.aws(env.region)), g.slug, g.plan)
    return {"clips": [{k: v for k, v in c.items() if k != "files"} | {"files": [f["name"] for f in c["files"]]} for c in cl],
            "script": edge.download_script(cl, dest) if any(c["ready"] for c in cl) else "",
            "open": f"<CV-TwoCamera python> viewer/serve.py --clips \"{dest}\"   then  http://127.0.0.1:8790/?clip=<clip>"}


@router.get("/api/games/{slug}/edge/tool-files")
def tool_files(slug: str, record_dest: str = "", store_dest: str = "", clips_dest: str = r"D:\Gamescope\EdgeClips",
               cs=Depends(require_session), s: Session = Depends(get_db)):
    """what the occlusion tool's recording of each half is built from (the record, edge/, every chunk's out.tar):
    6-hour links, sizes, and the PowerShell lines that fetch them; asked on a click (it lists the hub three times)"""
    g = _edge_game(s, slug)
    env = environment_for(s, g.environment_id)
    store = cv.hub_store(env, cs.aws(env.region))
    tf = edge.tool_files(store, g.slug, g.plan)
    rec = record_dest.strip() or rf"D:\Gamescope\MobileRecordings\{g.slug}_record"
    st = store_dest.strip() or rf"D:\Gamescope\EdgeClips\{g.slug}_store"
    folder = f"{rec}\\{tf['record_dir']}" if tf["record_dir"] else None
    return {"groups": [{k: v for k, v in grp.items() if k != "files"} |
                       {"count": len(grp["files"]), "bytes": sum(f["size"] or 0 for f in grp["files"]),
                        "files": [f["local"] for f in grp["files"]]} for grp in tf["groups"]],
            "record_dest": rec, "store_dest": st, "record_folder": folder,
            "script": edge.tool_script(store, tf, rec, st) if any(grp["files"] for grp in tf["groups"]) else "",
            # the viewer with the record: a read's picture opens the phone's 4K tile; the ball (twocam-53, rd-3)
            "viewer": (f"<CV-TwoCamera python> viewer/serve.py --clips \"{clips_dest}\" --record \"{folder}\""
                       if folder else None)}
