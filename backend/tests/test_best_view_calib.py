"""best-view-1: Preview hands the game's calibration to the reship (services/events.run_calibration) so a zip without
camera views gets best_viewed_on -- the run's rig bundle unpacked to its cameras' maps, outlines and positions."""
import io
import shutil
import tarfile
from pathlib import Path

from gsconsole.services import events


class Store:
    def __init__(self, files: dict):
        self.files = files

    def get_file(self, key, dst) -> bool:
        src = self.files.get(key)
        if src is None:
            return False
        Path(dst).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        return True


def _bundle(path: Path, members: dict) -> Path:
    with tarfile.open(path, "w") as t:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
    return path


def test_the_bundle_gives_each_cameras_map_outline_and_position_only(tmp_path):
    tar = _bundle(tmp_path / "rig.tar", {
        "calib/camera_01/homography.json": b'{"H_img2pitch": [[1,0,0],[0,1,0],[0,0,1]]}',
        "calib/camera_01/roi.json": b'{"polygon": [[0,0],[1,0],[1,1]]}',
        "calib/camera_01/camera_pose.json": b'{"C": [1, 2, 3]}',
        "calib/camera_01/sway_eve2f_h1aw01.json": b"{}",
        "calib/kits.json": b"{}",
        "rig.template.json": b"{}",
    })
    notes = []
    work = tmp_path / "work"
    got = events.run_calibration(lambda: Store({"g/rig/rig-1.tar": tar}), [{"rig": {"key": "g/rig/rig-1.tar"}}],
                                 work, notes.append)
    assert got == work / "rig" / "calib"
    assert sorted(p.name for p in (got / "camera_01").iterdir()) == ["camera_pose.json", "homography.json", "roi.json"]
    assert not (got / "kits.json").exists() and not (work / "rig.tar").exists()
    assert any("camera views from the game's calibration" in n for n in notes)


def test_no_bundle_in_the_plan_or_the_hub_is_said_and_never_fails(tmp_path):
    notes = []
    asked = []
    assert events.run_calibration(lambda: asked.append(1), [{"match": "g"}], tmp_path, notes.append) is None
    assert not asked                                    # the hub is not asked without a key
    assert events.run_calibration(lambda: Store({}), [{"rig": {"key": "g/rig/x.tar"}}], tmp_path, notes.append) is None

    class Broken:
        def get_file(self, key, dst):
            raise RuntimeError("AccessDenied")
    assert events.run_calibration(lambda: Broken(), [{"rig": {"key": "g/rig/x.tar"}}], tmp_path, notes.append) is None
    assert len(notes) == 3 and all("best_viewed_on" in n for n in notes)


def test_refresh_and_reship_only_get_the_new_keywords_when_the_cv_takes_them():
    class OldCV:
        @staticmethod
        def refresh_needed(zf, disp):
            return ["old"]

    class NewCV:
        @staticmethod
        def refresh_needed(zf, disp, views=False):
            return ["views" if views else "no views"]
    assert events.refresh_needed(OldCV, None, None, views=True) == ["old"]
    assert events.refresh_needed(NewCV, None, None, views=True) == ["views"]
    assert events._takes(NewCV.refresh_needed, "views") and not events._takes(OldCV.refresh_needed, "views")


def test_the_source_flag_reaches_only_a_cv_that_takes_it():
    """CV ein16-events-6: a zip without calib/video_sources.json is a change when the run's plans are held"""
    class ViewsCV:
        @staticmethod
        def refresh_needed(zf, disp, views=False):
            return ["views" if views else "no views"]

    class SourcesCV:
        @staticmethod
        def refresh_needed(zf, disp, views=False, sources=False):
            return [f"views {views}", f"sources {sources}"]
    assert events.refresh_needed(ViewsCV, None, None, views=True, sources=True) == ["views"]
    assert events.refresh_needed(SourcesCV, None, None, views=False, sources=True) == ["views False", "sources True"]
    assert events.refresh_needed(SourcesCV, None, None) == ["views False", "sources False"]


def test_the_apply_hands_the_runs_plans_to_a_reship_that_takes_them():
    """the source time needs the run's clock: Apply passes job.plans only to a CV reship with `plans`"""
    import inspect
    src = inspect.getsource(events)
    assert 'if job.plans and _takes(er.reship, "plans"):' in src and 'kw["plans"] = job.plans' in src
    assert 'sources=bool(job.plans) and _takes(er.reship, "plans")' in src


def test_the_verify_card_names_each_cameras_recording_file_and_time():
    """CV ein16-events-6 (the user: "the original camera's file name and timestamp"): the card's source line comes
    from the run's own clock -- one file: 'FILE · strike t · arrival t'; across a file change both named; none: left out"""
    plans = [{"match": "m", "reference": "camera_03", "fps": 30000 / 1001,
              "offsets": {"camera_03": 0, "camera_02": -100},
              "windows": [{"half": "h1a", "ref_start": 1000, "frames": 4000}],
              "halves": {"camera_02": {"h1a": {"rec_start": 900, "frames": 4000,
                                               "segments": [["A.MP4", 900, 3000], ["B.MP4", 0, 1900]]}}}}]
    got = events.source_lines(plans, "h1", ["camera_02", "camera_03"], 30, 60)
    assert got == {"camera_02": "A.MP4 · strike 0:31.0 · arrival 0:32.0"}            # (900 + 30) / 29.97 = 31.03 s
    two = events.source_lines(plans, "h1", ["camera_02"], 2090, 2110)
    assert two == {"camera_02": "strike A.MP4 1:39.8 · arrival B.MP4 0:00.3"}
    assert events.source_lines(plans, "h1", ["camera_02"], None, 60) == {"camera_02": "arrival A.MP4 0:32.0"}
    assert events.source_lines([{"match": "m"}], "h1", ["camera_02"], 30, 60) == {}   # no clock: no line, no error


def test_ein16f_case_2_on_camera_02_reads_the_time_the_user_checked():
    import json
    from pathlib import Path
    import pytest
    p = Path("D:/Gamescope/ein16f_shipped/ein16f_plans.json")
    if not p.exists():
        pytest.skip("ein16f's plans are absent")
    plans = json.loads(p.read_text(encoding="utf-8-sig"))
    assert events.source_lines(plans, "h1", ["camera_02"], 60583, 60599)["camera_02"] == \
        "GX020026.MP4 · strike 4:05.0 · arrival 4:05.5"
