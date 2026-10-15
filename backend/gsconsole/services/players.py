"""THE PLAYERS PANEL (eve-10, 13 Oct 2026; user: "build the Players panel in the Console. In addition to give the option
to download, a good GUI with the stats showing up would be great").

Per run: each part's NEWEST data zip in the hub (the Verify tab's own pick, fetch_clip.latest_zip). Every zip built
since CV 6a690da carries players/ (CV pipeline/player_data.py: one JSON per identified player + index.json +
PLAYER_DATA_GUIDE.md); an older zip gets the same files built HERE from its own global.csv / possession / events by
the same CV code, with the game's team sheet (numbers on the sheet only, a team with none = no players), cached on
the data volume per zip name. Nothing is written to the hub.

view()      -> the parts + one row per player (team + number) summed over the parts
detail()    -> one player's documents per part (heatmap, events, passes, a 1 Hz path) + the summed row
file_bytes() / player_zip() / all_zip() -> the downloads (the JSON as shipped, a player's parts, every part)
"""
from __future__ import annotations

import io
import json
import shutil
import tempfile
import threading
import zipfile
from pathlib import Path

from .. import config, cv, models

MEMBERS = ("meta.json", "global.csv", "global_smooth.csv", "global_players.csv", "possession/poss_players.csv",
           "possession/poss_passes.csv", "events/events.csv")
SUM_KEYS = ("seconds_tracked", "distance_m", "high_speed_running_m", "sprints", "possession_s", "passes_made",
            "passes_received", "shots", "goals", "assists", "crucial_passes", "turnovers_won", "turnovers_lost")
PATH_EVERY = 5                      # the track ships at 5 Hz; the panel draws 1 Hz
# THE MATCH STATS (15 Oct 2026, user: "one section on events and the above details" -- Players tab, the hidden ones
# greyed, shots at the app's tier with the rest in brackets): players/stats.json when the zip carries it (CV 5add431),
# else CV's player_data.stats over these members of the zip
STATS_MEMBERS = ("meta.json", "global_players.csv", "possession/poss_players.csv", "possession/poss_passes.csv",
                 "events/events.csv", "events/events_meta.json")
_DOCS: dict = {}                    # (match, zip name) -> part docs
_LOCK = threading.Lock()


class PlayersError(ValueError):
    """One line the operator acts on."""


def root() -> Path:
    p = config.data_dir() / "players"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _sheet(s, game: models.Game) -> dict | None:
    from . import runs
    sheet, _pose = runs.sheet_of(s, game)
    return sheet


def sheet_names(sheet: dict | None) -> dict:
    """{(slot, number): name} from the game's team sheet (eve-10: the pop-up's player names)."""
    out = {}
    for slot, tm in ((sheet or {}).get("teams") or {}).items():
        for k, v in ((tm or {}).get("names") or {}).items():
            if str(k).isdigit() and str(v).strip():
                out[(slot, int(k))] = str(v).strip()
    return out


def sheet_team_names(sheet: dict | None) -> dict:
    return {slot: (tm or {}).get("name") or "" for slot, tm in ((sheet or {}).get("teams") or {}).items()}


def _zip_json(z: zipfile.ZipFile, have: set, name: str) -> dict:
    if name not in have:
        return {}
    try:
        return json.loads(z.read(name).decode("utf-8-sig"))
    except ValueError:
        return {}


def _read_players_dir(d: Path) -> dict:
    ix = json.loads((d / "index.json").read_text(encoding="utf-8"))
    files = {}
    for p in ix.get("players") or []:
        name = Path(p["file"]).name
        files[name] = json.loads((d / name).read_text(encoding="utf-8"))
    return {"index": ix, "files": files}


def part(store, match: str, phase: str, sheet: dict | None) -> dict:
    """{phase, status (ok | missing | none), message, key, name, version, source (zip | built), index, files}."""
    from . import events as ev
    fc = cv.mod("fetch_clip")
    out = {"phase": phase, "status": "missing", "message": "", "key": None, "name": None, "version": None,
           "source": None, "index": None, "files": {}}
    try:
        key = fc.latest_zip(store, match, phase)
    except FileNotFoundError:
        out["message"] = f"no {match}_{phase} data zip in the hub yet"
        return out
    name = Path(key).name
    out.update(key=key, name=name, version=ev._zip_version(key))
    with _LOCK:
        hit = _DOCS.get((match, name))
    if hit is None:
        zpath = ev.zip_local(store, match, key)
        with zipfile.ZipFile(zpath) as z:
            have = set(z.namelist())
            zmeta = {"meta": _zip_json(z, have, "meta.json"), "events_meta": _zip_json(z, have, "events/events_meta.json")}
            if "players/index.json" in have:
                tmp = Path(tempfile.mkdtemp(prefix="players_"))
                try:
                    for m in have:
                        if m.startswith("players/") and m.endswith(".json"):
                            z.extract(m, tmp)
                    hit = {**_read_players_dir(tmp / "players"), "source": "zip"}
                finally:
                    shutil.rmtree(tmp, ignore_errors=True)
            else:
                hit = _build(z, have, match, name, sheet)
            hit = {**hit, **zmeta, "stats": _stats(z, have, name, sheet)}
        with _LOCK:
            _DOCS[(match, name)] = hit
    out.update(source=hit["source"], index=hit["index"], files=hit["files"], meta=hit.get("meta") or {},
               events_meta=hit.get("events_meta") or {}, stats=hit.get("stats"))
    out["status"] = "ok" if hit["files"] else "none"
    if not hit["files"]:
        out["message"] = "no identified player in this part"
    return out


def _stats(z: zipfile.ZipFile, have: set, name: str, sheet: dict | None) -> dict | None:
    """The part's match stats: the zip's players/stats.json, else worked out by CV from the zip's possession + events
    files (a zip built before CV 5add431). None when the CV checkout has no player_data.stats yet."""
    if "players/stats.json" in have:
        return _zip_json(z, have, "players/stats.json") or None
    pdm = cv.mod("player_data")
    if not hasattr(pdm, "stats") or "meta.json" not in have:
        return None
    tmp = Path(tempfile.mkdtemp(prefix="stats_"))
    try:
        for m in STATS_MEMBERS:
            if m in have:
                z.extract(m, tmp)
        meta = json.loads((tmp / "meta.json").read_text(encoding="utf-8-sig"))
        return pdm.stats(tmp, meta, sheet)
    except (OSError, ValueError, KeyError) as e:
        raise PlayersError(f"{name}: the match stats could not be worked out ({e})") from e
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _build(z: zipfile.ZipFile, have: set, match: str, name: str, sheet: dict | None) -> dict:
    """An older zip: players/ built from its own files by CV's player_data, cached under root()/<match>/<zip>."""
    cache = root() / match / Path(name).stem
    if (cache / "index.json").exists():
        return {**_read_players_dir(cache), "source": "built"}
    pdm = cv.mod("player_data")
    tmp = Path(tempfile.mkdtemp(prefix="players_build_"))
    try:
        for m in MEMBERS:
            if m in have:
                z.extract(m, tmp)
        if not (tmp / "meta.json").exists() or not (tmp / "global.csv").exists():
            raise PlayersError(f"{name} has no meta.json / global.csv -- not a delivery zip")
        meta = json.loads((tmp / "meta.json").read_text(encoding="utf-8-sig"))
        files = pdm.write(tmp, meta, sheet)
        if not files:
            return {"index": {"players": []}, "files": {}, "source": "built"}
        part_dir = cache.with_name(cache.name + ".tmp")
        shutil.rmtree(part_dir, ignore_errors=True)
        shutil.copytree(tmp / "players", part_dir)
        shutil.rmtree(cache, ignore_errors=True)
        part_dir.rename(cache)
        return {**_read_players_dir(cache), "source": "built"}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _row(doc: dict) -> dict:
    p, ph, po, es = doc["player"], doc["physical"], doc["possession"], doc["events_summary"]
    return {"seconds_tracked": doc["coverage"]["seconds_tracked"], "distance_m": ph["distance_m"],
            "top_speed_kmh": ph["top_speed_kmh"], "high_speed_running_m": ph["high_speed_running_m"],
            "sprints": ph["sprints"], "possession_s": po["seconds"], "passes_made": po["passes_made"],
            "passes_received": po["passes_received"], "shots": es["shots"], "goals": es["goals"],
            "assists": es["assists"], "crucial_passes": es["crucial_passes"],
            "turnovers_won": es["turnovers_won"], "turnovers_lost": es["turnovers_lost"],
            "bands": ph.get("distance_by_speed_m") or {}}


def _merge(rows: list) -> dict:
    out = {k: 0 for k in SUM_KEYS}
    out["top_speed_kmh"] = 0.0
    bands: dict = {}
    for r in rows:
        for k in SUM_KEYS:
            out[k] += r[k]
        out["top_speed_kmh"] = max(out["top_speed_kmh"], r["top_speed_kmh"])
        for b, v in r["bands"].items():
            bands[b] = bands.get(b, 0.0) + v
    out["bands"] = bands
    out["distance_m"] = round(out["distance_m"], 1)
    out["seconds_tracked"] = round(out["seconds_tracked"], 1)
    out["possession_s"] = round(out["possession_s"], 1)
    out["high_speed_running_m"] = round(out["high_speed_running_m"], 1)
    return out


def _labelled(s, game, plans):
    from . import events as ev
    from . import slices
    role = slices.effective_role(s, game, plans)
    return [(ph, slices.part_label(role, ph)[0]) for ph in ev.phases(plans)]


def _parts(s, game, store, plans) -> list:
    sheet = _sheet(s, game)
    out = []
    for ph, label in _labelled(s, game, plans):
        p = part(store, game.slug, ph, sheet)
        p["label"] = label
        out.append(p)
    return out


def view(s, game: models.Game, store, plans: list) -> dict:
    parts = _parts(s, game, store, plans)
    sheet = _sheet(s, game)
    names, tnames = sheet_names(sheet), sheet_team_names(sheet)
    players: dict = {}
    teams: dict = {}
    for p in parts:
        for fn, doc in p["files"].items():
            pl = doc["player"]
            k = (pl["team"], int(pl["number"]))
            e = players.setdefault(k, {"team": pl["team"], "number": int(pl["number"]),
                                       "name": pl.get("name") or names.get(k, ""),
                                       "team_name": pl.get("team_name") or tnames.get(pl["team"], ""),
                                       "colour": pl.get("colour") or "", "parts": {}, "_rows": []})
            e["name"] = e["name"] or pl.get("name") or ""
            e["parts"][p["phase"]] = {**_row(doc), "file": fn}
            e["_rows"].append(_row(doc))
            teams.setdefault(pl["team"], {"name": pl.get("team_name") or tnames.get(pl["team"], ""),
                                          "colour": pl.get("colour") or ""})
    rows = []
    for k in sorted(players, key=lambda k: (k[0], k[1])):
        e = players.pop(k)
        e["match"] = _merge(e.pop("_rows"))
        rows.append(e)
    shown = next((p.get("meta") or {} for p in parts if p.get("meta")), {})
    sides = {t: {"name": tnames.get(t, ""), "colour": (shown.get("team_display") or {}).get(t, "")}
             for t in ("blue", "yellow")}
    return {"match": game.slug, "teams": teams, "sides": sides,
            "parts": [{"phase": p["phase"], "label": p["label"], "status": p["status"], "message": p["message"],
                       "zip": {"name": p["name"], "version": p["version"]} if p["name"] else None,
                       "source": p["source"], "count": len(p["files"]), "stats": p.get("stats")} for p in parts],
            "players": rows}


def _find(parts: list, team: str, number: int) -> list:
    out = []
    for p in parts:
        for fn, doc in p["files"].items():
            if doc["player"]["team"] == team and int(doc["player"]["number"]) == int(number):
                out.append((p, fn, doc))
    return out


def detail(s, game: models.Game, store, plans: list, team: str, number: int) -> dict:
    parts = _parts(s, game, store, plans)
    hits = _find(parts, team, number)
    if not hits:
        raise LookupError(f"no {team} #{number} in this run's data")
    per = []
    for p, fn, doc in hits:
        t = doc.get("track") or {}
        per.append({"phase": p["phase"], "label": p["label"], "file": fn, "zip": p["name"],
                    "row": _row(doc), "coverage": doc["coverage"], "physical": doc["physical"],
                    "possession": doc["possession"], "events_summary": doc["events_summary"],
                    "events": doc["events"], "heatmap": doc["heatmap"], "fps": doc["match"]["fps"],
                    "pitch": doc["match"]["pitch_dims_m"],
                    "path": {"x": (t.get("x") or [])[::PATH_EVERY], "y": (t.get("y") or [])[::PATH_EVERY],
                             "f": (t.get("frame") or [])[::PATH_EVERY]}})
    pl = hits[0][2]["player"]
    sheet = _sheet(s, game)
    name = pl.get("name") or sheet_names(sheet).get((pl["team"], int(pl["number"])), "")
    return {"player": {"team": pl["team"], "number": int(pl["number"]), "name": name,
                       "team_name": pl.get("team_name") or sheet_team_names(sheet).get(pl["team"], ""),
                       "colour": pl.get("colour") or ""},
            "match": _merge([x["row"] for x in per]), "parts": per}


def file_bytes(s, game, store, plans, phase: str, fname: str) -> tuple[str, bytes]:
    parts = _parts(s, game, store, plans)
    p = next((p for p in parts if p["phase"] == phase), None)
    if p is None or fname not in p["files"]:
        raise LookupError(f"no {fname} in {phase}'s data")
    return f"{game.slug}_{phase}_{fname}", json.dumps(p["files"][fname], indent=1).encode("utf-8")


def _guide() -> bytes | None:
    g = Path(cv.mod("player_data").GUIDE)
    return g.read_bytes() if g.exists() else None


def player_zip(s, game, store, plans, team: str, number: int) -> tuple[str, bytes]:
    parts = _parts(s, game, store, plans)
    hits = _find(parts, team, number)
    if not hits:
        raise LookupError(f"no {team} #{number} in this run's data")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for p, fn, doc in hits:
            z.writestr(f"{p['phase']}/{fn}", json.dumps(doc, indent=1))
        g = _guide()
        if g:
            z.writestr("PLAYER_DATA_GUIDE.md", g)
    return f"{game.slug}_{team}_{int(number):02d}.zip", buf.getvalue()


def all_zip(s, game, store, plans) -> tuple[str, bytes]:
    parts = _parts(s, game, store, plans)
    if not any(p["files"] for p in parts):
        raise LookupError("no identified player in this run's data")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for p in parts:
            if not p["files"]:
                continue
            z.writestr(f"{p['phase']}/index.json", json.dumps(p["index"], indent=1))
            for fn, doc in p["files"].items():
                z.writestr(f"{p['phase']}/{fn}", json.dumps(doc, indent=1))
        g = _guide()
        if g:
            z.writestr("PLAYER_DATA_GUIDE.md", g)
    return f"{game.slug}_players.zip", buf.getvalue()
