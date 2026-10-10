"""The boxes that are up (ingest / delivery), the run each belongs to, and the console's "Shut it down".

One ingest box and one delivery box at a time (they share the match's log and config keys), so a box still up blocks
the next launch -- most often a FAILED box on its 45-minute hold (fleet.after_bash). This module says which box,
whose run, and until when; and ends a held box early through the stop note (fleet.stop_key): the operator's role never
terminates an instance, the box powers itself off.
"""
from __future__ import annotations

import datetime as dt
import json

from sqlalchemy.orm import Session

from .. import models
from . import fleet

ACTIVE = ("planned", "running")


def _tags(inst: dict) -> dict:
    return {t["Key"]: t["Value"] for t in inst.get("Tags") or []}


def _iso(v) -> str | None:
    if v is None:
        return None
    if isinstance(v, dt.datetime):
        if v.tzinfo is None:
            v = v.replace(tzinfo=dt.timezone.utc)
        return v.isoformat()
    return str(v)


def live(ec2, kinds=("ingest", "deliver"), ids: list[str] | None = None) -> list[dict]:
    """The console's box kinds that are pending / running (or the given ids in any live state)."""
    names = [fleet.BOX_NAMES[k] for k in kinds]
    filters = [{"Name": "instance-state-name", "Values": ["pending", "running", "shutting-down", "stopping"]}]
    kw = {"InstanceIds": ids} if ids else {"Filters": [{"Name": "tag:Name", "Values": names}] + filters}
    if ids:
        kw["Filters"] = filters
    r = ec2.describe_instances(**kw)
    kind_of = {v: k for k, v in fleet.BOX_NAMES.items()}
    out = []
    for res in r.get("Reservations", []):
        for i in res.get("Instances", []):
            tg = _tags(i)
            out.append({"id": i["InstanceId"], "kind": kind_of.get(tg.get("Name"), "other"), "name": tg.get("Name"),
                        "state": i["State"]["Name"], "launched": _iso(i.get("LaunchTime")),
                        "match": tg.get(fleet.MATCH_TAG), "stoppable": tg.get(fleet.STOP_TAG) == "1"})
    return sorted(out, key=lambda b: b["launched"] or "")


def _run_view(s: Session, run: models.Run | None) -> dict | None:
    if run is None:
        return None
    g = s.get(models.Game, run.game_id)
    p = run.params or {}
    failed = run.state in ("failed", "cancelled")
    hold = None
    if failed and run.ended_at is not None:
        end = run.ended_at if run.ended_at.tzinfo else run.ended_at.replace(tzinfo=dt.timezone.utc)
        hold = (end + dt.timedelta(minutes=fleet.HOLD_MIN)).isoformat()
    return {"id": run.id, "label": run.label, "kind": run.kind, "state": run.state, "match": run.match,
            "game": g.slug if g else None, "game_name": g.name if g else None, "error": run.error,
            "ended_at": _iso(run.ended_at), "hold_until": hold, "stop_requested": p.get("stop_requested")}


def view(s: Session, ec2, kinds=("ingest", "deliver")) -> list[dict]:
    """Every live box of these kinds with the run that launched it (None = not started by the console)."""
    out = []
    for b in live(ec2, kinds):
        run = (s.query(models.Run).filter_by(instance_id=b["id"]).order_by(models.Run.id.desc()).first())
        out.append({**b, "run": _run_view(s, run)})
    return out


def _hm(iso: str | None) -> str:
    if not iso:
        return "?"
    return dt.datetime.fromisoformat(iso).astimezone(dt.timezone.utc).strftime("%H:%M UTC")


def describe(b: dict) -> str:
    """One box in words, for a refusal."""
    r = b.get("run")
    if r is None:
        return (f"box {b['id']} is up and no run of the app owns it -- end it from a terminal: "
                f"aws ec2 terminate-instances --instance-ids {b['id']}")
    what = f"{r['label']} #{r['id']} ({r['game']})"
    if r["state"] in ACTIVE:
        return f"box {b['id']} is working on {what} -- launch again once it has ended"
    if r.get("stop_requested"):
        return f"box {b['id']} ({what}) is shutting down: try again in a minute"
    where = "the Ship page" if b["kind"] == "deliver" else "the Copy or Calibration page"
    held = f"failed at {_hm(r['ended_at'])}, held for a look until about {_hm(r['hold_until'])}"
    if b.get("stoppable"):
        return f"box {b['id']} ({what}) {held} -- shut it down on {where}"
    return (f"box {b['id']} ({what}) {held} -- it was launched before the app could shut boxes down: end it from a "
            f"terminal: aws ec2 terminate-instances --instance-ids {b['id']}")


def explain(s: Session, ec2, e: Exception) -> str:
    """A launch refusal in words: a BoxBusy names the box, its run and what to do; anything else as it came."""
    if not isinstance(e, fleet.BoxBusy):
        return str(e)
    try:
        boxes = [{**b, "run": _run_view(s, s.query(models.Run).filter_by(instance_id=b["id"])
                                         .order_by(models.Run.id.desc()).first())}
                 for b in live(ec2, ids=e.ids)]
    except Exception:              # noqa: BLE001 -- the plain refusal still says what blocks
        return str(e)
    if not boxes:
        return f"{e} -- it seems to have ended just now: try again"
    one = "one delivery box at a time" if e.kind == "deliver" else "one ingest box at a time (copy, calibration clip, cut)"
    return f"{one}: " + "; ".join(describe(b) for b in boxes)


class StopRefused(ValueError):
    pass


def stop(s: Session, env, sess, iid: str, by: str) -> dict:
    """The console's "Shut it down": a stop note the held box is polling for. Only a console-launched box of an
    ingest / delivery kind, and never one still working (the note acts only during the failure hold)."""
    ec2 = sess.client("ec2", region_name=env.region)
    try:
        found = live(ec2, ids=[iid]) if iid.startswith("i-") else []
    except Exception:              # noqa: BLE001 -- an unknown / malformed id
        found = []
    if not found or found[0]["kind"] not in fleet.BOX_NAMES:
        raise StopRefused(f"{iid} is not an ingest or delivery box that is up")
    b = found[0]
    if not b["stoppable"] or not b["match"]:
        raise StopRefused(f"{iid} was launched before the app could shut boxes down: end it from a terminal: "
                          f"aws ec2 terminate-instances --instance-ids {iid}")
    run = s.query(models.Run).filter_by(instance_id=iid).order_by(models.Run.id.desc()).first()
    if run is not None and run.state in ACTIVE:
        raise StopRefused(f"{iid} is still working on {run.label} #{run.id}: it ends itself when it is done")
    key = fleet.stop_key(env, b["match"], iid)
    at = models.now()
    sess.client("s3", region_name=env.region).put_object(
        Bucket=env.bucket, Key=key, Body=json.dumps({"by": by, "at": at.isoformat(), "run": run.id if run else None}).encode())
    if run is not None:
        run.params = {**(run.params or {}), "stop_requested": at.isoformat(), "stop_by": by}
    return {"instance_id": iid, "note": key, "run": run.id if run else None, "at": at.isoformat()}
