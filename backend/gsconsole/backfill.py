"""Backfill: load games that were processed before the console existed, from the files already on this machine.

Offline: no AWS call, no network -- it reads the match folder (match configs, rig.json, worker_aws.json, image.json, the
pulled plans + unit status/log files, the join reports, the cached delivery zips, the review marks file) and writes
rows. Re-running it replaces the imported rows of those games (games you created in the console are never touched).

    python scripts/backfill_processed.py --db "<connection string>" --folder D:\\Gamescope\\Cobham-19-Sep \
        [--fixture c19:h1=e31cd761-...] [--fixture c19:h2=bf5ea58c-...] [--receipts <dir with receipts_*.json>]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import zipfile
from pathlib import Path

from sqlalchemy.orm import Session

from . import config, db, models
from .services import sync

ACTOR = "backfill"
NAMES = {"c19": "Cobham 19 Sep, full match", "smp": "Cobham 19 Sep, sample windows", "smk": "Cobham 19 Sep, smoke test",
         "smk2": "Cobham 19 Sep, smoke test 2"}


class PulledStore:
    """get_bytes over the match folder's pulled tree: <m>/plan.json -> cloud/<m>/plan.json,
    <m>/units/<uid>/<name> -> cloud/<m>_units/<uid>/<name>."""

    def __init__(self, cloud: Path):
        self.cloud = cloud

    def _path(self, key: str) -> Path | None:
        m, _, rest = key.partition("/")
        if rest == "plan.json":
            return self.cloud / m / "plan.json"
        if rest.startswith("units/"):
            return self.cloud / f"{m}_units" / rest[len("units/"):]
        return None

    def get_bytes(self, key: str):
        p = self._path(key)
        return p.read_bytes() if p and p.is_file() else None

    def list(self, prefix: str) -> list:
        return []


def _load(p: Path):
    return json.loads(p.read_text(encoding="utf-8-sig")) if p.is_file() else None


def find_configs(folder: Path) -> dict:
    """{match id: (config path, config)} for every match_*.json in the folder."""
    out = {}
    for p in sorted(folder.glob("match_*.json")):
        c = _load(p)
        if c and c.get("match"):
            out[c["match"]] = (p, c)
    # the second smoke reused the smoke config under another id
    if "smk" in out and (folder / "cloud" / "smk2").is_dir() and "smk2" not in out:
        p, c = out["smk"]
        out["smk2"] = (p, {**c, "match": "smk2"})
    return out


class EnvChoice(Exception):
    """The games' environment cannot be chosen without the operator: the message says what exists."""


def resolve_environment(s: Session, folder: Path, name: str | None, pulls_root: str | None) -> tuple:
    """The environment the imported games belong to -> (env, what happened).

    An environment the operator set up in the console is ATTACHED and left as it is (its sign-in, its fleet
    fields, its SSH key choice); only an explicit --pulls-root is written. A new one is created only in a database
    with no environment at all, under a name the operator gave (5 Oct: the old upsert overwrote a configured
    environment from worker_aws.json, defaulted an SSH key pair onto it, and created a second, profile-signed
    environment whenever the name differed)."""
    envs = s.query(models.Environment).order_by(models.Environment.id).all()
    names = ", ".join(e.name for e in envs)
    if name:
        env = next((e for e in envs if e.name == name), None)
        if env is None and envs:
            raise EnvChoice(f"no environment called {name!r}; this database has: {names} -- pass one of those")
    elif len(envs) == 1:
        env = envs[0]
    elif envs:
        raise EnvChoice(f"this database has several environments ({names}) -- pass --env-name")
    else:
        raise EnvChoice("this database has no environment yet -- pass --env-name to create one from the match "
                        "folder's worker_aws.json (or set it up in the console first)")
    if env is not None:
        if pulls_root:
            env.pulls_root = pulls_root
        s.flush()
        return env, "attached (its settings untouched" + (", pulls folder set)" if pulls_root else ")")
    return upsert_environment(s, folder, name, pulls_root or str(folder / "cloud")), "created from worker_aws.json"


def upsert_environment(s: Session, folder: Path, name: str, pulls_root: str | None) -> models.Environment:
    """A NEW environment from the match folder's worker_aws.json + image.json (an empty database only)."""
    w = _load(folder / "worker_aws.json") or {}
    img = _load(folder / "image.json") or {}
    env = s.query(models.Environment).filter_by(name=name).one_or_none()
    if not env:
        env = models.Environment(name=name, auth_mode="profile", aws_profile="gamescope", created_by=ACTOR)
        s.add(env)
    store = w.get("store", "")
    if store.startswith("s3://"):
        b, _, pre = store[5:].partition("/")
        env.bucket, env.store_prefix = b, pre or "matches"
    env.region = w.get("region") or env.region or "us-east-1"
    q = w.get("queues") or {}
    env.queue_camera = q.get("camera") or env.queue_camera
    env.queue_fuse = q.get("fuse") or env.queue_fuse
    env.queue_dlq = q.get("dlq") or env.queue_dlq
    m = re.search(r"amazonaws\.com/(\d{12})/", q.get("camera", ""))
    if m:
        env.account_id = m.group(1)
    env.image_id = img.get("image_id") or env.image_id
    env.image_name = img.get("name") or env.image_name
    if pulls_root:
        env.pulls_root = pulls_root
    s.flush()
    return env


class ConsoleWork(Exception):
    """The game holds work done in the console; a re-import would delete it."""


CONSOLE_TABLES = (models.Run, models.ReviewMark, models.Delivery, models.PhaseMark, models.Calibration, models.Source)


def console_work(s: Session, g: models.Game) -> dict:
    """Rows of this game written by an operator in the console (their author is the signed-in AWS identity, an ARN;
    the backfill writes 'backfill' or the HITL page's author). 5 Oct: the wipe below deleted them all."""
    out = {}
    for tbl in CONSOLE_TABLES:
        n = s.query(tbl).filter(tbl.game_id == g.id, tbl.created_by.like("arn:%")).count()
        if n:
            out[tbl.__tablename__] = n
    return out


def wipe_imported(s: Session, g: models.Game):
    """Replace an imported game's rows. Refuses when the console has added work to it (never deletes that)."""
    work = console_work(s, g)
    if work:
        raise ConsoleWork(f"{g.slug}: the console has added work to this game ("
                          + ", ".join(f"{n} {t}" for t, n in work.items())
                          + ") -- not re-imported, nothing deleted")
    runs = [r.id for r in s.query(models.Run.id).filter_by(game_id=g.id)]
    units = [u.id for u in s.query(models.Unit.id).filter(models.Unit.run_id.in_(runs or [-1]))]
    s.query(models.StepRun).filter(models.StepRun.unit_id.in_(units or [-1])).delete(synchronize_session=False)
    for tbl in (models.Unit, models.Window, models.Run, models.PhaseMark, models.Calibration, models.ReviewMark,
                models.Artifact):
        s.query(tbl).filter_by(game_id=g.id).delete(synchronize_session=False)
    for d in s.query(models.Delivery).filter_by(game_id=g.id):
        s.query(models.DeliveryItem).filter_by(delivery_id=d.id).delete(synchronize_session=False)
        s.delete(d)
    for src in s.query(models.Source).filter_by(game_id=g.id):
        s.query(models.SourceFile).filter_by(source_id=src.id).delete(synchronize_session=False)
        s.delete(src)
    s.flush()


def import_match(s: Session, folder: Path, env: models.Environment, mid: str, cfg_path: Path, cfg: dict,
                 fixtures: dict, receipts_dir: Path | None, log=print) -> models.Game:
    cloud = folder / "cloud"
    plan = _load(cloud / mid / "plan.json")
    rig = _load(folder / "rig.json") or {}
    g = s.query(models.Game).filter_by(slug=mid).one_or_none()
    if g and not g.imported:
        raise SystemExit(f"{mid}: a game with that id was created in the console -- the backfill never overwrites it")
    if g:
        wipe_imported(s, g)
    else:
        g = models.Game(slug=mid, name=NAMES.get(mid, mid), imported=True, created_by=ACTOR)
        s.add(g)
    g.environment_id = env.id
    g.played_on = dt.date(2026, 9, 19) if "Cobham-19-Sep" in str(folder) else g.played_on
    g.venue = "Cobham" if "Cobham" in str(folder) else g.venue
    g.reference_camera = cfg.get("reference")
    g.cameras = sorted(cfg.get("cams", {}))
    g.done_matches = cfg.get("done") or None
    g.plan = plan
    g.notes = (cfg.get("_note") or "")[:4000] or None
    g.stage = "review" if plan else "plan"
    s.flush()
    # source + files (sizes are not on this machine -- Drive held them)
    drive = cfg.get("drive") or {}
    src = models.Source(game_id=g.id, kind="drive", auth="legacy_ssm", drive_root_folder_id=drive.get("root_folder_id"),
                        drive_remote=drive.get("remote", "gdrive"), secret_ref="ssm:/gamescope/rclone-conf",
                        cams={c: {"dir": v.get("dir", c), "chapters": v.get("chapters", [])} for c, v in cfg.get("cams", {}).items()},
                        destination_bucket=env.bucket, destination_prefix=f"{env.store_prefix}/{mid}/halves",
                        copy_originals=False, tested_at=None, created_by=ACTOR,
                        test_result={"imported": str(cfg_path)})
    s.add(src)
    s.flush()
    for cam, v in cfg.get("cams", {}).items():
        for i, ch in enumerate(v.get("chapters", [])):
            s.add(models.SourceFile(source_id=src.id, camera=cam, chapter_index=i, name=ch))
    # marks
    mk = cfg.get("marks") or {}
    cam = mk.get("camera")
    from .services.matchcfg import parse_time
    for half, keys in (("h1", ("ko1", "ht")), ("h2", ("ko2", "ft"))):
        for k, (ch, t) in zip(keys, mk.get(half, [])):
            s.add(models.PhaseMark(game_id=g.id, mark=k, camera=cam, chapter=ch, time_s=parse_time(t), created_by=ACTOR))
    # calibration (the rig the fleet ran)
    rk = (plan or {}).get("rig") or {}
    s.add(models.Calibration(game_id=g.id, state="ready", lock=cfg.get("lock"), rig_template=rig,
                             bundle_key=f"{env.store_prefix}/{rk['key']}" if rk.get("key") else None,
                             bundle_hash=rk.get("hash"), sample={"clip": "i00001", "start": {}, "imported": True},
                             created_by=ACTOR, checks=[{"key": "imported", "label": "Imported from the rig the fleet ran", "state": "ok", "detail": str(folder / "rig.json")}]))
    # runs
    t_plan = dt.datetime.fromtimestamp((cloud / mid / "plan.json").stat().st_mtime, dt.timezone.utc) if plan else None
    s.add(models.Run(game_id=g.id, kind="ingest", match=mid, label="Ingest (imported)", state="done" if plan else "failed",
                     params={"mode": "cut", "imported": True, "plan_pulled_at": t_plan.isoformat() if t_plan else None,
                             "match_config": {k: v for k, v in cfg.items() if not k.startswith("_")}},
                     created_by=ACTOR))
    if plan:
        run = models.Run(game_id=g.id, kind="process", match=mid, label="Processing (imported)", state="planned",
                         created_by=ACTOR)
        s.add(run)
        s.flush()
        summ = sync.sync_process(s, g, run, PulledStore(cloud), force_logs=True)
        log(f"  {mid}: {summ}")
        _data_units(s, g, run, folder, mid)
        if run.state == "planned" and summ.get("done", 0) == 0 and summ.get("running", 0) == 0:
            run.state = "done" if summ.get("units") else run.state
    _stats_and_artifacts(s, g, folder, mid)
    _deliveries(s, g, mid, fixtures, receipts_dir)
    _marks(s, g, folder, mid)
    s.add(models.AuditLog(actor=ACTOR, action="backfill.import", entity="game", entity_id=str(g.id), game_id=g.id,
                          details={"folder": str(folder), "config": str(cfg_path), "plan": bool(plan)}))
    return g


def _data_units(s: Session, g: models.Game, run: models.Run, folder: Path, mid: str):
    """c19's datasets were built by the delivery box (-DeliverMode data), not fleet data units: mark those units done
    from the zips cached on this machine."""
    cache = folder / "clips" / "_cache" / mid
    for u in s.query(models.Unit).filter_by(run_id=run.id, kind="data"):
        if u.state == "done":
            continue
        zips = sorted(cache.glob(f"{mid}_{u.window}_data_v*.zip")) if cache.is_dir() else []
        if zips:
            z = zips[-1]
            u.state = "done"
            u.zip_key = f"{mid}/delivery/zips/{z.name}"
            u.started_at = u.ended_at = None          # built on the delivery box; its timing is not on this machine
            u.error = None
            u.log_tail = "built by the delivery box (-DeliverMode data) -- imported from the cached zip"
    units = s.query(models.Unit).filter_by(run_id=run.id).all()
    if units and all(u.state == "done" for u in units):
        run.state = "done"
        run.ended_at = max((u.ended_at for u in units if u.ended_at), default=None)
        run.started_at = min((u.started_at for u in units if u.started_at), default=run.ended_at)


def _stats_and_artifacts(s: Session, g: models.Game, folder: Path, mid: str):
    stats = {}
    for jr in sorted((folder / "cloud" / f"{mid}_join").glob("*/join_report.json")):
        j = _load(jr) or {}
        stats.setdefault("join", {})[jr.parent.name] = {k: j.get(k) for k in ("players", "named", "unclaimed_rows", "frames")
                                                        if k in j}
        stats["join"][jr.parent.name]["conflicts"] = len(j.get("conflicts", []))
    cache = folder / "clips" / "_cache" / mid
    if cache.is_dir():
        for z in sorted(cache.glob("*.zip")):
            meta = {}
            try:
                with zipfile.ZipFile(z) as zf:
                    n = [x for x in zf.namelist() if x.endswith("meta.json")]
                    meta = json.loads(zf.read(n[0])) if n else {}
            except (zipfile.BadZipFile, ValueError, OSError):
                pass
            s.add(models.Artifact(game_id=g.id, kind="zip", key=f"{mid}/delivery/zips/{z.name}", size_bytes=z.stat().st_size,
                                  meta={k: meta.get(k) for k in ("half", "match_time", "duration_s", "numbered_identities",
                                                                 "world_version", "join", "master_frame_range")}))
            if meta.get("half"):
                stats.setdefault("datasets", {})[meta["half"]] = {"zip": z.name, "players": (meta.get("join") or {}).get("players"),
                                                                  "named": (meta.get("join") or {}).get("named"),
                                                                  "duration_s": meta.get("duration_s")}
        for v in sorted(cache.glob("*.mp4")):
            s.add(models.Artifact(game_id=g.id, kind="proxy", key=f"{mid}/delivery/proxies/{v.name}",
                                  size_bytes=v.stat().st_size, meta={"cached": True}))
    g.stats = stats or None


def _deliveries(s: Session, g: models.Game, mid: str, fixtures: dict, receipts_dir: Path | None):
    for half, fid in sorted((fixtures.get(mid) or {}).items()):
        rec = None
        if receipts_dir:
            rec = _load(receipts_dir / f"receipts_{fid}.json")
        d = models.Delivery(game_id=g.id, half=half, fixture_id=fid, state="done" if rec else "unknown",
                            created_by=ACTOR)
        s.add(d)
        s.flush()
        done = (rec or {}).get("done", {})
        for k, v in done.items():
            kind, _, name = k.partition(":")
            s.add(models.DeliveryItem(delivery_id=d.id, kind=kind, name=name, state="confirmed", receipt=v))
        if rec and not any(k.startswith("zip:") for k in done):
            d.state = "unconfirmed"


def _marks(s: Session, g: models.Game, folder: Path, mid: str):
    p = folder / "scrub" / "hitl" / f"{mid}_marks.json"
    d = _load(p)
    if not d:
        return
    for m in d.get("marks", []):
        at = None
        try:
            at = dt.datetime.fromisoformat(m.get("at")) if m.get("at") else None
        except ValueError:
            pass
        row = models.ReviewMark(game_id=g.id, match=m.get("match") or mid, card=str(m.get("card")), piece=str(m.get("piece", 0)),
                                kind=m.get("kind"), verdict=m.get("verdict", "number"), team=m.get("team") or None,
                                number=m.get("number") or None, window=m.get("window"), camera=m.get("cam"),
                                track_id=m.get("track_id"), native_frame=m.get("native_frame"),
                                half_frame=m.get("half_frame"), master_frame=m.get("frame"), detection=m,
                                created_by=m.get("by") or "hitl page")
        if at:
            row.created_at = at if at.tzinfo else at.replace(tzinfo=dt.timezone.utc)
        s.add(row)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=os.environ.get("CONSOLE_DATABASE_URL"), help="connection string (or CONSOLE_DATABASE_URL)")
    ap.add_argument("--schema", default=os.environ.get("CONSOLE_DB_SCHEMA", ""),
                    help="the console's Postgres schema (or CONSOLE_DB_SCHEMA; default public) -- the one the console uses")
    ap.add_argument("--folder", required=True, help="the match folder (D:\\Gamescope\\Cobham-19-Sep)")
    ap.add_argument("--matches", default="", help="comma list (default: every match config found)")
    ap.add_argument("--env-name", default="", help="the console environment the games belong to (default: the only "
                    "one there is; in an empty database, the name to create)")
    ap.add_argument("--pulls-root", default="", help="where the console finds the pulled windows, as the console "
                    "sees it (/pulls in the container); omitted = an existing environment keeps its own")
    ap.add_argument("--fixture", action="append", default=[], help="<match>:<half>=<fixture uuid>, repeatable")
    ap.add_argument("--receipts", default="", help="a folder holding receipts_<fixture>.json fetched from the hub")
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
    folder = Path(a.folder)
    if not folder.is_dir():
        print(f"{folder} is not a folder")
        return 2
    fixtures: dict = {}
    for f in a.fixture:
        m = re.fullmatch(r"([a-z0-9]+):(h\d+)=([0-9a-fA-F-]{36})", f.strip())
        if not m:
            print(f"--fixture {f!r}: expected <match>:<half>=<uuid>")
            return 2
        fixtures.setdefault(m.group(1), {})[m.group(2)] = m.group(3).lower()
    db.reset()
    print("database:", config.redact_db_url(config.normalize_db_url(a.db)), "schema", a.schema or "public", "->", db.migrate())
    configs = find_configs(folder)
    want = [x for x in a.matches.split(",") if x] or sorted(configs, key=lambda k: (k != "smk", k != "smk2", k != "smp", k))
    with db.session() as s:
        try:
            env, how = resolve_environment(s, folder, a.env_name or None, a.pulls_root or None)
        except EnvChoice as ex:
            print(ex)
            return 2
        print(f"environment: {env.name} -- {how}")
        for mid in want:
            if mid not in configs:
                print(f"  {mid}: no match config in {folder} -- skipped")
                continue
            p, cfg = configs[mid]
            try:
                g = import_match(s, folder, env, mid, p, cfg, fixtures, Path(a.receipts) if a.receipts else None)
            except ConsoleWork as ex:
                print(f"  {ex}")
                continue
            n_units = s.query(models.Unit).filter_by(game_id=g.id).count()
            n_steps = (s.query(models.StepRun).join(models.Unit, models.Unit.id == models.StepRun.unit_id)
                       .filter(models.Unit.game_id == g.id).count())
            print(f"  {mid}: game {g.id} '{g.name}', {len((g.plan or {}).get('windows', []))} windows, {n_units} units, "
                  f"{n_steps} step runs, {s.query(models.ReviewMark).filter_by(game_id=g.id).count()} review marks")
    if not a.receipts and fixtures:
        print("\nreceipts not given: the deliveries are recorded as 'unknown'. Fetch them (you run it) and re-run with --receipts:")
        hub = f"s3://{env.bucket or '<bucket>'}/{env.store_prefix or 'matches'}"     # the environment's own hub
        for mid, hs in fixtures.items():
            for fid in hs.values():
                print(f"  aws s3 cp {hub}/{mid}/delivery/receipts_{fid}.json <folder>")
        print("  then the same backfill command + --receipts <folder>")
    return 0


if __name__ == "__main__":
    sys.exit(main())
