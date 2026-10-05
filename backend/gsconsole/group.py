"""Group games made before runs existed under one game (the 5 Oct design) -- e.g. the Sep-19 history:

    python scripts/group_games.py --name "Cobham 19 Sep" --slug cob19 --kind full \\
        --run c19:full --run smp:sample --run smk:sample --run smk2:sample --ok smp

Adds ONE row (the game) and sets parent + role on the runs; moves and deletes nothing, so their footage, calibration,
units, review marks and deliveries stay exactly where they are (a run reads its game's footage and calibration only
when the game holds some). Dry run by default; --write applies it. Run it again and it does nothing new.
"""
from __future__ import annotations

import argparse
import os
import re

from . import config, db, models

ACTOR = "group script"


def plan(s, name: str, slug: str, kind: str, pairs: list[tuple[str, str]], ok: list[str]) -> tuple[list[str], dict]:
    """(lines describing what --write would do, the changes) -- raises ValueError on anything inconsistent."""
    if not re.fullmatch(r"[a-z][a-z0-9]{1,8}", slug):
        raise ValueError("the game's short id is 2-9 lowercase letters and digits, starting with a letter")
    if kind not in ("full", "clip"):
        raise ValueError("kind is full or clip")
    lines, rows = [], []
    game = s.query(models.Game).filter_by(slug=slug).one_or_none()
    if game and game.role != "game":
        raise ValueError(f"{slug} exists and is not a game holding runs -- pick another short id")
    lines.append(f"game {slug} '{name}' ({kind}): " + ("exists" if game else "to be added"))
    for run_slug, role in pairs:
        if role not in ("sample", "full", "clip"):
            raise ValueError(f"{run_slug}: role is sample, full or clip")
        r = s.query(models.Game).filter_by(slug=run_slug).one_or_none()
        if not r:
            raise ValueError(f"{run_slug}: no such game in this database")
        if r.role == "game":
            raise ValueError(f"{run_slug} is itself a game holding runs")
        if r.parent_id and (not game or r.parent_id != game.id):
            raise ValueError(f"{run_slug} already belongs to another game")
        same = game is not None and r.parent_id == game.id and r.role == role
        lines.append(f"  {run_slug} -> {role}" + (" (already)" if same else ""))
        rows.append((r, role, same))
    for o in ok:
        if o not in {p[0] for p in pairs}:
            raise ValueError(f"--ok {o}: not one of the runs")
        lines.append(f"  {o}: OK recorded (the full game was cut around it)")
    return lines, {"game": game, "rows": rows}


def apply(s, name, slug, kind, changes, ok: list[str]) -> models.Game:
    game = changes["game"]
    rows = changes["rows"]
    if not game:
        first = rows[0][0]
        game = models.Game(slug=slug, name=name, role="game", kind=kind, environment_id=first.environment_id,
                           played_on=first.played_on, venue=first.venue, home_team=first.home_team,
                           away_team=first.away_team, stage="runs", created_by=ACTOR)
        s.add(game)
        s.flush()
    for r, role, same in rows:
        if not same:
            r.parent_id, r.role = game.id, role
    for r, role, _ in rows:
        if r.slug in ok and (r.verdict or {}).get("state") != "ok":
            r.verdict = {"state": "ok", "by": ACTOR, "name": ACTOR, "at": models.now().isoformat(),
                         "note": "recorded when grouped: the full game was cut around this sample", "numbers": {}}
    s.add(models.AuditLog(actor=ACTOR, action="game.group", entity="game", entity_id=str(game.id), game_id=game.id,
                          details={"runs": {r.slug: role for r, role, _ in rows}, "ok": ok}))
    return game


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=os.environ.get("CONSOLE_DATABASE_URL"), help="connection string (or CONSOLE_DATABASE_URL)")
    ap.add_argument("--schema", default=os.environ.get("CONSOLE_DB_SCHEMA", ""), help="the console's schema (or CONSOLE_DB_SCHEMA)")
    ap.add_argument("--name", required=True, help="the game's name, e.g. 'Cobham 19 Sep'")
    ap.add_argument("--slug", required=True, help="the game's short id (2-9 characters)")
    ap.add_argument("--kind", default="full", help="full or clip")
    ap.add_argument("--run", action="append", default=[], help="<existing short id>:<sample|full|clip>, repeatable")
    ap.add_argument("--ok", action="append", default=[], help="a run to record as OK'd (a sample the full game was cut around)")
    ap.add_argument("--write", action="store_true", help="apply it (default: show what it would do)")
    a = ap.parse_args(argv)
    if not a.db:
        print("give --db or set CONSOLE_DATABASE_URL")
        return 2
    os.environ["CONSOLE_DATABASE_URL"] = a.db
    try:
        os.environ["CONSOLE_DB_SCHEMA"] = config.check_schema(a.schema) or ""
    except ValueError as ex:
        print(f"--schema: {ex}")
        return 2
    pairs = []
    for spec in a.run:
        if ":" not in spec:
            print(f"--run {spec!r}: expected <short id>:<role>")
            return 2
        pairs.append(tuple(spec.split(":", 1)))
    if not pairs:
        print("name at least one --run")
        return 2
    db.reset()
    print("database:", config.redact_db_url(config.normalize_db_url(a.db)), "schema", a.schema or "public", "->", db.migrate())
    with db.session() as s:
        try:
            lines, changes = plan(s, a.name, a.slug, a.kind, pairs, a.ok)
        except ValueError as ex:
            print(ex)
            return 2
        print("\n".join(lines))
        if not a.write:
            print("\ndry run -- nothing changed; add --write to apply")
            return 0
        g = apply(s, a.name, a.slug, a.kind, changes, a.ok)
        print(f"\ngrouped under game {g.slug} (id {g.id})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
