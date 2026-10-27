"""The dashboard in ONE round trip (27 Oct 2026, the user's ruling: "do not make those many round trips to the DB;
the query should bring all the information at one go"). The games list used to issue 77 statements for one game
with four runs; every statement is a round trip to RDS. Pins: one statement for the whole list, one for a game
page's overview, and the hierarchy's content on both game shapes."""
from sqlalchemy import event


def _hierarchy():
    from gsconsole import db, models
    with db.session() as s:
        env = s.query(models.Environment).first()
        g = models.Game(slug="cob", name="Cobham", role="game", kind="full", environment_id=env.id, played_on=None)
        s.add(g)
        s.flush()
        s.add(models.Source(game_id=g.id, kind="drive", auth="legacy_ssm", drive_root_folder_id="1abc", active=True,
                            tested_at=models.now(), cams={c: {"dir": c} for c in ("camera_01", "camera_02")}))
        s1 = models.Game(slug="cobs1", name="Sample 1", role="sample", parent_id=g.id, environment_id=env.id,
                         verdict={"state": "ok", "by": "x", "at": "t"}, plan={"windows": [{"name": "w1", "half": "h1"}]})
        f = models.Game(slug="cobf", name="Full game", role="full", parent_id=g.id, environment_id=env.id)
        legacy = models.Game(slug="c19", name="Old", role=None, environment_id=env.id, imported=True,
                             plan={"windows": [{"name": "a", "half": "h1"}, {"name": "b", "half": "h2"}]})
        s.add_all([s1, f, legacy])
        s.flush()
        s.add(models.Window(game_id=s1.id, match="cobs1", name="w1", half="h1", idx=0, ref_start=0, frames=10,
                            metrics={"cameras": {}, "pairs": []}))
        run = models.Run(game_id=s1.id, kind="process", match="cobs1", state="done")
        s.add(run)
        s.flush()
        s.add(models.Unit(run_id=run.id, game_id=s1.id, uid="fuse/w1", kind="fusion", window="w1", state="done",
                          ended_at=models.now()))
        s.add(models.Unit(run_id=run.id, game_id=s1.id, uid="cam/w1/camera_01", kind="camera", window="w1",
                          camera="camera_01", state="done"))
        s.add(models.PhaseMark(game_id=f.id, mark="ko1", camera="camera_01", chapter="GX01.MP4", time_s=1.0))
        s.add(models.PhaseMark(game_id=s1.id, mark="r1s", camera="camera_01", chapter="GX01.MP4", time_s=1.0))
        s.add(models.ReviewMark(game_id=s1.id, match="cobs1", card="c", piece="p", verdict="number", number="7"))
        s.add(models.Delivery(game_id=legacy.id, half="h1", state="done"))
        return g.id, s1.id, f.id, legacy.id


def _counter():
    from gsconsole import db
    n = {"n": 0}

    def _c(conn, cursor, statement, parameters, context, executemany):
        n["n"] += 1
    eng = db.engine()
    event.listen(eng, "before_cursor_execute", _c)
    return n, lambda: event.remove(eng, "before_cursor_execute", _c)


def test_the_list_is_one_statement_and_carries_the_hierarchy(signed_in):
    _hierarchy()
    n, stop = _counter()
    try:
        r = signed_in.get("/api/games")
    finally:
        stop()
    assert r.status_code == 200
    assert n["n"] == 1, f"the dashboard asked {n['n']} questions; it must ask one"
    games = {g["slug"]: g for g in r.json()}
    assert set(games) == {"cob", "c19"}                       # top level only; the runs ride under their game
    cob = games["cob"]
    assert [x["slug"] for x in cob["runs"]] == ["cobs1", "cobf"]
    st = {x["key"]: x for x in cob["overview"]["stages"]}
    assert st["source"]["what"] == "Google Drive · 2 cameras"
    assert st["runs"]["what"] == "full game: starting" or st["runs"]["what"].startswith("full game:")
    sample = {x["key"]: x for x in cob["runs"][0]["overview"]["stages"]}
    assert sample["plan"]["what"] == "1 windows cut"
    assert sample["process"]["what"] == "2 of 2 units done"
    assert sample["check"]["what"] == "OK given"
    assert sample["review"]["what"] == "1 marks"
    assert cob["runs"][0]["windows"] == 1 and cob["runs"][0]["has_plan"] is True
    full = {x["key"]: x for x in cob["runs"][1]["overview"]["stages"]}
    assert full["marks"]["what"] == "1 of 4 whistles"
    old = {x["key"]: x for x in games["c19"]["overview"]["stages"]}
    assert old["plan"]["what"] == "2 windows"
    assert old["ship"]["what"] == "1 of 2 halves shipped"
    assert games["c19"]["windows"] == 2 and games["c19"]["imported"] is True


def test_archived_games_are_hidden_unless_asked(signed_in):
    from gsconsole import db, models
    _hierarchy()
    with db.session() as s:
        s.query(models.Game).filter_by(slug="c19").one().archived = True
    assert [g["slug"] for g in signed_in.get("/api/games").json()] == ["cob"]
    assert sorted(g["slug"] for g in signed_in.get("/api/games?include_archived=true").json()) == ["c19", "cob"]


def test_a_game_page_overview_is_one_statement(signed_in):
    from gsconsole import db, models
    from gsconsole.services import journey
    gid, s1, f, legacy = _hierarchy()
    with db.session() as s:
        g = s.get(models.Game, gid)
        n, stop = _counter()
        try:
            ov = journey.overview(s, g)
        finally:
            stop()
    assert n["n"] == 1
    assert [r["slug"] for r in ov["runs"]] == ["cobs1", "cobf"]
    assert ov["runs"][0]["stage"] == "review"                  # the sample: processed, OK given, review next


def test_the_run_page_matches_the_list(signed_in):
    """The same run read on its own page and in the list: one overview, from either road."""
    _hierarchy()
    lst = {g["slug"]: g for g in signed_in.get("/api/games").json()}
    one = signed_in.get("/api/games/cobs1").json()
    assert one["overview"] == lst["cob"]["runs"][0]["overview"]
    assert {k: v for k, v in one.items() if k in lst["cob"]["runs"][0]} == lst["cob"]["runs"][0]
