"""Signing in to AWS and holding the session.

Every console session signs in. Three ways:

* sso -- IAM Identity Center device authorisation: the console shows a code, you approve it in your browser with
  your password and MFA, the console receives role credentials for the session. Nothing is written to disk.
* mfa_role -- an IAM user whose only right is to assume the operator role, and only with a fresh MFA code typed
  at sign-in; the role's temporary credentials stay in memory (the interim until Identity Center).
* profile -- a named AWS CLI profile (long-lived keys in ~/.aws). The bridge until Identity Center is switched on;
  the page says so on every screen.

Sessions live in this process's memory only: restarting the container signs everybody out.
"""
from __future__ import annotations

import datetime as dt
import re
import secrets
import threading
import time
from dataclasses import dataclass, field

import boto3
from botocore.exceptions import ClientError

COOKIE = "gs_session"
SESSION_HOURS = 12


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


@dataclass
class Identity:
    arn: str
    account: str
    user_id: str
    name: str

    @classmethod
    def from_sts(cls, sess: boto3.Session) -> "Identity":
        r = sess.client("sts").get_caller_identity()
        arn = r["Arn"]
        name = arn.rsplit("/", 1)[-1]
        return cls(arn=arn, account=r["Account"], user_id=r["UserId"], name=name)


class CredentialSource:
    """Produces a boto3.Session for the signed-in operator, refreshing role credentials when they near expiry."""

    mode = "none"

    def session(self, region: str | None = None) -> boto3.Session:  # pragma: no cover - interface
        raise NotImplementedError

    def expires_at(self) -> dt.datetime | None:
        return None


class ProfileSource(CredentialSource):
    mode = "profile"

    def __init__(self, profile: str | None):
        self.profile = profile or None

    def session(self, region=None):
        return boto3.Session(profile_name=self.profile, region_name=region)


class MfaRoleSource(CredentialSource):
    """IAM user + MFA (the interim until the organisation's Identity Center hands out a console user): the user's
    long-lived keys (an AWS profile) are allowed exactly one thing -- assume the operator role -- and the role's
    trust policy demands a fresh MFA code. The role's temporary credentials stay in memory; when they end, the
    operator signs in again with a new code (nothing refreshes them: that would need the phone)."""

    mode = "mfa_role"

    def __init__(self, creds: dict):
        self.creds = creds
        self.expiry = creds["Expiration"]

    @staticmethod
    def session_name(base: boto3.Session) -> str:
        """console-<IAM user name>: the role session -- so CloudTrail and the console's audit name the person."""
        arn = base.client("sts").get_caller_identity()["Arn"]
        return re.sub(r"[^\w+=,.@-]", "-", "console-" + arn.rsplit("/", 1)[-1])[:64]

    @classmethod
    def assume(cls, profile: str | None, role_arn: str, mfa_serial: str, code: str, hours: int,
               region: str | None = None) -> "MfaRoleSource":
        base = boto3.Session(profile_name=profile or None, region_name=region)
        r = base.client("sts").assume_role(RoleArn=role_arn, RoleSessionName=cls.session_name(base),
                                           SerialNumber=mfa_serial, TokenCode=code, DurationSeconds=int(hours) * 3600)
        return cls(r["Credentials"])

    def session(self, region=None):
        if utcnow() >= self.expiry:
            raise PermissionError("your sign-in has expired -- sign in again")
        c = self.creds
        return boto3.Session(aws_access_key_id=c["AccessKeyId"], aws_secret_access_key=c["SecretAccessKey"],
                             aws_session_token=c["SessionToken"], region_name=region)

    def expires_at(self):
        return self.expiry


class SsoSource(CredentialSource):
    mode = "sso"

    def __init__(self, sso_region: str, account_id: str, role_name: str, access_token: str, token_expiry: dt.datetime):
        self.sso_region, self.account_id, self.role_name = sso_region, account_id, role_name
        self.access_token, self.token_expiry = access_token, token_expiry
        self._creds = None
        self._creds_exp = utcnow()
        self._lock = threading.Lock()

    def _refresh(self):
        sso = boto3.client("sso", region_name=self.sso_region)
        rc = sso.get_role_credentials(roleName=self.role_name, accountId=self.account_id,
                                      accessToken=self.access_token)["roleCredentials"]
        self._creds = rc
        self._creds_exp = dt.datetime.fromtimestamp(rc["expiration"] / 1000, dt.timezone.utc)

    def session(self, region=None):
        with self._lock:
            if self._creds is None or self._creds_exp - utcnow() < dt.timedelta(minutes=5):
                if utcnow() >= self.token_expiry:
                    raise PermissionError("your sign-in has expired -- sign in again")
                self._refresh()
            c = self._creds
        return boto3.Session(aws_access_key_id=c["accessKeyId"], aws_secret_access_key=c["secretAccessKey"],
                             aws_session_token=c["sessionToken"], region_name=region)

    def expires_at(self):
        return self.token_expiry


@dataclass
class ConsoleSession:
    token: str
    identity: Identity
    source: CredentialSource
    environment_id: int | None
    created: dt.datetime = field(default_factory=utcnow)
    expires: dt.datetime = field(default_factory=lambda: utcnow() + dt.timedelta(hours=SESSION_HOURS))
    last_used: dt.datetime = field(default_factory=utcnow)

    @property
    def alive(self) -> bool:
        exp = self.expires
        src = self.source.expires_at()
        if src and src < exp:
            exp = src
        return utcnow() < exp

    def aws(self, region: str | None = None) -> boto3.Session:
        return self.source.session(region)

    def public(self) -> dict:
        src_exp = self.source.expires_at()
        exp = min(self.expires, src_exp) if src_exp else self.expires
        return {"name": self.identity.name, "arn": self.identity.arn, "account": self.identity.account,
                "mode": self.source.mode, "environment_id": self.environment_id,
                "signed_in_at": self.created.isoformat(), "expires_at": exp.isoformat()}


class SessionStore:
    def __init__(self):
        self._s: dict[str, ConsoleSession] = {}
        self._flows: dict[str, dict] = {}
        self._lock = threading.Lock()

    def create(self, identity: Identity, source: CredentialSource, environment_id: int | None) -> ConsoleSession:
        tok = secrets.token_urlsafe(32)
        s = ConsoleSession(tok, identity, source, environment_id)
        with self._lock:
            self._s[tok] = s
        return s

    def get(self, token: str | None) -> ConsoleSession | None:
        if not token:
            return None
        with self._lock:
            s = self._s.get(token)
            if s and not s.alive:
                del self._s[token]
                return None
        if s:
            s.last_used = utcnow()
        return s

    def drop(self, token: str | None) -> None:
        with self._lock:
            self._s.pop(token or "", None)

    def latest(self) -> ConsoleSession | None:
        """The most recently used live session -- the background sync acts with it."""
        with self._lock:
            live = [s for s in self._s.values() if s.alive]
        return max(live, key=lambda s: s.last_used) if live else None

    # ── SSO device flows ─────────────────────────────────────────────────────────────────────
    def start_flow(self, start_url: str, sso_region: str) -> dict:
        oidc = boto3.client("sso-oidc", region_name=sso_region)
        reg = oidc.register_client(clientName="gamescope-console", clientType="public")
        auth = oidc.start_device_authorization(clientId=reg["clientId"], clientSecret=reg["clientSecret"],
                                               startUrl=start_url)
        fid = secrets.token_urlsafe(16)
        flow = {"client_id": reg["clientId"], "client_secret": reg["clientSecret"], "device_code": auth["deviceCode"],
                "interval": auth.get("interval", 5), "expires": time.time() + auth.get("expiresIn", 600),
                "sso_region": sso_region, "next_poll": 0.0}
        with self._lock:
            self._flows[fid] = flow
        return {"flow_id": fid, "user_code": auth["userCode"], "verification_uri": auth["verificationUri"],
                "verification_uri_complete": auth.get("verificationUriComplete") or auth["verificationUri"],
                "expires_in": auth.get("expiresIn", 600), "interval": auth.get("interval", 5)}

    def poll_flow(self, fid: str) -> dict:
        """{state: pending | done | expired | denied, access_token?, token_expiry?}."""
        with self._lock:
            flow = self._flows.get(fid)
        if not flow:
            return {"state": "expired"}
        if time.time() > flow["expires"]:
            self._flows.pop(fid, None)
            return {"state": "expired"}
        if time.time() < flow["next_poll"]:
            return {"state": "pending"}
        oidc = boto3.client("sso-oidc", region_name=flow["sso_region"])
        try:
            tok = oidc.create_token(clientId=flow["client_id"], clientSecret=flow["client_secret"],
                                    grantType="urn:ietf:params:oauth:grant-type:device_code",
                                    deviceCode=flow["device_code"])
        except ClientError as e:
            code = e.response.get("Error", {}).get("Code", "")
            if code == "AuthorizationPendingException":
                flow["next_poll"] = time.time() + flow["interval"]
                return {"state": "pending"}
            if code == "SlowDownException":
                flow["interval"] += 5
                flow["next_poll"] = time.time() + flow["interval"]
                return {"state": "pending"}
            if code == "ExpiredTokenException":
                self._flows.pop(fid, None)
                return {"state": "expired"}
            self._flows.pop(fid, None)
            return {"state": "denied", "error": code or str(e)}
        self._flows.pop(fid, None)
        return {"state": "done", "access_token": tok["accessToken"],
                "token_expiry": utcnow() + dt.timedelta(seconds=int(tok.get("expiresIn", 3600)))}


STORE = SessionStore()
