"""Games hold runs (the 5 Oct design): a GAME owns the footage, the calibration and the kit colours; each RUN is
its own S3 match (a sample, the full game cut around it, or a clip) and owns its marks, plan, units, review and
delivery -- so every per-match screen keeps working on a run exactly as it did on a game.

A game made before runs existed (role NULL) is its own footage, calibration and run. A run grouped under a game
later (the Sep-19 history) keeps reading its own footage and calibration until the game holds some: every read
here asks the game first and falls back to the run.
"""
from __future__ import annotations

import hashlib
import json
import re

from sqlalchemy.orm import Session

from .. import models

RUN_ROLES = ("sample", "full", "clip")
SUFFIX = {"sample": "s", "full": "f", "clip": "c"}
SLUG_RE = re.compile(r"[a-z][a-z0-9]{1,11}")


def is_run(g: models.Game) -> bool:
    return g.role in RUN_ROLES


def is_game(g: models.Game) -> bool:
    return g.role == "game"


def parent(s: Session, g: models.Game) -> models.Game | None:
    return s.get(models.Game, g.parent_id) if g.parent_id else None


def home(s: Session, g: models.Game) -> models.Game:
    """The game that holds footage, calibration and kits for g (g itself unless g is a run under a game)."""
    return parent(s, g) or g


def runs_of(s: Session, g: models.Game, role: str | None = None) -> list[models.Game]:
    q = s.query(models.Game).filter(models.Game.parent_id == g.id, models.Game.archived.is_(False))
    if role:
        q = q.filter(models.Game.role == role)
    return q.order_by(models.Game.id).all()


def _active_source(s: Session, g: models.Game) -> models.Source | None:
    return s.query(models.Source).filter_by(game_id=g.id, active=True).order_by(models.Source.id.desc()).first()


def _active_calibration(s: Session, g: models.Game, ready: bool) -> models.Calibration | None:
    q = s.query(models.Calibration).filter_by(game_id=g.id, active=True)
    if ready:
        q = q.filter_by(state="ready")
    return q.order_by(models.Calibration.id.desc()).first()


def source_of(s: Session, g: models.Game) -> models.Source | None:
    h = home(s, g)
    return _active_source(s, h) or (_active_source(s, g) if h is not g else None)


def calibration_of(s: Session, g: models.Game, ready: bool = False) -> models.Calibration | None:
    h = home(s, g)
    return _active_calibration(s, h, ready) or (_active_calibration(s, g, ready) if h is not g else None)


def _holder(s: Session, g: models.Game, table) -> models.Game:
    h = home(s, g)
    if h is g:
        return g
    has = lambda x: s.query(table).filter_by(game_id=x.id).first() is not None   # noqa: E731
    return h if has(h) or not has(g) else g


def calibration_holder(s: Session, g: models.Game) -> models.Game:
    """Whose calibration page this is: the game -- unless the game holds none and the run holds its own (a run
    grouped under a game after it was calibrated, e.g. the imported c19)."""
    return _holder(s, g, models.Calibration)


def source_holder(s: Session, g: models.Game) -> models.Game:
    return _holder(s, g, models.Source)


def drive_status(s: Session, g: models.Game, env, sess, auth: str = "", folder: str = "") -> dict:
    """Can the next box reach Drive, as far as the console can tell without reading a secret (sources.drive_check).
    `auth` + `folder` = a route not connected yet (the Source tab's existing-token form)."""
    from . import sources
    row = source_of(s, g)
    if not auth and (row is None or row.kind != "drive"):
        return {"state": "none", "steps": [], "refresh": []}
    auth = auth or row.auth
    h = source_holder(s, g)
    last = (s.query(models.Run).filter(models.Run.game_id.in_({g.id, h.id}), models.Run.kind.in_(("ingest", "sample")))
            .order_by(models.Run.id.desc()).first())
    refused = bool(last and (last.params or {}).get("drive_refused"))
    return sources.drive_check(auth, written=sources.token_written(sess, env.region) if auth == "legacy_ssm" else None,
                               refused_at=(last.ended_at or last.started_at) if refused else None,
                               connected_at=row.created_at if row else None, region=env.region, profile=env.aws_profile,
                               folder=folder or (row.drive_root_folder_id if row else "") or "",
                               remote=(row.drive_remote if row else "") or "gdrive", identity=row.identity if row else None,
                               edge=g.role == "edge")


def kits_of(s: Session, g: models.Game) -> tuple[dict | None, list]:
    """This game's kit colours (kits.json) and keeper specs; (None, []) when none were set -- the bundle then keeps
    whatever the calibration carried, exactly as before runs existed."""
    h = home(s, g)
    return h.kits, list(h.keepers or [])


def kits_hash(kits: dict | None, keepers: list) -> str | None:
    if kits is None and not keepers:
        return None
    return hashlib.sha256(json.dumps({"kits": kits, "keepers": sorted(keepers)}, sort_keys=True).encode()).hexdigest()[:12]


def sheet_of(s: Session, g: models.Game) -> tuple[dict | None, bool]:
    """This game's team sheet ({"teams": {slot: {...}}}, None when none was entered) and its reader choice (the
    pose-guided crop). Both go into every run's bundle at the cut (calib/team_sheet.json, rig key pose_crop)."""
    h = home(s, g)
    return h.team_sheet, bool(h.pose_crop)


def sheet_used(sheet: dict | None) -> dict | None:
    """The part of a sheet the pipeline uses: the teams that have numbers (a blank team is never folded)."""
    teams = {slot: t for slot, t in ((sheet or {}).get("teams") or {}).items()
             if (t.get("numbers") or t.get("subs"))}
    return {"teams": teams} if teams else None


def sheet_hash(sheet: dict | None, pose_crop: bool) -> str | None:
    """What the reads depend on: the numbers (and the reader) -- never the players' names (eve-10: adding names must
    not make a full run refuse its sample)."""
    used = sheet_used(sheet)
    if used is not None:
        used = {"teams": {s: {k: v for k, v in tm.items() if k != "names"} for s, tm in used["teams"].items()}}
    if used is None and not pose_crop:
        return None
    return hashlib.sha256(json.dumps({"sheet": used, "pose_crop": bool(pose_crop)}, sort_keys=True).encode()).hexdigest()[:12]


def next_run_slug(s: Session, g: models.Game, role: str) -> str:
    """<game slug><s|f|c><n>: unique, within the 12-character S3 match-id rule. A full run has no number."""
    base = g.slug + SUFFIX[role]
    if role == "full":
        cands = [base]
    else:
        cands = [f"{base}{n}" for n in range(1, 100)]
    for c in cands:
        if len(c) <= 12 and SLUG_RE.fullmatch(c) and not s.query(models.Game).filter_by(slug=c).first():
            return c
    raise ValueError(f"no free run id under {g.slug} (game ids for new games are at most 9 characters)")


def sample_ok(s: Session, g: models.Game) -> models.Game | None:
    """The game's sample the operator OK'd (the newest), else None -- the full run waits for it."""
    for r in reversed(runs_of(s, g, "sample")):
        if (r.verdict or {}).get("state") == "ok":
            return r
    return None
