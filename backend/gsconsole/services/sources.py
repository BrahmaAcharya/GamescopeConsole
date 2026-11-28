"""Footage sources: Google Drive (service account or the Drive owner's consent) and S3 (same account, a client's
read-only role, or keys as a fallback).

A credential is tested in memory, then written ONCE to Secrets Manager and forgotten. The console never reads a
secret back; only the ingest role can (see envcheck.fix_secrets_access). What the ingest box receives is always an
rclone config text (Drive: service_account_credentials or an OAuth token; S3: env_auth), so the box needs a single
rule: fetch the secret, write it as rclone.conf.
"""
from __future__ import annotations

import base64
import datetime
import hashlib
import json
import re
import secrets
import time
import urllib.parse

import requests

DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.readonly"
DRIVE_API = "https://www.googleapis.com/drive/v3/files"
FOLDER = "application/vnd.google-apps.folder"
VIDEO_RE = re.compile(r"\.(mp4|mov|lrv|m4v)$", re.I)
CAM_RE = re.compile(r"(?:cam(?:era)?[_\s-]?)(\d+)", re.I)


def folder_id(text: str) -> str:
    """A Drive folder id from an id or any Drive URL."""
    t = text.strip()
    m = re.search(r"/folders/([A-Za-z0-9_-]{10,})", t) or re.search(r"[?&]id=([A-Za-z0-9_-]{10,})", t)
    if m:
        return m.group(1)
    if re.fullmatch(r"[A-Za-z0-9_-]{10,}", t):
        return t
    raise ValueError("that is not a Drive folder link or id")


# ── Google Drive ────────────────────────────────────────────────────────────────────────────────

def sa_token(info: dict) -> str:
    from google.auth.transport.requests import Request
    from google.oauth2 import service_account
    creds = service_account.Credentials.from_service_account_info(info, scopes=[DRIVE_SCOPE])
    creds.refresh(Request())
    return creds.token


def _drive_list(token: str, parent: str) -> list[dict]:
    out, page = [], None
    while True:
        params = {"q": f"'{parent}' in parents and trashed = false", "fields": "nextPageToken, files(id, name, mimeType, size)",
                  "pageSize": 200, "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"}
        if page:
            params["pageToken"] = page
        r = requests.get(DRIVE_API, params=params, headers={"Authorization": f"Bearer {token}"}, timeout=30)
        if r.status_code == 404:
            raise PermissionError("the folder was not found -- is it shared with this identity?")
        if r.status_code in (401, 403):
            raise PermissionError(f"Drive refused the listing ({r.status_code}): {r.text[:200]}")
        r.raise_for_status()
        j = r.json()
        out += j.get("files", [])
        page = j.get("nextPageToken")
        if not page:
            return out


def camera_name(folder: str, i: int) -> str:
    m = CAM_RE.search(folder)
    n = int(m.group(1)) if m else i + 1
    return f"camera_{n:02d}"


def drive_inventory(token: str, root: str) -> dict:
    """{cams: {camera_01: {dir, chapters: [names], files: [{name, id, size}]}}, other: [...]} from the match folder.
    One subfolder per camera (CAM1..CAM4); chapter files sorted by name (GoPro GX01xxxx, GX02xxxx ...)."""
    items = _drive_list(token, root)
    folders = sorted((f for f in items if f["mimeType"] == FOLDER), key=lambda f: f["name"])
    cams, other = {}, [f["name"] for f in items if f["mimeType"] != FOLDER]
    for i, f in enumerate(folders):
        files = [x for x in _drive_list(token, f["id"]) if x["mimeType"] != FOLDER and VIDEO_RE.search(x["name"])
                 and not x["name"].upper().endswith(".LRV")]
        if not files:
            continue
        files.sort(key=lambda x: x["name"])
        cam = camera_name(f["name"], i)
        while cam in cams:
            cam = f"camera_{int(cam[-2:]) + 1:02d}"
        cams[cam] = {"dir": f["name"], "chapters": [x["name"] for x in files],
                     "files": [{"name": x["name"], "id": x["id"], "size": int(x.get("size") or 0)} for x in files]}
    return {"cams": cams, "other": other[:20]}


def edge_inventory(token: str, root: str) -> dict:
    """An edge record's folder (CV-TwoCamera): `root` holds the phone's record folder (services/edge.inventory)."""
    from .edge import inventory
    return inventory(lambda parent: _drive_list(token, parent or root))


def rclone_conf_sa(info: dict, remote: str = "gdrive") -> str:
    return (f"[{remote}]\ntype = drive\nscope = drive.readonly\n"
            f"service_account_credentials = {json.dumps(info, separators=(',', ':'))}\n")


def rclone_conf_oauth(client_id: str, client_secret: str, tok: dict, remote: str = "gdrive") -> str:
    expiry = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + int(tok.get("expires_in", 3600))))
    token = {"access_token": tok["access_token"], "token_type": "Bearer", "refresh_token": tok.get("refresh_token", ""),
             "expiry": expiry}
    return (f"[{remote}]\ntype = drive\nclient_id = {client_id}\nclient_secret = {client_secret}\n"
            f"scope = drive.readonly\ntoken = {json.dumps(token, separators=(',', ':'))}\n")


# OAuth (the Drive owner's consent): authorisation code + PKCE, redirect back to the console
_FLOWS: dict[str, dict] = {}


def oauth_start(client_id: str, client_secret: str, redirect_uri: str, game_slug: str, folder: str, actor: str) -> str:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    state = secrets.token_urlsafe(24)
    _FLOWS[state] = {"client_id": client_id, "client_secret": client_secret, "verifier": verifier, "redirect": redirect_uri,
                     "game": game_slug, "folder": folder, "actor": actor, "t": time.time()}
    for k in [k for k, v in _FLOWS.items() if time.time() - v["t"] > 900]:
        _FLOWS.pop(k, None)
    q = {"client_id": client_id, "redirect_uri": redirect_uri, "response_type": "code", "scope": DRIVE_SCOPE,
         "access_type": "offline", "prompt": "consent", "state": state, "code_challenge": challenge,
         "code_challenge_method": "S256", "include_granted_scopes": "true"}
    return "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode(q)


def oauth_finish(state: str, code: str) -> tuple[dict, dict]:
    flow = _FLOWS.pop(state, None)
    if not flow:
        raise PermissionError("this sign-in link expired -- start again")
    r = requests.post("https://oauth2.googleapis.com/token", data={
        "client_id": flow["client_id"], "client_secret": flow["client_secret"], "code": code,
        "code_verifier": flow["verifier"], "grant_type": "authorization_code", "redirect_uri": flow["redirect"]}, timeout=30)
    if r.status_code != 200:
        raise PermissionError(f"Google refused the code: {r.text[:200]}")
    tok = r.json()
    if not tok.get("refresh_token"):
        raise PermissionError("Google gave no refresh token -- remove the console's access in your Google account and try again")
    return flow, tok


# ── S3 ────────────────────────────────────────────────────────────────────────────────────────

def s3_client_for(sess, region: str, role_arn: str | None = None, external_id: str | None = None, keys: dict | None = None):
    import boto3
    if keys:
        return boto3.client("s3", region_name=region, aws_access_key_id=keys["access_key_id"],
                            aws_secret_access_key=keys["secret_access_key"])
    if role_arn:
        kw = {"RoleArn": role_arn, "RoleSessionName": "gamescope-console-test", "DurationSeconds": 900}
        if external_id:
            kw["ExternalId"] = external_id
        c = sess.client("sts").assume_role(**kw)["Credentials"]
        return boto3.client("s3", region_name=region, aws_access_key_id=c["AccessKeyId"],
                            aws_secret_access_key=c["SecretAccessKey"], aws_session_token=c["SessionToken"])
    return sess.client("s3", region_name=region)


def s3_inventory(s3, bucket: str, prefix: str) -> dict:
    prefix = prefix.strip("/") + "/" if prefix.strip("/") else ""
    r = s3.list_objects_v2(Bucket=bucket, Prefix=prefix, Delimiter="/")
    dirs = sorted(p["Prefix"][len(prefix):].rstrip("/") for p in r.get("CommonPrefixes", []))
    cams = {}
    for i, d in enumerate(dirs):
        files, tok = [], None
        while True:
            kw = {"Bucket": bucket, "Prefix": f"{prefix}{d}/"}
            if tok:
                kw["ContinuationToken"] = tok
            rr = s3.list_objects_v2(**kw)
            files += [{"name": o["Key"].rsplit("/", 1)[-1], "id": o["Key"], "size": o["Size"]}
                      for o in rr.get("Contents", []) if VIDEO_RE.search(o["Key"]) and "/" not in o["Key"][len(prefix) + len(d) + 1:]]
            tok = rr.get("NextContinuationToken")
            if not tok:
                break
        if not files:
            continue
        files.sort(key=lambda x: x["name"])
        cam = camera_name(d, i)
        while cam in cams:
            cam = f"camera_{int(cam[-2:]) + 1:02d}"
        cams[cam] = {"dir": d, "chapters": [f["name"] for f in files], "files": files}
    return {"cams": cams, "other": [o["Key"] for o in r.get("Contents", [])][:20]}


def trust_policy(console_account: str, external_id: str) -> dict:
    """What the client pastes into a new role in THEIR account (read-only on their footage bucket)."""
    return {"Version": "2012-10-17", "Statement": [{
        "Effect": "Allow", "Principal": {"AWS": f"arn:aws:iam::{console_account}:root"},
        "Action": "sts:AssumeRole", "Condition": {"StringEquals": {"sts:ExternalId": external_id}}}]}


def read_policy(bucket: str, prefix: str) -> dict:
    p = prefix.strip("/")
    return {"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Action": ["s3:ListBucket"], "Resource": f"arn:aws:s3:::{bucket}",
         **({"Condition": {"StringLike": {"s3:prefix": [f"{p}/*", p]}}} if p else {})},
        {"Effect": "Allow", "Action": ["s3:GetObject"], "Resource": f"arn:aws:s3:::{bucket}/{p + '/' if p else ''}*"}]}


def rclone_conf_s3(region: str, remote: str = "s3src", keys: dict | None = None) -> str:
    if keys:
        return (f"[{remote}]\ntype = s3\nprovider = AWS\nregion = {region}\n"
                f"access_key_id = {keys['access_key_id']}\nsecret_access_key = {keys['secret_access_key']}\n")
    return f"[{remote}]\ntype = s3\nprovider = AWS\nenv_auth = true\nregion = {region}\n"


# ── Secrets Manager (write-only from the console) ──────────────────────────────────────────────

def put_secret(sess, region: str, name: str, value: str, kms_key: str | None, tags: dict) -> str:
    sm = sess.client("secretsmanager", region_name=region)
    try:
        r = sm.put_secret_value(SecretId=name, SecretString=value)
        return r["ARN"]
    except sm.exceptions.ResourceNotFoundException:
        kw = {"Name": name, "SecretString": value, "Description": "Gamescope console: footage source credential (rclone.conf)",
              "Tags": [{"Key": k, "Value": str(v)} for k, v in tags.items()]}
        if kms_key:
            kw["KmsKeyId"] = kms_key
        return sm.create_secret(**kw)["ARN"]


def secret_name(game_slug: str, what: str) -> str:
    return f"gamescope/sources/{game_slug}/{what}"


# ── can the next box reach Drive? ───────────────────────────────────────────────────────────────
# The console never reads a secret (README; tests/test_iam_policy.py), so it cannot ask Google about the token in SSM.
# What it sees without reading it: when that parameter was last written and what the last box's first listing answered.
# Our own client's token has never been seen alive past about 7 days (cob 24 Oct, eve2 2 Nov), the life Google gives a
# Testing app, so an older token stops the Copy BEFORE a box is paid for; a refusal on the box stops it right after.
LEGACY_PARAM = "/gamescope/rclone-conf"
TOKEN_DAYS = 7
DRIVE_STOPS = ("stale", "refused")
REFUSED_RE = re.compile(r"invalid_grant|Drive listing failed", re.I)


def drive_refused(log_text: str) -> bool:
    """The box stopped at its first Drive listing (cloud/match/ingest_box.sh, exit 4)."""
    return bool(REFUSED_RE.search(log_text or ""))


def refusal_words(log_text: str) -> str:
    if "invalid_grant" in (log_text or ""):
        return "Google refused the Drive token at the box's first listing, so the box stopped. The steps are on the Copy tab."
    return "The box could not list the Drive folder, so it stopped. The steps are on the Copy tab."


def token_written(sess, region: str):
    """When the SSM Drive token was last stored; None when that cannot be seen. Never fails a page."""
    try:
        ps = sess.client("ssm", region_name=region).describe_parameters(
            ParameterFilters=[{"Key": "Name", "Option": "Equals", "Values": [LEGACY_PARAM]}])["Parameters"]
    except Exception:              # noqa: BLE001 -- no credentials, no permission, no network: unknown, not a stop
        return None
    return ps[0].get("LastModifiedDate") if ps else None


def drive_steps(auth: str, *, region: str = "", profile: str | None = None, folder: str = "", remote: str = "gdrive",
                identity: str | None = None, edge: bool = False) -> list[dict]:
    """What the operator does, each step {text, code?}: the commands carry this game's folder, region and profile.
    No command prints the token: it goes from rclone to a file to SSM, and the file is removed."""
    if auth == "service_account":
        return [{"text": f"In Drive, share the match folder with {identity or 'the service account'} as Viewer."},
                {"text": "Check that the Google Drive API is enabled on the service account's Google Cloud project."},
                {"text": "Press Check again, then copy."}]
    if auth == "oauth":
        return [{"text": "On the Footage tab, choose Change the source, then As the Drive owner, and sign in again."},
                {"text": "Publish the OAuth consent screen when you can: in Testing, Google expires the token after 7 days."}]
    tmp = r'"$env:TEMP\gdrive.conf"'
    # the profile the console signs in with; none = the AWS CLI's default credentials, which the console uses too
    prof = f" --profile {profile}" if profile else ""
    return [
        {"text": "In PowerShell on this laptop. Press Enter at each question (refresh the token: yes; use the web "
                 "browser: yes; a Shared Drive: no). A browser opens: sign in as the Drive owner and allow.",
         "code": f"rclone config reconnect {remote}:"},
        {"text": "This should list the record folder." if edge else "This should list the camera folders.",
         "code": f"rclone lsd {remote}:" + (f" --drive-root-folder-id {folder}" if folder else "")},
        {"text": "Put this one remote in a file. Passed inline, PowerShell strips the token's quotes and the next box dies.",
         "code": f"rclone config show {remote} | Out-File -Encoding ascii {tmp}"},
        {"text": "Store it for the boxes.",
         "code": f"aws ssm put-parameter --region {region or '<region>'} --name {LEGACY_PARAM} --type SecureString "
                 f"--value {tmp.replace(chr(34) + '$env', chr(34) + 'file://$env')} --overwrite{prof}"},
        {"text": "Remove the file: it holds the token.", "code": f"Remove-Item {tmp}"},
        {"text": "Press Check again. To stop this coming back: publish the app (Google Auth Platform, Audience) or connect "
                 "a service account on the Footage tab, when you can."},
    ]


def _utc(d):
    return d.replace(tzinfo=datetime.timezone.utc) if d is not None and d.tzinfo is None else d


def drive_check(auth: str, *, written=None, refused_at=None, connected_at=None, now=None, **step_args) -> dict:
    """state: ok | unknown (the token's age cannot be seen) | stale (older than a Testing app's token lives) | refused
    (the last box stopped at its listing and the credential has not changed since). stale and refused stop a Copy."""
    now, written, refused_at, connected_at = (_utc(now) or datetime.datetime.now(datetime.timezone.utc), _utc(written),
                                              _utc(refused_at), _utc(connected_at))
    legacy = auth == "legacy_ssm"
    # `refresh` = the same steps at any time (the Copy tab keeps them one click away, 28 Nov: "If the GDrive token has
    # expired ... give the steps right there to refresh it again"); `steps` only on a stop, shown open
    out = {"auth": auth, "state": "ok", "title": "", "why": "", "steps": [], "refresh": drive_steps(auth, **step_args),
           "token_life_days": TOKEN_DAYS if legacy else None}
    if written is not None:
        out.update(token_written=written.isoformat(), token_days=round((now - written).total_seconds() / 86400, 1))
    changed = written if legacy else connected_at
    if refused_at is not None and not (changed is not None and changed > refused_at):
        out.update(state="refused", title="The box could not reach Google Drive", why={
            "service_account": "The last box could not list the match folder through this service account, so nothing was copied.",
            "oauth": "Google refused the Drive owner's token at the last box's first listing, so nothing was copied.",
        }.get(auth, "Google refused the Drive token at the last box's first listing, so nothing was copied."))
    elif legacy and written is None:
        out["state"] = "unknown"
    elif legacy and out["token_days"] >= TOKEN_DAYS:
        out.update(state="stale", title="Refresh the Drive token first",
                   why=f"The token was last stored {int(out['token_days'])} days ago. Google expires it after {TOKEN_DAYS} days "
                       "while our Google app is in Testing, so a box would stop at its first listing. "
                       "If the app is published, the token is still good and you can go on anyway.")
    if out["state"] in DRIVE_STOPS:
        out["steps"] = drive_steps(auth, **step_args)
    return out
