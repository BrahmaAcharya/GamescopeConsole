"""Pure pieces: the step-log parser, the scheduler, marks, the journey."""
import datetime as dt

from gsconsole import eta
from gsconsole.services import matchcfg, steplog

LOG = """[2026-09-29 08:56:53] === run_clip c19_h1aw04 (config rig.json) ===  steps 9a
[2026-09-29 08:56:53] STEP 9a [gpu] export tracklets + warm the position cache (missing)
[2026-09-29 08:56:53] STEP 9a [gpu] export tracklets + warm the position cache (missing)
[2026-09-29 08:59:32] STEP 9a done
[2026-09-29 08:59:45] STEP 9a2 [cpu] box-to-box map verification (missing)
[2026-09-29 09:00:31] STEP 9a2 done
[2026-09-29 09:04:26] STEP 9a [gpu] export tracklets + warm the position cache (stale)
[2026-09-29 09:07:03] STEP 9a done
[2026-09-29 09:07:15] STEP 9d [cpu] full-pitch radar (missing)
"""


def test_steplog_folds_repeats_and_numbers_loops():
    runs = steplog.parse(LOG)
    assert [(r["step"], r["seq"], r["state"]) for r in runs] == [("9a", 1, "done"), ("9a2", 1, "done"),
                                                                 ("9a", 2, "done"), ("9d", 1, "running")]
    assert (runs[0]["ended"] - runs[0]["started"]).total_seconds() == 159
    assert runs[-1]["ended"] is None


def test_box_progress_reads_the_ingest_stages():
    text = "\n".join(["[ingest 08:00:01] match c19 -> s3://b/matches/c19", "[ingest 08:00:02] rig bundle",
                      "[ingest 08:01:00] census + plan + halves + windows (every cut proved)",
                      "[ingest 09:10:00] push to the hub (halves included -- the proxies' source; plan.json last)",
                      "[ingest 09:20:00] enqueue every camera unit", "[ingest 09:20:05] INGEST DONE"])
    p = steplog.box_progress(text, "ingest")
    assert p["stage"] == "queue" and p["ingest_done"] and not p["failed"]


def _units(n_windows=4, cams=4, cam_min=30.0, fuse_min=30.0):
    out, i = [], 0
    for w in range(n_windows):
        name, half = f"w{w}", "h1" if w < n_windows // 2 else "h2"
        for c in range(cams):
            out.append(eta.SimUnit(uid=f"cam/{name}/c{c}", kind="camera", window=name, half=half, minutes=cam_min, order=i))
            i += 1
        out.append(eta.SimUnit(uid=f"fuse/{name}", kind="fusion", window=name, half=half, state="waiting", minutes=fuse_min, order=i))
        i += 1
    for h in sorted({u.half for u in out}):
        out.append(eta.SimUnit(uid=f"data/{h}", kind="data", window=h, half=h, state="waiting", minutes=5.0, order=i))
        i += 1
    return out


def test_eta_enough_boxes_is_the_critical_path():
    r = eta.simulate(_units(), boxes=100)
    assert r.finish == 65.0                      # camera 30 + fusion 30 + data 5


def test_eta_one_box_is_the_sum_of_the_work():
    u = _units(n_windows=2, cams=2)
    r = eta.simulate(u, boxes=1)
    assert r.finish == sum(x.minutes for x in u)


def test_eta_fusion_goes_before_waiting_cameras():
    r = eta.simulate(_units(n_windows=2, cams=1), boxes=1)
    # w0 cam -> w1 cam? no: the fusion of w0 becomes ready after w0's camera and is taken first
    a = r.units
    assert a["fuse/w0"][0] == a["cam/w0/c0"][1]


def test_eta_running_units_and_no_boxes():
    u = _units(n_windows=1, cams=1)
    u[0].state, u[0].remaining = "running", 10.0
    r = eta.simulate(u, boxes=0)
    assert r.finish is None                      # nothing can start the fusion
    r = eta.simulate(_units(n_windows=1, cams=1), boxes=1)
    assert r.finish == 65.0


def test_boxes_for_finds_the_smallest_fleet():
    n, fin = eta.boxes_for(lambda: _units(n_windows=8, cams=4), 70, 64)
    assert fin is not None and fin <= 70
    n2, fin2 = eta.boxes_for(lambda: _units(n_windows=8, cams=4), 70, n - 1) if n > 1 else (n, fin)
    assert n2 == n - 1 and (fin2 is None or fin2 > 70 or n == 1)


def test_marks_validation():
    cams = {"camera_01": {"chapters": ["GX010010.MP4", "GX020010.MP4", "GX030010.MP4", "GX040010.MP4"]}}
    ok = {"ko1": ("GX010010.MP4", 625), "ht": ("GX020010.MP4", 1398), "ko2": ("GX030010.MP4", 160), "ft": ("GX040010.MP4", 660)}
    assert matchcfg.validate_marks(cams, "camera_01", ok) == []
    bad = dict(ok, ht=("GX010010.MP4", 100))
    assert any("ht must come after ko1" in p for p in matchcfg.validate_marks(cams, "camera_01", bad))
    assert matchcfg.parse_time("10:25") == 625 and matchcfg.fmt_time(625) == "10:25"
    assert matchcfg.parse_time("1:02:03") == 3723


def test_time_model_defaults():
    from gsconsole.services.timing import TimeModel
    tm = TimeModel()
    assert 30 < tm.unit("camera", "g6.2xlarge", 8730) < 36       # c19 median camera unit 32.5 min
    assert 25 < tm.unit("fusion", "g6.2xlarge", 8730) < 40       # c19 median fusion unit 36.4 min
    assert tm.step("9c", "g6.2xlarge", 17460) == 2 * tm.step("9c", "g6.2xlarge", 8730)


def test_utc_round_trip():
    from gsconsole.models import UTCDateTime
    t = UTCDateTime().process_result_value(dt.datetime(2026, 1, 1, 12), None)
    assert t.tzinfo is not None
