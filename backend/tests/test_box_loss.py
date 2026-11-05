"""eve2s2-33: A LOST BOX, THE CONSOLE'S SIDE, against moto. eve2f's h2aw06 read "running" 37 minutes after its last heartbeat with no box
in the fleet, its Retry would have dropped the re-run number and run nothing, and its message was bound for a dead-letter queue nobody
could see. Pins: lost on the board, not counted as running, Retry carrying the re-run in the pipeline's own shapes, Down clearing the
protection, Start stopping zone rebalancing, the dead letters listed, sent back and discarded."""
import datetime as dt
import json

import boto3
import pytest
from moto import mock_aws


def _ago(seconds: int) -> str:
    return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=seconds)).isoformat(timespec="seconds")


@pytest.fixture()
def hub(signed_in):
    with mock_aws():
        c = signed_in
        from gsconsole import db, models
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="gamescope-test")
        sqs = boto3.client("sqs", region_name="us-east-1")
        qs = {k: sqs.create_queue(QueueName=f"gamescope-{k}")["QueueUrl"] for k in ("camera", "fuse", "dlq")}
        plan = {"match": "g1", "reference": "camera_01", "offsets": {"camera_01": 0},
                "windows": [{"name": "g1_h1w01", "half": "h1", "index": 1, "ref_start": 1000, "frames": 900,
                             "cams": {"camera_01": {"status": "ok"}}}], "units": []}
        s3.put_object(Bucket="gamescope-test", Key="matches/g1/plan.json", Body=json.dumps(plan).encode())
        with db.session() as s:
            env = s.query(models.Environment).first()
            env.queue_camera, env.queue_fuse, env.queue_dlq = qs["camera"], qs["fuse"], qs["dlq"]
            s.add(models.Game(slug="g1", name="Test game", environment_id=env.id, plan=plan))
        yield dict(c=c, s3=s3, sqs=sqs, qs=qs)


def _rerun(h, from_step="9b3") -> int:
    r = h["c"].post("/api/games/g1/rerun", json={"from_step": from_step, "push_code": False})
    assert r.status_code == 200, r.text
    h["sqs"].purge_queue(QueueUrl=h["qs"]["fuse"])
    h["sqs"].purge_queue(QueueUrl=h["qs"]["camera"])
    return r.json()["run"]["id"]


def _status(h, uid, **st):
    h["s3"].put_object(Bucket="gamescope-test", Key=f"matches/g1/units/{uid}/status.json", Body=json.dumps(st).encode())


def _read_status(h, uid):
    return json.loads(h["s3"].get_object(Bucket="gamescope-test", Key=f"matches/g1/units/{uid}/status.json")["Body"].read())


def _sent(h, q="fuse"):
    ms = h["sqs"].receive_message(QueueUrl=h["qs"][q], MaxNumberOfMessages=10).get("Messages") or []
    return [json.loads(m["Body"]) for m in ms]


def _fusion(h):
    assert h["c"].post("/api/games/g1/sync").status_code == 200
    return h["c"].get("/api/games/g1/monitor").json()["process"]


def test_a_dead_box_reads_lost_and_counts_as_no_box(hub):
    rid = _rerun(hub)
    _status(hub, f"fuse/g1_h1w01@r{rid}", state="running", instance="i-dead", heartbeat=_ago(600), started=_ago(700))
    p = _fusion(hub)
    fu = p["windows"][0]["fusion"]
    assert fu["state"] == "lost" and p["windows"][0]["state"] == "lost" and fu["late"]
    assert p["boxes"] == [] and p["eta"]["boxes"] == 0 and p["totals"]["lost"] == 1
    assert p["state"] == "running"


def test_a_live_box_stays_running(hub):
    rid = _rerun(hub)
    _status(hub, f"fuse/g1_h1w01@r{rid}", state="running", instance="i-live", heartbeat=_ago(100), started=_ago(700))
    p = _fusion(hub)
    assert p["windows"][0]["fusion"]["state"] == "running" and p["boxes"] == ["i-live"]


def test_a_status_with_no_heartbeat_says_nothing_about_its_box():
    from gsconsole.services import sync
    assert not sync.box_lost({"state": "running", "started": "2026-01-01T00:00:00+00:00"})
    assert not sync.box_lost({"state": "done", "heartbeat": "2026-01-01T00:00:00+00:00"})
    assert sync.box_lost({"state": "running", "heartbeat": "2026-01-01T00:00:00+00:00"})


def test_retry_keeps_the_re_run_number_and_the_worker_would_run_it(hub):
    from gsconsole import cv
    rid = _rerun(hub)
    uid = f"fuse/g1_h1w01@r{rid}"
    _status(hub, uid, state="running", instance="i-dead", heartbeat=_ago(600), last_ckpt_step="9f")
    fu = _fusion(hub)["windows"][0]["fusion"]
    r = hub["c"].post(f"/api/units/{fu['id']}/retry")
    assert r.status_code == 200, r.text
    body = _sent(hub)[0]
    assert body == {"match": "g1", "kind": "fusion", "window": "g1_h1w01", "rerun": {"id": rid, "from_step": "9b3"}}
    assert cv.mod("match_worker").unit_key(body) == uid                         # the re-run's unit, not the finished original


def test_retry_says_queued_until_a_box_claims_it(hub):
    rid = _rerun(hub)
    uid = f"fuse/g1_h1w01@r{rid}"
    _status(hub, uid, state="running", instance="i-dead", heartbeat=_ago(600), last_ckpt_step="9f")
    fu = _fusion(hub)["windows"][0]["fusion"]
    assert hub["c"].post(f"/api/units/{fu['id']}/retry").status_code == 200
    st = _read_status(hub, uid)
    assert st["state"] == "queued" and st["instance"] == "" and st["last_ckpt_step"] == "9f"
    assert _fusion(hub)["windows"][0]["fusion"]["state"] == "queued"


def test_retry_refuses_a_box_that_came_back(hub):
    rid = _rerun(hub)
    uid = f"fuse/g1_h1w01@r{rid}"
    _status(hub, uid, state="running", instance="i-dead", heartbeat=_ago(600))
    fu = _fusion(hub)["windows"][0]["fusion"]
    _status(hub, uid, state="running", instance="i-back", heartbeat=_ago(5))
    r = hub["c"].post(f"/api/units/{fu['id']}/retry")
    assert r.status_code == 409 and "come back" in r.json()["detail"] and _sent(hub) == []


def test_retry_of_a_fusion_unit_in_a_camera_re_run_carries_the_camera_step(hub):
    rid = _rerun(hub, from_step="9c")
    uid = f"fuse/g1_h1w01@r{rid}"
    _status(hub, uid, state="failed", instance="i-x")
    fu = _fusion(hub)["windows"][0]["fusion"]
    assert hub["c"].post(f"/api/units/{fu['id']}/retry").status_code == 200
    assert _sent(hub)[0]["rerun"] == {"id": rid, "from_step": "9a", "cams_rerun": True, "cam_from": "9c"}


def test_retry_of_a_camera_unit_in_a_re_run(hub):
    rid = _rerun(hub, from_step="9c")
    _status(hub, f"cam/g1_h1w01/camera_01@r{rid}", state="interrupted", instance="i-x")
    cam = _fusion(hub)["windows"][0]["cams"][0]
    assert hub["c"].post(f"/api/units/{cam['id']}/retry").status_code == 200
    assert _sent(hub, "camera")[0] == {"match": "g1", "kind": "camera", "window": "g1_h1w01", "cam": "camera_01",
                                       "rerun": {"id": rid, "from_step": "9c"}}


def test_retry_of_a_data_unit_in_a_re_run(hub):
    rid = _rerun(hub)
    _status(hub, f"data/h1@r{rid}", state="running", instance="i-dead", heartbeat=_ago(600))
    d = _fusion(hub)["data"][0]
    assert d["state"] == "lost"
    assert hub["c"].post(f"/api/units/{d['id']}/retry").status_code == 200
    body = _sent(hub)[0]
    assert body["kind"] == "data" and body["window"] == "h1" and body["rerun"] == {"id": rid} and body["version"] == 1


def test_a_plain_run_retries_as_it_always_did():
    from types import SimpleNamespace as N

    from gsconsole.api.monitor import rerun_of
    assert rerun_of(N(kind="process", id=5, from_step=None), N(kind="fusion")) is None


def _dead(h, body):
    return h["sqs"].send_message(QueueUrl=h["qs"]["dlq"], MessageBody=json.dumps(body))["MessageId"]


def test_the_dead_letters_are_listed_and_a_look_takes_nothing(hub):
    a = _dead(hub, {"match": "g1", "kind": "fusion", "window": "g1_h1w01", "rerun": {"id": 81, "from_step": "9b3"}})
    r = hub["c"].get("/api/fleet/dead-letters").json()
    assert [x["id"] for x in r["letters"]] == [a]
    row = r["letters"][0]
    assert row["uid"] == "fuse/g1_h1w01@r81" and row["rerun"] == 81 and row["match"] == "g1" and not row["done"]
    assert [x["id"] for x in hub["c"].get("/api/fleet/dead-letters").json()["letters"]] == [a]       # still there


def test_a_letter_whose_unit_finished_since_is_marked(hub):
    _dead(hub, {"match": "g1", "kind": "fusion", "window": "g1_h1w01", "rerun": {"id": 81, "from_step": "9b3"}})
    hub["s3"].put_object(Bucket="gamescope-test", Key="matches/g1/units/fuse/g1_h1w01@r81/done.json", Body=b"{}")
    assert hub["c"].get("/api/fleet/dead-letters").json()["letters"][0]["done"]


def test_sending_a_letter_back_is_a_fresh_message_with_a_full_budget(hub):
    a = _dead(hub, {"match": "g1", "kind": "fusion", "window": "g1_h1w01", "lost": 3, "rerun": {"id": 81, "from_step": "9b3"}})
    other = _dead(hub, {"match": "g1", "kind": "camera", "window": "g1_h1w01", "cam": "camera_01"})
    r = hub["c"].post(f"/api/fleet/dead-letters/{a}/resend")
    assert r.status_code == 200, r.text
    assert _sent(hub) == [{"match": "g1", "kind": "fusion", "window": "g1_h1w01", "rerun": {"id": 81, "from_step": "9b3"}}]
    assert [x["id"] for x in hub["c"].get("/api/fleet/dead-letters").json()["letters"]] == [other]   # the other one went back
    assert hub["c"].post(f"/api/fleet/dead-letters/{other}/resend").status_code == 200
    assert _sent(hub, "camera")[0]["cam"] == "camera_01"
    assert hub["c"].get("/api/fleet/dead-letters").json()["letters"] == []


def test_a_letter_can_be_discarded_and_a_stale_id_is_refused(hub):
    a = _dead(hub, {"match": "g1", "kind": "fusion", "window": "g1_h1w01"})
    assert hub["c"].post(f"/api/fleet/dead-letters/{a}/discard").status_code == 200
    assert hub["c"].get("/api/fleet/dead-letters").json()["letters"] == []
    assert hub["c"].post(f"/api/fleet/dead-letters/{a}/resend").status_code == 409


def test_a_letter_that_is_no_unit_cannot_be_sent_back(hub):
    a = hub["sqs"].send_message(QueueUrl=hub["qs"]["dlq"], MessageBody="not json")["MessageId"]
    row = hub["c"].get("/api/fleet/dead-letters").json()["letters"][0]
    assert row["id"] == a and row["uid"] is None
    assert hub["c"].post(f"/api/fleet/dead-letters/{a}/resend").status_code == 409
    assert _sent(hub) == []
    assert [x["id"] for x in hub["c"].get("/api/fleet/dead-letters").json()["letters"]] == [a]


class _Env:
    asg_name, region, max_boxes, launch_template, worker_types = "gamescope-fleet", "us-east-1", 48, "gamescope-worker", ["g6.2xlarge"]
    queue_camera = queue_fuse = queue_dlq = None


def _group(n=2):
    ec2 = boto3.client("ec2", region_name="us-east-1")
    vpc = ec2.describe_vpcs()["Vpcs"][0]["VpcId"]
    subnet = ec2.describe_subnets(Filters=[{"Name": "vpc-id", "Values": [vpc]}])["Subnets"][0]["SubnetId"]
    ami = ec2.describe_images()["Images"][0]["ImageId"]
    ec2.create_launch_template(LaunchTemplateName="gamescope-worker", LaunchTemplateData={"ImageId": ami, "InstanceType": "g6.2xlarge"})
    asg = boto3.client("autoscaling", region_name="us-east-1")
    asg.create_auto_scaling_group(AutoScalingGroupName="gamescope-fleet", MinSize=0, MaxSize=4, DesiredCapacity=n, VPCZoneIdentifier=subnet,
                                  LaunchTemplate={"LaunchTemplateName": "gamescope-worker", "Version": "$Default"},
                                  NewInstancesProtectedFromScaleIn=True)
    return asg


@mock_aws
def test_down_clears_the_protection_first():
    from gsconsole.services import fleet
    asg = _group()
    before = asg.describe_auto_scaling_groups(AutoScalingGroupNames=["gamescope-fleet"])["AutoScalingGroups"][0]["Instances"]
    assert before and all(i["ProtectedFromScaleIn"] for i in before)
    calls = []
    real = boto3.client("autoscaling", region_name="us-east-1")

    class Spy:
        def __getattr__(self, name):
            def call(**kw):
                calls.append((name, kw))
                return getattr(real, name)(**kw)
            return call

    class Sess:
        def client(self, *_a, **_k):
            return Spy()
    assert fleet.fleet_down(_Env, Sess()) == {"desired": 0}
    names = [c[0] for c in calls]
    assert names.index("set_instance_protection") < names.index("update_auto_scaling_group")
    assert calls[names.index("set_instance_protection")][1]["ProtectedFromScaleIn"] is False


@mock_aws
def test_down_still_stops_the_fleet_when_the_role_cannot_clear_protection():
    from gsconsole.services import fleet
    _group()
    real = boto3.client("autoscaling", region_name="us-east-1")

    class Refusing:
        def __getattr__(self, name):
            return getattr(real, name)

        def set_instance_protection(self, **_k):
            raise PermissionError("AccessDenied")

    class Sess:
        def client(self, *_a, **_k):
            return Refusing()
    r = fleet.fleet_down(_Env, Sess())
    assert r["desired"] == 0 and "finishes it first" in r["note"]
    assert real.describe_auto_scaling_groups(AutoScalingGroupNames=["gamescope-fleet"])["AutoScalingGroups"][0]["DesiredCapacity"] == 0


@mock_aws
def test_start_stops_zone_rebalancing_and_says_so_if_it_cannot():
    from gsconsole.services import fleet
    asg = _group()

    class Sess:
        def client(self, *a, **k):
            return boto3.client(*a, **k)
    assert fleet.no_rebalance(asg, _Env) is None
    g = asg.describe_auto_scaling_groups(AutoScalingGroupNames=["gamescope-fleet"])["AutoScalingGroups"][0]
    assert [p["ProcessName"] for p in g["SuspendedProcesses"]] == ["AZRebalance"]

    class Refusing:
        def suspend_processes(self, **_k):
            raise PermissionError("AccessDenied")
    assert "still on" in fleet.no_rebalance(Refusing(), _Env)
