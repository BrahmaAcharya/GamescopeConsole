# Gamescope Console -- working notes

The operator app over the CV match pipeline (`D:\Gamescope\CV`). Read README.md first; design artifact:
https://claude.ai/artifact/HgQQeHYcU59NSBDZD98m3C (signed off 1 Oct 2026). Thread state: docs/THREAD.md.

## Working agreement (the CV repo's, unchanged)

- **Never act on the outside world yourself**: no AWS / S3 / SQS / Drive / the club app call from the assistant --
  not even read-only. The app makes those calls when the USER runs it. Tests use moto; local previews use the
  development sign-in (`--dev-signin`, no AWS credentials).
- Commit only for doc-sync / when asked; **never push**.
- The user is in India: no time-of-day framing in copy or chat; durations, not "tonight".
- Discuss before building pipeline behaviour (CV changes are opt-in, pinned by tests, defaults byte-identical).

## Conventions

- Copy is written from the operator's side: steps by their names ("Find players and the ball"), the codes (9c) only
  in a step's details. Plain sentences, no mannered devices.
- The look: `frontend/src/styles.css` tokens (light, hairlines, one cyan accent) -- signed off from the sample.
- Every state-changing route records an audit row (`deps.audit`); failures are recorded by the middleware.
- Secrets: write-only to Secrets Manager / SSM; never stored in the database, never logged (`deps.scrub`).
- Timestamps are UTC in the database (`models.UTCDateTime`); the page shows the browser's local time.
- The CV modules are imported through `gsconsole.cv` (`hub_store`, `hub_queue`, `mod`) with the operator's session.
- **A screen shows its data instantly (the user's rule, 27 Oct):** one request, answered from ONE database round
  trip (`services/snapshot.py` is the pattern: every table as a JSON array inside one SELECT); the top level first,
  the rest on a click; the page paints from this browser's copy (`lib/cache.ts` `useCachedQuery`) and checks with
  the server in the background; a Refresh button asks again. Count the statements (tests/test_dashboard.py) before
  calling a screen done.

## Run / test

```
.venv\Scripts\python.exe scripts\dev_server.py --db sqlite:///C:/tmp/console.db --dev-signin
cd backend; ..\.venv\Scripts\python.exe -m pytest -q
# the same suite on a scratch Postgres (a local docker, never RDS) -- run it for anything touching SQL:
#   docker run -d --name gs-scratch-pg -e POSTGRES_PASSWORD=scratch -e POSTGRES_USER=gs -e POSTGRES_DB=gs -p 127.0.0.1:5433:5432 postgres:16-alpine
#   $env:CONSOLE_TEST_PG = "postgresql://gs:scratch@127.0.0.1:5433/gs"; cd backend; ..\.venv\Scripts\python.exe -m pytest -q
cd frontend; npx tsc -p tsconfig.json --noEmit; npx vite build
```
