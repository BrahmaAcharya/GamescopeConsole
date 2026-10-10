"""eve, 10 Oct -- the first live copy through the app: the box hold + "Shut it down" (a stop note), the disk floor from
the machine image, a fresh log per launch (the sync judged a new box by the last one's EXIT), the refusal in words."""
import datetime as dt
import json
import shutil
import subprocess
from types import SimpleNamespace

import boto3
import pytest
from moto import mock_aws

from gsconsole.services import boxes, fleet


def _env(image_id="ami-x"):
    return SimpleNamespace(region="us-east-1", bucket="gamescope-test", store_prefix="matches", image_id=image_id,
                           ingest_role="gamescope-ingest", security_group="gamescope-ssh", key_name=None,
                           queue_camera=None, queue_fuse=None)


def test_a_failed_box_holds_and_polls_for_its_stop_note():
    env = _env()
    sh = fleet.after_bash(env, "eve", "copy", keep=False)
    assert "shutdown -h now; else" in sh                                   # done -> off at once
    assert f"shutdown -h +{fleet.HOLD_MIN}" in sh                          # failed -> the hold
    assert "--key \"matches/eve/boxes/stop-$IID\"" in sh                   # ... ended early by the note
    assert "X-aws-ec2-metadata-token" in sh                                # IMDSv2 (HttpTokens required)
    assert fleet.after_bash(env, "eve", "copy", keep=True) == "echo 'copy box kept running'"
    bash = shutil.which("bash")
    if bash:                                                               # the user-data's tail parses
        r = subprocess.run([bash, "-n"], input="rc=1\n" + sh + "\n", capture_output=True, text=True)
        assert r.returncode == 0, r.stderr


def test_a_launch_never_asks_for_less_disk_than_the_image_holds():
    class Ec2:
        calls = 0

        def describe_images(self, ImageIds):
            Ec2.calls += 1
            return {"Images": [{"RootDeviceName": "/dev/sda1", "BlockDeviceMappings": [
                {"DeviceName": "/dev/sdb", "Ebs": {"VolumeSize": 900}},
                {"DeviceName": "/dev/sda1", "Ebs": {"VolumeSize": 120, "SnapshotId": "snap-07dc86b41fcb04a1d"}}]}]}
    fleet._ROOT_GB.clear()
    assert fleet.image_root_gb(Ec2(), "ami-eve") == 120
    assert fleet.image_root_gb(Ec2(), "ami-eve") == 120 and Ec2.calls == 1           # cached per image

    class Broken:
        def describe_images(self, ImageIds):
            raise RuntimeError("no permission")
    assert fleet.image_root_gb(Broken(), "ami-other") is None


def _aws_world():
    ec2 = boto3.client("ec2", region_name="us-east-1")
    image = ec2.describe_images(Owners=["amazon"])["Images"][0]["ImageId"]
    ec2.create_security_group(GroupName="gamescope-ssh", Description="t")
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket="gamescope-test")
    boto3.client("iam", region_name="us-east-1").create_instance_profile(InstanceProfileName="gamescope-ingest")
    return ec2, s3, image


@mock_aws
def test_a_launch_tags_the_box_starts_a_fresh_log_and_the_sync_no_longer_reads_the_last_exit(tmp_db):
    from gsconsole import db, models
    from gsconsole.services import sync
    ec2, s3, image = _aws_world()
    env = _env(image)
    sess = boto3.Session(region_name="us-east-1")
    s3.put_object(Bucket="gamescope-test", Key="matches/eve/ingest/ingest.log",
                  Body=b"[ingest 14:43:42] source credential (Secrets Manager)\n[ingest 14:43:42] EXIT 255\n")
    r = fleet.launch_box_mode(env, sess, "eve", {"mode": "copy", "cams": {}}, push=False)
    iid = r["instance_id"]
    inst = ec2.describe_instances(InstanceIds=[iid])["Reservations"][0]["Instances"][0]
    tags = {t["Key"]: t["Value"] for t in inst["Tags"]}
    assert tags["Name"] == "gamescope-ingest" and tags[fleet.STOP_TAG] == "1" and tags[fleet.MATCH_TAG] == "eve"
    new = s3.get_object(Bucket="gamescope-test", Key="matches/eve/ingest/ingest.log")["Body"].read().decode()
    assert f"launched box {iid}" in new and "EXIT" not in new
    kept = s3.get_object(Bucket="gamescope-test", Key=r["previous_log"])["Body"].read().decode()
    assert "EXIT 255" in kept and r["previous_log"].startswith("matches/eve/ingest/ingest-")
    with db.session() as s:
        run = models.Run(game_id=1, kind="ingest", match="eve", label="Copy footage", state="running", instance_id=iid,
                         params={"mode": "copy"})
        s.add(models.Game(id=1, slug="eve", name="Everton"))
        s.add(run)
        s.flush()
        sync.sync_box_run(s, run, _Store(s3), ec2)
        assert run.state == "running" and run.error is None               # was: failed by the last box's EXIT 255


class _Store:
    def __init__(self, s3):
        self.s3 = s3

    def get_bytes(self, key):
        try:
            return self.s3.get_object(Bucket="gamescope-test", Key=f"matches/{key}")["Body"].read()
        except Exception:          # noqa: BLE001
            return None


@mock_aws
def test_a_second_launch_is_refused_in_words_that_name_the_box_its_run_and_what_to_do(tmp_db):
    from gsconsole import db, models
    ec2, s3, image = _aws_world()
    env = _env(image)
    sess = boto3.Session(region_name="us-east-1")
    first = fleet.launch_box_mode(env, sess, "eve", {"mode": "copy", "cams": {}}, push=False)["instance_id"]
    with pytest.raises(fleet.BoxBusy) as ei:
        fleet.launch_box_mode(env, sess, "eve", {"mode": "sample", "cams": {}}, push=False)
    assert ei.value.ids == [first]
    with db.session() as s:
        s.add(models.Game(id=1, slug="eve", name="Everton"))
        s.add(models.Run(id=7, game_id=1, kind="ingest", match="eve", label="Copy footage", state="failed",
                         instance_id=first, ended_at=dt.datetime(2026, 10, 10, 14, 57, 19, tzinfo=dt.timezone.utc)))
        s.flush()
        msg = boxes.explain(s, ec2, ei.value)
    assert first in msg and "Copy footage #7 (eve)" in msg
    assert "failed at 14:57 UTC" in msg and "until about 15:42 UTC" in msg
    assert "shut it down on the Copy or Calibration page" in msg
    assert boxes.explain(None, ec2, ValueError("plain")) == "plain"


@mock_aws
def test_shut_it_down_leaves_the_stop_note_and_refuses_a_working_box_or_an_old_one(signed_in):
    from gsconsole import db, models
    c = signed_in
    ec2, s3, image = _aws_world()
    with db.session() as s:
        env = s.query(models.Environment).first()
        env.image_id, env.region, env.security_group = image, "us-east-1", "gamescope-ssh"
        s.add(models.Game(slug="eve", name="Everton", environment_id=env.id))
        envd = SimpleNamespace(**{k: getattr(env, k) for k in ("region", "bucket", "store_prefix", "image_id",
                                                               "ingest_role", "security_group", "key_name",
                                                               "queue_camera", "queue_fuse")})
    sess = boto3.Session(region_name="us-east-1")
    held = fleet.launch_box_mode(envd, sess, "eve", {"mode": "copy", "cams": {}}, push=False)["instance_id"]
    with db.session() as s:
        g = s.query(models.Game).filter_by(slug="eve").one()
        s.add(models.Run(game_id=g.id, kind="ingest", match="eve", label="Copy footage", state="running",
                         instance_id=held))
    listed = c.get("/api/games/eve/boxes").json()["boxes"]
    assert [b["id"] for b in listed] == [held] and listed[0]["stoppable"] and listed[0]["run"]["state"] == "running"
    r = c.post(f"/api/games/eve/boxes/{held}/stop")
    assert r.status_code == 409 and "still working" in r.json()["detail"]     # a working box ends itself
    with db.session() as s:
        run = s.query(models.Run).filter_by(instance_id=held).one()
        run.state, run.ended_at = "failed", models.now()
    r = c.post(f"/api/games/eve/boxes/{held}/stop")
    assert r.status_code == 200, r.text
    note = json.loads(s3.get_object(Bucket="gamescope-test", Key=f"matches/eve/boxes/stop-{held}")["Body"].read())
    assert note["by"].endswith("user/tester")
    b = c.get("/api/games/eve/boxes").json()["boxes"][0]
    assert b["run"]["stop_requested"] and b["run"]["hold_until"]
    # a box launched before the stop note existed (no tag): the terminal command, never a silent note
    old = ec2.run_instances(ImageId=image, MinCount=1, MaxCount=1, TagSpecifications=[
        {"ResourceType": "instance", "Tags": [{"Key": "Name", "Value": "gamescope-ingest"}]}])["Instances"][0]["InstanceId"]
    r = c.post(f"/api/games/eve/boxes/{old}/stop")
    assert r.status_code == 409 and f"aws ec2 terminate-instances --instance-ids {old}" in r.json()["detail"]
    assert c.post("/api/games/eve/boxes/i-nope/stop").status_code == 409
