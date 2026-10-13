"""The team sheet + the number reader (singlecam-4, 12 Oct): the operator types each team's shirt numbers in a pop-up
(Home -> a kit slot, Visiting -> the other; a team left blank is never used); every run cut afterwards carries them
as calib/team_sheet.json (the pipeline's step 9b3) and the rig key pose_crop."""
import io
import json
import tarfile
import time

import pytest

from gsconsole import catalog
from gsconsole.services import calibration as calsvc
from gsconsole.services import runs

EVE = {"teams": {"blue": {"role": "home", "name": "Everton", "numbers": [7, 2, 1, 3, 4, 5, 8, 9, 10, 15, 16], "subs": [11]},
                 "yellow": {"role": "visiting", "name": "PDI", "numbers": [], "subs": []}}}


def _game(client, slug="eve9", kind="full"):
    r = client.post("/api/games", json={"name": "Everton 9", "slug": slug, "kind": kind})
    assert r.status_code == 200, r.text


def test_the_sheet_lives_on_the_game_and_a_blank_team_is_not_used(signed_in):
    _game(signed_in)
    sm = signed_in.post("/api/games/eve9/runs", json={"role": "sample"}).json()
    r = signed_in.put(f"/api/games/{sm['slug']}/team-sheet", json={**EVE, "pose_crop": True})     # a run's page -> its game
    assert r.status_code == 200, r.text
    v = r.json()
    assert v["game"] == "eve9" and v["pose_crop"] is True and v["hash"]
    assert v["team_sheet"]["teams"]["blue"]["numbers"] == [1, 2, 3, 4, 5, 7, 8, 9, 10, 15, 16]      # sorted, kept
    assert v["used"] == {"teams": {"blue": v["team_sheet"]["teams"]["blue"]}}                       # PDI blank: not used
    from gsconsole import db, models
    with db.session() as s:
        run = s.query(models.Game).filter_by(slug=sm["slug"]).one()
        sheet, pose = runs.sheet_of(s, run)
        assert pose is True and runs.sheet_used(sheet)["teams"].keys() == {"blue"}
    gone = signed_in.put("/api/games/eve9/team-sheet", json={"teams": {}, "pose_crop": False}).json()
    assert gone["team_sheet"] is None and gone["used"] is None and gone["hash"] is None


@pytest.mark.parametrize("bad, words", [
    ({"teams": {"green": {"role": "home", "numbers": [2]}}}, "kit slots"),
    ({"teams": {"blue": {"role": "home", "numbers": [2]}, "yellow": {"role": "home", "numbers": [3]}}}, "one home team"),
    ({"teams": {"blue": {"role": "home", "numbers": [2, 100]}}}, "0-99"),
    ({"teams": {"blue": {"role": "home", "numbers": [2, 7], "subs": [7]}}}, "#7 typed twice"),
    ({"teams": {"blue": {"role": "captain", "numbers": [2]}}}, "home or visiting"),
])
def test_a_wrong_sheet_is_refused_in_words(signed_in, bad, words):
    _game(signed_in, slug="eve8")
    r = signed_in.put("/api/games/eve8/team-sheet", json=bad)
    assert r.status_code == 400 and words in r.json()["detail"]


def test_the_pop_up_shows_each_kit_slot(signed_in):
    _game(signed_in, slug="eve7")
    shirt = {"shirt": {"bright": "blue", "dark": "yellow"}, "hue_ranges": {"blue": {"hue": [[0, 180]]}}}
    assert signed_in.put("/api/games/eve7/kits", json={"kits": shirt}).status_code == 200
    s = signed_in.get("/api/games/eve7/team-sheet").json()["slots"]
    assert (s["blue"]["letter"], s["blue"]["kit"], s["blue"]["hex"]) == ("b", "the light kit", "#F2F2F2")
    assert (s["yellow"]["letter"], s["yellow"]["kit"]) == ("y", "the dark kit")
    pink = {"hue_ranges": {"blue": {"hue": [[101, 112]]}, "yellow": {"hue": [[0, 30], [160, 180]]}}}
    assert signed_in.put("/api/games/eve7/kits", json={"kits": pink}).status_code == 200
    s = signed_in.get("/api/games/eve7/team-sheet").json()["slots"]
    assert s["blue"]["kit"] == "from the kit colours" and s["blue"]["hex"] != s["yellow"]["hex"]


def _bundle(tmp_path):
    tar = tmp_path / "rig-orig.tar"
    t0 = time.time() - 3600
    with tarfile.open(tar, "w") as t:
        for name, data, mt in [("calib/camera_01/roi.json", b"{}", t0), ("calib/camera_01/homography.json", b"{}", t0 + 5),
                               ("rig.template.json", json.dumps({"cams": ["camera_01"], "era_chain": True}).encode(), t0)]:
            ti = tarfile.TarInfo(name)
            ti.size, ti.mtime = len(data), mt
            t.addfile(ti, io.BytesIO(data))
    return tar, t0


def test_the_bundle_carries_the_sheet_and_the_reader(tmp_path):
    tar, t0 = _bundle(tmp_path)
    assert calsvc.compose_bundle(tar, "orig", None, [], None, False) == (tar, "orig")   # nothing: the bundle as is
    used = runs.sheet_used(EVE)
    out, digest = calsvc.compose_bundle(tar, "orig", None, [], used, True)
    assert digest != "orig"
    with tarfile.open(out) as t:
        m = {x.name: x for x in t.getmembers()}
        assert json.loads(t.extractfile("calib/team_sheet.json").read()) == used          # step 9b3's input
        assert m["calib/team_sheet.json"].mtime >= m["calib/camera_01/roi.json"].mtime
        assert json.loads(t.extractfile("rig.template.json").read())["pose_crop"] is True
    assert calsvc.compose_bundle(tar, "orig", None, [], used, True)[1] == digest          # deterministic
    only_pose = calsvc.compose_bundle(tar, "orig", None, [], None, True)
    with tarfile.open(only_pose[0]) as t:
        assert "calib/team_sheet.json" not in t.getnames()                                 # no sheet: no step 9b3


def test_sheet_hash_ignores_a_blank_team_and_sees_the_reader():
    assert runs.sheet_hash(None, False) is None
    blank = {"teams": {"yellow": {"role": "visiting", "numbers": [], "subs": []}}}
    assert runs.sheet_used(blank) is None and runs.sheet_hash(blank, False) is None
    assert runs.sheet_hash(EVE, False) != runs.sheet_hash(EVE, True) and runs.sheet_hash(None, True)


def test_the_full_run_refuses_a_sample_cut_without_the_sheet(signed_in):
    from gsconsole import db, models
    from gsconsole.api.ingest import _guard_full
    _game(signed_in, slug="eve6")
    with db.session() as s:
        game = s.query(models.Game).filter_by(slug="eve6").one()
        sm = models.Game(slug="eve6s1", name="s", role="sample", parent_id=game.id, environment_id=game.environment_id,
                         verdict={"state": "ok"})
        s.add(sm)
        s.flush()
        s.add(models.Run(game_id=sm.id, kind="ingest", match="eve6s1", state="done",
                         params={"mode": "cut", "calibration_hash": "abc", "kits_hash": "k1", "lock": {"sync": "a"}}))
        full = models.Game(slug="eve6f", name="f", role="full", parent_id=game.id, done_matches=["eve6s1"])
        s.flush()
        same = {"calibration_hash": "abc", "kits_hash": "k1", "lock": {"sync": "a"}}
        _guard_full(s, full, same)                                                        # no sheet either side: fine
        with pytest.raises(ValueError, match="team sheet or number reader"):
            _guard_full(s, full, {**same, "sheet_hash": runs.sheet_hash(EVE, True)})


def test_the_step_list_has_9b3_where_the_pipeline_runs_it():
    f = catalog.FUSION_STEPS
    assert f.index("9c2") < f.index("9b3") < f.index("9d") and catalog.step_info("9b3")["name"] == "Apply the team sheet"


def test_player_names_ride_with_the_sheet_and_never_change_its_hash(signed_in):
    """eve-10: the pop-up's player names (the dossier, the Players tab) are stored with the sheet and bundled, but the
    sheet's hash -- what a full run checks against its sample -- is the numbers' and the reader's alone."""
    _game(signed_in, slug="eve6")
    named = json.loads(json.dumps(EVE))
    named["teams"]["blue"]["names"] = {"7": " Tyrees Todd ", "2": "Francis Ansah", "11": ""}
    plain = signed_in.put("/api/games/eve6/team-sheet", json={**EVE, "pose_crop": False}).json()
    r = signed_in.put("/api/games/eve6/team-sheet", json={**named, "pose_crop": False})
    assert r.status_code == 200, r.text
    v = r.json()
    assert v["team_sheet"]["teams"]["blue"]["names"] == {"2": "Francis Ansah", "7": "Tyrees Todd"}   # trimmed, blanks out
    assert v["used"]["teams"]["blue"]["names"] == {"2": "Francis Ansah", "7": "Tyrees Todd"}          # into the bundle
    assert v["hash"] == plain["hash"]
    bad = json.loads(json.dumps(EVE))
    bad["teams"]["blue"]["names"] = {"6": "Nobody"}
    r = signed_in.put("/api/games/eve6/team-sheet", json={**bad, "pose_crop": False})
    assert r.status_code == 400 and "not on the sheet" in r.json()["detail"]
