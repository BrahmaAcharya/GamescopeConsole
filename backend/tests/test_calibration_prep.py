"""THE CALIBRATION PREP ON A BOX (Option A, 23 Oct; CV pipeline/calib_prep.py): the outlines up (every camera's
roi.json required), one GPU box in ingest mode `prep`, its stages read off the log, the calibration marked ready
with the box's summary, and the download script. Plus the two eve fixes on the way: the rig template's keys and the
video-links script with the folder written in."""
import io
import json
import tarfile

import boto3
import pytest
from moto import mock_aws

from gsconsole.services import calibration as calsvc
from gsconsole.services import steplog

CAMS = ["camera_01", "camera_02"]


def test_the_rig_template_carries_the_keys_eve_needed_by_hand():
    rig = calsvc.rig_template("cob", CAMS, "camera_02", "D:\\Gamescope\\calibration\\cob\\", {"length": 100})
    assert rig["ocr_backend"] == "none" and rig["ground_fit"] is True
    assert rig["cache_dir"] == "D:\\Gamescope\\calibration\\cob\\out\\fusion\\cache"      # never relative to the CV checkout


def test_the_video_links_script_has_the_folder_written_in():
    s = calsvc.links_script({"camera_01": "https://x/1"}, "D:\\Cal\\it's", "cob_cal")
    assert "Read-Host" not in s and "$Dest = 'D:\\Cal\\it''s'" in s and "$ProgressPreference = 'SilentlyContinue'" in s
    assert "Invoke-WebRequest -Uri 'https://x/1' -OutFile (Join-Path $Dest 'camera_01\\cob_cal.mp4')" in s


def test_the_prep_log_reads_as_stages():
    lines = ["[ingest 10:00:00] match cob -> s3://b/matches/cob",
             "[ingest 10:00:01] PREP: the calibration clip cob_cal (camera_01 camera_02) + your outlines from the hub"]
    assert steplog.box_progress("\n".join(lines), "ingest")["stage"] == "fetch"
    seq = [("[ingest 10:01:00] prep: 2 cameras, clip cob_cal, kit colours uploaded", "fetch"),
           ("[ingest 10:01:01] prep: kit colours (only when none was uploaded)", "kits"),
           ("[ingest 10:01:05] prep: anti-wobble (the sway reference + each camera's sway)", "sway"),
           ("some run_clip line that is not a box line", "sway"),
           ("[ingest 10:09:00] prep: boxes: every player and the ball", "boxes"),
           ("[ingest 10:30:00] prep: pack the results (crops stay on the box)", "pack")]
    for line, want in seq:
        lines.append(line)
        p = steplog.box_progress("\n".join(lines), "ingest")
        assert p["stage"] == want, line
        assert not p["prep_done"]
    lines += ["[ingest 10:31:00] PREP DONE -- s3://b/matches/cob/calibration/prep/prep.tar.gz (61M)", "[ingest 10:31:00] EXIT 0"]
    p = steplog.box_progress("\n".join(lines), "ingest")
    assert p["prep_done"] and p["ended"] and not p["failed"]


def _game(state="sample_ready"):
    from gsconsole import db, models
    with db.session() as s:
        g = models.Game(slug="cob", name="Cobham", environment_id=s.query(models.Environment).first().id)
        s.add(g)
        s.flush()
        s.add(models.Calibration(game_id=g.id, state=state, sample={
            "clip": "cob_cal", "start": {c: ["GX01.MP4", 120.0] for c in CAMS}, "reference": "camera_02"}))


def _cal():
    from gsconsole import db, models
    with db.session() as s:
        c = s.query(models.Calibration).filter_by(active=True).one()
        return dict(c.prep or {}), c.id


def _upload(client, route, with_cam2=True, kits=True):
    rig = calsvc.rig_template("cob", CAMS, "camera_02", "D:\\Gamescope\\calibration\\cob", None)
    files = {"cob/rig.json": json.dumps(rig).encode(), "cob/calib/camera_01/roi.json": b'{"points": [[0, 0]]}',
             "cob/camera_01/cob_cal.mp4": b"VIDEO -- never sent"}
    if with_cam2:
        files["cob/calib/camera_02/roi.json"] = b'{"points": [[1, 1]]}'
    if kits:
        files["cob/calib/kits.json"] = b'{"blue": [[100, 130]]}'
    keep = {k: v for k, v in files.items() if not k.endswith(".mp4")}          # the page's KEEP filter
    return client.post(route, data={"paths": json.dumps(list(keep))},
                       files=[("files", (k.rsplit("/", 1)[1], io.BytesIO(v), "application/octet-stream")) for k, v in keep.items()])


def test_outlines_need_every_camera_then_land_in_the_hub_as_the_box_reads_them(signed_in):
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="gamescope-test")
        _game()
        r = _upload(signed_in, "/api/games/cob/calibration/outlines", with_cam2=False)
        assert r.status_code == 400 and "calib/camera_02/roi.json" in r.json()["detail"]
        r = _upload(signed_in, "/api/games/cob/calibration/outlines")
        assert r.status_code == 200, r.text
        tar = s3.get_object(Bucket="gamescope-test", Key="matches/cob/calibration/prep/outlines.tar")["Body"].read()
        with tarfile.open(fileobj=io.BytesIO(tar)) as t:
            names = set(t.getnames())
            tmpl = json.loads(t.extractfile("rig.template.json").read())
        assert names == {"calib/camera_01/roi.json", "calib/camera_02/roi.json", "calib/kits.json", "rig.template.json"}
        assert tmpl["cams"] == CAMS and tmpl["cache_dir"].endswith("\\out\\fusion\\cache")
        prep, _ = _cal()
        assert prep["state"] == "outlines" and prep["kits"] is True and prep["cams"] == CAMS


def test_prepare_starts_one_gpu_box_in_prep_mode(signed_in, monkeypatch):
    from gsconsole.services import fleet
    seen = {}

    def fake_launch(env, sess, match, mc, *, itype, vol_gb, **kw):
        seen.update(match=match, mc=mc, itype=itype)
        return {"instance_id": "i-0prep", "code": {"key": "code/code-x.tar"}}

    monkeypatch.setattr(fleet, "launch_box_mode", fake_launch)
    with mock_aws():
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="gamescope-test")
        _game()
        assert signed_in.post("/api/games/cob/calibration/prep", json={}).status_code == 409      # no outlines yet
        assert _upload(signed_in, "/api/games/cob/calibration/outlines", kits=False).status_code == 200
        assert signed_in.post("/api/games/cob/calibration/prep", json={"itype": "c6i.4xlarge"}).status_code == 400
        r = signed_in.post("/api/games/cob/calibration/prep", json={})
        assert r.status_code == 200, r.text
        assert r.json()["run"]["kind"] == "prep" and r.json()["run"]["instance_id"] == "i-0prep"
        assert seen["itype"] == "g5.2xlarge" and seen["mc"]["mode"] == "prep"
        assert seen["mc"]["prep"] == {"clip": "cob_cal", "cams": CAMS, "outlines": "calibration/prep/outlines.tar",
                                      "result": "calibration/prep/prep.tar.gz"}
        prep, _ = _cal()
        assert prep["state"] == "running" and prep["run_id"] == r.json()["run"]["id"] and prep["kits"] is False
        assert signed_in.post("/api/games/cob/calibration/prep", json={}).status_code == 409       # one at a time
        assert _upload(signed_in, "/api/games/cob/calibration/outlines").status_code == 409       # not mid-run
        runs = signed_in.get("/api/games/cob/ingest").json()["runs"]
        assert [x["kind"] for x in runs] == ["prep"]                                           # the page sees it


def test_launch_box_mode_runs_prep_and_nothing_unknown():
    from gsconsole.services import fleet
    with pytest.raises(ValueError, match="copy, sample or prep"):
        fleet.launch_box_mode(None, None, "cob", {"mode": "bogus"})


@pytest.mark.parametrize("done", [True, False])
def test_the_sync_marks_the_prep_ready_with_the_box_summary_or_failed(signed_in, monkeypatch, done):
    from gsconsole import db, models
    from gsconsole.services import fleet, sync
    monkeypatch.setattr(fleet, "launch_box_mode",
                        lambda *a, **k: {"instance_id": "i-0prep", "code": {"key": "code/x"}})
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="gamescope-test")
        _game()
        assert _upload(signed_in, "/api/games/cob/calibration/outlines").status_code == 200
        assert signed_in.post("/api/games/cob/calibration/prep", json={}).status_code == 200
        end = ["[ingest 10:31:00] PREP DONE -- prep.tar.gz", "[ingest 10:31:00] EXIT 0"] if done else \
              ["[ingest 10:20:00] prep: boxes: every player and the ball", "[ingest 10:21:00] EXIT 2"]
        log = "\n".join(["[ingest 10:00:00] match cob -> s3://gamescope-test/matches/cob"] + end)
        s3.put_object(Bucket="gamescope-test", Key="matches/cob/ingest/ingest.log", Body=log.encode())
        summary = {"clip": "cob_cal", "cams": {"camera_01": {"frames": 3597, "tracks": 210, "cache_mb": 16.2}}}
        s3.put_object(Bucket="gamescope-test", Key="matches/cob/calibration/prep/prep.json", Body=json.dumps(summary).encode())
        with db.session() as s:
            g = s.query(models.Game).filter_by(slug="cob").one()
            sync.sync_game(s, g, boto3.Session(region_name="us-east-1"))
        prep, _ = _cal()
        if done:
            assert prep["state"] == "ready" and prep["summary"] == summary
            r = signed_in.get("/api/games/cob/calibration/prep/download", params={"folder": "D:\\Cal\\cob"})
            assert r.status_code == 200, r.text
            sc = r.json()["script"]
            assert "$Folder = 'D:\\Cal\\cob'" in sc and "prep_cob_cal.tar.gz" in sc and "calib_prep.py unpack" in sc
            assert "frame-lock first" in sc and "run_calib" in sc and "autocalib_mark refuses without it" in sc
            assert "calibration/prep/prep.tar.gz" in r.json()["url"]
        else:
            assert prep["state"] == "failed" and "code 2" in prep["error"]
            assert signed_in.get("/api/games/cob/calibration/prep/download").status_code == 409
            assert signed_in.post("/api/games/cob/calibration/prep", json={}).status_code == 200    # try again
