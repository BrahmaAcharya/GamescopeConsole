"""An edge record (CV-TwoCamera twocam-23, services/edge.py): the record folder in Drive, the job, the labels, the units
the worker writes read back into rows -- and the journey through the API on moto (no AWS)."""
import json
import sys
from types import SimpleNamespace

import boto3
import pytest
from moto import mock_aws

from gsconsole import config
from gsconsole.services import edge, steplog

FOLDER = "application/vnd.google-apps.folder"


def _listing(tree):
    """tree: {None: [items of the root], "<folder id>": [items]}"""
    return lambda parent: tree[parent]


def _f(name, i=None, folder=False):
    return {"id": i or name, "name": name, "mimeType": FOLDER if folder else "video/mp4", "size": "10"}


REC = [_f("mosaic-002.mp4"), _f("proxy.mp4"), _f("coords.jsonl"), _f("meta.json"), _f("calib_4k.mp4")]


def test_the_record_folder_inside_the_folder_given():
    inv = edge.inventory(_listing({None: [_f("Cobham_14_Nov", "r1", True), _f("notes.txt")], "r1": REC}))
    cam = inv["cams"]["camera_01"]
    assert cam["dir"] == "Cobham_14_Nov"
    assert cam["chapters"] == ["mosaic-002.mp4", "proxy.mp4", "coords.jsonl", "meta.json"]      # not the 4K
    with pytest.raises(ValueError, match="record folder itself"):
        edge.inventory(_listing({None: REC}))
    with pytest.raises(ValueError, match="lacks coords.jsonl"):
        edge.inventory(_listing({None: [_f("r", "r1", True)], "r1": REC[:2]}))
    with pytest.raises(ValueError, match="several record folders"):
        edge.inventory(_listing({None: [_f("a", "a", True), _f("b", "b", True)], "a": REC, "b": REC}))
    with pytest.raises(ValueError, match="no record folder"):
        edge.inventory(_listing({None: [_f("x", "x", True)], "x": [_f("GX010001.MP4")]}))


def _marks(**kw):
    return [SimpleNamespace(mark=k, chapter=kw.get("chapter", "proxy.mp4"), time_s=v, superseded=False)
            for k, v in (("ko1", 900.0), ("ht", 3600.5), ("ko2", 4500.0), ("ft", 7200.0))]


def test_the_job_from_the_source_and_the_whistles():
    src = SimpleNamespace(cams={"camera_01": {"dir": "Rec", "chapters": ["mosaic-002.mp4", "proxy.mp4", "coords.jsonl"]}})
    job = edge.job_for(SimpleNamespace(slug="c14"), src, _marks())
    assert job["record"] == {"mosaic": "source/Rec/mosaic-002.mp4", "coords": "source/Rec/coords.jsonl",
                             "proxy": "source/Rec/proxy.mp4"}
    assert job["marks_s"] == {"ko1": 900.0, "ht": 3600.5, "ko2": 4500.0, "ft": 7200.0}
    assert job["clips"] == {"h1": "c14_h1", "h2": "c14_h2"}
    with pytest.raises(ValueError, match="read on proxy.mp4"):
        edge.job_for(SimpleNamespace(slug="c14"), src, _marks(chapter="mosaic-002.mp4"))
    with pytest.raises(ValueError, match="missing ft"):
        edge.job_for(SimpleNamespace(slug="c14"), src, _marks()[:3])


def test_the_labels():
    ok = edge.check_labels({"groups": {"0": "Sky", "1": "pink", "2": "sky", "3": "keeper", "4": "", "5": "dark"},
                            "roles": {"sky": "A", "pink": "B", "keeper": "keeper", "dark": "official"}}, [0, 1, 2, 3, 4, 5])
    assert ok["groups"] == {"0": "sky", "1": "pink", "2": "sky", "3": "keeper", "5": "dark"}       # 4: left out
    with pytest.raises(ValueError, match="role to pink"):
        edge.check_labels({"groups": {"0": "sky", "1": "pink"}, "roles": {"sky": "A"}}, [0, 1])
    with pytest.raises(ValueError, match="two teams"):
        edge.check_labels({"groups": {"0": "sky"}, "roles": {"sky": "A"}}, [0])
    with pytest.raises(ValueError, match="no such group"):
        edge.check_labels({"groups": {"9": "sky"}, "roles": {"sky": "A"}}, [0])
    assert edge.lab_hex([127.5, 128, 128]).startswith("#") and len(edge.lab_hex([100, 150, 130])) == 7


def test_the_units_are_the_workers_own():
    """the console's units_of() and CV-TwoCamera's units() name the same units in the same order"""
    repo = config.twocam_repo()
    if repo is None:
        pytest.skip("no CV-TwoCamera checkout")
    sys.path.insert(0, str(repo))
    from cloud import edge_worker as W
    plan = W.make_plan("m", {"h1": (0, 26999), "h2": (40000, 66999)}, {"mosaic": "a", "coords": "b", "proxy": "c"},
                       kit_fit=True)
    assert [u["uid"] for u in edge.units_of(plan, "process")] == [u["uid"] for u in W.units(plan)]
    assert [u["kind"] for u in edge.units_of(plan, "process")] == [u["kind"] for u in W.units(plan)]
    assert edge.units_of(None, "prep") == [{"uid": "prep", "kind": "prep"}]


def _aws():
    ec2 = boto3.client("ec2", region_name="us-east-1")
    image = ec2.describe_images(Owners=["amazon"])["Images"][0]["ImageId"]
    ec2.create_security_group(GroupName="gamescope-ssh", Description="t")
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket="gamescope-test")
    boto3.client("iam", region_name="us-east-1").create_instance_profile(InstanceProfileName="gamescope-worker")
    return ec2, s3, image


def _put(s3, key, body):
    s3.put_object(Bucket="gamescope-test", Key=f"matches/{key}", Body=body if isinstance(body, bytes) else
                  (body if isinstance(body, str) else json.dumps(body)).encode())


LOG = ("[2026-11-16 10:00:00] STEP e0 [cpu] fetch the record\n[2026-11-16 10:00:30] STEP e0 done\n"
       "[2026-11-16 10:00:30] STEP p1 [cpu] the plan from the whistles\n[2026-11-16 10:01:00] STEP p1 done\n")


@mock_aws
def test_the_journey_through_the_api(signed_in):
    if config.twocam_repo() is None:
        pytest.skip("no CV-TwoCamera checkout (its boot.sh is the user-data)")
    from gsconsole import db, models
    from gsconsole.services import sync
    c = signed_in
    ec2, s3, image = _aws()
    with db.session() as s:
        env = s.query(models.Environment).first()
        env.image_id, env.worker_role, env.region, env.store_prefix = image, "gamescope-worker", "us-east-1", "matches"
        env.security_group = "gamescope-ssh"
    r = c.post("/api/games", json={"slug": "c14e", "name": "Cobham 14 Nov", "kind": "edge"})
    assert r.status_code == 200, r.text
    assert r.json()["role"] == "edge" and [x["key"] for x in r.json()["overview"]["stages"]] == \
        ["source", "copy", "marks", "kit", "process", "clips"]
    r = c.post("/api/games/c14e/source/drive/legacy", json={"folder": "1AbCdEfGhIjK", "cams": {"camera_01": {
        "dir": "Rec", "chapters": ["mosaic-002.mp4", "proxy.mp4", "coords.jsonl"]}}})
    assert r.status_code == 200, r.text
    bad = c.post("/api/games/c14e/source/drive/legacy", json={"folder": "1AbCdEfGhIjK", "cams": {"camera_01": {
        "dir": "Rec", "chapters": ["proxy.mp4"]}}})
    assert bad.status_code == 400 and "mosaic" in bad.text
    r = c.put("/api/games/c14e/marks", json={"camera": "camera_01", "marks": {
        "ko1": {"chapter": "proxy.mp4", "time": "15:00"}, "ht": {"chapter": "proxy.mp4", "time": "1:00:00"},
        "ko2": {"chapter": "proxy.mp4", "time": "1:15:00"}, "ft": {"chapter": "proxy.mp4", "time": "2:00:00"}}})
    assert r.status_code == 200, r.text
    assert c.post("/api/games/c14e/edge/prepare", json={}).status_code == 409          # not copied yet
    with db.session() as s:
        g = s.query(models.Game).filter_by(slug="c14e").one()
        s.add(models.Run(game_id=g.id, kind="ingest", match="c14e", state="done", params={"mode": "copy"}))
    r = c.post("/api/games/c14e/edge/prepare", json={"push_code": False})
    assert r.status_code == 200, r.text
    assert r.json()["kind"] == "edge_prep" and len(r.json()["instances"]) == 1
    job = json.loads(s3.get_object(Bucket="gamescope-test", Key="matches/c14e/edge/job.json")["Body"].read())
    assert job["record"]["mosaic"] == "source/Rec/mosaic-002.mp4" and job["marks_s"]["ht"] == 3600.0
    inst = ec2.describe_instances(InstanceIds=r.json()["instances"])["Reservations"][0]["Instances"][0]
    assert inst["IamInstanceProfile"]["Arn"].endswith("/gamescope-worker")
    ud = ec2.describe_instance_attribute(InstanceId=inst["InstanceId"], Attribute="userData")["UserData"]["Value"]
    import base64
    ud = base64.b64decode(ud).decode()
    assert "M=c14e; MODE=prep; P=matches" in ud and "B=gamescope-test" in ud
    assert c.post("/api/games/c14e/edge/prepare", json={"push_code": False}).status_code == 409   # one at a time
    # the prepare box's work in the hub
    plan = {"match": "c14e", "kit_fit": True, "kit_stretches": {"h1": [1, 2], "h2": [3, 4]},
            "halves": [{"name": "h1", "window": [0, 17999], "clip": "c14e_h1",
                        "chunks": [{"name": "c01", "frames": [0, 8999]}, {"name": "c02", "frames": [9000, 17999]}]},
                       {"name": "h2", "window": [20000, 28999], "clip": "c14e_h2",
                        "chunks": [{"name": "c01", "frames": [20000, 28999]}]}]}
    _put(s3, "c14e/edge/plan.json", plan)
    _put(s3, "c14e/units/prep/status.json", {"state": "done", "claim": 1, "step": "STEP pu done", "instance": "i-1"})
    _put(s3, "c14e/units/prep/log.txt", LOG)
    _put(s3, "c14e/units/prep/done.json", {"unit": "prep"})
    _put(s3, "c14e/edge/kit/groups.csv", "tid,group,L,A,B,boxes\n5,0,90,118,110,40\n6,1,86,156,130,50\n7,1,80,150,128,30\n")
    _put(s3, "c14e/edge/kit/sheet.jpg", b"\xff\xd8jpg")
    sess = boto3.Session(region_name="us-east-1")
    with db.session() as s:
        g = s.query(models.Game).filter_by(slug="c14e").one()
        sync.sync_game(s, g, sess, force_logs=True)
    e = c.get("/api/games/c14e/edge").json()
    assert e["prep"]["state"] == "done" and e["plan"]["halves"][0]["chunks"] == 2
    assert [x["code"] for x in e["prep_units"][0]["steps"]] == ["e0", "p1"]
    assert e["prep_units"][0]["steps"][1]["name"] == "The plan from the whistles"
    k = c.get("/api/games/c14e/edge/kit").json()
    assert [(x["group"], x["tracks"]) for x in k["groups"]] == [(0, 1), (1, 2)] and k["labels"] is None
    assert c.get("/api/games/c14e/edge/kit/sheet").content == b"\xff\xd8jpg"
    assert c.post("/api/games/c14e/edge/process", json={"push_code": False}).status_code == 409   # no labels yet
    r = c.put("/api/games/c14e/edge/kit", json={"groups": {"0": "sky", "1": "pink"}, "roles": {"sky": "A", "pink": "B"}})
    assert r.status_code == 200, r.text
    lab = json.loads(s3.get_object(Bucket="gamescope-test", Key="matches/c14e/edge/kit_labels.json")["Body"].read())
    assert lab == {"groups": {"0": "sky", "1": "pink"}, "roles": {"sky": "A", "pink": "B"}}
    r = c.post("/api/games/c14e/edge/process", json={"boxes": 2, "spot": True, "push_code": False})
    assert r.status_code == 200, r.text
    assert len(r.json()["instances"]) == 2 and r.json()["kind"] == "edge_proc"
    assert r.json()["launched"] == {"boxes": 2, "asked": 2, "need": 4}      # the kit and three chunks (twocam-43)
    every = ["no_read_on_official", "hand_back_on_return", "hand_back_colour_guard", "unread_to_stronger_join",
             "hand_back_after_blink", "no_bridge_across_two_numbers", "hand_over_on_path", "law1_on_the_clash",
             "last_step_fill", "few_frame_reads"]
    rules = json.loads(s3.get_object(Bucket="gamescope-test", Key="matches/c14e/edge/rules.json")["Body"].read())
    assert rules == {"occlusion": every, "slow_link": True, "lightness_weight": 0.5} == r.json()["rules"]   # all
    r2 = c.post("/api/games/c14e/edge/process", json={"boxes": 1, "push_code": False, "rules": [], "slow_link": False})
    assert r2.json()["id"] == r.json()["id"] and len(r2.json()["instances"]) == 3          # more boxes, one run
    rules = json.loads(s3.get_object(Bucket="gamescope-test", Key="matches/c14e/edge/rules.json")["Body"].read())
    assert rules == {"occlusion": every, "slow_link": True, "lightness_weight": 0.5} == r2.json()["rules"]  # kept
    assert [x["name"] for x in c.get("/api/games/c14e/edge").json()["occ_rules"]] == every
    # the process boxes' work: the kit and one chunk done, one running
    for uid in ("kit", "edge/h1/c01"):
        _put(s3, f"c14e/units/{uid}/status.json", {"state": "done", "claim": 1, "step": "STEP eu done",
                                                    "started": "2026-11-16T10:00:00+00:00",
                                                    "ended": "2026-11-16T10:50:00+00:00", "instance": "i-2"})
        _put(s3, f"c14e/units/{uid}/done.json", {})
    import datetime as dt
    fresh = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    _put(s3, "c14e/units/edge/h1/c02/status.json", {"state": "running", "claim": 1, "step": "STEP e6 [gpu] back views",
                                                     "heartbeat": fresh, "instance": "i-3"})
    # a unit whose box was killed: its status still says running, its heartbeat stopped long ago -> lost
    _put(s3, "c14e/units/edge/h2/c01/status.json", {"state": "running", "claim": 2, "step": "STEP e6 [gpu] back views",
                                                     "heartbeat": "2026-11-16T10:00:00+00:00", "instance": "i-dead"})
    _put(s3, "c14e/units/edge/h1/c02/log.txt", "[2026-11-16 10:00:00] STEP e6 [gpu] back views + reads\n")
    with db.session() as s:
        g = s.query(models.Game).filter_by(slug="c14e").one()
        sync.sync_game(s, g, sess)
    e = c.get("/api/games/c14e/edge").json()
    by = {u["uid"]: u for u in e["units"]}
    assert list(by) == ["kit", "edge/h1/c01", "edge/h1/c02", "edge/h2/c01", "link/h1", "link/h2"]
    assert by["edge/h1/c02"]["state"] == "running" and by["edge/h1/c02"]["step"] == "e6"
    assert by["edge/h2/c01"]["state"] == "lost" and e["process"]["progress"]["lost"] == 1
    assert by["edge/h1/c02"]["step_name"] == "Back views + shirt reads" and by["edge/h1/c01"]["minutes"] == 50.0
    assert e["process"]["progress"]["done"] == 2 and e["time_left_min"] == 200.0          # 50 min x 4 left / 1 box
    # twocam-43: a new box could take only the lost chunk (c02 is at work; the links wait for their chunks)
    assert e["open_units"] == 1
    r3 = c.post("/api/games/c14e/edge/process", json={"boxes": 5, "push_code": False})
    assert r3.status_code == 200, r3.text
    assert r3.json()["launched"] == {"boxes": 1, "asked": 5, "need": 1}
    g = c.get("/api/games/c14e").json()
    st = {x["key"]: x["state"] for x in g["overview"]["stages"]}
    assert st == {"source": "done", "copy": "done", "marks": "done", "kit": "done", "process": "now", "clips": "todo"}
    # the clips
    _put(s3, "c14e/edge/clips/c14e_h1/video.mp4", b"v")
    _put(s3, "c14e/edge/clips/c14e_h1/players.json", b"{}")
    cl = c.get("/api/games/c14e/edge/clips", params={"dest": "D:/Clips"}).json()
    assert [(x["clip"], x["ready"]) for x in cl["clips"]] == [("c14e_h1", True), ("c14e_h2", False)]
    assert cl["clips"][0]["files"] == ["players.json", "video.mp4"]
    assert 'Invoke-WebRequest -Uri "https://' in cl["script"] and '-OutFile "$root\\c14e_h1\\video.mp4"' in cl["script"]
    # A RE-LINK (twocam-51): refused while a chunk of the half is not done; then a round 2 for h1 with law 1 only
    r = c.post("/api/games/c14e/edge/relink", json={"halves": ["h1"], "push_code": False})
    assert r.status_code == 409 and "h1/c02" in r.text
    for uid in ("edge/h1/c02", "edge/h2/c01", "link/h1", "link/h2"):
        _put(s3, f"c14e/units/{uid}/status.json", {"state": "done", "claim": 1, "step": "STEP lu done", "instance": "i-2"})
        _put(s3, f"c14e/units/{uid}/done.json", {})
    with db.session() as s:
        g = s.query(models.Game).filter_by(slug="c14e").one()
        sync.sync_game(s, g, sess)
    assert c.get("/api/games/c14e/edge").json()["process"]["state"] == "done"
    assert c.post("/api/games/c14e/edge/relink", json={"halves": ["h3"], "push_code": False}).status_code == 400
    r = c.post("/api/games/c14e/edge/relink", json={"halves": ["h1"], "rules": ["law1_on_the_clash"], "slow_link": True,
                                                    "boxes": 3, "push_code": False})
    assert r.status_code == 200, r.text
    doc = json.loads(s3.get_object(Bucket="gamescope-test", Key="matches/c14e/edge/relink-r2.json")["Body"].read())
    assert {k: doc[k] for k in ("round", "halves", "rules")} == \
        {"round": 2, "halves": ["h1"], "rules": {"occlusion": ["law1_on_the_clash"], "slow_link": True}}
    assert r.json()["launched"] == {"boxes": 1, "asked": 3, "need": 1} and r.json()["state"] == "running"
    with db.session() as s:
        g = s.query(models.Game).filter_by(slug="c14e").one()
        sync.sync_game(s, g, sess)
    e = c.get("/api/games/c14e/edge").json()
    by = {u["uid"]: u["state"] for u in e["units"]}
    assert by["link/h1"] == "waiting" and by["link/h2"] == "done"          # round 1's "done" status does not hold it
    assert e["process"]["relinks"][0]["round"] == 2 and e["link_rules"][-1] == "few_frame_reads"
    cl = c.get("/api/games/c14e/edge/clips", params={"dest": "D:/Clips"}).json()
    assert [(x["clip"], x["ready"]) for x in cl["clips"]] == [("c14e_h1", True), ("c14e_h2", False), ("c14e_h1_r2", False)]
    _put(s3, "c14e/units/link/h1/status.json", {"state": "done", "claim": 2, "round": 2, "step": "STEP lu done"})
    _put(s3, "c14e/units/link/h1/done-r2.json", {"round": 2})
    with db.session() as s:
        g = s.query(models.Game).filter_by(slug="c14e").one()
        sync.sync_game(s, g, sess)
    assert c.get("/api/games/c14e/edge").json()["process"]["state"] == "done"


def test_the_rules_file_of_a_process_run():
    assert edge.rules_doc(None, None) == {"occlusion": [n for n, _ in edge.OCC_RULES], "slow_link": True,
                                          "lightness_weight": 0.5}                          # V3 ticked too (twocam-49)
    assert edge.rules_doc(["unread_to_stronger_join", "no_read_on_official"], False, False) == \
        {"occlusion": ["no_read_on_official", "unread_to_stronger_join"], "slow_link": False,
         "lightness_weight": 1.0}                                                       # in the chain's order
    with pytest.raises(ValueError, match="no such occlusion rule: hand_back"):
        edge.rules_doc(["hand_back"], True)


def test_not_an_edge_record(signed_in):
    c = signed_in
    c.post("/api/games", json={"slug": "full1", "name": "A full game", "kind": "full"})
    assert c.get("/api/games/full1/edge").status_code == 409


@mock_aws
def test_a_box_that_left_before_its_unit_fails_the_run_with_its_boot_log(signed_in):
    """the first real Prepare (16 Nov): the box failed its self-test (no ViTPose weights on the image), shut down
    before any status, and the run sat at 'running' with no steps"""
    if config.twocam_repo() is None:
        pytest.skip("no CV-TwoCamera checkout")
    from gsconsole import db, models
    from gsconsole.services import sync
    c = signed_in
    ec2, s3, image = _aws()
    with db.session() as s:
        env = s.query(models.Environment).first()
        env.image_id, env.worker_role, env.region, env.store_prefix = image, "gamescope-worker", "us-east-1", "matches"
        env.security_group = "gamescope-ssh"
    c.post("/api/games", json={"slug": "cob14", "name": "Cobham 14 Nov", "kind": "edge"})
    c.post("/api/games/cob14/source/drive/legacy", json={"folder": "1AbCdEfGhIjK", "cams": {"camera_01": {
        "dir": "m_20261114_135842", "chapters": ["mosaic.mp4", "proxy.mp4", "coords.jsonl"]}}})
    c.put("/api/games/cob14/marks", json={"camera": "camera_01", "marks": {
        "ko1": {"chapter": "proxy.mp4", "time": "04:00"}, "ht": {"chapter": "proxy.mp4", "time": "51:36"},
        "ko2": {"chapter": "proxy.mp4", "time": "1:05:10"}, "ft": {"chapter": "proxy.mp4", "time": "1:55:00"}}})
    with db.session() as s:
        g = s.query(models.Game).filter_by(slug="cob14").one()
        s.add(models.Run(game_id=g.id, kind="ingest", match="cob14", state="done", params={"mode": "copy"}))
    r = c.post("/api/games/cob14/edge/prepare", json={"push_code": False})
    assert r.status_code == 200, r.text
    iid = r.json()["instances"][0]
    sess = boto3.Session(region_name="us-east-1")
    with db.session() as s:                                      # the box is up: nothing is wrong yet
        sync.sync_game(s, s.query(models.Game).filter_by(slug="cob14").one(), sess)
    assert c.get("/api/games/cob14/edge").json()["prep"]["state"] == "running"
    ec2.terminate_instances(InstanceIds=[iid])
    _put(s3, f"cob14/boxes/{iid}.log", "[edge-boot 17:26:58] 6 the worker\n[worker] SELFTEST FAILED -- this box takes no "
                                       "unit:\n  /home/ubuntu/jersey-number-pipeline/models/vitpose-h.pth missing\n")
    with db.session() as s:
        sync.sync_game(s, s.query(models.Game).filter_by(slug="cob14").one(), sess)
    p = c.get("/api/games/cob14/edge").json()["prep"]
    assert p["state"] == "failed" and "boot log is below" in p["error"]
    assert "vitpose-h.pth missing" in p["progress"]["boot_log"]
    assert c.post("/api/games/cob14/edge/prepare", json={"push_code": False}).status_code == 200    # try again


def test_a_process_run_failed_by_one_parked_unit_is_read_again(tmp_db):
    """the old rule failed the whole run when one unit failed three times (no end time) -- the sync stopped reading it
    while its boxes worked on; it is read again and set running"""
    from gsconsole import db, models
    from gsconsole.services import sync
    with db.session() as s:
        g = models.Game(slug="cob14", name="c", kind="edge", role="edge")
        s.add(g)
        s.flush()
        s.add(models.Run(game_id=g.id, kind="edge_proc", match="cob14", state="failed", error="1 unit(s) failed three times"))
        s.add(models.Run(game_id=g.id, kind="edge_prep", match="cob14", state="failed", ended_at=models.now()))
        s.flush()
        live = s.query(models.Run).filter(sync._live()).all()
        assert [r.kind for r in live] == ["edge_proc"]


def test_the_clip_steps_have_names_and_the_running_one_its_progress():
    # CV-TwoCamera twocam-29: run_world.sh and the packer print w1-w5 and "at ..." lines
    tail = ("[2026-11-17 03:31:00] STEP w4 [cpu] the video: 82,792 frames to H.264\n"
            "[2026-11-17 03:32:00] STEP w4 at 5 % (4,200 of 82,792 frames, about 15 min left)\n"
            "[2026-11-17 03:33:00] STEP w4 at 10 % (8,300 of 82,792 frames, about 14 min left)\n")
    assert edge.notes_of(tail) == {"w4": "10 % (8,300 of 82,792 frames, about 14 min left)"}
    assert all(edge.STEPS[c][0].startswith("Clip: ") for c in ("w1", "w2", "w3", "w4", "w5")) and "ev" in edge.STEPS
    assert "lv" in edge.STEPS                                         # the link's own cut of a missing piece
    assert [s["step"] for s in steplog.parse(tail)] == ["w4"]          # an "at" line is not a new step


def test_the_mix_a_floor_on_demand_then_spot_anywhere_then_on_demand_to_fill():
    # CV-TwoCamera twocam-32: on-demand floor first, then spot over every type and zone, then on-demand for the rest
    from botocore.exceptions import ClientError
    where = [("g5.2xlarge", "a", "s-a"), ("g5.2xlarge", "b", "s-b"), ("g6.2xlarge", "a", "s-a")]
    room = {("g5.2xlarge", "s-a", False): 9, ("g6.2xlarge", "s-a", True): 1}      # (type, subnet, spot) -> boxes left
    asked = []

    def run_one(t, sn, spot):
        asked.append((t, sn, spot))
        if room.get((t, sn, spot), 0) <= 0:
            raise ClientError({"Error": {"Code": "InsufficientInstanceCapacity"}}, "RunInstances")
        room[(t, sn, spot)] -= 1
        return f"i-{len(asked)}"
    r = edge.place_boxes(run_one, where, where, boxes=4, on_demand=1)
    assert [(b["type"], b["zone"], b["market"]) for b in r["boxes"]] == [
        ("g5.2xlarge", "a", "on-demand"), ("g6.2xlarge", "a", "spot"),      # spot found only in the third place
        ("g5.2xlarge", "a", "on-demand"), ("g5.2xlarge", "a", "on-demand")]  # no more spot: on-demand fills
    assert asked.count(("g5.2xlarge", "s-a", True)) == 1                     # a full place is not asked again
    assert not edge.place_boxes(run_one, where, where, boxes=1, on_demand=0, fill=False)["boxes"]


def test_spot_boxes_are_spread_over_the_places_and_small_boxes_take_one_unit():
    # twocam-35: nine spot boxes in one pool were reclaimed together; now one per place, the likeliest first, round
    where = [("g5.2xlarge", "a", "s-a"), ("g6.2xlarge", "b", "s-b"), ("g4dn.xlarge", "f", "s-f")]
    r = edge.place_boxes(lambda t, sn, spot: f"i-{t}-{sn}", where, where, boxes=5, on_demand=1)
    assert [(b["type"], b["zone"], b["market"]) for b in r["boxes"]] == [
        ("g5.2xlarge", "a", "on-demand"), ("g5.2xlarge", "a", "spot"), ("g6.2xlarge", "b", "spot"),
        ("g4dn.xlarge", "f", "spot"), ("g5.2xlarge", "a", "spot")]          # round again, in the same order
    assert [edge.slots_for(t, 2) for t in ("g4dn.xlarge", "g5.xlarge", "g5.2xlarge", "g6.4xlarge")] == [1, 1, 2, 2]


def test_no_more_slots_than_units_to_run():
    # twocam-43: cob1403 (20 Nov) started 18 boxes for 20 units; seven found nothing and waited 15 min each
    where = [("g5.2xlarge", "a", "s-a"), ("g4dn.xlarge", "f", "s-f")]
    two = lambda t: edge.slots_for(t, 2)                                   # noqa: E731
    r = edge.place_boxes(lambda t, sn, spot: f"i-{t}-{sn}", where, where, boxes=6, on_demand=6, slots_of=two, need=3)
    assert [b["type"] for b in r["boxes"]] == ["g5.2xlarge", "g5.2xlarge"]          # 2 + 2 slots take 3 units
    assert "2 box(es) take all 3 unit(s) there are to run: the other 4 not started" in r["notes"]
    r = edge.place_boxes(lambda t, sn, spot: f"i-{t}-{sn}", where[1:], where[1:], boxes=6, on_demand=6, slots_of=two,
                         need=3)
    assert len(r["boxes"]) == 3                                                      # an xlarge takes one unit
    assert len(edge.place_boxes(lambda t, sn, spot: "i", where, where, boxes=4, on_demand=4)["boxes"]) == 4  # no need
    plan = {"kit_fit": True, "halves": [
        {"name": "h1", "clip": "x_h1", "chunks": [{"name": "c01", "frames": [0, 9]}, {"name": "c02", "frames": [10, 19]}]},
        {"name": "h2", "clip": "x_h2", "chunks": [{"name": "c01", "frames": [30, 39]}]}]}
    assert edge.open_units(plan, {}) == 4                                            # the kit, three chunks; no link
    assert edge.open_units(plan, {"kit": "done", "edge/h1/c01": "done", "edge/h1/c02": "running",
                                  "edge/h2/c01": "lost"}) == 1                       # the lost chunk only
    assert edge.open_units(plan, {"kit": "done", "edge/h1/c01": "done", "edge/h1/c02": "done",
                                  "edge/h2/c01": "failed"}) == 2                     # link/h1 now, and the failed one
    assert edge.open_units(plan, {u: "done" for u in ("kit", "edge/h1/c01", "edge/h1/c02", "edge/h2/c01", "link/h1",
                                                      "link/h2")}) == 0


@mock_aws
def test_what_the_occlusion_tool_is_built_from(signed_in):
    """28 Nov, the user: "After the analysis has run, I don't think it gives the command to download the 4k images and
    few other tools which are required by the occlusion tool. Put those as well." The record (the phone's 4K tiles in
    the mosaic, coords.jsonl, proxy.mp4), edge/ (plan, kit, rules, a re-link round) and every chunk's out.tar, as
    cob1404 and cob2101 were brought into the tool; not the clips, the halves, crops.tar or the box notes."""
    from gsconsole import db, models
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket="gamescope-test")
    plan = {"match": "cob9", "record": {"mosaic": "source/m_2026/mosaic-002.mp4", "coords": "source/m_2026/coords.jsonl",
                                        "proxy": "source/m_2026/proxy.mp4"},
            "halves": [{"name": "h1", "clip": "cob9_h1", "chunks": [{"name": "c01", "frames": [0, 8999]},
                                                                   {"name": "c02", "frames": [9000, 17999]}]},
                       {"name": "h2", "clip": "cob9_h2", "chunks": [{"name": "c01", "frames": [20000, 28999]}]}]}
    with db.session() as s:
        env = s.query(models.Environment).first()
        env.region, env.store_prefix = "us-east-1", "matches"
        s.add(models.Game(slug="cob9", name="Cobham", role="edge", environment_id=env.id, plan=plan))
    for k, n in {"source/m_2026/mosaic-002.mp4": 4000, "source/m_2026/coords.jsonl": 300, "source/m_2026/proxy.mp4": 2000,
                 "source/m_2026/meta.json": 5, "source/copy_manifest.json": 7,
                 "edge/plan.json": 9, "edge/kit.json": 11, "edge/rules.json": 13, "edge/job.json": 3,
                 "edge/relink-r2.json": 4, "edge/clips/cob9_h1/video.mp4": 99, "edge/halves/h1/resolved.tar": 50,
                 "edge/waiting/i-1-0.json": 2,
                 "units/edge/h1/c01/out.tar": 600, "units/edge/h1/c01/crops.tar": 700, "units/edge/h1/c01/log.txt": 1,
                 "units/edge/h2/c01/out.tar": 500}.items():
        _put(s3, f"cob9/{k}", b"x" * n)
    d = signed_in.get("/api/games/cob9/edge/tool-files").json()
    g = {x["key"]: x for x in d["groups"]}
    assert g["record"]["files"] == ["m_2026/coords.jsonl", "m_2026/meta.json", "m_2026/mosaic-002.mp4", "m_2026/proxy.mp4"]
    assert g["record"]["bytes"] == 6305 and g["record"]["missing"] == []
    assert g["edge"]["files"] == ["edge/job.json", "edge/kit.json", "edge/plan.json", "edge/relink-r2.json", "edge/rules.json"]
    assert g["chunks"]["files"] == ["units/edge/h1/c01/out.tar", "units/edge/h2/c01/out.tar"]
    assert g["chunks"]["missing"] == ["h1/c02"] and g["chunks"]["bytes"] == 1100
    assert d["record_dest"] == r"D:\Gamescope\MobileRecordings\cob9_record" and d["store_dest"] == r"D:\Gamescope\EdgeClips\cob9_store"
    assert d["record_folder"] == r"D:\Gamescope\MobileRecordings\cob9_record\m_2026"
    assert d["viewer"].endswith(r'--clips "D:\Gamescope\EdgeClips" --record "D:\Gamescope\MobileRecordings\cob9_record\m_2026"')
    sc = d["script"]
    assert "crops.tar" not in sc and "clips/" not in sc and "resolved.tar" not in sc and "copy_manifest" not in sc
    assert r'$rec = "D:\Gamescope\MobileRecordings\cob9_record"' in sc
    assert r'"$rec\m_2026\mosaic-002.mp4" 4000' in sc and r'"$store\edge\kit.json" 11' in sc
    assert r'"$store\units\edge\h1\c01\out.tar" 600' in sc
    assert sc.count("Get-HubFile \"https://") == 4 + 5 + 2
    # the operator's own folders; the PowerShell parses (a file of the same size is skipped: a cut-short run again)
    d2 = signed_in.get("/api/games/cob9/edge/tool-files", params={"record_dest": r"E:\rec", "store_dest": r"E:\st"}).json()
    assert r'$rec = "E:\rec"' in d2["script"] and d2["record_folder"] == r"E:\rec\m_2026"
    import shutil
    import subprocess
    ps = shutil.which("powershell") or shutil.which("pwsh")
    if ps:
        chk = ("$e = $null; [void][System.Management.Automation.Language.Parser]::ParseInput([Console]::In.ReadToEnd(), "
               "[ref]$null, [ref]$e); if ($e.Count) { $e | ForEach-Object { $_.Message }; exit 1 }")
        r = subprocess.run([ps, "-NoProfile", "-Command", chk], input=sc, capture_output=True, text=True)
        assert r.returncode == 0, r.stdout + r.stderr


def test_the_record_folder_comes_from_the_job_when_the_plan_has_none():
    class Store:
        def get_bytes(self, key):
            return json.dumps({"record": {"coords": "source/Rec/coords.jsonl"}}).encode() if key == "m/edge/job.json" else None
    assert edge.record_dir(Store(), "m", {"halves": []}) == "source/Rec"
    assert edge.record_dir(Store(), "m", {"record": {"mosaic": "source/X/mosaic.mp4"}}) == "source/X"
    assert edge.record_dir(type("S", (), {"get_bytes": lambda self, k: None})(), "m", None) is None
