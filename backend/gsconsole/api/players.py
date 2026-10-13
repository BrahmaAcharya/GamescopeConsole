"""The Players panel (eve-10): every identified player of a run with their numbers from each part's newest data zip,
one player's page (heatmap, events, passes, path) and the downloads -- the per-player JSON as shipped in the zip
(players/<team>_<NN>.json), one player's parts as a zip, every part as a zip. Read-only over the hub."""
from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy.orm import Session

from ..deps import audit, environment_for, game_by_slug, get_db, require_session
from ..services import events as ev
from ..services import players as pl

router = APIRouter(tags=["players"])
TEAMS = ("blue", "yellow")
FILE_RE = re.compile(r"^(blue|yellow)_\d{2}\.json$")


def _ctx(s: Session, slug: str, cs):
    g = game_by_slug(s, slug)
    try:
        plans = ev.plans_or_404(s, g)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    env = environment_for(s, g.environment_id)
    return g, plans, ev.hub_for(env, cs)


def _attach(name: str, data: bytes, media: str) -> Response:
    return Response(data, media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}"',
                                                     "Cache-Control": "no-store"})


def _call(fn, *a):
    try:
        return fn(*a)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except (FileNotFoundError, pl.PlayersError) as e:
        raise HTTPException(409, str(e)) from e


@router.get("/api/games/{slug}/players")
def get_players(slug: str, cs=Depends(require_session), s: Session = Depends(get_db)):
    """Every identified player of the run, each part's numbers + the match sum, and where they came from."""
    g, plans, store = _ctx(s, slug, cs)
    return _call(pl.view, s, g, store, plans)


@router.get("/api/games/{slug}/players/{team}/{number}")
def get_player(slug: str, team: str, number: int, cs=Depends(require_session), s: Session = Depends(get_db)):
    if team not in TEAMS:
        raise HTTPException(404, "no such team")
    g, plans, store = _ctx(s, slug, cs)
    return _call(pl.detail, s, g, store, plans, team, number)


@router.get("/api/games/{slug}/players-download/all.zip")
def download_all(slug: str, cs=Depends(require_session), s: Session = Depends(get_db)):
    g, plans, store = _ctx(s, slug, cs)
    name, data = _call(pl.all_zip, s, g, store, plans)
    audit(s, cs, "players.download", entity="game", entity_id=g.id, game_id=g.id, details={"what": "all"})
    return _attach(name, data, "application/zip")


@router.get("/api/games/{slug}/players-download/dossier.pdf")
def download_dossier(slug: str, inline: bool = False, cs=Depends(require_session), s: Session = Depends(get_db)):
    """The player dossier: one A4 PDF of every identified player (services/dossier.py); inline=1 opens it in the
    browser's own viewer instead of saving it."""
    from ..services import dossier
    g, plans, store = _ctx(s, slug, cs)
    name, data = _call(dossier.build, s, g, store, plans)
    audit(s, cs, "players.download", entity="game", entity_id=g.id, game_id=g.id, details={"what": "dossier"})
    if inline:
        return Response(data, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{name}"',
                                                                     "Cache-Control": "no-store"})
    return _attach(name, data, "application/pdf")


@router.get("/api/games/{slug}/players-download/{team}/{number}.zip")
def download_player(slug: str, team: str, number: int, cs=Depends(require_session), s: Session = Depends(get_db)):
    if team not in TEAMS:
        raise HTTPException(404, "no such team")
    g, plans, store = _ctx(s, slug, cs)
    name, data = _call(pl.player_zip, s, g, store, plans, team, number)
    audit(s, cs, "players.download", entity="game", entity_id=g.id, game_id=g.id,
          details={"what": f"{team} #{number}"})
    return _attach(name, data, "application/zip")


@router.get("/api/games/{slug}/players-download/file/{phase}/{fname}")
def download_file(slug: str, phase: str, fname: str, cs=Depends(require_session), s: Session = Depends(get_db)):
    if not FILE_RE.match(fname) or not re.fullmatch(r"h\d+", phase):
        raise HTTPException(404, "no such file")
    g, plans, store = _ctx(s, slug, cs)
    name, data = _call(pl.file_bytes, s, g, store, plans, phase, fname)
    audit(s, cs, "players.download", entity="game", entity_id=g.id, game_id=g.id,
          details={"what": f"{phase}/{fname}"})
    return _attach(name, data, "application/json")
