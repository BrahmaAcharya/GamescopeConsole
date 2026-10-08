"""The 4K slice (8 Oct 2026): one camera's stretch of a processed run, stream-copied out of the hub's 4K window files
onto the window worlds' measured lock, every frame labelled with its half frame. The videos here are REAL mp4s made
by ffmpeg (a small H.264 'recording' cut into window files the way the ingest cuts them), so the cut, the join and the
subtitle track are exercised for real; the hub is a LocalStore holding the window files and each fusion unit's
checkpoint with its measured sync (read as one tar member, never a world pull). One test runs on the real 4K HEVC
rehearsal window when it is on this machine."""
import csv
import datetime as dt
import json
import math
import os
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from gsconsole import config, cv
from gsconsole.services import slice4k, slices

pytestmark = pytest.mark.skipif(not cv.available(), reason="needs the CV checkout")

OFFSETS = {"camera_03": 0, "camera_04": 100}
REC_FRAMES = 3000
GOP = 30
# two windows of one half: w01 = ref 300..1500, w02 = ref 1200..2400 (300 f of overlap; the owner cut at half 1050)
WINDOWS = [("tst_h1w01", 300, 1200), ("tst_h1w02", 1200, 1200)]
# camera_04 on the plan lock: recording = ref + 100; each file starts on the keyframe at or before (a 30-frame GOP)
CAM04 = {"tst_h1w01": {"rec_start": 390, "anchor": 10}, "tst_h1w02": {"rec_start": 1290, "anchor": 10}}
# the window worlds' MEASURED lock: w02 moved camera_04 five frames back (a backward step at the seam)
MEASURED = {"tst_h1w01": [[0, 10]], "tst_h1w02": [[0, 5]]}
NAME = "tst_first-half_00m26-00m37_m800-m1099_camera_04_4k"


def _ff():
    try:
        return cv.mod("match_deliver").ffmpeg_exe()
    except Exception:              # noqa: BLE001
        return "ffmpeg"


def _has_ff() -> bool:
    try:
        return subprocess.run([_ff(), "-hide_banner", "-version"], capture_output=True).returncode == 0
    except OSError:
        return False


needs_ff = pytest.mark.skipif(not _has_ff(), reason="needs ffmpeg (imageio-ffmpeg)")


def _plan():
    wins = []
    for i, (name, ref, n) in enumerate(WINDOWS, 1):
        c4 = CAM04[name]
        wins.append({"name": name, "half": "h1", "index": i, "ref_start": ref, "frames": n,
                     "sync": {"reference": "camera_03",
                              "cams": {"camera_04": {"parent": "camera_03", "anchors": [[0, c4["anchor"]]]}}},
                     "cams": {"camera_03": {"status": "ok", "rec_start": ref, "frames": n},
                              "camera_04": {"status": "ok", "rec_start": c4["rec_start"], "frames": n + c4["anchor"]}}})
    return {"match": "tst", "reference": "camera_03", "fps": 30000 / 1001, "offsets": dict(OFFSETS), "windows": wins,
            "units": [], "marks_ref": {"h1": [330, 2370]}, "rig": {"key": "tst/rig/rig-x.tar", "hash": "x"}}


def _framemd5(path, n=None) -> list[str]:
    lim = ["-frames:v", str(n)] if n else []
    r = subprocess.run([_ff(), "-hide_banner", "-loglevel", "error", "-i", str(path), "-map", "0:v:0", *lim, "-f",
                        "framemd5", "-"], capture_output=True, text=True, check=True)
    return [ln.rsplit(",", 1)[-1].strip() for ln in r.stdout.splitlines() if ln and not ln.startswith("#")]


def _encode(dst, crf=None):
    q = ["-crf", str(crf)] if crf is not None else []
    subprocess.run([_ff(), "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                    "testsrc2=size=96x64:rate=30000/1001", "-frames:v", str(REC_FRAMES), "-c:v", "libx264", *q,
                    "-g", str(GOP), "-keyint_min", str(GOP), "-sc_threshold", "0", "-bf", "0", "-pix_fmt", "yuv420p",
                    "-video_track_timescale", "30000", str(dst)], check=True)


def _windows_from(rec, d, tag=""):
    mg = cv.mod("match_ingest")
    files = {}
    for name, _ref, n in WINDOWS:
        c4 = CAM04[name]
        dst = d / f"{name}_camera_04{tag}.mp4"
        subprocess.run(mg.cut_cmd(_ff(), rec, c4["rec_start"], n + c4["anchor"], dst, audio=False), check=True)
        files[name] = dst
    return files


@pytest.fixture(scope="module")
def footage(tmp_path_factory):
    """A 3000-frame H.264 'recording' (GOP 30, no B-frames, the 1001/30000 grid) and camera_04's two window files cut
    out of it with the ingest's own stream-copy recipe -- plus a second encode of the same recording (a 're-upload')."""
    if not _has_ff():
        pytest.skip("needs ffmpeg")
    d = tmp_path_factory.mktemp("rec")
    rec = d / "rec04.mp4"
    _encode(rec)
    ri = cv.mod("mp4_index").video_index(rec)
    assert (ri["frames"], ri["delta"], ri["timescale"], ri["reordered"]) == (REC_FRAMES, 1001, 30000, False)
    assert ri["keyframes"][:3] == [0, GOP, 2 * GOP]
    files = _windows_from(rec, d)
    md5 = _framemd5(rec)
    assert len(md5) == REC_FRAMES
    for name, p in files.items():                     # a window file's frame f IS recording frame rec_start + f
        got = _framemd5(p)
        assert got == md5[CAM04[name]["rec_start"]:CAM04[name]["rec_start"] + len(got)]
    rec2 = d / "rec04_b.mp4"
    _encode(rec2, crf=40)                             # the same frames, other bytes: a re-encoded upload
    files2 = _windows_from(rec2, d, "_b")
    return SimpleNamespace(rec=rec, files=files, md5=md5, files2=files2, md5_2=_framemd5(rec2))


@pytest.fixture()
def where(tmp_path, monkeypatch):
    out = tmp_path / "Slices"
    monkeypatch.setenv("CONSOLE_SLICES_DIR", str(out))
    monkeypatch.setenv("CONSOLE_SLICES_HOST", r"D:\Gamescope\Slices")
    monkeypatch.setenv("CONSOLE_CV_HOST", "D:/Gamescope/CV")
    slices._JOBS.clear()
    slices._AV_CACHE.clear()
    yield SimpleNamespace(out=out, hub=tmp_path / "hub", tmp=tmp_path)
    for j in list(slices._JOBS.values()):
        j.cancel_asked.set()
    for j in list(slices._JOBS.values()):
        _wait(j.id, quiet=True)
    slices._JOBS.clear()
    slices._AV_CACHE.clear()


def _wait(job_id, timeout=120, quiet=False):
    t = time.time()
    while time.time() - t < timeout:
        j = slices.get_job(job_id)
        if j is None or j.ended is not None:
            return j
        time.sleep(0.05)
    if not quiet:
        raise AssertionError(f"job {job_id} did not end: {slices.get_job(job_id).view()}")


def _game(plan=None, pulls_root=None):
    from gsconsole import db, models
    with db.session() as s:
        env = s.query(models.Environment).first()
        env.pulls_root = str(pulls_root) if pulls_root else None
        g = models.Game(slug="tst", name="tst", role="full", plan=plan or _plan(), environment_id=env.id)
        s.add(g)
        s.flush()
        return g.id


def _sync_doc(anchors):
    return {"reference": "camera_03", "cams": {"camera_04": {"parent": "camera_03", "anchors": anchors}}}


def _ckpt(st, root: Path, match, window, anchors, step="0007-9h"):
    """The fusion unit's checkpoint the way ckpt-push writes it: a tar of out/ paths + its member index."""
    mw = cv.mod("match_worker")
    work = root / f"ck_{window}_{step}"
    rel = f"out/fusion/{window}_chain/sync_used.json"
    (work / rel).parent.mkdir(parents=True, exist_ok=True)
    (work / rel).write_text(json.dumps(_sync_doc(anchors)))
    (work / "out" / "fusion" / f"{window}_chain" / "global.csv").write_text("frame,gid\n")
    tar = root / f"{window}_{step}.tar"
    mw.write_tar(work, [rel, f"out/fusion/{window}_chain/global.csv"], tar)
    key = mw.k_ckpt_prefix(match, mw.unit_id("fusion", window)) + f"{step}.tar"
    st.put_file(tar, key)
    st.put_bytes(mw.idx_key(key), json.dumps(mw.tar_index(tar)).encode())


def _hub(where, footage, cams=("camera_04",), files=None, ckpts=True):
    st = cv.local_store(str(where.hub))
    st.put_bytes("tst/plan.json", json.dumps(_plan()).encode())
    for name, _ref, _n in WINDOWS:
        for c in cams:
            st.put_file((files or footage.files)[name], f"tst/windows/{name}/{c}.mp4")
        if ckpts:
            _ckpt(st, where.tmp, "tst", name, MEASURED[name])
    return st


def _no_pull(monkeypatch):
    def pull(*a, **k):
        raise AssertionError("a 4K slice must never pull a window world")
    monkeypatch.setattr(cv.mod("match_worker"), "pull_window", pull)


def _subtitles(path) -> list[str]:
    r = subprocess.run([_ff(), "-hide_banner", "-loglevel", "error", "-i", str(path), "-map", "0:s:0", "-f", "srt",
                        "-"], capture_output=True, text=True, check=True)
    blocks = [b.strip().splitlines() for b in r.stdout.replace("\r\n", "\n").split("\n\n") if b.strip()]
    return [b[2] if len(b) > 2 else "" for b in blocks]


def _packets(path) -> dict:
    """{stream: [(pts_s, dur_s)]} from the file's own packets (framecrc, stream copy)."""
    r = subprocess.run([_ff(), "-hide_banner", "-loglevel", "error", "-i", str(path), "-map", "0", "-c", "copy",
                        "-f", "framecrc", "-"], capture_output=True, text=True, check=True)
    tb, out = {}, {}
    for ln in r.stdout.splitlines():
        if ln.startswith("#tb"):
            k, v = ln[4:].split(":")
            a, b = v.strip().split("/")
            tb[int(k)] = int(a) / int(b)
        elif ln and not ln.startswith("#"):
            f = [x.strip() for x in ln.split(",")]
            s = int(f[0])
            out.setdefault(s, []).append((int(f[2]) * tb[s], int(f[3]) * tb[s]))
    return out


def _post(client, f0, f1, cam="camera_04"):
    r = client.post("/api/games/tst/slices", json={"phase": "h1", "from_f": f0, "to_f": f1, "kind": "4k",
                                                   "camera": cam})
    assert r.status_code == 202, r.text
    return _wait(r.json()["job"]["id"])


# ── the plan arithmetic (pure) ───────────────────────────────────────────────────────────────

def _syncs():
    fl = cv.mod("fusion_links")
    return {w: fl.MultiCamSync.from_dict(_sync_doc(a)) for w, a in MEASURED.items()}


def test_the_lock_follows_the_owning_window_and_steps_back_at_the_seam():
    lk = slice4k.lock_frames([_plan()], "h1", "camera_04", 1040, 1060, _syncs())
    rows = {h: (R, w) for h, R, w in lk["rows"]}
    # the owner cut is the overlap's midpoint: half 1050
    assert rows[1049] == (390 + 1049 + 10, "tst_h1w01")              # w01: recording = 390 + (h - 0) + 10
    assert rows[1050] == (1290 + (1050 - 900) + 5, "tst_h1w02")      # w02: 1290 + (h - 900) + 5 -- five back
    assert lk["lock"] == {"tst_h1w01": "measured", "tst_h1w02": "measured"}
    assert lk["shift"] == {"tst_h1w01": [0], "tst_h1w02": [-5]}       # against the app's 720p (the plan lock)
    lk2 = slice4k.lock_frames([_plan()], "h1", "camera_04", 1040, 1060, {})
    assert lk2["lock"] == {"tst_h1w01": "plan", "tst_h1w02": "plan"} and lk2["shift"] == {"tst_h1w01": [0],
                                                                                        "tst_h1w02": [0]}
    # a range starting before the part's first frame is clipped, never a negative half frame
    assert slice4k.lock_frames([_plan()], "h1", "camera_04", -90, 3, _syncs())["rows"][0][0] == 0


def test_labels_name_each_recorded_frame_once_and_say_both_at_a_backward_step():
    lk = slice4k.lock_frames([_plan()], "h1", "camera_04", 1040, 1060, _syncs())
    Rs = [R for _h, R, _w in lk["rows"]]
    labs = slice4k.labels(lk["rows"], min(Rs) - 2, max(Rs) + 1)
    by = {x["R"]: x for x in labs}
    assert by[min(Rs) - 2]["hs"] == [] and by[min(Rs) - 2]["est"] == 1038       # before every lock: estimated
    assert slice4k.label_text(by[min(Rs) - 2]).startswith("m1038~")
    assert by[1445]["hs"] == [1045, 1050]                            # named by w01 AND w02 (the step back)
    assert slice4k.label_text(by[1445]).startswith("m1045 / m1050")
    assert by[1449]["hs"] == [1049, 1054] and by[1450]["hs"] == [1055]
    assert len(labs) == len(set(x["R"] for x in labs))                # one label per recorded frame


def test_the_clock_in_a_label_is_truncated_never_60_seconds_never_later_than_the_frame():
    assert slice4k._hmmss(0) == "00:00.0"
    assert slice4k._hmmss(1797) == "00:59.9" and slice4k._hmmss(1798) == "00:59.9" and slice4k._hmmss(1799) == "01:00.0"
    assert slice4k._hmmss(23945) == "13:18.9"
    assert slice4k._hmmss(-22) == "-00:00.8"                          # a lead before the part: never later either
    assert slice4k.label_text({"hs": [], "est": -22}) == "m-22~  .  -00:00.8"
    fps = 30000 / 1001
    for h in range(0, 60000, 7):
        t = slice4k._hmmss(h)
        assert ":60." not in t
        m, s = t.split(":")
        back = math.ceil((int(m) * 60 + float(s)) * fps - 1e-9)       # the start box's parseAt
        assert h - 3 <= back <= h, (h, t, back)


def test_subtitle_cues_never_start_after_their_frame():
    md = cv.mod("match_deliver")
    for v in range(0, 216000, 13):
        pts_ms = v * md.DELTA * 1000 / md.TIMESCALE
        s = slice4k._srt_time(v)
        hh, mm, rest = s.split(":")
        ss, ms = rest.split(",")
        start = ((int(hh) * 60 + int(mm)) * 60 + int(ss)) * 1000 + int(ms)
        nxt = (v + 1) * md.DELTA * 1000 / md.TIMESCALE
        assert start <= pts_ms < start + 34 and start <= nxt


def test_pieces_switch_files_where_the_next_file_starts():
    files = slice4k.camera_files([_plan()], "h1", "camera_04")
    assert [(f["window"], f["rec"], f["n"], f["key"]) for f in files] == [
        ("tst_h1w01", 390, 1210, "tst/windows/tst_h1w01/camera_04.mp4"),
        ("tst_h1w02", 1290, 1210, "tst/windows/tst_h1w02/camera_04.mp4")]
    kf = lambda f: list(range(0, f["n"], GOP))                        # noqa: E731
    pp = slice4k.pieces(files, 1205, 1500, kf)
    assert pp["start"] == 1200                                        # the keyframe at or before (file frame 810)
    assert [(p["file"]["window"], p["a"], p["b"]) for p in pp["pieces"]] == [("tst_h1w01", 810, 900),
                                                                              ("tst_h1w02", 0, 210)]
    pp = slice4k.pieces(files, 1400, 1450, kf)                       # inside the overlap: the later file
    assert pp["start"] == 1380 and [(p["file"]["window"], p["a"], p["b"]) for p in pp["pieces"]] == [
        ("tst_h1w02", 90, 160)]
    gap = [dict(files[0], n=800), files[1]]                          # a hole in the recording: refused, never bridged
    with pytest.raises(slice4k.K4Error, match="gap"):
        slice4k.pieces(gap, 1100, 1400, kf)
    with pytest.raises(slice4k.K4Error, match="no 4K window file"):
        slice4k.pieces(files, 5000, 5100, kf)
    # a short file nested inside the current one is never switched into (it would end before the stretch does)
    nested = [{"window": "A", "rec": 0, "n": 1000, "key": "a"}, {"window": "B", "rec": 300, "n": 200, "key": "b"},
              {"window": "C", "rec": 900, "n": 1000, "key": "c"}]
    pp = slice4k.pieces(nested, 100, 1500, kf)
    assert [(p["file"]["window"], p["a"], p["b"]) for p in pp["pieces"]] == [("A", 90, 900), ("C", 0, 600)]
    pp = slice4k.pieces(nested, 350, 1500, kf)                       # ... nor STARTED in (it lies inside A)
    assert [(p["file"]["window"], p["a"], p["b"]) for p in pp["pieces"]] == [("A", 330, 900), ("C", 0, 600)]
    same = [{"window": "X", "rec": 0, "n": 1000, "key": "x"}, {"window": "Y", "rec": 0, "n": 400, "key": "y"}]
    assert [(p["file"]["window"], p["a"], p["b"]) for p in slice4k.pieces(same, 100, 900, kf)["pieces"]] == [
        ("X", 90, 900)]


def test_an_absent_camera_has_no_files_and_no_frames():
    p = _plan()
    p["windows"][1]["cams"]["camera_04"] = {"status": "absent"}
    assert [f["window"] for f in slice4k.camera_files([p], "h1", "camera_04")] == ["tst_h1w01"]
    lk = slice4k.lock_frames([p], "h1", "camera_04", 1048, 1052, _syncs())
    assert [R is None for _h, R, _w in lk["rows"]] == [False, False, True, True]


def test_the_live_4k_job_guards_its_folder_only_while_it_swaps_it_in():
    live = SimpleNamespace(run="tst", name="x", kind="4k", placing=False)
    assert slices._guards(live, "tst", "x") is False                 # the earlier slice stays listed + deletable
    live.placing = True
    assert slices._guards(live, "tst", "x") is True
    assert slices._guards(SimpleNamespace(run="tst", name="x", kind="720p"), "tst", "x") is True
    assert slices._guards(None, "tst", "x") is False


# ── the request ──────────────────────────────────────────────────────────────────────────────

def test_a_4k_slice_has_no_length_cap_but_needs_a_camera_of_the_run(signed_in):
    _game()
    from gsconsole import db, models
    with db.session() as s:
        g = s.query(models.Game).filter_by(slug="tst").one()
        env = s.query(models.Environment).first()
        cs = SimpleNamespace(identity=None)
        j = slices.prepare(s, g, env, cs, "h1", 0, 2100, kind="4k", camera="camera_04")     # the whole part
        assert (j.kind, j.camera, j.name) == ("4k", "camera_04", "tst_first-half_00m00-01m10_m0-m2099_camera_04_4k")
        # two stretches inside the same seconds are two folders (the exact half frames are in the name)
        a = slices.prepare(s, g, env, cs, "h1", 800, 1100, kind="4k", camera="camera_04").name
        b = slices.prepare(s, g, env, cs, "h1", 805, 1101, kind="4k", camera="camera_04").name
        assert a == NAME and b == "tst_first-half_00m26-00m37_m805-m1100_camera_04_4k"
        with pytest.raises(ValueError, match="no camera"):
            slices.prepare(s, g, env, cs, "h1", 0, 300, kind="4k", camera="camera_09")
        with pytest.raises(ValueError, match="no slice kind"):
            slices.prepare(s, g, env, cs, "h1", 0, 300, kind="8k", camera="camera_04")
        with pytest.raises(ValueError, match="inside"):
            slices.prepare(s, g, env, cs, "h1", 0, 2101, kind="4k", camera="camera_04")
    r = signed_in.post("/api/games/tst/slices", json={"phase": "h1", "from_f": 0, "to_f": 300, "kind": "4k"})
    assert r.status_code == 400 and "no camera" in r.json()["detail"]


# ── availability: per window, until when, greyed once gone ──────────────────────────────────

@needs_ff
def test_the_4k_is_available_per_window_until_the_hubs_30_days(signed_in, where, footage, monkeypatch):
    _game()
    store = _hub(where, footage)
    store.put_bytes("tst/delivery/zips/tst_h1_data_v1.zip", b"zip")
    monkeypatch.setattr(cv, "hub_store", lambda env, sess: store)
    pg = signed_in.get("/api/games/tst/slices").json()
    assert pg["cameras"] == ["camera_03", "camera_04"]
    k4 = pg["parts"][0]["k4"]
    assert k4["available"] is True and k4["problems"] == []
    c4 = k4["cams"]["camera_04"]
    assert c4["available"] is True and c4["problem"] is None and c4["bytes_per_frame"] > 0
    # each FILE's own span on the plan half clock (it starts on the keyframe before its window: 10 frames here)
    assert [(w["window"], w["lo"], w["hi"], w["present"], w["ok"]) for w in c4["windows"]] == [
        ("tst_h1w01", -10, 1200, True, True), ("tst_h1w02", 890, 2100, True, True)]
    assert k4["cams"]["camera_03"]["available"] is False and "no longer in the hub" in k4["cams"]["camera_03"]["problem"]
    until = dt.datetime.fromisoformat(k4["available_until"])
    assert dt.timedelta(days=29) < until - dt.datetime.now(dt.timezone.utc) <= dt.timedelta(days=30)
    # one window past its 30 days: the camera stays available, that window greys (the page judges the stretch)
    old = time.time() - 31 * 86400
    p1 = where.hub / "tst" / "windows" / "tst_h1w01" / "camera_04.mp4"
    os.utime(p1, (old, old))
    slices._AV_CACHE.clear()
    c4 = signed_in.get("/api/games/tst/slices").json()["parts"][0]["k4"]["cams"]["camera_04"]
    assert c4["available"] is True and "gone for 1 of its 2 windows (tst_h1w01)" in c4["problem"]
    assert [w["ok"] for w in c4["windows"]] == [False, True]
    # every window past: the part greys, the date said
    for p in where.hub.rglob("*.mp4"):
        os.utime(p, (old, old))
    slices._AV_CACHE.clear()
    k4 = signed_in.get("/api/games/tst/slices").json()["parts"][0]["k4"]
    assert k4["available"] is False and "expired on" in k4["problems"][0]
    assert not any(c["available"] for c in k4["cams"].values())


# ── the job end to end, on real video ────────────────────────────────────────────────────────

@needs_ff
def test_a_4k_slice_end_to_end_across_a_window_seam(signed_in, where, footage, monkeypatch):
    """Half frames 800..1100 of camera_04: w01 from its keyframe, w02 from its first frame, joined; the video is the
    continuous recording 1200..1494 (pixel-exact: framemd5); each frame's subtitle its half frame on the measured lock
    (read as one checkpoint member -- no world pulled) -- both numbers on the five frames w02's step back names twice;
    every subtitle cue on its own frame's pts."""
    _game()
    store = _hub(where, footage)
    monkeypatch.setattr(cv, "hub_store", lambda env, sess: store)
    _no_pull(monkeypatch)
    j = _post(signed_in, 800, 1100)
    v = j.view()
    assert v["state"] == "done", v["log"]
    assert v["kind"] == "4k" and v["camera"] == "camera_04" and v["stage_label"] == "Done"
    d = where.out / "tst" / NAME
    video = d / "camera_04_4k.mp4"
    assert v["result"]["name"] == NAME and v["result"]["video_host_path"] == rf"D:\Gamescope\Slices\tst\{NAME}\camera_04_4k.mp4"
    got = _framemd5(video)
    assert len(got) == 295 and got == footage.md5[1200:1495]
    idx = cv.mod("mp4_index").video_index(video)
    assert idx["frames"] == 295 and idx["delta"] == 1001 and idx["timescale"] == 30000 and not idx["holes"]
    subs = _subtitles(video)
    assert len(subs) == 295
    assert subs[0].startswith("camera_04  m800  .  00:26.6")
    assert subs[1445 - 1200].startswith("camera_04  m1045 / m1050")
    assert subs[1450 - 1200].startswith("camera_04  m1055")
    assert subs[-1].startswith("camera_04  m1099")
    pk = _packets(video)                                             # every frame shows ITS own cue
    vid, sub = pk[0], pk[1]
    assert len(vid) == len(sub) == 295
    for (vp, _vd), (sp, sd) in zip(vid, sub):
        assert sp <= vp + 1e-9 < sp + sd
    with open(d / "frames.csv", newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 295
    assert rows[0] == {"video_frame": "0", "recording_frame": "1200", "half_frame": "800", "estimated": "0",
                       "lock_window": "tst_h1w01", "source_file": "tst_h1w01", "source_frame": "810"}
    assert rows[245]["half_frame"] == "1045|1050" and rows[245]["lock_window"] == "tst_h1w01|tst_h1w02"
    assert rows[90]["source_file"] == "tst_h1w02" and rows[90]["source_frame"] == "0"
    meta = json.loads((d / "slice.json").read_text())
    assert (meta["kind"], meta["camera"], meta["frames"], meta["lead"], meta["recording"]) == (
        "4k", "camera_04", 295, 0, [1200, 1495])
    assert meta["lock"] == {"tst_h1w01": "measured", "tst_h1w02": "measured"} and meta["subtitles"] is True
    assert [(p["window"], p["from"], p["to"]) for p in meta["pieces"]] == [("tst_h1w01", 810, 900),
                                                                           ("tst_h1w02", 0, 205)]
    assert all(w["lock"] == "measured" and "ckpt" in w["from"] for w in meta["windows"])
    txt = (d / "SLICE.txt").read_text(encoding="utf-8")
    assert f"Gamescope 4K slice -- {NAME}" in txt and "Camera     camera_04" in txt and "tst_h1w02 (measured -5 f)" in txt
    assert "NOTE" not in txt
    assert not list((where.out / "tst").glob(".*"))                  # no building folder left behind
    assert not (config.slice_work_dir() / "tmp4k" / j.id).exists()
    c4k = config.slice_work_dir() / "cache4k" / "tst" / "windows"    # one sparse mirror per OBJECT KEY
    assert (c4k / "tst_h1w01" / "camera_04.mp4").exists() and (c4k / "tst_h1w02" / "camera_04.mp4").exists()
    assert (config.slice_work_dir() / "sync4k" / "tst" / "tst_h1w02.json").exists()
    (row,) = slices.list_slices("tst")
    assert (row["kind"], row["camera"], row["inspect"], row["commands"], row["incomplete"]) == (
        "4k", "camera_04", False, None, False)
    assert row["video_host_path"] == v["result"]["video_host_path"]
    # the same stretch again: everything from the cache, the earlier folder replaced
    j2 = _post(signed_in, 800, 1100)
    assert j2.state == "done", j2.view()["log"]
    assert any("already in the app's cache" in x for x in j2.view()["log"])
    assert _framemd5(video) == footage.md5[1200:1495]
    assert [x["name"] for x in slices.list_slices("tst")] == [NAME]
    # a stretch a few frames off, inside the same seconds: its own folder, the first untouched
    j3 = _post(signed_in, 805, 1101)
    assert j3.state == "done" and sorted(x["name"] for x in slices.list_slices("tst")) == [
        NAME, "tst_first-half_00m26-00m37_m805-m1100_camera_04_4k"]


@needs_ff
def test_the_lead_is_named_by_its_own_windows_lock(signed_in, where, footage, monkeypatch):
    """A stretch starting just after the seam: its lead (from the keyframe) lies in w01's half -- w01's measured lock
    names it, five frames from what extrapolating w02's lock would say."""
    _game()
    store = _hub(where, footage)
    monkeypatch.setattr(cv, "hub_store", lambda env, sess: store)
    _no_pull(monkeypatch)
    j = _post(signed_in, 1055, 1070)
    assert j.state == "done", j.view()["log"]
    meta = json.loads((where.out / "tst" / j.name / "slice.json").read_text())
    assert meta["recording"] == [1440, 1465] and meta["lead"] == 10
    subs = _subtitles(where.out / "tst" / j.name / "camera_04_4k.mp4")
    assert subs[0].startswith("camera_04  m1040  ")                   # w01's lock, exact (no '~')
    assert subs[5].startswith("camera_04  m1045 / m1050")
    assert subs[10].startswith("camera_04  m1055  ")


@needs_ff
def test_a_4k_slice_inside_one_window_starts_on_its_keyframe(signed_in, where, footage, monkeypatch):
    _game()
    store = _hub(where, footage)
    monkeypatch.setattr(cv, "hub_store", lambda env, sess: store)
    _no_pull(monkeypatch)
    j = _post(signed_in, 1500, 1530)
    assert j.state == "done", j.view()["log"]
    meta = json.loads((where.out / "tst" / j.name / "slice.json").read_text())
    # h 1500 -> R 1290 + 600 + 5 = 1895 (file frame 605): the keyframe at file frame 600 -> five lead frames, named
    # by w02's own lock (it owns half 1495..1499 too)
    assert meta["recording"] == [1890, 1925] and meta["lead"] == 5 and meta["frames"] == 35
    assert _framemd5(where.out / "tst" / j.name / "camera_04_4k.mp4") == footage.md5[1890:1925]
    subs = _subtitles(where.out / "tst" / j.name / "camera_04_4k.mp4")
    assert subs[0].startswith("camera_04  m1495  ") and subs[5].startswith("camera_04  m1500  ")


@needs_ff
def test_the_lock_comes_from_the_laptops_pulls_without_linking_or_pulling(signed_in, where, footage, monkeypatch):
    pulls = where.tmp / "pulls"
    for name, _r, _n in WINDOWS:
        w = pulls / "tst" / name / "match" / "out" / "fusion" / f"{name}_chain"
        w.mkdir(parents=True)
        (w / "global_assoc.csv").write_text("frame,cam,track_id,gid\n")
        (w / "sync_used.json").write_text(json.dumps(_sync_doc(MEASURED[name])))
    _game(pulls_root=pulls)
    store = _hub(where, footage, ckpts=False)                        # no checkpoint in the hub at all
    monkeypatch.setattr(cv, "hub_store", lambda env, sess: store)
    _no_pull(monkeypatch)
    j = _post(signed_in, 800, 1100)
    assert j.state == "done", j.view()["log"]
    assert _subtitles(where.out / "tst" / NAME / "camera_04_4k.mp4")[245].startswith("camera_04  m1045 / m1050")
    assert not (config.slice_work_dir() / "windows" / "tst").exists()   # nothing linked
    meta = json.loads((where.out / "tst" / NAME / "slice.json").read_text())
    assert all("pulls" in w["from"] for w in meta["windows"])


@needs_ff
def test_without_a_measured_lock_the_plan_lock_is_used_and_said(signed_in, where, footage, monkeypatch):
    _game()
    store = _hub(where, footage, ckpts=False)
    monkeypatch.setattr(cv, "hub_store", lambda env, sess: store)
    _no_pull(monkeypatch)
    j = _post(signed_in, 800, 1100)
    assert j.state == "done", j.view()["log"]
    meta = json.loads((where.out / "tst" / NAME / "slice.json").read_text())
    assert meta["lock"] == {"tst_h1w01": "plan", "tst_h1w02": "plan"}
    assert "NOTE: no measured frame-lock was found for tst_h1w01, tst_h1w02" in \
        (where.out / "tst" / NAME / "SLICE.txt").read_text(encoding="utf-8")


@needs_ff
def test_a_reuploaded_window_file_is_fetched_again(signed_in, where, footage, monkeypatch):
    _game()
    store = _hub(where, footage)
    monkeypatch.setattr(cv, "hub_store", lambda env, sess: store)
    _no_pull(monkeypatch)
    assert _post(signed_in, 800, 1100).state == "done"
    for name, _r, _n in WINDOWS:                                     # the hub's files replaced by another encode
        store.put_file(footage.files2[name], f"tst/windows/{name}/camera_04.mp4")
    j = _post(signed_in, 800, 1100)
    assert j.state == "done", j.view()["log"]
    assert _framemd5(where.out / "tst" / NAME / "camera_04_4k.mp4") == footage.md5_2[1200:1495]


@needs_ff
def test_role_keys_lapsing_mid_download_are_renewed_not_reported_as_signed_out(signed_in, where, footage,
                                                                               monkeypatch):
    from botocore.exceptions import ClientError
    _game()
    store = _hub(where, footage)
    built = []
    monkeypatch.setattr(cv, "hub_store", lambda env, sess: built.append(1) or store)
    _no_pull(monkeypatch)
    monkeypatch.setattr(slice4k, "DOWNLOAD_STEP", 4096)
    real = cv.mod("fetch_clip").RangeMirror.ensure
    seen = {"n": 0, "dl": False}

    def flaky(self, spans):
        if seen["dl"]:
            seen["n"] += 1
            if seen["n"] == 2:
                raise ClientError({"Error": {"Code": "ExpiredToken", "Message": "expired"}}, "GetObject")
        return real(self, spans)
    real_dl = slice4k._download

    def dl(job, work, mirrors):
        seen["dl"] = True
        return real_dl(job, work, mirrors)
    monkeypatch.setattr(cv.mod("fetch_clip").RangeMirror, "ensure", flaky)
    monkeypatch.setattr(slice4k, "_download", dl)
    j = _post(signed_in, 800, 1100)
    assert j.state == "done", j.view()["log"]
    assert seen["n"] > 2 and len(built) >= 4                         # a fresh store after the lapse


@needs_ff
def test_a_missing_4k_file_fails_plainly_and_leaves_nothing(signed_in, where, footage, monkeypatch):
    _game()
    store = _hub(where, footage)
    (where.hub / "tst" / "windows" / "tst_h1w02" / "camera_04.mp4").unlink()
    monkeypatch.setattr(cv, "hub_store", lambda env, sess: store)
    _no_pull(monkeypatch)
    j = _post(signed_in, 1500, 1530)
    assert j.state == "failed" and "no longer in the hub for tst_h1w02" in j.error
    assert not (where.out / "tst").exists() or not any((where.out / "tst").iterdir())


@needs_ff
def test_not_enough_room_is_refused_before_the_download(signed_in, where, footage, monkeypatch):
    _game()
    store = _hub(where, footage)
    monkeypatch.setattr(cv, "hub_store", lambda env, sess: store)
    _no_pull(monkeypatch)
    monkeypatch.setattr(slice4k, "_free", lambda p: 1000)
    j = _post(signed_in, 800, 1100)
    assert j.state == "failed" and "not enough room" in j.error and j.view()["stage"] == "fetching"
    assert not any(x.startswith("  downloaded") for x in j.view()["log"])


@needs_ff
def test_a_cancel_during_the_download_keeps_nothing_and_the_cache_resumes(signed_in, where, footage, monkeypatch):
    _game()
    store = _hub(where, footage)
    monkeypatch.setattr(cv, "hub_store", lambda env, sess: store)
    _no_pull(monkeypatch)
    monkeypatch.setattr(slice4k, "DOWNLOAD_STEP", 4096)               # many steps: a cancel lands between two
    real = cv.mod("fetch_clip").RangeMirror.ensure
    seen = {"n": 0}

    def slow(self, spans):
        seen["n"] += 1
        if seen["n"] == 3:
            for j in slices._JOBS.values():
                slices.cancel(j)
        return real(self, spans)
    monkeypatch.setattr(cv.mod("fetch_clip").RangeMirror, "ensure", slow)
    j = _post(signed_in, 800, 1100)
    assert j.state == "cancelled" and j.view()["stage"] == "fetching"
    assert not (where.out / "tst").exists() or not any((where.out / "tst").iterdir())
    monkeypatch.setattr(cv.mod("fetch_clip").RangeMirror, "ensure", real)
    j2 = _post(signed_in, 800, 1100)
    assert j2.state == "done"
    assert _framemd5(where.out / "tst" / j2.name / "camera_04_4k.mp4") == footage.md5[1200:1495]


@needs_ff
def test_a_viewer_grabbing_the_earlier_slice_during_the_job_keeps_the_new_build_beside_it(signed_in, where, footage,
                                                                                           monkeypatch):
    _game()
    store = _hub(where, footage)
    monkeypatch.setattr(cv, "hub_store", lambda env, sess: store)
    _no_pull(monkeypatch)
    assert _post(signed_in, 800, 1100).state == "done"

    def held(job, d):
        raise slices.Reslice("the earlier slice is open in another program")
    monkeypatch.setattr(slices, "_set_aside", held)                  # the probe passed; the swap at the end fails
    j = _post(signed_in, 800, 1100)
    assert j.state == "failed" and "kept beside it as" in j.error
    names = sorted(x["name"] for x in slices.list_slices("tst"))
    assert names[0] == NAME and names[1].startswith(f"{NAME}_new-") and len(names) == 2
    alt = json.loads((where.out / "tst" / names[1] / "slice.json").read_text())
    assert alt["name"] == names[1] and alt["video_host_path"].endswith(rf"{names[1]}\camera_04_4k.mp4")
    assert _framemd5(where.out / "tst" / names[1] / "camera_04_4k.mp4") == footage.md5[1200:1495]


@pytest.mark.skipif(os.name != "nt", reason="Windows refuses to rename a folder a program holds a file in")
@needs_ff
def test_an_earlier_slice_held_open_is_found_before_the_download(signed_in, where, footage, monkeypatch):
    _game()
    store = _hub(where, footage)
    monkeypatch.setattr(cv, "hub_store", lambda env, sess: store)
    _no_pull(monkeypatch)
    assert _post(signed_in, 800, 1100).state == "done"
    slices.clear_cache()
    with open(where.out / "tst" / NAME / "camera_04_4k.mp4", "rb"):
        j = _post(signed_in, 800, 1100)
    assert j.state == "failed" and "open in another program" in j.error and j.view()["stage"] == "checking"
    assert not (config.slice_work_dir() / "cache4k").exists()        # nothing downloaded
    assert (where.out / "tst" / NAME / "slice.json").exists()        # the earlier slice untouched


@needs_ff
def test_a_setup_error_fails_the_job_instead_of_wedging_every_slice(signed_in, where, footage, monkeypatch):
    _game()
    store = _hub(where, footage)
    monkeypatch.setattr(cv, "hub_store", lambda env, sess: store)
    _no_pull(monkeypatch)
    real = cv.mod

    def broken(name):
        if name == "mp4_index":
            raise ImportError("a half-saved edit")
        return real(name)
    monkeypatch.setattr(cv, "mod", broken)
    j = _post(signed_in, 800, 1100)
    assert j.state == "failed" and "half-saved" in j.error and j.ended is not None
    monkeypatch.setattr(cv, "mod", real)
    assert _post(signed_in, 800, 1100).state == "done"                # the next slice is not blocked


@needs_ff
def test_what_a_restart_left_is_swept_at_the_next_4k_job(signed_in, where, footage, monkeypatch):
    _game()
    store = _hub(where, footage)
    monkeypatch.setattr(cv, "hub_store", lambda env, sess: store)
    _no_pull(monkeypatch)
    left = where.out / "c19" / f"{slice4k.MAKING}c19_first-half_00m00-00m10_m0-m299_camera_04_4k-0123"
    left.mkdir(parents=True)
    (left / "camera_04_4k.mp4").write_bytes(b"y" * 5)
    old_tmp = config.slice_work_dir() / "tmp4k" / "deadbeef"
    old_tmp.mkdir(parents=True)
    (old_tmp / "piece00.mp4").write_bytes(b"z")
    assert _post(signed_in, 1500, 1530).state == "done"
    assert not left.exists() and not old_tmp.exists()


def test_startup_and_clear_cache_sweep_what_a_restart_left(signed_in, where):
    work = config.slice_work_dir()
    (work / "cache4k" / "tst" / "windows" / "w").mkdir(parents=True)
    (work / "cache4k" / "tst" / "windows" / "w" / "camera_04.mp4").write_bytes(b"x" * 10)
    (work / "tmp4k" / "abc").mkdir(parents=True)
    left = where.out / "tst" / f"{slice4k.MAKING}tst_first-half_00m00-00m10_m0-m299_camera_04_4k-0123"
    left.mkdir(parents=True)
    (left / "camera_04_4k.mp4").write_bytes(b"y" * 5)
    tomb = where.out / "tst" / f"{slices.TOMB}old-0001"
    tomb.mkdir()
    assert slices.sweep_orphans(include_tombs=True) == 5                # startup's sweep: never the caches
    assert not left.exists() and not tomb.exists() and not (work / "tmp4k").exists()
    assert (work / "cache4k" / "tst" / "windows" / "w" / "camera_04.mp4").exists()
    (work / "sync4k" / "tst").mkdir(parents=True)
    (work / "sync4k" / "tst" / "w.json").write_text("{}")
    assert signed_in.post("/api/slices/cache/clear").json()["freed_bytes"] >= 12
    assert not (work / "cache4k").exists() and not (work / "sync4k").exists()


# ── the real 4K HEVC (the rehearsal window, when it is on this machine) ──────────────────────

REH = Path(r"D:\Gamescope\Cobham-19-Sep\out\rehearsal\hub\reh\windows\reh_h1w01\camera_04.mp4")


@needs_ff
@pytest.mark.skipif(not REH.exists(), reason="the rehearsal 4K window is not on this machine")
def test_the_real_4k_hevc_cuts_joins_and_takes_the_subtitle_line(signed_in, where, monkeypatch):
    """The GoPro HEVC: two 'windows' stream-copied out of the rehearsal's camera_04 4K window, a stretch across their
    seam -> frame-exact against the source, the subtitle track muxed beside the HEVC, each cue on its frame."""
    mg, mi = cv.mod("match_ingest"), cv.mod("mp4_index")
    kfs = mi.video_index(REH)["keyframes"]
    assert kfs and kfs[0] == 0
    k2 = min(k for k in kfs if k >= 600)
    a = where.tmp / "w01.mp4"
    b = where.tmp / "w02.mp4"
    subprocess.run(mg.cut_cmd(_ff(), REH, 0, 900, a, audio=False), check=True)
    subprocess.run(mg.cut_cmd(_ff(), REH, k2, 600, b, audio=False), check=True)   # runs past w01's end
    plan = {"match": "tst", "reference": "camera_03", "fps": 30000 / 1001, "offsets": {"camera_03": 0, "camera_04": 0},
            "units": [], "rig": {"key": "x", "hash": "x"},
            "windows": [{"name": n, "half": "h1", "index": i, "ref_start": r, "frames": f,
                         "sync": _sync_doc([[0, 0]]),
                         "cams": {"camera_03": {"status": "ok", "rec_start": r, "frames": f},
                                  "camera_04": {"status": "ok", "rec_start": r, "frames": f}}}
                        for i, (n, r, f) in enumerate([("tst_h1w01", 0, 900), ("tst_h1w02", k2, 600)], 1)]}
    _game(plan)
    st = cv.local_store(str(where.hub))
    st.put_bytes("tst/plan.json", json.dumps(plan).encode())
    st.put_file(a, "tst/windows/tst_h1w01/camera_04.mp4")
    st.put_file(b, "tst/windows/tst_h1w02/camera_04.mp4")
    for n in ("tst_h1w01", "tst_h1w02"):
        _ckpt(st, where.tmp, "tst", n, [[0, 0]])
    monkeypatch.setattr(cv, "hub_store", lambda env, sess: st)
    _no_pull(monkeypatch)
    cut = (k2 + 900) // 2
    f0, f1 = k2 - 60, cut + 30
    r = signed_in.post("/api/games/tst/slices", json={"phase": "h1", "from_f": f0, "to_f": f1, "kind": "4k",
                                                      "camera": "camera_04"})
    j = _wait(r.json()["job"]["id"], timeout=600)
    assert j.state == "done", j.view()["log"]
    meta = json.loads((where.out / "tst" / j.name / "slice.json").read_text())
    assert len(meta["pieces"]) == 2 and meta["subtitles"] is True
    s0 = meta["recording"][0]
    out = where.out / "tst" / j.name / "camera_04_4k.mp4"
    assert mi.video_index(out)["frames"] == f1 - s0
    assert _framemd5(out) == _framemd5(REH, f1)[s0:f1]
    subs = _subtitles(out)
    assert subs[f0 - s0].startswith(f"camera_04  m{f0}  ")
    pk = _packets(out)
    assert all(sp <= vp + 1e-9 < sp + sd for (vp, _), (sp, sd) in zip(pk[0], pk[1]))


@needs_ff
def test_when_even_the_side_folder_cannot_be_made_the_build_is_kept_and_said(signed_in, where, footage, monkeypatch):
    _game()
    store = _hub(where, footage)
    monkeypatch.setattr(cv, "hub_store", lambda env, sess: store)
    _no_pull(monkeypatch)
    assert _post(signed_in, 800, 1100).state == "done"

    def held(job, d):
        raise slices.Reslice("the earlier slice is open in another program")

    def stuck(src, dst, tries=5):
        raise PermissionError(13, "held", str(src))
    monkeypatch.setattr(slices, "_set_aside", held)
    monkeypatch.setattr(slice4k, "_rename_retry", stuck)
    j = _post(signed_in, 800, 1100)
    assert j.state == "failed" and "hidden folder" in j.error and "copy camera_04_4k.mp4 out" in j.error
    (kept,) = [p for p in (where.out / "tst").iterdir() if p.name.startswith(slice4k.MAKING)]
    assert _framemd5(kept / "camera_04_4k.mp4") == footage.md5[1200:1495]          # never deleted by the job
    assert (where.out / "tst" / NAME / "slice.json").exists()                       # the earlier slice as it was
