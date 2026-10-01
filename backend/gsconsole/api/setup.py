"""First launch: the database, then the AWS environment, then sign-in."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import text

from .. import config, cv, db, models
from ..auth import COOKIE, STORE

router = APIRouter(prefix="/api/setup", tags=["setup"])


def _db_state() -> dict:
    s = config.database_setting()
    out = {"configured": bool(s.url), "source": s.source, "url": config.redact_db_url(s.url), "ok": False,
           "error": None, "revision": None, "migrated": False, "environments": 0}
    if not s.url:
        return out
    try:
        e = db.engine()
        with e.connect() as c:
            c.execute(text("SELECT 1"))
        out["ok"] = True
        out["revision"] = db.current_revision()
        out["migrated"] = out["revision"] == db.head_revision()
        if out["migrated"]:
            with db.session() as ss:
                out["environments"] = ss.query(models.Environment).count()
    except Exception as ex:            # noqa: BLE001 -- shown on the setup page
        out["error"] = (str(ex).splitlines() or [type(ex).__name__])[0][:300]
    return out


@router.get("")
def status(request: Request):
    d = _db_state()
    import os
    return {"version": config.VERSION, "database": d, "head": db.head_revision(),
            "signed_in": bool(STORE.get(request.cookies.get(COOKIE))),
            "cv_repo": str(config.cv_repo() or ""), "cv_ok": cv.available(),
            "dev_signin": os.environ.get("CONSOLE_DEV_SIGNIN") == "1"}


class DbIn(BaseModel):
    url: str


@router.post("/database")
def save_database(body: DbIn, request: Request):
    cur = config.database_setting()
    if cur.source == "env":
        raise HTTPException(409, "the connection string comes from CONSOLE_DATABASE_URL; change it there")
    if cur.url and _db_state()["ok"] and not STORE.get(request.cookies.get(COOKIE)):
        raise HTTPException(403, "a working database is already configured -- sign in to change it")
    url = body.url.strip()
    if not url:
        raise HTTPException(400, "enter a connection string")
    err = db.test_url(url)
    if err:
        raise HTTPException(400, f"could not connect: {err}")
    config.save_database_url(url)
    db.reset()
    head = db.migrate()
    with db.session() as s:
        s.add(models.AuditLog(actor=None, action="setup.database",
                              details={"url": config.redact_db_url(config.normalize_db_url(url)), "revision": head}))
    return {"ok": True, "revision": head}


@router.post("/migrate")
def migrate():
    if db.engine() is None:
        raise HTTPException(409, "the database is not configured")
    return {"ok": True, "revision": db.migrate()}
