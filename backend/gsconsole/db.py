"""Database engine + sessions. One engine per configured URL; re-created when the first-launch screen saves a URL."""
from __future__ import annotations

import threading
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from . import config


class Base(DeclarativeBase):
    pass


_lock = threading.Lock()
_engine: Engine | None = None
_url: str | None = None
_Session: sessionmaker | None = None


def make_engine(url: str) -> Engine:
    kw = {"pool_pre_ping": True, "future": True}
    if url.startswith("sqlite"):
        kw["connect_args"] = {"check_same_thread": False}
    else:
        kw.update(pool_size=5, max_overflow=5, pool_recycle=1800,
                  connect_args={"connect_timeout": 10, "application_name": "gamescope-console"})
    return create_engine(url, **kw)


def engine() -> Engine | None:
    global _engine, _url, _Session
    s = config.database_setting()
    with _lock:
        if s.url != _url:
            if _engine is not None:
                _engine.dispose()
            _engine = make_engine(s.url) if s.url else None
            _Session = sessionmaker(bind=_engine, expire_on_commit=False) if _engine else None
            _url = s.url
        return _engine


def reset() -> None:
    global _url
    with _lock:
        _url = "__reset__"


def test_url(url: str) -> str | None:
    """None when the URL connects and answers SELECT 1, else a one-line reason (no password in it)."""
    try:
        e = make_engine(config.normalize_db_url(url))
        with e.connect() as c:
            c.execute(text("SELECT 1"))
        e.dispose()
        return None
    except Exception as ex:          # noqa: BLE001 -- the reason goes to the setup page
        msg = str(ex).splitlines()[0] if str(ex) else type(ex).__name__
        return msg.replace(url, config.redact_db_url(url) or "")[:300]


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
    """alembic upgrade head on the configured database; returns the head revision."""
    from alembic import command
    from alembic.script import ScriptDirectory
    e = engine()
    if e is None:
        raise RuntimeError("database not configured")
    cfg = alembic_cfg()
    with e.begin() as conn:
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
