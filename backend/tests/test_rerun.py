"""A re-run end to end against moto (S3 + SQS): preview, start, the queued message, the spec in the hub, the monitor."""
import json

import boto3
from moto import mock_aws


@mock_aws
def test_rerun_from_a_step_queues_the_right_units_and_the_monitor_follows(signed_in):
    c = signed_in
    from gsconsole import db, models
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket="gamescope-test")
    sqs = boto3.client("sqs", region_name="us-east-1")
    qc = sqs.create_queue(QueueName="gamescope-camera")["QueueUrl"]
    qf = sqs.create_queue(QueueName="gamescope-fuse")["QueueUrl"]
    plan = {"match": "g1", "reference": "camera_01", "offsets": {"camera_01": 0, "camera_02": 5},
            "windows": [{"name": f"g1_h1w0{i}", "half": "h1", "index": i, "ref_start": 1000 * i, "frames": 900,
                         "cams": {"camera_01": {"status": "ok"}, "camera_02": {"status": "ok"}}} for i in (1, 2)],
            "units": []}
    s3.put_object(Bucket="gamescope-test", Key="matches/g1/plan.json", Body=json.dumps(plan).encode())
    with db.session() as s:
        env = s.query(models.Environment).first()
        env.queue_camera, env.queue_fuse = qc, qf
        g = models.Game(slug="g1", name="Test game", environment_id=env.id, plan=plan)
        s.add(g)
        s.flush()
        s.add(models.ReviewMark(game_id=g.id, match="g1", card="h1:class:1", piece="0", verdict="number", team="blue",
                                number="7", window="g1_h1w01", camera="camera_01", track_id=4, master_frame=120))
    pv = c.post("/api/games/g1/rerun/preview", json={"from_step": "9h", "windows": ["g1_h1w01"]}).json()
    assert pv["supported"] and [u["uid"] for u in pv["units"]] == ["fuse/g1_h1w01"]
    assert pv["marks"] == {"g1_h1w01": 1} and pv["steps"] == [{"code": "9h", "name": "Name every player"}]
    r = c.post("/api/games/g1/rerun", json={"from_step": "9h", "windows": ["g1_h1w01"], "push_code": False})
    assert r.status_code == 200, r.text
    rid = r.json()["run"]["id"]
    assert r.json()["messages"] == 1
    msgs = sqs.receive_message(QueueUrl=qf, MaxNumberOfMessages=10)["Messages"]
    body = json.loads(msgs[0]["Body"])
    assert body == {"match": "g1", "kind": "fusion", "window": "g1_h1w01", "rerun": {"id": rid, "from_step": "9h"}}
    spec = json.loads(s3.get_object(Bucket="gamescope-test", Key=f"matches/g1/reruns/r{rid}/rerun.json")["Body"].read())
    assert spec["windows"] == ["g1_h1w01"] and spec["from_step"] == "9h"
    labels = json.loads(s3.get_object(Bucket="gamescope-test",
                                      Key=f"matches/g1/reruns/r{rid}/marks/g1_h1w01/hitl_labels.json")["Body"].read())
    assert labels["labels"][0]["number"] == "7" and labels["labels"][0]["frame"] == 120
    # the box reports the unit running
    s3.put_object(Bucket="gamescope-test", Key=f"matches/g1/units/fuse/g1_h1w01@r{rid}/status.json",
                  Body=json.dumps({"state": "running", "started": "2026-10-01T10:00:00+00:00", "itype": "g6.2xlarge",
                                   "instance": "i-1", "step": "STEP 9h [cpu] era chain"}).encode())
    s3.put_object(Bucket="gamescope-test", Key=f"matches/g1/units/fuse/g1_h1w01@r{rid}/log.txt",
                  Body=b"[2026-10-01 10:01:00] STEP 9h [cpu] era chain (missing)\n")
    assert c.post("/api/games/g1/sync").status_code == 200
    mon = c.get("/api/games/g1/monitor").json()["process"]
    assert mon["run"]["kind"] == "rerun" and mon["state"] == "running"
    assert [w["name"] for w in mon["windows"]] == ["g1_h1w01"]                     # only the re-run window
    fu = mon["windows"][0]["fusion"]
    assert fu["uid"] == f"fuse/g1_h1w01@r{rid}" and fu["current_step"] == "9h" and fu["state"] == "running"
    assert [d["uid"] for d in mon["data"]] == [f"data/h1@r{rid}"]
    acts = {a["action"] for a in c.get("/api/games/g1/activity").json()}
    assert "rerun.start" in acts
