"""Games: create, list, the overview of where each one stands, and its activity."""
from __future__ import annotations

import datetime as dt
import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import models
from ..deps import audit, environment_for, game_by_slug, get_db, require_session
from ..services import journey

router = APIRouter(prefix="/api/games", tags=["games"])
SLUG = re.compile(r"[a-z][a-z0-9]{1,11}")


class GameIn(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    slug: str
    played_on: dt.date | None = None
    venue: str | None = None
    home_team: str | None = None
    away_team: str | None = None
    environment_id: int | None = None
    notes: str | None = None


@router.get("")
def list_games(include_archived: bool = False, _=Depends(require_session), s: Session = Depends(get_db)):
    q = s.query(models.Game)
    if not include_archived:
        q = q.filter(models.Game.archived.is_(False))
    out = []
    for g in q.order_by(models.Game.played_on.desc().nullslast(), models.Game.id.desc()):
        ov = journey.overview(s, g)
        out.append({**journey.public_game(g), "overview": ov})
    return out


@router.get("/suggest-slug")
def suggest_slug(name: str, _=Depends(require_session), s: Session = Depends(get_db)):
    words = re.findall(r"[a-z]+|\d+", name.lower())
    base = (words[0][:3] if words else "g") + "".join(w for w in words[1:] if w.isdigit())[:4]
    base = re.sub(r"[^a-z0-9]", "", base) or "game"
    if not base[0].isalpha():
        base = "g" + base
    cand, i = base[:12], 2
    while s.query(models.Game).filter_by(slug=cand).first():
        cand = f"{base[:10]}{i}"
        i += 1
    return {"slug": cand}


@router.post("")
def create_game(body: GameIn, cs=Depends(require_session), s: Session = Depends(get_db)):
    if not SLUG.fullmatch(body.slug):
        raise HTTPException(400, "the short id is 2-12 lowercase letters and digits, starting with a letter (it names S3 keys)")
    if s.query(models.Game).filter_by(slug=body.slug).first():
        raise HTTPException(409, f"a game with the short id {body.slug} exists")
    env = environment_for(s, body.environment_id or cs.environment_id)
    g = models.Game(**body.model_dump(exclude={"environment_id"}), environment_id=env.id, created_by=cs.identity.arn,
                    stage="source")
    s.add(g)
    s.flush()
    audit(s, cs, "game.create", entity="game", entity_id=g.id, game_id=g.id, details=body.model_dump(mode="json"))
    return {**journey.public_game(g), "overview": journey.overview(s, g)}


@router.get("/{slug}")
def get_game(slug: str, _=Depends(require_session), s: Session = Depends(get_db)):
    g = game_by_slug(s, slug)
    env = s.get(models.Environment, g.environment_id) if g.environment_id else None
    src = s.query(models.Source).filter_by(game_id=g.id, active=True).order_by(models.Source.id.desc()).first()
    return {**journey.public_game(g), "overview": journey.overview(s, g),
            "environment": {"id": env.id, "name": env.name, "region": env.region, "bucket": env.bucket} if env else None,
            "source": models.as_dict(src) if src else None}


class GamePatch(BaseModel):
    name: str | None = None
    played_on: dt.date | None = None
    venue: str | None = None
    home_team: str | None = None
    away_team: str | None = None
    notes: str | None = None
    archived: bool | None = None


@router.patch("/{slug}")
def patch_game(slug: str, body: GamePatch, cs=Depends(require_session), s: Session = Depends(get_db)):
    g = game_by_slug(s, slug)
    d = body.model_dump(exclude_unset=True)
    for k, v in d.items():
        setattr(g, k, v)
    audit(s, cs, "game.update", entity="game", entity_id=g.id, game_id=g.id, details=body.model_dump(mode="json", exclude_unset=True))
    return journey.public_game(g)


@router.get("/{slug}/plan")
def get_plan(slug: str, _=Depends(require_session), s: Session = Depends(get_db)):
    g = game_by_slug(s, slug)
    return g.plan or {}


@router.get("/{slug}/activity")
def activity(slug: str, limit: int = 200, _=Depends(require_session), s: Session = Depends(get_db)):
    g = game_by_slug(s, slug)
    rows = (s.query(models.AuditLog).filter_by(game_id=g.id).order_by(models.AuditLog.id.desc()).limit(min(limit, 1000)))
    return [models.as_dict(r) for r in rows]
