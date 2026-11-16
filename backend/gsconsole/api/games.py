"""Games: create, list, the overview of where each one stands, and its activity."""
from __future__ import annotations

import datetime as dt
import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import cv, models
from ..deps import audit, environment_for, game_by_slug, get_db, require_session
from ..services import calibration as calsvc
from ..services import check, journey, runs, snapshot

router = APIRouter(prefix="/api/games", tags=["games"])
SLUG = re.compile(r"[a-z][a-z0-9]{1,11}")


class GameIn(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    slug: str
    kind: str | None = None             # full | clip -- a game holding runs (the New game buttons)
    played_on: dt.date | None = None
    venue: str | None = None
    home_team: str | None = None
    away_team: str | None = None
    environment_id: int | None = None
    notes: str | None = None


@router.get("")
def list_games(include_archived: bool = False, _=Depends(require_session), s: Session = Depends(get_db)):
    """The dashboard: every game with its runs and their journeys, from ONE database round trip (services.snapshot;
    27 Oct, the user's ruling -- it used to ask 77 questions for one game with four runs)."""
    snap = snapshot.load_list(s, include_archived)
    out = []
    for g in snap.parents(include_archived):
        row = {**journey.public_row(g), "overview": journey.overview_of(snap, g)}
        if runs.is_game(g):
            row["runs"] = [{**journey.public_row(r), "overview": journey.overview_of(snap, r)} for r in snap.children(g)]
        out.append(row)
    return out


@router.get("/suggest-slug")
def suggest_slug(name: str, kind: str | None = None, _=Depends(require_session), s: Session = Depends(get_db)):
    words = re.findall(r"[a-z]+|\d+", name.lower())
    base = (words[0][:3] if words else "g") + "".join(w for w in words[1:] if w.isdigit())[:4]
    base = re.sub(r"[^a-z0-9]", "", base) or "game"
    if not base[0].isalpha():
        base = "g" + base
    most = 9 if kind else 12                # a game holding runs leaves room for the run suffix (s1, f, c12)
    cand, i = base[:most], 2
    while s.query(models.Game).filter_by(slug=cand).first():
        cand = f"{base[:most - 2]}{i}"
        i += 1
    return {"slug": cand}


@router.post("")
def create_game(body: GameIn, cs=Depends(require_session), s: Session = Depends(get_db)):
    if not SLUG.fullmatch(body.slug):
        raise HTTPException(400, "the short id is 2-12 lowercase letters and digits, starting with a letter (it names S3 keys)")
    if s.query(models.Game).filter_by(slug=body.slug).first():
        raise HTTPException(409, f"a game with the short id {body.slug} exists")
    if body.kind not in (None, "full", "clip", "edge"):
        raise HTTPException(400, "kind is full, clip or edge")
    if body.kind in ("full", "clip") and len(body.slug) > 9:
        raise HTTPException(400, "a game's short id is at most 9 characters (its runs add a suffix)")
    env = environment_for(s, body.environment_id or cs.environment_id)
    g = models.Game(**body.model_dump(exclude={"environment_id", "kind"}), environment_id=env.id, created_by=cs.identity.arn,
                    stage="source", kind=body.kind,
                    role="edge" if body.kind == "edge" else ("game" if body.kind else None))
    s.add(g)
    s.flush()
    audit(s, cs, "game.create", entity="game", entity_id=g.id, game_id=g.id, details=body.model_dump(mode="json"))
    return {**journey.public_game(g), "overview": journey.overview(s, g)}


@router.get("/{slug}")
def get_game(slug: str, _=Depends(require_session), s: Session = Depends(get_db)):
    g = game_by_slug(s, slug)
    env = s.get(models.Environment, g.environment_id) if g.environment_id else None
    src = runs.source_of(s, g)
    p = runs.parent(s, g)
    snap = snapshot.load_for(s, g)                    # the game and its runs' overviews from one round trip
    me = snap.game(g.id)
    return {**journey.public_row(me), "overview": journey.overview_of(snap, me),
            "environment": {"id": env.id, "name": env.name, "region": env.region, "bucket": env.bucket} if env else None,
            "source": models.as_dict(src) if src else None,
            "parent": {"slug": p.slug, "name": p.name, "kind": p.kind} if p else None,
            "runs": [{**journey.public_row(r), "overview": journey.overview_of(snap, r)} for r in snap.children(me)]
            if runs.is_game(g) else []}


class GamePatch(BaseModel):
    name: str | None = None
    played_on: dt.date | None = None
    venue: str | None = None
    home_team: str | None = None
    away_team: str | None = None
    notes: str | None = None
    archived: bool | None = None


@router.patch("/{slug}")
def patch_game(slug: str, body: GamePatch, cs=Depends(require_session), s: Session = Depends(get_db)):
    g = game_by_slug(s, slug)
    d = body.model_dump(exclude_unset=True)
    for k, v in d.items():
        setattr(g, k, v)
    audit(s, cs, "game.update", entity="game", entity_id=g.id, game_id=g.id, details=body.model_dump(mode="json", exclude_unset=True))
    return journey.public_game(g)


@router.get("/{slug}/plan")
def get_plan(slug: str, _=Depends(require_session), s: Session = Depends(get_db)):
    g = game_by_slug(s, slug)
    return g.plan or {}


@router.get("/{slug}/activity")
def activity(slug: str, limit: int = 200, _=Depends(require_session), s: Session = Depends(get_db)):
    g = game_by_slug(s, slug)
    rows = (s.query(models.AuditLog).filter_by(game_id=g.id).order_by(models.AuditLog.id.desc()).limit(min(limit, 1000)))
    return [models.as_dict(r) for r in rows]


# -- runs of a game ---------------------------------------------------------------------------

class RunIn(BaseModel):
    role: str                           # sample | full | clip
    name: str | None = None


@router.post("/{slug}/runs")
def create_run(slug: str, body: RunIn, cs=Depends(require_session), s: Session = Depends(get_db)):
    """A run of a game: the 5 + 5 SAMPLE, the FULL game cut around the OK'd sample, or a CLIP."""
    g = game_by_slug(s, slug)
    if not runs.is_game(g):
        raise HTTPException(409, "runs belong to a game made with New game")
    allowed = ("clip",) if g.kind == "clip" else ("sample", "full")
    if body.role not in allowed:
        raise HTTPException(400, f"a {'small-clip' if g.kind == 'clip' else 'full'} game takes " + " or ".join(allowed) + " runs")
    done = None
    if body.role == "full":
        if runs.runs_of(s, g, "full"):
            raise HTTPException(409, "this game already has its full run")
        ok = runs.sample_ok(s, g)
        if not ok:
            raise HTTPException(409, "the full game waits for your OK on the sample (its Check tab)")
        done = [ok.slug]
    try:
        child_slug = runs.next_run_slug(s, g, body.role)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e
    n = len(runs.runs_of(s, g, body.role)) + 1
    default = {"sample": f"Sample {n}", "full": "Full game", "clip": f"Clip {n}"}[body.role]
    r = models.Game(slug=child_slug, name=(body.name or default)[:160], environment_id=g.environment_id,
                    played_on=g.played_on, venue=g.venue, home_team=g.home_team, away_team=g.away_team,
                    parent_id=g.id, role=body.role, done_matches=done, stage="marks", created_by=cs.identity.arn)
    s.add(r)
    s.flush()
    audit(s, cs, "game.run_create", entity="game", entity_id=r.id, game_id=g.id,
          details={"run": child_slug, "role": body.role, "done": done})
    return {**journey.public_game(r), "overview": journey.overview(s, r)}


# -- kit colours + keepers (a game's opponent) ------------------------------------------------

KEEPER_RE = re.compile(r"[a-z]+:[A-Za-z0-9#]+:[1-9]")
HEX_RE = re.compile(r"#[0-9A-Fa-f]{6}")                   # a slot's display hex (cob-analysis-3)


class KitsIn(BaseModel):
    kits: dict | None = None            # kits.json as suggest_kits writes it (hue_ranges per label)
    keepers: list[str] = []             # era-chain keeper specs, TEAM:NAME:BODIES (e.g. yellow:1:2)


def _check_kits(kits: dict) -> list[str]:
    hr = kits.get("hue_ranges")
    if not isinstance(hr, dict) or not hr:
        return ["kits.json needs a hue_ranges block (labels such as blue / yellow / keeper)"]
    probs = []
    for label, v in hr.items():
        bands = v.get("hue") if isinstance(v, dict) else v
        if not isinstance(bands, list) or not bands:
            probs.append(f"{label}: no hue bands")
            continue
        for b in bands:
            if not (isinstance(b, list) and len(b) == 2 and all(isinstance(x, (int, float)) and 0 <= x <= 180 for x in b)):
                probs.append(f"{label}: a hue band is [low, high] within 0-180 (got {b!r})")
        disp = v.get("display") if isinstance(v, dict) else None
        if disp is not None and not (isinstance(disp, str) and HEX_RE.fullmatch(disp)):
            probs.append(f"{label}: display is the hex the app draws the team with, e.g. \"#1E6FD9\" (got {disp!r})")
    return probs


def _display(kits) -> dict:
    """{slot: hex} the app will draw each team with, from these kits (CV pipeline.team_display.from_kits); {} when
    none are set here or the CV checkout predates the module."""
    if not kits or not cv.available():
        return {}
    try:
        return dict(cv.mod("team_display").from_kits(kits))
    except ImportError:
        return {}


def _kits_view(s: Session, g: models.Game) -> dict:
    cal = runs.calibration_of(s, g, ready=True)
    measured = bool(cal and any((f.get("path") or "").replace(chr(92), "/").endswith("calib/kits.json") for f in (cal.files or [])))
    holder = s.get(models.Game, cal.game_id) if cal else None
    uploaded = calsvc.uploaded_kits(holder.slug, cal.id) if holder else None
    shown = g.kits or (uploaded if uploaded and uploaded.get("hue_ranges") else None)
    return {"game": g.slug, "kits": g.kits, "keepers": g.keepers or [], "hash": runs.kits_hash(g.kits, g.keepers or []),
            "measured_on_calibration": measured, "uploaded_kits": uploaded, "display": _display(shown)}


@router.get("/{slug}/kits")
def get_kits(slug: str, _=Depends(require_session), s: Session = Depends(get_db)):
    return _kits_view(s, runs.home(s, game_by_slug(s, slug)))


@router.put("/{slug}/kits")
def put_kits(slug: str, body: KitsIn, cs=Depends(require_session), s: Session = Depends(get_db)):
    """This game's opponent: the kit colours (a kits.json, e.g. suggest_kits --write on the calibration clip, checked on
    its contact sheet) and the keeper rules. They go into every run's bundle at launch."""
    g = runs.home(s, game_by_slug(s, slug))
    probs = _check_kits(body.kits) if body.kits is not None else []
    probs += [f"{k!r}: a keeper rule is TEAM:NAME:BODIES, e.g. yellow:1:2" for k in body.keepers if not KEEPER_RE.fullmatch(k)]
    if probs:
        raise HTTPException(400, "; ".join(probs))
    g.kits, g.keepers = body.kits, list(body.keepers)
    audit(s, cs, "game.kits", entity="game", entity_id=g.id, game_id=g.id,
          details={"labels": sorted((body.kits or {}).get("hue_ranges", {})), "keepers": body.keepers,
                   "hash": runs.kits_hash(g.kits, g.keepers)})
    return _kits_view(s, g)


# -- the team sheet + the number reader (singlecam-4) -------------------------------------------

SLOTS = ("blue", "yellow")                       # the pipeline's two kit slots (kits.json labels)
SLOT_DEFAULT_HEX = {"blue": "#2776D8", "yellow": "#E5C02A"}


class SheetTeamIn(BaseModel):
    role: str                                    # home | visiting
    name: str | None = Field(default=None, max_length=120)
    numbers: list[int] = []
    subs: list[int] = []
    names: dict[str, str] = {}                   # eve-10: shirt number -> the player's name (the dossier, Players)


class SheetIn(BaseModel):
    teams: dict[str, SheetTeamIn] = {}           # by kit slot: blue / yellow
    pose_crop: bool = False


def _check_sheet(body: SheetIn) -> list[str]:
    probs, roles = [], []
    for slot, t in body.teams.items():
        if slot not in SLOTS:
            probs.append(f"{slot!r}: the kit slots are {' and '.join(SLOTS)}")
            continue
        if t.role not in ("home", "visiting"):
            probs.append(f"{slot}: the team is home or visiting")
        roles.append(t.role)
        every = list(t.numbers) + list(t.subs)
        bad = sorted({n for n in every if not 0 <= n <= 99})
        if bad:
            probs.append(f"{slot}: shirt numbers are 0-99 (got {', '.join(map(str, bad))})")
        twice = sorted({n for n in every if every.count(n) > 1})
        if twice:
            probs.append(f"{slot}: {', '.join(f'#{n}' for n in twice)} typed twice")
        stray = sorted(k for k in t.names if not k.isdigit() or int(k) not in every)
        if stray:
            probs.append(f"{slot}: a name for {', '.join('#' + k for k in stray)}, which is not on the sheet")
        long = sorted(k for k, v in t.names.items() if len(v.strip()) > 80)
        if long:
            probs.append(f"{slot}: the name of {', '.join('#' + k for k in long)} is longer than 80 characters")
    if len(roles) != len(set(roles)):
        probs.append("one home team and one visiting team")
    return probs


def _hue_hex(bands) -> str | None:
    """A kit slot's swatch from its hue bands (0-180, wraparound red = two bands): the circular mean hue."""
    import colorsys
    import math
    pts = []
    for b in bands or []:
        if isinstance(b, (list, tuple)) and len(b) == 2:
            lo, hi = float(b[0]), float(b[1])
            pts.append(((lo + hi) / 2, max(hi - lo, 1.0)))
    if not pts:
        return None
    x = sum(w * math.cos(math.radians(h * 2)) for h, w in pts)
    y = sum(w * math.sin(math.radians(h * 2)) for h, w in pts)
    hue = (math.degrees(math.atan2(y, x)) % 360) / 360
    r, g, b = colorsys.hsv_to_rgb(hue, 0.7, 0.85)
    return f"#{int(r * 255):02X}{int(g * 255):02X}{int(b * 255):02X}"


def _slot_hints(kits: dict | None) -> dict:
    """How each kit slot looks, for the pop-up: the shirt model's light / dark kit, else the hue bands' colour."""
    out = {s: {"slot": s, "letter": s[0], "hex": SLOT_DEFAULT_HEX[s], "kit": ""} for s in SLOTS}
    shirt = (kits or {}).get("shirt") or {}
    if shirt:
        for side, hexv, word in (("bright", "#F2F2F2", "the light kit"), ("dark", "#1A1A1A", "the dark kit")):
            s = shirt.get(side)
            if s in out:
                out[s].update(hex=hexv, kit=word)
        return out
    for s in SLOTS:
        v = ((kits or {}).get("hue_ranges") or {}).get(s)
        hx = _hue_hex(v.get("hue") if isinstance(v, dict) else v) if v else None
        if hx:
            out[s].update(hex=hx, kit="from the kit colours")
    return out


def _sheet_view(s: Session, g: models.Game) -> dict:
    return {"game": g.slug, "team_sheet": g.team_sheet, "pose_crop": bool(g.pose_crop),
            "used": runs.sheet_used(g.team_sheet), "hash": runs.sheet_hash(g.team_sheet, bool(g.pose_crop)),
            "slots": _slot_hints(g.kits), "home_team": g.home_team, "away_team": g.away_team}


@router.get("/{slug}/team-sheet")
def get_team_sheet(slug: str, _=Depends(require_session), s: Session = Depends(get_db)):
    return _sheet_view(s, runs.home(s, game_by_slug(s, slug)))


@router.put("/{slug}/team-sheet")
def put_team_sheet(slug: str, body: SheetIn, cs=Depends(require_session), s: Session = Depends(get_db)):
    """This game's team sheet: each team's shirt numbers, typed by the operator, by kit slot (Home -> a slot, Visiting
    -> the other). A team left blank is never used. It goes into every run's bundle at the cut, where the pipeline's
    step 9b3 turns a read that is not on the shirt's team sheet (21 for a 2) into the sheet's number. pose_crop =
    read numbers from the pose-guided torso crop (the crop the reader was trained on)."""
    g = runs.home(s, game_by_slug(s, slug))
    probs = _check_sheet(body)
    if probs:
        raise HTTPException(400, "; ".join(probs))
    teams = {slot: {"role": t.role, "name": (t.name or "").strip() or None,
                    "numbers": sorted(set(t.numbers)), "subs": sorted(set(t.subs)),
                    **({"names": {str(int(k)): v.strip() for k, v in sorted(t.names.items(), key=lambda kv: int(kv[0]))
                                  if v.strip()}} if any(v.strip() for v in t.names.values()) else {})}
             for slot, t in sorted(body.teams.items())}
    g.team_sheet = {"teams": teams} if any(t["numbers"] or t["subs"] or t["name"] for t in teams.values()) else None
    g.pose_crop = bool(body.pose_crop)
    audit(s, cs, "game.team_sheet", entity="game", entity_id=g.id, game_id=g.id,
          details={"teams": {k: {"role": v["role"], "numbers": len(v["numbers"]), "subs": len(v["subs"])}
                             for k, v in teams.items()},
                   "pose_crop": g.pose_crop, "hash": runs.sheet_hash(g.team_sheet, g.pose_crop)})
    return _sheet_view(s, g)


# -- the Check + the verdict ------------------------------------------------------------------

def _judge_window(w: models.Window, unit: models.Unit | None) -> dict:
    """The window's Check (check.judge_window: 'missing' after the grace, review of CV c3c9d65)."""
    return check.judge_window(w.metrics, unit.state if unit else None, unit.ended_at if unit else None, models.now())


def _check_view(s: Session, g: models.Game) -> dict:
    wins = s.query(models.Window).filter_by(game_id=g.id, match=g.slug).order_by(models.Window.idx).all()
    units = {(u.window, u.kind): u for u in s.query(models.Unit).join(models.Run, models.Run.id == models.Unit.run_id)
             .filter(models.Unit.game_id == g.id, models.Run.match == g.slug, models.Run.kind == "process")}
    rows = []
    for w in wins:
        u = units.get((w.name, "fusion"))
        rows.append({"window": w.name, "half": w.half, "fusion": u.state if u else None, "metrics": w.metrics,
                     **_judge_window(w, u)})
    done = bool(rows) and all(r["fusion"] == "done" for r in rows)
    return {"windows": rows, "verdict": g.verdict, "thresholds": check.THRESHOLDS, "role": g.role,
            "all_processed": done, "gate": g.role == "sample"}


@router.get("/{slug}/check")
def get_check(slug: str, _=Depends(require_session), s: Session = Depends(get_db)):
    return _check_view(s, game_by_slug(s, slug))


class VerdictIn(BaseModel):
    state: str                          # ok | no_go
    note: str | None = Field(default=None, max_length=4000)


@router.post("/{slug}/verdict")
def put_verdict(slug: str, body: VerdictIn, cs=Depends(require_session), s: Session = Depends(get_db)):
    """Your OK (or no-go) on a run, with the numbers frozen as they stood. A sample's OK opens 'process the rest'."""
    g = game_by_slug(s, slug)
    if not runs.is_run(g):
        raise HTTPException(409, "a verdict belongs to a run (a sample, the full game or a clip)")
    if body.state not in ("ok", "no_go"):
        raise HTTPException(400, "the verdict is ok or no_go")
    chk = _check_view(s, g)
    if body.state == "ok" and not chk["all_processed"]:
        raise HTTPException(409, "every window must finish processing before an OK")
    g.verdict = {"state": body.state, "by": cs.identity.arn, "name": cs.identity.name, "at": models.now().isoformat(),
                 "note": body.note, "numbers": {r["window"]: {"state": r["state"], "metrics": r["metrics"]} for r in chk["windows"]},
                 # the windows the OK was given without numbers (missing / pending / not collected), named, never silent
                 "unchecked": [r["window"] for r in chk["windows"] if not r["metrics"] or r["metrics"].get("error")]}
    audit(s, cs, "game.verdict", entity="game", entity_id=g.id, game_id=g.parent_id or g.id,
          details={"run": g.slug, "state": body.state, "note": body.note})
    return {"verdict": g.verdict}
