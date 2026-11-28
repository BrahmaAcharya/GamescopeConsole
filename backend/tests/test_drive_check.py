"""drive-1, 2 Nov (eve2's Copy died on `invalid_grant`, user: "If it cannot reach the GDrive, it should stop us there and
then give us the steps to run"): the console reads no secret, so it stops on the token's AGE before a box is paid for
and on the box's first listing right after, and the box powers off instead of holding the next try up."""
import datetime as dt
import shutil
import subprocess
from types import SimpleNamespace

import boto3
import pytest
from moto import mock_aws

from gsconsole.services import fleet, sources, steplog, sync

NOW = dt.datetime(2026, 11, 2, 12, 0, tzinfo=dt.timezone.utc)
ARGS = dict(region="us-east-1", profile="gamescope", folder="1DZdz1ZiRawDiUJPAd8oaZY15f2R9Y_Fl", remote="gdrive")
EVE2_LOG = """[ingest 10:33:44] match eve2 -> s3://gamescope-match-047824596258/matches/eve2
[ingest 10:33:44] Drive token (SSM)
[ingest 10:33:45] a Drive listing (read-only)
2026/11/02 10:33:51 ERROR : error listing: couldn't list directory: couldn't fetch token: invalid_grant: maybe token expired? - try refreshing with "rclone config reconnect gdrive{3wPpK}:"
[ingest 10:33:51] Drive listing failed
[ingest 10:33:51] EXIT 4
"""


def _days_ago(n):
    return NOW - dt.timedelta(days=n)


# ── the states ───────────────────────────────────────────────────────────────────────────────

def test_a_fresh_token_lets_the_copy_go():
    c = sources.drive_check("legacy_ssm", written=_days_ago(2), now=NOW, **ARGS)
    assert c["state"] == "ok" and c["steps"] == [] and c["token_days"] == 2.0


def test_a_token_at_the_testing_limit_stops_with_the_steps():
    c = sources.drive_check("legacy_ssm", written=_days_ago(10), now=NOW, **ARGS)
    assert c["state"] == "stale" and "10 days ago" in c["why"] and c["steps"]


def test_a_token_whose_age_cannot_be_seen_never_stops_a_copy():
    c = sources.drive_check("legacy_ssm", written=None, now=NOW, **ARGS)
    assert c["state"] == "unknown" and c["state"] not in sources.DRIVE_STOPS


def test_a_refusal_stands_until_the_token_is_stored_again():
    at = NOW - dt.timedelta(hours=1)
    assert sources.drive_check("legacy_ssm", written=_days_ago(2), refused_at=at, now=NOW, **ARGS)["state"] == "refused"
    fixed = sources.drive_check("legacy_ssm", written=NOW, refused_at=at, now=NOW, **ARGS)
    assert fixed["state"] == "ok" and fixed["steps"] == []


def test_a_service_account_is_judged_by_the_last_box_only():
    at = NOW - dt.timedelta(hours=1)
    assert sources.drive_check("service_account", now=NOW, **ARGS)["state"] == "ok"             # never by age
    c = sources.drive_check("service_account", refused_at=at, connected_at=_days_ago(3), now=NOW, identity="i@p.iam", **ARGS)
    assert c["state"] == "refused" and "i@p.iam" in c["steps"][0]["text"]
    assert sources.drive_check("service_account", refused_at=at, connected_at=NOW, now=NOW, **ARGS)["state"] == "ok"


def test_a_naive_database_time_compares_with_aws_times():
    at = (NOW - dt.timedelta(hours=1)).replace(tzinfo=None)
    assert sources.drive_check("legacy_ssm", written=_days_ago(2), refused_at=at, now=NOW, **ARGS)["state"] == "refused"


# ── the steps ────────────────────────────────────────────────────────────────────────────────

def test_the_steps_carry_this_games_values_and_the_lessons():
    steps = sources.drive_steps("legacy_ssm", **ARGS)
    codes = [s["code"] for s in steps if s.get("code")]
    assert codes[0] == "rclone config reconnect gdrive:"
    assert codes[1] == "rclone lsd gdrive: --drive-root-folder-id 1DZdz1ZiRawDiUJPAd8oaZY15f2R9Y_Fl"
    assert codes[2].startswith("rclone config show gdrive | Out-File -Encoding ascii")       # one remote, never rclone.conf
    put = codes[3]
    assert "--name /gamescope/rclone-conf" in put and "--region us-east-1" in put and "--profile gamescope" in put
    assert '--value "file://' in put                                                          # through a file (24 Oct)
    assert not any("rclone.conf" in c for c in codes)                                         # it also holds gdrive-rw
    assert codes[4].startswith("Remove-Item")


def test_no_value_is_assumed_when_the_environment_has_none():
    put = [s["code"] for s in sources.drive_steps("legacy_ssm", region="", profile=None) if "put-parameter" in s.get("code", "")][0]
    assert "--region <region>" in put
    # no profile = the AWS CLI's default credentials, as the console's own sign-in: no placeholder to edit (28 Nov:
    # the steps are pasted as they are)
    assert "--profile" not in put and put.endswith("--overwrite")


# ── the steps one click away, before anything stops (28 Nov, the user: "If the GDrive token has expired (that we use
# to copy the files) then give the steps right there to refresh it again. That helps in not asking you again and again.")

def test_the_refresh_steps_are_there_while_the_token_is_still_good():
    c = sources.drive_check("legacy_ssm", written=_days_ago(2), now=NOW, **ARGS)
    assert c["state"] == "ok" and c["steps"] == []                                      # nothing stops the copy
    assert c["refresh"] == sources.drive_steps("legacy_ssm", **ARGS) and c["token_life_days"] == sources.TOKEN_DAYS
    unknown = sources.drive_check("legacy_ssm", written=None, now=NOW, **ARGS)
    assert unknown["state"] == "unknown" and unknown["refresh"] and "token_days" not in unknown
    stale = sources.drive_check("legacy_ssm", written=_days_ago(10), now=NOW, **ARGS)
    assert stale["steps"] == stale["refresh"]                                            # one set of steps
    assert sources.drive_check("service_account", now=NOW, identity="i@p.iam", **ARGS)["refresh"][0]["text"].startswith(
        "In Drive, share the match folder with i@p.iam")


def test_the_reconnect_says_what_to_answer_and_an_edge_game_lists_its_record_folder():
    steps = sources.drive_steps("legacy_ssm", edge=True, **ARGS)
    assert "Press Enter at each question" in steps[0]["text"] and "Shared Drive: no" in steps[0]["text"]
    assert steps[1]["text"] == "This should list the record folder."
    assert sources.drive_steps("legacy_ssm", **ARGS)[1]["text"] == "This should list the camera folders."


def test_no_step_prints_the_token():
    for st in sources.drive_steps("legacy_ssm", **ARGS):
        code = st.get("code", "")
        assert not code.startswith("rclone config show") or "| Out-File" in code              # into a file, not the screen
        assert "Get-Content" not in code and "cat " not in code and "get-parameter" not in code


# ── what the console can see, and only that ──────────────────────────────────────────────────

@mock_aws
def test_the_tokens_age_comes_from_the_parameter_without_reading_it():
    sess = boto3.Session(region_name="us-east-1")
    assert sources.token_written(sess, "us-east-1") is None
    sess.client("ssm").put_parameter(Name=sources.LEGACY_PARAM, Value="secret", Type="SecureString")
    assert sources.token_written(sess, "us-east-1") is not None


def test_a_session_without_rights_is_unknown_not_a_crash():
    class Sess:
        def client(self, *a, **k):
            raise RuntimeError("no credentials")
    assert sources.token_written(Sess(), "us-east-1") is None


# ── the box ──────────────────────────────────────────────────────────────────────────────────

def test_eve2s_log_reads_as_a_refusal_with_the_words_and_the_flag():
    assert steplog.box_progress(EVE2_LOG, "ingest")["failed"] == "exited with code 4"
    assert sources.drive_refused(EVE2_LOG)
    assert not sources.drive_refused("[ingest 10:33:51] census failed\n[ingest 10:33:51] EXIT 2\n")

    class Store:
        def get_bytes(self, key):
            return EVE2_LOG.encode() if key.endswith("ingest.log") else None
    run = SimpleNamespace(match="eve2", kind="ingest", instance_id=None, params={"mode": "copy"}, state="running",
                          error=None, ended_at=None, progress=None, last_synced=None)
    sync.sync_box_run(None, run, Store())
    assert run.state == "failed" and run.params == {"mode": "copy", "drive_refused": True}
    assert "Google refused the Drive token" in run.error and "Copy tab" in run.error


def test_a_refused_box_powers_off_and_a_delivery_box_keeps_its_hold():
    env = SimpleNamespace(region="us-east-1", bucket="b", store_prefix="matches")
    copy = fleet.after_bash(env, "eve2", "copy", keep=False)
    assert "if [ $rc -eq 0 ] || [ $rc -eq 4 ]; then shutdown -h now; else" in copy
    assert f"shutdown -h +{fleet.HOLD_MIN}" in copy                        # any other failure still holds
    assert "if [ $rc -eq 0 ]; then shutdown -h now; else" in fleet.after_bash(env, "eve2", "delivery", keep=False)
    bash = shutil.which("bash")
    if bash:
        r = subprocess.run([bash, "-n"], input="rc=4\n" + copy + "\n", capture_output=True, text=True)
        assert r.returncode == 0, r.stderr


# ── the routes ───────────────────────────────────────────────────────────────────────────────

def _game(auth="legacy_ssm"):
    from gsconsole import db, models
    with db.session() as s:
        g = models.Game(slug="eve2", name="Everton", role="game", environment_id=s.query(models.Environment).first().id)
        s.add(g)
        s.flush()
        s.add(models.Source(game_id=g.id, kind="drive", auth=auth, drive_root_folder_id="1DZdz1ZiRawDiUJPAd8oaZY15f2R9Y_Fl",
                            secret_ref="ssm:/gamescope/rclone-conf", active=True,
                            cams={"camera_01": {"dir": "CAM1", "chapters": ["GX010023.MP4"]}}))
        return g.id


def _launch_stub(monkeypatch):
    from gsconsole.services import matchcfg
    seen = []
    monkeypatch.setattr(matchcfg, "copy_config", lambda s, g: {"mode": "copy"})
    monkeypatch.setattr(fleet, "launch_box_mode", lambda *a, **k: seen.append(a) or {"instance_id": "i-1", "code": {"key": "k"}})
    return seen


def test_the_copy_stops_before_a_box_on_an_old_token_and_goes_when_told(signed_in, monkeypatch):
    _game()
    seen = _launch_stub(monkeypatch)
    monkeypatch.setattr(sources, "token_written", lambda sess, region: dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=10))
    chk = signed_in.get("/api/games/eve2/source/drive/check").json()
    assert chk["state"] == "stale"
    assert any("1DZdz1ZiRawDiUJPAd8oaZY15f2R9Y_Fl" in st.get("code", "") for st in chk["steps"])
    r = signed_in.post("/api/games/eve2/ingest", json={"mode": "copy"})
    assert r.status_code == 409 and "Copy tab" in r.text and not seen                     # no box launched
    assert signed_in.post("/api/games/eve2/ingest", json={"mode": "copy", "drive_anyway": True}).status_code == 200
    assert seen


def test_a_fresh_token_copies_without_asking(signed_in, monkeypatch):
    _game()
    seen = _launch_stub(monkeypatch)
    monkeypatch.setattr(sources, "token_written", lambda sess, region: dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1))
    assert signed_in.post("/api/games/eve2/ingest", json={"mode": "copy"}).status_code == 200 and seen


def test_the_last_box_refusal_stops_the_next_copy_until_the_token_is_stored(signed_in, monkeypatch):
    from gsconsole import db, models
    gid = _game()
    _launch_stub(monkeypatch)
    written = {"at": dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1)}
    monkeypatch.setattr(sources, "token_written", lambda sess, region: written["at"])
    ended = dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=5)
    with db.session() as s:
        s.add(models.Run(game_id=gid, kind="ingest", match="eve2", label="Copy footage", state="failed", ended_at=ended,
                         params={"mode": "copy", "drive_refused": True}, created_by="t"))
    assert signed_in.get("/api/games/eve2/source/drive/check").json()["state"] == "refused"
    assert signed_in.post("/api/games/eve2/ingest", json={"mode": "copy"}).status_code == 409
    written["at"] = dt.datetime.now(dt.timezone.utc)                                      # the user stored a new token
    assert signed_in.get("/api/games/eve2/source/drive/check").json()["state"] == "ok"


def test_an_edge_games_copy_tab_has_the_refresh_steps_before_any_stop(signed_in, monkeypatch):
    from gsconsole import db, models
    gid = _game()
    with db.session() as s:
        s.get(models.Game, gid).role = "edge"
    monkeypatch.setattr(sources, "token_written", lambda sess, region: dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=3))
    chk = signed_in.get("/api/games/eve2/source/drive/check").json()
    assert chk["state"] == "ok" and chk["steps"] == [] and chk["token_days"] == 3.0 and chk["token_life_days"] == 7
    codes = [st.get("code", "") for st in chk["refresh"]]
    assert codes[0] == "rclone config reconnect gdrive:" and codes[1].endswith("--drive-root-folder-id 1DZdz1ZiRawDiUJPAd8oaZY15f2R9Y_Fl")
    assert any("--name /gamescope/rclone-conf" in c for c in codes)
    assert chk["refresh"][1]["text"] == "This should list the record folder."


def test_the_source_tab_can_ask_about_the_token_before_connecting(signed_in, monkeypatch):
    from gsconsole import db, models
    with db.session() as s:
        s.add(models.Game(slug="new", name="New", role="game", environment_id=s.query(models.Environment).first().id))
    monkeypatch.setattr(sources, "token_written", lambda sess, region: dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=9))
    assert signed_in.get("/api/games/new/source/drive/check").json()["state"] == "none"
    chk = signed_in.get("/api/games/new/source/drive/check", params={
        "auth": "legacy_ssm", "folder": "https://drive.google.com/drive/folders/1DZdz1ZiRawDiUJPAd8oaZY15f2R9Y_Fl"}).json()
    assert chk["state"] == "stale"
    assert any(st.get("code", "").endswith("--drive-root-folder-id 1DZdz1ZiRawDiUJPAd8oaZY15f2R9Y_Fl") for st in chk["steps"])
