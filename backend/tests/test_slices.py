"""The Slice tab (5 Oct 2026): one bar per part of a processed run, a <= 10-minute section pulled to the laptop folder
with the CV's fetch_clip.fetch() -- no reprocessing. fetch() and pull_window() are swapped for fakes (no AWS, no
footage); the hub is a LocalStore or moto; the plans are the real c19 + smp windows (D:\\Gamescope\\Cobham-19-Sep)."""
import datetime as dt
import json
import os
import shutil
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import boto3
import pytest
from moto import mock_aws

from conftest import MATCH_FOLDER
from gsconsole import config, cv
from gsconsole.services import slices

pytestmark = pytest.mark.skipif(not cv.available(), reason="needs the CV checkout")

OFFSETS = {"camera_03": 0, "camera_02": 4142, "camera_01": 10162, "camera_04": 23002}
CAMS = sorted(OFFSETS)
# the real plans' windows (name, half, index, ref_start, frames) -- c19/plan.json + smp/plan.json, Sep-19
C19_WINDOWS = [
    ('c19_h1aw01', 'h1a', 1, 8400, 8730), ('c19_h1aw02', 'h1a', 2, 16230, 8730),
    ('c19_h1aw03', 'h1a', 3, 24060, 8730), ('c19_h1aw04', 'h1a', 4, 31890, 8730),
    ('c19_h1aw05', 'h1a', 5, 39720, 8730), ('c19_h1aw06', 'h1a', 6, 47550, 8730),
    ('c19_h1aw07', 'h1a', 7, 55380, 8730), ('c19_h1bw01', 'h1b', 1, 80280, 7110),
    ('c19_h1bw02', 'h1b', 2, 86490, 7110), ('c19_h2aw01', 'h2a', 1, 118830, 8220),
    ('c19_h2aw02', 'h2a', 2, 126150, 8220), ('c19_h2aw03', 'h2a', 3, 133470, 8220),
    ('c19_h2aw04', 'h2a', 4, 140790, 8220), ('c19_h2aw05', 'h2a', 5, 148110, 8220),
    ('c19_h2aw06', 'h2a', 6, 155430, 8220), ('c19_h2bw01', 'h2b', 1, 179760, 6570),
    ('c19_h2bw02', 'h2b', 2, 185430, 6570), ('c19_h2bw03', 'h2b', 3, 191100, 6570),
]
SMP_WINDOWS = [('smp_h1w01', 'h1', 1, 63180, 18000), ('smp_h2w01', 'h2', 1, 162600, 9480),
               ('smp_h2w02', 'h2', 2, 171180, 9480)]
C19_DONE = [{"match": "smp", "window": "smp_h1w01", "ref_start": 63180, "frames": 18000},
            {"match": "smp", "window": "smp_h2w01", "ref_start": 162600, "frames": 9480},
            {"match": "smp", "window": "smp_h2w02", "ref_start": 171180, "frames": 9480}]
C19_MARKS = {"h1": [8569, 93416], "h2": [118983, 197478]}
SMP_MARKS = {"h1": [63330, 81012], "h2": [162774, 180456]}


def _plan(match, rows, *, marks_ref=None, done=None, offsets=OFFSETS, ref="camera_03"):
    p = {"match": match, "reference": ref, "fps": 30000 / 1001, "offsets": dict(offsets),
         "windows": [{"name": n, "half": h, "index": i, "ref_start": r, "frames": f,
                      "cams": {c: {"status": "ok"} for c in offsets}} for n, h, i, r, f in rows],
         "units": [], "rig": {"key": f"{match}/rig/rig-x.tar", "hash": "x"}}
    if marks_ref is not None:
        p["marks_ref"] = marks_ref
    if done is not None:
        p["done"] = done
    return p


C19 = _plan("c19", C19_WINDOWS, marks_ref=C19_MARKS, done=C19_DONE)
SMP = _plan("smp", SMP_WINDOWS, marks_ref=SMP_MARKS)


@pytest.fixture(autouse=True)
def _no_jobs():
    slices._JOBS.clear()
    slices._AV_CACHE.clear()
    yield
    slices._AV_CACHE.clear()
    for j in list(slices._JOBS.values()):              # never leave a thread running into the next test
        j.cancel_asked.set()
    for j in list(slices._JOBS.values()):
        _wait(j.id, quiet=True)
    slices._JOBS.clear()


@pytest.fixture()
def where(tmp_path, monkeypatch):
    out = tmp_path / "Slices"
    monkeypatch.setenv("CONSOLE_SLICES_DIR", str(out))
    monkeypatch.setenv("CONSOLE_SLICES_HOST", r"D:\Gamescope\Slices")
    monkeypatch.setenv("CONSOLE_CV_HOST", "D:/Gamescope/CV")
    return SimpleNamespace(out=out, pulls=tmp_path / "pulls", hub=tmp_path / "hub")


def _wait(job_id, timeout=30, quiet=False):
    t = time.time()
    while time.time() - t < timeout:
        j = slices.get_job(job_id)
        if j is None or j.ended is not None:
            return j
        time.sleep(0.02)
    if not quiet:
        raise AssertionError(f"job {job_id} did not end: {slices.get_job(job_id).view()}")


def _games(pulls_root=None):
    from gsconsole import db, models
    with db.session() as s:
        env = s.query(models.Environment).first()
        env.pulls_root = str(pulls_root) if pulls_root else None
        smp = models.Game(slug="smp", name="smp", role="sample", plan=SMP, environment_id=env.id)
        c19 = models.Game(slug="c19", name="c19", role="full", plan=C19, done_matches=["smp"], environment_id=env.id)
        s.add_all([smp, c19])
        s.flush()
        return c19.id, smp.id


def _hub(root, zips=(("h1", 3),), proxies=(("h1", CAMS),)):
    st = cv.local_store(str(root))
    st.put_bytes("c19/plan.json", json.dumps(C19).encode())
    st.put_bytes("smp/plan.json", json.dumps(SMP).encode())
    for ph, v in zips:
        st.put_bytes(f"c19/delivery/zips/c19_{ph}_data_v{v}.zip", b"zip")
    for ph, cams in proxies:
        for c in cams:
            st.put_bytes(f"c19/delivery/proxies/{c}_{ph}.mp4", b"mp4")
    return st


def _world(root, match, window):
    w = Path(root) / match / window / "match" / "out" / "fusion" / f"{window}_chain"
    w.mkdir(parents=True, exist_ok=True)
    (w / "global_assoc.csv").write_bytes(b"frame,cam,track_id,gid\n")
    (Path(root) / match / "plan.json").write_text(json.dumps({"match": match}))
    return w


# ── labels and the timeline ──────────────────────────────────────────────────────────────────

def test_part_labels_follow_the_runs_role():
    assert slices.part_label("full", "h1") == ("First half", "first-half")
    assert slices.part_label("full", "h2") == ("Second half", "second-half")
    assert slices.part_label(None, "h1") == ("Part 1", "part1")          # a legacy game nothing says is a full game
    assert slices.part_label(None, "h2") == ("Part 2", "part2")
    assert slices.part_label("game", "h1") == ("First half", "first-half")
    assert slices.part_label("sample", "h1") == ("Stretch 1 (early)", "stretch1-early")
    assert slices.part_label("sample", "h2") == ("Stretch 2 (late)", "stretch2-late")
    assert slices.part_label("clip", "h1") == ("The clip", "clip")
    assert slices.part_label("clip", "h2") == ("Part 2", "part2")
    assert slices.part_label("full", "h3") == ("Part 3", "part3")
    assert slices.part_label("sample", "h4") == ("Part 4", "part4")


def test_the_timeline_of_the_real_full_game_and_its_sample(signed_in):
    _games()
    from gsconsole import db, models
    with db.session() as s:
        c19 = s.query(models.Game).filter_by(slug="c19").one()
        smp = s.query(models.Game).filter_by(slug="smp").one()
        assert [p["match"] for p in slices.plans_of(s, c19)] == ["c19", "smp"]
        tl = slices.timeline(s, c19)
        ts = slices.timeline(s, smp)
    assert tl["run"] == "c19" and tl["role"] == "full" and tl["max_frames"] == 17982
    assert tl["fps"] == pytest.approx(29.97002997)
    h1, h2 = tl["parts"]
    assert (h1["phase"], h1["label"], h1["word"], h1["frames"]) == ("h1", "First half", "first-half", 85200)
    assert (h2["phase"], h2["label"], h2["frames"]) == ("h2", "Second half", 78840)
    assert (h1["kickoff"], h1["end_mark"]) == (8569 - 8400, 93416 - 8400)
    assert [w["name"] for w in h1["windows"]] == [f"c19_h1aw0{i}" for i in range(1, 8)] + \
        ["smp_h1w01", "c19_h1bw01", "c19_h1bw02"]
    smpw = next(w for w in h1["windows"] if w["name"] == "smp_h1w01")
    assert smpw == {"name": "smp_h1w01", "match": "smp", "lo": 55245, "hi": 72330, "own": False}
    assert h1["windows"][0]["lo"] == 0 and h1["windows"][-1]["hi"] == 85200 and h1["windows"][0]["own"]
    assert [w["match"] for w in h2["windows"]].count("smp") == 2
    # the sample alone: its two stretches
    s1, s2 = ts["parts"]
    assert (s1["label"], s1["word"], s1["frames"], s1["kickoff"], s1["end_mark"]) == \
        ("Stretch 1 (early)", "stretch1-early", 18000, 150, 17832)
    assert (s2["label"], s2["frames"]) == ("Stretch 2 (late)", 171180 + 9480 - 162600)
    assert all(w["own"] for w in s1["windows"] + s2["windows"])


def test_a_synthetic_sample_and_clip_get_their_own_words(signed_in):
    from gsconsole import db, models
    clip = _plan("cob27c1", [("cob27c1_h1w01", "h1", 1, 1000, 3000)], offsets={"camera_01": 0, "camera_02": 7},
                 ref="camera_01", marks_ref={"h1": [1100, 3900]})
    samp = _plan("cob26s1", [("cob26s1_h1w01", "h1", 1, 0, 9000), ("cob26s1_h2w01", "h2", 1, 50000, 9000)],
                 offsets={"camera_01": 0, "camera_02": 7}, ref="camera_01")
    with db.session() as s:
        env = s.query(models.Environment).first()
        cg = models.Game(slug="cob27c1", name="Clip 1", role="clip", plan=clip, environment_id=env.id)
        sg = models.Game(slug="cob26s1", name="Sample 1", role="sample", plan=samp, environment_id=env.id)
        nog = models.Game(slug="cob26f", name="Full", role="full", plan=None, environment_id=env.id)
        s.add_all([cg, sg, nog])
        s.flush()
        tc, ts = slices.timeline(s, cg), slices.timeline(s, sg)
        assert slices.plans_of(s, nog) is None
        with pytest.raises(LookupError, match="no plan"):
            slices.timeline(s, nog)
    assert [(p["phase"], p["label"], p["word"], p["frames"]) for p in tc["parts"]] == [("h1", "The clip", "clip", 3000)]
    assert (tc["parts"][0]["kickoff"], tc["parts"][0]["end_mark"]) == (100, 2900)
    assert [(p["label"], p["kickoff"]) for p in ts["parts"]] == [("Stretch 1 (early)", None), ("Stretch 2 (late)", None)]
    assert slices.folder_name("cob27c1", "clip", 315, 1799) == "cob27c1_clip_00m10-01m00"


def test_a_legacy_games_role_comes_from_its_plans(signed_in, where, monkeypatch):
    """The imported games (c19, smp, smk, smk2) carry no role: smp is the sample c19 was cut around, c19 the full
    game, the smoke windows neither -- labelled 'Part N', never 'First half' (a stretch is no half)."""
    from gsconsole import db, models
    smk = _plan("smk", [("smk_h1w01", "h1", 1, 5000, 9000)])
    g20 = _plan("g20", [("g20_h1w01", "h1", 1, 0, 40000), ("g20_h2w01", "h2", 1, 60000, 40000)])
    smq = _plan("smq", [("smq_h1w01", "h1", 1, 0, 9000)])
    with db.session() as s:
        env = s.query(models.Environment).first()
        s.add_all([models.Game(slug="c19", name="c19", plan=C19, done_matches=["smp"], environment_id=env.id),
                   models.Game(slug="smp", name="smp", plan=SMP, environment_id=env.id),
                   models.Game(slug="smk", name="smk", plan=smk, environment_id=env.id),
                   models.Game(slug="g20", name="g20", plan=g20, environment_id=env.id),
                   models.Game(slug="smq", name="smq", plan=smq, environment_id=env.id),
                   models.Game(slug="lx", name="lx", done_matches=["smq"], environment_id=env.id)])
        s.flush()
        g = {x.slug: x for x in s.query(models.Game)}
        assert all(x.role is None for x in g.values())
        tl = {k: slices.timeline(s, g[k]) for k in ("c19", "smp", "smk", "g20", "smq")}
        job = slices.prepare(s, g["smp"], env, SimpleNamespace(identity=None), "h1", 300, 600)
        jk = slices.prepare(s, g["smk"], env, SimpleNamespace(identity=None), "h1", 300, 600)
    labels = lambda k: [(p["label"], p["word"]) for p in tl[k]["parts"]]      # noqa: E731
    assert tl["smp"]["role"] == "sample"                                # c19's plan `done` names it
    assert labels("smp") == [("Stretch 1 (early)", "stretch1-early"), ("Stretch 2 (late)", "stretch2-late")]
    assert tl["c19"]["role"] == "full" and labels("c19") == [("First half", "first-half"), ("Second half", "second-half")]
    assert tl["smk"]["role"] is None and labels("smk") == [("Part 1", "part1")]       # a smoke window
    assert tl["g20"]["role"] == "full" and labels("g20")[0] == ("First half", "first-half")   # every part >= 20 min
    assert tl["smq"]["role"] == "sample"                                # named in another game's done_matches
    assert (job.role, job.label, job.word) == ("sample", "Stretch 1 (early)", "stretch1-early")
    assert job.name == "smp_stretch1-early_00m10-00m20"
    assert (jk.role, jk.label, jk.name) == (None, "Part 1", "smk_part1_00m10-00m20")
    # the GET says the same role, so the page's mark words follow it
    monkeypatch.setattr(slices, "hub_for", lambda env, cs: (_ for _ in ()).throw(
        PermissionError("development sign-in: no AWS credentials")))
    v = signed_in.get("/api/games/smp/slices").json()
    assert v["role"] == "sample" and v["parts"][0]["label"] == "Stretch 1 (early)"
    v = signed_in.get("/api/games/smk/slices").json()
    assert v["role"] is None and v["parts"][0]["label"] == "Part 1"


def test_the_compact_plans_are_the_real_ones():
    """The tables above are the real c19 / smp plans (only the fields the slice reads)."""
    real = {m: MATCH_FOLDER / "cloud" / m / "plan.json" for m in ("c19", "smp")}
    if not all(p.exists() for p in real.values()):
        pytest.skip("the Sep-19 match folder is not on this machine")
    for m, rows, marks in (("c19", C19_WINDOWS, C19_MARKS), ("smp", SMP_WINDOWS, SMP_MARKS)):
        p = json.loads(real[m].read_text())
        assert [(w["name"], w["half"], w["index"], w["ref_start"], w["frames"]) for w in p["windows"]] == rows
        assert p["marks_ref"] == marks and p["offsets"] == OFFSETS and p["reference"] == "camera_03"
        assert (p.get("done") or None) == (C19_DONE if m == "c19" else None)


# ── availability (moto) ──────────────────────────────────────────────────────────────────────

@mock_aws
def test_the_page_says_which_part_can_be_sliced(signed_in, where):
    _games()
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket="gamescope-test")
    put = lambda k, b=b"x": s3.put_object(Bucket="gamescope-test", Key=f"matches/{k}", Body=b)   # noqa: E731
    put("c19/plan.json", json.dumps(C19).encode())
    put("smp/plan.json", json.dumps(SMP).encode())
    put("c19/delivery/zips/c19_h1_data_v1.zip")
    put("c19/delivery/zips/c19_h1_data_v2.zip")
    for c in CAMS:
        put(f"c19/delivery/proxies/{c}_h1.mp4")
        if c != "camera_02":
            put(f"c19/delivery/proxies/{c}_h2.mp4")
    r = signed_in.get("/api/games/c19/slices")
    assert r.status_code == 200, r.text
    v = r.json()
    h1, h2 = v["parts"]
    assert h1["available"] and h1["problems"] == [] and h1["zip_version"] == 2
    until = dt.datetime.fromisoformat(h1["available_until"])
    assert abs((until - dt.datetime.now(dt.timezone.utc)) - dt.timedelta(days=30)) < dt.timedelta(hours=1)
    assert not h2["available"] and h2["zip_version"] is None
    assert h2["problems"] == ["no data zip yet: the part is still processing", "the 720p videos are missing for camera_02"]
    assert v["slices"] == [] and v["job"] is None and v["max_frames"] == 17982


def test_the_page_never_fails_on_the_hub(signed_in, where, monkeypatch):
    _games()

    def dev(env, cs):
        raise PermissionError("development sign-in: no AWS credentials")
    monkeypatch.setattr(slices, "hub_for", dev)
    v = signed_in.get("/api/games/c19/slices").json()
    assert [p["available"] for p in v["parts"]] == [False, False]
    assert "development preview" in v["parts"][0]["problems"][0] and v["parts"][0]["frames"] == 85200

    from botocore.exceptions import ClientError

    class Denied:
        def size(self, key):
            return 1

        def list(self, prefix):
            raise ClientError({"Error": {"Code": "AccessDenied", "Message": "no"}}, "ListObjectsV2")
    monkeypatch.setattr(slices, "hub_for", lambda env, cs: Denied())
    v = signed_in.get("/api/games/c19/slices").json()
    assert v["parts"][1]["problems"] == ["the hub could not be read: AWS refused ListObjectsV2: your role lacks a "
                                         "permission the slice needs (AccessDenied)"]

    def gone(env, cs):
        raise PermissionError("your sign-in has expired -- sign in again")
    monkeypatch.setattr(slices, "hub_for", gone)
    assert signed_in.get("/api/games/c19/slices").status_code == 401        # the sign-in page, never a 500
    assert signed_in.get("/api/games/nope/slices").status_code == 404


# ── starting a slice ─────────────────────────────────────────────────────────────────────────

def test_a_slice_request_is_validated(signed_in, where, monkeypatch):
    c19_id, _ = _games()
    post = lambda body, slug="c19": signed_in.post(f"/api/games/{slug}/slices", json=body)   # noqa: E731
    assert post({"phase": "h1", "from_f": 900, "to_f": 900}).status_code == 400
    r = post({"phase": "h1", "from_f": 85000, "to_f": 85300})
    assert r.status_code == 400 and "inside First half" in r.json()["detail"]
    assert post({"phase": "h1", "from_f": -1, "to_f": 300}).status_code == 400
    r = post({"phase": "h1", "from_f": 0, "to_f": 17983})
    assert r.status_code == 400 and "at most 10 minutes" in r.json()["detail"]
    assert post({"phase": "h3", "from_f": 0, "to_f": 300}).status_code == 400
    assert post({"phase": "h1", "from_f": 0, "to_f": 300}, slug="nope").status_code == 404
    from gsconsole import db, models
    with db.session() as s:
        s.add(models.Game(slug="bare", name="bare", role="sample", environment_id=s.query(models.Environment).first().id))
    assert post({"phase": "h1", "from_f": 0, "to_f": 300}, slug="bare").status_code == 404
    # one slice at a time, app-wide
    with db.session() as s:
        g = s.query(models.Game).filter_by(slug="c19").one()
        busy = slices.prepare(s, g, s.query(models.Environment).first(), SimpleNamespace(identity=None), "h2", 0, 300)
    busy.state = "running"
    slices._JOBS[busy.id] = busy
    r = post({"phase": "h1", "from_f": 0, "to_f": 17982})
    assert r.status_code == 409 and "one at a time" in r.json()["detail"]
    assert signed_in.post("/api/slices/cache/clear").status_code == 409
    busy.state, busy.ended = "failed", busy.created


def test_a_slice_end_to_end(signed_in, where, monkeypatch):
    """Window c19_h1aw01 linked from the laptop's pulls, c19_h1aw02 pulled from the hub off its finished re-run; then
    fetch() into the slices folder with the contract's arguments; SLICE.txt + the commands; a second slice reuses."""
    c19_id, _ = _games(where.pulls)
    _world(where.pulls, "c19", "c19_h1aw01")                      # the laptop already pulled this one
    _world(where.pulls, "c19", "c19_h1aw02")                      # ... and this one, but a re-run replaced it
    store = _hub(where.hub)
    monkeypatch.setattr(cv, "hub_store", lambda env, sess: store)
    from gsconsole import db, models
    with db.session() as s:
        old = models.Run(game_id=c19_id, kind="rerun", match="c19", state="done", windows=["c19_h1aw02"])
        s.add(old)
        s.flush()
        rr = models.Run(game_id=c19_id, kind="rerun", match="c19", state="done", windows=["c19_h1aw02", "c19_h1aw03"])
        s.add(rr)
        s.add(models.Run(game_id=c19_id, kind="rerun", match="c19", state="running", windows=["c19_h1aw02"]))
        s.flush()
        rid = rr.id
    work = config.slice_work_dir()
    pulls, fetched = [], []

    def fake_pull(store_, match, window, dest, log=print, lean=False, rerun=None, slim=False, jobs=1):
        assert store_ is store
        assert slim and jobs > 1                    # eve-9: the slice pull is slim and parallel
        pulls.append({"match": match, "window": window, "dest": Path(dest), "lean": lean, "rerun": rerun})
        log(f"pulled {window}")
        _world(dest, match, window)
        return Path(dest) / match / window / "match"

    def fake_fetch(store_, match, phase, from_s, to_s, clips_root, **kw):
        fetched.append({"match": match, "phase": phase, "from_s": from_s, "to_s": to_s, "clips_root": Path(clips_root),
                        **kw})
        wr = Path(kw["windows_root"])
        for w in ("c19_h1aw01", "c19_h1aw02"):                   # inspect reads the windows from here
            assert (wr / "c19" / w / "match" / "out" / "fusion" / f"{w}_chain" / "global_assoc.csv").exists()
        d = Path(clips_root) / kw["name"]
        d.mkdir(parents=True)
        f0, f1 = round(from_s * 30000 / 1001), round(to_s * 30000 / 1001)
        (d / "clip.json").write_text(json.dumps({"match": match, "half": phase, "frames": [f0, f1],
                                                 "zip": f"c19_h1_data_v{kw['version']}.zip"}))
        (d / "rig.json").write_text("{}")
        (d / "inspect.json").write_text("{}")
        kw["log"](f"clip {kw['name']}: half {phase}")
        return d
    monkeypatch.setattr(cv.mod("match_worker"), "pull_window", fake_pull)
    monkeypatch.setattr(cv.mod("fetch_clip"), "fetch", fake_fetch)

    r = signed_in.post("/api/games/c19/slices", json={"phase": "h1", "from_f": 8000, "to_f": 9000})
    assert r.status_code == 202, r.text
    job = r.json()["job"]
    name = "c19_first-half_04m26-05m00"
    assert job["name"] == name and job["label"] == "First half" and job["state"] in ("queued", "running", "done")
    j = _wait(job["id"])
    v = j.view()
    assert v["state"] == "done", v
    assert v["stage"] == "done" and v["stage_label"] == "Done" and v["error"] is None
    # the windows: one link into the laptop's pulls (never a copy), one pull of the finished re-run
    link = work / "windows" / "c19" / "c19_h1aw01"
    assert slices.is_link(link) and link.resolve() == (where.pulls / "c19" / "c19_h1aw01").resolve()
    assert (work / "windows" / "c19" / "plan.json").read_text() == json.dumps({"match": "c19"})
    assert pulls == [{"match": "c19", "window": "c19_h1aw02", "dest": work / "windows", "lean": True,
                      "rerun": {"id": rid}}]
    # fetch(): the contract's arguments
    (f,) = fetched
    assert (f["match"], f["phase"], f["name"], f["version"]) == ("c19", "h1", name, 3)
    assert f["from_s"] * 30000 / 1001 == pytest.approx(8000) and f["to_s"] * 30000 / 1001 == pytest.approx(9000)
    assert f["clips_root"] == config.slices_dir() / "c19"
    assert f["cache_root"] == work / "cache" and f["windows_root"] == work / "windows"
    assert f["host_root"] == r"D:\Gamescope\Slices\c19"
    # the result + the commands the user runs
    host = rf"D:\Gamescope\Slices\c19\{name}"
    assert v["result"]["name"] == name and v["result"]["host_path"] == host and v["result"]["inspect"] is True
    assert v["result"]["commands"] == {
        "inspect_rig": rf'& "D:\Gamescope\CV\.venv\Scripts\python.exe" "D:\Gamescope\CV\inspect_rig.py" '
                       rf'--config "{host}\inspect.json" --clip {name}',
        "scrubviz": rf'& "D:\Gamescope\CV\.venv\Scripts\python.exe" "D:\Gamescope\CV\scrub_server.py" '
                    rf'--config "{host}\rig.json" --fusion-dir "{host}\out\fusion\{name}" --clip {name}'}
    assert any("pulled c19_h1aw02" in x for x in v["log"]) and any(f"clip {name}" in x for x in v["log"])
    # SLICE.txt + slice.json
    d = where.out / "c19" / name
    txt = (d / "SLICE.txt").read_text(encoding="utf-8")
    assert f"Gamescope slice -- {name}" in txt and "Run        c19 (the full game)" in txt
    assert "Part       First half" in txt and "Slice      04:26 - 05:00 on the part's clock (frames 8,000 - 9,000" in txt
    assert "Reference  camera_03's recording 09:07 - 09:41 (frames 16,400 - 17,400)" in txt
    assert "Data       c19_h1_data_v3.zip (version 3)" in txt
    assert f"c19_h1aw01 (c19, linked), c19_h1aw02 (c19, pulled r{rid})" in txt
    assert v["result"]["commands"]["inspect_rig"] in txt and v["result"]["commands"]["scrubviz"] in txt
    meta = json.loads((d / "slice.json").read_text())
    assert (meta["run"], meta["role"], meta["part"], meta["from_f"], meta["to_f"]) == ("c19", "full", "First half", 8000, 9000)
    assert (meta["reference_from_f"], meta["zip_version"], meta["made_by"]) == (16400, 3, "arn:aws:iam::123456789012:user/tester")
    assert [w["from"] for w in meta["windows"]] == ["linked", "pulled"]
    assert not list(d.glob(".*"))                                         # slice.json's temporary is gone
    # the page lists it; the newest job rides along
    pg = signed_in.get("/api/games/c19/slices")
    assert pg.status_code == 200
    assert pg.json()["role"] == "full" and pg.json()["job"]["stage_label"] == "Done"
    from gsconsole import db as _db
    with _db.session() as s:
        acts = [a.action for a in s.query(models.AuditLog).filter_by(game_id=c19_id)]
    assert "slice.start" in acts and "slice.done" in acts
    lst = slices.list_slices("c19")
    assert [(x["name"], x["label"], x["phase"], x["from_f"], x["to_f"], x["inspect"]) for x in lst] == \
        [(name, "First half", "h1", 8000, 9000, True)]
    assert lst[0]["seconds"] == pytest.approx(33.4) and lst[0]["size_bytes"] > 0 and lst[0]["host_path"] == host
    assert lst[0]["incomplete"] is False and lst[0]["commands"] == v["result"]["commands"]
    assert lst[0]["made"] == meta["made"] and slices._when(lst[0]["made"]).utcoffset() == dt.timedelta(0)
    assert signed_in.get(f"/api/slices/jobs/{job['id']}").json()["state"] == "done"
    # a second slice over the same windows: both reused, nothing pulled again
    r2 = signed_in.post("/api/games/c19/slices", json={"phase": "h1", "from_f": 8100, "to_f": 8900})
    assert r2.status_code == 202
    j2 = _wait(r2.json()["job"]["id"])
    assert j2.state == "done" and len(pulls) == 1
    assert sum("reused" in x for x in j2.view()["log"]) == 2


def test_the_samples_window_comes_from_the_original_run(signed_in, where, monkeypatch):
    """A window of the match the full game was cut around is pulled as it was (the re-runs of THIS run cover only
    its own windows), and with no pulls root it is pulled from the hub."""
    c19_id, _ = _games(None)
    store = _hub(where.hub)
    monkeypatch.setattr(cv, "hub_store", lambda env, sess: store)
    pulls = []

    def fake_pull(store_, match, window, dest, log=print, lean=False, rerun=None, slim=False, jobs=1):
        pulls.append((match, window, lean, rerun))
        _world(dest, match, window)

    def fake_fetch(store_, match, phase, from_s, to_s, clips_root, **kw):
        d = Path(clips_root) / kw["name"]
        d.mkdir(parents=True)
        (d / "clip.json").write_text(json.dumps({"zip": "c19_h1_data_v3.zip"}))
        return d
    monkeypatch.setattr(cv.mod("match_worker"), "pull_window", fake_pull)
    monkeypatch.setattr(cv.mod("fetch_clip"), "fetch", fake_fetch)
    r = signed_in.post("/api/games/c19/slices", json={"phase": "h1", "from_f": 60000, "to_f": 61000})
    j = _wait(r.json()["job"]["id"])
    assert j.state == "done" and pulls == [("smp", "smp_h1w01", True, None)]
    assert j.result["inspect"] is False
    txt = (where.out / "c19" / j.name / "SLICE.txt").read_text(encoding="utf-8")
    assert "Inspect    not built" in txt and "inspect_rig.py" not in txt and "scrub_server.py" in txt


def test_a_window_pull_cut_short_is_never_reused(signed_in, where, monkeypatch):
    """A pull killed mid-extract (a restart) can leave global_assoc.csv without the rest of the world: only a window
    with a source record -- written after the pull returned, dropped before a pull starts -- is reused."""
    _games(None)
    store = _hub(where.hub)
    monkeypatch.setattr(cv, "hub_store", lambda env, sess: store)
    work = config.slice_work_dir() / "windows"
    pulls, cut = [], {"next": True}

    def pull(store_, match, window, dest, log=print, lean=False, rerun=None, slim=False, jobs=1):
        pulls.append(window)
        _world(dest, match, window)                          # global_assoc.csv lands first ...
        if cut["next"]:
            cut["next"] = False
            raise RuntimeError("killed while extracting the 9h checkpoint")   # ... the rest never does
    monkeypatch.setattr(cv.mod("match_worker"), "pull_window", pull)
    monkeypatch.setattr(cv.mod("fetch_clip"), "fetch", _fetch_makes(where))

    def slice_once():
        r = signed_in.post("/api/games/c19/slices", json={"phase": "h1", "from_f": 100, "to_f": 900})
        return _wait(r.json()["job"]["id"])

    def how(j):
        return [x.strip() for x in j.view()["log"] if x.strip().startswith("c19_h1aw01 (c19):")]
    j1 = slice_once()
    assert j1.state == "failed" and "killed" in j1.error
    assert slices._complete(work, "c19", "c19_h1aw01") and "c19_h1aw01" not in slices._sources(work, "c19")
    j2 = slice_once()
    assert j2.state == "done" and how(j2) == ["c19_h1aw01 (c19): pulled"] and pulls == ["c19_h1aw01"] * 2
    j3 = slice_once()
    assert how(j3) == ["c19_h1aw01 (c19): reused"] and len(pulls) == 2
    # the world goes incomplete; its re-pull is cut short too: the old record must not vouch for it
    (slices.cv.mod("match_join").world_dir(work, "c19", "c19_h1aw01") / "global_assoc.csv").unlink()
    cut["next"] = True
    j4 = slice_once()
    assert j4.state == "failed" and "c19_h1aw01" not in slices._sources(work, "c19")
    j5 = slice_once()
    assert j5.state == "done" and how(j5) == ["c19_h1aw01 (c19): pulled"] and len(pulls) == 4


def test_cancel_stops_at_the_next_log_line_and_keeps_no_folder(signed_in, where, monkeypatch):
    c19_id, _ = _games(where.pulls)
    _world(where.pulls, "c19", "c19_h1aw01")
    store = _hub(where.hub)
    monkeypatch.setattr(cv, "hub_store", lambda env, sess: store)
    inside = threading.Event()

    def slow_fetch(store_, match, phase, from_s, to_s, clips_root, **kw):
        d = Path(clips_root) / kw["name"]
        d.mkdir(parents=True)
        (d / "cams").mkdir()
        inside.set()
        for _ in range(1500):
            kw["log"]("cutting ...")
            time.sleep(0.01)
        raise AssertionError("never cancelled")
    monkeypatch.setattr(cv.mod("fetch_clip"), "fetch", slow_fetch)
    r = signed_in.post("/api/games/c19/slices", json={"phase": "h1", "from_f": 100, "to_f": 900})
    jid = r.json()["job"]["id"]
    assert inside.wait(10)
    c = signed_in.post(f"/api/slices/jobs/{jid}/cancel")
    assert c.status_code == 200
    j = _wait(jid)
    assert j.state == "cancelled" and j.error is None
    assert (j.stage, j.view()["stage_label"]) == ("fetching", "Cutting the videos and slicing the data")
    assert not (where.out / "c19" / j.name).exists()
    from gsconsole import db, models
    with db.session() as s:
        acts = [a.action for a in s.query(models.AuditLog).filter_by(game_id=c19_id)]
    assert "slice.cancel" in acts and "slice.cancelled" in acts
    assert signed_in.post("/api/slices/jobs/nope/cancel").status_code == 404


def test_an_expired_sign_in_fails_the_job_plainly(signed_in, where, monkeypatch):
    _games(where.pulls)
    store = _hub(where.hub)
    monkeypatch.setattr(cv, "hub_store", lambda env, sess: store)
    fc = cv.mod("fetch_clip")
    real = fc.check_inputs

    def check_then_expire(*a, **k):
        out = real(*a, **k)
        slices.running().session.expires = dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=1)
        return out
    monkeypatch.setattr(fc, "check_inputs", check_then_expire)
    r = signed_in.post("/api/games/c19/slices", json={"phase": "h1", "from_f": 100, "to_f": 900})
    j = _wait(r.json()["job"]["id"])
    assert j.state == "failed" and j.error == slices.EXPIRED and j.stage == "checking"


def _fetch_makes(where, expire=False):
    """A fetch() that leaves a whole slice folder; optionally the sign-in expires while it runs (the inspect build is
    minutes of re-encoding with no AWS)."""
    def fetch(store_, match, phase, from_s, to_s, clips_root, **kw):
        d = Path(clips_root) / kw["name"]
        d.mkdir(parents=True, exist_ok=True)
        (d / "clip.json").write_text(json.dumps({"half": phase, "frames": [100, 900], "zip": "c19_h1_data_v3.zip"}))
        (d / "rig.json").write_text("{}")
        if expire:
            slices.running().session.expires = dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=1)
        return d
    return fetch


def test_an_expiry_after_fetch_never_costs_the_slice(signed_in, where, monkeypatch):
    """The labelling makes no AWS call: a sign-in that expires during the inspect build must not fail the job, and
    no expiry after fetch() returned may remove the finished folder."""
    _games(where.pulls)
    _world(where.pulls, "c19", "c19_h1aw01")
    store = _hub(where.hub)
    monkeypatch.setattr(cv, "hub_store", lambda env, sess: store)
    monkeypatch.setattr(cv.mod("fetch_clip"), "fetch", _fetch_makes(where, expire=True))
    j = _wait(signed_in.post("/api/games/c19/slices", json={"phase": "h1", "from_f": 100, "to_f": 900}).json()["job"]["id"])
    d = where.out / "c19" / j.name
    assert j.state == "done" and j.error is None and not j.session.alive
    assert (d / "clip.json").exists() and (d / "slice.json").exists() and (d / "SLICE.txt").exists()


def test_a_session_error_after_fetch_keeps_the_folder(signed_in, where, monkeypatch):
    """The belt: whatever raises an expiry after fetch() returned, the fetched folder stays (listed incomplete)."""
    _games(where.pulls)
    _world(where.pulls, "c19", "c19_h1aw01")
    store = _hub(where.hub)
    monkeypatch.setattr(cv, "hub_store", lambda env, sess: store)
    monkeypatch.setattr(cv.mod("fetch_clip"), "fetch", _fetch_makes(where))

    def gone(job, d, used):
        raise slices.SessionExpired(slices.EXPIRED)
    monkeypatch.setattr(slices, "label_slice", gone)
    j = _wait(signed_in.post("/api/games/c19/slices", json={"phase": "h1", "from_f": 100, "to_f": 900}).json()["job"]["id"])
    assert j.state == "failed" and j.error == slices.EXPIRED and j.stage == "labelling"
    assert (where.out / "c19" / j.name / "clip.json").exists()
    assert [(x["name"], x["incomplete"]) for x in slices.list_slices("c19")] == [(j.name, True)]


def test_the_job_names_its_stage_in_plain_words(signed_in, where):
    _games()
    from gsconsole import db, models
    with db.session() as s:
        g = s.query(models.Game).filter_by(slug="c19").one()
        job = slices.prepare(s, g, s.query(models.Environment).first(), SimpleNamespace(identity=None), "h1", 0, 300)
    v = job.view()
    assert (v["stage"], v["stage_label"]) == ("queued", "Waiting to start")
    for key, words in slices.STAGES.items():
        job.stage = key
        assert job.view()["stage"] == key and job.view()["stage_label"] == words
    assert slices.stage_label("windows") == "Getting the window worlds inspect_rig needs"
    assert slices.stage_label("done") == "Done"


def test_slice_json_is_the_last_file_the_labelling_writes(signed_in, where):
    """slice.json marks a finished slice: a labelling that fails on SLICE.txt must leave none."""
    _games()
    from gsconsole import db, models
    with db.session() as s:
        g = s.query(models.Game).filter_by(slug="c19").one()
        job = slices.prepare(s, g, s.query(models.Environment).first(), SimpleNamespace(identity=None), "h1", 100, 900)
    d = where.out / "c19" / job.name
    d.mkdir(parents=True)
    (d / "clip.json").write_text(json.dumps({"zip": "c19_h1_data_v3.zip"}))
    (d / "SLICE.txt").mkdir()                                # SLICE.txt cannot be written
    with pytest.raises(OSError):
        slices.label_slice(job, d, [])
    assert not (d / "slice.json").exists()
    (d / "SLICE.txt").rmdir()
    out = slices.label_slice(job, d, [])
    assert out["name"] == job.name and json.loads((d / "slice.json").read_text())["part"] == "First half"


def test_a_part_not_delivered_fails_with_the_clip_refusal(signed_in, where, monkeypatch):
    _games(None)
    store = _hub(where.hub, zips=(), proxies=(("h1", ["camera_01"]),))
    monkeypatch.setattr(cv, "hub_store", lambda env, sess: store)
    r = signed_in.post("/api/games/c19/slices", json={"phase": "h1", "from_f": 100, "to_f": 900})
    j = _wait(r.json()["job"]["id"])
    assert j.state == "failed" and "is not delivered yet" in j.error and "camera_02" in j.error
    assert not (where.out / "c19").exists() or not any((where.out / "c19").iterdir())


@pytest.mark.parametrize("skew_s", [-3600, 3600])
def test_a_failed_reslice_keeps_the_earlier_slice_of_that_name(signed_in, where, monkeypatch, skew_s):
    """fetch() refuses before it replaces a slice (the folder is open in inspect_rig, the zip vanished): the earlier
    slice of the same name is the user's, not this job's half-made one -- whatever the mount's clock says against
    the container's (+3600: the host clock ahead of the WSL2 VM after a sleep)."""
    _games(where.pulls)
    _world(where.pulls, "c19", "c19_h1aw01")
    store = _hub(where.hub)
    monkeypatch.setattr(cv, "hub_store", lambda env, sess: store)
    fc = cv.mod("fetch_clip")
    name = slices.folder_name("c19", "first-half", 100, 900)
    old = _slice(where.out, "c19", name, meta={"part": "First half", "made": "2026-10-05T10:00:00+00:00"})
    t = time.time() + skew_s
    os.utime(old / "clip.json", (t, t))

    def refuse(store_, match, phase, from_s, to_s, clips_root, **kw):
        raise fc.ClipError(f"{Path(clips_root) / kw['name']} is in use -- close what has it open, then re-run")
    monkeypatch.setattr(fc, "fetch", refuse)
    j = _wait(signed_in.post("/api/games/c19/slices", json={"phase": "h1", "from_f": 100, "to_f": 900}).json()["job"]["id"])
    assert j.state == "failed" and "is in use" in j.error and (old / "clip.json").exists()
    assert (old / "slice.json").exists()


def test_a_half_made_reslice_goes_and_the_earlier_slice_comes_back(signed_in, where, monkeypatch):
    """The earlier slice of the span is set aside whole before fetch(); fetch() builds a new folder and then fails: the
    half-made one goes -- whatever the mount's clock says (stamped EARLIER than the container's start: the VM clock
    ahead) -- and the earlier slice comes back as it was."""
    _games(where.pulls)
    _world(where.pulls, "c19", "c19_h1aw01")
    store = _hub(where.hub)
    monkeypatch.setattr(cv, "hub_store", lambda env, sess: store)
    fc = cv.mod("fetch_clip")
    name = slices.folder_name("c19", "first-half", 100, 900)
    old = _slice(where.out, "c19", name, meta={"part": "First half"})
    (old / "mark.txt").write_text("the earlier one")
    t = time.time() - 7200
    os.utime(old / "clip.json", (t, t))

    def build_then_fail(store_, match, phase, from_s, to_s, clips_root, **kw):
        d = Path(clips_root) / kw["name"]
        assert not d.exists()                              # the earlier slice is set aside, not under fetch's rmtree
        (d / "cams").mkdir(parents=True)
        (d / "clip.json").write_text(json.dumps({"half": phase, "frames": [100, 900]}))
        t1 = time.time() - 3600
        os.utime(d / "clip.json", (t1, t1))
        raise RuntimeError("the inspect build broke")
    monkeypatch.setattr(fc, "fetch", build_then_fail)
    j = _wait(signed_in.post("/api/games/c19/slices", json={"phase": "h1", "from_f": 100, "to_f": 900}).json()["job"]["id"])
    assert j.state == "failed" and "inspect build broke" in j.error
    assert (old / "mark.txt").read_text() == "the earlier one" and (old / "slice.json").exists()
    assert not (old / "cams").exists()
    assert not [p for p in (where.out / "c19").iterdir() if p.name.startswith(slices.TOMB)]


def test_a_reslice_of_a_slice_open_in_a_viewer_changes_nothing(signed_in, where, monkeypatch):
    """The earlier slice cannot be set aside (Windows refuses the rename while a viewer holds a file in it): the job
    fails plainly before fetch() runs, and the earlier slice stays whole and listed (fetch's own rmtree would have
    stopped half-way at the held file and left a folder that still has its slice.json)."""
    _games(where.pulls)
    _world(where.pulls, "c19", "c19_h1aw01")
    store = _hub(where.hub)
    monkeypatch.setattr(cv, "hub_store", lambda env, sess: store)
    fc = cv.mod("fetch_clip")
    name = slices.folder_name("c19", "first-half", 100, 900)
    old = _slice(where.out, "c19", name, meta={"part": "First half"})
    called = []
    monkeypatch.setattr(fc, "fetch", lambda *a, **k: called.append(1))
    real = os.rename

    def held(src, dst):
        if Path(src) == where.out / "c19" / name:
            raise PermissionError(32, "The process cannot access the file because it is being used by another process")
        return real(src, dst)
    monkeypatch.setattr(slices.os, "rename", held)
    j = _wait(signed_in.post("/api/games/c19/slices", json={"phase": "h1", "from_f": 100, "to_f": 900}).json()["job"]["id"])
    assert j.state == "failed" and j.error.startswith(f"the earlier slice {name} is open in another program")
    assert called == [] and (old / "clip.json").exists() and (old / "slice.json").exists()
    assert [x["name"] for x in slices.list_slices("c19") if not x["incomplete"]] == [name]


def test_a_finished_reslice_replaces_the_earlier_one(signed_in, where, monkeypatch):
    _games(where.pulls)
    _world(where.pulls, "c19", "c19_h1aw01")
    store = _hub(where.hub)
    monkeypatch.setattr(cv, "hub_store", lambda env, sess: store)
    monkeypatch.setattr(cv.mod("fetch_clip"), "fetch", _fetch_makes(where))
    name = slices.folder_name("c19", "first-half", 100, 900)
    old = _slice(where.out, "c19", name, meta={"part": "First half"})
    (old / "mark.txt").write_text("the earlier one")
    j = _wait(signed_in.post("/api/games/c19/slices", json={"phase": "h1", "from_f": 100, "to_f": 900}).json()["job"]["id"])
    assert j.state == "done" and not (old / "mark.txt").exists() and (old / "slice.json").exists()
    assert not [p for p in (where.out / "c19").iterdir() if p.name.startswith(slices.TOMB)]


def test_errors_read_plainly():
    from botocore.exceptions import ClientError
    fc = cv.mod("fetch_clip")
    assert slices.plain_error(ClientError({"Error": {"Code": "ExpiredToken"}}, "GetObject")) == slices.EXPIRED
    assert slices.plain_error(PermissionError("your sign-in has expired -- sign in again")) == slices.EXPIRED
    assert slices.plain_error(fc.ClipError("c19 h1 is not delivered yet")) == "c19 h1 is not delivered yet"
    assert slices.plain_error(ValueError("boom")) == "ValueError: boom"


# ── the slices folder and the cache ──────────────────────────────────────────────────────────

def _slice(out, run, name, frames=(100, 400), meta=None):
    d = out / run / name
    d.mkdir(parents=True)
    (d / "clip.json").write_text(json.dumps({"half": "h1", "frames": list(frames), "fetched": "2026-10-05 10:00:00"}))
    if meta:
        (d / "slice.json").write_text(json.dumps(meta))
    return d


def test_list_and_delete_stay_inside_the_runs_folder(signed_in, where):
    """slice.json marks a finished slice; every other folder of a run is listed INCOMPLETE (no commands, Delete
    allowed); the live job's folder and dot-folders never show; 'made' is UTC, never clip.json's zone-less time."""
    _games()
    a = _slice(where.out, "c19", "c19_first-half_00m03-00m13",
               meta={"part": "First half", "phase": "h1", "from_f": 100, "to_f": 400, "made": "2026-10-05T10:00:00+00:00"})
    a2 = _slice(where.out, "c19", "c19_first-half_00m20-00m30",
                meta={"part": "First half", "phase": "h1", "from_f": 600, "to_f": 900, "made": "2026-10-05T09:30:00-01:00"})
    b = _slice(where.out, "smp", "smp_stretch1-early_00m00-00m10")             # clip.json, no slice.json
    (b / "inspect.json").write_text("{}")                                       # inspect built, paths not rehomed
    bare = where.out / "c19" / "not_a_slice"                                    # what a restart before clip.json left
    (bare / "cams").mkdir(parents=True)
    (bare / "cams" / "camera_01.mp4").write_bytes(b"v" * 300)
    (where.out / "c19" / ".deleting-old-1a2b").mkdir()
    (where.out / "c19" / "stray.txt").write_text("x")
    by = {x["name"]: x for x in slices.list_slices()}
    assert sorted(by) == sorted([a.name, a2.name, b.name, bare.name])
    assert [x["name"] for x in slices.list_slices("smp")] == [b.name]
    fa, fb, fn = by[a.name], by[b.name], by[bare.name]
    assert (fa["label"], fa["run"], fa["incomplete"], fa["made"]) == ("First half", "c19", False, "2026-10-05T10:00:00+00:00")
    assert fa["commands"]["scrubviz"].endswith(f"--clip {a.name}") and not fa["inspect"]
    assert (fb["incomplete"], fb["commands"], fb["inspect"], fb["label"], fb["phase"], fb["from_f"]) == \
        (True, None, False, "", "h1", 100)
    assert fb["made"] != "2026-10-05 10:00:00" and slices._when(fb["made"]).utcoffset() == dt.timedelta(0)
    assert (fn["incomplete"], fn["commands"], fn["from_f"], fn["size_bytes"]) == (True, None, None, 300)
    assert fn["host_path"] == r"D:\Gamescope\Slices\c19\not_a_slice"
    # newest first by the instant, not the text: 09:30-01:00 is 10:30 UTC
    c19 = [x["name"] for x in slices.list_slices("c19") if not x["incomplete"]]
    assert c19 == [a2.name, a.name]
    for bad in ("../smp/" + b.name, "..", "nothere", "", "c19_first-half_00m03-00m13/..", ".deleting-old-1a2b",
                "stray.txt", "."):
        with pytest.raises(LookupError):
            slices.delete_slice("c19", bad)
    assert b.exists() and bare.exists() and (where.out / "c19" / ".deleting-old-1a2b").exists()
    assert signed_in.delete("/api/games/c19/slices/nothere").status_code == 404
    assert signed_in.delete(f"/api/games/c19/slices/{b.name}").status_code == 404        # another run's slice
    r = signed_in.delete(f"/api/games/c19/slices/{a.name}")
    assert r.status_code == 200 and r.json() == {"deleted": a.name} and not a.exists() and b.exists()
    assert signed_in.delete(f"/api/games/c19/slices/{bare.name}").status_code == 200       # an incomplete one too
    assert signed_in.delete(f"/api/games/smp/slices/{b.name}").status_code == 200
    assert not bare.exists() and not b.exists()
    assert sorted(p.name for p in (where.out / "c19").iterdir()) == [".deleting-old-1a2b", a2.name, "stray.txt"]


def test_the_live_jobs_folder_is_not_listed_and_cannot_be_deleted(signed_in, where, monkeypatch):
    """While a slice is being made its folder holds a clip.json whose rig.json still names the container's paths:
    it is never offered (nor its commands) until the job ends."""
    _games()
    monkeypatch.setattr(slices, "hub_for", lambda env, cs: (_ for _ in ()).throw(
        PermissionError("development sign-in: no AWS credentials")))
    from gsconsole import db, models
    with db.session() as s:
        g = s.query(models.Game).filter_by(slug="c19").one()
        live = slices.prepare(s, g, s.query(models.Environment).first(), SimpleNamespace(identity=None), "h1", 100, 400)
    live.state = "running"
    slices._JOBS[live.id] = live
    try:
        d = _slice(where.out, "c19", live.name)
        (d / "rig.json").write_text(json.dumps({"data_root": f"/slices/c19/{live.name}"}))
        assert slices.list_slices("c19") == [] and signed_in.get("/api/games/c19/slices").json()["slices"] == []
        with pytest.raises(slices.Busy, match="being made right now"):
            slices.delete_slice("c19", live.name)
        assert signed_in.delete(f"/api/games/c19/slices/{live.name}").status_code == 409 and d.exists()
    finally:
        live.state, live.ended = "failed", live.created
    assert [(x["name"], x["incomplete"]) for x in slices.list_slices("c19")] == [(live.name, True)]
    assert slices.delete_slice("c19", live.name) and not d.exists()


def test_delete_refuses_whole_while_a_viewer_holds_a_file(signed_in, where, monkeypatch):
    """The rename to a tombstone comes first: refused (a viewer holds a file) -> 409 in plain words, NOTHING removed,
    the slice still listed; once it goes through, a tombstone the removal could not finish is hidden and left for
    Clear the slice cache."""
    _games()
    a = _slice(where.out, "c19", "c19_first-half_00m03-00m13", meta={"part": "First half", "made": "2026-10-05T10:00:00+00:00"})
    (a / "cams").mkdir()
    (a / "cams" / "camera_01.mp4").write_bytes(b"v" * 700)
    real_rename = os.rename

    def held(src, dst, *k, **kw):
        if Path(src).resolve() == a.resolve():
            raise PermissionError(13, "Access is denied", str(src))
        return real_rename(src, dst, *k, **kw)
    monkeypatch.setattr(slices.os, "rename", held)
    with pytest.raises(slices.Busy, match="open in another program -- close inspect_rig / scrubviz / the player"):
        slices.delete_slice("c19", a.name)
    r = signed_in.delete(f"/api/games/c19/slices/{a.name}")
    assert r.status_code == 409 and "then delete again" in r.json()["detail"]
    assert (a / "clip.json").exists() and (a / "slice.json").exists() and (a / "cams" / "camera_01.mp4").exists()
    assert [x["name"] for x in slices.list_slices("c19")] == [a.name]
    monkeypatch.setattr(slices.os, "rename", real_rename)
    # the rename goes through, the tombstone's removal does not (a file still held): logged, never raised
    real_remove, held_once = slices.remove_tree, {"on": True}

    def stuck(p):
        if held_once["on"] and Path(p).name.startswith(slices.TOMB):
            raise PermissionError(13, "in use", str(p))
        return real_remove(p)
    monkeypatch.setattr(slices, "remove_tree", stuck)
    assert slices.delete_slice("c19", a.name) == a and not a.exists()
    (tomb,) = [p for p in (where.out / "c19").iterdir()]
    assert tomb.name.startswith(f".deleting-{a.name}-") and slices.list_slices("c19") == []
    held_once["on"] = False
    assert signed_in.post("/api/slices/cache/clear").json()["freed_bytes"] >= 700
    assert list((where.out / "c19").iterdir()) == []


@pytest.mark.skipif(os.name != "nt", reason="Windows refuses to rename a folder holding an open file")
def test_delete_of_a_slice_open_in_a_viewer_on_windows(signed_in, where):
    _games()
    a = _slice(where.out, "c19", "c19_first-half_00m03-00m13", meta={"part": "First half", "made": "2026-10-05T10:00:00+00:00"})
    (a / "inspect" / "data").mkdir(parents=True)
    f = a / "inspect" / "data" / "camera_01.mp4"
    f.write_bytes(b"v" * 100)
    with open(f, "rb"):
        r = signed_in.delete(f"/api/games/c19/slices/{a.name}")
        assert r.status_code == 409 and "open in another program" in r.json()["detail"]
        assert (a / "clip.json").exists() and (a / "slice.json").exists() and f.exists()
        assert not [p for p in (where.out / "c19").iterdir() if p.name.startswith(".")]
    assert signed_in.delete(f"/api/games/c19/slices/{a.name}").status_code == 200 and not a.exists()
    assert list((where.out / "c19").iterdir()) == []


def test_remove_tree_takes_the_markers_last_and_skips_what_vanished(where, monkeypatch):
    d = where.out / "c19" / "s"
    (d / "cams").mkdir(parents=True)
    (d / "inspect").mkdir()
    for p, n in ((d / "cams" / "camera_01.mp4", 10), (d / "inspect" / "x.json", 20), (d / "clip.json", 30),
                 (d / "slice.json", 40), (d / "SLICE.txt", 50)):
        p.write_bytes(b"x" * n)
    real_unlink, order = Path.unlink, []

    def locked(self, *a, **k):
        order.append(self.name)
        if self.name == "camera_01.mp4":
            raise PermissionError(13, "in use", str(self))
        return real_unlink(self, *a, **k)
    monkeypatch.setattr(Path, "unlink", locked)
    with pytest.raises(PermissionError):
        slices.remove_tree(d)
    assert (d / "clip.json").exists() and (d / "slice.json").exists()      # still listed, Delete can finish
    assert "clip.json" not in order and "slice.json" not in order
    order.clear()

    def seen(self, *a, **k):
        order.append(self.name)
        return real_unlink(self, *a, **k)
    monkeypatch.setattr(Path, "unlink", seen)
    left = sum(f.stat().st_size for f in d.rglob("*") if f.is_file())
    assert slices.remove_tree(d) == left and not d.exists()
    assert order[-2:] == ["slice.json", "clip.json"]
    # an entry another remover takes first is skipped, never raised
    (d / "sub").mkdir(parents=True)
    (d / "sub" / "a.bin").write_bytes(b"x" * 5)
    (d / "clip.json").write_bytes(b"x" * 7)

    def raced(self, *a, **k):
        os.remove(self)
        return real_unlink(self, *a, **k)
    monkeypatch.setattr(Path, "unlink", raced)
    assert slices.remove_tree(d) == 0 and not d.exists()
    assert slices.remove_tree(d) == 0 and slices.remove_tree(where.out / "nothere") == 0


def test_the_listing_survives_folders_vanishing_mid_walk(signed_in, where, monkeypatch):
    """A job's cleanup or a delete removes a folder while the 3 s poll walks it: the GET never turns into a 500."""
    _games()
    a = _slice(where.out, "c19", "c19_first-half_00m03-00m13", meta={"part": "First half", "made": "2026-10-05T10:00:00+00:00"})
    (a / "cams").mkdir()
    (a / "cams" / "camera_01.mp4").write_bytes(b"v" * 1000)
    (a / "inspect").mkdir()
    (a / "inspect" / "x.json").write_bytes(b"i" * 10)
    gone = where.out / "c19" / "c19_first-half_00m20-00m30"
    _slice(where.out, "c19", gone.name)
    real = slices.is_link

    def vanish(p):
        p = Path(p)
        if p.name in ("cams", gone.name) and p.exists():
            shutil.rmtree(p)
        return real(p)
    monkeypatch.setattr(slices, "is_link", vanish)
    full = sum(f.stat().st_size for f in a.rglob("*") if f.is_file())
    assert slices._size(a) == full - 1000
    lst = slices.list_slices("c19")
    assert [x["name"] for x in lst] == [a.name] and not gone.exists()
    assert slices._size(where.out / "nothere") == 0 and slices.list_slices("nothere") == []


def test_clear_cache_frees_its_own_bytes_and_never_follows_a_link(signed_in, where):
    _games()
    work = config.slice_work_dir()
    (work / "cache" / "c19").mkdir(parents=True)
    (work / "cache" / "c19" / "c19_h1_data_v3.zip").write_bytes(b"z" * 1000)
    own = _world(work / "windows", "c19", "c19_h1aw02")
    (own / "global.csv").write_bytes(b"g" * 500)
    theirs = _world(where.pulls, "c19", "c19_h1aw01")
    slices.link_dir(where.pulls / "c19" / "c19_h1aw01", work / "windows" / "c19" / "c19_h1aw01")
    assert slices.is_link(work / "windows" / "c19" / "c19_h1aw01")
    r = signed_in.post("/api/slices/cache/clear")
    assert r.status_code == 200
    n_own = 1000 + 500 + len("frame,cam,track_id,gid\n") + len(json.dumps({"match": "c19"}))
    assert r.json() == {"freed_bytes": n_own}
    assert not (work / "cache").exists() and not (work / "windows").exists()
    assert (theirs / "global_assoc.csv").exists()                        # the laptop's pull is untouched


def test_a_second_cache_clear_is_refused_while_one_runs(signed_in, where):
    """Two clears at once (a double click, two operators): the second is refused, and it never reopens Slice under
    the first one (the flag is the first clear's to reset)."""
    _games()
    slices._CLEARING["on"] = True
    try:
        with pytest.raises(slices.Busy, match="already being cleared"):
            slices.clear_cache()
        assert slices._CLEARING["on"] is True
        r = signed_in.post("/api/slices/cache/clear")
        assert r.status_code == 409 and "already being cleared" in r.json()["detail"]
        r = signed_in.post("/api/games/c19/slices", json={"phase": "h1", "from_f": 0, "to_f": 300})
        assert r.status_code == 409 and "being cleared" in r.json()["detail"]
    finally:
        slices._CLEARING["on"] = False
    assert signed_in.post("/api/slices/cache/clear").json() == {"freed_bytes": 0}
