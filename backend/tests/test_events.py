"""Verify events (events thread 3, 8 Oct 2026): the goals of each part's newest zip, verdicts in the database (by the
operator's own name, nothing deleted), the survival check (the tab + Ship), the opt-in Review mark, the preview ->
apply job, and the media: the goal camera's 720p with the half frame burned in (a real H.264 proxy cut) and the 4K
close-up (the 4K slice's real window files + measured lock). The last test runs the real c19 v3 zips end to end when
they are on this machine."""
import io
import json
import shutil
import subprocess
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from gsconsole import config, cv
from gsconsole.services import events as ev
from gsconsole.services import slices

pytestmark = pytest.mark.skipif(not cv.available(), reason="needs the CV checkout")

from test_slice4k import _hub as k4_hub, _plan as k4_plan, footage, needs_ff, where  # noqa: E402,F401

COLS = ["id", "type", "subtype", "m_start", "m_end", "m_key", "team", "player", "gid", "player2", "gid2", "x0", "y0",
        "x1", "y1", "z_max", "line", "pos_class", "grade", "confidence", "tier", "alternatives", "confirmed", "detail"]
PLAN = {"match": "tst", "reference": "camera_03", "offsets": {"camera_02": 0, "camera_03": 0, "camera_04": 100},
        "windows": [{"name": "tst_h1w01", "half": "h1", "ref_start": 0, "frames": 2000},
                    {"name": "tst_h2w01", "half": "h2", "ref_start": 5000, "frames": 2000}]}
UUID = "e31cd761-ba8f-4bff-a750-f5ea8cb36ba2"


def _row(**k):
    return {c: str(k.get(c, "")) for c in COLS}


def _goal(gid_, key, team, strike, scorer="", sgid="", assist="", agid="", conf="low", alts="", confirmed="",
          kickoff=None):
    return _row(id=gid_, type="goal", m_start=strike if strike is not None else key, m_end=kickoff or key + 400,
                m_key=key, team=team, player=scorer, gid=sgid, player2=assist, gid2=agid, x0=-1, y0=109.5,
                confidence=conf, alternatives=alts, confirmed=confirmed, tier="coach")


H1 = [_row(id="KICKOFF-30", type="kickoff", m_start=30, m_end=30, m_key=30),
      _goal("GOAL-400", 400, "blue", 330, "b#9", "16", "b#2", "10"),
      _row(id="PASS-380", type="crucial-pass", m_start=380, m_end=390, m_key=380, team="blue", player="b#2"),
      _row(id="TURNOVER-1200", type="turnover", m_start=1200, m_end=1200, m_key=1200, team="yellow"),
      _goal("GOAL-1500", 1500, "yellow", 1420, "", "", alts="own goal b#14;y(g40) nearest 4.9 m")]
H2 = [_goal("GOAL-900", 900, "blue", 860, "b#7", "15", conf="high")]


def _zip(path: Path, rows, half, score_start, *, applied=(), not_goal=(), meta_goals=None, extra_meta=None):
    buf = io.StringIO()
    import csv
    w = csv.DictWriter(buf, fieldnames=COLS, lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow(r)
    goals = [r for r in rows if r["type"] == "goal"]
    end = dict(score_start)
    for g in goals:
        end[g["team"]] += 1
    mg = meta_goals or [{"id": g["id"], "arrival": int(g["m_key"]), "team": g["team"], "strike": int(g["m_start"]),
                         "machine_scorer": g["player"], "machine_scorer_gid": g["gid"], "machine_assist": g["player2"],
                         "machine_assist_gid": g["gid2"], "machine_confidence": g["confidence"]} for g in goals]
    em = {"version": 2, "half": half, "fps": 30000 / 1001, "attack": {"blue": "+y", "yellow": "-y"},
          "dims": {"length": 110, "width": 63}, "score_start": score_start, "score_start_src": "x", "score_end": end,
          "attribution": {"goals": mg, "hitl": {"verdicts": len(applied), "applied": list(applied), "unmatched": [],
                                                "not_goal": [], "errors": [], "not_goal_pass_a": list(not_goal)}},
          **(extra_meta or {})}
    players = ("gid,jersey,team,kind,windows\n16,9,blue,match-join,tst_h1w01:g6\n10,2,blue,match-join,tst_h1w01:g3\n"
               "15,7,blue,match-join,tst_h2w01:g5\n40,,yellow,match-join,tst_h1w01:g40\n"
               "41,14,blue,match-join,tst_h1w01:g41\n")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("events/events.csv", buf.getvalue())
        z.writestr("events/events_meta.json", json.dumps(em))
        z.writestr("events/events_dead.csv", "f0,f1,cause,event_id\n")
        z.writestr("meta.json", json.dumps({"clip": f"tst_{half}", "master_frame_range": [0, 1999], "half": half,
                                            "team_display": {"blue": "#2776D8", "yellow": "#EC4899"}}))
        z.writestr("global_players.csv", players)
        z.writestr("calib/pitch_dims.json", json.dumps({"length": 110, "width": 63}))
        z.writestr("calib/camera_04/camera_pose.json", json.dumps({"C": [33.8, 115.2, 5.1]}))
        z.writestr("calib/camera_02/camera_pose.json", json.dumps({"C": [-34.9, -4.8, 5.0]}))
    return path


@pytest.fixture()
def hub(tmp_path, monkeypatch, signed_in):
    st = cv.local_store(str(tmp_path / "hub"))
    zdir = tmp_path / "zips"
    zdir.mkdir()
    for name, rows, half, ss in (("tst_h1_data_v3.zip", H1, "h1", {"blue": 0, "yellow": 0}),
                                 ("tst_h2_data_v3.zip", H2, "h2", {"blue": 1, "yellow": 1})):
        st.put_file(_zip(zdir / name, rows, half, ss), f"tst/delivery/zips/{name}")
    monkeypatch.setattr(cv, "hub_store", lambda env, sess: st)
    monkeypatch.setattr(slices, "hub_for", lambda env, cs: st)
    queued = []                                     # no background media work in these tests: record what is asked
    monkeypatch.setattr(ev, "enqueue", lambda task, prio: queued.append((task.kind, task.eid, task.cam, prio)) or True)
    ev._VIEWS.clear()
    from gsconsole import db, models
    with db.session() as s:
        env = s.query(models.Environment).first()
        g = models.Game(slug="tst", name="tst", role="full", plan=json.loads(json.dumps(PLAN)), environment_id=env.id)
        s.add(g)
    return SimpleNamespace(store=st, zdir=zdir, client=signed_in, queued=queued)


def _post(c, path, **body):
    return c.post(path, json=body)


def test_the_goals_in_match_order_with_the_running_score(hub):
    r = hub.client.get("/api/games/tst/events")
    assert r.status_code == 200, r.text
    d = r.json()
    assert [(g["half"], g["id"]) for g in d["goals"]] == [("h1", "GOAL-400"), ("h1", "GOAL-1500"), ("h2", "GOAL-900")]
    g1, g2, g3 = d["goals"]
    assert g1["score_before"] == {"blue": 0, "yellow": 0} and g1["score_after"] == {"blue": 1, "yellow": 0}
    assert g2["score_after"] == {"blue": 1, "yellow": 1} and g3["score_after"] == {"blue": 2, "yellow": 1}
    assert g1["machine"] == {"scorer": "b#9", "assist": "b#2", "confidence": "low"} and g1["state"] == "open"
    assert [h["zip"]["version"] for h in d["halves"]] == [3, 3] and d["halves"][0]["label"] == "First half"
    assert ev.summary_of("tst")["goals"] == 3
    game = hub.client.get("/api/games/tst").json()
    st = {x["key"]: x for x in game["overview"]["stages"]}
    assert list(st)[-2:] == ["verify", "ship"] and st["verify"]["what"].startswith("0 of 3 goals judged")


def test_a_verdict_names_who_answered_checks_the_team_and_replaces_the_last(hub):
    c = hub.client
    base = "/api/games/tst/events/h1/GOAL-400"
    assert _post(c, base + "/verdict", by="", scorer="b#18").status_code == 400            # who answered
    r = _post(c, base + "/verdict", by="Kare4UAI", scorer="y#7")                          # a blue goal by yellow
    assert r.status_code == 400 and "own:y#7" in r.json()["detail"]
    r = _post(c, base + "/verdict", by="Kare4UAI", scorer="b#18", assist="b#9", note="b#9 crosses, b#18 heads",
              watched=True)
    assert r.status_code == 200, r.text
    v = r.json()["verdict"]
    assert (v["scorer"], v["assist"], v["by"], v["watched"], v["zip_version"]) == ("b#18", "b#9", "Kare4UAI", True, 3)
    g = next(x for x in c.get("/api/games/tst/events").json()["goals"] if x["id"] == "GOAL-400")
    assert g["state"] == "to_apply" and g["verdict"]["scorer"] == "b#18"
    _post(c, base + "/verdict", by="Kare4UAI", scorer="b#18", assist="none")
    from gsconsole import db, models
    with db.session() as s:
        rows = s.query(models.EventVerdict).filter_by(event_id="GOAL-400").order_by(models.EventVerdict.id).all()
        assert [(x.assist, x.superseded) for x in rows] == [("b#9", True), ("none", False)]   # nothing deleted
        assert rows[-1].created_by.endswith("tester") and rows[-1].extra["goal"]["strike"] == 330
    card = c.get(base).json()
    assert card["verdict"]["assist"] == "none" and len(card["history"]) == 1
    assert card["goal_cam"] == "camera_04" and "y=110" in card["goal_cam_why"]                 # blue attacks +y
    assert card["clip_span"] == [240, 431] and card["scrubviz_frame"] == 240
    assert ("clip", "GOAL-400", "camera_04", 0) in hub.queued and ("crops", "GOAL-400", None, 1) in hub.queued
    r = _post(c, base + "/closeup", camera="camera_04", u=0.4, v=0.3, zoom=3, at=410)
    assert r.status_code == 200 and hub.queued[-1] == ("k4", "GOAL-400", "camera_04", 0)
    assert _post(c, base + "/closeup", camera="camera_04", u=1.4, v=0.3).status_code == 400
    assert _post(c, base + "/clear").status_code == 200
    assert c.get(base).json()["verdict"] is None


def test_the_survival_check_on_the_tab_and_at_ship(hub, tmp_path):
    c = hub.client
    _post(c, "/api/games/tst/events/h1/GOAL-400/verdict", by="Kare4UAI", scorer="b#18", assist="b#9")
    r = c.post("/api/games/tst/delivery/upload", json={"half": "h1", "fixture_id": UUID})
    assert r.status_code == 409 and "does not carry 1 event verdict" in r.json()["detail"] \
        and "saved, not applied yet" in r.json()["detail"]
    # v4 carries it: the goal applied, its row reading what the verdict says
    from gsconsole import db, models
    with db.session() as s:                         # pass B names the verdict it applied in the goal's detail
        stamp = "HITL verdict GOAL-400 (id) by Kare4UAI at " + ev.at_text(
            s.query(models.EventVerdict).filter_by(event_id="GOAL-400", superseded=False).one())
    rows = [dict(x) for x in H1]
    rows[1].update(player="b#18", gid="", player2="b#9", gid2="16", confirmed="user", confidence="high", detail=stamp)
    hub.store.put_file(_zip(hub.zdir / "tst_h1_data_v4.zip", rows, "h1", {"blue": 0, "yellow": 0},
                            applied=["GOAL-400"]), "tst/delivery/zips/tst_h1_data_v4.zip")
    g = next(x for x in c.get("/api/games/tst/events").json()["goals"] if x["id"] == "GOAL-400")
    assert g["state"] == "carried" and g["verdict"]["applied_version"] == 4
    with db.session() as s:
        ev.ship_check(s, s.query(models.Game).filter_by(slug="tst").one(), hub.store, "h1")       # passes
    # v5 (a fleet rebuild without it) lost it: red, and Ship refuses
    hub.store.put_file(_zip(hub.zdir / "tst_h1_data_v5.zip", H1, "h1", {"blue": 0, "yellow": 0}),
                       "tst/delivery/zips/tst_h1_data_v5.zip")
    d = c.get("/api/games/tst/events").json()
    assert next(x for x in d["goals"] if x["id"] == "GOAL-400")["state"] == "lost" and d["halves"][0]["lost"] == 1
    with db.session() as s:
        with pytest.raises(ev.EventsError, match="applied to v4, missing from this newer zip"):
            ev.ship_check(s, s.query(models.Game).filter_by(slug="tst").one(), hub.store, "h1")


def test_a_laptop_verdict_file_imports_once_with_its_author(hub):
    doc = {"version": 1, "world": "tst_h2", "verdicts": {"GOAL-900": {
        "scorer": "b#7", "assist": "", "note": "tap-in", "by": "Kare4UAI", "at": "2026-10-08T13:25:01+05:30",
        "type": "goal", "m_key": 900}}}
    r = _post(hub.client, "/api/games/tst/events/import", half="h2", doc=doc, source="events_hitl.json")
    assert r.status_code == 200 and r.json()["added"] == ["GOAL-900"]
    assert _post(hub.client, "/api/games/tst/events/import", half="h2", doc=doc).json()["skipped"] == \
        ["GOAL-900 (already here)"]
    v = hub.client.get("/api/games/tst/events/h2/GOAL-900").json()["verdict"]
    assert v["by"] == "Kare4UAI" and v["imported"] and v["at"].startswith("2026-10-08T07:55:01")


def test_a_verdict_no_goal_matches_is_skipped_on_import_and_listed_if_it_exists(hub):
    """The other part's file (h1's verdict imported into h2) would hold Ship back with a verdict no goal can carry:
    the import skips it; a live one that matches nothing (a rebuilt zip lost the goal) is listed with Clear."""
    doc = {"verdicts": {"GOAL-400": {"scorer": "b#18", "by": "Kare4UAI", "at": "2026-10-08T13:25:01+05:30",
                                     "type": "goal", "m_key": 400}}}
    r = _post(hub.client, "/api/games/tst/events/import", half="h2", doc=doc).json()
    assert r["added"] == [] and "no such goal in tst_h2_data_v3.zip" in r["skipped"][0]
    from gsconsole import db, models
    with db.session() as s:
        g = s.query(models.Game).filter_by(slug="tst").one()
        s.add(models.EventVerdict(game_id=g.id, half="h2", event_id="GOAL-3000", m_key=3000, scorer="b#9", assist="",
                                  note="", not_goal=False, by="op"))
    d = hub.client.get("/api/games/tst/events").json()
    assert [v["event_id"] for v in d["halves"][1]["orphans"]] == ["GOAL-3000"] and d["halves"][0]["orphans"] == []
    assert _post(hub.client, "/api/games/tst/events/h2/GOAL-3000/clear").status_code == 200
    assert hub.client.get("/api/games/tst/events").json()["halves"][1]["orphans"] == []


def test_failed_media_is_retried_when_the_card_opens_again():
    assert ev.needs(None) and ev.needs({"state": "failed"}) and not ev.needs({"state": "done"})         and not ev.needs({"state": "queued"})


def test_naming_a_body_the_roster_lacks_files_a_review_mark_never_a_named_one(hub):
    det = {"window": "tst_h1w01", "match": "tst", "cam": "camera_04", "track_id": 2093, "frame": 6950, "raw": 1460,
           "native_frame": 6955, "half_frame": 410}
    d = ev.media_dir("tst", "h1", "GOAL-1500")
    ev._write_json(d / "crops.json", {"candidates": [
        {"gid": "40", "label": "y(g40)", "named": False, "boxes": [{"detection": det}]},
        {"gid": "41", "label": "b#14", "named": True, "boxes": [{"detection": det}]}]})
    base = "/api/games/tst/events/h1/GOAL-1500/verdict"
    r = _post(hub.client, base, by="op", scorer="own:b#14", name_body={"gid": "41", "field": "scorer"})
    assert r.status_code == 400 and "Review tab" in r.json()["detail"]
    r = _post(hub.client, base, by="op", scorer="y#20", name_body={"gid": "40", "field": "scorer"})
    assert r.status_code == 200, r.text
    assert r.json()["verdict"]["marks"][0]["label"] == "y#20"
    from gsconsole import db, models
    with db.session() as s:
        m = s.query(models.ReviewMark).filter_by(card="event:h1:GOAL-1500", superseded=False).one()
        assert (m.verdict, m.team, m.number, m.camera, m.track_id, m.master_frame) == \
            ("number", "yellow", "20", "camera_04", 2093, 6950)
    labels = hub.client.get("/api/games/tst/review/labels").json()["labels"]
    assert labels["tst_h1w01"][0]["number"] == "20"                   # it rides the next Review re-run


def _fake_reship(drift=False, end=None):
    er = cv.mod("events_reship")

    def reship(base_zip, out_dir, version, hitl, *, score_start=None, work=None, python=None, repo=None, log=print,
               **_k):
        clip, _v = er.parse_zip_name(base_zip)
        with zipfile.ZipFile(base_zip) as z:
            old = z.read("events/events.csv")
            em = json.loads(z.read("events/events_meta.json"))
        txt = old.decode()
        for vid, v in (hitl or {}).get("verdicts", {}).items():
            if v.get("scorer"):
                txt = txt.replace(f"{vid},goal,,", f"{vid},goal,,", 1)
                lines = txt.split("\n")
                lines = [ln.replace(",b#9,16,", f",{v['scorer']},,", 1).replace(",,coach,", ",,coach,", 1)
                         if ln.startswith(vid + ",") else ln for ln in lines]
                txt = "\n".join(lines)
        if drift:
            txt = txt.replace("TURNOVER-1200,turnover,,1200,1200,1200,yellow", "TURNOVER-1200,turnover,,1200,1200,1200,blue")
        if score_start:
            em["score_start"] = score_start
        if end:
            em["score_end"] = end
        em["attribution"]["hitl"]["applied"] = list((hitl or {}).get("verdicts", {}))
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        dst = Path(out_dir) / er.zip_name(clip, version)
        with zipfile.ZipFile(base_zip) as src, zipfile.ZipFile(dst, "w") as out:
            for i in src.infolist():
                data = src.read(i.filename)
                if i.filename == "events/events.csv":
                    data = txt.encode()
                elif i.filename == "events/events_meta.json":
                    data = json.dumps(em).encode()
                out.writestr(i, data)
        return {"zip": dst, "events_csv": txt.encode(), "base_events_csv": old, "score_start": em["score_start"],
                "score_end": em["score_end"], "events_meta": em, "possession": False,
                "hitl": em["attribution"]["hitl"], "seconds": 0.1}
    return reship


def _wait(c, jid, states=("ready", "nothing", "done", "failed", "cancelled"), timeout=60):
    t = time.time()
    while time.time() - t < timeout:
        j = c.get(f"/api/events/jobs/{jid}").json()
        if j["state"] in states:
            return j
        time.sleep(0.05)
    raise AssertionError(j)


def test_preview_shows_the_diff_and_apply_puts_the_next_version(hub, monkeypatch):
    c = hub.client
    monkeypatch.setattr(cv.mod("events_reship"), "reship", _fake_reship(drift=True))
    _post(c, "/api/games/tst/events/h1/GOAL-400/verdict", by="Kare4UAI", scorer="b#18")
    r = _post(c, "/api/games/tst/events/preview", halves=["h1", "h2"], by="Kare4UAI")
    assert r.status_code == 202, r.text
    j = _wait(c, r.json()["job"]["id"])
    assert j["state"] == "ready", j
    assert [p["phase"] for p in j["parts"]] == ["h1"]                 # h2 has nothing to apply (same score)
    p = j["parts"][0]
    assert (p["base"], p["new"], p["version"]) == ("tst_h1_data_v3.zip", "tst_h1_data_v4.zip", 4)
    rows = {x["id"]: x for x in p["rows"]}
    assert rows["GOAL-400"]["verdict"] is True and rows["TURNOVER-1200"]["verdict"] is False    # green / red
    assert j["drift"] == 1 and not hub.store.exists("tst/delivery/zips/tst_h1_data_v4.zip")    # nothing written yet
    r = c.post(f"/api/events/jobs/{j['id']}/apply", json={})
    assert r.status_code == 400 and "confirm" in r.json()["detail"]                             # red blocks
    from gsconsole import db, models
    with db.session() as s:                                          # a data unit is live: refused
        g = s.query(models.Game).filter_by(slug="tst").one()
        run = models.Run(game_id=g.id, kind="rerun", match="tst", state="running")
        s.add(run)
    r = c.post(f"/api/events/jobs/{j['id']}/apply", json={"confirm_drift": True})
    assert r.status_code == 409 and "rerun run" in r.json()["detail"]
    with db.session() as s:
        s.query(models.Run).filter_by(kind="rerun").one().state = "done"
    r = c.post(f"/api/events/jobs/{j['id']}/apply", json={"confirm_drift": True})
    assert r.status_code == 200, r.text
    j = _wait(c, j["id"], ("done", "failed"))
    assert j["state"] == "done", j["log"]
    assert hub.store.exists("tst/delivery/zips/tst_h1_data_v4.zip")
    doc = json.loads(hub.store.get_bytes("tst/events_hitl/tst_h1.json"))
    assert doc["verdicts"]["GOAL-400"]["scorer"] == "b#18" and doc["verdicts"]["GOAL-400"]["by"] == "Kare4UAI"


def test_a_newer_zip_since_the_preview_and_a_changed_score_chain(hub, monkeypatch):
    c = hub.client
    monkeypatch.setattr(cv.mod("events_reship"), "reship", _fake_reship(end={"blue": 0, "yellow": 1}))
    _post(c, "/api/games/tst/events/h1/GOAL-400/verdict", by="op", not_goal=True)
    j = _wait(c, _post(c, "/api/games/tst/events/preview", halves=["h1"], by="op").json()["job"]["id"])
    assert [p["phase"] for p in j["parts"]] == ["h1", "h2"] and j["parts"][1]["chained"]   # h2 starts from 0-1 now
    hub.store.put_file(_zip(hub.zdir / "tst_h1_data_v4.zip", H1, "h1", {"blue": 0, "yellow": 0}),
                       "tst/delivery/zips/tst_h1_data_v4.zip")                              # a data unit landed
    c.post(f"/api/events/jobs/{j['id']}/apply", json={})
    j = _wait(c, j["id"], ("done", "failed"))
    assert j["state"] == "failed" and "newer zip" in j["error"]


def test_a_zip_built_before_stats_json_previews_as_the_next_version(hub, monkeypatch):
    """CV stats-4 (user: "any changes that I did upgraded the version"): with no new verdict, a part whose newest zip
    has players/ but no players/stats.json is still a change -- Preview makes the next version (`refresh` names what
    it adds), Apply puts it in the hub, so Ship sends the player files; a current zip stays 'nothing to apply'."""
    c = hub.client
    monkeypatch.setattr(cv.mod("events_reship"), "reship", _fake_reship())
    z = _zip(hub.zdir / "tst_h1_data_v3.zip", H1, "h1", {"blue": 0, "yellow": 0})
    with zipfile.ZipFile(z, "a") as zz:                              # players/ as built before CV stats-1
        zz.writestr("players/index.json", "{}")
        zz.writestr("players/blue_09.json", "{}")
    hub.store.put_file(z, "tst/delivery/zips/tst_h1_data_v3.zip")
    j = _wait(c, _post(c, "/api/games/tst/events/preview", halves=["h1", "h2"], by="op").json()["job"]["id"])
    assert j["state"] == "ready", j["log"]
    assert [(p["phase"], p["new"], p["refresh"]) for p in j["parts"]] == \
        [("h1", "tst_h1_data_v4.zip", ["players/stats.json", "players/*.json possession.pct_of_possessed"])]   # h2: nothing
    assert j["drift"] == 0 and not j["parts"][0]["rows"]
    assert any("lacks players/stats.json" in ln for ln in j["log"])
    r = c.post(f"/api/events/jobs/{j['id']}/apply", json={})
    assert r.status_code == 200, r.text
    j = _wait(c, j["id"], ("done", "failed"))
    assert j["state"] == "done", j["log"]
    assert hub.store.exists("tst/delivery/zips/tst_h1_data_v4.zip")


def test_spans_rois_cameras_and_candidates_are_plain_arithmetic():
    assert ev.clip_span(330, 400, 2000) == (240, 431)
    assert ev.clip_span(None, 400, 2000) == (220, 431)               # no strike: 6 s before the arrival
    assert ev.clip_span(10, 1000, 2000) == (431, 1031)               # at most 20 s
    assert ev.k4_span(330, 400, None, 2000) == (300, 431)
    assert ev.k4_span(330, 400, 600, 2000) == (300, 631)             # widened to hold the clicked frame
    assert ev.roi_box(0.5, 0.5, 3, 3840, 2160) == (1280, 720, 1280, 720)
    assert ev.roi_box(0.99, 0.01, 3, 3840, 2160) == (2560, 0, 1280, 720)     # kept inside the frame
    assert ev.roi_box(0.5, 0.5, 2, 3840, 2160)[2:] == (1920, 1080)
    players = {"16": {"team": "blue", "jersey": "9"}, "10": {"team": "blue", "jersey": "2"},
               "41": {"team": "blue", "jersey": "14"}, "40": {"team": "yellow", "jersey": ""}}
    cands = ev.candidates({"machine": {"machine_scorer_gid": "16", "machine_assist_gid": "10"}, "player": "b#9",
                           "alternatives": "own goal b#14;y(g40) nearest 4.9 m"}, players)
    assert [(c["gid"], c["label"], c["named"]) for c in cands] == \
        [("16", "b#9", True), ("10", "b#2", True), ("41", "b#14", True), ("40", "y(g40)", False)]
    zones = [(100, 500)]
    rows = ev.classify([{"id": "A", "change": "changed", "type": "goal", "m_key": 400, "m_start": 330, "m_end": 800,
                         "cols": {}, "old": {}, "new": {}},
                        {"id": "B", "change": "added", "type": "pass", "m_key": 900, "m_start": 900, "m_end": 900,
                         "cols": {}, "old": None, "new": {}}], zones)
    assert [r["verdict"] for r in rows] == [True, False]


def test_two_readers_of_a_new_version_extract_it_once(hub):
    """Found in the preview: the page's poll and an apply's read-back extracted the new v4 at once and the second
    rename failed onto the folder the first had just put in place (the job then read 'failed' after a good upload)."""
    import threading
    z = hub.zdir / "tst_h1_data_v3.zip"
    vdir = ev.root() / "race" / "v3"
    errs = []

    def go():
        try:
            ev._extract(z, vdir)
        except Exception as e:     # noqa: BLE001
            errs.append(e)
    ts = [threading.Thread(target=go) for _ in range(6)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert not errs and (vdir / ".done").exists() and (vdir / "events.csv").exists()
    assert not [p for p in vdir.parent.iterdir() if p.name.endswith(".tmp")]


def test_media_files_are_served_only_from_the_games_media_folder(hub):
    d = ev.media_dir("tst", "h1", "GOAL-400")
    d.mkdir(parents=True, exist_ok=True)
    (d / "clip_camera_04.mp4").write_bytes(b"\0" * 2048)
    (d / "crops.json").write_text("{}")
    c = hub.client
    r = c.get("/api/games/tst/events/media?p=h1/GOAL-400/clip_camera_04.mp4", headers={"Range": "bytes=0-99"})
    assert r.status_code == 206 and len(r.content) == 100                      # the player seeks
    assert c.get("/api/games/tst/events/media?p=h1/GOAL-400/crops.json").status_code == 404
    assert c.get("/api/games/tst/events/media?p=../../summary.json").status_code == 404


# ── the media, on real video ───────────────────────────────────────────────────────────────────

def _ff():
    return cv.mod("match_deliver").ffmpeg_exe()


def _frames(path) -> int:
    r = subprocess.run([_ff(), "-hide_banner", "-loglevel", "error", "-i", str(path), "-map", "0:v:0", "-f",
                        "framemd5", "-"], capture_output=True, text=True, check=True)
    return sum(1 for ln in r.stdout.splitlines() if ln and not ln.startswith("#"))


def _codec(path) -> str:
    r = subprocess.run([_ff(), "-hide_banner", "-i", str(path)], capture_output=True, text=True)
    return "h264" if "Video: h264" in r.stderr else r.stderr[-300:]


class _Sess:
    alive = True

    def aws(self, region=None):
        return None


@needs_ff
def test_the_goal_clip_is_the_proxy_cut_with_the_half_frame_burned_in(tmp_path, monkeypatch, signed_in):
    st = cv.local_store(str(tmp_path / "hub"))
    proxy = tmp_path / "camera_04_h1.mp4"
    subprocess.run([_ff(), "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                    "testsrc2=size=320x180:rate=30000/1001", "-frames:v", "1200", "-c:v", "libx264", "-g", "60",
                    "-bf", "0", "-pix_fmt", "yuv420p", "-video_track_timescale", "30000", "-movflags", "+faststart",
                    str(proxy)], check=True)
    st.put_file(proxy, "tst/delivery/proxies/camera_04_h1.mp4")
    task = ev.Task(kind="clip", slug="tst", half="h1", eid="GOAL-400", cam="camera_04",
                   goal={"id": "GOAL-400", "m_key": 400, "strike": 330, "length": 1200}, zip_dir="", plans=[PLAN],
                   env=SimpleNamespace(), session=_Sess(), reruns={})
    ev.build_clip(task, st)
    d = ev.media_dir("tst", "h1", "GOAL-400")
    meta = json.loads((d / "clip_camera_04.json").read_text())
    assert (meta["f0"], meta["f1"], meta["frames"]) == (240, 431, 191)
    assert _frames(d / "clip_camera_04.mp4") == 191 and _codec(d / "clip_camera_04.mp4") == "h264"
    st_ = ev.media_state("tst", "h1", "GOAL-400")
    assert st_["clips"]["camera_04"]["state"] == "done" and st_["clips"]["camera_04"]["url"].endswith(
        "h1/GOAL-400/clip_camera_04.mp4")
    assert not list(d.glob(".*"))                                             # no cut / part left behind


@needs_ff
def test_the_4k_close_up_is_cut_on_the_measured_lock_cropped_and_labelled(signed_in, where, footage, monkeypatch):
    store = k4_hub(where, footage)
    monkeypatch.setattr(cv, "hub_store", lambda env, sess: store)
    plan = k4_plan()
    task = ev.Task(kind="k4", slug="tst", half="h1", eid="GOAL-900", cam="camera_04",
                   goal={"id": "GOAL-900", "m_key": 900, "strike": 850, "length": 2100}, zip_dir="", plans=[plan],
                   env=SimpleNamespace(id=1, bucket="b", store_prefix="", region="us-east-1", pulls_root=None),
                   session=_Sess(), reruns={}, roi={"u": 0.5, "v": 0.5, "zoom": 3, "at": None})
    ev.build_k4(task, store)
    d = ev.media_dir("tst", "h1", "GOAL-900")
    k = json.loads((d / "k4.json").read_text())
    assert (k["f0"], k["f1"], k["frames"]) == (820, 930, 111)                 # strike - 1 s .. arrival + 1 s
    assert k["roi"]["box"] == [0, 0, 96, 64] and k["lock"] == {"tst_h1w01": "measured"}
    assert _frames(d / k["file"]) == 111 and _codec(d / k["file"]) == "h264"
    assert not (config.slice_work_dir() / "cache4k").exists() or not list((config.slice_work_dir() / "cache4k").rglob("*.mp4"))


# ── c19 end to end (the delivered v3 zips, the user's verdict) ─────────────────────────────────

C19 = Path(r"D:\Gamescope\Cobham-19-Sep")
V3 = C19 / "redeliver" / "ball_c3g" / "delivery" / "deliveries"
real = pytest.mark.skipif(not ((V3 / "c19_h1_data_v3.zip").exists() and (C19 / "cloud" / "c19" / "plan.json").exists()
                               and (C19 / "events2_worlds" / "c19_h1" / "events_hitl.json").exists()),
                          reason="needs the c19 v3 zips + plans + the user's verdict")


@real
def test_c19_the_users_verdict_is_carried_by_v3_and_a_new_one_applies_as_v4(tmp_path, monkeypatch, signed_in):
    st = cv.local_store(str(tmp_path / "hub"))
    for h in ("h1", "h2"):
        st.put_file(V3 / f"c19_{h}_data_v3.zip", f"c19/delivery/zips/c19_{h}_data_v3.zip")
    monkeypatch.setattr(cv, "hub_store", lambda env, sess: st)
    monkeypatch.setattr(slices, "hub_for", lambda env, cs: st)
    monkeypatch.setattr(ev, "enqueue", lambda task, prio: True)
    ev._VIEWS.clear()
    from gsconsole import db, models
    with db.session() as s:
        env = s.query(models.Environment).first()
        for slug in ("smp", "c19"):
            s.add(models.Game(slug=slug, name=slug, role="sample" if slug == "smp" else "full", environment_id=env.id,
                              plan=json.loads((C19 / "cloud" / slug / "plan.json").read_text())))
    c = signed_in
    doc = json.loads((C19 / "events2_worlds" / "c19_h1" / "events_hitl.json").read_text(encoding="utf-8-sig"))
    assert _post(c, "/api/games/c19/events/import", half="h1", doc=doc).json()["added"] == ["GOAL-30488"]
    d = c.get("/api/games/c19/events").json()
    assert len([g for g in d["goals"] if not g["not_goal_gone"]]) == 11 and d["score_machine"] == {"blue": 10, "yellow": 1}
    g = next(x for x in d["goals"] if x["id"] == "GOAL-30488")
    assert g["state"] == "carried" and g["verdict"]["applied_version"] == 3 and g["machine"]["scorer"] == "b#9"
    card = c.get("/api/games/c19/events/h1/GOAL-30488").json()
    assert card["goal_cam"] == "camera_04" and card["strike"] == 30392 and card["clip_span"] == [30302, 30519]
    # a second verdict (the machine was right on GOAL-58652): preview -> only green rows -> apply -> v4 carries both
    assert _post(c, "/api/games/c19/events/h1/GOAL-58652/verdict", by="Kare4UAI", scorer="b#7",
                 assist="b#9").status_code == 200
    j = _wait(c, _post(c, "/api/games/c19/events/preview", halves=["h1"], by="Kare4UAI").json()["job"]["id"],
              timeout=300)
    assert j["state"] == "ready", j["log"]
    p = j["parts"][0]
    assert [x["phase"] for x in j["parts"]] == ["h1"] and p["n_red"] == 0 and p["n_green"] >= 1,         [(x["id"], x["change"], x["m_key"], x["verdict"], list(x["cols"])) for x in p["rows"]]
    assert {x["id"] for x in p["rows"]} >= {"GOAL-58652"} and p["score"]["end"] == {"blue": 3, "yellow": 0}
    c.post(f"/api/events/jobs/{j['id']}/apply", json={})
    j = _wait(c, j["id"], ("done", "failed"), timeout=120)
    assert j["state"] == "done", j["log"]
    assert st.exists("c19/delivery/zips/c19_h1_data_v4.zip")
    assert set(json.loads(st.get_bytes("c19/events_hitl/c19_h1.json"))["verdicts"]) == {"GOAL-30488", "GOAL-58652"}
    d = c.get("/api/games/c19/events").json()
    assert {x["id"]: x["verdict"]["applied_version"] for x in d["goals"] if x["verdict"]} == \
        {"GOAL-30488": 3, "GOAL-58652": 4}
    assert all(x["state"] == "carried" for x in d["goals"] if x["verdict"])


def test_preview_counts_the_games_display_colours_as_a_change_and_hands_them_to_the_reship(hub, monkeypatch):
    """cob-analysis-3 (27 Oct): cob's zips told the app to draw the blue slot green. A game whose Kits tab names a
    display hex the newest zip does not carry gets a new version with no verdict at all, and the reship is handed
    the game's colours (CV events_reship.refresh_needed / reship team_display=)."""
    c = hub.client
    seen = {}
    real = _fake_reship()

    def reship(*a, **kw):
        seen["team_display"] = kw.get("team_display")
        return real(*a, **kw)
    monkeypatch.setattr(cv.mod("events_reship"), "reship", reship)
    kits = {"hue_ranges": {"blue": {"hue": [[93, 113]], "sat_min": 70, "display": "#1E6FD9"},
                           "yellow": {"hue": [[0, 5], [163, 180]], "sat_min": 58}}}
    assert c.put("/api/games/tst/kits", json={"kits": kits, "keepers": []}).status_code == 200
    r = _post(c, "/api/games/tst/events/preview", halves=["h1"], by="Kare4UAI")
    assert r.status_code == 202, r.text
    j = _wait(c, r.json()["job"]["id"])
    assert j["state"] == "ready", j
    p = j["parts"][0]
    assert any(x.startswith("meta.json team_display") for x in p["refresh"]), p["refresh"]
    assert seen["team_display"] == {"referee": "#888888", "blue": "#1E6FD9", "yellow": "#D82738"}
