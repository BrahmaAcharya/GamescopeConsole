"""Phase marks: kick-off, half time, second-half kick-off, full time -- in one camera's chapter time, exactly as the
console utility asks. Plus each other camera's first kick-off, which gives the coarse clock for the calibration sample."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import models
from ..deps import audit, game_by_slug, get_db, require_session
from ..services import journey, matchcfg

router = APIRouter(tags=["marks"])

LABELS = {"ko1": "Kick-off", "ht": "Half time", "ko2": "Second-half kick-off", "ft": "Full time"}


def _view(s: Session, g: models.Game) -> dict:
    marks = journey.active_marks(s, g)
    cam = journey.marks_complete(marks)
    src = s.query(models.Source).filter_by(game_id=g.id, active=True).order_by(models.Source.id.desc()).first()
    durations = {}
    if src:
        for f in s.query(models.SourceFile).filter_by(source_id=src.id):
            if f.duration_s:
                durations[f"{f.camera}/{f.name}"] = f.duration_s
    main_cam = cam or (marks[0].camera if marks else None)
    return {"camera": main_cam, "complete": bool(cam), "labels": LABELS,
            "marks": {m.mark: {"chapter": m.chapter, "time": matchcfg.fmt_time(m.time_s), "seconds": m.time_s,
                               "by": m.created_by, "at": m.created_at.isoformat()}
                      for m in marks if m.camera == main_cam},
            "kickoffs": {m.camera: {"chapter": m.chapter, "time": matchcfg.fmt_time(m.time_s), "seconds": m.time_s}
                         for m in marks if m.mark == "ko1"},
            "cams": {c: v.get("chapters", []) for c, v in ((src.cams if src else None) or {}).items()},
            "durations": durations}


@router.get("/api/games/{slug}/marks")
def get_marks(slug: str, _=Depends(require_session), s: Session = Depends(get_db)):
    return _view(s, game_by_slug(s, slug))


class MarkIn(BaseModel):
    chapter: str
    time: str


class MarksIn(BaseModel):
    camera: str
    marks: dict[str, MarkIn]                      # ko1 / ht / ko2 / ft
    kickoffs: dict[str, MarkIn] = {}              # other cameras' first kick-off


@router.put("/api/games/{slug}/marks")
def put_marks(slug: str, body: MarksIn, cs=Depends(require_session), s: Session = Depends(get_db)):
    g = game_by_slug(s, slug)
    src = s.query(models.Source).filter_by(game_id=g.id, active=True).order_by(models.Source.id.desc()).first()
    if not src:
        raise HTTPException(409, "connect a footage source first")
    try:
        parsed = {k: (v.chapter, matchcfg.parse_time(v.time)) for k, v in body.marks.items() if k in LABELS}
        kos = {c: (v.chapter, matchcfg.parse_time(v.time)) for c, v in body.kickoffs.items() if c != body.camera}
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    durs = {(f.camera, f.name): f.duration_s for f in s.query(models.SourceFile).filter_by(source_id=src.id) if f.duration_s}
    probs = matchcfg.validate_marks(src.cams or {}, body.camera, parsed, durs)
    for c, (ch, sec) in kos.items():
        if ch not in ((src.cams or {}).get(c) or {}).get("chapters", []):
            probs.append(f"{c}'s kick-off: {ch} is not one of its chapters")
    if probs:
        raise HTTPException(400, "; ".join(probs))
    for m in s.query(models.PhaseMark).filter_by(game_id=g.id, superseded=False):
        m.superseded = True
    for k, (ch, sec) in parsed.items():
        s.add(models.PhaseMark(game_id=g.id, mark=k, camera=body.camera, chapter=ch, time_s=sec, created_by=cs.identity.arn))
    for c, (ch, sec) in kos.items():
        s.add(models.PhaseMark(game_id=g.id, mark="ko1", camera=c, chapter=ch, time_s=sec, created_by=cs.identity.arn))
    if g.stage in ("source", "marks"):
        g.stage = "copy"
    s.flush()
    audit(s, cs, "marks.set", entity="game", entity_id=g.id, game_id=g.id,
          details={"camera": body.camera, "marks": {k: [ch, matchcfg.fmt_time(sec)] for k, (ch, sec) in parsed.items()},
                   "kickoffs": {c: [ch, matchcfg.fmt_time(sec)] for c, (ch, sec) in kos.items()}})
    return _view(s, g)
