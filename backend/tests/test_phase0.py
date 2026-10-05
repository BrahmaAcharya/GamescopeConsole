"""Phase 0 of the clip / full-game design (5 Oct): calibration reuse carries only what stays true until a camera
moves, a kept library copy outside the hub's 30-day expiry, and a backfill that never deletes console work."""
import json
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

from gsconsole.services import calibration as calsvc

MATCH_FOLDER = Path(r"D:\Gamescope\Cobham-19-Sep")


def test_reuse_carries_rig_files_only():
    keep = ["calib/camera_01/roi.json", "calib/camera_01/near.json", "calib/camera_01/homography.json",
            "calib/camera_02/sway_ref.jpg", "calib/camera_02/sway_ref.json", "calib/fixed_lines.json",
            "calib/fixed_points.json", "calib/pitch_dims.json", "calib/zones.json", "calib/camera_03/ownership.json"]
    drop = ["calib/sync_i00019.json", "calib/sync_cut_c19_cal.json", "calib/camera_01/sway_i00019.json",
            "calib/kits.json", "calib/camera_01/camera_pose.json", "calib/camera_01/ground_corr_i00012.json",
            "calib/camera_01/homography.json.bak", "calib/_archive/camera_01/roi.json", "rig.json",
            "calib/camera_01/sub/roi.json", "out/fusion/x.csv"]
    assert all(calsvc.is_rig_file(n) for n in keep), [n for n in keep if not calsvc.is_rig_file(n)]
    assert not any(calsvc.is_rig_file(n) for n in drop), [n for n in drop if calsvc.is_rig_file(n)]


def test_a_map_without_its_sway_reference_is_refused(tmp_path):
    cam = tmp_path / "calib" / "camera_01"
    cam.mkdir(parents=True)
    (cam / "roi.json").write_text("{}")
    rig = {"cams": ["camera_01"], "ref_cam": "camera_01"}
    sway = lambda: next(c for c in calsvc.checklist(tmp_path, rig, ["camera_01"], "x") if c["key"] == "sway:camera_01")
    assert sway()["state"] == "warn"                       # no map yet: nothing to anchor
    (cam / "homography.json").write_text("{}")
    assert sway()["state"] == "missing"                    # a map runs uncorrected without its reference
    (cam / "sway_ref.jpg").write_bytes(b"jpg")
    (cam / "sway_ref.json").write_text('{"clip": "x", "frame": 0}')
    assert sway()["state"] == "ok"


def _ready_cal(client, bundle_key, digest="abc123"):
    from gsconsole import db, models
    with db.session() as s:
        g = models.Game(slug="kept", name="Kept", environment_id=s.query(models.Environment).first().id)
        s.add(g)
        s.flush()
        s.add(models.Calibration(game_id=g.id, state="ready", bundle_key=bundle_key, bundle_hash=digest,
                                 sample={"clip": "kept_cal", "start": {}}))


def test_keep_copies_the_bundle_outside_the_expiring_area(signed_in):
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="gamescope-test")
        s3.put_object(Bucket="gamescope-test", Key="matches/kept/rig/rig-abc123.tar", Body=b"TAR")
        _ready_cal(signed_in, "matches/kept/rig/rig-abc123.tar")
        r = signed_in.post("/api/games/kept/calibration/keep")
        assert r.status_code == 200, r.text
        assert r.json() == {"library_key": "rigs/kept/rig-abc123.tar", "copied": True}
        assert s3.get_object(Bucket="gamescope-test", Key="rigs/kept/rig-abc123.tar")["Body"].read() == b"TAR"
        assert signed_in.post("/api/games/kept/calibration/keep").json()["copied"] is False      # idempotent
        cal = signed_in.get("/api/games/kept/calibration").json()["calibration"]
        assert cal["library_key"] == "rigs/kept/rig-abc123.tar"


def test_keep_says_when_the_match_copy_already_expired(signed_in):
    with mock_aws():
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="gamescope-test")
        _ready_cal(signed_in, "matches/kept/rig/rig-gone.tar", "gone")
        r = signed_in.post("/api/games/kept/calibration/keep")
    assert r.status_code == 409 and "expired" in r.json()["detail"]


def test_reuse_reads_the_kept_copy_first_then_the_match_copy(signed_in):
    from types import SimpleNamespace
    from gsconsole.api.calibration import _bundle_bytes
    env = SimpleNamespace(region="us-east-1", bucket="gamescope-test")
    cs = SimpleNamespace(aws=lambda region=None: boto3.Session(region_name="us-east-1"))
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="gamescope-test")
        s3.put_object(Bucket="gamescope-test", Key="matches/a/rig/rig-1.tar", Body=b"MATCH")
        s3.put_object(Bucket="gamescope-test", Key="rigs/a/rig-1.tar", Body=b"KEPT")
        both = SimpleNamespace(library_key="rigs/a/rig-1.tar", bundle_key="matches/a/rig/rig-1.tar")
        assert _bundle_bytes(env, cs, both) == b"KEPT"
        only_match = SimpleNamespace(library_key=None, bundle_key="matches/a/rig/rig-1.tar")
        assert _bundle_bytes(env, cs, only_match) == b"MATCH"
        expired = SimpleNamespace(library_key=None, bundle_key="matches/a/rig/rig-gone.tar")
        assert _bundle_bytes(env, cs, expired) is None


@pytest.mark.skipif(not (MATCH_FOLDER / "match_smoke.json").exists(), reason="the Sep-19 match folder is not here")
def test_backfill_never_deletes_console_work(tmp_db, capsys):
    from gsconsole import backfill, db, models
    args = ["--db", tmp_db, "--folder", str(MATCH_FOLDER), "--matches", "smk", "--env-name", "fresh"]
    assert backfill.main(args) == 0
    with db.session() as s:
        g = s.query(models.Game).filter_by(slug="smk").one()
        s.add(models.ReviewMark(game_id=g.id, match="smk", card="h1:conflict:g1", piece="0", verdict="number",
                                created_by="arn:aws:sts::123456789012:assumed-role/op/console-me"))
        runs_before = s.query(models.Run).filter_by(game_id=g.id).count()
    capsys.readouterr()
    assert backfill.main(args) == 0                                  # re-import attempted
    out = capsys.readouterr().out
    assert "the console has added work to this game (1 review_mark)" in out and "nothing deleted" in out
    with db.session() as s:
        g = s.query(models.Game).filter_by(slug="smk").one()
        assert s.query(models.ReviewMark).filter_by(game_id=g.id).count() == 1
        assert s.query(models.Run).filter_by(game_id=g.id).count() == runs_before
