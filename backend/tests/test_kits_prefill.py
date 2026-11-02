"""kits-1, 2 Nov (eve2, user: "the kits.json should be autopopulated, no?"): the Kit colours tab showed only colours saved on the game,
so the file every run really used stayed out of sight, and on eve2 that file put most of Everton in the referee slot. The view
now carries the calibration upload's kits.json until the game sets its own."""
import json

from gsconsole import db, models
from gsconsole.services import calibration as calsvc
from test_runs import _footage_and_calibration, _game

MEASURED = {"_note": "MEASURED by suggest_kits.py", "hue_ranges": {"blue": {"hue": [[102, 115]], "sat_min": 90},
                                                                  "yellow": {"hue": [[0, 8], [175, 180]], "sat_min": 90}}}


def _upload_file(slug, text, encoding="utf-8"):
    with db.session() as s:
        g = s.query(models.Game).filter_by(slug=slug).one()
        cal = s.query(models.Calibration).filter_by(game_id=g.id).one()
        folder = calsvc.work_dir(slug, cal.id) / "calib"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "kits.json").write_text(text, encoding=encoding)


def test_no_upload_on_disk_reads_as_before(signed_in):
    _game(signed_in, slug="kit1", name="Kit 1")
    _footage_and_calibration("kit1")
    v = signed_in.get("/api/games/kit1/kits").json()
    assert v["uploaded_kits"] is None and v["kits"] is None and v["display"] == {}
    assert v["measured_on_calibration"] is True


def test_the_upload_is_shown_and_coloured_until_the_game_sets_its_own(signed_in):
    _game(signed_in, slug="kit2", name="Kit 2")
    _footage_and_calibration("kit2")
    _upload_file("kit2", json.dumps(MEASURED), encoding="utf-8-sig")           # PowerShell's BOM must not hide it
    v = signed_in.get("/api/games/kit2/kits").json()
    assert v["uploaded_kits"] == MEASURED and v["kits"] is None
    assert {"blue", "yellow"} <= set(v["display"])                             # the upload is drawn before any save
    mine = {"hue_ranges": {"blue": {"hue": [[98, 125]], "sat_min": 60}, "yellow": {"hue": [[0, 10], [170, 180]], "sat_min": 60},
                           "referee": {"hue": [[22, 36]], "sat_min": 110}}, "dark_label": "referee", "dark_outright_min": 2.0}
    saved = signed_in.put("/api/games/kit2/kits", json={"kits": mine, "keepers": []}).json()
    assert saved["kits"] == mine and saved["uploaded_kits"] == MEASURED
    assert set(saved["display"]) == {"blue", "yellow", "referee"}              # the game's own colours win
    back = signed_in.put("/api/games/kit2/kits", json={"kits": None, "keepers": []}).json()
    assert back["kits"] is None and back["uploaded_kits"] == MEASURED


def test_a_run_page_sees_its_games_upload(signed_in):
    _game(signed_in, slug="kit3", name="Kit 3")
    _footage_and_calibration("kit3")
    _upload_file("kit3", json.dumps(MEASURED))
    signed_in.post("/api/games/kit3/runs", json={"role": "sample"})
    assert signed_in.get("/api/games/kit3s1/kits").json()["uploaded_kits"] == MEASURED


def test_a_broken_or_foreign_file_never_breaks_the_tab(signed_in):
    _game(signed_in, slug="kit4", name="Kit 4")
    _footage_and_calibration("kit4")
    _upload_file("kit4", "{not json")
    r = signed_in.get("/api/games/kit4/kits")
    assert r.status_code == 200 and r.json()["uploaded_kits"] is None
    _upload_file("kit4", '["a", "list"]')
    assert signed_in.get("/api/games/kit4/kits").json()["uploaded_kits"] is None
    _upload_file("kit4", json.dumps({"blue": [[100, 130]]}))                   # an old-shape file shows, draws no colour
    v = signed_in.get("/api/games/kit4/kits").json()
    assert v["uploaded_kits"] == {"blue": [[100, 130]]} and v["display"] == {}
