"""Footage is done once the source is PROVED (24 Oct, cob): the console tests the service-account / Drive-owner / S3
routes at connect, but never the existing-token route (it never reads that secret) -- so a game connected that way
could never open its Runs tab. A finished copy read every chapter through the source: it counts as the test, on the
new game shape and on the legacy one."""
import pytest

from gsconsole.services import journey


def _make(role):
    from gsconsole import db, models
    with db.session() as s:
        g = models.Game(slug="cob", name="Cobham", role=role, environment_id=s.query(models.Environment).first().id)
        s.add(g)
        s.flush()
        s.add(models.Source(game_id=g.id, kind="drive", auth="legacy_ssm", drive_root_folder_id="1abc",
                            secret_ref="ssm:/gamescope/rclone-conf", active=True,
                            cams={c: {"dir": c, "chapters": ["GX010018.MP4"]} for c in ("camera_01", "camera_02")}))
        return g.id


def _footage(gid):
    from gsconsole import db, models
    with db.session() as s:
        st = {x["key"]: x for x in journey.overview(s, s.get(models.Game, gid))["stages"]}
        return st["source"]["state"], st["source"]["what"]


@pytest.mark.parametrize("role", ["game", None])
def test_a_finished_copy_proves_an_untested_source(signed_in, role):
    from gsconsole import db, models
    gid = _make(role)
    assert _footage(gid) == ("now", "connected, not tested yet")
    with db.session() as s:
        s.add(models.Run(game_id=gid, kind="ingest", match="cob", state="failed", params={"mode": "copy"}))
    assert _footage(gid)[0] == "now"                                    # a failed copy proves nothing
    with db.session() as s:
        s.add(models.Run(game_id=gid, kind="ingest", match="cob", state="done", params={"mode": "copy"}))
    assert _footage(gid) == ("done", "Google Drive · 2 cameras · proved by the copy")


def test_a_tested_source_reads_as_before(signed_in):
    from gsconsole import db, models
    gid = _make("game")
    with db.session() as s:
        s.query(models.Source).filter_by(game_id=gid).one().tested_at = models.now()
    assert _footage(gid) == ("done", "Google Drive · 2 cameras")
