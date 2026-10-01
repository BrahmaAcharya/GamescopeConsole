"""Review names: the queue, a card's crops, the marks."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import models
from ..deps import audit, environment_for, game_by_slug, get_db, require_session
from ..services import review

router = APIRouter(tags=["review"])


@router.get("/api/games/{slug}/review/queue")
def get_queue(slug: str, halves: str = "", _=Depends(require_session), s: Session = Depends(get_db)):
    g = game_by_slug(s, slug)
    env = environment_for(s, g.environment_id)
    phases = [h for h in halves.split(",") if h] or None
    try:
        cards = review.queue(g, env, phases)
    except FileNotFoundError as e:
        raise HTTPException(409, str(e)) from e
    slim = [{**{k: c.get(k) for k in ("id", "kind", "half", "team", "frames", "span", "cams", "possible", "title", "rank")},
             "n_pieces": len(c.get("sides", [])) + len(c.get("seams", [])) if c["kind"] == "conflict" else 1}
            for c in cards]
    st = review.status(s, g)
    return {"match": g.slug, "cards": slim, "status": st,
            "answered": sum(1 for c in slim if c["id"] in st), "conflicts": sum(1 for c in slim if c["kind"] == "conflict")}


@router.get("/api/games/{slug}/review/card")
def get_card(slug: str, id: str, n: int = 12, cs=Depends(require_session), s: Session = Depends(get_db)):
    g = game_by_slug(s, slug)
    env = environment_for(s, g.environment_id)
    try:
        return review.detail(g, env, cs.aws(env.region), id, n)
    except KeyError:
        raise HTTPException(404, f"no card {id}")
    except FileNotFoundError as e:
        raise HTTPException(409, str(e)) from e
    except Exception as e:         # noqa: BLE001 -- crops come from S3; show the reason on the card
        return {"id": id, "error": f"{type(e).__name__}: {e}", "pieces": []}


@router.get("/api/review/crop")
def crop(p: str, _=Depends(require_session)):
    root = review.crop_cache().resolve()
    f = (root / p).resolve()
    if root not in f.parents or not f.is_file() or f.suffix.lower() != ".jpg":
        raise HTTPException(404, "not found")
    return FileResponse(f, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


class MarkIn(BaseModel):
    id: str
    answers: list[dict]


@router.post("/api/games/{slug}/review/mark")
def mark(slug: str, body: MarkIn, cs=Depends(require_session), s: Session = Depends(get_db)):
    g = game_by_slug(s, slug)
    env = environment_for(s, g.environment_id)
    c = review.card(g, env, body.id)
    if c is None:
        raise HTTPException(404, f"no card {body.id}")
    d = review.detail(g, env, cs.aws(env.region), body.id)
    try:
        n = review.save(s, g, c, d, body.answers, cs.identity.arn)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    audit(s, cs, "review.mark", entity="review_card", entity_id=body.id, game_id=g.id,
          details={"answers": body.answers, "detections": n})
    s.flush()
    return {"status": review.status(s, g), "saved": n}


@router.get("/api/games/{slug}/review/labels")
def labels(slug: str, _=Depends(require_session), s: Session = Depends(get_db)):
    g = game_by_slug(s, slug)
    by = review.labels_by_window(s, g)
    return {"windows": {w: len(v) for w, v in by.items()}, "labels": by}

