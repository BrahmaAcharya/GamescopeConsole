# Gamescope Console

The operator's app for the match pipeline: create a game, connect its footage (Google Drive or S3), set the phase
marks, copy the originals, calibrate on a sample, plan and cut, start the fleet, watch every step with time left,
review the names, ship to the club's app, and re-run any game from any step. It drives the CV pipeline
(`D:\Gamescope\CV`) and the AWS fleet that already exist; it records every game, run, step, mark, delivery and
action in PostgreSQL.

Design (signed off 1 Oct 2026): https://claude.ai/artifact/HgQQeHYcU59NSBDZD98m3C · look and feel:
https://claude.ai/artifact/MwP5cYWX6sm6sUZG416iXk

## Run it

**Container (the intended way).** Docker Desktop running, then:

```powershell
D:\Gamescope\Console\scripts\console_up.ps1
```

It asks for the database connection string once per PowerShell window (typed hidden, kept in that window's
`$env:CONSOLE_DATABASE_URL` only, never on disk), then rebuilds and starts the container; run it again from the same
window after a code change and it does not ask (`-NoBuild` = start only, `-NewDatabase` = ask again). The schema and
`AWS_DIR` come from `.env` beside `docker-compose.yml` (copy `.env.example`; git-ignored, no secret in it). The web
page then asks only for the MFA code. `restart` keeps the container as it was created: a code change or a changed
`.env` needs the script (an `up`).

**A schema of its own.** `CONSOLE_DB_SCHEMA` (or the Schema field on the first screen) puts every console table,
Alembic's version table included, in that schema; every connection sets `search_path` to it alone, so `public` is
never touched. Lower-case letters, digits and `_`. The console creates the schema on first launch when its database
user may (CREATE on the database); otherwise the database owner runs this once:

```sql
CREATE SCHEMA gamescope AUTHORIZATION <console user>;
-- or, when someone else owns it:  GRANT USAGE, CREATE ON SCHEMA gamescope TO <console user>;
```

The first screen checks those rights before writing anything and names the missing one. A different schema is a
different (empty) console, so the backfill takes the same `--schema` (or reads `CONSOLE_DB_SCHEMA`).

Open http://localhost:8080. The compose file mounts the CV checkout read-only at `/cv` (the console pushes that
exact code to the fleet), the pulled windows at `/pulls` (the review queue reads them), a data volume, and -- only
while sign-in is the AWS-profile bridge -- `~/.aws` read-only. `docker compose down` stops it; nothing is lost
(state is in the database and S3).

**On this machine without Docker (development).**

```powershell
.venv\Scripts\python.exe scripts\dev_server.py --db "postgresql://..." [--schema gamescope]   # http://127.0.0.1:8080
cd frontend; npm run dev                                                        # http://localhost:5173 (hot reload, proxies /api)
```

## First launch

1. **Database.** Paste the connection string; the console tests it and creates its tables (Alembic migrations).
   Short-term the string sits on the data volume (owner-only) or in `CONSOLE_DATABASE_URL`; next is IAM sign-in to
   RDS, after which no database password exists anywhere.
2. **Environment.** Name, region, how you sign in, and the fleet (paste `worker_aws.json` + `image.json` from the
   match folder to fill it in). Then **Settings → Check the environment**: every piece of the fleet is checked, and
   two fixes are one click (the ingest role reading console secrets; Session Manager instead of SSH keys).
3. **Sign in.** IAM Identity Center (password + MFA every session, credentials in memory only); or an IAM user +
   MFA (below) when the organisation's Identity Center is not yours to change; or, as a last bridge, an AWS
   profile (the banner says so on every screen).

### IAM user + MFA (when Identity Center is run by someone else)

Inside the fleet's account, with an admin login: a user whose ONLY right is to assume an operator role, and a role
that trusts only that user and only with MFA. The console asks for the 6-digit code at every sign-in; the role's
credentials (1-12 h, at most the role's maximum session) stay in memory. The three policies are generated:

```powershell
.venv\Scripts\python.exe scripts\operator_policy.py --trust-for <user ARN>          # the role's trust policy
.venv\Scripts\python.exe scripts\operator_policy.py --worker-aws <match>\worker_aws.json   # the role's permissions
.venv\Scripts\python.exe scripts\operator_policy.py --user-policy-for <role ARN>     # the user's only permission
```

Keep the user's access key in a folder of its own (`aws configure --profile <name>` with `AWS_SHARED_CREDENTIALS_FILE`
/ `AWS_CONFIG_FILE` pointing there) and set `AWS_DIR` to that folder before `docker compose up`, so the container
sees that one key and nothing else from your `.aws`. Settings → IAM user + MFA: the profile, the session hours, the
role ARN and the MFA device ARN.

### Switching on IAM Identity Center (once, in the AWS console)

1. AWS Organizations → create an organization (free; the gamescope account becomes its management account).
2. IAM Identity Center → enable → create your user, turn on MFA.
3. Permission sets: an **operator** set (custom, inline policy below) and an **admin** set (AdministratorAccess,
   for the environment check's two IAM fixes and break-glass) -- assign both to your user on the fleet's account.
   The operator policy is written from the environment, never by hand:
   ```powershell
   .venv\Scripts\python.exe scripts\operator_policy.py --worker-aws <match folder>\worker_aws.json
   ```
   (after sign-in, Settings → Operator permission set shows the same, from the saved environment). It allows what
   the console does and nothing else: no IAM writes, no secret reads, no deletes; `tests/test_iam_policy.py` fails
   if the console gains an AWS call the policy does not cover.
4. In the console: Settings → sign-in method Identity Center, the start URL, region, account and permission set.
5. Only after the laptop tools have an Identity Center profile too (`aws configure sso`; fleet.ps1 / fetch_clip /
   the cloud scripts read the `gamescope` profile's long-lived keys today): delete those access keys, and the
   `gamescope-gpu` key pair once no box needs SSH.

## Load the games processed before the console

Offline (reads the match folder only; no AWS, no network):

```powershell
.venv\Scripts\python.exe scripts\backfill_processed.py --db "postgresql://..." --schema <schema> --folder D:\Gamescope\Cobham-19-Sep `
    --pulls-root /pulls --fixture c19:h1=e31cd761-ba8f-4bff-a750-f5ea8cb36ba2 --fixture c19:h2=bf5ea58c-b6bb-46e3-8098-1635433daabe
```

It loads c19, the sample (smp) and the smokes: plans, windows, 90+ units with every step's timing from their logs,
the join numbers, the cached datasets, and the review marks file. Re-running replaces the imported rows only. With
`--receipts <folder>` holding `receipts_<fixture>.json` (fetched from the hub) each upload is marked confirmed.
The games join the console's environment and leave its settings alone: the only one there is, or `--env-name`;
several environments, an unknown name or an empty database without `--env-name` stop with what exists.

Then group them under one game (dry run first; it adds one row and moves nothing):

```powershell
.venv\Scripts\python.exe scripts\group_games.py --db "postgresql://..." --schema <schema> --name "Cobham 19 Sep" --slug cob19 --kind full `
    --run c19:full --run smp:sample --run smk:sample --run smk2:sample --ok smp            # then again with --write
```

## Games and runs

New game has two front doors, **Full game** and **Small clip**; the journey is the same, only the marks differ.

- A **game** owns the footage, the calibration (calibrate it, or start from another game's: outlines, maps and
  their sway reference come across, kit colours and the frame-lock are redone), one shared moment per camera
  (the calibration clip's coarse clock), and this opponent's **kit colours + keeper rules**.
- **Calibrating from scratch**: you click each camera's pitch outline on your machine and **Upload outlines**;
  **Prepare on a box** then runs the GPU steps on one GPU box (kit colours when you uploaded none, the anti-wobble with
  its reference frame, every player and the ball) while you do the frame-lock (W). The download script lays the box's
  work into your folder (CV `calib_prep.py unpack`), then `autocalib_mark.py` fits the maps and you upload the folder.
- Its **runs** are processed: a full game is a **sample** (two stretches: early 5 min on the calibration clip,
  late 5 min out of sample), your **OK** on its **Check** tab, then the **full game** (the four whistles) cut
  around the sample. A small-clip game is one **clip** run per stretch (1-2 min), shipped on its own fixture as
  "full game". A sample never ships.
- **Check**: each window's numbers (sway anchor, clock shift and whether 7a2 measured it, paint check, ground fit,
  the camera-pair box table, named players), written by its fusion unit as `acceptance.json`. The sway anchor and
  the clock are graded against thresholds from the Sep-19 / 05-Sep history (provisional); the paint check and the
  camera-pair table are shown but cannot certify a calibration (the paint check is blind to a map shifted off the
  pitch outline; the box table counts bodies the other camera never saw), so the by-eye check decides -- the pull
  command is on the page. A window done 15 minutes without numbers reads "missing". The full run refuses a sample
  made on another calibration, kit colours or frame-lock -- and its plan step refuses a sample whose stretch is
  not inside its own half (stretch 2 in the first half, a stretch across half-time, before the kick-off or past
  the final whistle), before anything is cut.
- **Slice**: any processed run, a part at a time (the halves; a sample's stretches; the clip). Click a start and an
  end on the part's bar (or type mm:ss), up to 10 minutes, and press Slice. The app pulls that stretch out of what
  the run already made -- the four cameras' 720p video, the data, the window worlds inspect_rig needs -- with your
  signed-in session, and shows its progress. Nothing is processed again. Downloads stay on the app's disk and are
  reused (Clear the slice cache frees them); only the finished slice lands on this machine, in
  `SLICES_ROOT\<run>\<run>_<part>_<mm>m<ss>-<mm>m<ss>\` (default `D:\Gamescope\Slices`) with a SLICE.txt saying what
  it is. The page then shows the two lines that open it in inspect_rig and scrubviz; you run them in PowerShell.
  A part can be sliced while its delivered data zip and 720p videos are in the hub (30 days; the page says until
  when, a full game's sample counting too). One slice runs at a time.
- **4K of one camera** (on the Slice tab, below the parts): for the jersey numbers the 720p cannot show. Pick the
  part, the camera, a start and an end -- mm:ss (or mm:ss.s) on the part's clock, or `m<frame>`, the frame inspect_rig
  shows (an end frame is included) -- any length. The app cuts that camera's own 4K recording out of the hub's window
  files (stream copy, nothing re-encoded) on the frame-lock the data was built on, and puts each frame's `m<frame>` on
  a subtitle line (VLC shows it; `V` toggles) and in `frames.csv`. It lands as
  `SLICES_ROOT\<run>\<run>_<part>_<mm>m<ss>-<mm>m<ss>_m<first>-m<last>_<camera>_4k\<camera>_4k.mp4` (HEVC: VLC plays
  it). The size is shown before you start (about 5.6 MB a second of one camera); the download resumes from the app's
  cache after a cancel or a failure. The card greys out a stretch whose 4K the hub no longer holds (its 30 days).
- **Verify** (between Review and Ship; not on a sample): the goals the events layer found in each part's newest data
  zip, in match order with the running score. Type your name once (Answering as: every verdict records it). Each goal
  card plays the GOAL CAMERA's 720p (the camera nearest the goal the scorer attacks; 3 s before the strike to 1 s after
  the arrival, looping, the half frame burned into the picture) -- click the goal mouth on it for a 4K CLOSE-UP of that
  camera around the point (its own 4K, on the frame-lock the data was built on, while the hub holds it). Below: the
  machine's reading and its candidates' square-on crops (from the pulled windows, as on Review). Answer with the keys
  (Space, arrows, 1-5 a candidate, Tab scorer / assist, # a number, O own goal, U unknown, X twice not a goal, Enter
  save + next, n / p); the machine's pick is filled in only when it was sure (high / medium), and Enter saves only
  after the loop played once or you scrubbed past the strike. A verdict on a body the roster has no number for can also
  name it in the roster (a Review mark: it rides the next Review re-run). **Preview apply** re-runs the part's events on
  its newest zip with your verdicts and lists every row that changes -- green inside a judged goal, red elsewhere (the
  app's code may differ from the code that built the zip; red needs your yes) -- and nothing is written until **Upload**:
  the verdict file every later fleet build reads (`<match>/events_hitl/<match>_<part>.json`), then the zip as the next
  version (a changed score re-events the next part too). Refused while a re-run or a data unit is live. Ship refuses a
  part whose newest zip does not carry every verdict. A laptop verdict file (the confirm page's `events_hitl.json`)
  imports on the tab with its author and time. The clips, crops and close-ups stay on the app's disk.

- **Edge record** (the third front door; CV-TwoCamera's chain, twocam-23): one camera's record from the phone or an
  NVR -- the boxes, track ids and crops made while it recorded. Footage: the Drive folder that HOLDS the record
  folder (one file starting with `mosaic`, `proxy.mp4`, `coords.jsonl`; `meta.json` / `run_summary.json` come along;
  the 4K is left in Drive). Copy: the copy box, unchanged (the record folder is its one "camera"). Whistles: the four
  marks on `proxy.mp4`. Kit: **Prepare** launches one GPU box (CV-TwoCamera's `cloud/boot.sh`, mode prep, the worker
  role) that turns the whistles into frames, writes the plan of 5-minute chunks, and groups the tracks of a 5-minute
  stretch of each half by shirt colour (k-means) with a sheet of each group; give each group its role (team A / B with
  its colour, keeper, official, other, or leave a mixed group out). Process: N GPU boxes (spot optional) take the kit
  table, the chunks and each half's link + viewer clip by claim files in the hub; one row per unit with its step and
  the time left. Clips: 6-hour links and the PowerShell lines that fetch each half's clip; CV-TwoCamera's
  `viewer/serve.py` opens them. The code pushed to the boxes is the CV-TwoCamera checkout (mounted read-only at
  `/twocam`, `code/twocam-*.tar` + `code/TWOCAM_CURRENT`); the CV code the chain borrows is the usual `code/CURRENT`.
- **The Games screen** (the dashboard) is one request answered from one database round trip: every game with
  its runs and their journeys. A game's runs fold under a `+`. The page paints at once from this browser's copy of
  its last answer (after the hourly sign-out too) and checks with the server in the background; **Refresh** asks
  again; while a game is processing it checks every 30 s on its own. Sign out clears the copy.

## The pipeline side

The console needs these in the CV checkout (all opt-in; every existing command is unchanged):

| What | Where |
|---|---|
| Re-runs (`rerun` message field, `<uid>@r<id>` units, `RERUN_SUPPORTED`) | `pipeline/match_worker.py`, `match_deliver.py data --rerun` |
| Calibration sample + copy of the originals | `match_ingest.py sample` / `copy`, `pipeline/match_ingest.py` |
| The calibration prep on a box (8 + 8b + 9c of the sample) + its unpack | `calib_prep.py box` / `unpack`, `pipeline/calib_prep.py`, ingest_box.sh mode `prep` |
| The auto calibration (card 4; GamescopeCalib's tool + exporter in this container, mounted at `/gscalib`, the calibration folders at `/calibration`, the tool's page on 127.0.0.1:8766) | `services/autocal.py`, `scripts/gscalib_tool.py`; GamescopeCalib `calibtool`, `tools/export_cv.py` |
| S3 footage sources (`root_path`) | `pipeline/drive_fetch.py` |
| Box modes, Secrets Manager credentials, client roles, live log every 30 s | `cloud/match/ingest_box.sh`, `deliver_box.sh` |
| Verify: re-event a delivered zip; the hub's verdicts in every data build; the crop index cache | `pipeline/events_reship.py`, `match_deliver.build_data(hitl_of=)`, `pipeline/fetch_crops.py` |

## Layout

```
backend/gsconsole/       FastAPI service: config, db + models + migrations, auth (SSO / profile), api/*, services/*
  services/sync.py       S3 status files -> unit + step rows (live poll and the backfill share it)
  services/fleet.py      fleet.ps1's up / scale / down / ingest / deliver in boto3, the code push, prices, capacity
  eta.py                 the queue simulation behind every "time left"
  catalog.py             every step in words
frontend/src/            React + TypeScript (Vite): pages/, pages/game/<tab>.tsx, components/
scripts/                 backfill_processed.py, dev_server.py
```

## Tests

The suite runs on SQLite by default. Set `CONSOLE_TEST_PG` to a scratch Postgres URL (a local docker, never RDS) and
every test gets a schema of its own there -- run it for any change that touches SQL (a Postgres-only bug passed
the SQLite suite on 27 Oct).

```powershell
cd backend; ..\.venv\Scripts\python.exe -m pytest -q          # moto for AWS, SQLite; the c19 tests need the match folder
cd frontend; npx tsc -p tsconfig.json --noEmit; npm run build
```

## Security

- Every session signs in; credentials live in the process's memory and end with the session (or the container).
- Secrets go to AWS Secrets Manager write-only: the console creates or replaces them and never reads one back; the
  ingest role is the only reader. The audit log redacts anything that looks like a secret.
- Every write needs the console header (`X-Console: 1`) and the HttpOnly, SameSite=Strict session cookie.
- Every action -- yours, the backfill's, the auto top-up's -- is a row in `audit_log`.
- The club app's API is plain `http://` today; uploads run from inside AWS until it moves to HTTPS.
