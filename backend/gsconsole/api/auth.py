"""Sign in / out. Every console session proves who it is to AWS; the session cookie is HttpOnly + SameSite=Strict."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import models
from ..auth import COOKIE, STORE, Identity, ProfileSource, SsoSource
from ..deps import audit, environment_for, get_db, optional_session

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _set_cookie(resp: Response, request: Request, token: str):
    resp.set_cookie(COOKIE, token, httponly=True, samesite="strict", secure=request.url.scheme == "https", path="/")


def _remember(s: Session, ident: Identity) -> models.Operator:
    op = s.query(models.Operator).filter_by(arn=ident.arn).one_or_none()
    if not op:
        first = s.query(models.Operator).count() == 0
        op = models.Operator(arn=ident.arn, name=ident.name, role="admin" if first else "operator")
        s.add(op)
    op.last_seen = models.now()
    return op


@router.get("/me")
def me(cs=Depends(optional_session), s: Session = Depends(get_db)):
    if not cs:
        return {"signed_in": False}
    op = s.query(models.Operator).filter_by(arn=cs.identity.arn).one_or_none()
    return {"signed_in": True, **cs.public(), "role": op.role if op else "operator"}


class StartIn(BaseModel):
    environment_id: int | None = None


@router.post("/sso/start")
def sso_start(body: StartIn, s: Session = Depends(get_db)):
    env = environment_for(s, body.environment_id)
    if env.auth_mode != "sso":
        raise HTTPException(409, f"environment {env.name} signs in with a profile, not Identity Center")
    missing = [k for k in ("sso_start_url", "sso_region", "sso_account_id", "sso_role_name") if not getattr(env, k)]
    if missing:
        raise HTTPException(409, "Identity Center details missing: " + ", ".join(missing))
    try:
        flow = STORE.start_flow(env.sso_start_url, env.sso_region)
    except Exception as e:         # noqa: BLE001
        raise HTTPException(502, f"Identity Center did not answer: {e}") from e
    return {**flow, "environment_id": env.id}


class PollIn(BaseModel):
    flow_id: str
    environment_id: int | None = None


@router.post("/sso/poll")
def sso_poll(body: PollIn, request: Request, response: Response, s: Session = Depends(get_db)):
    env = environment_for(s, body.environment_id)
    r = STORE.poll_flow(body.flow_id)
    if r["state"] != "done":
        return {"state": r["state"], "error": r.get("error")}
    src = SsoSource(env.sso_region, env.sso_account_id, env.sso_role_name, r["access_token"], r["token_expiry"])
    try:
        ident = Identity.from_sts(src.session(env.region))
    except Exception as e:         # noqa: BLE001
        raise HTTPException(403, f"signed in, but the role could not be used: {e}") from e
    cs = STORE.create(ident, src, env.id)
    _remember(s, ident)
    audit(s, cs, "auth.sign_in", entity="environment", entity_id=env.id, details={"mode": "sso", "role": env.sso_role_name})
    _set_cookie(response, request, cs.token)
    return {"state": "done", **cs.public()}


@router.post("/profile")
def profile_sign_in(body: StartIn, request: Request, response: Response, s: Session = Depends(get_db)):
    env = environment_for(s, body.environment_id)
    if env.auth_mode != "profile":
        raise HTTPException(409, f"environment {env.name} signs in with Identity Center")
    src = ProfileSource(env.aws_profile)
    try:
        ident = Identity.from_sts(src.session(env.region))
    except Exception as e:         # noqa: BLE001
        raise HTTPException(403, f"the profile {env.aws_profile or '(default)'} could not sign in: {e}") from e
    cs = STORE.create(ident, src, env.id)
    _remember(s, ident)
    audit(s, cs, "auth.sign_in", entity="environment", entity_id=env.id, details={"mode": "profile", "profile": env.aws_profile})
    _set_cookie(response, request, cs.token)
    return {"state": "done", **cs.public()}


@router.post("/dev")
def dev_sign_in(request: Request, response: Response, s: Session = Depends(get_db)):
    """Local development only (CONSOLE_DEV_SIGNIN=1): a session with no AWS credentials, to look at the screens.
    Any AWS call in such a session fails. Never set the flag on a deployed console."""
    import os
    if os.environ.get("CONSOLE_DEV_SIGNIN") != "1":
        raise HTTPException(404, "not found")

    class NoAws(ProfileSource):
        mode = "dev"

        def session(self, region=None):
            raise PermissionError("development sign-in: no AWS credentials")

    env = environment_for(s, None)
    ident = Identity(arn="arn:aws:iam::000000000000:user/dev-preview", account="000000000000", user_id="DEV", name="dev-preview")
    cs = STORE.create(ident, NoAws(None), env.id)
    audit(s, cs, "auth.sign_in", details={"mode": "dev"})
    _set_cookie(response, request, cs.token)
    return {"state": "done", **cs.public()}


@router.post("/sign-out")
def sign_out(request: Request, response: Response, cs=Depends(optional_session), s: Session = Depends(get_db)):
    if cs:
        audit(s, cs, "auth.sign_out")
    STORE.drop(request.cookies.get(COOKIE))
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}
