"""The API: guards, games, marks, the c19 backfill through the monitor, AWS calls against moto."""
import json

import boto3
import pytest
from moto import mock_aws

from conftest import MATCH_FOLDER


def test_guards(client):
    assert client.get("/api/games").status_code == 401
    assert client.post("/api/environments", json={"name": "e"}).status_code == 403      # no console header
    r = client.post("/api/environments", json={"name": "e", "auth_mode": "sso"}, headers={"x-console": "1"})
    assert r.status_code == 200                                                          # first environment: bootstrap
    r = client.post("/api/environments", json={"name": "f"}, headers={"x-console": "1"})
    assert r.status_code == 401                                                          # the second needs a sign-in


def test_setup_status(client):
    j = client.get("/api/setup").json()
    assert j["database"]["ok"] and j["database"]["migrated"]


def test_game_create_and_marks(signed_in):
    c = signed_in
    r = c.post("/api/games", json={"name": "Cobham v Oxshott", "slug": "cob1", "played_on": "2026-10-04"})
    assert r.status_code == 200, r.text
    assert r.json()["overview"]["current"] == "source"
    assert c.post("/api/games", json={"name": "xx", "slug": "Bad_Slug"}).status_code == 400
    assert c.post("/api/games", json={"name": "dup", "slug": "cob1"}).status_code == 409
    from gsconsole import db, models
    with db.session() as s:
        g = s.query(models.Game).filter_by(slug="cob1").one()
        s.add(models.Source(game_id=g.id, kind="drive", auth="service_account", tested_at=models.now(),
                            cams={"camera_01": {"dir": "CAM1", "chapters": ["GX010010.MP4", "GX020010.MP4"]},
                                  "camera_02": {"dir": "CAM2", "chapters": ["GX010017.MP4"]}}))
    body = {"camera": "camera_01", "marks": {"ko1": {"chapter": "GX010010.MP4", "time": "10:25"},
                                             "ht": {"chapter": "GX020010.MP4", "time": "1:00"},
                                             "ko2": {"chapter": "GX020010.MP4", "time": "15:00"},
                                             "ft": {"chapter": "GX020010.MP4", "time": "30:00"}},
            "kickoffs": {"camera_02": {"chapter": "GX010017.MP4", "time": "4:12"}}}
    r = c.put("/api/games/cob1/marks", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["complete"] and r.json()["kickoffs"]["camera_02"]["time"] == "4:12"
    body["marks"]["ft"]["time"] = "0:30"
    assert c.put("/api/games/cob1/marks", json=body).status_code == 400                # full time before kick-off 2
    j = c.get("/api/games/cob1").json()
    assert {x["key"]: x["state"] for x in j["overview"]["stages"]}["marks"] == "done"
    acts = c.get("/api/games/cob1/activity").json()
    assert {a["action"] for a in acts} >= {"game.create", "marks.set"}


@pytest.mark.skipif(not (MATCH_FOLDER / "cloud" / "c19" / "plan.json").exists(), reason="the c19 pull is not on this machine")
def test_backfill_c19_and_monitor(signed_in, tmp_db):
    from gsconsole import backfill
    assert backfill.main(["--db", tmp_db, "--folder", str(MATCH_FOLDER), "--matches", "c19",
                          "--fixture", "c19:h1=e31cd761-ba8f-4bff-a750-f5ea8cb36ba2"]) == 0
    j = signed_in.get("/api/games/c19/monitor").json()
    p = j["process"]
    assert p["state"] == "done"
    assert p["totals"].get("done") == 92
    assert len(p["windows"]) == 18
    w = p["windows"][0]
    assert len(w["cams"]) == 4 and w["fusion"]["state"] == "done"
    cam = w["cams"][0]
    assert [s["code"] for s in cam["steps"]] == ["8b", "9c", "9b", "9b2"]
    assert all(s["state"] == "done" and s["minutes"] > 0 for s in cam["steps"])
    assert 40 < p["unit_hours"] < 60                          # c19 measured 50.1 unit-hours
    stages = {x["key"]: x["state"] for x in signed_in.get("/api/games/c19").json()["overview"]["stages"]}
    assert stages["process"] == "done" and stages["plan"] == "done"


@pytest.mark.skipif(not (MATCH_FOLDER / "cloud" / "c19" / "plan.json").exists(), reason="the c19 pull is not on this machine")
def test_eta_replays_c19(tmp_db):
    """The scheduler on c19's own measured unit times and ~33 boxes lands near the real 2 h 13 m."""
    from gsconsole import backfill, db, eta, models
    assert backfill.main(["--db", tmp_db, "--folder", str(MATCH_FOLDER), "--matches", "c19", "--env-name", "fresh"]) == 0
    with db.session() as s:
        units = s.query(models.Unit).filter(models.Unit.kind.in_(("camera", "fusion"))).order_by(models.Unit.id).all()
        wins = {w.name: w.half[:2] for w in s.query(models.Window)}
        sim = [eta.SimUnit(uid=u.uid, kind=u.kind, window=u.window, half=wins.get(u.window),
                           state="queued" if u.kind == "camera" else "waiting",
                           minutes=(u.ended_at - u.started_at).total_seconds() / 60, order=i) for i, u in enumerate(units)]
    r = eta.simulate(sim, 33)
    assert 100 < r.finish < 150, r.finish


@mock_aws
def test_fleet_up_scale_down():
    from gsconsole import models
    from gsconsole.services import fleet
    ec2 = boto3.client("ec2", region_name="us-east-1")
    ami = ec2.describe_images(Owners=["amazon"])["Images"][0]["ImageId"]
    ec2.create_launch_template(LaunchTemplateName="gamescope-worker", LaunchTemplateData={"ImageId": ami})
    env = models.Environment(name="t", region="us-east-1", bucket="b", launch_template="gamescope-worker",
                             asg_name="gamescope-fleet", worker_types=["t3.micro", "t3.small"], max_boxes=10)
    sess = boto3.Session(region_name="us-east-1")
    r = fleet.fleet_up(env, sess, 3)
    assert r["created"] and r["desired"] == 3
    st = fleet.asg_state(env, sess)
    assert st["exists"] and st["desired"] == 3 and st["types"] == ["t3.micro", "t3.small"]
    with pytest.raises(ValueError):
        fleet.fleet_up(env, sess, 11)
    r = fleet.fleet_up(env, sess, 5, on_demand_base=2)
    assert r["reshaped"] and r["on_demand_base"] == 2        # (moto does not echo an updated mixed-instances policy)
    assert fleet.fleet_scale(env, sess, 4)["desired"] == 4
    assert fleet.fleet_down(env, sess)["desired"] == 0
    assert fleet.asg_state(env, sess)["desired"] == 0


@mock_aws
def test_s3_inventory_and_write_only_secret():
    from gsconsole.services import sources
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket="club-footage")
    for cam in ("CAM1", "CAM2"):
        for ch in ("GX010010.MP4", "GX020010.MP4"):
            s3.put_object(Bucket="club-footage", Key=f"games/g1/{cam}/{ch}", Body=b"x" * 10)
        s3.put_object(Bucket="club-footage", Key=f"games/g1/{cam}/notes.txt", Body=b"n")
    inv = sources.s3_inventory(s3, "club-footage", "games/g1")
    assert sorted(inv["cams"]) == ["camera_01", "camera_02"]
    assert inv["cams"]["camera_01"]["chapters"] == ["GX010010.MP4", "GX020010.MP4"]
    sess = boto3.Session(region_name="us-east-1")
    arn = sources.put_secret(sess, "us-east-1", "gamescope/sources/g1/s3", sources.rclone_conf_s3("us-east-1"), None, {"game": "g1"})
    arn2 = sources.put_secret(sess, "us-east-1", "gamescope/sources/g1/s3", "[s3src]\ntype = s3\n", None, {"game": "g1"})
    assert arn and arn2 == arn                                 # replaced in place, one secret
    assert "env_auth = true" in sources.rclone_conf_s3("us-east-1")
    assert sources.folder_id("https://drive.google.com/drive/folders/1x7bQ2nABuT70klvO1gOE-qK0vY3Gt10b?usp=sharing") == \
        "1x7bQ2nABuT70klvO1gOE-qK0vY3Gt10b"


def test_rclone_conf_from_a_service_account():
    from gsconsole.services import sources
    info = {"type": "service_account", "client_email": "ingest@p.iam.gserviceaccount.com", "private_key": "k\nk"}
    conf = sources.rclone_conf_sa(info)
    line = [x for x in conf.splitlines() if x.startswith("service_account_credentials")][0]
    assert json.loads(line.split(" = ", 1)[1])["client_email"] == info["client_email"]


def test_audit_never_keeps_a_secret():
    from gsconsole.deps import scrub
    out = scrub({"password": "p", "key_json": "{...}", "nested": {"client_secret": "s", "ok": 1}, "list": [{"token": "t"}]})
    assert out == {"password": "[redacted]", "key_json": "[redacted]", "nested": {"client_secret": "[redacted]", "ok": 1},
                   "list": [{"token": "[redacted]"}]}


def test_environment_check_reads_the_fleet_and_fixes_what_it_may(monkeypatch):
    monkeypatch.setenv("MOTO_IAM_LOAD_MANAGED_POLICIES", "true")       # AWS-managed policies exist in moto
    with mock_aws():
        _environment_check()


def _environment_check():
    from gsconsole import models
    from gsconsole.services import envcheck
    sess = boto3.Session(region_name="us-east-1")
    s3 = sess.client("s3")
    s3.create_bucket(Bucket="gamescope-test")
    s3.put_public_access_block(Bucket="gamescope-test", PublicAccessBlockConfiguration={
        "BlockPublicAcls": True, "IgnorePublicAcls": True, "BlockPublicPolicy": True, "RestrictPublicBuckets": True})
    sqs = sess.client("sqs")
    for q in ("gamescope-camera", "gamescope-fuse", "gamescope-dlq"):
        sqs.create_queue(QueueName=q)
    iam = sess.client("iam")
    trust = json.dumps({"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Service": "ec2.amazonaws.com"}, "Action": "sts:AssumeRole"}]})
    for r in ("gamescope-worker", "gamescope-ingest"):
        iam.create_role(RoleName=r, AssumeRolePolicyDocument=trust)
        iam.create_instance_profile(InstanceProfileName=r)
    env = models.Environment(name="t", region="us-east-1", bucket="gamescope-test", auth_mode="profile",
                             worker_role="gamescope-worker", ingest_role="gamescope-ingest", asg_name="gamescope-fleet",
                             launch_template="gamescope-worker")
    r = envcheck.run_checks(env, sess)
    st = {i["key"]: i["state"] for i in r["items"]}
    assert st["bucket"] == "ok" and st["queue_camera"] == "ok" and st["worker_role"] == "ok"
    assert st["signin"] == "warn" and st["secrets_access"] == "warn" and st["session_manager"] == "warn"
    assert env.queue_fuse.endswith("/gamescope-fuse")                       # the check fills the URLs in
    envcheck.fix_secrets_access(env, sess)
    envcheck.fix_session_manager(env, sess)
    st = {i["key"]: i["state"] for i in envcheck.run_checks(env, sess)["items"]}
    assert st["secrets_access"] == "ok" and st["session_manager"] == "ok"
