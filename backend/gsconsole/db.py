"""Database engine + sessions. One engine per configured URL + schema; re-created when the first-launch screen saves.

A named schema (CONSOLE_DB_SCHEMA, or the first-launch screen) is the console's whole world: every connection sets
search_path to that schema alone, so the tables, Alembic's version table and every query land there and nothing
touches public. The schema is created on the first migration when the database user may; else the DBA creates it
once (CREATE SCHEMA <name> AUTHORIZATION <console user>).
"""
from __future__ import annotations

import threading
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from . import config


class Base(DeclarativeBase):
    pass


_lock = threading.Lock()
_engine: Engine | None = None
_key: tuple | None = None
_Session: sessionmaker | None = None


def _is_sqlite(url: str) -> bool:
    return url.startswith("sqlite")


def make_engine(url: str, schema: str | None = None) -> Engine:
    """schema is ignored on SQLite (the tests); on Postgres it becomes the connection's only search_path entry."""
    schema = config.check_schema(schema)
    kw = {"pool_pre_ping": True, "future": True}
    if _is_sqlite(url):
        kw["connect_args"] = {"check_same_thread": False}
    else:
        kw.update(pool_size=5, max_overflow=5, pool_recycle=1800,
                  connect_args={"connect_timeout": 10, "application_name": "gamescope-console"})
    e = create_engine(url, **kw)
    if schema and not _is_sqlite(url):
        @event.listens_for(e, "connect", insert=True)
        def _search_path(dbapi_conn, _rec):
            # SQLAlchemy's recipe: SET outside a transaction, so no rollback can undo it; insert=True runs it before
            # the dialect reads current_schema(), so the default schema (Alembic's too) is this one. A plain SET also
            # survives poolers that drop startup options.
            auto = dbapi_conn.autocommit
            dbapi_conn.autocommit = True
            cur = dbapi_conn.cursor()
            cur.execute(f'SET SESSION search_path TO "{schema}"')
            cur.close()
            dbapi_conn.autocommit = auto
    return e


def engine() -> Engine | None:
    global _engine, _key, _Session
    s = config.database_setting()
    key = (s.url, s.schema)
    with _lock:
        if key != _key:
            if _engine is not None:
                _engine.dispose()
            _engine, _Session, _key = None, None, None
            if s.url:
                _engine = make_engine(s.url, s.schema)     # a bad schema name raises; the setup page shows why
                _Session = sessionmaker(bind=_engine, expire_on_commit=False)
            _key = key
        return _engine


def reset() -> None:
    global _key
    with _lock:
        _key = ("__reset__",)


def _schema_problem(conn, schema: str) -> str | None:
    """Why this user cannot use the schema, or None. Missing is fine when the user may create it."""
    exists, db_create = conn.execute(text(
        "SELECT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = :s), "
        "has_database_privilege(current_database(), 'CREATE')"), {"s": schema}).one()
    if not exists:
        return None if db_create else (
            f'schema "{schema}" does not exist and this user may not create it -- as the database owner run: '
            f"CREATE SCHEMA {schema} AUTHORIZATION <console user>")
    usage, create = conn.execute(text(
        "SELECT has_schema_privilege(:s, 'USAGE'), has_schema_privilege(:s, 'CREATE')"), {"s": schema}).one()
    if not usage or not create:
        return (f'this user lacks {"USAGE and CREATE" if not usage and not create else "USAGE" if not usage else "CREATE"}'
                f' on schema "{schema}" -- GRANT USAGE, CREATE ON SCHEMA {schema} TO <console user>')
    return None


def test_url(url: str, schema: str | None = None) -> str | None:
    """None when the URL connects, answers SELECT 1 and (with a schema) may use or create it; else a one-line reason
    (no password in it)."""
    try:
        e = make_engine(config.normalize_db_url(url))
        try:
            with e.connect() as c:
                c.execute(text("SELECT 1"))
                schema = config.check_schema(schema)
                if schema and not _is_sqlite(e.url.drivername):
                    return _schema_problem(c, schema)
        finally:
            e.dispose()
        return None
    except Exception as ex:          # noqa: BLE001 -- the reason goes to the setup page
        msg = str(ex).splitlines()[0] if str(ex) else type(ex).__name__
        return msg.replace(url, config.redact_db_url(url) or "")[:300]


def ensure_schema(url: str, schema: str) -> bool:
    """Create the schema when missing (True = created). Its own short-lived engine: the main one may have connected
    while the schema did not exist and cached an empty default schema."""
    e = make_engine(url)
    try:
        with e.begin() as c:
            if c.execute(text("SELECT 1 FROM pg_namespace WHERE nspname = :s"), {"s": schema}).first():
                return False
            try:
                c.execute(text(f'CREATE SCHEMA "{schema}"'))
            except DBAPIError as ex:
                raise RuntimeError(
                    f'schema "{schema}" does not exist and this user may not create it -- as the database owner '
                    f"run: CREATE SCHEMA {schema} AUTHORIZATION <console user>") from ex
        return True
    finally:
        e.dispose()


@contextmanager
def session() -> Session:
    if engine() is None or _Session is None:
        raise RuntimeError("database not configured")
    s = _Session()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()


def get_db():
    """FastAPI dependency."""
    with session() as s:
        yield s


def alembic_cfg():
    from alembic.config import Config
    here = Path(__file__).resolve().parent
    cfg = Config()
    cfg.set_main_option("script_location", str(here / "migrations"))
    return cfg


def migrate() -> str:
    """alembic upgrade head on the configured database (in its schema); returns the head revision."""
    from alembic import command
    from alembic.script import ScriptDirectory
    s = config.database_setting()
    schema = config.check_schema(s.schema) if s.url and not _is_sqlite(s.url) else None
    if schema and ensure_schema(s.url, schema):
        reset()
    e = engine()
    if e is None:
        raise RuntimeError("database not configured")
    cfg = alembic_cfg()
    with e.begin() as conn:
        if schema:
            cur = conn.execute(text("SELECT current_schema()")).scalar()
            if cur != schema:
                raise RuntimeError(f"search_path did not take: tables would go to {cur!r}, not {schema!r}")
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "head")
    return ScriptDirectory.from_config(cfg).get_current_head()


def current_revision() -> str | None:
    from alembic.runtime.migration import MigrationContext
    e = engine()
    if e is None:
        return None
    try:
        with e.connect() as c:
            return MigrationContext.configure(c).get_current_revision()
    except Exception:              # noqa: BLE001
        return None


def head_revision() -> str:
    from alembic.script import ScriptDirectory
    return ScriptDirectory.from_config(alembic_cfg()).get_current_head()
