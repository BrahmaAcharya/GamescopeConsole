"""The boxes that are up (one ingest + one delivery at a time) and "Shut it down" for a failed box on its hold."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..deps import audit, environment_for, fail_audit, game_by_slug, get_db, require_session
from ..services import boxes

router = APIRouter(tags=["boxes"])


@router.get("/api/games/{slug}/boxes")
def list_boxes(slug: str, cs=Depends(require_session), s: Session = Depends(get_db)):
    """Every ingest / delivery box up in the game's environment -- of any game: one blocks the next launch."""
    g = game_by_slug(s, slug)
    env = environment_for(s, g.environment_id)
    try:
        return {"boxes": boxes.view(s, cs.aws(env.region).client("ec2", region_name=env.region)),
                "hold_min": boxes.fleet.HOLD_MIN}
    except Exception as e:         # noqa: BLE001 -- the page keeps working without the list
        return {"boxes": [], "error": str(e)[:300], "hold_min": boxes.fleet.HOLD_MIN}


@router.post("/api/games/{slug}/boxes/{iid}/stop")
def stop_box(slug: str, iid: str, cs=Depends(require_session), s: Session = Depends(get_db)):
    g = game_by_slug(s, slug)
    env = environment_for(s, g.environment_id)
    try:
        r = boxes.stop(s, env, cs.aws(env.region), iid, cs.identity.arn)
    except boxes.StopRefused as e:
        fail_audit("box.stop", cs, e, entity="instance", entity_id=iid, game_id=g.id)
        raise HTTPException(409, str(e)) from e
    audit(s, cs, "box.stop", entity="instance", entity_id=iid, game_id=g.id, details=r)
    return r
