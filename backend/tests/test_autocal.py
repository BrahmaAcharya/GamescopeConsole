"""THE AUTO CALIBRATION IN THE CONSOLE (autocal-1, 1 Dec 2026): GamescopeCalib's tool in the container on the laptop's
calibration folder, its export, then the folder bundled exactly as an upload. The tool and the exporter are faked
here (subprocess / HTTP); the CV unpack is the real one."""
import io
import json
import os
import tarfile
import time
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

from gsconsole.services import autocal

CAMS = ["camera_01", "camera_02"]
CLIP = "cob_cal"
HOST = "D:\\Gamescope\\calibration"


@pytest.fixture()
def roots(tmp_path, monkeypatch):
    """A calibration root as the container sees it, GamescopeCalib and CV stand-ins, the data volume."""
    calib = tmp_path / "calibration"
    calib.mkdir()
    gs = tmp_path / "gscalib"
    (gs / "calibtool").mkdir(parents=True)
    (gs / "calibtool" / "auto.py").write_text("")
    (gs / "tools").mkdir()
    (gs / "tools" / "export_cv.py").write_text("")
    monkeypatch.setenv("CONSOLE_CALIB_DIR", str(calib))
    monkeypatch.setenv("CONSOLE_CALIB_HOST", "D:/Gamescope/calibration")
    monkeypatch.setenv("CONSOLE_GSCALIB_REPO", str(gs))
    monkeypatch.setenv("CONSOLE_DATA_DIR", str(tmp_path / "data"))
    return calib


def _rig(laptop, **extra):
    from gsconsole.services import calibration as calsvc
    rig = calsvc.rig_template("cob", CAMS, "camera_02", laptop, None)
    rig.update(extra)
    return rig


def _folder(calib: Path, box=True, dims=(100.0, 64.0), name="cob"):
    f = calib / name
    for c in CAMS:
        (f / c).mkdir(parents=True)
        (f / c / f"{CLIP}.mp4").write_bytes(b"v")
        (f / "calib" / c).mkdir(parents=True)
        (f / "calib" / c / "roi.json").write_text('{"polygon": [[0, 0], [1, 0], [1, 1]]}')
        if box:
            (f / "calib" / c / f"sway_{CLIP}.json").write_text("{}")
            (f / "out" / "fusion" / "cache").mkdir(parents=True, exist_ok=True)
            (f / "out" / "fusion" / "cache" / f"{c}_{CLIP}_mapless.json").write_text("{}")
    if dims:
        (f / "calib" / "pitch_dims.json").write_text(json.dumps({"length": dims[0], "width": dims[1]}))
    (f / "rig.json").write_text(json.dumps(_rig(f"{HOST}\\{name}")))
    return f


def test_a_laptop_path_under_the_calibration_root_maps_here_and_nothing_else(roots):
    assert autocal.here("D:\\Gamescope\\calibration\\ein16") == roots / "ein16"
    assert autocal.here("d:/gamescope/Calibration/ein16/") == roots / "ein16"         # Windows: case and slashes
    assert autocal.here("D:\\Gamescope\\Slices\\x") is None
    assert autocal.here("") is None


def test_the_folder_comes_from_the_outlines_upload_first(roots, tmp_path):
    prep = tmp_path / "prep"
    prep.mkdir()
    (prep / "rig.json").write_text(json.dumps({"data_root": "D:\\Gamescope\\calibration\\elsewhere\\"}))
    assert autocal.laptop_folder(prep, "D:\\x", "cob") == "D:\\Gamescope\\calibration\\elsewhere"
    assert autocal.laptop_folder(None, "D:\\Gamescope\\calibration\\cob\\", "cob") == "D:\\Gamescope\\calibration\\cob"
    assert autocal.laptop_folder(None, None, "cob") == "D:\\Gamescope\\calibration\\cob"


def test_the_run_reads_the_folder_by_its_layout_so_a_moved_root_is_refused(roots):
    laptop = f"{HOST}\\cob"
    assert autocal.layout_problem(_rig(laptop), laptop) is None
    assert autocal.layout_problem(_rig(laptop.lower()), laptop) is None                  # same folder, other case
    why = autocal.layout_problem(_rig(laptop, cache_dir="D:\\cache"), laptop)
    assert why and "cache_dir is D:\\cache" in why


def test_the_checks_name_what_the_run_needs(roots):
    f = _folder(roots, box=False, dims=None)
    rig = json.loads((f / "rig.json").read_text())
    by = {c["key"]: c for c in autocal.checks(f, rig, CAMS, CLIP, prep_ready=False)}
    assert by["autocalib"]["state"] == "ok" and by["clip:camera_01"]["state"] == "ok"
    assert by["box"]["state"] == "missing" and "prepare on a box" in by["box"]["detail"]
    assert by["dims"]["state"] == "warn"
    by = {c["key"]: c for c in autocal.checks(f, rig, CAMS, CLIP, prep_ready=True)}
    assert by["box"]["state"] == "warn" and "fetches it from the hub" in by["box"]["detail"]
    (f / "camera_02" / f"{CLIP}.mp4").unlink()
    (f / "calib" / "camera_01" / "homography_corrected.json").write_text("{}")
    by = {c["key"]: c for c in autocal.checks(f, rig, CAMS, CLIP, prep_ready=True)}
    assert by["clip:camera_02"]["state"] == "missing" and "card 2" in by["clip:camera_02"]["detail"]
    assert by["corr:camera_01"]["state"] == "missing"


def test_box_work_from_an_earlier_prep_box_counts_as_missing(roots):
    f = _folder(roots)
    assert autocal.box_work_missing(f, CAMS, CLIP) == []
    old = time.time() - 3600
    os.utime(f / "calib" / "camera_02" / f"sway_{CLIP}.json", (old, old))
    assert autocal.box_work_missing(f, CAMS, CLIP, since=time.time() - 60) == ["camera_02"]
    assert autocal.prep_since({"started_at": "2026-12-01T10:00:00+00:00"}) == 1796119200.0
    assert autocal.prep_since({}) is None


def test_one_size_for_the_run_the_export_and_the_pipeline(roots):
    f = _folder(roots, dims=(95.0, 65.0))
    laptop = f"{HOST}\\cob"
    assert autocal.write_dims(f, laptop, 95.0, 66.0) is True                  # ein16: 65 in the file, 66 typed
    assert autocal.read_dims(f) == {"length": 95.0, "width": 66.0}
    assert json.loads((f / "calib" / "pitch_dims.json.bak").read_text())["width"] == 65.0
    rig = json.loads((f / "rig.json").read_text())
    assert rig["dims"] == f"{laptop}\\calib\\pitch_dims.json" and (f / "rig.json.bak").exists()
    assert autocal.write_dims(f, laptop, 95.0, 66.0) is False                 # nothing to change
    for bad in ((30.0, 20.0), (60.0, 70.0)):
        with pytest.raises(autocal.AutoError):
            autocal.write_dims(f, laptop, *bad)


def test_an_exported_frame_lock_is_named_as_such(roots):
    f = _folder(roots)
    sync = f / "calib" / f"sync_{CLIP}.json"
    assert not autocal.exported_sync(f, CLIP)                                  # none yet
    sync.write_text(json.dumps({"cams": {"camera_01": {"anchors": [[0, 0]], "human_frames": [0]}}}))
    assert not autocal.exported_sync(f, CLIP)                                  # W by hand
    sync.write_text(json.dumps({"cams": {"camera_01": {"anchors": [[1796, 1805]],
                                                      "source": "gscalib frame lock (players' feet), rig v002"}}}))
    assert autocal.exported_sync(f, CLIP)                                      # a run again trusts it


def test_the_session_folder_follows_the_tools_own_rule(roots):
    f = _folder(roots, name="Ein 16")
    mid = autocal.work_root() / "work" / "ein_16"
    assert autocal.session_dir(f, CLIP) == mid / CLIP
    mid.mkdir(parents=True)
    (mid / "session.json").write_text(json.dumps({"clip": CLIP}))           # a session from before per-clip folders
    assert autocal.session_dir(f, CLIP) == mid
    assert autocal.session_dir(f, "other") == mid / "other"


def test_the_export_command_is_the_notes_command(roots):
    f = _folder(roots)
    cmd = autocal.export_cmd("/data/gscalib/calib/cob/v001/rig.json", f, Path("/s"), "camera_02", Path("/st"), None)
    i = cmd.index("--rig")
    assert cmd[i + 1] == "/data/gscalib/calib/cob/v001/rig.json"
    assert cmd[cmd.index("--near-camera") + 1] == "camera_02" and cmd[cmd.index("--match-dir") + 1] == str(f)
    assert "--sync-constant" in cmd and "--write" in cmd and "--accept-flat" not in cmd
    assert cmd[cmd.index("--sync-constant") + 1].startswith("--")            # no value: the lock's median
    cmd = autocal.export_cmd("r", f, Path("/s"), "camera_02", Path("/st"), "overlap band checked")
    assert cmd[-2:] == ["--accept-flat", "overlap band checked"]


def _fake_export(report: dict | None, code: int, stderr: str = ""):
    class R:
        returncode, stdout = code, "staged\n"
    R.stderr = stderr

    def run(cmd, **kw):
        stage = Path(cmd[cmd.index("--stage") + 1])
        if report is not None:
            stage.mkdir(parents=True, exist_ok=True)
            (stage / "export_report.json").write_text(json.dumps(report))
        return R()
    return run


FLAT = ("camera_01: the flat map misses the rig's ground by P95 0.4692 m / max 1.4863 m on the pitch "
        "(limits 0.03 / 0.1 m)")


def test_the_export_says_what_it_wrote_or_why_it_refused(roots):
    f = _folder(roots)
    ok = autocal.run_export("cob", f, CLIP, "r", "camera_02", None,
                            run=_fake_export({"refused": [], "written": ["calib/fixed_lines.json"], "near_end": "x",
                                              "sync": {"camera_01": {"offset": 9}}}, 0))
    assert ok["ok"] and ok["written"] == ["calib/fixed_lines.json"] and ok["report"]["sync"]["camera_01"]["offset"] == 9
    flat = autocal.run_export("cob", f, CLIP, "r", "camera_02", None, run=_fake_export({"refused": [FLAT]}, 2))
    assert not flat["ok"] and flat["flat_only"]
    both = autocal.run_export("cob", f, CLIP, "r", "camera_02", None,
                              run=_fake_export({"refused": [FLAT, "the rig's verdict is REVIEW, not PASS"]}, 2))
    assert not both["flat_only"]                                             # only the flat-map limit may be overridden
    early = autocal.run_export("cob", f, CLIP, "r", "camera_02", None,
                               run=_fake_export(None, 2, "REFUSED: camera_09 is not in the rig\n"))
    assert early["refused"] == ["camera_09 is not in the rig"] and not early["ok"]
    assert "export (" in autocal.log_tail("cob", 200)


def test_the_box_work_unpacks_into_the_folders_own_layout(roots):
    f = _folder(roots, box=False)
    t0 = 1_700_000_000
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        for name in (f"calib/camera_01/sway_{CLIP}.json", f"cache/camera_01_{CLIP}_mapless.json",
                     "calib/camera_01/roi.json"):
            data = b'{"polygon": [[0, 0], [1, 0], [1, 1]]}' if name.endswith("roi.json") else b"{}"
            ti = tarfile.TarInfo(name)
            ti.size, ti.mtime = len(data), t0
            t.addfile(ti, io.BytesIO(data))
    tar = roots / "prep.tar.gz"
    tar.write_bytes(buf.getvalue())
    res = autocal.unpack_box_work(tar, f, f"{HOST}\\cob", log=lambda *_: None)
    assert (f / "calib" / "camera_01" / f"sway_{CLIP}.json").stat().st_mtime == t0       # the box's own time
    assert (f / "out" / "fusion" / "cache" / f"camera_01_{CLIP}_mapless.json").exists()
    assert "calib/camera_01/roi.json" in res["restamped"]                                # same outline: re-stamped
    assert json.loads((f / "rig.json").read_text())["calib_root"] == f"{HOST}\\cob\\calib"   # the laptop's, untouched


def test_the_bundle_takes_what_an_upload_would(roots):
    f = _folder(roots)
    (f / "calib" / "camera_01" / "homography.json.bak").write_text("{}")
    (f / "calib" / "pitch_dims.json.bak").write_text("{}")
    rels = [r for r, _ in autocal.folder_files(f)]
    assert "rig.json" in rels and "calib/camera_01/roi.json" in rels and f"calib/camera_02/sway_{CLIP}.json" in rels
    assert not [r for r in rels if ".bak" in r or r.endswith(".mp4") or r.startswith("out/")]


def test_the_tool_is_launched_through_the_console_launcher(roots):
    f = _folder(roots)
    cmd = autocal.launch_cmd(f, CLIP, {"length": 100.0, "width": 64.0, "promote": True})
    assert cmd[2].endswith("gscalib_tool.py") and Path(cmd[2]).is_file()
    assert json.loads(cmd[cmd.index("--auto") + 1]) == {"length": 100.0, "width": 64.0, "promote": True}
    assert cmd[cmd.index("--port") + 1] == "8766" and "--no-browser" in cmd
    assert Path(cmd[cmd.index("--work-root") + 1]).parent == autocal.work_root()            # never the checkout
    assert "--auto" not in autocal.launch_cmd(f, CLIP, None)


# ── the routes ────────────────────────────────────────────────────────────────────────────────────────────────────

def _game(prep_state="ready", started="2026-01-01T00:00:00+00:00"):
    from gsconsole import db, models
    with db.session() as s:
        g = models.Game(slug="cob", name="Cobham", environment_id=s.query(models.Environment).first().id)
        s.add(g)
        s.flush()
        s.add(models.Calibration(game_id=g.id, state="sample_ready", prep={"state": prep_state, "started_at": started},
                                 sample={"clip": CLIP, "start": {c: ["GX01.MP4", 120.0] for c in CAMS},
                                         "reference": "camera_02"}))


class FakeTool:
    """The tool process + its /api/auto, as start_tool / tool_get / tool_post see them."""

    def __init__(self, monkeypatch):
        self.started, self.posts, self.status = [], [], {"state": "running", "step": "start"}
        monkeypatch.setattr(autocal, "start_tool", lambda slug, folder, clip, opts, popen=None:
                            self.started.append((slug, folder, clip, opts)) or {"reused": False})
        monkeypatch.setattr(autocal, "tool_state", lambda slug: {"running": bool(self.started), "mine": True,
                                                                  "slug": slug, "url": "http://127.0.0.1:8766/",
                                                                  "started": time.time()})
        monkeypatch.setattr(autocal, "tool_get", lambda path: dict(self.status))
        monkeypatch.setattr(autocal, "tool_post", lambda path, body: self.posts.append(body) or dict(self.status))
        self.closed = []
        monkeypatch.setattr(autocal, "close_tool", lambda slug=None, wait_s=15.0: self.closed.append(slug) or True)


def test_the_auto_run_starts_on_the_folder_with_one_size(signed_in, roots, monkeypatch):
    tool = FakeTool(monkeypatch)
    with mock_aws():
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="gamescope-test")
        _game()
        r = signed_in.get("/api/games/cob/calibration/auto")
        assert r.status_code == 200 and r.json()["why"] and "not there yet" in r.json()["why"]
        f = _folder(roots, dims=(95.0, 65.0))
        r = signed_in.get("/api/games/cob/calibration/auto")
        assert r.status_code == 200, r.text
        a = r.json()
        assert a["available"] and a["laptop"] == f"{HOST}\\cob" and a["size"] == {"length": 95.0, "width": 65.0}
        assert a["run"] is None and not a["tool"]["running"]               # no tool open, no report yet
        assert signed_in.post("/api/games/cob/calibration/auto", json={"near_camera": "camera_09"}).status_code == 400
        r = signed_in.post("/api/games/cob/calibration/auto",
                           json={"length": 95, "width": 66, "near_camera": "camera_02"})
        assert r.status_code == 200, r.text
        slug, folder, clip, opts = tool.started[-1]
        assert (slug, folder, clip) == ("cob", f, CLIP)
        assert opts == {"length": 95.0, "width": 66.0, "promote": True, "restart": False}
        assert autocal.read_dims(f) == {"length": 95.0, "width": 66.0}          # the run and the export read one size
        assert r.json()["params"]["near_camera"] == "camera_02"
        a = signed_in.get("/api/games/cob/calibration/auto").json()          # now live from the tool
        assert a["run"]["source"] == "tool" and a["run"]["state"] == "running" and a["params"]["length"] == 95.0


def test_the_start_fetches_the_box_work_when_the_folder_lacks_it(signed_in, roots, monkeypatch):
    tool = FakeTool(monkeypatch)
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="gamescope-test")
        _game()
        f = _folder(roots, box=False)
        assert signed_in.post("/api/games/cob/calibration/auto", json={}).status_code == 409    # not in the hub
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as t:
            for c in CAMS:
                for name in (f"calib/{c}/sway_{CLIP}.json", f"cache/{c}_{CLIP}_mapless.json"):
                    ti = tarfile.TarInfo(name)
                    ti.size, ti.mtime = 2, time.time()
                    t.addfile(ti, io.BytesIO(b"{}"))
        s3.put_object(Bucket="gamescope-test", Key="matches/cob/calibration/prep/prep.tar.gz", Body=buf.getvalue())
        r = signed_in.post("/api/games/cob/calibration/auto", json={})
        assert r.status_code == 200, r.text
        assert r.json()["params"]["unpacked"]["written"] == 4 and autocal.box_work_missing(f, CAMS, CLIP) == []
        assert tool.started


def test_only_a_pass_is_exported_then_the_folder_is_bundled_like_an_upload(signed_in, roots, monkeypatch):
    tool = FakeTool(monkeypatch)
    seen = {}

    def fake_export(slug, folder, clip, rig, near, accept_flat=None, run=None):
        seen.update(rig=rig, near=near, accept_flat=accept_flat)
        if not accept_flat:
            return {"ok": False, "code": 2, "refused": [FLAT], "flat_only": True, "accepted": [], "written": [],
                    "report": {}, "near_camera": near, "accept_flat": None}
        for c in CAMS:      # what export_cv --write leaves
            (folder / "calib" / c / "homography.json").write_text(json.dumps({"H_img2pitch": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
                                                                              "_autocalib": {"anchor": "solved"}}))
            (folder / "calib" / c / "sway_ref.jpg").write_bytes(b"j")
            (folder / "calib" / c / "sway_ref.json").write_text("{}")
            (folder / "calib" / c / "camera_pose.json").write_text("{}")
        (folder / "calib" / "fixed_lines.json").write_text('{"points": []}')
        (folder / "calib" / f"sync_{clip}.json").write_text(json.dumps({"cams": {"camera_01": {"anchors": [[0, 9]]}}}))
        (folder / "calib" / f"sync_cut_{clip}.json").write_text("{}")
        return {"ok": True, "code": 0, "refused": [], "flat_only": False, "accepted": [FLAT], "report": {},
                "written": ["calib/fixed_lines.json"], "near_camera": near, "accept_flat": accept_flat}

    monkeypatch.setattr(autocal, "run_export", fake_export)
    with mock_aws():
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="gamescope-test")
        _game()
        f = _folder(roots)
        assert signed_in.post("/api/games/cob/calibration/auto", json={"near_camera": "camera_02"}).status_code == 200
        tool.status = {"state": "needs clicks", "door": {"words": "camera_02: 2 named landmarks"}}
        r = signed_in.post("/api/games/cob/calibration/auto/export", json={})
        assert r.status_code == 409 and "PASS" in r.json()["detail"]
        tool.status = {"state": "done", "result": {"verdict": "REVIEW", "rig": {"path": "/r/v001/rig.json"}}}
        assert signed_in.post("/api/games/cob/calibration/auto/export", json={}).status_code == 409
        tool.status = {"state": "done", "result": {"verdict": "PASS", "rig": {"path": "/r/v002/rig.json"}}}
        r = signed_in.post("/api/games/cob/calibration/auto/export", json={})
        assert r.status_code == 200, r.text
        assert r.json()["export"]["flat_only"] and seen == {"rig": "/r/v002/rig.json", "near": "camera_02", "accept_flat": None}
        assert r.json()["calibration"]["state"] == "sample_ready"                 # refused: nothing bundled
        r = signed_in.post("/api/games/cob/calibration/auto/export", json={"accept_flat": " overlap band 0.62 m "})
        assert r.status_code == 200, r.text
        cal = r.json()["calibration"]
        assert seen["accept_flat"] == "overlap band 0.62 m"
        assert cal["state"] == "ready", [c for c in cal["checks"] if c["state"] != "ok"]
        assert cal["bundle_key"].startswith("matches/cob/rig/rig-") and cal["lock"]["sync"] == f"calib/sync_{CLIP}.json"
        assert "cob" in tool.closed                                                   # the tool closes when ready
        keys = {c["key"]: c["state"] for c in cal["checks"]}
        assert keys["framelock"] == "ok" and keys["lines"] == "ok" and keys["map:camera_01"] == "ok"
        paths = {x["path"] for x in cal["files"]}
        assert "calib/camera_01/camera_pose.json" in paths and not [p for p in paths if p.endswith(".mp4")]
