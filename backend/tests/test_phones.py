"""A match of several phones from one click (capture-8, services/phones.py): what is missing is said, the file the boxes read, the
boxes in mode "match", the units of every phone read back, the result -- through the API on moto (no AWS)."""
import base64
import json

import boto3
import pytest
from moto import mock_aws

from gsconsole import config
from gsconsole.services import capture, phones

from test_capture import PRE
from test_edge import _aws

pytestmark = pytest.mark.skipif(config.twocam_repo() is None or not (config.twocam_repo() / "join" / "session.py").exists(), reason="no CV-TwoCamera checkout")
HUB = "gamescope-test"
FILES = ("mosaic.mp4", "coords.jsonl", "proxy.mp4", "meta.json", "calib_4k.mp4")


def sheet(first=1):
    one = lambda gk: {"goalkeeperColour": gk, "players": [{"number": n, "name": f"P{n}", "starts": n <= 11, "goalkeeper": n == first} for n in range(1, 15)]}    # noqa: E731
    return {"home": one("#6a3fa0"), "away": one("#f08020")}


TEAMS = {"home": {"name": "Riverside", "colours": ["#1b4fa0", "#ffffff"]}, "away": {"name": "Northfield", "colours": ["#c8102e"]}}


def cams(files, runs=("m_a",)):
    return [{"camera": f"camera_0{i}", "recordings": [{"run": r, "usable": True, "duration_s": d, "files": [{"name": n} for n in files]}
                                                      for r, d in zip(runs, (7200, 1800))]} for i in (1, 2)]


def test_what_is_missing_is_said():
    doc, bad, _ = phones.match_doc("m1", {}, cams(FILES), {}, {})
    said = "; ".join(bad)
    assert "home: no team sheet" in said and "away: no shirt colour" in said and "camera_01: no pitch points" in said
    _, bad, _ = phones.match_doc("m1", {**TEAMS, "teamSheet": sheet()}, cams([*FILES, phones.POINTS], ("m_a", "m_b")), {}, {})
    assert len(bad) == 2 and "in 2 parts" in bad[0]
    few = sheet(); few["away"]["players"][3]["starts"] = False
    assert phones.match_doc("m1", {**TEAMS, "teamSheet": few}, cams([*FILES, phones.POINTS]), {}, {})[1] == ["Northfield: 10 players start, not 11"]


def test_the_file_the_boxes_read():
    doc, bad, write = phones.match_doc("m1", {**TEAMS, "teamSheet": sheet()}, cams([*FILES, phones.POINTS]), {"points": {"camera_01": {"points": []}}}, {"occlusion": []})
    assert bad == [] and write == {}                                                  # the app's own points win
    assert doc["phones"]["camera_02"] == {"mosaic": "source/camera_02/m_a/mosaic.mp4", "coords": "source/camera_02/m_a/coords.jsonl", "proxy": "source/camera_02/m_a/proxy.mp4",
                                          "calib": "source/camera_02/m_a/calib_4k.mp4", "meta": "source/camera_02/m_a/meta.json", "points": "source/camera_02/m_a/pitch_points.json"}
    assert doc["shirts"] == {"home": "#1b4fa0", "away": "#c8102e", "keepers": ["#6a3fa0", "#f08020"]} and doc["sheet"]["blue"]["start"] == list(range(1, 12))


def put(s3, key, v):
    s3.put_object(Bucket=HUB, Key=f"matches/{key}", Body=v if isinstance(v, bytes) else v.encode() if isinstance(v, str) else json.dumps(v).encode())


@mock_aws
def test_a_match_from_one_click_to_its_result(signed_in):
    from gsconsole import db, models
    from gsconsole.services import sync
    c = signed_in
    ec2, s3, image = _aws()
    s3.create_bucket(Bucket="cap-bucket")
    pre = PRE.replace("capture/", "capture-test/", 1)
    man = lambda cam, run: {"cameraId": cam, "runId": run, "files": [{"name": n, "size": 3, "sha256": "x"} for n in FILES]}            # noqa: E731
    for cam, run in (("c1", "m_a"), ("c2", "m_b")):
        for n in FILES:
            s3.put_object(Bucket="cap-bucket", Key=f"{pre}{cam}/{run}/{n}", Body=b"abc")
        s3.put_object(Bucket="cap-bucket", Key=f"{pre}{cam}/{run}/manifest.json", Body=json.dumps(man(cam, run)).encode())
    s3.put_object(Bucket="cap-bucket", Key=f"{pre}session.json", Body=json.dumps({**TEAMS, "kickoff": "2026-12-12T14:00:00.000Z", "expectedCameras": None, "cameras": [
        {"cameraId": k, "cameraNumber": n, "finished": False, "recordings": [{"runId": r, "state": "complete", "startedAt": "2026-12-12T13:54:47.000Z", "durationS": 7200}]}
        for k, n, r in (("c1", 1, "m_a"), ("c2", 2, "m_b"))]}).encode())
    with db.session() as s:
        env = s.query(models.Environment).first()
        env.image_id, env.worker_role, env.region, env.store_prefix, env.security_group = image, "gamescope-worker", "us-east-1", "matches", "gamescope-ssh"
        env.capture_bucket, env.capture_queue = "cap-bucket", None
        capture.tick(s, env, boto3.Session(region_name="us-east-1"), force_list=True)
        sid = s.query(models.CaptureSession).one().id
    assert c.post(f"/api/capture/sessions/{sid}/ready", json={"how": "process_now"}).status_code == 409            # a test upload never by the usual way
    r = c.post(f"/api/capture/sessions/{sid}/ready", json={"how": "try_out"})
    assert r.status_code == 200, r.text
    m = r.json()["game"]
    import time
    for _ in range(200):
        if not capture._copying:
            break
        time.sleep(.05)
    p = json.loads(s3.get_object(Bucket="cap-bucket", Key=f"{pre}processing.json")["Body"].read())
    assert p["detail"].startswith("Test upload")                                                                        # the phones of a test are told nothing new
    g = c.get(f"/api/games/{m}/phones").json()
    assert g["copied"] and len(g["missing"]) == 4 and g["phones"] == []                                                 # two sheets, two phones' points
    r = c.post(f"/api/games/{m}/phones/process", json={"push_code": False})
    assert r.status_code == 409 and "no team sheet" in r.text
    assert c.put(f"/api/games/{m}/phones/extras", json={"sheet": {}}).status_code == 400
    r = c.put(f"/api/games/{m}/phones/extras", json={"teamSheet": sheet(), "points": {k: {"points": [1]} for k in ("camera_01", "camera_02")}})
    assert r.status_code == 200 and r.json()["missing"] == [], r.text
    r = c.post(f"/api/games/{m}/phones/process", json={"boxes": 2, "push_code": False})
    assert r.status_code == 200, r.text
    inst = ec2.describe_instance_attribute(InstanceId=r.json()["instances"][0], Attribute="userData")["UserData"]["Value"]
    assert f"M={m}; MODE=match" in base64.b64decode(inst).decode()
    doc = json.loads(s3.get_object(Bucket=HUB, Key=f"matches/{m}/edge/match.json")["Body"].read())
    assert sorted(doc["phones"]) == ["camera_01", "camera_02"] and doc["rules"]["slow_link"] and doc["phones"]["camera_01"]["points"] == "edge/points/camera_01.json"
    assert json.loads(s3.get_object(Bucket=HUB, Key=f"matches/{m}/edge/points/camera_01.json")["Body"].read()) == {"points": [1]}

    def read():
        with db.session() as s:
            sync.sync_game(s, s.query(models.Game).filter_by(slug=m).one(), boto3.Session(region_name="us-east-1"))
        return c.get(f"/api/games/{m}/phones").json()
    by = lambda d: {u["uid"]: u["state"] for u in d["units"]}                                                           # noqa: E731
    assert by(read()) == {"camera_01/prep": "waiting", "camera_01/look": "waiting", "camera_02/prep": "waiting", "camera_02/look": "waiting", "match": "waiting"}
    done = {"state": "done", "claim": 1, "started": "2026-12-14T10:00:00+00:00", "ended": "2026-12-14T10:08:00+00:00", "instance": "i-1"}
    for k in (1, 2):
        cam = f"camera_0{k}"
        put(s3, f"{m}/{cam}/edge/plan.json", {"kit_fit": True, "halves": [{"name": h, "window": [0, 9], "clip": f"x{h}", "chunks": [{"name": "c01", "frames": [0, 9]}]} for h in ("h1", "h2")]})
        for uid in ("prep", "look", "kit", "edge/h1/c01", "edge/h2/c01", "link/h1", "link/h2"):
            if (k, uid) != (2, "link/h2"):
                put(s3, f"{m}/{cam}/units/{uid}/status.json", done)
                put(s3, f"{m}/{cam}/units/{uid}/done.json", {})
    d = read()
    assert (d["process"]["progress"]["done"], d["process"]["progress"]["units"], d["process"]["state"]) == (13, 15, "running")
    assert by(d)["camera_02/link/h2"] == "waiting" and by(d)["camera_01/edge/h1/c01"] == "done"
    put(s3, f"{m}/camera_02/units/link/h2/status.json", done); put(s3, f"{m}/camera_02/units/link/h2/done.json", {})
    put(s3, f"{m}/units/match/status.json", done); put(s3, f"{m}/units/match/done.json", {})
    put(s3, f"{m}/edge/result.json", {"ok": False, "held": ["half 1: the ball is seen only 4 % of the time"], "look_at": [], "seconds": 900, "files": {"deliver/a.zip": 5}})
    d = read()
    assert d["process"]["state"] == "done" and d["process"]["progress"]["result"]["held"][0].startswith("half 1")
    assert [(f["name"], f["bytes"]) for f in c.get(f"/api/games/{m}/phones/files").json()["files"]] == [("a.zip", 5)]
    st = {x["key"]: x["state"] for x in c.get(f"/api/games/{m}").json()["overview"]["stages"]}
    assert st == {"source": "done", "copy": "done", "process": "done"}
    assert c.post(f"/api/games/{m}/phones/process", json={"push_code": False}).status_code == 409
