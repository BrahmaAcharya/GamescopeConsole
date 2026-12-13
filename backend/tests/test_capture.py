"""The phones' uploads (capture-2, services/capture.py): the keys and the queue's messages, the cameras of a session,
the ready rule, and the journey on moto -- an S3 event in the queue, the session read, its game, the copy into the hub
with its sizes checked, processing.json for the phones; the operator's confirm through the API."""
import datetime as dt
import hashlib
import json
import time

import boto3
from moto import mock_aws

from gsconsole.services import capture

CAP, HUB = "gamescope-capture-123456789012", "gamescope-test"
PRE = "capture/club1/sess0001/"
NOW = dt.datetime(2026, 12, 13, 18, 0, tzinfo=dt.timezone.utc)


def _event(*keys):
    return json.dumps({"Records": [{"eventSource": "aws:s3", "s3": {"bucket": {"name": CAP}, "object": {"key": k}}}
                                   for k in keys]})


def test_keys_and_messages():
    assert capture.prefix_of("capture/club1/sess0001/session.json") == PRE
    assert capture.prefix_of("capture/club1/sess0001/cam1/m_1/manifest.json") == PRE
    assert capture.prefix_of("capture-test/c/s/session.json") == "capture-test/c/s/"
    assert capture.prefix_of("other/c/s/session.json") is None and capture.prefix_of("capture/c/session.json") is None
    assert capture.split_prefix("capture-test/c/s/") == ("c", "s", True)
    assert capture.prefixes_of_message(json.dumps({"Service": "Amazon S3", "Event": "s3:TestEvent"})) == ([], True)
    ps, test = capture.prefixes_of_message(_event("capture/club%201/s1/session.json",
                                                  "capture/club+1/s1/cam/m_1/manifest.json"))
    assert ps == ["capture/club 1/s1/"] and not test                 # S3 encodes the key in its events
    assert capture.prefixes_of_message("not json") == ([], False)
    via_sns = json.dumps({"Type": "Notification", "Message": _event(PRE + "session.json")})
    assert capture.prefixes_of_message(via_sns) == ([PRE], False)


def _rec(run, state="complete", started="2026-12-13T13:58:12Z", **kw):
    return {"runId": run, "state": state, "startedAt": started, "durationS": 5940, "bytesTotal": 30, **kw}


def _man(cam, run, files=("mosaic.mp4", "coords.jsonl", "proxy.mp4", "calib_4k.mp4")):
    return {"manifestVersion": 1, "cameraId": cam, "runId": run,
            "files": [{"name": n, "size": 10, "sha256": "ab" * 32} for n in files]}


def _doc(cams, expected=None):
    d = {"sessionVersion": 1, "sessionId": "sess0001", "fixtureId": None, "source": "quick",
         "home": {"name": "Riverside", "code": "RIV"}, "away": {"name": "Northfield", "code": "NOR"},
         "kickoff": "2026-12-13T14:00:00Z", "cameras": cams}
    if expected is not None:
        d["expectedCameras"] = expected
    return d


def test_the_cameras_are_named_by_their_number_else_by_their_first_recording():
    cams = [{"cameraId": "bbb", "cameraNumber": 2, "recordings": [_rec("m_1", started="2026-12-13T13:00:00Z")]},
            {"cameraId": "aaa", "cameraNumber": 1, "recordings": [_rec("m_2", started="2026-12-13T14:00:00Z")]}]
    got = capture.cameras_of(_doc(cams), {"aaa/m_2": _man("aaa", "m_2")})
    assert [(c["camera"], c["camera_id"]) for c in got] == [("camera_01", "aaa"), ("camera_02", "bbb")]
    assert got[0]["recordings"][0]["usable"] and not got[1]["recordings"][0]["manifest"]
    for c in cams:
        c.pop("cameraNumber")                                    # today's app: no number yet
    got = capture.cameras_of(_doc(cams), {})
    assert [c["camera_id"] for c in got] == ["bbb", "aaa"]       # bbb recorded first
    # a recording without one of the three files waits for a USB copy
    got = capture.cameras_of(_doc(cams), {"bbb/m_1": _man("bbb", "m_1", ("mosaic.mp4", "proxy.mp4"))})
    assert got[0]["recordings"][0]["missing"] == ["coords.jsonl"] and not got[0]["recordings"][0]["usable"]
    # two recordings of one camera (the halves) in the order they started
    cams = [{"cameraId": "a", "recordings": [_rec("m_h2", started="2026-12-13T15:00:00Z"),
                                             _rec("m_h1", started="2026-12-13T14:00:00Z")]}]
    assert [r["run"] for r in capture.cameras_of(_doc(cams), {})[0]["recordings"]] == ["m_h1", "m_h2"]


def test_the_ready_rule():
    two = [{"cameraId": "a", "cameraNumber": 1, "finished": True, "recordings": [_rec("m_1")]},
           {"cameraId": "b", "cameraNumber": 2, "recordings": [_rec("m_2")]}]
    both = {"a/m_1": _man("a", "m_1"), "b/m_2": _man("b", "m_2")}
    assert capture.ready_state(None, {}, None, NOW) == ("waiting", "no session.json yet")
    assert capture.ready_state(_doc([]), {}, None, NOW)[1] == "no recordings registered yet"
    st, what = capture.ready_state(_doc(two, 2), both, NOW, NOW)
    assert st == "waiting" and "waiting 30 min" in what                       # one finished, the other quiet only now
    two[1]["finished"] = True
    assert capture.ready_state(_doc(two, 2), both, NOW, NOW) == ("ready", "2 of 2 cameras finished")
    assert capture.ready_state(_doc(two, 2), {"a/m_1": both["a/m_1"]}, NOW, NOW)[0] == "waiting"  # a manifest not read yet
    two[1]["finished"] = False
    st, what = capture.ready_state(_doc(two, 2), both, NOW - dt.timedelta(minutes=31), NOW)
    assert st == "probable" and "nothing new for 31 min" in what and "(1 of 2 said finished)" in what
    two[1]["recordings"][0]["state"] = "uploading"
    assert capture.ready_state(_doc(two, 2), {"a/m_1": both["a/m_1"]}, NOW - dt.timedelta(hours=3), NOW) == \
        ("waiting", "waiting for camera 2 of 2")
    one = [{"cameraId": "a", "recordings": [_rec("m_1")]}]
    st, what = capture.ready_state(_doc(one), {"a/m_1": both["a/m_1"]}, NOW - dt.timedelta(hours=3), NOW)
    assert st == "waiting" and "needs 2 or more" in what
    assert capture.phone_detail("probable", what) == "Uploaded; waiting for the operator"
    assert capture.phone_detail("waiting", "waiting 12 min for more") == "Waiting for more uploads"


def _setup_aws(with_queue=True):
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket=CAP)
    s3.create_bucket(Bucket=HUB)
    url = boto3.client("sqs", region_name="us-east-1").create_queue(QueueName="gamescope-capture-events")["QueueUrl"] \
        if with_queue else None
    return s3, url


def _upload(s3, cam, run, files=("mosaic.mp4", "coords.jsonl", "proxy.mp4", "meta.json"), lie=None, pre=PRE):
    man = {"manifestVersion": 1, "cameraId": cam, "runId": run, "files": []}
    for n in files:
        body = f"{cam}/{run}/{n}".encode() * 3
        s3.put_object(Bucket=CAP, Key=f"{pre}{cam}/{run}/{n}", Body=body)
        man["files"].append({"name": n, "size": len(body) + (1 if n == lie else 0),
                             "sha256": hashlib.sha256(body).hexdigest()})
    s3.put_object(Bucket=CAP, Key=f"{pre}{cam}/{run}/manifest.json", Body=json.dumps(man).encode())


def _env(s, url):
    from gsconsole import models
    env = s.query(models.Environment).first()
    env.bucket, env.store_prefix, env.region = HUB, "matches", "us-east-1"
    env.capture_bucket, env.capture_queue = CAP, url
    return env


def _session(s3, finished=True, numbers=True, pre=PRE):
    cams = [{"cameraId": c, "phoneName": f"phone {c}", "finished": finished,
             **({"cameraNumber": n} if numbers else {}), "recordings": [_rec(r)]}
            for c, n, r in (("c2", 2, "m_b"), ("c1", 1, "m_a"))]
    s3.put_object(Bucket=CAP, Key=f"{pre}session.json", Body=json.dumps(_doc(cams, 2)).encode())


@mock_aws
def test_an_event_a_ready_session_its_game_and_the_copy(signed_in):
    from gsconsole import db, models
    from gsconsole.services import journey
    s3, url = _setup_aws()
    _upload(s3, "c1", "m_a")
    _upload(s3, "c2", "m_b")
    _session(s3)
    sqs = boto3.client("sqs", region_name="us-east-1")
    sqs.send_message(QueueUrl=url, MessageBody=json.dumps({"Event": "s3:TestEvent"}))
    sqs.send_message(QueueUrl=url, MessageBody=_event(f"{PRE}session.json", f"{PRE}c1/m_a/manifest.json"))
    with db.session() as s:
        env = _env(s, url)
        out = capture.tick(s, env, boto3.Session(region_name="us-east-1"), wait=True)
    assert out["queue"] == {"messages": 2, "test_events": 1, "sessions": [PRE]}
    assert sqs.get_queue_attributes(QueueUrl=url, AttributeNames=["ApproximateNumberOfMessages"])[
        "Attributes"]["ApproximateNumberOfMessages"] == "0"
    with db.session() as s:
        row = s.query(models.CaptureSession).one()
        assert (row.state, row.ready_how, row.detail) == ("ready", "finished", "2 of 2 cameras finished")
        g = s.get(models.Game, row.game_id)
        assert (g.slug, g.role, g.name, str(g.played_on), g.cameras) == \
            ("rivnor1312", "phones", "Riverside v Northfield", "2026-12-13", ["camera_01", "camera_02"])
        run = s.query(models.Run).filter_by(game_id=g.id, kind="capture_copy").one()
        assert run.state == "done" and run.progress["files_done"] == run.progress["files"] == 8, run.error
        files = s.query(models.SourceFile).all()
        assert all(f.copied_at and f.copy_checksum.startswith("sha256:") for f in files)
        assert row.processing["state"] == "queued"
        stages = {x["key"]: x["state"] for x in journey.overview(s, g)["stages"]}
        assert stages["source"] == stages["copy"] == "done" and stages["calibration"] == "todo"
    key = "matches/rivnor1312/source/camera_01/m_a/mosaic.mp4"                 # camera_01 = cameraNumber 1 = c1
    assert s3.get_object(Bucket=HUB, Key=key)["Body"].read() == b"c1/m_a/mosaic.mp4" * 3
    man = json.loads(s3.get_object(Bucket=HUB, Key="matches/rivnor1312/source/copy_manifest.json")["Body"].read())
    assert len(man["files"]) == 8 and man["files"]["camera_02/m_b/proxy.mp4"]["key"].endswith("camera_02/m_b/proxy.mp4")
    proc = json.loads(s3.get_object(Bucket=CAP, Key=f"{PRE}processing.json")["Body"].read())
    assert (proc["state"], proc["detail"]) == ("queued", "Uploaded and checked; waiting for analysis")
    # a second pass changes nothing: one game, the copy not run again
    with db.session() as s:
        capture.tick(s, _env(s, url), boto3.Session(region_name="us-east-1"), force_list=True, wait=True)
        assert s.query(models.Game).filter_by(role="phones").count() == 1
        assert s.query(models.Run).filter_by(kind="capture_copy").count() == 1


@mock_aws
def test_a_size_that_does_not_match_fails_the_copy_and_it_runs_again(signed_in):
    from gsconsole import db, models
    s3, url = _setup_aws(with_queue=False)
    _upload(s3, "c1", "m_a")
    _upload(s3, "c2", "m_b", lie="proxy.mp4")
    _session(s3)
    with db.session() as s:
        capture.tick(s, _env(s, None), boto3.Session(region_name="us-east-1"), force_list=True, wait=True)
    with db.session() as s:
        run = s.query(models.Run).filter_by(kind="capture_copy").one()
        assert run.state == "failed" and "camera_02/m_b/proxy.mp4" in run.error and "the manifest says" in run.error
        assert s.query(models.CaptureSession).one().processing["state"] == "waiting"      # never queued
        g = s.get(models.Game, run.game_id)
    r = signed_in.post(f"/api/games/{g.slug}/capture/copy")
    assert r.status_code == 200 and r.json()["started"], r.text
    for _ in range(100):
        if g.id not in capture._copying:
            break
        time.sleep(0.05)
    with db.session() as s:
        runs = s.query(models.Run).filter_by(kind="capture_copy").order_by(models.Run.id).all()
        assert [x.state for x in runs] == ["failed", "failed"]                      # the size still does not match
        done = s.query(models.SourceFile).filter(models.SourceFile.copied_at.isnot(None)).count()
        assert done >= 4                                                           # what matched is not copied again


@mock_aws
def test_the_operator_confirms_a_probable_session_through_the_api(signed_in):
    from gsconsole import db, models
    c = signed_in
    s3, url = _setup_aws(with_queue=False)
    _upload(s3, "c1", "m_a")
    _upload(s3, "c2", "m_b")
    _session(s3, finished=False, numbers=False)
    with db.session() as s:
        env = _env(s, None)
        capture.tick(s, env, boto3.Session(region_name="us-east-1"), force_list=True)
        row = s.query(models.CaptureSession).one()
        assert row.state == "waiting" and "waiting 30 min" in row.detail
        row.changed_at = models.now() - dt.timedelta(minutes=45)                  # 45 quiet minutes later
        capture.after_read(s, env, boto3.client("s3", region_name="us-east-1"))
        assert row.state == "probable" and row.game_id is None
        sid = row.id
    proc = json.loads(s3.get_object(Bucket=CAP, Key=f"{PRE}processing.json")["Body"].read())
    assert (proc["state"], proc["detail"]) == ("waiting", "Uploaded; waiting for the operator")
    r = c.get("/api/capture/sessions")
    assert r.status_code == 200 and r.json()["configured"]
    one = r.json()["sessions"][0]
    assert (one["state"], one["home"], one["expected"], [x["camera"] for x in one["cameras"]]) == \
        ("probable", "Riverside", 2, ["camera_01", "camera_02"])
    assert c.post(f"/api/capture/sessions/{sid}/ready", json={"how": "nope"}).status_code == 400
    r = c.post(f"/api/capture/sessions/{sid}/ready", json={"how": "confirmed"})
    assert r.status_code == 200, r.text
    slug = r.json()["game"]
    assert r.json()["ready_how"] == "confirmed"
    assert c.post(f"/api/capture/sessions/{sid}/ready", json={"how": "process_now"}).status_code == 409
    for _ in range(100):
        if not capture._copying:
            break
        time.sleep(0.05)
    g = c.get(f"/api/games/{slug}/capture").json()
    assert g["copy"]["state"] == "done" and len(g["files"]) == 8 and g["session"]["game"] == slug
    assert c.get(f"/api/games/{slug}").json()["role"] == "phones"
    with db.session() as s:
        acts = [a.action for a in s.query(models.AuditLog).all()]
    assert "capture.confirmed" in acts


@mock_aws
def test_a_test_upload_is_shown_never_processed_and_any_session_can_be_deleted_and_restored(signed_in):
    """capture-4: capture-test/ is read without any setting, judged and told to the phones, never made into a game;
    Delete takes a session off the Console's lists (a listing does not bring it back, its files stay); Restore."""
    from gsconsole import db, models
    c = signed_in
    tpre = "capture-test/club1/test0001/"
    s3, url = _setup_aws(with_queue=False)
    for pre in (PRE, tpre):
        _upload(s3, "c1", "m_a", pre=pre)
        _upload(s3, "c2", "m_b", pre=pre)
    _session(s3, pre=tpre)                                       # every camera finished: ready
    _session(s3, finished=False)                                 # the match: still waiting
    with db.session() as s:
        capture.tick(s, _env(s, None), boto3.Session(region_name="us-east-1"), force_list=True, wait=True)
        test = s.query(models.CaptureSession).filter_by(prefix=tpre).one()
        match = s.query(models.CaptureSession).filter_by(prefix=PRE).one()
        assert test.test and test.state == "ready" and test.game_id is None and test.ready_how is None
        assert s.query(models.Game).count() == 0 and s.query(models.Run).filter_by(kind="capture_copy").count() == 0
        tid, mid = test.id, match.id
    proc = json.loads(s3.get_object(Bucket=CAP, Key=f"{tpre}processing.json")["Body"].read())
    assert (proc["state"], proc["detail"]) == ("waiting", "Test upload: never processed; every camera finished")
    for how in ("process_now", "confirmed"):
        r = c.post(f"/api/capture/sessions/{tid}/ready", json={"how": how})
        assert r.status_code == 409 and "never processed" in r.text
    # delete the test and the match from the Console
    for sid in (tid, mid):
        r = c.post(f"/api/capture/sessions/{sid}/delete")
        assert r.status_code == 200 and r.json()["deleted_at"], r.text
    assert c.post(f"/api/capture/sessions/{mid}/ready", json={"how": "process_now"}).status_code == 409
    s3.put_object(Bucket=CAP, Key=f"{PRE}session.json", Body=json.dumps(_doc([], 2)).encode())   # it changes in S3
    with db.session() as s:
        capture.tick(s, _env(s, None), boto3.Session(region_name="us-east-1"), force_list=True, wait=True)
        assert s.query(models.CaptureSession).count() == 2                  # not made again
        match = s.get(models.CaptureSession, mid)
        assert match.deleted_at and len(match.doc["cameras"]) == 2           # not read again
    assert s3.get_object(Bucket=CAP, Key=f"{tpre}c1/m_a/mosaic.mp4")["Body"].read()          # the files stay
    listed = c.get("/api/capture/sessions").json()["sessions"]
    assert all(x["deleted_at"] for x in listed)
    r = c.post(f"/api/capture/sessions/{mid}/restore")
    assert r.status_code == 200 and r.json()["deleted_at"] is None
    with db.session() as s:
        capture.tick(s, _env(s, None), boto3.Session(region_name="us-east-1"), force_list=True, wait=True)
        assert s.get(models.CaptureSession, mid).doc["cameras"] == []        # read again once restored
        acts = [a.action for a in s.query(models.AuditLog).all()]
    assert acts.count("capture.delete") == 2 and "capture.restore" in acts
    assert c.post("/api/capture/sessions/999/delete").status_code == 404


@mock_aws
def test_a_session_with_its_game_cannot_be_deleted(signed_in):
    from gsconsole import db, models
    s3, url = _setup_aws(with_queue=False)
    _upload(s3, "c1", "m_a")
    _upload(s3, "c2", "m_b")
    _session(s3)
    with db.session() as s:
        capture.tick(s, _env(s, None), boto3.Session(region_name="us-east-1"), force_list=True, wait=True)
        sid = s.query(models.CaptureSession).one().id
    r = signed_in.post(f"/api/capture/sessions/{sid}/delete")
    assert r.status_code == 409 and "stays" in r.text


@mock_aws
def test_download_puts_every_camera_of_a_session_in_the_phones_folder(signed_in, tmp_path, monkeypatch):
    """capture-5: every file of a session (a test upload here) into <phones>/<folder>/camera_0N/<run>/<file>, sizes
    checked; a second download fetches nothing already whole; a stopped one says cancelled; the API answers."""
    import threading
    from gsconsole import db, models
    from gsconsole.services import capture_download
    monkeypatch.setenv("CONSOLE_PHONES_DIR", str(tmp_path))
    monkeypatch.setenv("CONSOLE_PHONES_HOST", "D:/Gamescope/MobileRecordings")
    tpre = "capture-test/club1/test0001/"
    s3, url = _setup_aws(with_queue=False)
    _upload(s3, "c1", "m_a", pre=tpre)
    _upload(s3, "c2", "m_b", pre=tpre)
    _session(s3, pre=tpre)
    sess = boto3.Session(region_name="us-east-1")
    with db.session() as s:
        env = _env(s, None)
        capture.tick(s, env, sess, force_list=True)
        row = s.query(models.CaptureSession).one()
        d = capture_download.start(s, env, row, boto3.client("s3", region_name="us-east-1"), "tester", wait=True)
        name = capture_download.folder_name(row)
        sid = row.id
    assert name == "TEST_Riverside_v_Northfield_13_Dec_test0001"
    assert d["folder"] == f"D:/Gamescope/MobileRecordings/{name}" and d["files"] == 12   # 2 x (4 + manifest) + session.json + processing.json
    folder = tmp_path / name
    assert (folder / "camera_01" / "m_a" / "mosaic.mp4").read_bytes() == b"c1/m_a/mosaic.mp4" * 3   # c1 = number 1
    assert (folder / "camera_02" / "m_b" / "manifest.json").exists() and (folder / "session.json").exists()
    assert not list(folder.rglob("*.part")) and json.loads((folder / "download.json").read_text())["files"]
    with db.session() as s:
        row = s.get(models.CaptureSession, sid)
        assert row.download["state"] == "done" and row.download["files_done"] == 12 and row.download["by"] == "tester"
    # again: nothing whole is fetched again (a file changed on disk to the wrong size is)
    (folder / "camera_02" / "m_b" / "proxy.mp4").write_bytes(b"x")
    calls = []
    real = boto3.client("s3", region_name="us-east-1")
    class Spy:
        def __getattr__(self, k):
            return getattr(real, k)
        def download_file(self, b, k, p, Callback=None):
            calls.append(k)
            return real.download_file(b, k, p, Callback=Callback)
    with db.session() as s:
        row = s.get(models.CaptureSession, sid)
        capture_download.start(s, _env(s, None), row, Spy(), "tester", wait=True)
    assert calls == [f"{tpre}c2/m_b/proxy.mp4"]
    # stopped before it starts: cancelled, no error
    stop = threading.Event()
    stop.set()
    files = [{"key": f"{tpre}session.json", "path": "x/session.json", "size": 1}]
    assert capture_download.run(sid, CAP, tmp_path / "other", files, real, stop) == "cancelled"
    with db.session() as s:
        assert s.get(models.CaptureSession, sid).download["state"] == "cancelled"
    # the API: no download running to stop; the list carries the download
    assert signed_in.post(f"/api/capture/sessions/{sid}/download/cancel").status_code == 409
    one = signed_in.get("/api/capture/sessions").json()["sessions"][0]
    assert one["download"]["state"] == "cancelled" and one["downloading"] is False


@mock_aws
def test_the_edge_stage_on_one_recording_of_a_test_upload(signed_in):
    """capture-6: Run edge on one recording makes an edge game of that camera -- its record copied into
    source/<camera>/<file>, the copy stage done, the record's keys as the edge box reads them; the test upload itself
    stays unprocessed; one live edge game per recording; every refusal in words."""
    from gsconsole import db, models
    from gsconsole.services import edge, journey
    c = signed_in
    tpre = "capture-test/club1/test0001/"
    s3, url = _setup_aws(with_queue=False)
    _upload(s3, "c1", "m_a", pre=tpre, files=("mosaic.mp4", "coords.jsonl", "proxy.mp4", "calib_4k.mp4", "meta.json",
                                              "run_summary.json", "telemetry.csv"))
    _upload(s3, "c2", "m_b", pre=tpre, files=("mosaic.mp4", "proxy.mp4"))               # no coords.jsonl
    _session(s3, pre=tpre)
    with db.session() as s:
        capture.tick(s, _env(s, None), boto3.Session(region_name="us-east-1"), force_list=True, wait=True)
        sid = s.query(models.CaptureSession).one().id
    before = s3.get_object(Bucket=CAP, Key=f"{tpre}processing.json")["Body"].read()
    post = lambda cam, run: c.post(f"/api/capture/sessions/{sid}/edge", json={"camera_id": cam, "run": run})   # noqa: E731
    r = post("c2", "m_b")
    assert r.status_code == 409 and "lacks coords.jsonl" in r.text
    assert post("c1", "nope").status_code == 409 and c.post("/api/capture/sessions/999/edge",
                                                            json={"camera_id": "c1", "run": "m_a"}).status_code == 404
    r = post("c1", "m_a")
    assert r.status_code == 200, r.text
    slug = r.json()["edge_game"]
    assert slug == "rivnor1312c1" and len(slug) <= 12
    for _ in range(100):
        if not capture._copying:
            break
        time.sleep(0.05)
    r = post("c1", "m_a")
    assert r.status_code == 409 and slug in r.text                                     # one live edge game
    with db.session() as s:
        g = s.query(models.Game).one()                                                 # no phones game was made
        assert (g.role, g.kind, g.slug, g.name, g.cameras) == \
            ("edge", "edge", slug, "Riverside v Northfield · camera_01", ["camera_01"])
        run = s.query(models.Run).one()
        assert (run.kind, run.state, run.progress["files_done"]) == ("capture_copy", "done", 5), run.error
        src = s.query(models.Source).one()
        assert edge.record_keys(src) == {"mosaic": "source/camera_01/mosaic.mp4",
                                         "coords": "source/camera_01/coords.jsonl", "proxy": "source/camera_01/proxy.mp4"}
        st = {x["key"]: x for x in journey.overview(s, g)["stages"]}
        assert st["source"]["state"] == st["copy"]["state"] == "done" and st["marks"]["state"] == "now"
        assert "the phone's upload" in st["source"]["what"]
        row = s.query(models.CaptureSession).one()
        assert row.game_id is None and row.test
        assert "capture.edge" in [a.action for a in s.query(models.AuditLog).all()]
    for k in edge.record_keys(src).values():
        assert s3.get_object(Bucket=HUB, Key=f"matches/{slug}/{k}")["Body"].read() == \
            f"c1/m_a/{k.rsplit('/', 1)[1]}".encode() * 3
    assert s3.get_object(Bucket=CAP, Key=f"{tpre}processing.json")["Body"].read() == before     # the phones told nothing
    # the page: the recording names its edge game, the other camera none; the edge page knows the copy is in
    one = c.get("/api/capture/sessions").json()["sessions"]
    assert len(one) == 1 and [r["edge_game"] for x in one[0]["cameras"] for r in x["recordings"]] == [slug, None]
    assert c.get(f"/api/games/{slug}/edge").json()["copied"] is True
    g = c.get(f"/api/games/{slug}/capture").json()
    assert g["session"]["test"] and g["session"]["game"] is None and len(g["files"]) == 5 and g["copy"]["state"] == "done"
    # archived: the recording can go through the edge stage again, under a new short id
    assert c.patch(f"/api/games/{slug}", json={"archived": True}).status_code == 200
    r = post("c1", "m_a")
    assert r.status_code == 200 and r.json()["edge_game"] == "rivnor131c1b", r.text
    for _ in range(100):
        if not capture._copying:
            break
        time.sleep(0.05)
