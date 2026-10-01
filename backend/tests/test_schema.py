"""A named Postgres schema (CONSOLE_DB_SCHEMA): the name rules, where the setting comes from, and -- on a real
(embedded) Postgres -- that the tables and Alembic's version table land in the schema and public stays empty."""
import json
import tempfile
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from gsconsole import config, db

CONSOLE_TABLES = {"environment", "game", "run", "unit", "step_run", "audit_log", "alembic_version"}


def test_schema_names():
    assert config.check_schema("") is None and config.check_schema(None) is None and config.check_schema("  ") is None
    assert config.check_schema("gamescope") == "gamescope"
    assert config.check_schema(" gs_console_2 ") == "gs_console_2"
    for bad in ("Gamescope", "2gs", "gs-console", 'gs"; drop table x; --', "pg_console", "a" * 64, "public.x"):
        with pytest.raises(ValueError):
            config.check_schema(bad)


def test_raw_password_with_at_sign():
    """An RDS password pasted raw: the host is what follows the LAST '@' (1 Oct: 'xx@123' made '123@<host>' a host)."""
    from sqlalchemy.engine import make_url
    for raw, pw in (("postgresql://gs:Secr@t@123@db.example.com:5432/gsdb", "Secr@t@123"),
                    ("postgres://gs:50%off@x@db.example.com:5432/gsdb", "50%off@x"),
                    ("postgresql://gs:pa:ss/w?rd#1@db.example.com:5432/gsdb", "pa:ss/w?rd#1"),
                    ("postgresql://gs:Secr%40t@db.example.com:5432/gsdb", "Secr@t")):        # already encoded: kept
        n = config.normalize_db_url(raw)
        u = make_url(n)
        assert (u.host, u.port, u.database, u.username, u.password) == ("db.example.com", 5432, "gsdb", "gs", pw), raw
        assert config.normalize_db_url(n) == n                                              # idempotent
        assert config.redact_db_url(n) == "postgresql+psycopg://gs:****@db.example.com:5432/gsdb"
    assert config.normalize_db_url("sqlite:///x.db") == "sqlite:///x.db"


def test_schema_setting_precedence(monkeypatch, tmp_path):
    monkeypatch.setenv("CONSOLE_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("CONSOLE_DATABASE_URL", raising=False)
    monkeypatch.delenv("CONSOLE_DB_SCHEMA", raising=False)
    config.save_database_url("postgresql://u:p@h:5432/d", "from_file")
    s = config.database_setting()
    assert (s.source, s.schema) == ("file", "from_file")
    monkeypatch.setenv("CONSOLE_DB_SCHEMA", "from_env")
    assert config.database_setting().schema == "from_env"           # the variable wins over the file
    monkeypatch.setenv("CONSOLE_DATABASE_URL", "postgresql://u:p@h:5432/d")
    assert (config.database_setting().source, config.database_setting().schema) == ("env", "from_env")
    monkeypatch.delenv("CONSOLE_DB_SCHEMA")
    assert config.database_setting().schema is None                 # an env URL never borrows the file's schema
    config.save_database_url("postgresql://u:p@h:5432/d", None)
    assert "database_schema" not in json.loads(config.settings_path().read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def pg():
    pgserver = pytest.importorskip("pgserver")
    srv = pgserver.get_server(tempfile.mkdtemp(prefix="gs_pg_"), cleanup_mode="stop")
    yield srv.get_uri()
    srv.cleanup()


def _tables(url, schema):
    e = create_engine(config.normalize_db_url(url))
    with e.connect() as c:
        rows = c.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = :s"), {"s": schema}).scalars().all()
    e.dispose()
    return set(rows)


def _admin(url, *sql):
    e = create_engine(config.normalize_db_url(url), isolation_level="AUTOCOMMIT")
    with e.connect() as c:
        for q in sql:
            c.execute(text(q))
    e.dispose()


def test_postgres_schema_end_to_end(pg, monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from gsconsole import models
    from gsconsole.main import create_app

    _admin(pg, "CREATE DATABASE gs_schema_test")
    url = pg.rsplit("/", 1)[0] + "/gs_schema_test"
    monkeypatch.setenv("CONSOLE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CONSOLE_DATABASE_URL", url)
    monkeypatch.setenv("CONSOLE_DB_SCHEMA", "gs_console")
    db.reset()
    head = db.migrate()                                    # creates the schema, then the tables in it
    assert CONSOLE_TABLES <= _tables(url, "gs_console")
    assert not _tables(url, "public") & CONSOLE_TABLES     # public untouched
    assert db.current_revision() == head
    assert db.migrate() == head                            # idempotent
    with db.session() as s:
        s.add(models.Environment(name="schema-test", bucket="b", auth_mode="profile"))
    with db.session() as s:
        assert s.query(models.Environment).count() == 1
        assert s.execute(text("SELECT current_schema()")).scalar() == "gs_console"
    with TestClient(create_app(no_sync=True)) as c:
        d = c.get("/api/setup").json()["database"]
    assert d["ok"] and d["migrated"] and d["schema"] == "gs_console" and d["schema_from"] == "CONSOLE_DB_SCHEMA"

    # the same database without a schema = a separate, empty console in public
    monkeypatch.delenv("CONSOLE_DB_SCHEMA")
    db.reset()
    db.migrate()
    assert CONSOLE_TABLES <= _tables(url, "public")
    with db.session() as s:
        assert s.query(models.Environment).count() == 0
    db.reset()


def test_postgres_schema_permissions(pg, monkeypatch, tmp_path):
    """A user who may not create schemas gets the DBA's one-line fix, before anything is written; once the DBA has
    created + granted the schema, that same user migrates into it."""
    _admin(pg, "CREATE DATABASE gs_perm_test", "CREATE ROLE gs_limited LOGIN")
    host = pg.split("@", 1)[1].rsplit("/", 1)[0]
    limited = f"postgresql://gs_limited@{host}/gs_perm_test"
    admin = pg.rsplit("/", 1)[0] + "/gs_perm_test"
    _admin(admin, "REVOKE CREATE ON SCHEMA public FROM PUBLIC")
    assert db.test_url(limited) is None                                  # connects
    assert db.test_url(f"postgresql://gs_limited:Secr@t@123@{host}/gs_perm_test") is None   # raw '@' password parses
    err = db.test_url(limited, "gs_console")
    assert err and "may not create it" in err and "CREATE SCHEMA gs_console AUTHORIZATION" in err
    _admin(admin, "CREATE SCHEMA gs_console")                            # exists, but no grants
    err = db.test_url(limited, "gs_console")
    assert err and "USAGE and CREATE" in err and "GRANT USAGE, CREATE ON SCHEMA gs_console" in err
    _admin(admin, "GRANT USAGE, CREATE ON SCHEMA gs_console TO gs_limited")
    assert db.test_url(limited, "gs_console") is None
    assert "lower-case" in (db.test_url(limited, "Bad-Name") or "")

    monkeypatch.setenv("CONSOLE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CONSOLE_DATABASE_URL", limited)
    monkeypatch.setenv("CONSOLE_DB_SCHEMA", "gs_console")
    db.reset()
    db.migrate()                                           # no CREATE on the database needed: the schema exists
    assert CONSOLE_TABLES <= _tables(admin, "gs_console")
    db.reset()
    monkeypatch.setenv("CONSOLE_DB_SCHEMA", "gs_other")    # a missing schema it may not create: a clear refusal
    with pytest.raises(RuntimeError, match="may not create it"):
        db.migrate()
    db.reset()
