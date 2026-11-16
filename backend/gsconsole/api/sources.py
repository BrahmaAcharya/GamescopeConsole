"""Footage source: connect Google Drive or S3, test it, keep the credential in Secrets Manager, record the files."""
from __future__ import annotations

import json
import secrets as pysecrets

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import db, models
from ..auth import COOKIE, STORE
from ..deps import audit, environment_for, fail_audit, game_by_slug, get_db, require_session
from ..services import runs
from ..services import sources as src

router = APIRouter(tags=["sources"])


def _replace_source(s: Session, game: models.Game, cs_arn: str, **fields) -> models.Source:
    for old in s.query(models.Source).filter_by(game_id=game.id, active=True):
        old.active = False
    row = models.Source(game_id=game.id, created_by=cs_arn, **fields)
    s.add(row)
    s.flush()
    for cam, v in (fields.get("cams") or {}).items():
        for i, f in enumerate(v.get("files", [])):
            s.add(models.SourceFile(source_id=row.id, camera=cam, chapter_index=i, name=f["name"], remote_id=f.get("id"),
                                    size_bytes=f.get("size")))
    if game.stage == "source":
        game.stage = "marks"
    if fields.get("cams"):
        game.cameras = sorted(fields["cams"])
    return row


def _public(row: models.Source | None, s: Session) -> dict | None:
    if not row:
        return None
    d = models.as_dict(row)
    d["files"] = [models.as_dict(f) for f in s.query(models.SourceFile).filter_by(source_id=row.id)
                  .order_by(models.SourceFile.camera, models.SourceFile.chapter_index)]
    d["total_bytes"] = sum(f["size_bytes"] or 0 for f in d["files"])
    return d


@router.get("/api/games/{slug}/source")
def get_source(slug: str, _=Depends(require_session), s: Session = Depends(get_db)):
    g = runs.source_holder(s, game_by_slug(s, slug))
    row = s.query(models.Source).filter_by(game_id=g.id, active=True).order_by(models.Source.id.desc()).first()
    history = [models.as_dict(r) for r in s.query(models.Source).filter_by(game_id=g.id).order_by(models.Source.id.desc())]
    return {"source": _public(row, s), "history": history}


@router.get("/api/games/{slug}/source/drive/check")
def drive_check(slug: str, auth: str = "", folder: str = "", cs=Depends(require_session), s: Session = Depends(get_db)):
    """Will the next box reach Drive? state + the operator's steps. Reads no secret: the token's age and the last box."""
    g = game_by_slug(s, slug)
    env = environment_for(s, g.environment_id)
    try:
        fid = src.folder_id(folder) if folder else ""
    except ValueError:
        fid = ""
    try:
        sess = cs.aws(env.region)
    except Exception:              # noqa: BLE001 -- a session with no AWS: the age is unknown, the page still answers
        sess = None
    return runs.drive_status(s, g, env, sess, auth=auth, folder=fid)


class SaIn(BaseModel):
    folder: str
    key_json: str


@router.post("/api/games/{slug}/source/drive/service-account")
def drive_sa(slug: str, body: SaIn, cs=Depends(require_session), s: Session = Depends(get_db)):
    g = runs.source_holder(s, game_by_slug(s, slug))
    env = environment_for(s, g.environment_id)
    try:
        fid = src.folder_id(body.folder)
        info = json.loads(body.key_json)
        if info.get("type") != "service_account" or "private_key" not in info:
            raise ValueError("that is not a service-account key file")
        inv = (src.edge_inventory if g.role == "edge" else src.drive_inventory)(src.sa_token(info), fid)
        if not inv["cams"]:
            raise ValueError("no camera folders with video files were found in that folder")
        arn = src.put_secret(cs.aws(env.region), env.region, src.secret_name(g.slug, "drive"),
                             src.rclone_conf_sa(info), env.secrets_kms_key, {"gamescope": "source", "game": g.slug})
    except (ValueError, PermissionError) as e:
        fail_audit("source.drive_sa", cs, e, entity="game", entity_id=g.id, game_id=g.id)
        raise HTTPException(400, str(e)) from e
    row = _replace_source(s, g, cs.identity.arn, kind="drive", auth="service_account", drive_root_folder_id=fid,
                          identity=info.get("client_email"), secret_ref=arn, cams=inv["cams"], tested_at=models.now(),
                          test_result={"cameras": len(inv["cams"]), "other": inv["other"]},
                          destination_bucket=env.bucket, destination_prefix=f"{env.store_prefix}/{g.slug}/source")
    audit(s, cs, "source.connect", entity="source", entity_id=row.id, game_id=g.id,
          details={"kind": "drive", "auth": "service_account", "identity": info.get("client_email"), "folder": fid,
                   "secret": arn, "cameras": {k: len(v["chapters"]) for k, v in inv["cams"].items()}})
    return _public(row, s)


class LegacyIn(BaseModel):
    folder: str
    cams: dict


@router.post("/api/games/{slug}/source/drive/legacy")
def drive_legacy(slug: str, body: LegacyIn, cs=Depends(require_session), s: Session = Depends(get_db)):
    """Today's Drive token (SSM /gamescope/rclone-conf). The console cannot test it -- it never reads a secret; the
    Source and Copy tabs check its age (runs.drive_status)."""
    g = runs.source_holder(s, game_by_slug(s, slug))
    try:
        fid = src.folder_id(body.folder)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    cams = {c: {"dir": v.get("dir", c), "chapters": list(v.get("chapters", [])),
                "files": [{"name": n} for n in v.get("chapters", [])]} for c, v in body.cams.items()}
    if g.role == "edge":                       # an edge record: one record folder, its files named by the operator
        from ..services import edge as edge_svc
        try:
            if len(cams) != 1:
                raise ValueError("an edge record is one record folder")
            edge_svc.record_keys(models.Source(cams=cams))
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
    env = environment_for(s, g.environment_id)
    row = _replace_source(s, g, cs.identity.arn, kind="drive", auth="legacy_ssm", drive_root_folder_id=fid,
                          secret_ref="ssm:/gamescope/rclone-conf", cams=cams,
                          destination_bucket=env.bucket, destination_prefix=f"{env.store_prefix}/{g.slug}/source")
    audit(s, cs, "source.connect", entity="source", entity_id=row.id, game_id=g.id,
          details={"kind": "drive", "auth": "legacy_ssm", "folder": fid})
    return _public(row, s)


class OAuthIn(BaseModel):
    folder: str
    client_id: str
    client_secret: str


@router.post("/api/games/{slug}/source/drive/oauth/start")
def drive_oauth_start(slug: str, body: OAuthIn, request: Request, cs=Depends(require_session), s: Session = Depends(get_db)):
    g = runs.source_holder(s, game_by_slug(s, slug))
    try:
        fid = src.folder_id(body.folder)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    redirect = str(request.base_url).rstrip("/") + "/api/oauth/google/callback"
    url = src.oauth_start(body.client_id.strip(), body.client_secret.strip(), redirect, g.slug, fid, cs.token)
    audit(s, cs, "source.oauth_start", entity="game", entity_id=g.id, game_id=g.id, details={"folder": fid, "redirect": redirect})
    return {"url": url, "redirect_uri": redirect}


@router.get("/api/oauth/google/callback")
def drive_oauth_callback(state: str = "", code: str = "", error: str = "", request: Request = None):
    if error:
        return RedirectResponse(f"/?oauth_error={error}")
    try:
        flow, tok = src.oauth_finish(state, code)
    except PermissionError as e:
        return RedirectResponse(f"/?oauth_error={str(e)[:120]}")
    cs = STORE.get(flow["actor"]) or STORE.get(request.cookies.get(COOKIE) if request else None)
    if not cs:
        return RedirectResponse(f"/games/{flow['game']}/source?oauth_error=signed+out")
    with db.session() as s:
        g = game_by_slug(s, flow["game"])
        env = environment_for(s, g.environment_id)
        try:
            inv = (src.edge_inventory if g.role == "edge" else src.drive_inventory)(tok["access_token"], flow["folder"])
            if not inv["cams"]:
                raise ValueError("no camera folders with video files were found in that folder")
            arn = src.put_secret(cs.aws(env.region), env.region, src.secret_name(g.slug, "drive"),
                                 src.rclone_conf_oauth(flow["client_id"], flow["client_secret"], tok),
                                 env.secrets_kms_key, {"gamescope": "source", "game": g.slug})
        except Exception as e:     # noqa: BLE001
            fail_audit("source.drive_oauth", cs, e, entity="game", entity_id=g.id, game_id=g.id)
            return RedirectResponse(f"/games/{g.slug}/source?oauth_error={str(e)[:120]}")
        row = _replace_source(s, g, cs.identity.arn, kind="drive", auth="oauth", drive_root_folder_id=flow["folder"],
                              identity="Drive owner consent", secret_ref=arn, cams=inv["cams"], tested_at=models.now(),
                              test_result={"cameras": len(inv["cams"])}, destination_bucket=env.bucket,
                              destination_prefix=f"{env.store_prefix}/{g.slug}/source")
        audit(s, cs, "source.connect", entity="source", entity_id=row.id, game_id=g.id,
              details={"kind": "drive", "auth": "oauth", "folder": flow["folder"], "secret": arn})
        slug = g.slug
    return RedirectResponse(f"/games/{slug}/source?connected=1")


class S3In(BaseModel):
    bucket: str
    prefix: str = ""
    region: str | None = None
    mode: str = "same_account"           # same_account | role | keys
    role_arn: str | None = None
    external_id: str | None = None
    access_key_id: str | None = None
    secret_access_key: str | None = None


@router.post("/api/games/{slug}/source/s3")
def s3_source(slug: str, body: S3In, cs=Depends(require_session), s: Session = Depends(get_db)):
    g = runs.source_holder(s, game_by_slug(s, slug))
    env = environment_for(s, g.environment_id)
    region = body.region or env.region
    keys = {"access_key_id": body.access_key_id, "secret_access_key": body.secret_access_key} if body.mode == "keys" else None
    if body.mode == "keys" and not (body.access_key_id and body.secret_access_key):
        raise HTTPException(400, "enter both the access key id and the secret")
    if body.mode == "role" and not body.role_arn:
        raise HTTPException(400, "enter the role ARN the client created")
    sess = cs.aws(env.region)
    try:
        client = src.s3_client_for(sess, region, body.role_arn if body.mode == "role" else None, body.external_id, keys)
        inv = src.s3_inventory(client, body.bucket, body.prefix)
        if not inv["cams"]:
            raise ValueError("no camera folders with video files under that prefix")
        arn = src.put_secret(sess, env.region, src.secret_name(g.slug, "s3"), src.rclone_conf_s3(region, keys=keys),
                             env.secrets_kms_key, {"gamescope": "source", "game": g.slug})
    except Exception as e:         # noqa: BLE001
        fail_audit("source.s3", cs, e, entity="game", entity_id=g.id, game_id=g.id)
        raise HTTPException(400, f"could not read the footage: {e}") from e
    row = _replace_source(s, g, cs.identity.arn, kind="s3", auth=body.mode, s3_bucket=body.bucket,
                          s3_prefix=body.prefix.strip("/"), s3_region=region, s3_role_arn=body.role_arn,
                          s3_external_id=body.external_id, secret_ref=arn, cams=inv["cams"], tested_at=models.now(),
                          identity=body.role_arn or ("access keys" if keys else "the console's own account"),
                          test_result={"cameras": len(inv["cams"])}, copy_originals=False,
                          destination_bucket=body.bucket, destination_prefix=body.prefix.strip("/"))
    audit(s, cs, "source.connect", entity="source", entity_id=row.id, game_id=g.id,
          details={"kind": "s3", "mode": body.mode, "bucket": body.bucket, "prefix": body.prefix, "role": body.role_arn,
                   "secret": arn})
    return _public(row, s)


@router.get("/api/games/{slug}/source/s3/role-template")
def role_template(slug: str, bucket: str, prefix: str = "", cs=Depends(require_session), s: Session = Depends(get_db)):
    g = runs.source_holder(s, game_by_slug(s, slug))
    ext = f"gamescope-{g.slug}-{pysecrets.token_hex(6)}"
    return {"external_id": ext, "trust_policy": src.trust_policy(cs.identity.account, ext),
            "permissions_policy": src.read_policy(bucket, prefix)}


class DestIn(BaseModel):
    bucket: str
    prefix: str
    copy_originals: bool = True


@router.put("/api/games/{slug}/source/destination")
def destination(slug: str, body: DestIn, cs=Depends(require_session), s: Session = Depends(get_db)):
    g = runs.source_holder(s, game_by_slug(s, slug))
    row = s.query(models.Source).filter_by(game_id=g.id, active=True).order_by(models.Source.id.desc()).first()
    if not row:
        raise HTTPException(409, "connect a source first")
    if row.kind == "s3":
        raise HTTPException(409, "an S3 source stays where it is; there is nothing to copy")
    row.destination_bucket, row.destination_prefix, row.copy_originals = body.bucket, body.prefix.strip("/"), body.copy_originals
    audit(s, cs, "source.destination", entity="source", entity_id=row.id, game_id=g.id, details=body.model_dump())
    return _public(row, s)


class CamsIn(BaseModel):
    cams: dict            # {camera_01: {dir, chapters}}


@router.put("/api/games/{slug}/source/cameras")
def cameras(slug: str, body: CamsIn, cs=Depends(require_session), s: Session = Depends(get_db)):
    """Confirm or correct which folder is which camera."""
    g = runs.source_holder(s, game_by_slug(s, slug))
    row = s.query(models.Source).filter_by(game_id=g.id, active=True).order_by(models.Source.id.desc()).first()
    if not row:
        raise HTTPException(409, "connect a source first")
    old = row.cams or {}
    by_dir = {v["dir"]: v for v in old.values()}
    new = {}
    for cam, v in body.cams.items():
        base = by_dir.get(v.get("dir")) or old.get(cam) or {}
        new[cam] = {**base, "dir": v.get("dir", base.get("dir")), "chapters": v.get("chapters") or base.get("chapters", [])}
    row.cams = new
    g.cameras = sorted(new)
    for f in s.query(models.SourceFile).filter_by(source_id=row.id):
        for cam, v in new.items():
            if any(x.get("name") == f.name for x in v.get("files", [])) and v.get("dir") == (old.get(f.camera) or {}).get("dir"):
                f.camera = cam
    audit(s, cs, "source.cameras", entity="source", entity_id=row.id, game_id=g.id,
          details={c: v.get("dir") for c, v in new.items()})
    return _public(row, s)
