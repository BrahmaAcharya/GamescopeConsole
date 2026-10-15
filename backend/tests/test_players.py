"""The Players panel (eve-10, 13 Oct 2026; user: "build the Players panel in the Console ... the option to download, a
good GUI with the stats"): every identified player of a run from each part's newest zip -- the zip's own players/ (CV
6a690da) or, for an older zip, players/ built here from the zip's files with the game's team sheet -- one player's
page, and the downloads (the JSON as shipped, a player's parts, every part)."""
import io
import json
import zipfile
from types import SimpleNamespace

import pytest

from gsconsole import cv
from gsconsole.services import players as pl
from gsconsole.services import slices

pytestmark = pytest.mark.skipif(not cv.available(), reason="needs the CV checkout")

PLAN = {"match": "tst", "reference": "camera_03", "offsets": {"camera_03": 0},
        "windows": [{"name": "tst_h1w01", "half": "h1", "ref_start": 0, "frames": 2000},
                    {"name": "tst_h2w01", "half": "h2", "ref_start": 5000, "frames": 2000}]}
FPS = 30.0
SHEET = {"teams": {"blue": {"role": "home", "name": "Home FC", "numbers": [7, 9], "subs": []},
                   "yellow": {"role": "visiting", "name": "Away", "numbers": []}}}


def _stage_files(half: str) -> dict:
    """a delivered part's files: blue #7 runs 30 m along y in 6 s, blue #9 stands, yellow #3 (on a team with no
    numbers on the sheet), a shot by #7 and a pass #7 -> #9."""
    g = ["frame,gid,team,x_m,y_m,z_m,n_cams,owner,jersey"]
    sm = ["frame,gid,team,jersey,x_m,y_m,vx_mps,vy_mps,speed_mps,prov,n_cams"]
    for f in range(181):
        y7 = 20.0 + 30.0 * f / 180
        g += [f"{f},1,blue,0.0,{y7:.3f},0,2,,7", f"{f},5,blue,-8,45,0,1,,9", f"{f},2,yellow,5.0,60.0,0,2,,3"]
        sm += [f"{f},1,blue,7,0.0,{y7:.3f},0,5.0,5.0,smoothed,2"]
    meta = {"clip": f"tst_{half}", "venue": "t", "fps": FPS, "half": half, "match_time": int(half[1]),
            "world_version": f"tst_{half} v2", "master_frame_range": [0, 180],
            "pitch_dims_m": {"length": 68.0, "width": 40.0}, "team_display": {"blue": "#F2F2F2", "yellow": "#1A1A1A"}}
    return {
        "meta.json": json.dumps(meta), "global.csv": "\n".join(g) + "\n", "global_smooth.csv": "\n".join(sm) + "\n",
        "global_players.csv": "gid,jersey,team,kind,seen_frames\n1,7,blue,match-join,181\n5,9,blue,match-join,181\n"
                              "2,3,yellow,match-join,181\n",
        "possession/poss_players.csv": "track_id,team,jersey,first_possessed,frames,seconds,pct_of_possessed,"
                                       "passes_made,passes_recv\n1,blue,7,00:00.0,60,2.0,40.0,1,0\n"
                                       "5,blue,9,00:03.0,30,1.0,20.0,0,1\n",
        "possession/poss_passes.csv": "type,at_time,at_frame,from_label,to_label,from_jersey,to_jersey,from_track_id,"
                                      "to_track_id,from_team,to_team,gap_s\npass,00:02.0,60,#7,#9,7,9,1,5,blue,blue,0.5\n",
        "events/events.csv": "id,type,subtype,m_start,m_end,m_key,team,player,gid,player2,gid2,x0,y0,x1,y1,z_max,line,"
                             "pos_class,grade,confidence,tier,alternatives,confirmed,detail\n"
                             "SHOT-90,shot,on,90,120,90,blue,b#7,1,,,0,35,0,68,,,,measured,high,coach,,,\n",
    }


def _zip(path, half: str, with_players: bool):
    files = _stage_files(half)
    if with_players:                        # a zip built since CV 6a690da: players/ inside, built by CV itself
        import tempfile
        from pathlib import Path
        pdm = cv.mod("player_data")
        with tempfile.TemporaryDirectory() as td:
            for n, body in files.items():
                (Path(td) / n).parent.mkdir(parents=True, exist_ok=True)
                (Path(td) / n).write_text(body)
            pdm.write(Path(td), json.loads(files["meta.json"]), SHEET)
            for p in (Path(td) / "players").iterdir():
                files[f"players/{p.name}"] = p.read_text(encoding="utf-8")
    with zipfile.ZipFile(path, "w") as z:
        for n, body in files.items():
            z.writestr(n, body)
    return path


@pytest.fixture()
def hub(tmp_path, monkeypatch, signed_in):
    st = cv.local_store(str(tmp_path / "hub"))
    zdir = tmp_path / "zips"
    zdir.mkdir()
    st.put_file(_zip(zdir / "tst_h1_data_v2.zip", "h1", True), "tst/delivery/zips/tst_h1_data_v2.zip")
    st.put_file(_zip(zdir / "tst_h2_data_v1.zip", "h2", False), "tst/delivery/zips/tst_h2_data_v1.zip")
    monkeypatch.setattr(cv, "hub_store", lambda env, sess: st)
    monkeypatch.setattr(slices, "hub_for", lambda env, cs: st)
    pl._DOCS.clear()
    from gsconsole import db, models
    with db.session() as s:
        env = s.query(models.Environment).first()
        s.add(models.Game(slug="tst", name="tst", role="full", plan=json.loads(json.dumps(PLAN)),
                          environment_id=env.id, team_sheet=SHEET))
    return SimpleNamespace(store=st, client=signed_in)


def test_the_players_of_both_parts_summed_over_the_match(hub):
    r = hub.client.get("/api/games/tst/players")
    assert r.status_code == 200, r.text
    d = r.json()
    assert [(p["phase"], p["label"], p["source"], p["count"], p["zip"]["version"]) for p in d["parts"]] == \
        [("h1", "First half", "zip", 2, 2), ("h2", "Second half", "built", 2, 1)]
    assert [(p["team"], p["number"]) for p in d["players"]] == [("blue", 7), ("blue", 9)]   # yellow #3: no numbers
    p7 = d["players"][0]
    assert set(p7["parts"]) == {"h1", "h2"} and p7["parts"]["h1"]["file"] == "blue_07.json"
    m = p7["match"]
    assert m["shots"] == 2 and m["passes_made"] == 2 and m["seconds_tracked"] == pytest.approx(12.1, abs=0.2)
    assert m["distance_m"] == pytest.approx(2 * p7["parts"]["h1"]["distance_m"], abs=0.2)
    assert d["teams"]["blue"] == {"name": "Home FC", "colour": "#F2F2F2"}


def test_one_players_page(hub):
    r = hub.client.get("/api/games/tst/players/blue/7")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["player"]["team_name"] == "Home FC" and [p["phase"] for p in d["parts"]] == ["h1", "h2"]
    h1 = d["parts"][0]
    assert h1["heatmap"]["cell_m"] == 5.0 and [e["id"] for e in h1["events"]] == ["SHOT-90"]
    assert h1["possession"]["passes_to"] == {"b#9": 1} and len(h1["path"]["x"]) == 7     # 31 samples at 5 Hz -> 1 Hz
    assert hub.client.get("/api/games/tst/players/blue/11").status_code == 404
    assert hub.client.get("/api/games/tst/players/green/7").status_code == 404


def test_the_downloads(hub):
    r = hub.client.get("/api/games/tst/players-download/file/h1/blue_07.json")
    assert r.status_code == 200 and 'filename="tst_h1_blue_07.json"' in r.headers["content-disposition"]
    assert r.json()["schema"] == "gamescope.player.v1"
    r = hub.client.get("/api/games/tst/players-download/blue/7.zip")
    assert r.status_code == 200
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        assert sorted(z.namelist()) == ["PLAYER_DATA_GUIDE.md", "h1/blue_07.json", "h2/blue_07.json"]
    r = hub.client.get("/api/games/tst/players-download/all.zip")
    assert r.status_code == 200 and 'filename="tst_players.zip"' in r.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        names = set(z.namelist())
    assert {"h1/index.json", "h1/blue_07.json", "h2/blue_09.json", "PLAYER_DATA_GUIDE.md"} <= names
    assert hub.client.get("/api/games/tst/players-download/file/h1/..%2Fmeta.json").status_code == 404


def test_a_run_without_data_says_so(hub):
    from gsconsole import db, models
    with db.session() as s:
        env = s.query(models.Environment).first()
        plan = json.loads(json.dumps(PLAN))
        plan["match"] = "nod"
        s.add(models.Game(slug="nod", name="nod", role="full", plan=plan, environment_id=env.id))
    d = hub.client.get("/api/games/nod/players").json()
    assert [p["status"] for p in d["parts"]] == ["missing", "missing"] and d["players"] == []


def test_the_names_come_from_the_games_sheet_when_the_zip_has_none(hub):
    from gsconsole import db, models
    with db.session() as s:
        g = s.query(models.Game).filter_by(slug="tst").one()
        g.team_sheet = {"teams": {**SHEET["teams"], "blue": {**SHEET["teams"]["blue"], "names": {"7": "A Seven"}}}}
    d = hub.client.get("/api/games/tst/players").json()
    assert [(p["number"], p["name"]) for p in d["players"]] == [(7, "A Seven"), (9, "")]
    assert hub.client.get("/api/games/tst/players/blue/7").json()["player"]["name"] == "A Seven"


def test_the_player_dossier_pdf(hub):
    """eve-10 (user: "a combined PDF dossier for all the players ... professional ... download from the console"):
    one A4 PDF -- the cover, the squad, a page per player, how to read the numbers; inline=1 opens it in the browser."""
    import re
    r = hub.client.get("/api/games/tst/players-download/dossier.pdf")
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    assert 'attachment; filename="tst_player_dossier.pdf"' in r.headers["content-disposition"]
    assert r.content.startswith(b"%PDF")
    assert len(re.findall(rb"/Type /Page[^s]", r.content)) == 3 + 2                 # cover, squad, #7, #9, notes
    r = hub.client.get("/api/games/tst/players-download/dossier.pdf?inline=1")
    assert r.status_code == 200 and r.headers["content-disposition"].startswith("inline")


def test_the_dossier_breaks_the_path_where_the_player_was_not_tracked():
    from gsconsole.services import dossier
    path = {"x": [0, 1, 2, 30, 31, 5, 6], "y": [0, 1, 2, 30, 31, 5, 6], "f": [0, 30, 60, 90, 120, 600, 630]}
    segs = dossier.segments(path, 30.0)
    assert segs == [[(0, 0), (1, 1), (2, 2)], [(30, 30), (31, 31)], [(5, 5), (6, 6)]]   # a jump, then a 16 s gap


def test_the_dossier_pitch_is_the_view_from_above():
    """user-caught (eve-10): the PDF drew +x up the page -- the mirror image of the Players tab (a left wing-back on
    the right). +x is DOWN the page (the bottom of the box: PDF y grows upwards), the length runs left to right."""
    from gsconsole.services import dossier
    x0, y0, w, L, W = 100.0, 200.0, 520.0, 104.0, 68.0
    h = W * w / L
    assert dossier.pitch_point(x0, y0, w, L, W, W / 2, 0) == (x0, y0)                  # +x edge, y=0 goal: bottom-left
    assert dossier.pitch_point(x0, y0, w, L, W, -W / 2, L) == (x0 + w, y0 + h)         # -x edge, far goal: top-right


def test_the_match_stats_per_part(hub):
    """15 Oct 2026 (user: possession, shots, passes, set pieces, saves, tackles, interceptions in the Players tab, the
    two the app does not show greyed): every part carries CV's player_data.stats -- the zip's own players/stats.json
    (h1, a zip built with it) or worked out here from the zip's possession + events files (h2, an older zip)."""
    d = hub.client.get("/api/games/tst/players").json()
    h1, h2 = (p["stats"] for p in d["parts"])
    for st in (h1, h2):
        assert st["schema"] == "gamescope.stats.v1" and st["internal"] == ["possession_pct", "passes_attempted"]
        p = {(r["team"], r["number"]): r for r in st["players"]}
        assert set(p) == {("blue", 7), ("blue", 9)}                 # yellow plays without numbers on the sheet
        assert (p[("blue", 7)]["shots_app"], p[("blue", 7)]["passes_completed"], p[("blue", 7)]["possession_pct"]) \
            == (1, 1, 66.7)
        assert st["teams"]["blue"]["saves"] is None and st["teams"]["yellow"]["shots_app"] == 0
    assert d["sides"]["blue"] == {"name": "Home FC", "colour": "#F2F2F2"}
    assert d["sides"]["yellow"] == {"name": "Away", "colour": "#1A1A1A"}
