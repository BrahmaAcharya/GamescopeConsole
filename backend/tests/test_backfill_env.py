"""The backfill attaches the games to the environment the operator set up -- and leaves its settings alone.

5 Oct: the first backfill into a configured console would have overwritten the environment from worker_aws.json,
put an SSH key pair on it, and (on a name mismatch) created a second, profile-signed environment."""
from pathlib import Path

import pytest

MATCH_FOLDER = Path(r"D:\Gamescope\Cobham-19-Sep")
needs_folder = pytest.mark.skipif(not (MATCH_FOLDER / "worker_aws.json").exists(), reason="the match folder is not here")


def _add_env(**kw):
    from gsconsole import db, models
    with db.session() as s:
        e = models.Environment(**{"name": "mine", "region": "us-east-1", "auth_mode": "mfa_role",
                                  "aws_profile": "console-user", "bucket": "my-bucket", "key_name": None,
                                  "role_arn": "arn:aws:iam::123456789012:role/op", **kw})
        s.add(e)


def _env(name):
    from gsconsole import db, models
    with db.session() as s:
        return models.as_dict(s.query(models.Environment).filter_by(name=name).one())


def _count():
    from gsconsole import db, models
    with db.session() as s:
        return s.query(models.Environment).count()


def _run(tmp_db, *extra):
    from gsconsole import backfill
    return backfill.main(["--db", tmp_db, "--folder", str(MATCH_FOLDER), "--matches", "nosuchmatch", *extra])


@needs_folder
def test_the_only_environment_is_attached_untouched(tmp_db):
    _add_env()
    before = _env("mine")
    assert _run(tmp_db) == 0
    after = _env("mine")
    keep = ("auth_mode", "aws_profile", "bucket", "key_name", "role_arn", "region", "pulls_root", "image_id")
    assert {k: after[k] for k in keep} == {k: before[k] for k in keep}
    assert after["key_name"] is None and _count() == 1


@needs_folder
def test_only_an_explicit_pulls_root_is_written(tmp_db):
    _add_env()
    assert _run(tmp_db, "--env-name", "mine", "--pulls-root", "/pulls") == 0
    assert _env("mine")["pulls_root"] == "/pulls" and _env("mine")["bucket"] == "my-bucket"


@needs_folder
def test_unclear_cases_refuse(tmp_db, capsys):
    assert _run(tmp_db) == 2                                         # empty database, no name
    assert "no environment yet" in capsys.readouterr().out
    _add_env()
    _add_env(name="other")
    assert _run(tmp_db) == 2                                         # several, no name
    assert "several environments (mine, other)" in capsys.readouterr().out
    assert _run(tmp_db, "--env-name", "gamescope") == 2              # a name that does not exist
    assert "no environment called 'gamescope'" in capsys.readouterr().out
    assert _count() == 2                                             # nothing created


@needs_folder
def test_an_empty_database_creates_the_named_one(tmp_db):
    assert _run(tmp_db, "--env-name", "fresh") == 0
    e = _env("fresh")
    assert e["bucket"] and e["key_name"] is None                     # from worker_aws.json; no SSH key assumed
