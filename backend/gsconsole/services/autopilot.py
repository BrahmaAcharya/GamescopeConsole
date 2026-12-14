"""A PHONES MATCH BY ITSELF (capture-9, the user: "Once the trigger is received, the cloud console app automatically starts
processing ... even for the final upload back to the app team"): what the operator would click, clicked when it may be. It calls the
same routes as the pages, so a match started here and one started by hand are the same match.

  a session whose phones went quiet        -> confirmed, its game made, its files copied (capture.py does the copy)
  copied, and nothing is missing           -> the boxes started (POST phones/process)
  processed, and the gate let it go        -> each half uploaded to ITS fixture (POST delivery/upload), one after the other
  both halves with the app's receipts      -> processing.json "done": the phones may let their 4K go

What stops it is said where the operator and the phones read it. A held match is never sent by itself: the operator sends it from the
Ship tab, or lets it lie. Only where the environment's switch is on (Phones page), and never for a test upload. Boxes run the code the
last start by hand pushed: nobody looked at what lies on this machine's disk now.
"""
from __future__ import annotations

import datetime as dt
import logging
import time

from fastapi import HTTPException

from .. import models
from . import capture, fleet, phones

log = logging.getLogger("gsconsole.autopilot")
ACTOR = "autopilot"
DAYS = 14                             # an older match is left alone
AGAIN_S = 300                         # after a refusal (no boxes to be had, an error) the same thing is tried again only then
TRIES = 3                             # an upload that ended badly is sent again so often: its receipts keep what the app already has
HALVES = ("h1", "h2")
_after: dict[tuple, float] = {}


def tick(s, env, cs) -> list[str]:
    """one pass over the environment's matches; what it did, in words"""
    if not env.auto_phones or not env.capture_bucket:
        return []
    did, C = [], models.CaptureSession
    since = models.now() - dt.timedelta(days=DAYS)
    s3 = cs.aws(env.region).client("s3", region_name=env.region)
    for row in s.query(C).filter(C.environment_id == env.id, C.deleted_at.is_(None), C.test.is_(False)).order_by(C.id).all():
        last = row.ready_at or row.changed_at or row.seen_at
        if last is None or (last if last.tzinfo else last.replace(tzinfo=dt.timezone.utc)) < since or (row.processing or {}).get("state") == "done":
            continue
        if _after.get((row.id, "all"), 0) > time.time():
            continue
        try:
            done = step(s, env, cs, row, s3)
            if (row.error or "").startswith(ACTOR):
                row.error = None
            s.commit()
        except Exception as e:     # noqa: BLE001 -- one match never holds the others up
            s.rollback()
            why = e.detail if isinstance(e, HTTPException) else e
            _after[row.id, "all"] = time.time() + AGAIN_S
            log.warning("autopilot, %s: %s", row.session_id, why)
            done = None
            row.error = f"{ACTOR}: {why}"[:2000]
            s.commit()
        if done:
            did.append(done)
            log.info("autopilot: %s", done)
    return did


def say(row, env, s3, state: str, words: str) -> None:
    """the operator reads it on the Phones page, the phones in processing.json; written only when it changes"""
    if row.detail != words:
        row.detail = words[:300]
    capture.write_processing(s3, env, row, state, words[:300])


def step(s, env, cs, row, s3) -> str | None:
    """the one thing this match is waiting for, if it is ours to do"""
    from ..api import delivery, phones as page
    from ..api.edge import LaunchIn, _copied, _runs
    if row.game_id is None:
        if row.state == "probable":                              # quiet for half an hour with two complete phones or more
            g = capture.mark_ready(s, env, row, "confirmed", ACTOR)
            return f"{g.slug}: no phone sent anything for a while; its game is made"
        return None
    g = s.get(models.Game, row.game_id)
    if g is None or g.role != "phones" or not _copied(s, g):
        return None
    run = (_runs(s, g, phones.RUN_KIND) or [None])[-1]
    if run is None:
        doc = page.get_phones(g.slug, cs, s)
        if doc["missing"]:
            say(row, env, s3, "waiting", "Waiting for: " + "; ".join(doc["missing"]))
            return None
        boxes = max(1, min(int(env.max_boxes or 48), -(-doc["open_units"] // 2)))
        r = page.process(g.slug, LaunchIn(boxes=boxes, on_demand=min(2, boxes), slots=2, push_code=False), cs, s)
        row.detail = "Being analysed"
        return f"{g.slug}: started, {r['launched']['boxes']} boxes"
    if run.state == "failed":
        say(row, env, s3, "running", "Our analysis stopped; we are looking at it")
        return None
    res = (run.progress or {}).get("result")
    if run.state != "done" or not res:
        return None
    sent = sent_halves(s, env, cs, g)
    if all(sent.get(h) == "done" for h in HALVES):
        say(row, env, s3, "done", "In the app")
        return f"{g.slug}: both halves are in the app"
    if not res.get("ok"):
        say(row, env, s3, "running", "Held for a person to look at: " + "; ".join(res.get("held") or ["no reason given"]))
        return None
    if any(v == "uploading" for v in sent.values()):
        return None                                              # one upload box at a time
    fixtures = page.get_phones(g.slug, cs, s)["fixtures"]
    for h in HALVES:
        if sent.get(h) == "done":
            continue
        if not fixtures.get(h):
            say(row, env, s3, "running", "Analysed; waiting for the fixture of the " + ("first half" if h == "h1" else "second half"))
            continue
        tries = s.query(models.Delivery).filter_by(game_id=g.id, half=h).count()
        if tries >= TRIES:
            say(row, env, s3, "running", "Analysed, but the upload failed; we are looking at it")
            return None
        if fleet._running(env, cs.aws(env.region), fleet.BOX_NAMES["deliver"]):
            return None                                          # the last one is still shutting down
        delivery.upload(g.slug, delivery.UploadIn(half=h, fixture_id=str(fixtures[h]), push_code=False), cs, s)
        say(row, env, s3, "running", "Analysed; going into the app")
        return f"{g.slug}: {h} is being uploaded"
    return None


def sent_halves(s, env, cs, g) -> dict:
    """{half: "done" (the app's receipt for every file) | "uploading" | "failed"} of the newest upload of each half"""
    from .. import cv
    from ..api import delivery
    rows = s.query(models.Delivery).filter_by(game_id=g.id).order_by(models.Delivery.id).all()
    if not rows:
        return {}
    if any(d.state != "done" for d in rows):
        delivery.sync_receipts(s, g, delivery.hub_view(cv.hub_store(env, cs.aws(env.region)), g.slug))
        s.flush()
    out = {}
    for d in rows:
        run = s.get(models.Run, d.run_id) if d.run_id else None
        out[d.half] = "done" if d.state == "done" or out.get(d.half) == "done" else \
            "uploading" if run is not None and run.state in ("planned", "running") else "failed"
    return out
