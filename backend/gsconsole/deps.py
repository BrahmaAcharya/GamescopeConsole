"""Request plumbing: the signed-in session, the database, the environment, the audit trail."""
from __future__ import annotations

import json
import traceback

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from . import db, models
from .auth import COOKIE, STORE, ConsoleSession

SECRET_KEYS = ("password", "secret", "token", "key_json", "credentials", "private_key", "database_url", "url_secret")


def require_session(request: Request) -> ConsoleSession:
    s = STORE.get(request.cookies.get(COOKIE))
    if not s:
        raise HTTPException(401, "sign in to continue")
    return s


def optional_session(request: Request) -> ConsoleSession | None:
    return STORE.get(request.cookies.get(COOKIE))


def get_db():
    if db.engine() is None:
        raise HTTPException(503, "the database is not configured")
    yield from db.get_db()


def environment_for(s: Session, env_id: int | None) -> models.Environment:
    env = s.get(models.Environment, env_id) if env_id else s.query(models.Environment).order_by(models.Environment.id).first()
    if not env:
        raise HTTPException(409, "no AWS environment yet -- add one in Settings")
    return env


def scrub(details):
    """Never let a secret into the audit table."""
    if isinstance(details, dict):
        return {k: ("[redacted]" if any(x in k.lower() for x in SECRET_KEYS) else scrub(v)) for k, v in details.items()}
    if isinstance(details, list):
        return [scrub(v) for v in details]
    return details


def audit(s: Session, actor: ConsoleSession | str | None, action: str, *, entity: str | None = None,
          entity_id=None, game_id: int | None = None, details=None, outcome: str = "ok", error: str | None = None):
    who = actor.identity.arn if isinstance(actor, ConsoleSession) else actor
    try:
        json.dumps(details, default=str)
    except (TypeError, ValueError):
        details = {"repr": str(details)[:2000]}
    s.add(models.AuditLog(actor=who, action=action, entity=entity, entity_id=str(entity_id) if entity_id is not None else None,
                          game_id=game_id, details=scrub(details), outcome=outcome, error=error))


def fail_audit(action: str, actor, exc: Exception, **kw):
    """Record a failed action in its own transaction (the request's transaction rolls back)."""
    try:
        with db.session() as s:
            audit(s, actor, action, outcome="error", error="".join(traceback.format_exception_only(type(exc), exc))[:2000], **kw)
    except Exception:              # noqa: BLE001 -- auditing must never mask the real error
        pass


def game_by_slug(s: Session, slug: str) -> models.Game:
    g = s.query(models.Game).filter_by(slug=slug).one_or_none()
    if not g:
        raise HTTPException(404, f"no game {slug!r}")
    return g


SessionDep = Depends(require_session)
DbDep = Depends(get_db)
