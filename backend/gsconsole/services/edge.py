"""THE EDGE RECORD (CV-TwoCamera twocam-23): a one-camera game whose boxes, track ids and crops were made on the phone
(or an NVR) while it recorded. Its GPU work runs on CV-TwoCamera's own worker (cloud/edge_worker.py there) -- not the
CV fleet's queues: boxes launched here take their units by claim files in the hub and write the CV fleet's status.json
+ log.txt, which this module reads into Unit / StepRun rows like any other unit.

The journey (role "edge"): Footage (the Drive folder that holds the phone's record folder: one file starting with
"mosaic", proxy.mp4, coords.jsonl, + meta.json / run_summary.json) -> Copy (the copy box, unchanged: the record
folder is the one "camera") -> Whistles (the four marks on proxy.mp4) -> Kit (a PREPARE box: the plan from the
whistles, the k-means groups of a stretch of each half and their sheet; the operator gives each group a role) ->
Process (N GPU boxes: the kit table, the chunks, each half's link and viewer clip) -> Clips (downloaded).

The hub's keys, per match <m> (the worker's docstring is the reference):
  <m>/edge/job.json            written here at Prepare: the record's keys, the whistles in proxy seconds, clip names
  <m>/edge/plan.json           written by the prepare unit: the halves, their chunks, the kit stretches
  <m>/edge/kit/groups.csv, sheet.jpg   the prepare unit's k-means groups
  <m>/edge/kit_labels.json     written here from the Kit tab: {"groups": {g: class}, "roles": {class: role}}
  <m>/units/<uid>/status.json, log.txt, done.json, failed/   prep | kit | edge/<half>/<chunk> | link/<half>
  <m>/edge/clips/<clip>/<file>  each half's viewer clip
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import subprocess
import tarfile
from pathlib import Path

from sqlalchemy.orm import Session

from .. import config, models
from . import fleet, steplog

STAGES = [("source", "Footage"), ("copy", "Copy"), ("marks", "Whistles"), ("kit", "Kit"), ("process", "Process"),
          ("clips", "Clips")]
NEEDED = ("proxy.mp4", "coords.jsonl")          # + the one file starting with "mosaic"
OPTIONAL = ("meta.json", "run_summary.json")
ROLES = ("A", "B", "keeper", "official", "other")
COLOUR_WORDS = ("blue", "navy", "red", "orange", "yellow", "white", "dark", "green", "pink", "sky", "keeper", "black",
                "grey", "purple", "maroon", "other")
PREP_TYPES = ("g5.xlarge", "g6.xlarge", "g4dn.xlarge", "g5.2xlarge")
PROCESS_TYPES = ("g5.2xlarge", "g6.2xlarge", "g5.xlarge", "g6.xlarge", "g4dn.2xlarge", "g4dn.xlarge")
# no capacity of that type there, now: try the next type or zone (CV-TwoCamera twocam-32)
NO_ROOM = ("InsufficientInstanceCapacity", "InsufficientCapacity", "SpotMaxPriceTooLow", "MaxSpotInstanceCountExceeded",
           "Unsupported", "UnfulfillableCapacity", "InstanceLimitExceeded", "VcpuLimitExceeded",
           "InsufficientFreeAddressesInSubnet")
# THE OCCLUSION RULES a process run can turn on (CV-TwoCamera occlusion/rules.py, twocam-40: off by default in the
# chain, a switch each). The Process page writes them with the slow link to <m>/edge/rules.json at the run's first
# launch; the worker sets them on every chunk and on the link, and checks the names against the chain's own list.
OCC_RULES = (
    ("no_read_on_official", "An official carries no number"),
    ("hand_back_on_return", "The hand-over ends when the lost box comes back"),
    ("hand_back_colour_guard", "The colour guard on the hand-back"),
    ("unread_to_stronger_join", "An unread piece goes with the stronger join"),
    ("hand_back_after_blink", "The hand-back also when the box that stayed blinks"),           # occ-63 (twocam-48)
    ("no_bridge_across_two_numbers", "A hole read as two numbers is not bridged"),
    ("hand_over_on_path", "The closer one keeps the box when the box that stayed moves onto his path"),   # occ-75
    ("law1_on_the_clash", "Law 1 judged on the clash: one spot, kit, read in its era, weighed, read next"),  # occ-99
    ("last_step_fill", "Last-step fill: a numbered player lost mid-picture lends his number to the box that carries on; "
                       "a clash there carries on, no new one"),                                     # occ-118 (twocam-52)
    ("few_frame_reads", "Few-frame reads: a player with no number takes a number read even once, when no one of his "
                        "kit carries it while he is there; else his next best"),                    # rd-2 (twocam-52)
)
V3_LIGHTNESS = 0.5          # the V3 shirt colour (CV-TwoCamera twocam-49): the kit table's lightness_weight
# the rules of the steps a link runs (Jersey numbers, One jersey, one player, the Last-step fill, the Few-frame reads:
# CV-TwoCamera occlusion/steps l04 .. l07) -- the only rules a RE-LINK changes (twocam-51, -52); the others act inside
# the chunks
LINK_RULES = ("no_read_on_official", "unread_to_stronger_join", "law1_on_the_clash", "last_step_fill", "few_frame_reads")


def relink_rounds(store, m: str) -> list[dict]:
    """every re-link round written for the match (CV-TwoCamera twocam-51): <m>/edge/relink-r<N>.json, by N"""
    out = []
    for k in store.list(f"{m}/edge/relink-r"):
        mm = re.search(r"relink-r(\d+)\.json$", k)
        if mm:
            out.append({**(_json(store, k) or {}), "round": int(mm.group(1))})
    return sorted(out, key=lambda d: d["round"])


def unit_round(rounds: list[dict], uid: str) -> int:
    """the round a unit is in: a link of a half the latest re-link names is in that round, every other unit 1"""
    last = rounds[-1] if rounds else None
    if last and uid.startswith("link/") and uid.split("/", 1)[1] in (last.get("halves") or []):
        return int(last["round"])
    return 1


def rules_doc(names: list[str] | None, slow_link: bool | None, colour_v3: bool | None = None) -> dict:
    """the match's rules.json: every rule, the slow link and the V3 shirt colour unless the page says otherwise"""
    known = [n for n, _ in OCC_RULES]
    on = known if names is None else list(names)
    bad = [x for x in on if x not in known]
    if bad:
        raise ValueError("no such occlusion rule: " + ", ".join(bad))
    v3 = True if colour_v3 is None else bool(colour_v3)
    return {"occlusion": [n for n in known if n in on], "slow_link": True if slow_link is None else bool(slow_link),
            "lightness_weight": V3_LIGHTNESS if v3 else 1.0}


STEPS = {          # code -> (name, gpu?)
    "e0": ("Fetch the record", False), "ec": ("Cut the chunk", False), "e1": ("Box table", False),
    "e2": ("Shirt colour", False), "e4": ("Id table", False), "e5": ("Crops", False),
    "e6": ("Back views + shirt reads", True), "e7": ("Ids (the occlusion chain)", False),
    "ev": ("The video piece (beside the chain)", False), "eu": ("Upload the chunk", False),
    "p1": ("The plan from the whistles", False), "pc1": ("Cut the kit stretch of the first half", False),
    "pc2": ("Cut the kit stretch of the second half", False), "pk": ("Kit groups and their sheet", False),
    "pu": ("Upload the plan and the groups", False), "k0": ("Fetch the kit stretches", False),
    "k1": ("Fit the kit table", False), "ku": ("Upload the kit table", False), "l0": ("Fetch the chunks", False),
    "l1": ("Link the chunks", False), "ls": ("Save the ids and the numbers", False),   # twocam-68
    "l2": ("The viewer clip (all of it)", False), "lu": ("Upload the clip", False),
    # a match of several phones (twocam-79)
    "p0": ("The halves found from the running", False), "pn": ("The kits named from the app's colours", False),
    "c0": ("Fetch the phone's overview", False), "c1": ("How the phone moved", False), "cu": ("Upload it", False),
    "m0": ("Fetch every phone's halves", False), "place": ("The cameras placed on the pitch", False),
    "join_h1": ("The phones joined, first half", False), "join_h2": ("The phones joined, second half", False),
    "ball_h1": ("The ball, first half", False), "ball_h2": ("The ball, second half", False),
    "hidden_h1": ("The names checked, first half", False), "hidden_h2": ("The names checked, second half", False),
    "videos": ("The videos of every phone", False), "app_files": ("Events, stats and the app's files", False),
    "gate": ("The checks before it may go", False), "mu": ("Upload the app's files", False),
    "lv": ("A chunk's missing video piece, cut here", False),     # beside l1 (CV-TwoCamera twocam-37)
    # the viewer clip's parts (CV-TwoCamera twocam-29: runs/run_world.sh and the packer print them)
    "w1": ("Clip: the drawn world", False), "w2": ("Clip: the numbers on it", False),
    "w3": ("Clip: tables and the player card's crops", False), "w4": ("Clip: the video (H.264)", False),
    "w5": ("Clip: the frame check", False)}
AT = re.compile(r"\] STEP (\S+) at (.+)$")       # "... STEP w4 at 45 % (37,000 of 82,792 frames, ...)" (twocam-29)


def notes_of(log_tail: str | None) -> dict:
    """{step code: its latest progress note} from a unit's log tail"""
    out = {}
    for line in (log_tail or "").splitlines():
        m = AT.search(line)
        if m:
            out[m.group(1)] = m.group(2)[:120]
    return out
PRESIGN_S = 6 * 3600
STALE_S = 600                   # the worker's: a claim whose heartbeat is older than this is free


def is_edge(g) -> bool:
    return getattr(g, "role", None) == "edge"


# ── the record in a Drive folder ────────────────────────────────────────────────────────────────

def record_of(names: list[str]) -> tuple[str | None, list[str]]:
    """(the mosaic file, what is missing) of a record folder's file names"""
    mos = [n for n in names if n.lower().startswith("mosaic")]
    miss = [n for n in NEEDED if n not in names]
    if len(mos) != 1:
        miss.insert(0, "one file starting with 'mosaic'" + (f" (there are {len(mos)})" if mos else ""))
    return (mos[0] if len(mos) == 1 else None), miss


def inventory(listing) -> dict:
    """{cams: {camera_01: {dir, chapters, files}}, other} from `listing(parent_id) -> [{id, name, mimeType, size}]`
    of the folder that HOLDS the record folder (the copy box copies <dir>/<file>, so the record folder is a 'camera')"""
    from .sources import FOLDER
    items = listing(None)
    loose = [f["name"] for f in items if f["mimeType"] != FOLDER]
    if record_of(loose)[0]:
        raise ValueError("this is the record folder itself: paste the folder that holds it")
    found = []
    for f in sorted((x for x in items if x["mimeType"] == FOLDER), key=lambda x: x["name"]):
        files = [x for x in listing(f["id"]) if x["mimeType"] != FOLDER]
        mosaic, miss = record_of([x["name"] for x in files])
        if mosaic or any(x["name"].lower().startswith("mosaic") for x in files):
            found.append((f, files, mosaic, miss))
    if not found:
        raise ValueError("no record folder here (a folder with a file starting with 'mosaic', proxy.mp4 and coords.jsonl)")
    if len(found) > 1:
        raise ValueError("several record folders here (" + ", ".join(f["name"] for f, *_ in found) +
                         "): one game is one record -- paste a folder that holds only this one")
    f, files, mosaic, miss = found[0]
    if miss:
        raise ValueError(f"the record folder {f['name']} lacks " + ", ".join(miss))
    keep = [mosaic, *NEEDED, *[n for n in OPTIONAL if any(x["name"] == n for x in files)]]
    by = {x["name"]: x for x in files}
    return {"cams": {"camera_01": {"dir": f["name"], "chapters": keep,
                                   "files": [{"name": n, "id": by[n]["id"], "size": int(by[n].get("size") or 0)}
                                             for n in keep]}},
            "other": loose[:20], "record": {"dir": f["name"], "mosaic": mosaic}}


def record_keys(src) -> dict:
    """the record's hub keys relative to the match (the copy lands in source/<dir>/<file>)"""
    cam = next(iter((src.cams or {}).values()), None)
    if not cam:
        raise ValueError("no record folder in the footage source")
    mosaic, miss = record_of(cam.get("chapters", []))
    if miss:
        raise ValueError("the record folder lacks " + ", ".join(miss))
    d = cam.get("dir", "camera_01")
    return {"mosaic": f"source/{d}/{mosaic}", "coords": f"source/{d}/coords.jsonl", "proxy": f"source/{d}/proxy.mp4"}


# ── the job, the code, the boxes ────────────────────────────────────────────────────────────────

def job_for(game, src, marks: list, chunk_frames: int = 9000) -> dict:
    """what the prepare box is asked: the record's keys, the four whistles in proxy seconds, the clips' names"""
    by = {m.mark: m for m in marks if not m.superseded}
    miss = [k for k in ("ko1", "ht", "ko2", "ft") if k not in by]
    if miss:
        raise ValueError("set the four whistles first (missing " + ", ".join(miss) + ")")
    wrong = sorted({m.chapter for m in by.values()} - {"proxy.mp4"})
    if wrong:
        raise ValueError("the whistles are read on proxy.mp4 (not " + ", ".join(wrong) + ")")
    secs = {k: float(by[k].time_s) for k in ("ko1", "ht", "ko2", "ft")}
    if not secs["ko1"] < secs["ht"] <= secs["ko2"] < secs["ft"]:
        raise ValueError("the whistles are not in order: kick-off < half-time <= second kick-off < full time")
    return {"record": record_keys(src), "marks_s": secs, "chunk_frames": int(chunk_frames), "margin": 900,
            "kit_frames": 9000, "kit_groups": 6,
            "clips": {"h1": f"{game.slug}_h1", "h2": f"{game.slug}_h2"}}


def twocam_tar(repo: Path) -> tuple[bytes, str, int]:
    """CV-TwoCamera's tracked files + uncommitted changes (its cloud/code_tar.py, here) -> (tar, key, files)"""
    files = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=repo,
                           capture_output=True, text=True, check=True).stdout.splitlines()
    files = [f for f in files if (repo / f).is_file()]
    head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=repo, capture_output=True, text=True,
                          check=True).stdout.strip()
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        for f in sorted(files):
            t.add(repo / f, arcname=f)
    data = buf.getvalue()
    return data, f"code/twocam-{head}-{hashlib.md5(data).hexdigest()[:8]}.tar", len(files)


def push_code(env, sess) -> dict:
    repo = config.twocam_repo()
    if repo is None:
        raise RuntimeError("no CV-TwoCamera checkout to push (CONSOLE_TWOCAM_REPO, or the /twocam mount)")
    data, key, n = twocam_tar(repo)
    s3 = sess.client("s3", region_name=env.region)
    try:
        s3.head_object(Bucket=env.bucket, Key=key)
        uploaded = False
    except Exception:              # noqa: BLE001
        s3.put_object(Bucket=env.bucket, Key=key, Body=data)
        uploaded = True
    s3.put_object(Bucket=env.bucket, Key="code/TWOCAM_CURRENT", Body=key.encode())
    return {"key": key, "files": n, "mb": round(len(data) / 2 ** 20, 1), "uploaded": uploaded}


def user_data(env, match: str, mode: str, slots: int = 1) -> str:
    repo = config.twocam_repo()
    if repo is None:
        raise RuntimeError("no CV-TwoCamera checkout: its cloud/boot.sh is the boxes' user-data")
    text = (repo / "cloud" / "boot.sh").read_text(encoding="utf-8")
    return (text.replace("__BUCKET__", env.bucket).replace("__REGION__", env.region).replace("__MATCH__", match)
            .replace("__MODE__", mode).replace("__PREFIX__", (env.store_prefix or "matches").strip("/"))
            .replace("__SLOTS__", str(int(slots))))


def slots_for(itype: str, slots: int) -> int:
    """units at once on a box of this type (twocam-35): an xlarge (4 CPUs, 16 GB) takes one -- two chunks at once
    there are tight; a 2xlarge or bigger (8+ CPUs, 32+ GB) takes what was asked"""
    size = itype.split(".", 1)[-1]
    return 1 if size in ("large", "xlarge") else max(1, int(slots))


def places(ec2, types: list[str]) -> list[tuple[str, str, str]]:
    """[(type, zone, default-VPC subnet)] for every type in every zone that sells it, the types in the order given"""
    vpc = ec2.describe_vpcs(Filters=[{"Name": "is-default", "Values": ["true"]}])["Vpcs"][0]["VpcId"]
    subs = ec2.describe_subnets(Filters=[{"Name": "vpc-id", "Values": [vpc]}])["Subnets"]
    sub_of = {}
    for sn in sorted(subs, key=lambda x: x["AvailabilityZone"]):
        sub_of.setdefault(sn["AvailabilityZone"], sn["SubnetId"])
    offers = ec2.describe_instance_type_offerings(LocationType="availability-zone",
                                                  Filters=[{"Name": "instance-type", "Values": list(types)}])
    sells = {(o["InstanceType"], o["Location"]) for o in offers["InstanceTypeOfferings"]}
    return [(t, z, sub_of[z]) for t in types for z in sorted(sub_of) if (t, z) in sells]


def spot_order(ec2, where: list[tuple[str, str, str]], target: int = 1) -> list[tuple[str, str, str]]:
    """the same places for spot, the likeliest to have room first: AWS's spot placement score (1-10) of each type in
    each zone for `target` boxes, then the cheapest spot price (twocam-35: by price alone all nine spot boxes went to
    the one cheapest pool, g4dn.xlarge in us-east-1f, and were reclaimed together within 3 minutes)"""
    price, score = {}, {}
    try:
        r = ec2.describe_spot_price_history(InstanceTypes=sorted({t for t, _, _ in where}),
                                            ProductDescriptions=["Linux/UNIX"], MaxResults=300)
        for p in r.get("SpotPriceHistory", []):
            price.setdefault((p["InstanceType"], p["AvailabilityZone"]), float(p["SpotPrice"]))
    except Exception:              # noqa: BLE001 -- no price: the given order
        pass
    try:
        zone_of = {z["ZoneId"]: z["ZoneName"] for z in ec2.describe_availability_zones()["AvailabilityZones"]}
        region = ec2.meta.region_name
        for t in sorted({t for t, _, _ in where}):
            r = ec2.get_spot_placement_scores(InstanceTypes=[t], TargetCapacity=max(1, int(target)),
                                              SingleAvailabilityZone=True, RegionNames=[region])
            for x in r.get("SpotPlacementScores", []):
                z = zone_of.get(x.get("AvailabilityZoneId"))
                if z:
                    score[(t, z)] = int(x["Score"])
    except Exception:              # noqa: BLE001 -- no scores: the price alone
        pass
    return sorted(where, key=lambda w: (-score.get((w[0], w[1]), 0), price.get((w[0], w[1]), float("inf")),
                                        where.index(w)))


def place_boxes(run_one, where: list, spot_where: list, boxes: int, on_demand: int, fill: bool = True,
                slots_of=None, need: int | None = None) -> dict:
    """THE MIX (the user, 17 Nov: "provisions anywhere possible ... a floor for the on-demand ... a mix of spot and
    on-demand"): the first `on_demand` boxes on-demand, the rest spot -- SPREAD over the spot places (twocam-35): each
    spot box goes to the place with the fewest of this launch's spot boxes so far, in `spot_where`'s order (the
    likeliest to have room first), so one reclaim takes a slice of the run, not all of it -- and a spot box nobody has
    room for is started on-demand when `fill`.
    run_one(type, subnet, spot) -> instance id, or raises a ClientError. A place with no room is not asked again.
    NO MORE SLOTS THAN UNITS (twocam-43): with `need` (the units a new box could take) the launch stops once the boxes
    placed have that many slots (`slots_of(type)`): on cob1403 seven of eighteen boxes found nothing and waited.
    -> {"boxes": [{id, type, zone, market}], "notes": [...]}"""
    from botocore.exceptions import ClientError
    full, got, notes = set(), [], []
    placed: dict = {}                                  # (type, zone) -> spot boxes placed there in this launch
    have = 0                                           # the slots of the boxes placed so far
    for i in range(boxes):
        if need is not None and have >= need:
            notes.append(f"{len(got)} box(es) take all {need} unit(s) there are to run: the other {boxes - len(got)} "
                         f"not started")
            break
        markets = ["on-demand"] if i < on_demand else (["spot", "on-demand"] if fill else ["spot"])
        done = None
        for mk in markets:
            order = (sorted(spot_where, key=lambda w: (placed.get((w[0], w[1]), 0), spot_where.index(w)))
                     if mk == "spot" else where)
            for t, z, sn in order:
                if (t, z, mk) in full:
                    continue
                try:
                    iid = run_one(t, sn, mk == "spot")
                except ClientError as e:
                    code = e.response.get("Error", {}).get("Code", "")
                    if code not in NO_ROOM:
                        raise
                    full.add((t, z, mk))
                    notes.append(f"{mk} {t} in {z}: {code}")
                    continue
                done = {"id": iid, "type": t, "zone": z, "market": mk}
                if mk == "spot":
                    placed[(t, z)] = placed.get((t, z), 0) + 1
                break
            if done:
                break
        if done:
            got.append(done)
            have += slots_of(done["type"]) if slots_of else 1
        else:
            notes.append(f"box {i + 1}: no room in any type or zone")
    return {"boxes": got, "notes": notes}


def launch(env, sess, match: str, mode: str, boxes: int = 1, types: list[str] | None = None,
           on_demand: int | None = None, slots: int = 1, vol_gb: int = 150, push: bool = True, fill: bool = True,
           need: int | None = None) -> dict:
    """`boxes` GPU boxes of the fleet's image with the WORKER role (it reads code/*, reads and writes matches/*),
    each running CV-TwoCamera's boot.sh with `slots` units at once; they shut down (and so terminate) when the worker
    leaves. Placed by place_boxes over `types` (in order) and every zone that sells them: `on_demand` boxes
    on-demand (all of them when None), the rest spot."""
    if mode not in ("prep", "process", "match"):
        raise ValueError("mode is prep, process or match")
    if not env.worker_role:
        raise RuntimeError("no worker role in the environment -- run the environment check")
    types = list(types or (PREP_TYPES[:1] if mode == "prep" else PROCESS_TYPES[:1]))
    on_demand = boxes if on_demand is None else max(0, min(int(on_demand), boxes))
    ec2 = sess.client("ec2", region_name=env.region)
    where = places(ec2, types)
    if not where:
        raise RuntimeError("no zone of the default VPC sells " + ", ".join(types))
    spot_where = spot_order(ec2, where, max(1, boxes - on_demand)) if on_demand < boxes else where
    code = push_code(env, sess) if push else None
    uds: dict = {}
    spot_opts = {"MarketType": "spot", "SpotOptions": {"SpotInstanceType": "one-time",
                                                       "InstanceInterruptionBehavior": "terminate"}}

    def run_one(t, sn, spot):
        k = slots_for(t, slots)
        if k not in uds:
            uds[k] = user_data(env, match, mode, k)
        return fleet._run_instance(env, sess, t, vol_gb, 250, uds[k], f"gamescope-edge-{mode}", "edge", match,
                                   profile=env.worker_role, market=spot_opts if spot else None, subnet=sn)
    r = place_boxes(run_one, where, spot_where, int(boxes), on_demand, fill,
                    slots_of=lambda t: slots_for(t, slots), need=need)
    if not r["boxes"]:
        raise RuntimeError("no box could be started anywhere: " + "; ".join(r["notes"][-6:]))
    for b in r["boxes"]:
        b["slots"] = slots_for(b["type"], slots)
    return {"instance_ids": [b["id"] for b in r["boxes"]], "boxes": r["boxes"], "notes": r["notes"], "code": code}


# ── the units in the hub -> rows ────────────────────────────────────────────────────────────────

def open_units(plan: dict | None, states: dict) -> int:
    """the units a new box could take now or soon (twocam-43): not done, not at work on a box ("running"); a link only
    once every chunk of its half is done -- until then the box that ends the half's last chunk takes it itself. A
    failed unit counts (a box takes it again, or a box with new code takes a parked one). `states`: uid -> the unit's
    state here (done, running, lost, failed, waiting); a uid not there is waiting."""
    us = units_of(plan, "process")
    st = lambda uid: states.get(uid) or "waiting"           # noqa: E731
    n = 0
    for u in us:
        if st(u["uid"]) in ("done", "running"):
            continue
        if u["kind"] == "link" and not all(st(x["uid"]) == "done" for x in us
                                            if x["kind"] == "edge" and x["half"] == u["half"]):
            continue
        n += 1
    return n


def units_of(plan: dict | None, mode: str) -> list[dict]:
    """the worker's units (cloud/edge_worker.py units(), here): a prepare run has one; a process run the plan's"""
    if mode == "prep":
        return [{"uid": "prep", "kind": "prep"}]
    if not plan:
        return []
    out = [{"uid": "kit", "kind": "kit"}] if plan.get("kit_fit") else []
    out += [{"uid": f"edge/{h['name']}/{c['name']}", "kind": "edge", "half": h["name"], "chunk": c["name"],
             "frames": c["frames"]} for h in plan["halves"] for c in h["chunks"]]
    out += [{"uid": f"link/{h['name']}", "kind": "link", "half": h["name"], "clip": h["clip"]} for h in plan["halves"]]
    return out


def _json(store, key):
    b = store.get_bytes(key)
    return json.loads(b) if b else None


def _ts(v):
    if not v:
        return None
    import datetime as dt
    t = dt.datetime.fromisoformat(v)
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


GONE = ("shutting-down", "terminated", "stopping", "stopped")


def box_states(ec2, ids: list) -> dict:
    """instance id -> EC2 state; {} when they cannot be read (no client, no permission): unknown is never 'gone'"""
    if not ec2 or not ids:
        return {}
    try:
        res = ec2.describe_instances(InstanceIds=list(ids)).get("Reservations", [])
    except Exception:              # noqa: BLE001
        return {}
    return {i["InstanceId"]: i["State"]["Name"] for r in res for i in r.get("Instances", [])}


def boot_log_tail(store, m: str, iid: str, n: int = 30) -> str | None:
    b = store.get_bytes(f"{m}/boxes/{iid}.log")
    return "\n".join(b.decode("utf-8", "replace").splitlines()[-n:]) if b else None


def sync_edge(s: Session, game, run, store, *, force_logs: bool = False, ec2=None) -> dict:
    """one edge run (kind edge_prep | edge_proc) from the hub: its units' status / log -> Unit + StepRun rows. When
    every box of the run is gone (EC2) and the work is not done, the run says so with the last box's boot log (a box
    that fails its self-test leaves before writing any status: cloud/boot.sh puts its log in <m>/boxes/<id>.log)."""
    from .sync import _upsert_steps
    m, mode = run.match, ("prep" if run.kind == "edge_prep" else "process")
    if run.kind == "phones_proc":                         # a match of several phones: every phone's units + the last one
        from . import phones
        plan, us = None, phones.units(store, m)
    else:
        plan = _json(store, f"{m}/edge/plan.json")
        if plan and plan != game.plan:
            game.plan = plan
        us = units_of(plan, mode)
    rounds = relink_rounds(store, m) if mode == "process" else []      # a re-link round's links (twocam-51)
    rows = {u.uid: u for u in s.query(models.Unit).filter_by(run_id=run.id)}
    counts = {"done": 0, "running": 0, "lost": 0, "failed": 0, "parked": 0, "waiting": 0}
    parked = []
    steps_now = {}
    for u in us:
        row = rows.get(u["uid"])
        if not row:
            row = models.Unit(run_id=run.id, game_id=game.id, uid=u["uid"], kind=u["kind"], window=u.get("half"),
                              state="waiting")
            s.add(row)
            s.flush()
        key = u.get("key") or f"{m}/units/{u['uid']}"
        if "key" in u and row.state == "done" and not force_logs:       # many units: what is done is not read again
            counts["done"] += 1
            continue
        st = _json(store, f"{key}/status.json") or {}
        r = unit_round(rounds, u["uid"])
        done = store.exists(f"{key}/" + ("done.json" if r <= 1 else f"done-r{r}.json"))
        state = "done" if done else (st.get("state") or "waiting")
        if not done and int(st.get("round", 1)) < r:      # the status is an earlier round's: this round waits
            state = "waiting"
        hb = _ts(st.get("heartbeat"))
        if state == "running" and hb is not None and (models.now() - hb).total_seconds() > STALE_S:
            state = "lost"           # its box stopped beating (killed, reclaimed): free for the next box after 10 min
        # failed tries under the unit's current code (the worker's own count: a fix pushed with new boxes starts afresh)
        fails = sum(1 for k in store.list(f"{key}/failed/")
                    if ((_json(store, k) or {}).get("code") or "") == (st.get("code") or "")) if state == "failed" else 0
        changed = state != row.state
        row.state = state
        row.attempt = st.get("attempt")
        row.instance_id = (st.get("instance") or "")[:32] or None
        row.itype = st.get("itype") or row.itype
        row.started_at = _ts(st.get("started")) or row.started_at
        row.ended_at = _ts(st.get("ended")) if st.get("ended") else row.ended_at
        row.heartbeat_at = _ts(st.get("heartbeat")) or row.heartbeat_at
        row.current_step = (st.get("step") or "").replace("STEP ", "").split(" ")[0][:16] or None
        row.code_key = st.get("code") or row.code_key
        row.error = st.get("error") or None
        if state in ("running",) or changed or force_logs:
            text = (store.get_bytes(f"{key}/log.txt") or b"").decode("utf-8", "replace")
            if text:
                _upsert_steps(s, row, steplog.parse(text), None)
                row.log_tail = steplog.tail(text, 40)
        row.last_synced = models.now()
        counts[("parked" if fails >= 3 else "failed") if state == "failed" else
               state if state in counts else "waiting"] += 1
        if state == "failed" and fails >= 3:
            parked.append(u["uid"])
        if state == "running":
            steps_now[u["uid"]] = row.current_step
    n = len(us)
    run.progress = {"units": n, **counts, "steps": steps_now, "plan": bool(plan)}
    if run.kind == "phones_proc" and counts["done"] == n and (res := phones.result(store, m)):
        run.progress["result"] = {k: res.get(k) for k in ("ok", "held", "look_at", "seconds", "files")}
    ids = list((run.params or {}).get("instances") or [])
    states = box_states(ec2, ids) if not (n and counts["done"] == n) else {}
    if states:
        run.progress["boxes_up"] = sum(1 for i in ids if states.get(i) in ("pending", "running"))
    run.error = None
    if ids and states and all(states.get(i) in GONE for i in ids):
        run.progress["boxes_gone"] = True
        log = next((t for t in (boot_log_tail(store, m, i) for i in reversed(ids)) if t), None)
        if log:
            run.progress["boot_log"] = log
        if mode == "prep" or not counts["done"]:
            run.state = "failed"
            run.ended_at = run.ended_at or models.now()
            run.error = ("the box shut down before its work was done" if mode == "prep" else
                         "every box shut down before any unit was done") + \
                (" -- its boot log is below" if log else f" -- no boot log in {m}/boxes/ (it died before writing one)")
        else:
            run.error = f"no box is at work: {n - counts['done']} unit(s) left -- add boxes"
        run.last_synced = models.now()
        return run.progress
    if n and counts["done"] == n:
        run.state = "done"
        run.ended_at = run.ended_at or models.now()
    else:
        if counts["parked"]:              # a unit set aside: the others carry on, the run with them (twocam-26)
            run.error = (f"{', '.join(parked)} failed three times -- its row says why; boxes with new code take it "
                         "again")
        if counts["running"] or counts["done"] or counts["lost"] or counts["parked"]:
            run.state = "running"
    run.last_synced = models.now()
    return run.progress


# ── views ───────────────────────────────────────────────────────────────────────────────────────

def step_rows(rows: list, notes: dict | None = None) -> list[dict]:
    notes = notes or {}
    return [{"code": r.step, "seq": r.seq, "name": STEPS.get(r.step, (r.step, False))[0],
             "gpu": STEPS.get(r.step, ("", False))[1], "state": r.state, "minutes":
             round(r.duration_s / 60, 1) if r.duration_s is not None else None,
             "note": notes.get(r.step) if r.state == "running" else None} for r in rows]


def time_left(units: list) -> float | None:
    """minutes: the median minutes of the done chunks x the chunks left / the boxes at work (an estimate)"""
    done = sorted(u["minutes"] for u in units if u["kind"] == "edge" and u["state"] == "done" and u["minutes"])
    left = sum(1 for u in units if u["kind"] in ("edge", "link") and u["state"] != "done")
    boxes = max(1, len({u["instance"] for u in units if u["state"] == "running" and u["instance"]}))
    if not done or not left:
        return None
    return round(done[len(done) // 2] * left / boxes, 1)


def unit_view(s: Session, u, steps: list) -> dict:
    mins = ((u.ended_at - u.started_at).total_seconds() / 60 if u.ended_at and u.started_at else None)
    if mins is not None and mins < 0:          # a new try started after the last one ended: no time to show yet
        mins = None
    notes = notes_of(u.log_tail) if u.state == "running" else {}
    return {"id": u.id, "uid": u.uid, "kind": u.kind, "half": u.window, "state": u.state, "attempt": u.attempt,
            "instance": u.instance_id, "itype": u.itype, "step": u.current_step,
            "step_name": STEPS.get(u.current_step or "", (u.current_step, False))[0],
            "heartbeat": u.heartbeat_at.isoformat() if u.heartbeat_at else None,
            "minutes": round(mins, 1) if mins is not None else None, "error": u.error, "steps": step_rows(steps, notes),
            "step_note": notes.get(u.current_step or "")}


def groups(store, m: str) -> list[dict]:
    b = store.get_bytes(f"{m}/edge/kit/groups.csv")
    if not b:
        return []
    by: dict[int, dict] = {}
    for r in csv.DictReader(io.StringIO(b.decode("utf-8"))):
        g = by.setdefault(int(r["group"]), {"group": int(r["group"]), "tracks": 0, "boxes": 0, "lab": [0.0, 0.0, 0.0]})
        g["tracks"] += 1
        g["boxes"] += int(float(r.get("boxes") or 0))
        for i, k in enumerate("LAB"):
            g["lab"][i] += float(r.get(k) or 0)
    for g in by.values():
        g["lab"] = [round(v / g["tracks"], 1) for v in g["lab"]]
        g["rgb"] = lab_hex(g["lab"])
    return [by[k] for k in sorted(by)]


def lab_hex(lab) -> str:
    """the group's median colour as a swatch: (0.5 L, a, b) of OpenCV 8-bit Lab -> #rrggbb"""
    L, a, b = lab[0] * 2 * 100 / 255, lab[1] - 128, lab[2] - 128
    fy = (L + 16) / 116
    fx, fz = fy + a / 500, fy - b / 200
    inv = (lambda t: t ** 3 if t ** 3 > 0.008856 else (t - 16 / 116) / 7.787)   # noqa: E731
    X, Y, Z = 0.95047 * inv(fx), 1.0 * inv(fy), 1.08883 * inv(fz)
    rgb = [3.2406 * X - 1.5372 * Y - 0.4986 * Z, -0.9689 * X + 1.8758 * Y + 0.0415 * Z,
           0.0557 * X - 0.2040 * Y + 1.0570 * Z]
    g = [(1.055 * c ** (1 / 2.4) - 0.055) if c > 0.0031308 else 12.92 * c for c in (max(0.0, c) for c in rgb)]
    return "#" + "".join(f"{min(255, max(0, round(v * 255))):02x}" for v in g)


def check_labels(body: dict, group_ids: list[int]) -> dict:
    """{"groups": {g: class or ""}, "roles": {class: role}} -> the labels the kit unit reads; raises ValueError"""
    gs = {str(k): (v or "").strip().lower() for k, v in (body.get("groups") or {}).items()}
    unknown = sorted(set(gs) - {str(g) for g in group_ids})
    if unknown:
        raise ValueError("no such group: " + ", ".join(unknown))
    used = {c for c in gs.values() if c}
    roles = {str(k).strip().lower(): v for k, v in (body.get("roles") or {}).items() if str(k).strip().lower() in used}
    if used - set(roles):
        raise ValueError("give a role to " + ", ".join(sorted(used - set(roles))))
    bad = [c for c, r in roles.items() if r not in ROLES]
    if bad:
        raise ValueError("a role is one of " + ", ".join(ROLES) + " (not for " + ", ".join(bad) + ")")
    for c in used:
        if not c.isalpha() or len(c) > 16:
            raise ValueError(f"a class is one word of letters: {c!r}")
    teams = {r for r in roles.values()}
    if not {"A", "B"} <= teams:
        raise ValueError("the two teams need a group each (team A and team B)")
    return {"groups": {g: c for g, c in gs.items() if c}, "roles": roles}


def clip_links(store, m: str, plan: dict | None) -> list[dict]:
    """each half's clip files with a 6-hour link each, and the PowerShell lines that fetch them"""
    out = []
    halves = (plan or {}).get("halves", [])
    items = [(h["name"], h["clip"]) for h in halves]
    for d in relink_rounds(store, m):                    # a re-link round's clips: <clip>_r<N> (twocam-51)
        items += [(h["name"], f"{h['clip']}_r{d['round']}") for h in halves if h["name"] in (d.get("halves") or [])]
    for half, clip in items:
        pre = f"{m}/edge/clips/{clip}/"
        keys = store.list(pre)
        if not keys:
            out.append({"half": half, "clip": clip, "ready": False, "files": []})
            continue
        files = []
        for k in keys:
            url = store.s3.generate_presigned_url("get_object", Params={"Bucket": store.bucket, "Key": store._k(k)},
                                                  ExpiresIn=PRESIGN_S)
            files.append({"name": k[len(pre):], "url": url})
        out.append({"half": half, "clip": clip, "ready": True, "files": files})
    return out


# ── what the occlusion tool is built from (28 Nov, the user: "After the analysis has run, I don't think it gives the
# command to download the 4k images and few other tools which are required by the occlusion tool. Put those as well.")
# The tool (D:\Gamescope\OcclusionHandler) opens recordings\<name>\ only; a cloud half's recording is built on the
# laptop from: the RECORD (coords.jsonl, the mosaic = the phone's 4K tiles, proxy.mp4 = the picture), the match's edge/
# files (plan.json, kit.json, rules.json, a re-link round's relink-rN.json) and every chunk's out.tar (the reads, the
# box table, the ids before the numbers: the link runs again here). crops.tar is not read there (the viewer clip has
# the reader's crops already); the half's resolved.tar neither. The layout is the one cob1404 and cob2101 used:
# <m>_record\<record folder>\..., <m>_store\edge\..., <m>_store\units\edge\<half>\<chunk>\out.tar
EDGE_SKIP = ("clips/", "halves/", "waiting/")


def _objects(store, prefix: str) -> list[tuple[str, int | None]]:
    """[(key relative to the hub, size)] under a prefix, one listing (sizes from S3's own list)"""
    s3 = getattr(store, "s3", None)
    if s3 is None:
        return [(k, store.size(k)) for k in store.list(prefix)]
    strip, out = len(store._k("")), []
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=store.bucket, Prefix=store._k(prefix)):
        out += [(o["Key"][strip:], int(o["Size"])) for o in page.get("Contents", [])]
    return sorted(out)


def record_dir(store, m: str, plan: dict | None) -> str | None:
    """the record's folder in the hub, relative to <m>/ (source/<the record folder>), from the plan or the job"""
    rec = (plan or {}).get("record") or (_json(store, f"{m}/edge/job.json") or {}).get("record") or {}
    key = rec.get("coords") or rec.get("mosaic")
    return key.rsplit("/", 1)[0] if key and "/" in key else None


def tool_files(store, m: str, plan: dict | None) -> dict:
    """{"record_dir": <its folder name>, "groups": [{key, what, files: [{key, local, size}], missing: [...]}]}: the
    local path is relative to the record root ("record") or the store root ("store")"""
    groups = []
    rd = record_dir(store, m, plan)
    if rd:
        name = rd.rsplit("/", 1)[-1]
        files = [{"key": k, "root": "record", "local": f"{name}/{k[len(m) + len(rd) + 2:]}", "size": n}
                 for k, n in _objects(store, f"{m}/{rd}/")]
        names = [f["local"].rsplit("/", 1)[-1] for f in files]
        miss = [x for x in ("coords.jsonl", "proxy.mp4") if x not in names] + \
            ([] if any(x.lower().startswith("mosaic") for x in names) else ["the mosaic"])
        groups.append({"key": "record", "what": "The record: the phone's 4K tiles (the mosaic), coords.jsonl, proxy.mp4",
                       "files": files, "missing": miss})
    edge_files = [{"key": k, "root": "store", "local": "edge/" + k[len(m) + 6:], "size": n}
                  for k, n in _objects(store, f"{m}/edge/") if not k[len(m) + 6:].startswith(EDGE_SKIP)]
    groups.append({"key": "edge", "what": "The match's plan, kit table and rules (edge/)", "files": edge_files,
                   "missing": [x for x in ("plan.json", "kit.json") if f"edge/{x}" not in {f["local"] for f in edge_files}]})
    have = dict(_objects(store, f"{m}/units/edge/"))
    tars, miss = [], []
    for h in (plan or {}).get("halves", []):
        for c in h["chunks"]:
            k = f"{m}/units/edge/{h['name']}/{c['name']}/out.tar"
            if k in have:
                tars.append({"key": k, "root": "store", "local": k[len(m) + 1:], "size": have[k]})
            else:
                miss.append(f"{h['name']}/{c['name']}")
    groups.append({"key": "chunks", "what": "Every chunk's out.tar (its reads, box table and ids: the link runs again "
                                            "on the laptop)", "files": tars, "missing": miss})
    return {"record_dir": rd.rsplit("/", 1)[-1] if rd else None, "groups": groups}


def tool_script(store, tf: dict, record_dest: str, store_dest: str) -> str:
    """PowerShell: each file by a 6-hour link, skipped when a file of the same size is already there (a run cut short
    is run again as it is)"""
    lines = ["$ProgressPreference = 'SilentlyContinue'", f'$rec = "{record_dest}"', f'$store = "{store_dest}"',
             "function Get-HubFile($url, $path, $size) {",
             "  if ((Test-Path $path) -and ((Get-Item $path).Length -eq $size)) { return }",
             "  New-Item -ItemType Directory -Force (Split-Path $path) | Out-Null",
             "  Invoke-WebRequest -Uri $url -OutFile $path",
             "}"]
    for g in tf["groups"]:
        for f in g["files"]:
            url = store.s3.generate_presigned_url("get_object", Params={"Bucket": store.bucket, "Key": store._k(f["key"])},
                                                  ExpiresIn=PRESIGN_S)
            root = "$rec" if f["root"] == "record" else "$store"
            lines.append(f'Get-HubFile "{url}" "{root}\\{f["local"].replace("/", chr(92))}" {int(f["size"] or 0)}')
    return "\n".join(lines)


def download_script(clips: list[dict], dest: str) -> str:
    # no progress bar: Windows PowerShell 5.1 redraws it per chunk and downloads a large file many times slower
    lines = ["$ProgressPreference = 'SilentlyContinue'", f'$root = "{dest}"']
    for c in clips:
        if not c["ready"]:
            continue
        lines.append(f'New-Item -ItemType Directory -Force "$root\\{c["clip"]}" | Out-Null')
        for f in c["files"]:
            lines.append(f'Invoke-WebRequest -Uri "{f["url"]}" -OutFile "$root\\{c["clip"]}\\{f["name"]}"')
    return "\n".join(lines)
