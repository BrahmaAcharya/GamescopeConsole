import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
os.environ["AWS_ACCESS_KEY_ID"] = "testing"          # moto only; tests never reach AWS
os.environ["AWS_SECRET_ACCESS_KEY"] = "testing"
os.environ.pop("AWS_PROFILE", None)

MATCH_FOLDER = Path(r"D:\Gamescope\Cobham-19-Sep")


@pytest.fixture()
def tmp_db(monkeypatch):
    """A fresh database per test: SQLite in a temp folder, or -- with CONSOLE_TEST_PG set to a Postgres URL (a
    scratch server, never RDS) -- a schema of its own on that server, dropped after. The Postgres mode exists because
    a dialect-only bug (dash-1d, 27 Oct: a jsonpath bound as varchar) passed every SQLite test and failed on RDS."""
    d = tempfile.mkdtemp(prefix="gstest_")
    pg = os.environ.get("CONSOLE_TEST_PG", "").strip()
    schema = None
    if pg:
        import uuid
        schema = "t_" + uuid.uuid4().hex[:10]
        url = pg
        monkeypatch.setenv("CONSOLE_DB_SCHEMA", schema)
    else:
        url = f"sqlite:///{Path(d) / 'console.db'}".replace("\\", "/")
        monkeypatch.delenv("CONSOLE_DB_SCHEMA", raising=False)
    monkeypatch.setenv("CONSOLE_DATABASE_URL", url)
    monkeypatch.setenv("CONSOLE_DATA_DIR", d)
    from gsconsole import db
    db.reset()
    db.migrate()
    yield url
    eng = db.engine()
    db.reset()
    if schema:
        from sqlalchemy import text
        if eng is not None:
            eng.dispose()
        e = db.make_engine(url)
        try:
            with e.begin() as c:
                c.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        finally:
            e.dispose()


@pytest.fixture()
def client(tmp_db):
    from fastapi.testclient import TestClient
    from gsconsole.main import create_app
    with TestClient(create_app(no_sync=True)) as c:
        yield c


@pytest.fixture()
def signed_in(client):
    """A console session without AWS: a fake credential source."""
    from gsconsole import auth

    class Fake(auth.CredentialSource):
        mode = "profile"

        def session(self, region=None):
            import boto3
            return boto3.Session(aws_access_key_id="testing", aws_secret_access_key="testing", region_name=region or "us-east-1")

    from gsconsole import db, models
    with db.session() as s:
        if not s.query(models.Environment).count():
            s.add(models.Environment(name="test", bucket="gamescope-test", auth_mode="profile", account_id="123456789012"))
    cs = auth.STORE.create(auth.Identity(arn="arn:aws:iam::123456789012:user/tester", account="123456789012",
                                         user_id="AID", name="tester"), Fake(), 1)
    client.cookies.set(auth.COOKIE, cs.token)
    client.headers["x-console"] = "1"
    return client
