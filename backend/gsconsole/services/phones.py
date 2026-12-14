"""A MATCH FILMED BY 2 TO 4 PHONES, ALL OF IT FROM ONE CLICK (capture-8; the design: docs/THREAD.md capture-7). The boxes run
CV-TwoCamera's worker in mode "match" (cloud/edge_worker.py there says what each unit does): every phone's pieces, then the phones
joined, the ball, the videos, the app's files and the gate. Here: the file that asks for it, the units read back, the result.

  <m>/edge/match.json    written here at Process: the sheet, the shirts, and per phone its recording's keys
  <m>/edge/extras.json   what the app did not send, given by the operator (Process page): {"teamSheet", "home", "away", "fixtures",
                         "points": {"camera_01": {pitch_points.json's content}}} -- a key here wins over session.json's
  <m>/edge/result.json   {"ok", "held": [why not], "look_at", "files", "steps"} from the last unit; <m>/deliver/* what the app gets
"""
from __future__ import annotations

import importlib.util
import json

from .. import config
from . import edge

RUN_KIND = "phones_proc"
POINTS = "pitch_points.json"
NEED = {"coords": "coords.jsonl", "proxy": "proxy.mp4", "calib": "calib_4k.mp4", "meta": "meta.json"}
SECOND_PART_S = 10 * 60              # a phone that recorded another part this long is not handled yet


def _join_session():
    """CV-TwoCamera's join/session.py (plain Python): one reading of the app's team sheet, there and here"""
    repo = config.twocam_repo()
    if repo is None:
        raise RuntimeError("no CV-TwoCamera checkout (CONSOLE_TWOCAM_REPO, or the /twocam mount)")
    spec = importlib.util.spec_from_file_location("twocam_join_session", repo / "join" / "session.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def extras_key(m: str) -> str:
    return f"{m}/edge/extras.json"


def match_doc(m: str, doc: dict, cameras: list[dict], extras: dict, rules: dict) -> tuple[dict, list[str], dict]:
    """(match.json, what is still missing in words, the points files to write {key: content}). `cameras`: capture.cameras_of"""
    doc = {**(doc or {}), **{k: v for k, v in (extras or {}).items() if k in ("teamSheet", "home", "away", "fixtures", "kickoff") and v}}
    sheet, about, bad = _join_session().teams(doc)
    phones, write = {}, {}
    for c in cameras:
        cam = c["camera"]
        recs = sorted((r for r in c["recordings"] if r["usable"]), key=lambda r: -(r["duration_s"] or 0))
        if not recs:
            bad.append(f"{cam}: no complete recording")
            continue
        if len(recs) > 1 and (recs[1]["duration_s"] or 0) > SECOND_PART_S:
            bad.append(f"{cam}: it recorded in {len(recs)} parts; only one recording per phone can be joined today")
            continue
        r = recs[0]
        names = [f["name"] for f in r["files"]]
        at = lambda n: f"source/{cam}/{r['run']}/{n}"                                               # noqa: B023, E731
        mosaic, _ = edge.record_of(names)
        lacks = [n for n in NEED.values() if n not in names]
        if lacks or not mosaic:
            bad.append(f"{cam}: the recording lacks " + ", ".join(lacks or ["its mosaic"]))
            continue
        P = {"mosaic": at(mosaic), **{k: at(n) for k, n in NEED.items()}}
        if POINTS in names:
            P["points"] = at(POINTS)
        elif given := ((extras or {}).get("points") or {}).get(cam):
            P["points"] = f"edge/points/{cam}.json"
            write[f"{m}/{P['points']}"] = given
        else:
            bad.append(f"{cam}: no pitch points")
            continue
        phones[cam] = P
    if len(cameras) < 2:
        bad.append("a match needs two phones at least")
    return dict(title=about["title"], sheet=sheet, colours=about["colours"], shirts=about["shirts"], fixtures=about["fixtures"],
                rules=rules, phones=phones), bad, write


def units(store, m: str) -> list[dict]:
    """the worker's units (its match_units()), each with the hub folder it writes in: {"uid" (camera/uid), "kind", "half", "key"}"""
    M = edge._json(store, f"{m}/edge/match.json")
    out = []
    for cam in sorted((M or {}).get("phones") or {}):
        us = [{"uid": "prep", "kind": "prep"}, {"uid": "look", "kind": "look"}, *edge.units_of(edge._json(store, f"{m}/{cam}/edge/plan.json"), "process")]
        out += [{**u, "uid": f"{cam}/{u['uid']}", "key": f"{m}/{cam}/units/{u['uid']}"} for u in us]
    return out + [{"uid": "match", "kind": "match", "key": f"{m}/units/match"}]


def open_units(rows: list[dict], phones: int, minutes: float) -> int:
    """units a new box could take now or soon. Before a phone's plan is there its pieces are counted from the playing time."""
    chunks = [u for u in rows if u["kind"] == "edge"]
    planned = {u["uid"].split("/")[0] for u in chunks}
    n = sum(1 for u in rows if u["kind"] in ("prep", "look", "kit", "edge") and u["state"] not in ("done", "running"))
    return n + int((phones - len(planned)) * max(1, round(min(minutes, 100) / 5)))


def result(store, m: str) -> dict | None:
    return edge._json(store, f"{m}/edge/result.json")


def links(store, m: str, res: dict | None) -> list[dict]:
    return [{"name": k.rsplit("/", 1)[-1], "bytes": n, "url": store.s3.generate_presigned_url(
        "get_object", Params={"Bucket": store.bucket, "Key": store._k(f"{m}/{k}")}, ExpiresIn=edge.PRESIGN_S)}
        for k, n in sorted(((res or {}).get("files") or {}).items())]
