"""AWS environments: where the fleet runs. Non-secret settings only."""
from __future__ import annotations

import json
import re

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import models
from ..auth import COOKIE, STORE
from ..deps import audit, get_db, require_session
from ..services import envcheck, iam_policy

router = APIRouter(prefix="/api/environments", tags=["environments"])

EDITABLE = ("name", "account_id", "region", "bucket", "store_prefix", "queue_camera", "queue_fuse", "queue_dlq",
            "asg_name", "launch_template", "worker_role", "ingest_role", "security_group", "key_name", "image_id",
            "worker_types", "max_boxes", "swap_gb", "auth_mode", "aws_profile", "sso_start_url", "sso_region",
            "sso_account_id", "sso_role_name", "role_arn", "mfa_serial", "role_hours", "secrets_kms_key",
            "app_api_base", "app_ui_base", "app_club_id", "app_login_email", "app_login_secret", "auto_topup",
            "pulls_root", "capture_bucket", "capture_queue", "capture_test")


class EnvIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    account_id: str | None = None
    region: str = "us-east-1"
    bucket: str | None = None
    store_prefix: str = "matches"
    queue_camera: str | None = None
    queue_fuse: str | None = None
    queue_dlq: str | None = None
    asg_name: str = "gamescope-fleet"
    launch_template: str = "gamescope-worker"
    worker_role: str = "gamescope-worker"
    ingest_role: str = "gamescope-ingest"
    security_group: str | None = None
    key_name: str | None = None
    image_id: str | None = None
    worker_types: list[str] = ["g6.xlarge", "g5.xlarge", "g6.2xlarge", "g5.2xlarge"]
    max_boxes: int = 48
    swap_gb: int = 32
    auth_mode: str = "sso"
    aws_profile: str | None = None
    sso_start_url: str | None = None
    sso_region: str | None = None
    sso_account_id: str | None = None
    sso_role_name: str | None = None
    role_arn: str | None = None
    mfa_serial: str | None = None
    role_hours: int = 1
    secrets_kms_key: str | None = None
    app_api_base: str | None = None
    app_ui_base: str | None = None
    app_club_id: str | None = None
    app_login_email: str | None = None
    app_login_secret: str | None = None
    auto_topup: bool = True
    pulls_root: str | None = None
    capture_bucket: str | None = None          # the phones' uploads (capture-2)
    capture_queue: str | None = None
    capture_test: bool = False


def _clean(d: dict) -> dict:
    """Pasted values made exact: the start URL as the portal's address bar shows it ('.../start/#') is registered
    as '.../start' -- the device sign-in refuses anything else."""
    u = d.get("sso_start_url")
    if isinstance(u, str):
        d["sso_start_url"] = u.strip().split("#", 1)[0].rstrip("/") or None
    for k in ("sso_region", "sso_account_id", "sso_role_name", "role_arn", "mfa_serial", "aws_profile",
              "capture_bucket", "capture_queue"):
        if isinstance(d.get(k), str):
            d[k] = d[k].strip() or None
    return d


def _validate(d: dict):
    if d.get("auth_mode") not in ("sso", "mfa_role", "profile"):
        raise HTTPException(400, "sign-in method must be sso, mfa_role or profile")
    if d.get("role_arn") and not re.fullmatch(r"arn:aws:iam::\d{12}:role/[\w+=,.@/-]+", d["role_arn"]):
        raise HTTPException(400, "the role ARN looks like arn:aws:iam::<account>:role/<name>")
    if d.get("mfa_serial") and not re.fullmatch(r"arn:aws:iam::\d{12}:mfa/[\w+=,.@/-]+", d["mfa_serial"]):
        raise HTTPException(400, "the MFA device looks like arn:aws:iam::<account>:mfa/<name> (IAM -> the user -> "
                                 "Security credentials -> Multi-factor authentication -> Identifier)")
    if d.get("role_hours") is not None and not 1 <= int(d["role_hours"]) <= 12:
        raise HTTPException(400, "a role session lasts 1 to 12 hours")
    if d.get("account_id") and not re.fullmatch(r"\d{12}", d["account_id"]):
        raise HTTPException(400, "the account id is 12 digits")
    if d.get("sso_account_id") and not re.fullmatch(r"\d{12}", d["sso_account_id"]):
        raise HTTPException(400, "the Identity Center account id is 12 digits")
    if d.get("sso_start_url") and not re.fullmatch(r"https://[^\s/]+/start", d["sso_start_url"]):
        raise HTTPException(400, "the start URL looks like https://<name>.awsapps.com/start")
    if d.get("sso_region") and not re.fullmatch(r"[a-z]{2}(-gov)?-[a-z]+-\d", d["sso_region"]):
        raise HTTPException(400, "the Identity Center region looks like eu-west-2")
    if d.get("bucket") and not re.fullmatch(r"[a-z0-9][a-z0-9.\-]{1,61}[a-z0-9]", d["bucket"]):
        raise HTTPException(400, "not a valid bucket name")
    if d.get("capture_bucket") and not re.fullmatch(r"[a-z0-9][a-z0-9.\-]{1,61}[a-z0-9]", d["capture_bucket"]):
        raise HTTPException(400, "not a valid bucket name for the phones' uploads")
    if d.get("capture_queue") and not re.fullmatch(r"https://sqs\.[a-z0-9-]+\.amazonaws\.com/\d{12}/[\w-]+", d["capture_queue"]):
        raise HTTPException(400, "the uploads' queue is its URL: https://sqs.<region>.amazonaws.com/<account>/<name>")
    if d.get("max_boxes") is not None and not 1 <= int(d["max_boxes"]) <= 500:
        raise HTTPException(400, "max boxes must be between 1 and 500")


def public(e: models.Environment) -> dict:
    return models.as_dict(e)


@router.get("")
def list_envs(_=Depends(require_session), s: Session = Depends(get_db)):
    return [public(e) for e in s.query(models.Environment).order_by(models.Environment.id)]


@router.get("/bootstrap")
def bootstrap_list(s: Session = Depends(get_db)):
    """Before sign-in the page needs the environments' sign-in settings (nothing else)."""
    return [{"id": e.id, "name": e.name, "auth_mode": e.auth_mode, "region": e.region,
             "sso_ready": all(getattr(e, k) for k in ("sso_start_url", "sso_region", "sso_account_id", "sso_role_name")),
             "mfa_ready": all(getattr(e, k) for k in ("aws_profile", "role_arn", "mfa_serial")),
             "aws_profile": e.aws_profile} for e in s.query(models.Environment).order_by(models.Environment.id)]


@router.post("")
def create_env(body: EnvIn, request: Request, s: Session = Depends(get_db)):
    cs = STORE.get(request.cookies.get(COOKIE))
    if s.query(models.Environment).count() > 0 and not cs:
        raise HTTPException(401, "sign in to add another environment")
    d = _clean(body.model_dump())
    _validate(d)
    if s.query(models.Environment).filter_by(name=d["name"]).first():
        raise HTTPException(409, f"an environment called {d['name']} exists")
    e = models.Environment(**d, created_by=cs.identity.arn if cs else "first-launch")
    s.add(e)
    s.flush()
    audit(s, cs or "first-launch", "environment.create", entity="environment", entity_id=e.id, details=d)
    return public(e)


@router.get("/{env_id}")
def get_env(env_id: int, _=Depends(require_session), s: Session = Depends(get_db)):
    e = s.get(models.Environment, env_id)
    if not e:
        raise HTTPException(404, "no such environment")
    return public(e)


@router.put("/{env_id}")
def update_env(env_id: int, body: dict, cs=Depends(require_session), s: Session = Depends(get_db)):
    e = s.get(models.Environment, env_id)
    if not e:
        raise HTTPException(404, "no such environment")
    d = _clean({k: v for k, v in body.items() if k in EDITABLE})
    _validate({**public(e), **d})
    changed = {k: v for k, v in d.items() if getattr(e, k) != v}
    for k, v in changed.items():
        setattr(e, k, v)
    audit(s, cs, "environment.update", entity="environment", entity_id=e.id, details=changed)
    return public(e)


@router.get("/{env_id}/operator-policy")
def operator_policy(env_id: int, _=Depends(require_session), s: Session = Depends(get_db)):
    """The GamescopeOperator permission set's inline policy for this environment (paste into Identity Center)."""
    e = s.get(models.Environment, env_id)
    if not e:
        raise HTTPException(404, "no such environment")
    try:
        return iam_policy.operator_policy(e)
    except ValueError as ex:
        raise HTTPException(409, str(ex)) from None


class ImportIn(BaseModel):
    worker_aws: str | None = None       # the text of <match folder>\worker_aws.json
    image: str | None = None            # the text of <match folder>\image.json


@router.post("/{env_id}/import")
def import_files(env_id: int, body: ImportIn, cs=Depends(require_session), s: Session = Depends(get_db)):
    """Adopt an existing fleet: fill the environment from fleet.ps1's worker_aws.json and bake_image's image.json."""
    e = s.get(models.Environment, env_id)
    if not e:
        raise HTTPException(404, "no such environment")
    got = {}
    try:
        if body.worker_aws:
            w = json.loads(body.worker_aws.lstrip("﻿"))
            store = w.get("store", "")
            if store.startswith("s3://"):
                bucket, _, prefix = store[5:].partition("/")
                got.update(bucket=bucket, store_prefix=prefix or "matches")
            if w.get("region"):
                got["region"] = w["region"]
            q = w.get("queues") or {}
            got.update({k: v for k, v in (("queue_camera", q.get("camera")), ("queue_fuse", q.get("fuse")),
                                           ("queue_dlq", q.get("dlq"))) if v})
            m = re.search(r"sqs\.[a-z0-9-]+\.amazonaws\.com/(\d{12})/", q.get("camera", ""))
            if m:
                got["account_id"] = m.group(1)
        if body.image:
            i = json.loads(body.image.lstrip("﻿"))
            if i.get("image_id"):
                got["image_id"] = i["image_id"]
            if i.get("name"):
                got["image_name"] = i["name"]
    except ValueError as ex:
        raise HTTPException(400, f"not valid JSON: {ex}") from ex
    for k, v in got.items():
        setattr(e, k, v)
    audit(s, cs, "environment.import", entity="environment", entity_id=e.id, details=got)
    return public(e)


@router.post("/{env_id}/check")
def check(env_id: int, cs=Depends(require_session), s: Session = Depends(get_db)):
    e = s.get(models.Environment, env_id)
    if not e:
        raise HTTPException(404, "no such environment")
    r = envcheck.run_checks(e, cs.aws(e.region))
    if r.get("account") and not e.account_id:
        e.account_id = r["account"]
    e.checks = {"at": models.now().isoformat(), **r}
    audit(s, cs, "environment.check", entity="environment", entity_id=e.id,
          details={i["key"]: i["state"] for i in r["items"]})
    return e.checks


@router.post("/{env_id}/fix/{key}")
def fix(env_id: int, key: str, cs=Depends(require_session), s: Session = Depends(get_db)):
    e = s.get(models.Environment, env_id)
    if not e:
        raise HTTPException(404, "no such environment")
    if key == "secrets_access":
        done = envcheck.fix_secrets_access(e, cs.aws(e.region))
    elif key == "session_manager":
        done = envcheck.fix_session_manager(e, cs.aws(e.region))
    else:
        raise HTTPException(400, "the console fixes secrets access and Session Manager; the rest is fleet.ps1 init")
    audit(s, cs, "environment.fix", entity="environment", entity_id=e.id, details={"fix": key, "result": done})
    return {"ok": True, "result": done}
