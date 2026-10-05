"""IAM user + MFA sign-in (the interim until Identity Center): the profile's keys assume the operator role with the
code from the operator's phone; the role's credentials live in memory and end the session when they end."""
import datetime as dt

import pytest
from moto import mock_aws

from gsconsole.services.iam_policy import role_trust_policy, user_policy

ROLE = "arn:aws:iam::123456789012:role/console-operator"
MFA = "arn:aws:iam::123456789012:mfa/phone"


@pytest.fixture()
def profile(monkeypatch, tmp_path):
    """A stand-in for the .aws folder the container mounts: one profile holding the IAM user's key."""
    (tmp_path / "credentials").write_text("[console-user]\naws_access_key_id = testing\n"
                                          "aws_secret_access_key = testing\n", encoding="utf-8")
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "credentials"))
    monkeypatch.setenv("AWS_CONFIG_FILE", str(tmp_path / "config"))
    return "console-user"


def _env(client, **over):
    client.headers["x-console"] = "1"
    body = {"name": "dev1", "region": "us-east-1", "auth_mode": "mfa_role", "aws_profile": "console-user",
            "role_arn": ROLE, "mfa_serial": MFA, "role_hours": 2, **over}
    r = client.post("/api/environments", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def test_sign_in_with_the_code(client, profile):
    e = _env(client)
    assert (e["role_arn"], e["mfa_serial"], e["role_hours"]) == (ROLE, MFA, 2)
    assert client.get("/api/environments/bootstrap").json()[0]["mfa_ready"] is True
    with mock_aws():
        assert client.post("/api/auth/mfa", json={"code": "12a456"}).status_code == 400
        assert client.post("/api/auth/mfa", json={"code": "12345"}).status_code == 400
        r = client.post("/api/auth/mfa", json={"code": "123 456"})
        assert r.status_code == 200, r.text
        me = client.get("/api/auth/me").json()
    assert me["signed_in"] and me["mode"] == "mfa_role"
    assert "assumed-role/console-operator/console-" in me["arn"] and me["name"].startswith("console-")
    left = dt.datetime.fromisoformat(me["expires_at"]) - dt.datetime.now(dt.timezone.utc)
    assert dt.timedelta(hours=1, minutes=50) < left <= dt.timedelta(hours=2)      # the role's credentials, not 12 h
    from gsconsole import db, models
    with db.session() as s:
        row = s.query(models.AuditLog).filter_by(action="auth.sign_in").one()
        assert row.details["mode"] == "mfa_role" and row.details["role"] == ROLE


def test_refusals_say_why(client, profile):
    _env(client, aws_profile="nope")
    with mock_aws():
        r = client.post("/api/auth/mfa", json={"code": "123456"})
    assert r.status_code == 403 and "no AWS profile called 'nope'" in r.json()["detail"]


@pytest.mark.parametrize("shell_profile", ["gamescope", ""])
def test_a_shell_profile_is_ignored(monkeypatch, tmp_path, profile, shell_profile):
    """5 Oct: compose passed the shell's AWS_PROFILE=gamescope; the key-built role session then looked for that
    profile in a key folder holding only the console user's -- and an EMPTY value fails the same way (profile '')."""
    from fastapi.testclient import TestClient
    from gsconsole import db
    from gsconsole.main import create_app
    monkeypatch.setenv("CONSOLE_DATABASE_URL", f"sqlite:///{(tmp_path / 'c.db').as_posix()}")
    monkeypatch.setenv("CONSOLE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AWS_PROFILE", shell_profile)
    db.reset()
    db.migrate()
    with TestClient(create_app(no_sync=True)) as c:
        _env(c)
        with mock_aws():
            r = c.post("/api/auth/mfa", json={"code": "123456"})
    assert r.status_code == 200, r.text
    db.reset()


def test_wrong_mode_and_bad_settings(client, profile):
    client.headers["x-console"] = "1"
    for bad in ({"role_arn": "console-operator"}, {"mfa_serial": "arn:aws:iam::123456789012:user/x"},
                {"role_hours": 13}, {"auth_mode": "keys"}):
        r = client.post("/api/environments", json={"name": "bad", "region": "us-east-1", "auth_mode": "mfa_role", **bad})
        assert r.status_code == 400, (bad, r.text)
    _env(client, auth_mode="sso", sso_start_url="https://x.awsapps.com/start", sso_region="eu-west-2",
         sso_account_id="123456789012", sso_role_name="Set")
    assert client.post("/api/auth/mfa", json={"code": "123456"}).status_code == 409


def test_the_two_extra_policies():
    t = role_trust_policy("arn:aws:iam::123456789012:user/console")
    st = t["Statement"][0]
    assert st["Principal"] == {"AWS": "arn:aws:iam::123456789012:user/console"}
    assert st["Action"] == "sts:AssumeRole" and st["Condition"] == {"Bool": {"aws:MultiFactorAuthPresent": "true"}}
    u = user_policy(ROLE)
    assert u["Statement"] == [{"Sid": "OnlyAssumeTheOperatorRole", "Effect": "Allow", "Action": "sts:AssumeRole",
                               "Resource": ROLE}]
    for bad in ("console", "arn:aws:iam::123456789012:role/x"):
        with pytest.raises(ValueError):
            role_trust_policy(bad)
    with pytest.raises(ValueError):
        user_policy("arn:aws:iam::123456789012:user/x")
