"""The console's tables -- state only. Footage, worlds and zips live in S3; rows keep their keys.

Rules: no secret is ever stored (a secret appears as its ARN / name only); every row records who and when;
nothing is deleted -- a replaced row is kept as history (superseded_* / archived flags).
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import JSON, BigInteger, Boolean, Date, DateTime, Float, ForeignKey, Integer, String, Text, TypeDecorator, UniqueConstraint, false
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base

JSONT = JSON().with_variant(JSONB(), "postgresql")


def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


class UTCDateTime(TypeDecorator):
    """Timezone-aware UTC in and out (SQLite hands back naive values; Postgres aware ones)."""
    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is not None and value.tzinfo is None:
            value = value.replace(tzinfo=dt.timezone.utc)
        return value

    def process_result_value(self, value, dialect):
        if value is not None and value.tzinfo is None:
            value = value.replace(tzinfo=dt.timezone.utc)
        return value


def TS(**kw):
    return mapped_column(UTCDateTime(), **kw)


# ── setup ──────────────────────────────────────────────────────────────────────────────────────

class Environment(Base):
    """One AWS account + region the fleet runs in. Mirrors what fleet.ps1 init creates."""
    __tablename__ = "environment"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    account_id: Mapped[str | None] = mapped_column(String(20))
    region: Mapped[str] = mapped_column(String(32), default="us-east-1")
    bucket: Mapped[str | None] = mapped_column(String(128))
    store_prefix: Mapped[str] = mapped_column(String(64), default="matches")
    queue_camera: Mapped[str | None] = mapped_column(String(300))
    queue_fuse: Mapped[str | None] = mapped_column(String(300))
    queue_dlq: Mapped[str | None] = mapped_column(String(300))
    asg_name: Mapped[str] = mapped_column(String(80), default="gamescope-fleet")
    launch_template: Mapped[str] = mapped_column(String(80), default="gamescope-worker")
    worker_role: Mapped[str] = mapped_column(String(80), default="gamescope-worker")
    ingest_role: Mapped[str] = mapped_column(String(80), default="gamescope-ingest")
    security_group: Mapped[str | None] = mapped_column(String(64))          # id or name
    key_name: Mapped[str | None] = mapped_column(String(80))                # legacy SSH key pair; blank = none
    image_id: Mapped[str | None] = mapped_column(String(32))
    image_name: Mapped[str | None] = mapped_column(String(128))
    worker_types: Mapped[list] = mapped_column(JSONT, default=lambda: ["g6.xlarge", "g5.xlarge", "g6.2xlarge", "g5.2xlarge"])
    max_boxes: Mapped[int] = mapped_column(Integer, default=48)
    swap_gb: Mapped[int] = mapped_column(Integer, default=32)
    auth_mode: Mapped[str] = mapped_column(String(16), default="sso")      # sso | mfa_role | profile
    aws_profile: Mapped[str | None] = mapped_column(String(64))            # profile mode; mfa_role: the IAM user's keys
    role_arn: Mapped[str | None] = mapped_column(String(300))              # mfa_role: the operator role to assume
    mfa_serial: Mapped[str | None] = mapped_column(String(300))            # mfa_role: the IAM user's MFA device ARN
    role_hours: Mapped[int] = mapped_column(Integer, default=1, server_default="1")  # <= the role's max session
    sso_start_url: Mapped[str | None] = mapped_column(String(300))
    sso_region: Mapped[str | None] = mapped_column(String(32))
    sso_account_id: Mapped[str | None] = mapped_column(String(20))
    sso_role_name: Mapped[str | None] = mapped_column(String(128))
    secrets_kms_key: Mapped[str | None] = mapped_column(String(300))
    app_api_base: Mapped[str | None] = mapped_column(String(300))
    app_ui_base: Mapped[str | None] = mapped_column(String(300))
    app_club_id: Mapped[str | None] = mapped_column(String(64))
    app_login_email: Mapped[str | None] = mapped_column(String(200))
    app_login_secret: Mapped[str | None] = mapped_column(String(300))       # SSM name / secret ARN, never the value
    auto_topup: Mapped[bool] = mapped_column(Boolean, default=True)
    pulls_root: Mapped[str | None] = mapped_column(String(400))             # lean window pulls (review, inspect)
    capture_bucket: Mapped[str | None] = mapped_column(String(128))         # the phones' uploads (capture-2)
    capture_queue: Mapped[str | None] = mapped_column(String(300))          # its S3 events (session.json, manifest.json)
    capture_test: Mapped[bool] = mapped_column(Boolean, default=False)  # unused since capture-4: capture-test/ is always read
    auto_phones: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())   # capture-9: services/autopilot.py
    checks: Mapped[dict | None] = mapped_column(JSONT)                      # last environment check result
    created_at: Mapped[dt.datetime] = TS(default=now)
    created_by: Mapped[str | None] = mapped_column(String(300))
    updated_at: Mapped[dt.datetime] = TS(default=now, onupdate=now)


class Operator(Base):
    __tablename__ = "operator"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    arn: Mapped[str] = mapped_column(String(300), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(16), default="operator")      # operator | admin
    first_seen: Mapped[dt.datetime] = TS(default=now)
    last_seen: Mapped[dt.datetime] = TS(default=now)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True)
    at: Mapped[dt.datetime] = TS(default=now, index=True)
    actor: Mapped[str | None] = mapped_column(String(300), index=True)
    action: Mapped[str] = mapped_column(String(120))
    entity: Mapped[str | None] = mapped_column(String(40))
    entity_id: Mapped[str | None] = mapped_column(String(80))
    game_id: Mapped[int | None] = mapped_column(Integer, index=True)
    details: Mapped[dict | None] = mapped_column(JSONT)
    outcome: Mapped[str] = mapped_column(String(16), default="ok")
    error: Mapped[str | None] = mapped_column(Text)


# ── game ───────────────────────────────────────────────────────────────────────────────────────

class Game(Base):
    __tablename__ = "game"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    environment_id: Mapped[int | None] = mapped_column(ForeignKey("environment.id"))
    slug: Mapped[str] = mapped_column(String(32), unique=True)              # the S3 match id (c19)
    name: Mapped[str] = mapped_column(String(160))
    played_on: Mapped[dt.date | None] = mapped_column(Date)
    venue: Mapped[str | None] = mapped_column(String(160))
    home_team: Mapped[str | None] = mapped_column(String(120))
    away_team: Mapped[str | None] = mapped_column(String(120))
    stage: Mapped[str] = mapped_column(String(24), default="source")       # current journey stage
    reference_camera: Mapped[str | None] = mapped_column(String(32))
    cameras: Mapped[list | None] = mapped_column(JSONT)                    # ["camera_01", ...]
    done_matches: Mapped[list | None] = mapped_column(JSONT)               # matches this one was cut around (smp)
    plan: Mapped[dict | None] = mapped_column(JSONT)                       # plan.json snapshot
    stats: Mapped[dict | None] = mapped_column(JSONT)                      # join / delivery numbers
    notes: Mapped[str | None] = mapped_column(Text)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    imported: Mapped[bool] = mapped_column(Boolean, default=False)          # backfilled from a past run
    # A GAME holds RUNS (5 Oct design): the game owns footage, calibration and kits; each run is its own S3 match.
    # role: 'game' (a parent made by New game) | 'sample' | 'full' | 'clip' (a run, parent_id set) | NULL (a game
    # made before runs existed: it is its own footage, calibration and run, exactly as before).
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("game.id"), index=True)
    role: Mapped[str | None] = mapped_column(String(16))
    kind: Mapped[str | None] = mapped_column(String(8))                     # on a 'game': full | clip (the section)
    kits: Mapped[dict | None] = mapped_column(JSONT)                        # on a 'game': this opponent's kits.json
    keepers: Mapped[list | None] = mapped_column(JSONT)                     # on a 'game': era-chain keeper specs
    # on a 'game' (singlecam-4, 12 Oct): the TEAM SHEET -- each team's shirt numbers by kit slot
    # {"teams": {"blue": {"role": "home", "name", "numbers", "subs"}, "yellow": {...}}}; a team with no numbers is
    # never used. Bundled as calib/team_sheet.json: the pipeline's step 9b3 turns an off-sheet read (21 for a 2) into
    # the sheet's number. pose_crop = the reader reads the pose-guided torso crop (rig key "pose_crop").
    team_sheet: Mapped[dict | None] = mapped_column(JSONT)
    pose_crop: Mapped[bool] = mapped_column(Boolean, default=False)
    verdict: Mapped[dict | None] = mapped_column(JSONT)                     # on a run: {state ok|no_go, by, at, note, numbers}
    created_at: Mapped[dt.datetime] = TS(default=now)
    created_by: Mapped[str | None] = mapped_column(String(300))
    updated_at: Mapped[dt.datetime] = TS(default=now, onupdate=now)

    environment: Mapped[Environment | None] = relationship()


class Source(Base):
    __tablename__ = "source"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("game.id"), index=True)
    kind: Mapped[str] = mapped_column(String(8))                           # drive | s3
    auth: Mapped[str | None] = mapped_column(String(24))                   # service_account | oauth | legacy_ssm | role | keys | same_account
    drive_root_folder_id: Mapped[str | None] = mapped_column(String(120))
    drive_remote: Mapped[str] = mapped_column(String(32), default="gdrive")
    s3_bucket: Mapped[str | None] = mapped_column(String(128))
    s3_prefix: Mapped[str | None] = mapped_column(String(400))
    s3_region: Mapped[str | None] = mapped_column(String(32))
    s3_role_arn: Mapped[str | None] = mapped_column(String(300))
    s3_external_id: Mapped[str | None] = mapped_column(String(128))
    secret_ref: Mapped[str | None] = mapped_column(String(400))             # ARN / name only
    identity: Mapped[str | None] = mapped_column(String(300))               # SA email / role ARN (not secret)
    cams: Mapped[dict | None] = mapped_column(JSONT)                        # {camera_01: {dir, chapters:[...]}}
    destination_bucket: Mapped[str | None] = mapped_column(String(128))
    destination_prefix: Mapped[str | None] = mapped_column(String(400))
    copy_originals: Mapped[bool] = mapped_column(Boolean, default=True)
    tested_at: Mapped[dt.datetime | None] = TS()
    test_result: Mapped[dict | None] = mapped_column(JSONT)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[dt.datetime] = TS(default=now)
    created_by: Mapped[str | None] = mapped_column(String(300))


class SourceFile(Base):
    __tablename__ = "source_file"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("source.id"), index=True)
    camera: Mapped[str] = mapped_column(String(32))
    chapter_index: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(200))
    remote_id: Mapped[str | None] = mapped_column(String(200))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    frames: Mapped[int | None] = mapped_column(Integer)
    duration_s: Mapped[float | None] = mapped_column(Float)
    copy_key: Mapped[str | None] = mapped_column(String(500))
    copy_checksum: Mapped[str | None] = mapped_column(String(80))
    copied_at: Mapped[dt.datetime | None] = TS()
    __table_args__ = (UniqueConstraint("source_id", "camera", "name"),)


class PhaseMark(Base):
    """kick-off / half time / second kick-off / full time in one camera's chapter time. Rows with mark 'ko1' on other
    cameras are the per-camera kick-offs that give the coarse lock for the calibration sample."""
    __tablename__ = "phase_mark"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("game.id"), index=True)
    mark: Mapped[str] = mapped_column(String(8))                            # ko1 | ht | ko2 | ft
    camera: Mapped[str] = mapped_column(String(32))
    chapter: Mapped[str] = mapped_column(String(200))
    time_s: Mapped[float] = mapped_column(Float)
    superseded: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[dt.datetime] = TS(default=now)
    created_by: Mapped[str | None] = mapped_column(String(300))


class Calibration(Base):
    __tablename__ = "calibration"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("game.id"), index=True)
    state: Mapped[str] = mapped_column(String(24), default="new")          # new | sample_running | sample_ready | uploaded | ready
    sample: Mapped[dict | None] = mapped_column(JSONT)                      # {name, start per camera, frames, keys}
    reused_from: Mapped[int | None] = mapped_column(Integer)
    rig_template: Mapped[dict | None] = mapped_column(JSONT)
    files: Mapped[list | None] = mapped_column(JSONT)                       # [{path, size, sha}]
    checks: Mapped[list | None] = mapped_column(JSONT)                      # door checklist
    bundle_key: Mapped[str | None] = mapped_column(String(500))           # the run copy under matches/ (expires with it)
    bundle_hash: Mapped[str | None] = mapped_column(String(32))
    library_key: Mapped[str | None] = mapped_column(String(500))          # the kept copy under rigs/ (never expires)
    lock: Mapped[dict | None] = mapped_column(JSONT)                        # match.json lock block
    # the box prep (Option A, CV calib_prep): {state: outlines | running | ready | failed, files, cams, run_id,
    # summary, error, ...} -- 8 + 8b + 9c of the calibration clip on a GPU box after the outlines are uploaded
    prep: Mapped[dict | None] = mapped_column(JSONT)
    created_at: Mapped[dt.datetime] = TS(default=now)
    created_by: Mapped[str | None] = mapped_column(String(300))
    active: Mapped[bool] = mapped_column(Boolean, default=True)


# ── runs ───────────────────────────────────────────────────────────────────────────────────────

class Run(Base):
    __tablename__ = "run"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("game.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16))      # ingest | plan | sample | prep | process | data | deliver | rerun
    match: Mapped[str] = mapped_column(String(32))     # the S3 match id the run's units live under
    label: Mapped[str | None] = mapped_column(String(200))
    state: Mapped[str] = mapped_column(String(16), default="planned")     # planned | running | done | failed | cancelled
    from_step: Mapped[str | None] = mapped_column(String(16))
    windows: Mapped[list | None] = mapped_column(JSONT)
    code_key: Mapped[str | None] = mapped_column(String(300))
    instance_id: Mapped[str | None] = mapped_column(String(32))            # ingest / delivery box
    params: Mapped[dict | None] = mapped_column(JSONT)
    estimate: Mapped[dict | None] = mapped_column(JSONT)
    progress: Mapped[dict | None] = mapped_column(JSONT)                   # parsed stage / log tail for box runs
    started_at: Mapped[dt.datetime | None] = TS()
    ended_at: Mapped[dt.datetime | None] = TS()
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = TS(default=now)
    created_by: Mapped[str | None] = mapped_column(String(300))
    last_synced: Mapped[dt.datetime | None] = TS()


class Window(Base):
    __tablename__ = "game_window"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("game.id"), index=True)
    match: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(64))
    half: Mapped[str] = mapped_column(String(8))
    idx: Mapped[int] = mapped_column(Integer)
    ref_start: Mapped[int] = mapped_column(Integer)
    frames: Mapped[int] = mapped_column(Integer)
    cams: Mapped[list | None] = mapped_column(JSONT)
    metrics: Mapped[dict | None] = mapped_column(JSONT)                     # the fusion unit's acceptance.json
    __table_args__ = (UniqueConstraint("game_id", "match", "name"),)


class Unit(Base):
    __tablename__ = "unit"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("run.id"), index=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("game.id"), index=True)
    uid: Mapped[str] = mapped_column(String(200))                          # cam/<w>/<cam> | fuse/<w> | data/<half>
    kind: Mapped[str] = mapped_column(String(12))                          # camera | fusion | data
    window: Mapped[str | None] = mapped_column("window_name", String(64))
    camera: Mapped[str | None] = mapped_column(String(32))
    state: Mapped[str] = mapped_column(String(16), default="queued")      # waiting | queued | running | interrupted | lost | failed | done
    attempt: Mapped[int | None] = mapped_column(Integer)
    instance_id: Mapped[str | None] = mapped_column(String(32))
    itype: Mapped[str | None] = mapped_column(String(32))
    market: Mapped[str | None] = mapped_column(String(12))                 # spot | on-demand
    current_step: Mapped[str | None] = mapped_column(String(16))
    started_at: Mapped[dt.datetime | None] = TS()
    ended_at: Mapped[dt.datetime | None] = TS()
    heartbeat_at: Mapped[dt.datetime | None] = TS()
    peak_mem_mb: Mapped[int | None] = mapped_column(Integer)
    total_mem_mb: Mapped[int | None] = mapped_column(Integer)
    code_key: Mapped[str | None] = mapped_column(String(300))
    error: Mapped[str | None] = mapped_column(Text)
    log_tail: Mapped[str | None] = mapped_column(Text)
    zip_key: Mapped[str | None] = mapped_column(String(500))
    last_synced: Mapped[dt.datetime | None] = TS()
    __table_args__ = (UniqueConstraint("run_id", "uid"),)


class StepRun(Base):
    __tablename__ = "step_run"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    unit_id: Mapped[int] = mapped_column(ForeignKey("unit.id", ondelete="CASCADE"), index=True)
    step: Mapped[str] = mapped_column(String(16))
    seq: Mapped[int] = mapped_column(Integer, default=1)                   # nth time this step ran in the unit
    state: Mapped[str] = mapped_column(String(12))                         # running | done | failed
    started_at: Mapped[dt.datetime | None] = TS()
    ended_at: Mapped[dt.datetime | None] = TS()
    duration_s: Mapped[float | None] = mapped_column(Float)
    itype: Mapped[str | None] = mapped_column(String(32))
    frames: Mapped[int | None] = mapped_column(Integer)                    # the window's length (time model)
    __table_args__ = (UniqueConstraint("unit_id", "step", "seq"),)


class FleetEvent(Base):
    __tablename__ = "fleet_event"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    environment_id: Mapped[int] = mapped_column(ForeignKey("environment.id"), index=True)
    run_id: Mapped[int | None] = mapped_column(Integer)
    at: Mapped[dt.datetime] = TS(default=now)
    kind: Mapped[str] = mapped_column(String(16))                          # up | scale | down | topup | observe
    desired: Mapped[int | None] = mapped_column(Integer)
    on_demand_base: Mapped[int | None] = mapped_column(Integer)
    running_spot: Mapped[int | None] = mapped_column(Integer)
    running_on_demand: Mapped[int | None] = mapped_column(Integer)
    types: Mapped[list | None] = mapped_column(JSONT)
    reason: Mapped[str | None] = mapped_column(Text)
    actor: Mapped[str | None] = mapped_column(String(300))


# ── review ─────────────────────────────────────────────────────────────────────────────────────

class ReviewMark(Base):
    """One answer to one piece of a review card, keyed on the detection it names (window, camera, box, frame)."""
    __tablename__ = "review_mark"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("game.id"), index=True)
    match: Mapped[str] = mapped_column(String(32))
    card: Mapped[str] = mapped_column(String(120))
    piece: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str | None] = mapped_column(String(24))
    verdict: Mapped[str] = mapped_column(String(16))                       # number | unreadable | official
    team: Mapped[str | None] = mapped_column(String(16))
    number: Mapped[str | None] = mapped_column(String(4))
    window: Mapped[str | None] = mapped_column("window_name", String(64))
    camera: Mapped[str | None] = mapped_column(String(32))
    track_id: Mapped[int | None] = mapped_column(Integer)
    native_frame: Mapped[int | None] = mapped_column(Integer)
    half_frame: Mapped[int | None] = mapped_column(Integer)
    master_frame: Mapped[int | None] = mapped_column(Integer)
    detection: Mapped[dict | None] = mapped_column(JSONT)
    applied_run_id: Mapped[int | None] = mapped_column(Integer)
    superseded: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[dt.datetime] = TS(default=now)
    created_by: Mapped[str | None] = mapped_column(String(300))


class EventVerdict(Base):
    """One answer on one goal of the Verify tab (events thread 3, 8 Oct 2026) -- the events_hitl verdict schema
    (pipeline/events_hitl.py: scorer / assist / note / not_goal, '' = not judged) kept in the database. Keyed on the
    GOAL (its id GOAL-<arrival> and the arrival m_key: a rebuilt goal moves a few frames and is matched within
    +-150 f), never on a derived row. `by` = the operator's own name (typed on the page), `created_by` = the signed-in
    session. Nothing is deleted: an answer replaced or cleared is kept, superseded. `applied_version` = the zip
    version that first carried it (the survival check reads the newest one)."""
    __tablename__ = "event_verdict"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("game.id"), index=True)
    half: Mapped[str] = mapped_column(String(8))
    event_id: Mapped[str] = mapped_column(String(64))
    type: Mapped[str] = mapped_column(String(24), default="goal")
    m_key: Mapped[int | None] = mapped_column(Integer)
    scorer: Mapped[str] = mapped_column(String(24), default="")
    assist: Mapped[str] = mapped_column(String(24), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    not_goal: Mapped[bool] = mapped_column(Boolean, default=False)
    zip_version: Mapped[int | None] = mapped_column(Integer)                # the version the card was judged on
    by: Mapped[str] = mapped_column(String(120))                             # the operator's name
    at: Mapped[dt.datetime] = TS(default=now)
    superseded: Mapped[bool] = mapped_column(Boolean, default=False)
    applied_version: Mapped[int | None] = mapped_column(Integer)
    extra: Mapped[dict | None] = mapped_column(JSONT)                        # watched, the goal's snapshot, import, marks
    created_by: Mapped[str | None] = mapped_column(String(300))


# ── delivery ───────────────────────────────────────────────────────────────────────────────────

class Delivery(Base):
    __tablename__ = "delivery"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("game.id"), index=True)
    half: Mapped[str] = mapped_column(String(8))
    fixture_id: Mapped[str | None] = mapped_column(String(64))
    fixture_title: Mapped[str | None] = mapped_column(String(200))
    dataset_key: Mapped[str | None] = mapped_column(String(500))
    dataset_version: Mapped[int | None] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(16), default="ready")       # ready | uploading | done | partial | unconfirmed | failed
    run_id: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[dt.datetime] = TS(default=now)
    created_by: Mapped[str | None] = mapped_column(String(300))


class DeliveryItem(Base):
    __tablename__ = "delivery_item"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    delivery_id: Mapped[int] = mapped_column(ForeignKey("delivery.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(8))                           # video | zip
    name: Mapped[str] = mapped_column(String(300))
    s3_key: Mapped[str | None] = mapped_column(String(500))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    state: Mapped[str] = mapped_column(String(16), default="pending")     # pending | confirmed | unconfirmed | failed
    receipt: Mapped[dict | None] = mapped_column(JSONT)
    at: Mapped[dt.datetime | None] = TS()


class CaptureSession(Base):
    """A match the phone capture app uploaded straight to S3 (capture-2): one session prefix, its session.json and the
    manifests of its recordings as last read, where it stands, and the game made from it."""
    __tablename__ = "capture_session"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    environment_id: Mapped[int | None] = mapped_column(ForeignKey("environment.id"))
    prefix: Mapped[str] = mapped_column(String(300), unique=True)           # capture/<club>/<session>/
    session_id: Mapped[str] = mapped_column(String(64), index=True)
    club_id: Mapped[str | None] = mapped_column(String(64))
    test: Mapped[bool] = mapped_column(Boolean, default=False)              # under capture-test/
    doc: Mapped[dict | None] = mapped_column(JSONT)                         # session.json
    manifests: Mapped[dict | None] = mapped_column(JSONT)                   # {"<cameraId>/<runId>": manifest.json}
    state: Mapped[str] = mapped_column(String(16), default="waiting")      # waiting | probable | ready
    detail: Mapped[str | None] = mapped_column(String(300))
    ready_how: Mapped[str | None] = mapped_column(String(16))              # finished | confirmed | process_now
    seen_at: Mapped[dt.datetime] = TS(default=now)
    changed_at: Mapped[dt.datetime | None] = TS()                           # the last time what we read changed
    read_at: Mapped[dt.datetime | None] = TS()
    ready_at: Mapped[dt.datetime | None] = TS()
    ready_by: Mapped[str | None] = mapped_column(String(300))
    game_id: Mapped[int | None] = mapped_column(ForeignKey("game.id"), index=True)
    processing: Mapped[dict | None] = mapped_column(JSONT)                  # the processing.json last written
    error: Mapped[str | None] = mapped_column(Text)
    deleted_at: Mapped[dt.datetime | None] = TS()                           # off the Console's lists (capture-4)
    deleted_by: Mapped[str | None] = mapped_column(String(300))
    download: Mapped[dict | None] = mapped_column(JSONT)                    # the last download to the laptop (capture-5)


class Artifact(Base):
    __tablename__ = "artifact"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("game.id"), index=True)
    run_id: Mapped[int | None] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(16))                          # proxy | zip | half | window | plan | sample
    key: Mapped[str] = mapped_column(String(500))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    meta: Mapped[dict | None] = mapped_column(JSONT)
    created_at: Mapped[dt.datetime] = TS(default=now)
    __table_args__ = (UniqueConstraint("game_id", "key"),)


def as_dict(row, *, exclude: tuple = ()) -> dict[str, Any]:
    """A row as JSON-able dict, keyed by the ATTRIBUTE names (Unit.window is the column window_name)."""
    from sqlalchemy import inspect as sa_inspect
    out = {}
    for attr in sa_inspect(row).mapper.column_attrs:
        name = attr.key
        if name in exclude:
            continue
        v = getattr(row, name)
        if isinstance(v, (dt.datetime, dt.date)):
            v = v.isoformat()
        out[name] = v
    return out
