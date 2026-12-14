"""CAPTURE FROM THE PHONES (capture-2, docs/THREAD.md "A FULL GAME FROM 2 TO 4 PHONES"): the sessions the phone capture
app uploaded straight to the capture bucket, and the copy of a ready session into the hub.

The bucket's layout (CAPTURE_API.md 9, our addendum 2):
  <root>/<parentClubId>/<sessionId>/session.json                    the app team's server; rewritten on every change
  <root>/<parentClubId>/<sessionId>/<cameraId>/<runId>/<file>       the phone's files
  <root>/<parentClubId>/<sessionId>/<cameraId>/<runId>/manifest.json  the commit marker, written once, last
  <root>/<parentClubId>/<sessionId>/processing.json                 ours: what the phones see through the app's 7.2
<root> = capture (events go to the queue) | capture-test (no events; listed every 5 minutes).
EDGE FROM A SESSION (capture-6): the operator can run the edge stage on ONE recording of a session, a test upload
included -- an ordinary edge game (services/edge.py) whose record is copied from the capture bucket (make_edge_game).
The session itself is untouched: it is not made ready, its own game and processing.json do not change.
capture-test/ (capture-4): the app team's test uploads, shown so the operator sees how the capture app is doing, and
NEVER processed -- no game, no copy; processing.json says so. A session the operator deletes leaves the Console's lists
(its row stays, marked, so a listing does not bring it back; Restore undoes it); its files in the bucket are not touched.

The decisions this module carries out:
  3   the queue is read by the Console's own sync loop while someone is signed in; an event only says which session
      to read again; S3's s3:TestEvent is dropped; a listing of the bucket at start-up and hourly is the backstop.
  7   READY = `expectedCameras` cameras say `finished` (and every recording of theirs has its manifest). A phone that
      never says it: every registered recording complete or failed, at least 2 cameras, nothing new for 30 minutes =
      PROBABLE, the operator confirms. "Process now" at any time.
  8   on ready, by itself: the game (role "phones"), the copy into the hub, processing.json = queued.
  9   the cameras named camera_01 .. by `cameraNumber` (else by their first recording's start).
  10  processing.json: waiting (seen, not ready) -> queued (copied and checked); running / done / failed come later.
The copy is S3 to S3 inside one account and region (no box): every file of a recording that has the three files a
recording needs, to <store prefix>/<game>/source/<camera>/<runId>/<file>, its size checked against the manifest;
a file already there at the right size is not copied again (a restarted Console carries on).
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import threading
import time
from urllib.parse import unquote_plus

from sqlalchemy.orm import Session

from .. import db, models

log = logging.getLogger("gsconsole.capture")

ROOTS = ("capture", "capture-test")
NEEDED = ("mosaic.mp4", "coords.jsonl", "proxy.mp4")       # a recording without one of them waits for a USB copy
QUIET_S = 30 * 60                                          # nothing new for this long = probably complete
LIST_EVERY_S = 3600                                        # the backstop listing
TEST_LIST_EVERY_S = 300                                    # capture-test/ has no events: listed more often
TEST_NOTE = "Test upload: never processed"
ACTOR = "console (capture)"
COPY_KIND = "capture_copy"
_last_list: dict[tuple[int, str], float] = {}              # (environment id, root) -> last listing (time.time())
_copying: set[int] = set()                                 # game ids with a copy thread in this process
_downloading: dict[int, threading.Event] = {}              # session id -> its download's stop (capture_download)
_lock = threading.Lock()


# ── keys ────────────────────────────────────────────────────────────────────────────────────────

def prefix_of(key: str) -> str | None:
    """The session prefix (`capture/<club>/<session>/`) of any key under it, else None."""
    parts = key.split("/")
    if len(parts) < 4 or parts[0] not in ROOTS or not parts[1] or not parts[2]:
        return None
    return "/".join(parts[:3]) + "/"


def split_prefix(prefix: str) -> tuple[str, str, bool]:
    """(club, session, test) of a session prefix."""
    root, club, sid = prefix.strip("/").split("/")[:3]
    return club, sid, root == "capture-test"


def prefixes_of_message(body: str) -> tuple[list[str], bool]:
    """(the session prefixes an SQS message's S3 event names, is it S3's test event)."""
    try:
        d = json.loads(body)
    except (TypeError, ValueError):
        return [], False
    if isinstance(d, dict) and d.get("Event") == "s3:TestEvent":
        return [], True
    if isinstance(d, dict) and isinstance(d.get("Message"), str):      # delivered through SNS
        return prefixes_of_message(d["Message"])
    out = []
    for r in (d.get("Records") or []) if isinstance(d, dict) else []:
        key = unquote_plus(((r.get("s3") or {}).get("object") or {}).get("key") or "")
        p = prefix_of(key)
        if p and p not in out:
            out.append(p)
    return out, False


# ── what a session holds ───────────────────────────────────────────────────────────────────────

def _when(iso: str | None) -> str:
    return iso or "9999"


def cameras_of(doc: dict | None, manifests: dict | None) -> list[dict]:
    """The session's cameras, named camera_01 .. (decision 9), each with its recordings and what we hold of them."""
    manifests = manifests or {}
    cams = [c for c in ((doc or {}).get("cameras") or []) if isinstance(c, dict) and c.get("cameraId")]
    seen = {c["cameraId"] for c in cams}
    for key in manifests:                     # a manifest whose camera session.json does not list yet
        cid = key.split("/")[0]
        if cid not in seen:
            seen.add(cid)
            cams.append({"cameraId": cid, "recordings": []})

    def first(c):
        return min([_when(r.get("startedAt")) for r in c.get("recordings") or []] or ["9999"])

    numbers = [c.get("cameraNumber") for c in cams]
    by_number = all(isinstance(n, int) and 1 <= n <= 9 for n in numbers) and len(set(numbers)) == len(numbers)
    cams.sort(key=(lambda c: c["cameraNumber"]) if by_number else (lambda c: (first(c), c["cameraId"])))
    out = []
    for i, c in enumerate(cams):
        recs = []
        listed = {r.get("runId") for r in c.get("recordings") or []}
        rows = list(c.get("recordings") or [])
        rows += [{"runId": k.split("/", 1)[1], "state": "complete"} for k in manifests
                 if k.split("/")[0] == c["cameraId"] and k.split("/", 1)[1] not in listed]
        for r in sorted(rows, key=lambda r: (_when(r.get("startedAt")), r.get("runId") or "")):
            man = manifests.get(f"{c['cameraId']}/{r.get('runId')}")
            files = {f.get("name"): f for f in (man or {}).get("files") or [] if isinstance(f, dict)}
            missing = [n for n in NEEDED if n not in files] if man else list(NEEDED)
            recs.append({"run": r.get("runId"), "state": r.get("state"), "started": r.get("startedAt"),
                         "duration_s": r.get("durationS") or (man or {}).get("durationS"),
                         "bytes": r.get("bytesTotal") or sum(int(f.get("size") or 0) for f in files.values()),
                         "received": r.get("bytesReceived"), "manifest": bool(man),
                         "files": [{"name": n, "size": int(f.get("size") or 0), "sha256": f.get("sha256")}
                                   for n, f in sorted(files.items())],
                         "usable": bool(man) and not missing, "missing": missing if man else []})
        out.append({"camera": f"camera_{(c['cameraNumber'] if by_number else i + 1):02d}", "camera_id": c["cameraId"],
                    "phone": c.get("phoneName"), "number": c.get("cameraNumber"), "finished": bool(c.get("finished")),
                    "recordings": recs})
    return out


def ready_state(doc: dict | None, manifests: dict | None, changed_at: dt.datetime | None,
                now: dt.datetime) -> tuple[str, str]:
    """(waiting | probable | ready, the detail the operator and the phones read) -- decision 7."""
    cams = cameras_of(doc, manifests)
    if doc is None:
        return "waiting", "no session.json yet"
    recs = [r for c in cams for r in c["recordings"]]
    if not recs:
        return "waiting", "no recordings registered yet"
    expected = doc.get("expectedCameras")
    finished = [c for c in cams if c["finished"]]
    if isinstance(expected, int) and expected > 0:
        done = [c for c in finished if all(r["manifest"] or r["state"] == "failed" for r in c["recordings"])]
        if len(done) >= expected:
            return "ready", f"{len(done)} of {expected} cameras finished"
    open_ = [r for r in recs if r["state"] not in ("complete", "failed") or (r["state"] == "complete" and not r["manifest"])]
    with_rec = [c for c in cams if any(r["manifest"] for r in c["recordings"])]
    if not open_ and len(with_rec) >= 2:
        quiet = (now - changed_at).total_seconds() if changed_at else QUIET_S
        if quiet >= QUIET_S:
            return "probable", (f"{len(with_rec)} cameras uploaded, nothing new for {int(quiet // 60)} min"
                                + (f" ({len(finished)} of {expected} said finished)" if isinstance(expected, int) else "")
                                + ": confirm to go on")
        return "waiting", f"{len(with_rec)} cameras uploaded; waiting {max(1, -int(-(QUIET_S - quiet) // 60))} min for more"
    if isinstance(expected, int) and expected > 0:
        return "waiting", f"waiting for camera {min(len(finished) + 1, expected)} of {expected}"
    if open_:
        return "waiting", f"uploading: {len(recs) - len(open_)} of {len(recs)} recordings in"
    return "waiting", f"{len(with_rec)} camera uploaded: a full game needs 2 or more (Process now goes on anyway)"


def processing_doc(state: str, detail: str, result_url: str | None = None) -> dict:
    return {"state": state, "detail": detail, "resultUrl": result_url or "",
            "updatedAt": models.now().strftime("%Y-%m-%dT%H:%M:%SZ")}


def view(row: models.CaptureSession, game_slug: str | None = None, edge_games: dict | None = None) -> dict:
    """What the Sessions page shows of one session; `edge_games` = {"<cameraId>/<runId>": the edge game's slug}."""
    doc = row.doc or {}
    cams = cameras_of(row.doc, row.manifests)
    for c in cams:
        for r in c["recordings"]:
            r["edge_game"] = (edge_games or {}).get(f"{c['camera_id']}/{r['run']}")
    team = lambda t: (t or {}).get("name") if isinstance(t, dict) else None         # noqa: E731
    return {"id": row.id, "prefix": row.prefix, "session_id": row.session_id, "club_id": row.club_id, "test": row.test,
            "home": team(doc.get("home")), "away": team(doc.get("away")), "kickoff": doc.get("kickoff"),
            "fixture_id": doc.get("fixtureId"), "source": doc.get("source"), "expected": doc.get("expectedCameras"),
            "cameras": cams, "state": row.state, "detail": row.detail,
            "ready_how": row.ready_how, "ready_at": row.ready_at.isoformat() if row.ready_at else None,
            "ready_by": row.ready_by, "seen_at": row.seen_at.isoformat() if row.seen_at else None,
            "changed_at": row.changed_at.isoformat() if row.changed_at else None,
            "processing": row.processing, "error": row.error, "game": game_slug,
            "deleted_at": row.deleted_at.isoformat() if row.deleted_at else None, "deleted_by": row.deleted_by,
            "download": row.download, "downloading": row.id in _downloading}


# ── reading S3 ──────────────────────────────────────────────────────────────────────────────────

def _get_json(s3, bucket: str, key: str):
    try:
        body = s3.get_object(Bucket=bucket, Key=key)["Body"].read()
    except s3.exceptions.NoSuchKey:
        return None
    except Exception as e:         # noqa: BLE001 -- a 404 through a policy without ListBucket reads as AccessDenied
        if "NoSuchKey" in str(e) or "404" in str(e):
            return None
        raise
    return json.loads(body.decode("utf-8-sig"))


def _keys(s3, bucket: str, prefix: str):
    tok = None
    while True:
        kw = {"Bucket": bucket, "Prefix": prefix}
        if tok:
            kw["ContinuationToken"] = tok
        r = s3.list_objects_v2(**kw)
        for o in r.get("Contents", []):
            yield o
        tok = r.get("NextContinuationToken")
        if not tok:
            return


def session_prefixes(s3, bucket: str, roots: tuple[str, ...]) -> list[str]:
    """Every session prefix under the roots (two levels of common prefixes)."""
    out = []
    for root in roots:
        for club in _common(s3, bucket, f"{root}/"):
            out += _common(s3, bucket, club)
    return out


def _common(s3, bucket: str, prefix: str) -> list[str]:
    out, tok = [], None
    while True:
        kw = {"Bucket": bucket, "Prefix": prefix, "Delimiter": "/"}
        if tok:
            kw["ContinuationToken"] = tok
        r = s3.list_objects_v2(**kw)
        out += [p["Prefix"] for p in r.get("CommonPrefixes", [])]
        tok = r.get("NextContinuationToken")
        if not tok:
            return out


def row_for(s: Session, env: models.Environment, prefix: str) -> models.CaptureSession:
    row = s.query(models.CaptureSession).filter_by(prefix=prefix).one_or_none()
    if row is None:
        club, sid, test = split_prefix(prefix)
        row = models.CaptureSession(environment_id=env.id, prefix=prefix, session_id=sid, club_id=club, test=test,
                                    state="waiting", seen_at=models.now(), changed_at=models.now(), manifests={})
        s.add(row)
        s.flush()
    return row


def refresh(s: Session, env: models.Environment, row: models.CaptureSession, s3) -> bool:
    """Read the session again: session.json, and every manifest not read before (a manifest is never rewritten,
    addendum 2.5). Returns whether anything changed."""
    bucket = env.capture_bucket
    doc = _get_json(s3, bucket, f"{row.prefix}session.json")
    mans = dict(row.manifests or {})
    for o in _keys(s3, bucket, row.prefix):
        rest = o["Key"][len(row.prefix):].split("/")
        if len(rest) == 3 and rest[2] == "manifest.json" and f"{rest[0]}/{rest[1]}" not in mans:
            m = _get_json(s3, bucket, o["Key"])
            if isinstance(m, dict):
                mans[f"{rest[0]}/{rest[1]}"] = m
    changed = doc != row.doc or mans != (row.manifests or {})
    if changed:
        row.doc, row.manifests, row.changed_at = doc, mans, models.now()
    row.read_at = models.now()
    row.error = None
    return changed


def phone_detail(state: str, detail: str) -> str:
    """What processing.json tells the phones: the operator's detail without its minute counts (one write per change
    of substance, not per tick)."""
    if state == "probable":
        return "Uploaded; waiting for the operator"
    if detail.startswith("waiting for camera") or detail.startswith("uploading") or detail.startswith("no "):
        return detail[0].upper() + detail[1:]
    return "Waiting for more uploads"


def judge(s: Session, row: models.CaptureSession, now: dt.datetime | None = None) -> None:
    """The ready rule on the row (a ready row stays ready)."""
    if row.state == "ready":
        return
    st, detail = ready_state(row.doc, row.manifests, row.changed_at, now or models.now())
    if row.test:                                   # nothing to confirm or process on a test upload
        detail = detail.replace(" (Process now goes on anyway)", "").replace(": confirm to go on", "")
    row.state, row.detail = st, detail
    if st == "ready" and not row.test:
        row.ready_how, row.ready_at, row.ready_by = "finished", models.now(), ACTOR


def write_processing(s3, env: models.Environment, row: models.CaptureSession, state: str, detail: str,
                     result_url: str | None = None) -> bool:
    """processing.json at the session prefix, only when what it says changes."""
    last = row.processing or {}
    if (last.get("state"), last.get("detail"), last.get("resultUrl") or "") == (state, detail, result_url or ""):
        return False
    d = processing_doc(state, detail, result_url)
    s3.put_object(Bucket=env.capture_bucket, Key=f"{row.prefix}processing.json",
                  Body=json.dumps(d, indent=1).encode(), ContentType="application/json")
    row.processing = d
    return True


# ── the game made from a ready session ─────────────────────────────────────────────────────────

def _slug_for(s: Session, doc: dict) -> str:
    import re
    words = []
    for side in ("home", "away"):
        t = doc.get(side) or {}
        w = re.sub(r"[^a-z0-9]", "", str(t.get("code") or t.get("name") or "").lower())
        if w:
            words.append(w[:3])
    base = "".join(words) or "phone"
    if not base[0].isalpha():
        base = "p" + base
    k = str(doc.get("kickoff") or "")
    if len(k) >= 10:
        base += k[8:10] + k[5:7]
    base = base[:10]
    cand, i = base, 2
    while s.query(models.Game).filter_by(slug=cand).first():
        cand = f"{base[:10]}{i}"
        i += 1
    return cand


def hub_key(env: models.Environment, slug: str, *parts: str) -> str:
    return "/".join(p.strip("/") for p in ((env.store_prefix or ""), slug, *parts) if p and p.strip("/"))


def make_game(s: Session, env: models.Environment, row: models.CaptureSession, actor: str) -> models.Game:
    """The game of a ready session (decision 8): its footage = the session, a SourceFile per file to copy, the copy
    run queued. Idempotent: a session that has its game keeps it."""
    if row.game_id:
        return s.get(models.Game, row.game_id)
    doc = row.doc or {}
    cams = cameras_of(row.doc, row.manifests)
    usable = [c for c in cams if any(r["usable"] for r in c["recordings"])]
    if not usable:
        raise ValueError("no recording of this session has mosaic.mp4, coords.jsonl and proxy.mp4 yet")
    slug = _slug_for(s, doc)
    home, away = ((doc.get(k) or {}).get("name") for k in ("home", "away"))
    kick = str(doc.get("kickoff") or "")
    played = None
    try:
        played = dt.date.fromisoformat(kick[:10]) if len(kick) >= 10 else None
    except ValueError:
        pass
    g = models.Game(environment_id=env.id, slug=slug, name=(f"{home} v {away}" if home and away else f"Phones {row.session_id}")[:160],
                    played_on=played, home_team=home, away_team=away, stage="source", role="phones",
                    cameras=[c["camera"] for c in usable], reference_camera=usable[0]["camera"],
                    notes=f"capture session {row.session_id} ({row.prefix})", created_by=actor)
    s.add(g)
    s.flush()
    src = models.Source(game_id=g.id, kind="capture", auth="same_account", s3_bucket=env.capture_bucket,
                        s3_prefix=row.prefix, s3_region=env.region, identity="the console's own account",
                        cams={c["camera"]: {"dir": c["camera"], "camera_id": c["camera_id"], "phone": c["phone"],
                                            "recordings": [r["run"] for r in c["recordings"] if r["usable"]],
                                            "chapters": [f"{r['run']}/{f['name']}" for r in c["recordings"] if r["usable"]
                                                         for f in r["files"]]}
                              for c in usable},
                        destination_bucket=env.bucket, destination_prefix=hub_key(env, slug, "source"),
                        copy_originals=True, tested_at=models.now(),
                        test_result={"cameras": len(usable), "session": row.session_id}, created_by=actor)
    s.add(src)
    s.flush()
    for c in usable:
        i = 0
        for r in c["recordings"]:
            if not r["usable"]:
                continue
            for f in r["files"]:
                s.add(models.SourceFile(source_id=src.id, camera=c["camera"], chapter_index=i,
                                        name=f"{r['run']}/{f['name']}", remote_id=f"{row.prefix}{c['camera_id']}/{r['run']}/{f['name']}",
                                        size_bytes=f["size"], copy_checksum=f"sha256:{f['sha256']}" if f.get("sha256") else None))
                i += 1
    s.add(models.Run(game_id=g.id, kind=COPY_KIND, match=slug, label="Copy from the phones' uploads", state="planned",
                     created_by=actor, params={"session": row.id, "prefix": row.prefix}))
    row.game_id = g.id
    s.flush()
    return g


# ── the edge stage on one recording (capture-6) ────────────────────────────────────────────────

def _edge_slug(s: Session, doc: dict, number: str) -> str:
    """<the session's short id>c<camera>, at most 12 characters (it names S3 keys)"""
    import re
    words = [re.sub(r"[^a-z0-9]", "", str((doc.get(k) or {}).get("code") or (doc.get(k) or {}).get("name") or "").lower())[:3]
             for k in ("home", "away")]
    base = "".join(words) or "phone"
    base = base if base[0].isalpha() else "p" + base
    k = str(doc.get("kickoff") or "")
    base = (base + (k[8:10] + k[5:7] if len(k) >= 10 else ""))[:10]
    tail = f"c{int(number)}"
    cand, i = f"{base[:12 - len(tail)]}{tail}", 0
    while s.query(models.Game.id).filter_by(slug=cand).first():
        i += 1
        t = f"{tail}{chr(97 + i)}" if i < 26 else f"{tail}x{i}"                 # c2b, c2c ...
        cand = f"{base[:12 - len(t)]}{t}"
    return cand


def edge_games(s: Session, row: models.CaptureSession) -> dict:
    """{"<cameraId>/<runId>": slug} of the session's edge games that are not archived"""
    q = (s.query(models.Source.s3_prefix, models.Game.slug).join(models.Game, models.Game.id == models.Source.game_id)
         .filter(models.Source.kind == "capture", models.Source.active.is_(True), models.Game.role == "edge",
                 models.Game.archived.is_(False)).order_by(models.Game.id))
    return {p[len(row.prefix):].strip("/"): slug for p, slug in q if p and p.startswith(row.prefix)}


def make_edge_game(s: Session, env: models.Environment, row: models.CaptureSession, camera_id: str, run: str,
                   actor: str) -> models.Game:
    """An edge game (role "edge") of ONE recording of a session, a match or a test upload: its record -- the mosaic,
    coords.jsonl, proxy.mp4, + meta.json / run_summary.json -- copied into source/<camera>/<file>, then the edge
    stage's own steps (whistles, kit, process). One live edge game per recording."""
    from . import edge
    if row.deleted_at is not None:
        raise ValueError("this session was deleted from the Console: restore it first")
    cam = next((c for c in cameras_of(row.doc, row.manifests) if c["camera_id"] == camera_id), None)
    rec = next((r for r in (cam or {}).get("recordings", []) if r["run"] == run), None)
    if rec is None:
        raise ValueError("no such recording in this session")
    if not rec["usable"]:
        raise ValueError("this recording is not complete yet: " +
                         ("it lacks " + ", ".join(rec["missing"]) if rec["manifest"] else "its manifest is not in"))
    have = edge_games(s, row).get(f"{camera_id}/{run}")
    if have:
        raise ValueError(f"this recording has its edge game already: {have}")
    by = {f["name"]: f for f in rec["files"]}
    mosaic, miss = edge.record_of(list(by))
    if miss:
        raise ValueError("the recording lacks " + ", ".join(miss))
    files = [by[n] for n in (mosaic, *edge.NEEDED, *edge.OPTIONAL) if n in by]
    doc, name = row.doc or {}, cam["camera"]
    home, away = ((doc.get(k) or {}).get("name") for k in ("home", "away"))
    kick = str(doc.get("kickoff") or "")
    try:
        played = dt.date.fromisoformat(kick[:10]) if len(kick) >= 10 else None
    except ValueError:
        played = None
    slug = _edge_slug(s, doc, name.split("_")[-1])
    prefix = f"{row.prefix}{camera_id}/{run}/"
    title = f"{home} v {away}" if home and away else f"Phones {row.session_id}"
    g = models.Game(environment_id=env.id, slug=slug, name=f"{title[:140]} · {name}", played_on=played, home_team=home,
                    away_team=away, stage="marks", role="edge", kind="edge", cameras=[name], reference_camera=name,
                    notes=f"edge record of capture session {row.session_id}, {name} ({prefix})", created_by=actor)
    s.add(g)
    s.flush()
    src = models.Source(game_id=g.id, kind="capture", auth="same_account", s3_bucket=env.capture_bucket, s3_prefix=prefix,
                        s3_region=env.region, identity="the console's own account",
                        cams={name: {"dir": name, "camera_id": camera_id, "phone": cam["phone"], "recordings": [run],
                                     "chapters": [f["name"] for f in files]}},
                        destination_bucket=env.bucket, destination_prefix=hub_key(env, slug, "source"),
                        copy_originals=True, tested_at=models.now(),
                        test_result={"cameras": 1, "session": row.session_id}, created_by=actor)
    s.add(src)
    s.flush()
    for i, f in enumerate(files):
        s.add(models.SourceFile(source_id=src.id, camera=name, chapter_index=i, name=f["name"],
                                remote_id=f"{prefix}{f['name']}", size_bytes=f["size"],
                                copy_checksum=f"sha256:{f['sha256']}" if f.get("sha256") else None))
    s.add(models.Run(game_id=g.id, kind=COPY_KIND, match=slug, label="Copy from the phone's upload", state="planned",
                     created_by=actor, params={"session": row.id, "prefix": prefix}))
    s.flush()
    return g


# ── the copy ────────────────────────────────────────────────────────────────────────────────────

def _head_size(s3, bucket: str, key: str) -> int | None:
    try:
        return int(s3.head_object(Bucket=bucket, Key=key)["ContentLength"])
    except Exception as e:         # noqa: BLE001
        if "404" in str(e) or "Not Found" in str(e) or "NoSuchKey" in str(e):
            return None
        raise


def copy_game(env_id: int, game_id: int, s3, *, chunk_mb: int = 256) -> str:
    """Copy every file of the game's capture source into the hub, one file at a time, its size checked against the
    manifest. Runs in a thread of its own (own database sessions); returns the run's end state."""
    from boto3.s3.transfer import TransferConfig
    cfg = TransferConfig(multipart_threshold=chunk_mb * 2**20, multipart_chunksize=chunk_mb * 2**20, max_concurrency=8)
    with db.session() as s:
        env = s.get(models.Environment, env_id)
        g = s.get(models.Game, game_id)
        run = (s.query(models.Run).filter_by(game_id=g.id, kind=COPY_KIND).order_by(models.Run.id.desc()).first())
        src = s.query(models.Source).filter_by(game_id=g.id, active=True).order_by(models.Source.id.desc()).first()
        files = [(f.id, f.camera, f.name, f.remote_id, f.size_bytes, f.copied_at is not None)
                 for f in s.query(models.SourceFile).filter_by(source_id=src.id).order_by(models.SourceFile.camera,
                                                                                         models.SourceFile.chapter_index)]
        bucket_src, bucket_hub, slug = src.s3_bucket, env.bucket, g.slug
        run_id = run.id
        run.state, run.started_at, run.error = "running", run.started_at or models.now(), None
        total = sum(sz or 0 for *_, sz, _ in files)
        run.progress = {"files": len(files), "files_done": sum(1 for x in files if x[5]), "bytes": total,
                        "bytes_done": sum(x[4] or 0 for x in files if x[5]), "current": None}
    manifest = {"session": src.s3_prefix, "files": {}}
    try:
        for fid, cam, name, key, size, done in files:
            dest = hub_key(env, slug, "source", cam, name)
            with db.session() as s:
                r = s.get(models.Run, run_id)
                r.progress = {**(r.progress or {}), "current": f"{cam}/{name}"}
            if not done:
                have = _head_size(s3, bucket_hub, dest)
                if have != size:
                    s3.copy({"Bucket": bucket_src, "Key": key}, bucket_hub, dest, Config=cfg)
                    have = _head_size(s3, bucket_hub, dest)
                if have != size:
                    raise RuntimeError(f"{cam}/{name}: {have} bytes in the hub, the manifest says {size}")
            with db.session() as s:
                f = s.get(models.SourceFile, fid)
                f.copy_key, f.copied_at = dest, f.copied_at or models.now()
                manifest["files"][f"{cam}/{name}"] = {"key": dest, "size": size, "check": f.copy_checksum}
                if not done:
                    r = s.get(models.Run, run_id)
                    p = dict(r.progress or {})
                    p["files_done"] = (p.get("files_done") or 0) + 1
                    p["bytes_done"] = (p.get("bytes_done") or 0) + (size or 0)
                    r.progress = p
        s3.put_object(Bucket=bucket_hub, Key=hub_key(env, slug, "source", "copy_manifest.json"),
                      Body=json.dumps(manifest, indent=1).encode(), ContentType="application/json")
    except Exception as e:         # noqa: BLE001 -- the run carries the reason; the next tick does not retry by itself
        with db.session() as s:
            r = s.get(models.Run, run_id)
            r.state, r.ended_at, r.error = "failed", models.now(), str(e)[:2000]
            r.progress = {**(r.progress or {}), "current": None}
        log.warning("capture copy of %s failed: %s", slug, e)
        return "failed"
    with db.session() as s:
        r = s.get(models.Run, run_id)
        r.state, r.ended_at = "done", models.now()
        r.progress = {**(r.progress or {}), "current": None}
        row = s.query(models.CaptureSession).filter_by(game_id=game_id).one_or_none()
        env = s.get(models.Environment, env_id)
        if row is not None and not row.test:
            try:
                write_processing(s3, env, row, "queued", "Uploaded and checked; waiting for analysis")
            except Exception as e:     # noqa: BLE001 -- the copy stands; the next tick writes it
                row.error = f"processing.json: {e}"[:2000]
    return "done"


def start_copy(env_id: int, game_id: int, s3, *, wait: bool = False) -> bool:
    """A copy thread for the game unless one runs in this process; `wait` runs it here (the tests)."""
    with _lock:
        if game_id in _copying:
            return False
        _copying.add(game_id)

    def work():
        try:
            copy_game(env_id, game_id, s3)
        finally:
            with _lock:
                _copying.discard(game_id)

    if wait:
        work()
    else:
        threading.Thread(target=work, name=f"capture-copy-{game_id}", daemon=True).start()
    return True


def retry_copy(s: Session, game: models.Game, actor: str) -> models.Run:
    run = s.query(models.Run).filter_by(game_id=game.id, kind=COPY_KIND).order_by(models.Run.id.desc()).first()
    if run and run.state in ("planned", "running"):
        return run
    run = models.Run(game_id=game.id, kind=COPY_KIND, match=game.slug, label="Copy from the phones' uploads (again)",
                     state="planned", created_by=actor, params=(run.params if run else None))
    s.add(run)
    s.flush()
    return run


# ── the loop ────────────────────────────────────────────────────────────────────────────────────

def test_detail(row: models.CaptureSession) -> str:
    """What processing.json tells the phones of a test upload."""
    if row.state == "ready":
        return f"{TEST_NOTE}; every camera finished"
    if row.state == "probable":
        return f"{TEST_NOTE}; uploads look complete"
    d = phone_detail(row.state, row.detail or "")
    return f"{TEST_NOTE}; {d[:1].lower()}{d[1:]}"


def delete(row: models.CaptureSession, actor: str) -> None:
    """Off the Console's lists (the operator): a session with its game stays."""
    if row.game_id:
        raise ValueError("this session has its game: it stays")
    if row.deleted_at is None:
        row.deleted_at, row.deleted_by = models.now(), actor


def restore(row: models.CaptureSession) -> None:
    row.deleted_at = row.deleted_by = None


def mark_ready(s: Session, env: models.Environment, row: models.CaptureSession, how: str, actor: str) -> models.Game:
    """Confirm a probable session or process one now (the operator), then its game and copy. `how` = "try_out": a test upload
    made into a game all the same (capture-8), so that a filmed test can go through the whole pipeline; only ever by hand."""
    if row.test and how != "try_out":
        raise ValueError("a test upload (capture-test/) is never processed")
    if row.deleted_at is not None:
        raise ValueError("this session was deleted from the Console: restore it first")
    if row.state != "ready":
        row.state, row.ready_how, row.ready_at, row.ready_by = "ready", how, models.now(), actor
        row.detail = {"confirmed": "confirmed by the operator", "try_out": "a test upload tried out by the operator"}.get(how, "processed now by the operator")
    return make_game(s, env, row, actor)


def read_queue(s: Session, env: models.Environment, sqs, s3, *, batches: int = 10) -> dict:
    """Every message waiting: the sessions they name read again, then the messages deleted."""
    n = test = 0
    touched: list[str] = []
    for _ in range(batches):
        r = sqs.receive_message(QueueUrl=env.capture_queue, MaxNumberOfMessages=10, WaitTimeSeconds=0,
                                VisibilityTimeout=120)
        msgs = r.get("Messages") or []
        if not msgs:
            break
        for m in msgs:
            prefixes, is_test = prefixes_of_message(m.get("Body") or "")
            test += is_test
            for p in prefixes:
                row = row_for(s, env, p)
                if row.deleted_at is not None:
                    continue
                refresh(s, env, row, s3)
                if p not in touched:
                    touched.append(p)
            sqs.delete_message(QueueUrl=env.capture_queue, ReceiptHandle=m["ReceiptHandle"])
            n += 1
    return {"messages": n, "test_events": test, "sessions": touched}


def list_all(s: Session, env: models.Environment, s3, roots: tuple[str, ...] = ROOTS) -> list[str]:
    """The backstop: every session prefix in the bucket gets a row, and every row not yet made into a game (and not
    deleted from the Console) is read."""
    found = session_prefixes(s3, env.capture_bucket, roots)
    for p in found:
        row = row_for(s, env, p)
        if row.game_id is None and row.deleted_at is None:
            refresh(s, env, row, s3)
    return found


def after_read(s: Session, env: models.Environment, s3, actor: str = ACTOR) -> None:
    """The rule on every open row, the processing.json the phones read, a game for each ready session, its copy."""
    rows = s.query(models.CaptureSession).filter_by(environment_id=env.id, deleted_at=None).all()
    for row in rows:
        if row.game_id is None:
            judge(s, row)
            what = None
            if row.test:
                what = test_detail(row) if row.doc is not None else None
            elif row.state == "ready":
                try:
                    make_game(s, env, row, actor)
                    what = "Uploaded; being copied for analysis"
                except ValueError as e:
                    row.detail = str(e)[:300]
            elif row.doc is not None:
                what = phone_detail(row.state, row.detail or "")
            if what:
                try:
                    write_processing(s3, env, row, "waiting", what)
                except Exception as e:     # noqa: BLE001
                    row.error = f"processing.json: {e}"[:2000]
    s.flush()


def pending_copies(s: Session, env: models.Environment) -> list[int]:
    """Games of this environment whose newest copy run is planned, or running with no thread here (a restart)."""
    out = []
    q = (s.query(models.Run).join(models.Game, models.Game.id == models.Run.game_id)
         .filter(models.Game.environment_id == env.id, models.Run.kind == COPY_KIND,
                 models.Run.state.in_(("planned", "running"))))
    for r in q:
        newest = (s.query(models.Run.id).filter_by(game_id=r.game_id, kind=COPY_KIND).order_by(models.Run.id.desc())
                  .first())
        if newest and newest[0] == r.id and r.game_id not in _copying:
            out.append(r.game_id)
    return out


def tick(s: Session, env: models.Environment, sess, *, force_list: bool = False, wait: bool = False) -> dict:
    """One pass for an environment with a capture bucket: the queue, the listings (capture/ hourly, capture-test/
    every 5 minutes), the rule, the copies."""
    if not env.capture_bucket:
        return {}
    s3 = sess.client("s3", region_name=env.region)
    out: dict = {}
    if env.capture_queue:
        out["queue"] = read_queue(s, env, sess.client("sqs", region_name=env.region), s3)
    roots = tuple(r for r, every in (("capture", LIST_EVERY_S), ("capture-test", TEST_LIST_EVERY_S))
                  if force_list or time.time() - _last_list.get((env.id, r), 0) >= every)
    if roots:
        out["listed"] = len(list_all(s, env, s3, roots))
        for r in roots:
            _last_list[(env.id, r)] = time.time()
    after_read(s, env, s3)
    s.commit()
    games = pending_copies(s, env)
    for gid in games:
        start_copy(env.id, gid, s3, wait=wait)
    out["copies"] = games
    return out
