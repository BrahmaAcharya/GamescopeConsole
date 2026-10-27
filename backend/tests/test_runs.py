"""Games hold runs (the 5 Oct design, Phase 1): a game owns footage, calibration and kit colours; its runs (sample,
full, clip) are S3 matches of their own; the full run waits for the operator's OK on the sample; a clip ships as
one fixture labelled 'full game'."""
import io
import json
import tarfile
import time
from pathlib import Path

import pytest

from gsconsole.services import calibration as calsvc
from gsconsole.services import check, matchcfg, runs

CAMS = {"camera_01": {"dir": "CAM1", "chapters": ["GX010014.MP4", "GX020014.MP4"]},
        "camera_02": {"dir": "CAM2", "chapters": ["GX010021.MP4"]}}


def _game(client, kind="full", slug="cob26", name="Cobham 26 Oct"):
    r = client.post("/api/games", json={"name": name, "slug": slug, "kind": kind})
    assert r.status_code == 200, r.text
    return r.json()


def _footage_and_calibration(slug):
    """A tested Drive source + a ready calibration on the GAME (what the real flow leaves behind)."""
    from gsconsole import db, models
    with db.session() as s:
        g = s.query(models.Game).filter_by(slug=slug).one()
        s.add(models.Source(game_id=g.id, kind="drive", cams=CAMS, drive_root_folder_id="root", active=True,
                            tested_at=models.now(), secret_ref="arn:aws:secretsmanager:us-east-1:1:secret:x"))
        s.add(models.Calibration(game_id=g.id, state="ready", bundle_key=f"matches/{slug}/rig/rig-abc.tar",
                                 bundle_hash="abc", lock={"cut": "calib/sync_cut_x.json", "sync": "calib/sync_x.json",
                                                          "chapter": {"camera_01": "GX010014.MP4"}},
                                 rig_template={"ref_cam": "camera_01"}, files=[{"path": "calib/kits.json", "size": 1}]))


def _stretches(client, slug, pairs):
    body = {"camera": "camera_01", "stretches": [{"start": {"chapter": "GX010014.MP4", "time": a},
                                                  "end": {"chapter": "GX010014.MP4", "time": b}} for a, b in pairs]}
    return client.put(f"/api/games/{slug}/stretches", json=body)


def test_a_full_game_runs_sample_then_the_rest(signed_in):
    g = _game(signed_in)
    assert g["role"] == "game" and g["kind"] == "full"
    assert [x["key"] for x in g["overview"]["stages"]] == ["source", "copy", "calibration", "kits", "runs"]
    _footage_and_calibration("cob26")
    assert signed_in.post("/api/games/cob26/runs", json={"role": "clip"}).status_code == 400   # wrong section
    full = signed_in.post("/api/games/cob26/runs", json={"role": "full"})
    assert full.status_code == 409 and "OK on the sample" in full.json()["detail"]           # the gate
    sm = signed_in.post("/api/games/cob26/runs", json={"role": "sample"}).json()
    assert sm["slug"] == "cob26s1" and sm["role"] == "sample" and sm["parent_id"] == g["id"]
    assert [x["key"] for x in sm["overview"]["stages"]] == ["marks", "plan", "process", "check", "review", "ship"]
    # the sample's two stretches -> h1 + h2 of its plan config; footage and calibration come from the game
    assert _stretches(signed_in, "cob26s1", [("2:00", "7:00"), ("30:00", "35:00")]).status_code == 200
    assert _stretches(signed_in, "cob26s1", [("7:00", "2:00")]).status_code == 400            # end before start
    from gsconsole import db, models
    with db.session() as s:
        run = s.query(models.Game).filter_by(slug="cob26s1").one()
        cfg = matchcfg.build(s, run)
    assert cfg["match"] == "cob26s1" and cfg["reference"] == "camera_01"
    assert cfg["marks"] == {"camera": "camera_01", "h1": [["GX010014.MP4", "2:00"], ["GX010014.MP4", "7:00"]],
                            "h2": [["GX010014.MP4", "30:00"], ["GX010014.MP4", "35:00"]]}
    assert "delivery" not in cfg and cfg["lock"]["sync"] == "calib/sync_x.json"
    # no OK before every window is processed
    assert signed_in.post("/api/games/cob26s1/verdict", json={"state": "ok"}).status_code == 409
    with db.session() as s:
        run = s.query(models.Game).filter_by(slug="cob26s1").one()
        s.add(models.Run(game_id=run.id, kind="process", match="cob26s1", state="done"))
        s.flush()
        pr = s.query(models.Run).filter_by(game_id=run.id).one()
        s.add(models.Window(game_id=run.id, match="cob26s1", name="cob26s1_h1w01", half="h1", idx=0, ref_start=0, frames=9000,
                            metrics={"pairs": [{"a": "camera_01", "b": "camera_02", "median_m": 0.9, "n": 400}],
                                     "cameras": {"camera_01": {"paint_px": 4.0, "paint_found": 0.95}}}))
        s.add(models.Unit(run_id=pr.id, game_id=run.id, uid="fuse/cob26s1_h1w01", kind="fusion",
                          window="cob26s1_h1w01", state="done"))
    chk = signed_in.get("/api/games/cob26s1/check").json()
    assert chk["gate"] and chk["all_processed"] and chk["windows"][0]["state"] == "info"   # nothing graded is bad
    v = signed_in.post("/api/games/cob26s1/verdict", json={"state": "ok", "note": "looks right"}).json()["verdict"]
    assert v["state"] == "ok" and v["numbers"]["cob26s1_h1w01"]["state"] == "info" and v["unchecked"] == []
    full = signed_in.post("/api/games/cob26/runs", json={"role": "full"}).json()
    assert full["slug"] == "cob26f" and full["done_matches"] == ["cob26s1"]
    assert signed_in.post("/api/games/cob26/runs", json={"role": "full"}).status_code == 409   # one full run
    lst = signed_in.get("/api/games").json()
    top = next(x for x in lst if x["slug"] == "cob26")
    assert [r["slug"] for r in top["runs"]] == ["cob26s1", "cob26f"]
    assert not any(x["slug"] in ("cob26s1", "cob26f") for x in lst)                            # nested, not top level
    assert signed_in.post("/api/games/cob26s1/delivery/upload",
                          json={"fixture_id": "e31cd761-ba8f-4bff-a750-f5ea8cb36ba2", "half": "h1"}).status_code == 409


def test_a_small_clip_game(signed_in):
    _game(signed_in, kind="clip", slug="cob27", name="Cobham 27 clips")
    _footage_and_calibration("cob27")
    assert signed_in.post("/api/games/cob27/runs", json={"role": "sample"}).status_code == 400
    c1 = signed_in.post("/api/games/cob27/runs", json={"role": "clip"}).json()
    c2 = signed_in.post("/api/games/cob27/runs", json={"role": "clip"}).json()
    assert (c1["slug"], c1["name"], c2["slug"]) == ("cob27c1", "Clip 1", "cob27c2")
    assert _stretches(signed_in, "cob27c1", [("10:00", "11:30"), ("20:00", "21:00")]).status_code == 400  # one stretch
    assert _stretches(signed_in, "cob27c1", [("10:00", "11:30")]).status_code == 200
    assert signed_in.put("/api/games/cob27c1/marks", json={"camera": "camera_01", "marks": {}}).status_code == 409
    from gsconsole import db, models
    with db.session() as s:
        cfg = matchcfg.build(s, s.query(models.Game).filter_by(slug="cob27c1").one())
    assert cfg["marks"] == {"camera": "camera_01", "h1": [["GX010014.MP4", "10:00"], ["GX010014.MP4", "11:30"]]}
    assert cfg["delivery"] == {"h1": {"match_time": 3, "word": "full game"}}
    bad = signed_in.post("/api/games/cob27c1/delivery/upload",
                         json={"fixture_id": "e31cd761-ba8f-4bff-a750-f5ea8cb36ba2", "half": "h2"})
    assert bad.status_code == 400 and "one dataset" in bad.json()["detail"]


def test_moments_and_kits_live_on_the_game(signed_in):
    _game(signed_in, slug="cob28", name="Cobham 28")
    _footage_and_calibration("cob28")
    sm = signed_in.post("/api/games/cob28/runs", json={"role": "sample"}).json()
    m = {"moments": {"camera_01": {"chapter": "GX010014.MP4", "time": "0:41"}}}
    r = signed_in.put("/api/games/cob28s1/moments", json=m)                                  # a run's page -> its game
    assert r.status_code == 400 and "missing camera_02" in r.json()["detail"]
    m["moments"]["camera_02"] = {"chapter": "GX010021.MP4", "time": "0:39"}
    assert signed_in.put("/api/games/cob28s1/moments", json=m).json()["complete"] is True
    from gsconsole import db, models
    with db.session() as s:
        game = s.query(models.Game).filter_by(slug="cob28").one()
        assert {(x.camera, x.mark) for x in s.query(models.PhaseMark).filter_by(game_id=game.id, superseded=False)} == \
            {("camera_01", "ko1"), ("camera_02", "ko1")}
    kits = {"hue_ranges": {"blue": {"hue": [[101, 112]], "sat_min": 90}, "yellow": {"hue": [[0, 30], [160, 180]]}}}
    assert signed_in.put("/api/games/cob28s1/kits", json={"kits": {"hue_ranges": {"blue": [[1, 200]]}}}).status_code == 400
    assert signed_in.put("/api/games/cob28/kits", json={"kits": kits, "keepers": ["yellow-1-2"]}).status_code == 400
    k = signed_in.put("/api/games/cob28s1/kits", json={"kits": kits, "keepers": ["yellow:1:2"]}).json()
    assert k["game"] == "cob28" and k["keepers"] == ["yellow:1:2"] and k["hash"]
    with db.session() as s:
        run = s.query(models.Game).filter_by(slug=sm["slug"]).one()
        assert runs.kits_of(s, run) == (kits, ["yellow:1:2"])
    # cob-analysis-3: a slot's display hex (the colour the app draws) is checked and shown; the bands' first arc otherwise
    bad = {"hue_ranges": {"blue": {"hue": [[101, 112]], "display": "navy"}}}
    assert signed_in.put("/api/games/cob28s1/kits", json={"kits": bad, "keepers": ["yellow:1:2"]}).status_code == 400
    kits2 = {"hue_ranges": {"blue": {"hue": [[93, 113], [20, 40]], "sat_min": 70, "display": "#1e6fd9"},
                            "yellow": {"hue": [[0, 5], [163, 180]], "sat_min": 58}}}
    k2 = signed_in.put("/api/games/cob28s1/kits", json={"kits": kits2, "keepers": ["yellow:1:2"]}).json()
    assert k2["display"] == {"referee": "#888888", "blue": "#1E6FD9", "yellow": "#D82738"}
    k3 = signed_in.put("/api/games/cob28s1/kits", json={"kits": kits, "keepers": ["yellow:1:2"]}).json()
    assert k3["display"]["blue"] == k3["display"]["blue"].upper() and k3["display"]["blue"] != "#1E6FD9"


def test_a_grouped_run_keeps_its_own_calibration(signed_in):
    """The Sep-19 history: c19 gains a game but keeps reading its own footage and calibration."""
    from gsconsole import db, models
    with db.session() as s:
        legacy = models.Game(slug="old19", name="old", environment_id=s.query(models.Environment).first().id)
        s.add(legacy)
        s.flush()
        s.add(models.Calibration(game_id=legacy.id, state="ready", bundle_key="matches/old19/rig/rig-1.tar", bundle_hash="1"))
        game = models.Game(slug="grp19", name="grouped", role="game", kind="full", environment_id=legacy.environment_id)
        s.add(game)
        s.flush()
        legacy.parent_id, legacy.role = game.id, "full"
        s.flush()
        assert runs.calibration_holder(s, legacy) is legacy
        assert runs.calibration_of(s, legacy).bundle_hash == "1"
        new = models.Game(slug="grp19s1", name="s", role="sample", parent_id=game.id, environment_id=game.environment_id)
        s.add(new)
        s.flush()
        assert runs.calibration_holder(s, new) is game                  # a new run of the game reads the game


def _bundle(tmp_path, kits=True):
    tar = tmp_path / "rig-orig.tar"
    t0 = time.time() - 3600
    with tarfile.open(tar, "w") as t:
        for name, data, mt in [("calib/camera_01/roi.json", b"{}", t0), ("calib/camera_01/homography.json", b"{}", t0 + 5),
                               ("rig.template.json", json.dumps({"cams": ["camera_01"], "era_chain": True}).encode(), t0)] + \
                              ([("calib/kits.json", b'{"old": 1}', t0 - 10)] if kits else []):
            ti = tarfile.TarInfo(name)
            ti.size, ti.mtime = len(data), mt
            t.addfile(ti, io.BytesIO(data))
    return tar, t0


def test_compose_bundle_adds_the_games_kits_and_keepers(tmp_path):
    tar, t0 = _bundle(tmp_path)
    same = calsvc.compose_bundle(tar, "orig", None, [])
    assert same == (tar, "orig")                                        # nothing to add: the calibration bundle as is
    out, digest = calsvc.compose_bundle(tar, "orig", {"hue_ranges": {"blue": [[100, 110]]}}, ["yellow:1:2"])
    assert digest != "orig" and out.name == f"rig-{digest}.tar"
    with tarfile.open(out) as t:
        m = {x.name: x for x in t.getmembers()}
        assert json.loads(t.extractfile("calib/kits.json").read()) == {"hue_ranges": {"blue": [[100, 110]]}}
        assert m["calib/kits.json"].mtime > m["calib/camera_01/roi.json"].mtime              # the kits step reads OK
        assert m["calib/camera_01/homography.json"].mtime == pytest.approx(t0 + 5, abs=1)   # other mtimes kept
        assert json.loads(t.extractfile("rig.template.json").read())["era_chain_keepers"] == ["yellow:1:2"]
    again = calsvc.compose_bundle(tar, "orig", {"hue_ranges": {"blue": [[100, 110]]}}, ["yellow:1:2"])
    assert again[1] == digest                                           # deterministic


def test_the_full_run_refuses_a_sample_made_on_other_kits(signed_in):
    from gsconsole import db, models
    from gsconsole.api.ingest import _guard_full
    _game(signed_in, slug="cob29")
    with db.session() as s:
        game = s.query(models.Game).filter_by(slug="cob29").one()
        sm = models.Game(slug="cob29s1", name="s", role="sample", parent_id=game.id, environment_id=game.environment_id,
                         verdict={"state": "ok"})
        s.add(sm)
        s.flush()
        s.add(models.Run(game_id=sm.id, kind="ingest", match="cob29s1", state="done",
                         params={"mode": "cut", "calibration_hash": "abc", "kits_hash": "k1", "lock": {"sync": "a"}}))
        full = models.Game(slug="cob29f", name="f", role="full", parent_id=game.id, done_matches=["cob29s1"])
        s.flush()
        _guard_full(s, full, {"calibration_hash": "abc", "kits_hash": "k1", "lock": {"sync": "a"}})   # same: fine
        with pytest.raises(ValueError, match="different kit colours"):
            _guard_full(s, full, {"calibration_hash": "abc", "kits_hash": "k2", "lock": {"sync": "a"}})
        with pytest.raises(ValueError, match="different calibration, frame-lock"):
            _guard_full(s, full, {"calibration_hash": "zzz", "kits_hash": "k1", "lock": {"sync": "b"}})
        sm.verdict = {"state": "no_go"}
        with pytest.raises(ValueError, match="no OK"):
            _guard_full(s, full, {"calibration_hash": "abc", "kits_hash": "k1", "lock": {"sync": "a"}})


class _Hub:
    def __init__(self, files):
        self.files = {k: json.dumps(v).encode() if not isinstance(v, bytes) else v for k, v in files.items()}

    def get_bytes(self, key):
        return self.files.get(key)


def test_sync_brings_each_windows_acceptance_numbers(signed_in):
    from gsconsole import db, models
    from gsconsole.services import sync
    acc = {"version": 1, "cameras": {"camera_01": {"sway": {"mode": "pitch", "inliers": 900, "spread_px": 2.0, "weak": False},
                                                   "clock_shift_f": -4, "paint_px": 5.0, "ground_fit_m": None}},
           "pairs": [{"a": "camera_01", "b": "camera_02", "median_m": 2.6, "p90_m": 4.0, "in_gate": 0.4, "n": 300}],
           "named": {"players": 22, "numbered": 20}, "problems": []}
    plan = {"match": "syn1", "windows": [{"name": "syn1_h1w01", "half": "h1", "index": 0, "ref_start": 0, "frames": 1800,
                                          "cams": {"camera_01": {"status": "ok"}, "camera_02": {"status": "ok"}}}],
            "units": [{"id": "fuse/syn1_h1w01", "kind": "fusion", "window": "syn1_h1w01", "deps": []}]}
    hub = _Hub({"syn1/plan.json": plan, "syn1/units/fuse/syn1_h1w01/status.json": {"state": "done"},
                "syn1/units/fuse/syn1_h1w01/acceptance.json": acc})
    with db.session() as s:
        g = models.Game(slug="syn1", name="syn", environment_id=s.query(models.Environment).first().id)
        s.add(g)
        s.flush()
        run = models.Run(game_id=g.id, kind="process", match="syn1", state="running")
        s.add(run)
        s.flush()
        sync.sync_process(s, g, run, hub)
        w = s.query(models.Window).filter_by(game_id=g.id).one()
        assert w.metrics == acc
    j = check.judge(acc)
    states = {i["key"]: i["state"] for i in j["items"]}
    assert states["agree:camera_01:camera_02"] == "info"                 # shown, never graded (review of CV c3c9d65)
    assert states["clock:camera_01"] == "look" and states["sway:camera_01"] == "pass" and states["paint:camera_01"] == "info"
    assert j["state"] == "look" and check.judge(None)["state"] == "pending"


def test_the_box_table_of_a_good_c19_window_is_information_not_a_failure():
    """c19_h2aw01 camera_02 -> camera_04 on the delivered maps: 2.81 m nearest-box median at 31% in gate, co-travelling
    pairs at 0.99 m. Under the old bars every c19 window read LOOK or FAIL on good maps."""
    acc = {"version": 1, "cameras": {}, "problems": [],
           "pairs": [{"a": "camera_02", "b": "camera_04", "n": 21000, "median_m": 2.81, "p90_m": 19.0, "in_gate": 0.31,
                      "co_travel_pairs": 266, "co_travel_median_m": 0.99}]}
    j = check.judge(acc)
    assert j["state"] == "info" and j["items"][0]["state"] == "info"
    assert "0.99 m over 266 pairs" in j["items"][0]["detail"] and "31% in gate" in j["items"][0]["detail"]


def test_a_clock_the_boxes_never_measured_is_a_note_not_a_pass():
    cams = {"camera_02": {"clock_shift_f": 0.0, "clock_state": "unmeasured", "clock_residual_f": None},
            "camera_03": {"clock_shift_f": -4.0, "clock_state": "verified", "clock_residual_f": -0.1},
            "camera_04": {"clock_shift_f": 0.0}}                                   # an acceptance.json before the states
    j = check.judge({"version": 1, "cameras": cams, "pairs": [], "problems": []})
    by = {i["key"]: i for i in j["items"]}
    assert by["clock:camera_02"]["state"] == "look" and "unverified" in by["clock:camera_02"]["detail"]
    assert by["clock:camera_03"]["state"] == "look" and "re-measured at -0.1" in by["clock:camera_03"]["detail"]
    assert by["clock:camera_04"]["state"] == "pass"


def test_the_paint_check_is_never_a_pass_and_asks_for_a_look_only_when_its_numbers_are_bad():
    """Second review (5 Oct): on i00001 maps shifted 8-20 m -- and Sep-23's broken camera_04 map -- scored as well as the
    verified ones (the score drops what a wrong map pushes out of the outline), so a good number certifies nothing."""
    cam = {"paint_px": 0.0, "paint_found": 0.31, "paint_all_px": 40.0,
           "paint_lines": {"halfway": {"all_px": 0.0, "found": 0.95}, "touchline_xneg": {"all_px": 40.0, "found": 0.0}}}
    j = check.judge({"version": 1, "cameras": {"camera_01": cam}, "pairs": [], "problems": []})
    it = j["items"][0]
    assert it["state"] == "look" and "31% of the line samples" in it["detail"] and "worst line touchline_xneg" in it["detail"]
    ok = dict(cam, paint_px=4.0, paint_found=0.93, paint_all_px=4.5, paint_lines={"halfway": {"all_px": 4, "found": 0.95}})
    good = check.judge({"version": 1, "cameras": {"camera_01": ok}, "pairs": [], "problems": []})
    assert good["state"] == "info" and good["items"][0]["state"] == "info" and "not graded" in good["items"][0]["detail"]
    far = dict(ok, paint_px=14.0)
    assert check.judge({"version": 1, "cameras": {"camera_01": far}, "pairs": [], "problems": []})["state"] == "look"


def test_a_refused_clock_shows_what_7a2_measured():
    cam = {"clock_shift_f": 0.0, "clock_state": "refused", "clock_residual_f": 4.6}
    it = check.judge({"version": 1, "cameras": {"camera_04": cam}, "pairs": [],
                      "problems": ["camera_04: 7a2 measured +4.6 f and did not write it (a drift refusal)"]})["items"]
    assert len(it) == 1 and it[0]["state"] == "look" and "7a2 measured +4.6 f" in it[0]["detail"]


def test_a_run_stays_active_until_its_last_acceptance_lands(signed_in):
    """The box writes acceptance.json after status 'done' (and after it queues the half's data unit): a run whose
    units are all done must not close -- and stop syncing -- before the last file lands (within the grace)."""
    from gsconsole import db, models
    from gsconsole.services import sync
    w = "syn3_h1w01"
    plan = {"match": "syn3", "windows": [{"name": w, "half": "h1", "index": 0, "ref_start": 0, "frames": 1800,
                                          "cams": {"camera_01": {"status": "ok"}}}],
            "units": [{"id": f"fuse/{w}", "kind": "fusion", "window": w, "deps": []}]}
    ended = models.now().isoformat()
    hub = _Hub({"syn3/plan.json": plan, f"syn3/units/fuse/{w}/status.json": {"state": "done", "ended": ended},
                "syn3/units/data/h1/status.json": {"state": "done", "ended": ended}})
    with db.session() as s:
        g = models.Game(slug="syn3", name="syn", environment_id=s.query(models.Environment).first().id)
        s.add(g)
        s.flush()
        run = models.Run(game_id=g.id, kind="process", match="syn3", state="running")
        s.add(run)
        s.flush()
        sync.sync_process(s, g, run, hub)
        assert run.state == "running"                              # done, the numbers not in yet: keep syncing
        hub.files[f"syn3/units/fuse/{w}/acceptance.json"] = json.dumps(
            {"version": 1, "unit": f"fuse/{w}", "made": ended, "cameras": {}, "pairs": [], "problems": []}).encode()
        sync.sync_process(s, g, run, hub)
        assert run.state == "done" and s.query(models.Window).filter_by(game_id=g.id).one().metrics["unit"] == f"fuse/{w}"


def test_a_rerun_window_takes_the_reruns_numbers_when_they_land_after_done(signed_in):
    """The box writes acceptance.json AFTER status 'done': a re-run window used to keep the ORIGINAL run's numbers
    for good when the first 'done' tick came before the file (review of CV c3c9d65)."""
    from gsconsole import db, models
    from gsconsole.services import sync
    w = "syn2_h1w01"
    plan = {"match": "syn2", "windows": [{"name": w, "half": "h1", "index": 0, "ref_start": 0, "frames": 1800,
                                          "cams": {"camera_01": {"status": "ok"}}}],
            "units": [{"id": f"fuse/{w}", "kind": "fusion", "window": w, "deps": []}]}
    old = {"version": 1, "unit": f"fuse/{w}", "made": "2026-10-05T10:00:00+00:00", "cameras": {}, "pairs": [],
           "problems": ["the original's"]}
    hub = _Hub({"syn2/plan.json": plan, f"syn2/units/fuse/{w}/status.json": {"state": "done"},
                f"syn2/units/fuse/{w}/acceptance.json": old})
    with db.session() as s:
        g = models.Game(slug="syn2", name="syn", environment_id=s.query(models.Environment).first().id)
        s.add(g)
        s.flush()
        run = models.Run(game_id=g.id, kind="process", match="syn2", state="running")
        s.add(run)
        s.flush()
        sync.sync_process(s, g, run, hub)
        win = s.query(models.Window).filter_by(game_id=g.id).one()
        assert win.metrics["unit"] == f"fuse/{w}"
        rr = models.Run(game_id=g.id, kind="rerun", match="syn2", state="running",
                        params={"plan": {"units": [{"uid": f"fuse/{w}", "kind": "fusion", "window": w}]}})
        s.add(rr)
        s.flush()
        new_uid = f"fuse/{w}@r{rr.id}"
        hub.files[f"syn2/units/{new_uid}/status.json"] = json.dumps({"state": "done"}).encode()
        sync.sync_process(s, g, rr, hub)                       # tick 1: done, the file not there yet
        assert win.metrics["unit"] == f"fuse/{w}"
        new = dict(old, unit=new_uid, made="2026-10-05T11:00:00+00:00", problems=["the re-run's"])
        hub.files[f"syn2/units/{new_uid}/acceptance.json"] = json.dumps(new).encode()
        sync.sync_process(s, g, rr, hub)                       # tick 2: the file landed
        assert win.metrics["unit"] == new_uid
        sync.sync_process(s, g, run, hub)                      # the original still active: older never wins
        assert win.metrics["unit"] == new_uid


def test_a_window_done_long_ago_without_numbers_reads_missing_not_waiting():
    import datetime as dt
    from types import SimpleNamespace
    from gsconsole import models
    from gsconsole.api.games import _judge_window
    w = SimpleNamespace(metrics=None)
    late = SimpleNamespace(state="done", ended_at=models.now() - dt.timedelta(seconds=check.MISSING_GRACE_S + 60))
    fresh = SimpleNamespace(state="done", ended_at=models.now())
    assert _judge_window(w, late)["state"] == "look" and _judge_window(w, late)["items"][0]["key"] == "missing"
    assert _judge_window(w, fresh)["state"] == "pending" and _judge_window(w, None)["state"] == "pending"


@pytest.mark.parametrize("dry", [True, False])
def test_group_script_adds_a_game_and_moves_nothing(tmp_db, capsys, dry):
    from gsconsole import db, group, models
    with db.session() as s:
        env = models.Environment(name="e", bucket="b")
        s.add(env)
        s.flush()
        for slug in ("c19x", "smpx"):
            g = models.Game(slug=slug, name=slug, environment_id=env.id)
            s.add(g)
            s.flush()
            s.add(models.ReviewMark(game_id=g.id, match=slug, card="h1:conflict:g1", piece="0", verdict="number"))
    args = ["--db", tmp_db, "--name", "Cobham 19 Sep", "--slug", "cob19x", "--run", "c19x:full", "--run", "smpx:sample",
            "--ok", "smpx"] + ([] if dry else ["--write"])
    assert group.main(args) == 0
    out = capsys.readouterr().out
    with db.session() as s:
        parent = s.query(models.Game).filter_by(slug="cob19x").one_or_none()
        if dry:
            assert "dry run" in out and parent is None
            return
        kids = {g.slug: g for g in s.query(models.Game).filter(models.Game.parent_id == parent.id)}
        assert parent.role == "game" and {k: g.role for k, g in kids.items()} == {"c19x": "full", "smpx": "sample"}
        assert kids["smpx"].verdict["state"] == "ok" and kids["c19x"].verdict is None
        assert s.query(models.ReviewMark).count() == 2                   # nothing moved, nothing deleted
    assert group.main(args) == 0 and "(already)" in capsys.readouterr().out
