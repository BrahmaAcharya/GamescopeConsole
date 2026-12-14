"""The console service: the API, the background sync, and the built front end."""
from __future__ import annotations

import asyncio
import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import config, db
from .auth import COOKIE, STORE

log = logging.getLogger("gsconsole")
CSRF_HEADER = "x-console"


async def _sync_loop(app: FastAPI):
    from .services import sync
    while True:
        await asyncio.sleep(config.poll_seconds())
        try:
            await asyncio.to_thread(sync.tick)
        except Exception as e:     # noqa: BLE001 -- the loop must survive any one bad tick
            log.warning("sync tick failed: %s", e)


@asynccontextmanager
async def lifespan(app: FastAPI):
    task = None
    if config.database_setting().url:
        try:
            db.engine()
            if db.current_revision() != db.head_revision():
                db.migrate()
        except Exception as e:     # noqa: BLE001 -- the setup page shows the reason
            log.warning("database not ready: %s", e)
    try:                           # what a restart left of a slice job (no job can be live yet)
        from .services import slices
        await asyncio.to_thread(slices.sweep_orphans, True)
    except Exception as e:         # noqa: BLE001 -- never fail the start-up over a leftover folder
        log.warning("slice sweep failed: %s", e)
    if not app.state.no_sync:
        task = asyncio.create_task(_sync_loop(app))
    yield
    if task:
        task.cancel()


def _drop_shell_profile() -> None:
    """Every environment names its own profile, and every role / SSO session is built from explicit keys. A shell's
    AWS_PROFILE (fleet.ps1 sets `gamescope`; compose passed it through) became the profile of those key-built
    sessions and failed them on a key folder that lacks it -- even empty, botocore looks for a profile named ''
    (5 Oct, the first IAM user + MFA sign-in). So the console ignores it."""
    import os
    for k in ("AWS_PROFILE", "AWS_DEFAULT_PROFILE"):
        if k in os.environ:
            log.info("ignoring %s=%r from the environment: each AWS environment names its own profile", k, os.environ[k])
            os.environ.pop(k)


def create_app(*, no_sync: bool = False) -> FastAPI:
    _drop_shell_profile()
    app = FastAPI(title="Gamescope Console", version=config.VERSION, lifespan=lifespan,
                  docs_url="/api/docs", openapi_url="/api/openapi.json", redoc_url=None)
    app.state.no_sync = no_sync

    @app.middleware("http")
    async def guard(request: Request, call_next):
        path = request.url.path
        if path.startswith("/api/") and request.method not in ("GET", "HEAD", "OPTIONS") \
                and request.headers.get(CSRF_HEADER) != "1" and not path.startswith("/api/oauth/"):
            return JSONResponse({"detail": "missing the console header"}, status_code=403)
        t0 = time.time()
        try:
            resp = await call_next(request)
        except Exception as e:     # noqa: BLE001
            log.exception("unhandled %s %s", request.method, path)
            _record_failure(request, 500, str(e))
            return JSONResponse({"detail": f"the console hit an error: {type(e).__name__}: {e}"}, status_code=500)
        if path.startswith("/api/") and request.method not in ("GET", "HEAD") and resp.status_code >= 400:
            _record_failure(request, resp.status_code, None)
        resp.headers["X-Elapsed-Ms"] = str(int((time.time() - t0) * 1000))
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "same-origin"
        resp.headers["X-Frame-Options"] = "DENY"
        return resp

    _error_handlers(app)
    from .api import (auth, boxes, calibration, delivery, environments, events, fleet, games, ingest, marks, monitor,
                      players, review, rerun, setup, slices, sources, system, edge, capture, phones)
    for r in (setup.router, auth.router, environments.router, games.router, sources.router, marks.router,
              calibration.router, ingest.router, fleet.router, monitor.router, review.router, delivery.router,
              rerun.router, slices.router, events.router, players.router, boxes.router, system.router, edge.router, phones.router,
              capture.router):
        app.include_router(r)

    static = config.static_dir()
    if static:
        app.mount("/assets", StaticFiles(directory=static / "assets"), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        def spa(full_path: str):
            if full_path.startswith("api/"):
                return JSONResponse({"detail": "not found"}, status_code=404)
            f = static / full_path
            if full_path and f.is_file() and static in f.resolve().parents:
                return FileResponse(f)
            return FileResponse(static / "index.html", headers={"Cache-Control": "no-store"})
    return app


def _error_handlers(app: FastAPI):
    """AWS trouble reads as one plain line with the right status: an expired sign-in sends the page to sign-in."""
    from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError

    from .cv import CvMissing

    def j(status, msg):
        return JSONResponse({"detail": msg}, status_code=status)

    @app.exception_handler(PermissionError)
    async def _perm(request: Request, e: PermissionError):
        msg = str(e) or "not allowed"
        if "development sign-in" in msg:
            return j(503, "This is a development preview with no AWS credentials: AWS actions are switched off.")
        return j(401 if "expired" in msg else 403, msg)

    @app.exception_handler(NoCredentialsError)
    async def _nocred(request: Request, e):
        return j(401, "No AWS credentials in this session -- sign in again")

    @app.exception_handler(ClientError)
    async def _client(request: Request, e: ClientError):
        er = e.response.get("Error", {})
        code, msg = er.get("Code", "Error"), er.get("Message", "")
        op = getattr(e, "operation_name", "")
        if code in ("ExpiredToken", "ExpiredTokenException", "UnrecognizedClientException", "InvalidClientTokenId"):
            return j(401, "Your AWS session has expired -- sign in again")
        if code in ("AccessDenied", "AccessDeniedException", "UnauthorizedOperation", "Forbidden"):
            return j(403, f"AWS refused {op}: your role lacks this permission ({msg[:200]})")
        return j(502, f"AWS {op} failed: {code}: {msg[:300]}")

    @app.exception_handler(BotoCoreError)
    async def _boto(request: Request, e):
        return j(502, f"AWS could not be reached: {e}")

    @app.exception_handler(CvMissing)
    async def _cv(request: Request, e):
        return j(503, str(e))


def _record_failure(request: Request, status: int, err: str | None):
    if not config.database_setting().url:
        return
    try:
        from . import models
        cs = STORE.get(request.cookies.get(COOKIE))
        with db.session() as s:
            s.add(models.AuditLog(actor=cs.identity.arn if cs else None, action=f"request {request.method} {request.url.path}",
                                  outcome="error", error=(err or f"HTTP {status}")[:2000], details={"status": status}))
    except Exception:              # noqa: BLE001
        pass


app = create_app()
