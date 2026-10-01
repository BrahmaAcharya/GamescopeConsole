"""Review names: the HITL queue (pipeline/hitl_queue.py) with the marks in the database.

The queue is built from the pulled windows (the environment's pulls folder: <pulls>/<match>/<window>/match/out/...),
the crops come from the hub through fetch_crops (cached on the data volume). A mark is one row per detection of a
piece -- the same fields hitl_queue.record_mark writes -- so `hitl_labels_for` turns them into each window's
hitl_labels.json for the re-chain.
"""
from __future__ import annotations

import threading
from pathlib import Path

from sqlalchemy.orm import Session

from .. import config, cv, models

_CACHE: dict = {}
_LOCK = threading.Lock()


def crop_cache() -> Path:
    p = config.data_dir() / "crops"
    p.mkdir(parents=True, exist_ok=True)
    return p


def windows_root(env) -> Path:
    if not env.pulls_root:
        raise FileNotFoundError("set the pulled-windows folder on the environment (Settings) -- the review reads the "
                                "lean pulls of every window")
    p = Path(env.pulls_root)
    if not p.is_dir():
        raise FileNotFoundError(f"the pulled-windows folder {p} does not exist inside the console")
    return p


def queue(game: models.Game, env, phases=None) -> list:
    fcr = cv.mod("fetch_crops")
    hq = cv.mod("hitl_queue")
    root = windows_root(env)
    key = (game.slug, str(root), tuple(phases or ()))
    with _LOCK:
        if key in _CACHE:
            return _CACHE[key]["cards"]
    plans = fcr.load_plans(root, game.slug)
    cards = hq.build_queue(plans, root, phases, log=lambda *_: None)
    with _LOCK:
        _CACHE[key] = {"cards": cards, "by_id": {c["id"]: c for c in cards}, "details": {}}
    return cards


def card(game: models.Game, env, cid: str) -> dict | None:
    queue(game, env)
    root = windows_root(env)
    with _LOCK:
        for k, v in _CACHE.items():
            if k[0] == game.slug and cid in v["by_id"]:
                return v["by_id"][cid]
    _ = root
    return None


def detail(game: models.Game, env, sess, cid: str, n: int = 12) -> dict:
    hq = cv.mod("hitl_queue")
    root = windows_root(env)
    c = card(game, env, cid)
    if c is None:
        raise KeyError(cid)
    ck = (game.slug, cid, n)
    with _LOCK:
        hit = _CACHE.get(("detail",) + ck)
    if hit:
        return hit
    store = cv.hub_store(env, sess)
    pieces = [hq.piece_detail(store, p, root, crop_cache(), n, log=lambda *_: None) for p in hq.card_pieces(c, root)]
    d = {"id": cid, "card": {k: c.get(k) for k in ("id", "kind", "half", "team", "frames", "span", "cams", "possible", "title", "rank")},
         "pieces": pieces}
    with _LOCK:
        _CACHE[("detail",) + ck] = d
    return d


def status(s: Session, game: models.Game) -> dict:
    out: dict = {}
    for m in s.query(models.ReviewMark).filter_by(game_id=game.id, superseded=False):
        out.setdefault(m.card, {})[m.piece] = {"verdict": m.verdict, "number": m.number or "", "team": m.team or "",
                                              "by": m.created_by, "at": m.created_at.isoformat(),
                                              "applied": m.applied_run_id}
    return out


def save(s: Session, game: models.Game, card: dict, d: dict, answers: list, actor: str) -> int:
    """Validate every answer, then replace each piece's marks (old ones kept as superseded)."""
    verdicts = ("number", "unreadable", "official", "skip")
    for a in answers:
        k = int(a.get("piece", -1))
        if not 0 <= k < len(d["pieces"]):
            raise ValueError(f"no piece {k} on card {card['id']}")
        v, num = str(a.get("verdict", "")), str(a.get("number", "")).strip()
        if v not in verdicts or (v == "number" and not num.isdigit()):
            raise ValueError(f"piece {k + 1}: '{num or v}' is not a number, can't read, official or skip")
    n = 0
    for a in answers:
        k = int(a["piece"])
        p = d["pieces"][k]
        for old in s.query(models.ReviewMark).filter_by(game_id=game.id, card=card["id"], piece=str(k), superseded=False):
            old.superseded = True
        for det in p.get("detections", []):
            s.add(models.ReviewMark(
                game_id=game.id, match=det.get("match") or game.slug, card=card["id"], piece=str(k), kind=p.get("kind"),
                verdict=str(a["verdict"]), team=str(a.get("team") or "") or None,
                number=str(a.get("number") or "").strip() if a["verdict"] == "number" else None,
                window=det.get("window"), camera=det.get("cam"), track_id=det.get("track_id"),
                native_frame=det.get("native_frame"), half_frame=det.get("half_frame"), master_frame=det.get("frame"),
                detection=det, created_by=actor))
            n += 1
    return n


def labels_by_window(s: Session, game: models.Game) -> dict[str, list]:
    """{window: [hitl label]} from the live number marks -- the schema law_chain --marks reads."""
    out: dict[str, list] = {}
    q = s.query(models.ReviewMark).filter_by(game_id=game.id, superseded=False, verdict="number")
    for m in q:
        if m.window is None or m.track_id is None or m.master_frame is None:
            continue
        out.setdefault(m.window, []).append({"cam": m.camera, "track_id": int(m.track_id), "frame": int(m.master_frame),
                                             "team": m.team, "number": str(m.number),
                                             "note": f"console review card {m.card} ({m.created_by}, {m.created_at:%Y-%m-%d %H:%M})"})
    return out
