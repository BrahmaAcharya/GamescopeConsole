"""The games hierarchy in ONE round trip.

The user's ruling (27 Oct 2026): a screen answers in a fraction of a second, so the query brings the whole
hierarchy at one go -- never one question per game and per run. The dashboard used to issue 77 statements for one
game with four runs (each a round trip to RDS); this module issues ONE SELECT whose columns are the JSON arrays of
every table the journey overviews read (games, sources, calibrations, runs, phase marks, units, windows,
deliveries, review-mark counts, event verdicts), scoped to the games asked for. The rows come back as plain
objects (attribute access like the ORM rows, never attached to the session), and `journey` computes every overview
from them in memory.

Postgres aggregates with json_agg / json_build_object, SQLite (the tests) with json_group_array / json_object;
timestamps come back as ISO strings and are parsed to aware UTC datetimes, booleans to bool, JSON columns to their
values -- so the overviews read exactly what they read from the ORM rows.
"""
from __future__ import annotations

import datetime as dt
import json
from types import SimpleNamespace

from sqlalchemy import Boolean, func, literal_column, select
from sqlalchemy.orm import Session
from sqlalchemy.sql import sqltypes

from .. import models

G, R, U, W, D = models.Game, models.Run, models.Unit, models.Window, models.Delivery
S, C, M, V, RM = models.Source, models.Calibration, models.PhaseMark, models.EventVerdict, models.ReviewMark
GAME_COLUMNS = [c for c in G.__table__.columns if c.name != "plan"]       # plan.json is big: only its window count rides


class Row(SimpleNamespace):
    """One row of the snapshot: attribute access, plain values."""


def _dt(v):
    if v is None or isinstance(v, dt.datetime):
        return v
    t = dt.datetime.fromisoformat(str(v))
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def _json_rows(sel, dialect: str):
    """A SELECT -> (a scalar subquery of ONE JSON array of its rows as objects, the columns' types)."""
    sub = sel.subquery()
    pairs = []
    for c in sub.c:
        v = c
        if dialect != "postgresql" and isinstance(c.type, sqltypes.JSON):
            v = func.json(c)                      # SQLite keeps JSON as text: nest it, do not quote it
        pairs += [literal_column(f"'{c.name}'"), v]
    if dialect == "postgresql":
        agg = func.coalesce(func.json_agg(func.json_build_object(*pairs)), literal_column("'[]'::json"))
    else:
        agg = func.coalesce(func.json_group_array(func.json_object(*pairs)), literal_column("'[]'"))
    return select(agg).select_from(sub).scalar_subquery(), [(c.name, c.type) for c in sub.c]


def _rows(val, types) -> list[Row]:
    if val is None:
        return []
    if isinstance(val, (str, bytes)):
        val = json.loads(val)
    out = []
    for d in val:
        for name, typ in types:
            v = d.get(name)
            if v is None:
                continue
            if isinstance(typ, (sqltypes.DateTime, models.UTCDateTime)):
                d[name] = _dt(v)
            elif isinstance(typ, Boolean):
                d[name] = bool(v)
        out.append(Row(**d))
    return out


class Snapshot:
    """Every row the overviews need for a set of games, with the same lookups `services.runs` offers on a session."""

    def __init__(self, parts: dict[str, list[Row]]):
        self.games: dict[int, Row] = {g.id: g for g in parts["games"]}
        self._by_game: dict[str, dict[int, list[Row]]] = {}
        for name in ("sources", "calibrations", "runs", "marks", "units", "windows", "deliveries", "verdicts"):
            by: dict[int, list[Row]] = {}
            for r in sorted(parts[name], key=lambda r: r.id):
                by.setdefault(r.game_id, []).append(r)
            self._by_game[name] = by
        self.review_marks: dict[int, int] = {r.game_id: int(r.n) for r in parts["review_marks"]}

    # -- games ----------------------------------------------------------------------------------
    def game(self, gid: int) -> Row:
        return self.games[gid]

    def parents(self, include_archived: bool = False) -> list[Row]:
        """The top level (no parent), the dashboard's order: played_on newest first (unknown dates last), then id."""
        gs = [g for g in self.games.values() if g.parent_id is None and (include_archived or not g.archived)]
        return sorted(gs, key=lambda g: (g.played_on is not None, g.played_on or "", g.id), reverse=True)

    def children(self, g: Row, role: str | None = None) -> list[Row]:
        """runs.runs_of: the game's runs (never archived), by id."""
        return [r for r in sorted(self.games.values(), key=lambda x: x.id)
                if r.parent_id == g.id and not r.archived and (role is None or r.role == role)]

    def home(self, g: Row) -> Row:
        return self.games.get(g.parent_id) if g.parent_id else g

    def _of(self, name: str, g: Row) -> list[Row]:
        return self._by_game[name].get(g.id, [])

    def _active(self, name: str, g: Row, want_state: str | None = None) -> Row | None:
        rows = [r for r in self._of(name, g) if want_state is None or r.state == want_state]
        return rows[-1] if rows else None                 # the newest (ordered by id)

    def source_of(self, g: Row) -> Row | None:
        """runs.source_of: the game that holds footage first, then the run's own."""
        h = self.home(g) or g
        return self._active("sources", h) or (self._active("sources", g) if h is not g else None)

    def calibration_of(self, g: Row, ready: bool = False) -> Row | None:
        h = self.home(g) or g
        st = "ready" if ready else None
        return self._active("calibrations", h, st) or (self._active("calibrations", g, st) if h is not g else None)

    def sample_ok(self, g: Row) -> Row | None:
        for r in reversed(self.children(g, "sample")):
            if (r.verdict or {}).get("state") == "ok":
                return r
        return None

    # -- what a run holds -----------------------------------------------------------------------
    def runs(self, g: Row) -> list[Row]:
        return self._of("runs", g)

    def marks(self, g: Row) -> list[Row]:
        return self._of("marks", g)

    def unit_counts(self, g: Row) -> dict:
        out: dict[str, int] = {}
        for u in self._of("units", g):
            out[u.state] = out.get(u.state, 0) + 1
        return out

    def fusion_units(self, g: Row) -> dict[str, Row]:
        """window -> its fusion unit of the game's own processing run (the last by id wins, as the query did)."""
        return {u.window: u for u in self._of("units", g)
                if u.kind == "fusion" and u.run_kind == "process" and u.run_match == g.slug}

    def windows(self, g: Row) -> list[Row]:
        return [w for w in self._of("windows", g) if w.match == g.slug]

    def deliveries(self, g: Row) -> list[Row]:
        return self._of("deliveries", g)

    def review_mark_count(self, g: Row) -> int:
        return self.review_marks.get(g.id, 0)

    def verdicts(self, g: Row) -> list[Row]:
        return self._of("verdicts", g)


def load(s: Session, scope) -> Snapshot:
    """ONE statement: every table the overviews read, for the games `scope` (a WHERE on Game) selects."""
    dialect = s.bind.dialect.name                     # the session is made bound to the engine (db.session)
    ids = select(G.id).where(scope)
    # plan.json rides as two numbers only: its window count and its windows' halves (the Ship stage's halves)
    if dialect == "postgresql":
        n_windows = func.jsonb_array_length(G.plan["windows"])
        # the path must be a jsonpath, not a bound varchar (RDS, 27 Oct: "function jsonb_path_query_array(jsonb,
        # character varying) does not exist"); a constant of ours, so a typed literal is safe
        plan_halves = func.jsonb_path_query_array(G.plan, literal_column("'$.windows[*].half'::jsonpath"))
    else:
        n_windows = func.json_array_length(G.plan, "$.windows")
        each = func.json_each(G.plan, "$.windows").table_valued("value")
        plan_halves = select(func.json_group_array(func.json_extract(each.c.value, "$.half"))).scalar_subquery()
    parts = {
        "games": select(*GAME_COLUMNS, n_windows.label("n_windows"), plan_halves.label("plan_halves")).where(G.id.in_(ids)),
        "sources": select(S.id, S.game_id, S.kind, S.cams, S.tested_at).where(S.active.is_(True), S.game_id.in_(ids)),
        "calibrations": select(C.id, C.game_id, C.state, C.files, C.prep).where(C.active.is_(True), C.game_id.in_(ids)),
        "runs": select(R.id, R.game_id, R.kind, R.match, R.state,
                       R.params["mode"].as_string().label("mode"),
                       R.params["plan_only"].as_boolean().label("plan_only"),
                       R.progress["stage_name"].as_string().label("stage_name"),
                       R.progress["units"].as_integer().label("p_units"),          # an edge run's counts (twocam-23)
                       R.progress["done"].as_integer().label("p_done"),
                       R.progress["files"].as_integer().label("p_files"),               # a phone copy's (capture-2)
                       R.progress["files_done"].as_integer().label("p_files_done")).where(R.game_id.in_(ids)),
        "marks": select(M.id, M.game_id, M.mark, M.camera).where(M.superseded.is_(False), M.game_id.in_(ids)),
        "units": select(U.id, U.game_id, U.kind, U.state, U.window.label("window"), U.ended_at,
                        R.kind.label("run_kind"), R.match.label("run_match"))
        .join(R, R.id == U.run_id)
        .where(U.game_id.in_(ids), R.kind.in_(("process", "rerun")), U.kind.in_(("camera", "fusion"))),
        "windows": select(W.id, W.game_id, W.match, W.name, W.half, W.metrics).where(W.game_id.in_(ids)),
        "deliveries": select(D.id, D.game_id, D.half, D.state).where(D.game_id.in_(ids)),
        "review_marks": select(RM.game_id, func.count().label("n"))
        .where(RM.superseded.is_(False), RM.game_id.in_(ids)).group_by(RM.game_id),
        "verdicts": select(V.id, V.game_id, V.applied_version).where(V.superseded.is_(False), V.game_id.in_(ids)),
    }
    built = {name: _json_rows(sel, dialect) for name, sel in parts.items()}
    stmt = select(*[expr.label(name) for name, (expr, _) in built.items()])
    row = s.execute(stmt).one()._mapping
    loaded = {name: _rows(row[name], types) for name, (_, types) in built.items()}
    for r in loaded["runs"]:                              # the overviews read these two dicts, not the whole JSON
        r.params = {"mode": r.mode, "plan_only": r.plan_only}
        r.progress = {"stage_name": r.stage_name, "units": r.p_units, "done": r.p_done}
    for g in loaded["games"]:
        h = g.plan_halves
        if isinstance(h, (str, bytes)):                   # SQLite hands the inner array back as text
            h = json.loads(h)
        g.plan_halves = [str(x)[:2] for x in (h or []) if x]
    return Snapshot(loaded)


def load_list(s: Session, include_archived: bool = False) -> Snapshot:
    """The dashboard: every game and run (archived ones too when asked; a run under a listed game always rides)."""
    if include_archived:
        return load(s, G.id.isnot(None))
    return load(s, G.archived.is_(False))


def load_for(s: Session, game: models.Game | Row) -> Snapshot:
    """One game: itself, its runs, and the game that holds its footage (a run's parent)."""
    gid = game.id
    scope = (G.id == gid) | (G.parent_id == gid)
    if game.parent_id:
        scope = scope | (G.id == game.parent_id)
    return load(s, scope)
