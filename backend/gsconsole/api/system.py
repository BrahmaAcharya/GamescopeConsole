"""Catalog, audit trail, health."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from .. import catalog, config, cv, models
from ..deps import get_db, require_session

router = APIRouter(tags=["system"])


@router.get("/api/health")
def health():
    return {"ok": True, "version": config.VERSION}


@router.get("/api/catalog")
def get_catalog(_=Depends(require_session)):
    return catalog.public()


@router.get("/api/audit")
def audit_log(limit: int = 200, before: int | None = None, action: str | None = None, _=Depends(require_session),
              s: Session = Depends(get_db)):
    q = s.query(models.AuditLog)
    if before:
        q = q.filter(models.AuditLog.id < before)
    if action:
        q = q.filter(models.AuditLog.action.like(f"{action}%"))
    rows = q.order_by(models.AuditLog.id.desc()).limit(min(limit, 1000)).all()
    games = {g.id: g.slug for g in s.query(models.Game.id, models.Game.slug)}
    return [{**models.as_dict(r), "game": games.get(r.game_id)} for r in rows]


@router.get("/api/about")
def about(_=Depends(require_session)):
    rerun = False
    try:
        rerun = bool(getattr(cv.mod("match_worker"), "RERUN_SUPPORTED", False))
    except Exception:              # noqa: BLE001
        pass
    return {"version": config.VERSION, "cv_repo": str(config.cv_repo() or ""), "cv_ok": cv.available(),
            "data_dir": str(config.data_dir()), "rerun_supported": rerun}
