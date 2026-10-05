"""Marks, in one camera's chapter time, exactly as the console utility asks.

- A full run (and a game made before runs existed): the four whistles -- kick-off, half time, second-half kick-off,
  full time. An older game also keeps each other camera's first kick-off here (the calibration clip's coarse clock).
- A game: one sharp moment on EVERY camera (the first kick-off is the natural one) -- the coarse clock the
  calibration clip is cut on.
- A sample or a clip: stretches -- a start and an end each (a sample: early + late; a clip: one).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import models
from ..deps import audit, game_by_slug, get_db, require_session
from ..services import journey, matchcfg, runs

router = APIRouter(tags=["marks"])

LABELS = {"ko1": "Kick-off", "ht": "Half time", "ko2": "Second-half kick-off", "ft": "Full time"}


def _source(s: Session, g: models.Game) -> tuple[models.Source | None, dict]:
    src = runs.source_of(s, g)
    durations = {}
    if src:
        for f in s.query(models.SourceFile).filter_by(source_id=src.id):
            if f.duration_s:
                durations[f"{f.camera}/{f.name}"] = f.duration_s
    return src, durations


def _point(m: models.PhaseMark) -> dict:
    return {"chapter": m.chapter, "time": matchcfg.fmt_time(m.time_s), "seconds": m.time_s,
            "by": m.created_by, "at": m.created_at.isoformat()}


def _view(s: Session, g: models.Game) -> dict:
    marks = journey.active_marks(s, g)
    src, durations = _source(s, g)
    h = runs.home(s, g)
    moments = journey.active_marks(s, h) if h is not g else marks
    out = {"role": g.role, "labels": LABELS, "durations": durations,
           "cams": {c: v.get("chapters", []) for c, v in ((src.cams if src else None) or {}).items()},
           "kickoffs": {m.camera: _point(m) for m in moments if m.mark == "ko1"}}
    if g.role in ("sample", "clip"):
        cam = next((m.camera for m in marks if m.mark in matchcfg.RANGE_MARKS), None)
        by = {m.mark: m for m in marks if m.camera == cam and m.mark in matchcfg.RANGE_MARKS}
        out.update(camera=cam, stretches=[{"start": _point(by[a]), "end": _point(by[b])}
                                          for a, b in matchcfg.RANGES.values() if a in by and b in by],
                   need=1, most=2 if g.role == "sample" else 1)
        out["complete"] = len(out["stretches"]) >= 1
        return out
    cam = journey.marks_complete(marks)
    main_cam = cam or (next((m.camera for m in marks if m.mark in ("ht", "ko2", "ft")), None)) \
        or (marks[0].camera if marks else None)
    out.update(camera=main_cam, complete=bool(cam),
               marks={m.mark: _point(m) for m in marks if m.camera == main_cam and m.mark in LABELS})
    if runs.is_game(g):
        out["complete"] = bool(out["cams"]) and set(out["cams"]) <= set(out["kickoffs"])
    return out


@router.get("/api/games/{slug}/marks")
def get_marks(slug: str, _=Depends(require_session), s: Session = Depends(get_db)):
    return _view(s, game_by_slug(s, slug))


class MarkIn(BaseModel):
    chapter: str
    time: str


class MarksIn(BaseModel):
    camera: str
    marks: dict[str, MarkIn]                      # ko1 / ht / ko2 / ft
    kickoffs: dict[str, MarkIn] = {}              # other cameras' first kick-off (games made before runs)


def _supersede(s: Session, g: models.Game, kinds) -> None:
    for m in s.query(models.PhaseMark).filter(models.PhaseMark.game_id == g.id, models.PhaseMark.superseded.is_(False),
                                              models.PhaseMark.mark.in_(kinds)):
        m.superseded = True


@router.put("/api/games/{slug}/marks")
def put_marks(slug: str, body: MarksIn, cs=Depends(require_session), s: Session = Depends(get_db)):
    g = game_by_slug(s, slug)
    if runs.is_game(g) or g.role in ("sample", "clip"):
        raise HTTPException(409, "this takes " + ("one moment per camera" if runs.is_game(g) else "stretches") +
                                 ", not the four whistles")
    src, _ = _source(s, g)
    if not src:
        raise HTTPException(409, "connect a footage source first")
    try:
        parsed = {k: (v.chapter, matchcfg.parse_time(v.time)) for k, v in body.marks.items() if k in LABELS}
        kos = {} if runs.is_run(g) else \
            {c: (v.chapter, matchcfg.parse_time(v.time)) for c, v in body.kickoffs.items() if c != body.camera}
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    durs = {(f.camera, f.name): f.duration_s for f in s.query(models.SourceFile).filter_by(source_id=src.id) if f.duration_s}
    probs = matchcfg.validate_marks(src.cams or {}, body.camera, parsed, durs)
    for c, (ch, sec) in kos.items():
        if ch not in ((src.cams or {}).get(c) or {}).get("chapters", []):
            probs.append(f"{c}'s kick-off: {ch} is not one of its chapters")
    if probs:
        raise HTTPException(400, "; ".join(probs))
    _supersede(s, g, tuple(LABELS) if runs.is_run(g) else tuple(LABELS) + matchcfg.RANGE_MARKS)
    for k, (ch, sec) in parsed.items():
        s.add(models.PhaseMark(game_id=g.id, mark=k, camera=body.camera, chapter=ch, time_s=sec, created_by=cs.identity.arn))
    for c, (ch, sec) in kos.items():
        s.add(models.PhaseMark(game_id=g.id, mark="ko1", camera=c, chapter=ch, time_s=sec, created_by=cs.identity.arn))
    if g.stage in ("source", "marks"):
        g.stage = "copy" if not runs.is_run(g) else "plan"
    s.flush()
    audit(s, cs, "marks.set", entity="game", entity_id=g.id, game_id=g.id,
          details={"camera": body.camera, "marks": {k: [ch, matchcfg.fmt_time(sec)] for k, (ch, sec) in parsed.items()},
                   "kickoffs": {c: [ch, matchcfg.fmt_time(sec)] for c, (ch, sec) in kos.items()}})
    return _view(s, g)


class MomentsIn(BaseModel):
    moments: dict[str, MarkIn]                    # camera -> the same sharp moment (e.g. the first kick-off)


@router.put("/api/games/{slug}/moments")
def put_moments(slug: str, body: MomentsIn, cs=Depends(require_session), s: Session = Depends(get_db)):
    """A game's coarse clock: one shared sharp moment on every camera (the calibration clip is cut on it)."""
    g = runs.home(s, game_by_slug(s, slug))
    src, durs = _source(s, g)
    if not src:
        raise HTTPException(409, "connect a footage source first")
    try:
        parsed = {c: (v.chapter, matchcfg.parse_time(v.time)) for c, v in body.moments.items()}
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    cams = src.cams or {}
    probs = [f"{c} is not a camera of this game" for c in parsed if c not in cams]
    probs += [f"{c}: {ch} is not one of its chapters" for c, (ch, _) in parsed.items()
              if c in cams and ch not in (cams[c] or {}).get("chapters", [])]
    probs += [f"{c}: {matchcfg.fmt_time(sec)} is past the end of {ch}" for c, (ch, sec) in parsed.items()
              if durs.get(f"{c}/{ch}") and sec > durs[f"{c}/{ch}"] + 0.5]
    missing = [c for c in cams if c not in parsed]
    if missing:
        probs.append("mark the moment on every camera: missing " + ", ".join(missing))
    if probs:
        raise HTTPException(400, "; ".join(probs))
    _supersede(s, g, ("ko1",))
    for c, (ch, sec) in parsed.items():
        s.add(models.PhaseMark(game_id=g.id, mark="ko1", camera=c, chapter=ch, time_s=sec, created_by=cs.identity.arn))
    s.flush()
    audit(s, cs, "marks.moments", entity="game", entity_id=g.id, game_id=g.id,
          details={c: [ch, matchcfg.fmt_time(sec)] for c, (ch, sec) in parsed.items()})
    return _view(s, g)


class StretchIn(BaseModel):
    start: MarkIn
    end: MarkIn


class StretchesIn(BaseModel):
    camera: str
    stretches: list[StretchIn]


@router.put("/api/games/{slug}/stretches")
def put_stretches(slug: str, body: StretchesIn, cs=Depends(require_session), s: Session = Depends(get_db)):
    """A sample's early + late stretches, or a clip's one stretch."""
    g = game_by_slug(s, slug)
    if g.role not in ("sample", "clip"):
        raise HTTPException(409, "stretches belong to a sample or a clip run")
    most = 2 if g.role == "sample" else 1
    if not 1 <= len(body.stretches) <= most:
        raise HTTPException(400, f"a {g.role} takes {'one or two stretches' if most == 2 else 'one stretch'}")
    src, durs = _source(s, g)
    if not src:
        raise HTTPException(409, "connect a footage source first")
    try:
        parsed = {}
        for (a, b), st in zip(matchcfg.RANGES.values(), body.stretches):
            parsed[a] = (st.start.chapter, matchcfg.parse_time(st.start.time))
            parsed[b] = (st.end.chapter, matchcfg.parse_time(st.end.time))
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    probs = matchcfg.validate_ranges(src.cams or {}, body.camera, parsed, 1,
                                     {(f.camera, f.name): f.duration_s for f in s.query(models.SourceFile)
                                      .filter_by(source_id=src.id) if f.duration_s})
    if probs:
        raise HTTPException(400, "; ".join(probs))
    _supersede(s, g, matchcfg.RANGE_MARKS)
    for k, (ch, sec) in parsed.items():
        s.add(models.PhaseMark(game_id=g.id, mark=k, camera=body.camera, chapter=ch, time_s=sec, created_by=cs.identity.arn))
    if g.stage in ("source", "marks"):
        g.stage = "plan"
    s.flush()
    audit(s, cs, "marks.stretches", entity="game", entity_id=g.id, game_id=g.id,
          details={"camera": body.camera, "stretches": {k: [ch, matchcfg.fmt_time(sec)] for k, (ch, sec) in parsed.items()}})
    return _view(s, g)
