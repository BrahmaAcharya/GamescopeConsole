"""A phones match by itself (capture-9, services/autopilot.py): from the phones' "finished" to both halves in the app, on moto."""
import json

import boto3
import pytest
from moto import mock_aws
from test_capture import PRE
from test_edge import _aws
from test_phones import FILES, HUB, TEAMS, pytestmark, put, sheet  # noqa: F401

from gsconsole.services import autopilot, capture, phones

H1, H2 = "e31cd761-ba8f-4bff-a750-f5ea8cb36ba2", "e31cd761-ba8f-4bff-a750-f5ea8cb36ba3"


class Match:
    """one session on moto, and the pass the Console makes every 15 s"""

    def __init__(self, c, on=True, finished=True, **doc):
        from gsconsole import auth, db, models
        self.c, self.models, self.db = c, models, db
        self.ec2, self.s3, image = _aws()
        self.s3.create_bucket(Bucket="cap-bucket")
        names = [*FILES, phones.POINTS]
        self.doc = {**TEAMS, "teamSheet": sheet(), "fixtures": {"h1": H1, "h2": H2}, "kickoff": "2026-12-13T14:00:00.000Z", "expectedCameras": 2, "cameras": [
            {"cameraId": k, "cameraNumber": n, "finished": finished, "recordings": [{"runId": r, "state": "complete", "startedAt": "2026-12-13T13:54:47.000Z", "durationS": 7200}]}
            for k, n, r in (("c1", 1, "m_a"), ("c2", 2, "m_b"))], **doc}
        for cam, run in (("c1", "m_a"), ("c2", "m_b")):
            for n in names:
                self.s3.put_object(Bucket="cap-bucket", Key=f"{PRE}{cam}/{run}/{n}", Body=b"abc")
            man = {"cameraId": cam, "runId": run, "files": [{"name": n, "size": 3, "sha256": "x"} for n in names]}
            self.s3.put_object(Bucket="cap-bucket", Key=f"{PRE}{cam}/{run}/manifest.json", Body=json.dumps(man).encode())
        self.send()
        with db.session() as s:
            env = s.query(models.Environment).first()
            env.image_id, env.worker_role, env.region, env.store_prefix, env.security_group = image, "gamescope-worker", "us-east-1", "matches", "gamescope-ssh"
            env.capture_bucket, env.capture_queue, env.auto_phones = "cap-bucket", None, on
        for k in ("CURRENT", "TWOCAM_CURRENT"):
            self.s3.put_object(Bucket=HUB, Key=f"code/{k}", Body=b"code/x.tar")
        boto3.client("iam", region_name="us-east-1").create_instance_profile(InstanceProfileName="gamescope-ingest")
        self.cs = auth.STORE.latest()
        autopilot._after.clear()

    def send(self):
        self.s3.put_object(Bucket="cap-bucket", Key=f"{PRE}session.json", Body=json.dumps(self.doc).encode())

    def tick(self):
        from gsconsole.services import sync
        with self.db.session() as s:
            env = s.query(self.models.Environment).first()
            for g in s.query(self.models.Game).all():
                sync.sync_game(s, g, self.cs.aws("us-east-1"))
            capture.tick(s, env, self.cs.aws("us-east-1"), force_list=True, wait=True)
            return autopilot.tick(s, env, self.cs)

    def told(self):
        return json.loads(self.s3.get_object(Bucket="cap-bucket", Key=f"{PRE}processing.json")["Body"].read())

    def processed(self, m, **res):
        st = {"state": "done", "claim": 1, "instance": "i-1"}
        for uid in ("camera_01/units/prep", "camera_01/units/look", "camera_02/units/prep", "camera_02/units/look", "units/match"):
            put(self.s3, f"{m}/{uid}/status.json", st)
            put(self.s3, f"{m}/{uid}/done.json", {})
        for h in ("h1", "h2"):
            put(self.s3, f"{m}/delivery/zips/{m}_{h}_data_v1.zip", b"z")
            put(self.s3, f"{m}/delivery/proxies/camera_01_{h}.mp4", b"v")
            put(self.s3, f"{m}/delivery/proxies/camera_01_{h}.proof.json", {})
        put(self.s3, f"{m}/delivery/delivery.json", {"source": "phones", "videos": []})
        put(self.s3, f"{m}/edge/result.json", {"ok": True, "held": [], "look_at": [], "seconds": 9, "files": {}, **res})

    def uploaded(self, m, half, fixture):
        """what the delivery box leaves: a receipt for every file; then it is gone"""
        put(self.s3, f"{m}/delivery/receipts_{fixture}.json", {"fixture": fixture, "done": {k: {"at": "x", "data": {}} for k in (f"video:camera_01_{half}.mp4", f"zip:{m}_{half}_data_v1.zip")}})
        with self.db.session() as s:
            for r in s.query(self.models.Run).filter_by(kind="deliver", state="running"):
                r.state = "done"
                if half == "h1":
                    self.gone = r.instance_id


@mock_aws
def test_from_the_last_upload_to_both_halves_in_the_app(signed_in):
    M = Match(signed_in)
    did = M.tick()                                                                              # its game, the copy and the boxes in one pass
    assert len(did) == 1 and "started" in did[0]
    m = did[0].split(":")[0]
    assert M.told()["state"] == "running" and M.told()["detail"] == "Being analysed"
    assert M.tick() == []                                                                       # at work: nothing to do
    M.processed(m)
    assert M.tick() == [f"{m}: h1 is being uploaded"]
    assert M.told()["detail"] == "Analysed; going into the app"
    assert M.tick() == []                                                                       # one upload at a time
    M.uploaded(m, "h1", H1)
    assert M.tick() == []                                                                       # its box is still shutting down
    M.ec2.terminate_instances(InstanceIds=[M.gone])
    assert M.tick() == [f"{m}: h2 is being uploaded"]
    M.uploaded(m, "h2", H2)
    assert M.tick() == [f"{m}: both halves are in the app"]
    assert M.told()["state"] == "done" and M.tick() == []
    ds = M.c.get(f"/api/games/{m}/delivery").json()["deliveries"]
    assert sorted((d["half"], d["fixture_id"], d["state"]) for d in ds) == [("h1", H1, "done"), ("h2", H2, "done")]
    ud = [M.ec2.describe_instance_attribute(InstanceId=i["InstanceId"], Attribute="userData") for r in M.ec2.describe_instances()["Reservations"] for i in r["Instances"]]
    import base64
    ud = [base64.b64decode(u["UserData"]["Value"]).decode() for u in ud]
    assert sum(f"deliver_box.sh {m} {HUB} us-east-1 upload {H1}" in u for u in ud) == 1 and sum(f"upload {H2}" in u for u in ud) == 1


@mock_aws
def test_no_sheet_waits_and_goes_on_when_it_comes(signed_in):
    M = Match(signed_in, teamSheet=None)
    assert M.tick() == [] and M.tick() == []
    assert M.told()["state"] == "waiting" and "no team sheet" in M.told()["detail"]
    m = M.c.get("/api/capture/sessions").json()["sessions"][0]["game"]
    M.c.put(f"/api/games/{m}/phones/extras", json={"teamSheet": sheet()})                       # from the app, or typed here: the same
    assert "started" in M.tick()[0]


@mock_aws
def test_a_held_match_is_never_sent(signed_in):
    M = Match(signed_in)
    m = M.tick()[0].split(":")[0]
    M.processed(m, ok=False, held=["first half: the ball is seen only 4 % of the time"])
    assert M.tick() == [] and M.tick() == []
    assert M.told()["state"] == "running" and "Held for a person" in M.told()["detail"] and "4 %" in M.told()["detail"]
    assert M.c.get(f"/api/games/{m}/delivery").json()["deliveries"] == []


@mock_aws
def test_a_half_without_a_fixture_waits(signed_in):
    M = Match(signed_in, fixtures={"h2": H2})
    m = M.tick()[0].split(":")[0]
    M.processed(m)
    assert M.tick() == [f"{m}: h2 is being uploaded"]
    M.uploaded(m, "h2", H2)
    assert M.tick() == [] and "fixture of the first half" in M.told()["detail"]


@mock_aws
def test_off_means_off(signed_in):
    M = Match(signed_in, on=False)
    assert M.tick() == [] and M.tick() == []
    assert M.c.get("/api/capture/sessions").json()["environments"][0]["auto"] is False
    assert M.c.put("/api/capture/auto", json={"on": True}).json() == {"auto": True}
    assert "started" in M.tick()[0]


@mock_aws
def test_a_refusal_is_said_and_tried_again_later(signed_in, monkeypatch):
    from gsconsole.services import edge
    M = Match(signed_in)

    def no(*a, **k):
        raise RuntimeError("no room for any box")
    real = edge.launch
    monkeypatch.setattr(edge, "launch", no)
    assert M.tick() == []
    assert "no room" in M.c.get("/api/capture/sessions").json()["sessions"][0]["error"]
    monkeypatch.setattr(edge, "launch", real)
    assert M.tick() == []                                                                       # not at once
    autopilot._after.clear()
    assert "started" in M.tick()[0]
    assert M.c.get("/api/capture/sessions").json()["sessions"][0]["error"] is None
