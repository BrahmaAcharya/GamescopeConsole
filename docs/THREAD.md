# CONSOLE THREAD -- state (5 Oct 2026; thread 2 starts at "THREAD 2 -- start here" at the end)

Started 1 Oct 2026 from the scale thread's delivered match: "tie it all to a beautiful web application". The user
signed off the look (the sample page) and the design (the design artifact, 14 questions answered: internal operator
tool, hosted in a container the user starts and stops, RDS Postgres via a connection string for now, every other
recommendation accepted, the club app stays on http until its team moves it).

## Built (v0.1.0)

- **Backend** (FastAPI, SQLAlchemy 2, Alembic, psycopg 3): first launch (database -> environment -> sign-in),
  IAM Identity Center device sign-in + the AWS-profile bridge, sessions in memory, the console header + SameSite
  cookie, the audit log (every action; failures by middleware; secrets redacted), environment checks + two fixes
  (secrets access incl. assuming a client's role; Session Manager), games, sources (Drive service account, Drive
  owner OAuth, the legacy SSM token; S3 own account / client role with external id / keys) with write-only secrets,
  phase marks + per-camera kick-offs, copy / plan / cut launches (fleet.ps1's ingest in boto3, the code push),
  calibration (sample cut, setup.zip + download script, folder upload, the doors' checklist, the bundle, the lock
  block), provisioning (quotas, spot prices, on-demand prices, spot placement scores, the queue-simulated suggestion
  and curve), fleet up / scale / down / push-code, the auto on-demand top-up, the monitor (S3 status + logs -> unit and
  step rows; time left from eta.simulate on history-learned step times), unit log + retry, review (the HITL queue,
  crops from the hub, marks in the database), delivery (hub view, pending fixtures with a one-time password, upload
  box, receipts -> items, unconfirmed state), re-runs (preview, marks applied, the spec + messages), the backfill.
- **Frontend** (React 18 + TypeScript + Vite + TanStack Query), the signed-off look: setup, sign-in, games, new game,
  the game workspace (journey stepper + Overview / Source / Marks / Copy / Calibration / Plan / Process / Review /
  Ship / Re-run / Activity), Fleet, Activity, Settings.
- **CV side** (opt-in, tests pinned): re-runs in match_worker + match_deliver; match_ingest `sample` + `copy`;
  drive_fetch `root_path` (S3 sources); ingest_box.sh copy / sample modes, Secrets Manager credentials, client roles,
  S3 listing, live log every 30 s; deliver_box.sh live log.
- **Verified**: console tests 21 (moto for AWS: fleet, sources + secrets, environment check + fixes, the re-run flow);
  CV: 10 new pins (re-runs 5, sample / copy / S3 path 5), the full CV suite 2,012 passed + the 2 pre-existing
  test_preflight failures + 1 skipped; the c19 backfill on SQLite and on a real (embedded) Postgres:
  18 windows, 92 units, 584 step runs, 34 marks; the monitor reports 133.3 min and 50.1 unit-hours (the run's
  measured 2 h 13 m); the scheduler replays c19 within the real run's range.

## 1 Oct, later: a schema of its own

User question: a separate schema, not public. `CONSOLE_DB_SCHEMA` (or the first screen's Schema field; the
variable wins) -> every connection `SET SESSION search_path TO "<schema>"` (SQLAlchemy's on-connect recipe, before
the dialect reads current_schema; a plain SET also survives poolers that drop startup options), the schema created
on the first migration when the user may, else a refusal naming the DBA's one line; the first screen checks
USAGE / CREATE before writing; migrate refuses if current_schema() is not the schema. Backfill + dev_server take
`--schema`; compose passes the variable; Settings shows the schema (the old "Schema" row, which was the Alembic
revision, is now "Tables"). Verified on the embedded Postgres: tests 25 (+4: names, precedence, the tables in the
schema with public empty, a limited user refused then migrating into a DBA-made schema); the c19 backfill into
schema `gamescope` = 18 tables there, 0 in public, 4 games / 109 units / 686 step runs / 34 marks, the monitor
08:18:20 -> 10:31:41 (133.3 min) as before.

## 2 Oct: Identity Center set-up

The user set up the container on RDS with their own schema, and asked to set up Identity Center first (the backfill
later). The laptop's AWS calls used the `gamescope` profile's long-lived IAM user keys; the PEM is only the SSH key
pair. The operator permission set's inline policy is now WRITTEN FROM THE ENVIRONMENT (`services/iam_policy.py`;
`scripts/operator_policy.py --worker-aws` before sign-in, Settings -> Operator permission set after): every AWS call
the console makes, no IAM writes (the two env-check fixes = the admin set), no secret reads, no deletes, PassRole only
for the two fleet roles. `tests/test_iam_policy.py` scans the console + the pipeline modules it drives for AWS-shaped
calls and fails on any call the policy does not cover. Tests 29.

## 4 Oct: sign-in as its own identity -- IAM user + MFA (route B)

The user's organisation runs Identity Center from another account (the portal at <company>.awsapps.com, region
eu-west-2; account 047824596258 = "Gamescope-dev1", a member where the user holds AWSAdministratorAccess) -- enabling
it there would only make an account instance, which cannot grant account access. User ruling: the console must not
sign in as the user ("I wouldn't use my credentials to login to the app at all"); route A (a console user + the
operator permission set from the org's Identity Center admin) when that admin is back, route B now: a third sign-in
mode `mfa_role` -- an IAM user whose only right is sts:AssumeRole on an operator role whose trust policy names that
user and demands MFA; the sign-in page asks for the 6-digit code; `MfaRoleSource` holds the role's credentials in
memory (no refresh: a new code). Migration 0002 (role_arn, mfa_serial, role_hours). operator_policy.py prints the
role's trust policy (--trust-for) and the user's policy (--user-policy-for). The container should mount a folder
holding ONLY that user's key (AWS_DIR). The start URL pasted with the address bar's '/#' is now trimmed. Tests 34.

5 Oct, the first real IAM user + MFA sign-in: the assume-role succeeded, then the key-built role session failed
on AWS_PROFILE=gamescope passed in by compose from the user's shell (fleet.ps1 sets it; even an empty value fails:
profile ''). The console now drops AWS_PROFILE at start, compose no longer passes it, and AWS_DIR unset mounts an
empty ./.aws-console, never ~/.aws. Tests 36.

5 Oct, before the first backfill into RDS: the backfill no longer upserts the environment from worker_aws.json.
It ATTACHES the games to the console's environment (the only one, or --env-name) and leaves its settings alone
(an explicit --pulls-root is the one write); several / unknown / none-without-a-name refuse with what exists; a
new one is created only in an empty database under the given name, with no SSH key assumed. Tests 40.

5 Oct: c19 + smp + the smokes BACKFILLED INTO RDS by the user (attached to environment `gamescope`, settings
untouched): c19 18 windows / 92 units / 584 step runs / 34 marks, smp 3 / 17 / 102 -- the local counts exactly.
Deliveries 'unknown' until the receipts are fetched (the hint now names the environment's bucket).

## 5 Oct: DESIGN (awaiting the user) -- "Analyze small clip" + "Full game"

User asks: two sections; calibration chosen at the game (new, or select existing); no difference except whistles;
non-GoPro MP4s; a small part of a new game verified first (as Sep-19). Five read-only researchers + five critics +
a completeness check (no code written). Design page: https://claude.ai/artifact/N8k6Ztz71Xj1SJtVNtbYk6
Shape: a GAME (fixture: footage, calibration, kits + keepers) holds RUNS = child games (parent_id, role
sample|full|clip, verdict), one S3 match id each, so every per-match screen stays as is; Marks is the only fork
(whistles vs start/end). Calibration = a rig manifest (outlines, maps + lens, lines/points, sway_ref, dims +
baselines) in a non-expiring store; kits/keepers per game; frame-lock per run. GoPro: sample (early 5 on the
calibration span + late 5) -> Check tab -> "process the rest" (done). Phones (05-Sep = Android chunks, VFR, drops,
camera_03 30.000 fps, sidecar hub clock unused): one-box "solo" unit per clip, timestamp sync, sidecar as the W seed.
Found on the way: matches/ expires after 30 days (c19 ~29 Oct); console calibration reuse drops sway_ref (8b
silently gone) and carries old kits; backfill wipes console-made rows; MinimumCommands.txt visible via /cv.
NINE QUESTIONS for the user are on the page (next game GoPro or phones; what a small clip is; sample size; gate
or reminder; kits per opponent; clips to the app; phones -> Drive?; new day = new calibration; keep c19 past 29 Oct).

### 5 Oct: the user's answers -- the design is AGREED
1 next game GoPro; 2 small clip = 1-2 min (cut from the game's own recording through the normal ingest -- no solo
unit needed for GoPro); 3 sample 5 + 5; 4 process-the-rest WAITS for the user's OK on the sample (a gate); 5 kits +
keepers re-checked for every new game; 6 clips ship through the same 720p delivery -- proposed label: own fixture as
"full game" (3), awaiting the user's yes; 7 phone videos reach Drive; sidecars (.json beside each video) to be
checked at the next phone game; 8 new day = new calibration, reuse only if the first Check passes; 9 c19/smp hub
data: the user decides at expiry (~29 Oct).

### 5 Oct: PHASE 0 BUILT (tests 46)
- Calibration reuse carries only rig files (`services/calibration.is_rig_file`: outlines, maps + lens, sway_ref,
  painted lines/points, pitch dims, zones/ownership) -- never syncs, per-clip sway, kits, camera_pose, ground_corr,
  backups; a camera with a map but no sway reference is now MISSING in the upload checklist (was a warning: the
  sway step silently vanished).
- A calibration library outside matches/ (the 30-day expiry): `rigs/<slug>/rig-<hash>.tar`, written on every
  upload (Calibration.library_key, migration 0003) and by "Keep it permanently" (POST .../calibration/keep, a
  server-side copy) for older calibrations such as c19's; reuse reads the kept copy first and says so when the
  match copy has expired. The boxes still read the run copy under matches/ (their role reads matches/* only).
- The backfill refuses to re-import a game holding console work (rows authored by an AWS identity, `arn:...`),
  nothing deleted.
- Left to the user: move MinimumCommands.txt out of the CV checkout (visible in the container via /cv).

### 5 Oct: PHASE 1 BUILT -- games hold runs (backend 8a4e7f5 + front end)
User confirmed: a clip = one fixture, label "full game" (match_time 3); processing identical. Built:
- Model: game.parent_id / role (game | sample | full | clip) / kind (full | clip) / kits / keepers / verdict;
  game_window.metrics (migration 0004, compare_metadata clean). services/runs.py: a run reads its game's footage +
  calibration, falling back to its own (c19/smp keep working when grouped).
- Marks: a game's moments (one per camera, PUT .../moments), a full run's whistles, a sample's 1-2 stretches and
  a clip's 1 (PUT .../stretches) -> h1/h2 in matchcfg; a clip carries delivery {h1: 3 'full game'}.
- Runs API (POST .../runs; full = gated on the sample's OK, done=[sample]); kits API (validated kits.json +
  TEAM:NAME:BODIES keepers) composed into the bundle at launch (kits.json stamped newer than the outlines,
  keepers into the template); the full launch refuses a sample made on another calibration / kits / lock.
- Check: sync mirrors units/<fuse>/acceptance.json into the window; services/check.py thresholds (provisional:
  agree 1.2 / 2.0 m, sway pitch + 150 inliers, clock 2 f, paint 6 / 12 px, ground 2 m); verdict API (numbers
  frozen). Samples never ship; a clip ships h1 only; one fixture = one dataset across all games.
- Front end: two-door New game; Games list nests runs (All / Full games / Small clips); game page (Runs, Footage,
  Copy, Calibration with the moments, Kit colours, Activity); run page (Stretch / Whistles, Cut, Process, Check,
  Review, Ship, Re-run, Activity); "calibration clip" replaces "sample" on the Calibration page.
- scripts/group_games.py: tried on a fresh Sep-19 copy (dry run, then --write): cob19 holding c19 (full) + smp
  (sample, OK recorded) + smk / smk2.
- Tests 55. Preview checked through page text (games list, game page, Check, kits, calibration, clip marks).
- CV side: CV commit c3c9d65 (`pipeline/acceptance.py`, `pipeline/paint_check.py`, `autocalib_verify.py
  --summary-json` + preflight 9a2, `match_worker.write_acceptance`, plan.json `delivery` + `match_deliver.phase_label`;
  tests 9 + 6, the older match suites 68 passed). Its adversarial review was started and STOPPED before reporting --
  OWED.

## THREAD 2 -- start here (5 Oct 2026)

**Where the user is.** The console runs in Docker on RDS Postgres in the user's own schema (`CONSOLE_DB_SCHEMA`),
signs in as an IAM user + MFA assuming the operator role (route B; the key lives in its own folder mounted via
`AWS_DIR`), and holds the backfilled c19 / smp / smk / smk2 (receipts confirmed on Ship). The container they run
predates phase 0/1: their next rebuild applies migrations 0003 + 0004 to their schema automatically.

**Owed, in order.**
1. **Review CV c3c9d65** (acceptance / paint check / delivery labels) -- correctness + safety on the worker path
   (a fusion unit must never fail or retry because of it) -- and fix what it finds.
2. The user rebuilds the container (DB variables set in that window):
   `$env:AWS_DIR = "D:\Gamescope\Keys\console"; docker compose -f D:\Gamescope\Console\docker-compose.yml up -d --build`.
3. Optional, the user's call: `scripts\group_games.py` against RDS (dry run first, then `--write`) to put c19 / smp /
   smk / smk2 under one game `cob19` (README "Load the games processed before the console").
4. **The next game end to end through the console** (Sep-19's c19 is already analysed and delivered; this is the
   console's first game from footage to Ship): new game (Full game) -> footage -> copy -> calibration (or reuse with the
   Check as the gate) -> kit colours + keepers -> SAMPLE (5 + 5 stretches) -> Process -> Check -> the user's OK ->
   full run (whistles) -> Ship. The Check thresholds are provisional (Sep-19 / 05-Sep history) and get tuned on
   this sample. Before it: probe the new footage (lens / stabilisation / gravity / timecode) -- a different GoPro
   setting is a different rig.
5. A small clip (1-2 min) through the same journey, shipped on its own fixture as "full game" (match_time 3).
6. Gaps known: marks made on sample windows do not yet reach the full run's delivery (a CV re-run chain); a
   console-owned lean pull for the by-eye check (today a printed command); calibration baselines for the reuse
   gate; a grouped legacy game's Calibration tab shows nothing for its runs (minor).
7. Phones (05-Sep style: 1-min VFR HEVC chunks, drops, a camera at 30.000 fps): the solo unit, the sidecar .json as
   the W seed, PTS sync -- at the next phone game.

### 5 Oct, thread 2: c3c9d65 REVIEWED + FIXED (item 1 done)
Two adversarial reviews (81 + 48 agents, each finding verified three ways; CV HANDOFF console-3 has the CV side).
Nothing in c3c9d65 could fail or retry a fusion unit. Fixed on the console side:
- The camera-pair items are INFORMATION ONLY. 9a2's nearest-box median pools bodies the other camera never saw: on
  c19's good maps it reads 0.78-2.81 m, so every c19 window read LOOK or FAIL under the old 1.2 / 2.0 m bars (the "pass
  at 0.70-1.13 m" history was the co-travel column, capped at the 1.5 m gate by construction). The agree thresholds
  are gone from check.THRESHOLDS (the phase-1 list above is superseded on this point).
- The clock reads clock_state: unmeasured / refused / unconfirmed / corrected / no-marker = LOOK with what 7a2
  measured; c19 camera_02 had no measurement in 7 of 18 windows and read "+0, pass".
- The paint check is never a pass: it scores only samples inside the dilated outline, so a map that pushes lines out
  improves its own score (i00001: maps shifted 8-20 m and Sep-23's broken camera_04 map scored as well as the verified
  ones). INFO, LOOK when its numbers are bad (under half the samples found paint, or 12+ px).
- A window whose fusion unit finished 15 min ago without numbers reads 'missing' (LOOK) on the Check tab AND the
  journey (check.judge_window); the verdict records `unchecked` windows.
- sync: a re-run window keeps fetching until it holds ITS unit's record (the box writes acceptance.json after status
  'done'), an older record never replaces a newer one, and a run stays active until its last record lands (within the
  grace).
- judge(): PASS and INFO tied at rank 0, so a window's state came from whichever item came first; fixed.
- Tests 62 (+7). Preview checked on a scratch SQLite (the Check page with a c19-like window + a missing one).
**What the Check grades now: the sway anchor and the clock.** The calibration itself is the eye check's until a
same-body agreement number (9a2) and a shift-sensitive paint score exist -- both to design with the user.
**Not done (the auto-mode classifier refused the CV edits; the user's call):** validate the match config's
`delivery` map at ingest; upload only the newest zip per half (match_deliver.upload sends every version, sorted as text).
**The next game (the first through the console end to end; c19 is already delivered): footage not in yet, and it is
a DIFFERENT pitch** -> calibrate from scratch on the calibration
clip; the measured pitch length/width, the recorder settings (Linear lens, HyperSmooth / horizon lock off on Sep-19) and
the two fixture ids are needed. A rebuild picks up the console fixes (no new migration).

### 5-6 Oct, thread 2: user rulings + THE SLICE (built)
- **Standing rule (user, 5 Oct): never change any code unless the user says so.** A review reports findings and
  proposed fixes, then stops and asks.
- Call it "the app"; it must be self-contained. The **small clip** stays as built (a GoPro stretch through the normal
  ingest). The **phone-clip path** (folder -> camN -> identical clip names, copy, process like the full game, the
  frame-lock automatic) is a later design, not started: on 05-Sep every clip needed a human W; the ingest's census
  refuses phone files (3003/90000 timing, camera_03 at 30.000 fps).
- **THE SLICE** (designed with the user, approved "Yes. Let's build it"): a Slice tab on every run (full / sample /
  clip; legacy games with a plan, their role inferred: smp = sample because c19's plan done names it, a short smoke
  = neutral "Part N"). One bar per part labelled by role, click start + end (max 10 min), Slice -> the app pulls the
  stretch with the signed-in session (services/slices.py: an in-memory job runner, one at a time, session expiry
  checked per stage, soft cancel, progress in the page): the windows it owns are reused / linked from /pulls /
  lean-pulled (re-run aware) into the app's disk; CV fetch_clip.fetch(name=, cache_root=, host_root=) cuts the 720p,
  slices the zip and builds the inspect world; SLICE.txt + slice.json (last = done) land in
  `SLICES_ROOT\<run>\<run>_<part>_<mm>m<ss>-<mm>m<ss>`; the page prints the inspect_rig / scrubviz lines. Re-slice
  sets the earlier slice aside and restores it on failure; delete renames to a tombstone first (refused whole while a
  viewer holds a file). imageio-ffmpeg in the image; compose SLICES_ROOT mount + CONSOLE_SLICES_HOST / CONSOLE_CV_HOST.
- **The stretch guard (user: "Refuse it")**: the full game's plan step refuses a sample stretch not inside its own
  half (CV match_ingest.check_done_stretches), before anything is cut.
- Built by three parallel builders, reviewed by 55 agents: 16 findings, all fixed + pinned; three leftovers fixed by
  hand. Tests: app 94 (tests/test_slices.py 32); CV full suite 2,064 + the 2 old test_preflight failures. Preview on
  scratch SQLite: c19 shows First half 47:23 (10 windows, smp's marked) / Second half 43:51 (11); smp shows
  Stretch 1 (early) 10:01 / Stretch 2 (late). **Not yet run against AWS: the first live slice is the user's, on c19**
  (create D:\Gamescope\Slices, rebuild the container, Slice tab on c19).
- Found in passing, NOT fixed (the user's call): Ship always shows "0 of N proved" (hub_view keys the proof
  without .mp4); the two classifier-refused CV delivery fixes; the same-body agreement number + shift-sensitive paint
  score (designs owed).

### 8 Oct, thread 2: THE 4K SLICE (built)
- The user: "When I get the slice, most of the time I am not able to get the jersey numbers" -> a 4K option. Rulings:
  "specific to the 4k videos. One camera at a time with a start and end"; NO length limit ("I might have to trace the
  player back"); greyed out once the hub's 4K is gone; "just have one place where I can select this and download".
  The user checked: c19's 4K windows and halves are in the hub (expiry ~29-30 Oct).
- Built, app only (no CV change): `services/slice4k.py` + the "4K of one camera" card. The stretch is cut from the
  hub's 4K window files on each owning window's MEASURED lock, as ONE continuous recording (keyframe lead, a piece per
  window file, stream copy, the ingest's concat listing) muxed with a per-frame subtitle (`m<frame>`, both numbers at
  a backward lock step, `~` = estimated) + frames.csv + SLICE.txt + slice.json (kind 4k). The lock is read without a
  world pull (app windows -> laptop pulls -> one checkpoint member via the tar index, cached). Folder names carry the
  exact half frames. Sparse 4K mirrors keyed by object key + (size, ETag) stamp; store rebuilt every 4 min; free-space
  check; viewer-held earlier slice found before the download; a late grab keeps the build as `<name>_new-<token>`;
  restart orphans swept at startup / each 4K job. Availability per window, greyed per typed stretch.
- Reviewed (20 agents: 15 confirmed, all fixed + pinned) + the fixes re-checked (3 agents: 10 follow-ups, all fixed
  + pinned). Tests: app 120 (tests/test_slice4k.py 26, incl. real H.264 cuts pixel-exact by framemd5, cue timing by framecrc, and the real GoPro
  HEVC rehearsal window). **The first live 4K slice is the user's** (rebuild the container, Ctrl+F5).

### 8 Oct, events thread 3: THE VERIFY TAB (P1 built; CV HANDOFF events-3a)
- The charter: CV docs/EVENTS_THREAD_PROMPT.md § THREAD 3 (the user's five decisions: only the goals our code finds;
  the 4K goal-mouth close-up in P1; Apply = a button showing the diff first; a card may name a body via an opt-in
  Review mark; start P1 -- the c19 v3 zips are in the hub).
- Built: migration **0005** `event_verdict` (`models.EventVerdict`: half, event id, m_key, scorer / assist / note /
  not_goal, zip_version, `by` = the operator's typed name, superseded, applied_version, extra {watched, the goal's
  snapshot, marks, an import's own time text}); `services/events.py` (the newest zip per part, cached beside the
  Slice's zips, extracted once per version and read with `events_hitl.world_view`; the verdict states open / to apply /
  carried / lost; the survival check; the media worker -- one thread, card first, then match order: the goal camera's
  720p cut from the proxy into ITS OWN sparse mirrors and re-encoded with the half frame burned in, the 4K close-up
  with slice4k's lock + `_mirror(root=)` into its own mirrors, the candidates' crops via `hitl_queue.side_detail` over
  the pulls / the slice windows, never pulling; the preview -> apply job); `api/events.py`
  (`/api/games/{slug}/events[...]`, `/api/events/jobs/{id}`); Ship's `upload` runs `events.ship_check` (409 listing
  the verdicts the newest zip does not carry); the journey stage "Verify events" (runs + legacy games, never a
  sample); `frontend/src/pages/game/Events.tsx` + the tab "Verify" between Review and Ship (+ styles).
- Rules chosen while building (the user may overrule): carried = the goal listed under attribution.hitl.applied AND its
  row reading the verdict AND naming its own "by <by> at <at>" (so an edited note is 'to apply'); possession re-runs
  when pass A's dead windows differ from the zip's (not-a-goal added or cleared); the next part is re-evented only when
  the score changed; diff rows inside [arrival - 30 s, kick-off + 1 s] of a goal whose verdict changes are green, all
  others red (blocks until confirmed); "name this body" only for a candidate with no roster number; Enter saves after
  watching, the button may save unwatched (recorded); a failed clip / crops / close-up is retried when
  the card opens again; an import skips a verdict no goal of that part's newest zip matches, and any such live
  verdict is listed with Clear (it would hold Ship back).
- Tests: app 135 (+15: tests/test_events.py -- list + running score, verdict rules + history, survival on the tab
  and at Ship, import, the Review mark, preview / diff / apply / refusals (live run, newer zip), the extraction race,
  media route Range, a real 720p cut burned, a real 4K close-up on the slice4k fixtures, and c19 END TO END on the real
  v3 zips: the imported GOAL-30488 verdict carried by v3, a GOAL-58652 verdict -> 3 green rows, 0 red -> v4 carries
  both). Preview checked on a scratch console (local hub, no AWS): two bugs found and fixed there (the extraction race;
  an imported verdict's time re-rendered in UTC would have rewritten GOAL-30488's row on every apply).
- **The user's next:** rebuild the container (`$env:AWS_DIR = "D:\Gamescope\Keys\console"` then
  `docker compose -f D:\Gamescope\Console\docker-compose.yml up -d --build`), Ctrl+F5, c19 -> Verify: import
  `D:\Gamescope\Cobham-19-Sep\events2_worlds\c19_h1\events_hitl.json`, judge, Preview apply; Fleet -> "Push the
  pipeline code" so the fleet's data builds read the verdict file. P2 next (the unclaimed-body rail, the body picker,
  verdict schema v2).

**Still the user's (never mine).** Route A (an org Identity Center console user + the operator permission set)
when the admin is back; move `MinimumCommands.txt` out of the CV checkout (the container sees it via /cv); the c19 /
smp hub expiry (~29 Oct); every AWS / S3 / Drive action (I hand commands, the user runs them).

**Longer owed (from v0.1).** IAM sign-in to RDS (no DB password); Operator / Admin enforcement (roles recorded, not
enforced); e-mail on finish / failure; the AWS bill into the cost model; server-side preflight on the calibration
upload; per-file copy progress beyond the rclone stats line; Settings -> Check the environment + its two fixes;
the first live copy / re-run from 9h on AWS.

### 10 Oct, nextgame-1: THE FIRST LIVE COPY (game `eve`) -- four gaps found and fixed
The next game through the app (CV docs/NEXT_GAME_THREAD_PROMPT.md): `eve` = Everton_08_Oct, 4 GoPros CAM1-4 in Drive
(service-account mode: the app lists the chapters itself), pitch 104 x 68. The first live Copy failed four ways:
1. **Disk**: Copy asked 100 GB, the machine image's root snapshot is 120 GB (AWS refused RunInstances). Now Copy
   defaults to 200 GB and `fleet._run_instance` raises ANY launch to the image's own root size (`image_root_gb`,
   DescribeImages, cached per image).
2. **Secrets**: the ingest role could not read `gamescope/sources/eve/drive` -- Settings' "Ingest role can read console
   secrets" was amber; its Fix needs IAM rights the operator role does not have (by design). The user ran the same
   policy (`gamescope-ingest-secrets`) with the admin profile; the item is green.
3. **rclone CreateBucket 403**: CV `match_ingest.copy_chapters` sets `RCLONE_CONFIG_HUB_NO_CHECK_BUCKET=true`.
4. **The stale log**: every box of a match writes ONE log key (`ingest/ingest.log`), the 15 s sync read the LAST box's
   `EXIT` before the new box's first push and failed the new run (eve's second copy). Now every launch keeps the
   previous log beside it (`ingest-<LastModified>.log`, `fleet.fresh_log`) and starts a one-line log naming the new box.
Plus (the user: "we should clearly show these stuff in the app"): **THE FAILED BOX + "Shut it down"**. A failed box is
held 45 min for a look; the user-data's hold now polls for a STOP NOTE (`<prefix>/<match>/boxes/stop-<instance id>`,
IMDSv2 instance id) and powers off when the app writes it -- no new IAM (the operator role still never terminates).
Boxes launched with the poll carry the tags `gamescope:stop-note` + `gamescope:match`; older boxes get the terminal
command instead. `services/boxes.py` (view / describe / explain / stop) + `api/boxes.py` (GET `/api/games/{slug}/boxes`,
POST `.../boxes/{iid}/stop`, refused for a box still working or an untagged one) + `components/BoxesUp.tsx` on Copy,
Calibration (ingest) and Ship (delivery). A launch refused because a box is up now says which box, whose run, failed
when, held until when, and where to shut it down (`fleet.BoxBusy` worded by `boxes.explain`). The Copy page no longer
says the calibration clip can be cut during the copy: ONE ingest box at a time (copy, calibration clip and cut share
the match's log and config keys).
Tests: app 140 passed (tests/test_boxes.py 5 new; one slice test flaked once in a full run and passed on the re-run and
alone); CV match suites 62 passed. Preview: a scratch console (SQLite, fake box list, port 8097) -- the strip, the
confirm, the toast and the "asked to shut down" state on Copy; the strip on Calibration; no console errors.
**The user's next:** rebuild the container (`$env:AWS_DIR = "D:\Gamescope\Keys\console"` then
`docker compose -f D:\Gamescope\Console\docker-compose.yml up -d --build`), Ctrl+F5, then Copy.
**nextgame-1b (10-11 Oct) -- gaps found on the calibration leg, NOT built (the user's call; CV HANDOFF nextgame-1b):**
the calibration rig template (`services/calibration.rig_template`) omits `ocr_backend: none`, `ground_fit: true` and a
`cache_dir` in the folder (c19's rig had them; the fleet keeps ocr_backend / ground_fit from the uploaded rig.json) --
the upload should warn when they are missing; the video-links script asks its folder by `Read-Host`, which swallows the
next pasted line (bake the page's folder in, and `$ProgressPreference = 'SilentlyContinue'` for speed); the app should
run 8b + 9c of the calibration clip on a GPU box itself (design first). eve's rig.json was hand-fixed.
**nextgame-1f (11 Oct): two fixes on the sample's first fleet run.** (1) CV `match_worker` re-stamp: a minute per step
rank, not an hour -- eve was calibrated ~40 min before its fusion units ran, the camera files were stamped 1-4 h in
the future, all four fusion units stopped at 9d "outputs still STALE" (CV 9e5106c). (2) THE DRAWER WAS UNCLICKABLE:
the Drawer's scrim used the shared `.scrim` (z 50, the modals' layer) while `.drawer` is z 40, so the scrim sat ON
the panel, dimmed it and caught every click (the Process window drawer's "Retry this unit" could not be pressed).
The Drawer's own scrim is now z 39; modals keep z 50 above both. Proved on the built stylesheet (elementFromPoint at
the Retry button: before = the scrim, after = the button). Retry of a failed unit then works from the app.

### 12 Oct, singlecam-4 (CV HANDOFF singlecam-2 .. -5b): THE TEAM SHEET + THE TORSO NUMBER READER (committed 8f1adef; CV merged eeab2db)
The CV side found why eve's white #2 never got named: the number reader (SoccerNet PARSeq) was fed fixed strips while
it was trained on pose-guided torso crops (14 / 11 / 10 for a plain 2), and it invents a second digit (21 / 25 / 27).
CV now has the torso crop (rig key `pose_crop`) and the TEAM-SHEET FOLD as pipeline step 9b3 (an off-sheet two-digit
read becomes its first digit when that is on the shirt's team sheet and the second digit is the weaker one; only
with `calib/team_sheet.json`). The user's design for the app: the operator TYPES each team's numbers in a pop-up
(every club writes its sheet differently), Home -> a kit slot, Visiting -> the other; a team left blank is not used.
- **Kit colours tab, "Team sheet" card** (`pages/game/TeamSheet.tsx`): the table (team, home / visiting, kit slot with
  its swatch, numbers, subs), "Enter / Edit the team sheet" -> the pop-up (which kit Home wears, then per team: name,
  numbers in any format -- "#1 GK, #2 / 3; 4 5" reads as 1 2 3 4 5 -- subs; "Read as:" shows the parse; a starter
  typed as a sub is refused), "Remove it", and the checkbox "Read numbers from the player's torso (shoulders to hips)".
- **Backend**: `game.team_sheet` (JSON) + `game.pose_crop` (migration 0006); GET / PUT `/api/games/{slug}/team-sheet`
  (a run's page -> its game; kit slots blue / yellow, one home + one visiting, numbers 0-99, none typed twice; audit
  `game.team_sheet`; the swatches from the shirt model's light / dark kit, else the hue bands' colour);
  `runs.sheet_of / sheet_used / sheet_hash`; `calibration.compose_bundle(..., team_sheet, pose_crop)` puts the teams
  WITH numbers into `calib/team_sheet.json` and `pose_crop: true` into the rig template; the cut records `sheet_hash`
  and the full run refuses a sample cut on another sheet or reader (`_guard_full`); catalog step 9b3 "Apply the team
  sheet" (after "Spot the referee"; a run without a sheet shows it skipped, like 9d2).
- **The ViTPose weights on the boxes**: not in the machine image, and the worker start script lives in CV's
  launch template -- so CV's `match_worker` fetches them for a pose-crop camera unit from the hub's
  `code/models/vitpose-h.pth` once per box (the worker role reads `code/*`). One upload by the user, no re-bake.
Tests: app 151 passed (11 of them new, `tests/test_team_sheet.py`); tsc + vite build clean. Preview (scratch SQLite, dev
sign-in, port 8081): the card, the pop-up with a messy sheet parsed right, Save -> "Used by every run", the visiting
team "blank -- not used", the torso toggle stored, then reset; server log clean.
**The user's next:** rebuild the container (migration 0006), upload the weights once, then a sample of eve with the
sheet and the torso reader on.

### 13 Oct, eve-9: THE SLICE PULL -- slim + parallel (user: "build the pull speed-up. It has been running 15 mins for the first slice")
A slice's first touch of a window lean-pulled the WHOLE lean world one checkpoint at a time, silent during the fusion
unit's part. Measured on eves3_h1w01 (194 MB lean): about half is never read by a slice or the Verify tab (the cache
generation the chain world was not built from, the 9d world, the custody world, autocalib). CV 3d45f9e:
`pull_window(slim=True, jobs=N)` keeps calib, the chain world, the caches its caches_used.json names, fusion_eval and
the ball, and downloads every checkpoint N at a time with one log line each ("[pull] 7/25 checkpoints, 120 MB in 40 s").
The app: `services/slices._windows` pulls with `slim=True, jobs=mw.SLICE_JOBS` (6). Windows already held stay as they
are (reused). Tests: test_slices + test_slice4k 58 passed (the fakes take the new keywords; one asserts slim + jobs).
**The user's next:** restart the container when no slice is running (`docker compose ... restart console`).

### 13 Oct, eve-10: THE PLAYERS TAB (user: "build the Players panel in the Console. In addition to give the option to download, a good GUI with the stats showing up would be great")
A run's new **Players** tab (beside Verify; full games and the older 8-stage games with a plan): every identified
player from each part's newest data zip -- the zip's own `players/` (CV 6a690da, `pipeline/player_data.py`), or for an
older zip the same files built here from its global.csv / possession / events with the game's team sheet (cached on
the data volume per zip name; nothing written to the hub). The page: the parts (zip + where the numbers came from),
Whole match / each half, team highlights (players, km covered, fastest, most on the ball, most passes, goals), a
sortable table (minutes, distance, top speed, sprints, high-speed running, on the ball, passes made / received,
shots, goals, assists; inline bars). A player's drawer: stat cards, a HEATMAP on the pitch (5 m cells, the 1 Hz path
on request), distance by speed, passed to / received from, every event naming them, and the downloads -- each part's
JSON exactly as the zip ships it, the player's parts + PLAYER_DATA_GUIDE.md as a zip, everything as one zip (each
download is audited, `players.download`). Backend `services/players.py` + `api/players.py`
(`/api/games/{slug}/players`, `/players/{team}/{number}`, `/players-download/...`); frontend `pages/game/Players.tsx`
+ a few classes in styles.css. Names come from the team sheet's player names when it has them (the Console's sheet
has none yet: the table shows the team). A team with no shirt numbers (PDI) never gets player rows. Tests:
backend/tests/test_players.py (4). Checked live in a preview on the scratch-built evef v2 zips (CV HANDOFF eve-10g).
**The user's next:** rebuild + restart the container (`docker compose -f D:\Gamescope\Console\docker-compose.yml up -d --build`).

### 13 Oct, eve-10: THE PLAYER DOSSIER (PDF) + PLAYER NAMES ON THE TEAM SHEET (user: "a combined PDF dossier for all the players (white team). Make it professional ... download from the console itself")
The Players tab's **Player dossier (PDF)** (and **View the dossier**, `?inline=1`): `services/dossier.py` draws one
A4 PDF with reportlab (new dependency `reportlab==4.2.5`, BSD, pulls Pillow -- user-approved; the image installs it
at the next rebuild) from the Players tab's own data: (1) the cover -- the match, home v visiting with the score
and each half's, the date + venue, the contents; (2) the squad overview -- leaders' tiles, the table with the team's
totals, distance / time on the ball / high-speed running / passes charts; (3) a page per player -- the shirt, eight
stat tiles, the heatmap on the pitch (halves summed, the path broken where the player was not tracked, the attacking
arrow when it held all match), distance by speed, by half, pass partners, key moments (fits above the footer);
(4) how to read the numbers. Route `/api/games/{slug}/players-download/dossier.pdf` (audited). **Names**: the
team-sheet pop-up takes "7 Tyrees Todd" lines per team (`names` in the sheet: stored, bundled, validated to the
sheet's numbers, NEVER in the sheet hash -- a full run's check against its sample is unchanged); the Players tab and
the dossier use them when the zip carries none. Checked on the scratch evef v4 zips + the eve names (pages rendered
with Windows.Data.Pdf). Tests: test_players (+3), test_team_sheet (+1).
**The user's next:** rebuild the container (`docker compose ... up -d --build`), paste the names into the team
sheet, Players -> Player dossier (PDF).

### 15 Oct, stats-1: THE MATCH STATS IN THE PLAYERS TAB (user: "we could have one section on events and the above details"; "Go mate, Players tab, show them greyed, app tier with brackets")
A "Match stats" card at the top of the Players tab, following the tab's part switch (whole match / each part): per
shirt number and per team -- on the ball, possession % (greyed), shots and on target (the app's tier, the rest in
brackets), passes attempted (greyed, an upper bound) and completed, corners, free kicks, saves (not recorded yet),
goal kicks, tackles, interceptions. Every number is CV's `player_data.stats` (CV 5add431) over the part's possession +
events files: the zip's `players/stats.json` when it carries one, else worked out here from the zip (`_stats`,
cached with the part). The two the delivery README keeps out of the app are greyed with a tooltip. The view sends
`sides` (sheet names + the meta's display colours) so the numberless team gets its own row. Pins
tests/test_players.py (+1). Previewed on the evef h1 v5 / h2 v4 zips through a local hub: h1 matches the table handed
to the user. Needs a container restart to read the CV change.

### 15 Oct, stats-3: POSSESSION % AND PASSES ATTEMPTED GO TO THE APP (user: "remove the internal flag. The app team can now start showing those as well")
The Players tab no longer greys the two columns (tooltips now say what they are; passes attempted = completed + lost,
an upper bound). CV stats-3 (476cd3c) empties `player_data.INTERNAL`, sends `players/` whole to the app (stats.json
worked out at upload for a zip built before it) and updates README rule 7 + both guides. Commit 9c906d9; tsc clean.
Needs a container restart to read the CV change.

### 15 Oct, stats-4: A ZIP WITHOUT stats.json PREVIEWS AS THE NEXT VERSION (user: "any changes that I did upgraded the version")
Re-pressing Ship on an already-shipped zip sends nothing (the delivery box's receipts skip a zip name already
uploaded to the fixture), so a delivery-format change must arrive as a new version. Preview (`services/events._preview`)
now asks CV's `events_reship.missing_current` whether the newest zip lacks what a delivery built today carries
(players/stats.json when it has players/); if so the part is a change even with no new verdict -- `refresh` on the part,
a log line, a note on the Verify tab's part card -- and Apply makes the next version through the usual reship (same
events, players/ rebuilt with stats.json). Then Ship sends it. CV removed its upload-time add-on (stats-4). Real proof
on evef h1 v5: v6 with 0 event rows changed, stats.json added. Pins tests/test_events.py (+1); test_players' stats pin
updated for stats-3's empty internal list. Needs `docker compose up -d --build`.

### 23 Oct, prep-1: THE CALIBRATION PREP ON A BOX (user: "let's build Option A as designed"; CV HANDOFF prep-1)
The calibration clip's GPU steps no longer run on the operator's laptop. 8b (anti-wobble + the sway reference) and 9c
(boxes) need only the pitch outlines, never the frame-lock, so the Calibration tab is now five cards: 1 cut, 2
download (the video-links script has the page's folder written in, the progress bar off -- the old `Read-Host`
swallowed the next pasted line), **3 Outlines, then the box** (the `define_roi.py` line per camera; Upload outlines =
the folder's rig.json + calib/, every camera's roi.json required, stored as `<m>/calibration/prep/outlines.tar`;
Prepare on a box = one ingest-role box in mode `prep`, g5.2xlarge by default or g5.xlarge (the image's engines are
A10G); its stages fetch / kit colours / anti-wobble / boxes / pack read off the `prep:` log lines; the frame-lock W
while it runs), **4 Get the box's work** (per-camera tracks / frames, the PowerShell that downloads `prep.tar.gz` and
runs CV `calib_prep.py unpack` from the checkout, the contact-sheet note when the box measured the kits, the
`autocalib_mark.py` line), 5 upload the calibrated folder (unchanged). A reused calibration skips 3-4 (its maps and
sway reference came across). Backend: `calibration.prep` JSON (migration 0007: state outlines | running | ready |
failed, run_id, checks, summary, error), routes POST `.../calibration/outlines`, POST `.../calibration/prep`, GET
`.../calibration/prep/download`; run kind `prep` (ingest log; `steplog` stages + `prep_done`; `sync._after_prep`
marks the calibration ready with the box's `prep.json` or failed with why; the ingest listing and the journey know
it); `fleet.launch_box_mode` runs `prep`. ALSO the eve fix: `rig_template` carries `ocr_backend: none`,
`ground_fit: true` and an absolute `cache_dir` (without it preflight's default is relative to the CV checkout).
Tests backend/tests/test_calibration_prep.py (8) + the full suite; tsc clean; previewed on a scratch console
(running: the box's stage "now", both buttons locked, the log tail; ready: the summary, "Prepare again", the download
error shown in card 4). CV side dry-run proved on scratch eve cuts (box leg -> unpack -> preflight 8 / 8b / 9c OK).
**The user's next:** rebuild the container (migration 0007: `docker compose -f D:\Gamescope\Console\docker-compose.yml
up -d --build`), then the new Cobham game: New game -> footage -> marks -> Calibration (pitch 110 x 63, c19's measure).

### 27 Oct, dash-1: THE DASHBOARD IN ONE ROUND TRIP + THIS BROWSER'S COPY (user: "any good app should give results in a fraction of a second ... do not make those many round trips to DB ... the UI can show the top level with a plus ... cache in the local storage ... a refresh button")
Measured first (a scratch SQLite backfill of Cobham-19-Sep, count of SQL statements per request): the Games screen
read NO AWS service -- it read Postgres 77 times for one game with four runs (every overview asked its own questions:
marks, runs, units, deliveries, windows, review marks, verdicts; a run's overview computed up to three times), each
statement a round trip to RDS, and the list refetched every 30 s. Built, the user's design: **(1)** `services/snapshot.py`
-- ONE SELECT whose columns are the JSON arrays of every table the overviews read (json_agg / json_build_object on
Postgres, json_group_array / json_object on SQLite; plan.json rides only as its window count + its halves), scoped to
the games asked for; `journey` computes every overview from the snapshot (`overview_of`, each run's once per snapshot;
`overview(session, game)` keeps its signature and loads a one-game snapshot). `/api/games` = 1 statement whatever the
number of games; the game page (`/api/games/<slug>`) one snapshot for the game and its runs. PROOF: the JSON of all
nine endpoints (both list variants, the game page, every run page, two Check tabs) byte-identical to the pre-rewrite
code on the scratch backfill. **(2)** the Games page folds a game's runs under a `+` (the top level first; the runs are
in the same answer, the fold state remembered in this browser, `gs.ui.games.open`). **(3)** `lib/cache.ts`
`useCachedQuery`: this browser's copy of the answer (`localStorage` `gs.cache.<key>`) paints the page at once -- after
the hourly sign-out too -- while the server is asked in the background ("from this browser's copy of hh:mm, checking
with the server…" -> "updated hh:mm"); **Refresh** asks again; the list auto-checks every 30 s only while a game is
processing; an explicit Sign out clears the copies (a 401 never does). `/api/setup` (the gate on every load, 4
statements) is cached the same way. Previewed on the scratch console with the server slowed to 6 s: the page painted
from the copy, then updated. Pins backend/tests/test_dashboard.py (4: one statement for the list, one for a game's
overview, the hierarchy's content on both game shapes, the run page == the list's row); full suite 177; tsc + vite
clean. **The rest of the screens follow the same three rules, one screen at a time (the user: "we want all the screens
to show the data instantly").** Noted for later: `pool_pre_ping` costs one extra round trip per request; the
background poll (`sync.tick`, 15 s) reads one S3 status file per unit of every ACTIVE run -- an imported sample whose
data units never existed (smp: 15 of 17 done) stays active and is re-read every tick; the Ship tab lists the hub
(one HEAD per object) every 20 s; the Fleet page asks ASG / SQS / S3 every 20 s.

### 27 Oct, dash-1b: THE CACHED QUERY KEEPS THE PAGE'S OWN QUERY KEY (user: "first one itself broke mate" -- the MFA sign-in)
The MFA refusal the user hit after the rebuild ("MultiFactorAuthentication failed with invalid MFA one time pass code")
is AWS STS's own answer to the code (wrong, already used, or past its 30 s window); dash-1 touched neither
`api/auth.py` nor `auth.py` nor the SignIn page, whose form posts the code once behind a `busy` guard. Reading that
path found a real dash-1 regression though: `useCachedQuery` filed its react-query entry under `["cached", key]`, so
NewGame / Runs (`invalidateQueries(["games"])`) and Setup (`["setup"]`) no longer refreshed the dashboard or the gate.
Now the hook takes the page's usual query key (`["games", archived]`, `["setup"]`) and files the browser copy under
the same name (`gs.cache.games.false`); an old `gs.cache.games.live` entry is an orphan, cleared at sign-out.
tsc + vite clean, previewed on the scratch console. Needs `docker compose up -d --build`.

### 27 Oct, dash-1c: THE REBUILD PULLED A boto3 THAT FAILS THE MFA SIGN-IN -- PINNED (user: "I have been logging with the same device forever. How did it break now?")
Traced with three probes, no guessing: the container log showed ONE `POST /api/auth/mfa` -> 403 (no double submit); a
probe INSIDE the container (the console's own settings: profile gamescope-ai-processor, role Gamescope-Ai-Analysis,
device Brahma-Android; the mounted keys belong to that same user; a real code) failed with AWS's "MultiFactorAuthentication
failed with invalid MFA one time pass code"; the SAME call from the laptop's venv with the SAME key folder and a fresh
code SIGNED IN ("assumed until ..."). The one difference: the image, rebuilt today with `boto3>=1.35`, had pulled
boto3 / botocore 1.43.119 (its clock was right: checked with a local run of the image); the laptop has 1.43.106.
Pinned `boto3==1.43.106` + `botocore==1.43.106` in backend/requirements.txt (the pair resolves). Lesson: a rebuild is a
silent upgrade of every open-ended requirement; the sign-in path never changed. Needs `docker compose up -d --build`.

### 27 Oct, dash-1d: THE POSTGRES BRANCH, PROVED ON POSTGRES (user: "function jsonb_path_query_array(jsonb, character varying) does not exist")
dash-1's snapshot passed every test and failed on RDS: SQLAlchemy bound the jsonpath as a varchar, and the suite runs
on SQLite, so the Postgres branch had never executed. Fixed (a typed `'...'::jsonpath` literal, a constant of ours) and
proved the way it should have been the first time: a scratch Postgres 16 on this laptop (`docker run postgres:16-alpine`,
port 5433; never RDS), the Cobham history backfilled into it, the nine endpoints dumped -- the same as the SQLite
baseline on every one once the rows' own created/updated timestamps are ignored (that backfill ran at another time),
plus one tie-order difference in the untouched Check tab (`order_by(idx)` with equal idx); the list is 1 statement on
Postgres too. THE SUITE NOW RUNS ON POSTGRES ON REQUEST: `CONSOLE_TEST_PG=postgresql://user:pw@127.0.0.1:5433/db`
gives every test a schema of its own on that server (`t_<id>`, dropped after); unset = SQLite as before. Needs
`docker compose up -d --build`.

### 27 Oct, dash-1e: THE FIRST LOAD'S COST IS THE COLD CONNECTION, NOT AN INDEX -- THREAD PAUSED (user: "still the first time the dashboard takes a long time. I suspect some indexes are missing on the RDS table"; then "we are good for now")
Checked, not built. Every index the models declare (ix_*_game_id, ix_game_parent_id, ix_unit_run_id, ix_step_run_unit_id,
...) is created by the migrations, so RDS has them. The dashboard statement on the scratch Postgres with the Cobham
history: EXPLAIN ANALYZE execution 2.0 ms, planning 1.6 ms, 7 ms per round trip over five runs, a 29 KB result, 19
sequential scans and 2 index scans -- the planner's choice on tables of a few hundred rows, where an index is slower.
More indexes change nothing. The first load pays the COLD CONNECTION CHAIN instead: the pool is empty after a container
start and drops a connection idle 30 min (`pool_recycle`), a fresh connection to RDS from India is DNS + TCP + TLS +
SCRAM + startup (about six round trips, roughly 1.5 s), the screen does it twice in a row (`/api/auth/me` on a cold
connection, then `/api/games` only after it answers), and every request pays one more round trip for `pool_pre_ping`.
A warm second load is one or two round trips; the first is eight to ten. The user's own measurement, in the window
where `CONSOLE_DATABASE_URL` is set: psycopg.connect timed against ten `select 1` round trips (connect ms vs ms per
statement) -- the one-liner is in the session's closing message of 27 Oct.
PROPOSED, PARKED BY THE USER ("I think we are good for now ... I will start this thread once I see any further
issues"): (1) warm the pool at startup and keep it with TCP keepalives (`connect_args keepalives=1, keepalives_idle=60,
keepalives_interval=10`) instead of the 30-min recycle, a heartbeat every minute; (2) the browser fires `/api/games`
together with `/api/auth/me`, not after it; (3) drop `pool_pre_ping` (one round trip per request) and retry a dropped
connection once. Expected: about two round trips end to end on the first load instead of ten. Still owed from the
dash-1 measurement, for the other screens: the 15 s poll re-reads every unit's S3 status of every ACTIVE run (an
imported sample stays active forever), the Ship tab lists the hub per load, the Fleet page reads AWS every 20 s; the
game tabs (Process / Check / Ship / Slice / Verify / Players) and Fleet still take the three rules. Optional: pin the
rest of requirements.txt (dash-1c pinned only boto3 / botocore).

### 27 Oct, cob-1: THE DISPLAY COLOUR THE APP DRAWS + THE PER-PLAYER POSSESSION KEYS REACH A DELIVERED ZIP THROUGH APPLY (user: "let's fix that so that I can ship the correct bundle")
The cob zips told the app to draw the blue slot GREEN (`meta.json team_display.blue = #27D84F`): CV's `band_hex` averaged
every hue band of the slot, and the slot pasted in this game's Kits tab holds more than its kit band. CV (its HANDOFF
cob-analysis-3) now draws the FIRST ARC of a slot's bands, or the slot's own `"display": "#RRGGBB"` hex beside the bands
(`pipeline/team_display.py`), and the per-player JSON ships `possession.pct_of_possessed` (all teams) beside a
`pct_of_team_possessed` that now means what it says. HERE: `services/events.py` `_preview` reads the game's kits
(`runs.kits_of`), `team_display_of` = `pipeline.team_display.from_kits` (None when the game holds no kits: the zip keeps
its colours), `refresh_needed` = CV `events_reship.refresh_needed(zf, disp)` (a differing display colour, player files
without the key, stats.json -- each counts as a change, so Apply makes the next version with no verdict; an older CV
checkout answers `missing_current`), the reship call carries `team_display=disp`; `api/games.py` `_check_kits` validates
a slot's `display` hex, `_kits_view` returns `display` ({slot: hex} the app will draw) and the Kits tab shows it as a
column "The app draws it" (swatch + hex), the help text and placeholder name the field. Tests: test_runs (the display
round trip, a bad hex refused), test_events (+1: a game whose kits name a hex the zip lacks previews a new version with
no verdict and the reship receives the colours; one expectation moved -- a player file from before the key is a change
too); 33 pass in the two files. OPERATOR RECIPE for cob: rebuild the container (the CV checkout changed), Kits tab ->
blue slot `"display": "#1E6FD9"` -> Save -> Verify -> Preview (both halves) -> Apply -> Ship.

### 2 Nov, drive-1: THE DRIVE CHECK -- stop at the Copy, with the steps to run (user: "If it cannot reach the GDrive, it should stop us there and then give us the steps to run")
eve2's Copy died on `invalid_grant` (a dead token in SSM `/gamescope/rclone-conf`, the second time after cob) and the operator had to read a raw box log and ask for the commands. THE RULE STANDS: the console reads no secret (README, tests/test_iam_policy.py), so it cannot ask Google about that token. What it does instead:
- **Before a box is paid for:** `sources.token_written` = the parameter's LastModifiedDate through `ssm:DescribeParameters`, already in the operator policy, no secret read. Older than 7 days (`TOKEN_DAYS`, the life Google gives a Testing app; this token has never been seen alive past about that) = state `stale`: the Copy tab and the Footage tab stop. A heuristic: a published app's token is still good, so "Copy anyway" / "Connect anyway" stays one click away. `unknown` (the age cannot be seen) never stops anything.
- **Right after:** the box's first listing still is the real test. `sync_box_run` reads `invalid_grant` / `Drive listing failed` in the log: `run.error` in words, `params.drive_refused`, state `refused` until the credential changes (the token stored again, or a source connected after the refusal). The same stop shows for every route, with its own steps (`drive_steps`: existing token = the rclone + SSM commands with the game's folder, region and profile, through a FILE and one remote only; service account = share the folder; Drive owner = sign in again).
- **rc 4 powers the box off** (`fleet.after_bash`, ingest modes): the log is pushed and there is nothing to look at; a 45-minute hold would only block the retry. Any other failure still holds.
- `POST /ingest` copy refuses with 409 on the same states unless `drive_anyway`; `GET /api/games/{slug}/source/drive/check` (`auth` + `folder` for the existing-token form before connecting); `components/DriveCheck.tsx`. A session with no AWS answers `unknown`, never an error.
NOT covered: a calibration-clip box (`sample`) reading Drive gets the words and the power-off but not the pre-launch stop. A true instant test of the token would need the operator role to read that one parameter: the user's ruling, not built.
Tests: tests/test_drive_check.py (16, eve2's own log pinned). Preview (dev sign-in, a seeded local game): the stop, the steps, Check again, Copy anyway's confirm, the Footage tab, the existing-token form with "Connect anyway". The stale state is proved by tests only: the preview has no AWS. **The user's next:** rebuild the container (`docker compose -f D:\Gamescope\Console\docker-compose.yml up -d --build`) when no slice is running.

**THE THREAD RESUMES HERE**: read dash-1 .. dash-1e; the next screen or the parked first-load fix, whichever the user
names. Tests: `python -m pytest backend/tests -q` on SQLite, `CONSOLE_TEST_PG=...` for Postgres (dash-1d).

### 2 Nov, kits-1: THE KIT COLOURS TAB SHOWS THE UPLOADED FILE (user on eve2: "the kits.json should be autopopulated, no?")
The box and table showed only colours saved on the game, so the file every run really used stayed out of sight (eve2's put most of Everton in the referee slot). `_kits_view` now carries `uploaded_kits` (services/calibration.uploaded_kits reads the upload's calib/kits.json; absent or unreadable = None) and draws its colours until the game saves its own. Pins backend/tests/test_kits_prefill.py (4); full suite 198; tsc clean; previewed on a local game with eve2's file: prefilled + note + colours, Save flips the pill to "Set for this opponent". Needs `docker compose up -d --build`.

### 5 Nov, box-loss-1: A DEAD BOX READS LOST, RETRY KEEPS THE RE-RUN, THE DEAD LETTERS ARE ON THE PAGE (user: "build the four box-loss fix"; CV HANDOFF eve2s2-33)
Born on eve2f r81: `h2aw06` read "Running" 37 minutes after its last heartbeat with 0 boxes in the fleet, its Retry would have run nothing, and its message was bound for a queue nobody could see.
- **Lost:** `sync.box_lost`: a running status whose heartbeat is older than 180 s (the box beats every 60 s; the worker's own limit is 150 s). Not counted as a box, red on the board, a note on the summary and the unit, open work for the ETA. A status with no heartbeat says nothing.
- **Retry:** `monitor.rerun_of` writes the re-run block in the pipeline's own shapes (fusion, a fusion under a camera re-run, camera, data). Without it a retried re-run unit IS the finished original: the worker drops it while the page says "Back on the queue". Allowed on lost; refused when the box has come back; the status file says queued until a box claims it. The dataset row has a Retry too.
- **Fleet:** `no_rebalance` on every Start (a box ending itself can unbalance the zones and AZRebalance then terminates a box elsewhere); Down clears scale-in protection first, because the worker now protects a box holding a unit and Down means now. Both best effort, with a note.
- **Dead letters:** `/api/fleet/dead-letters` (a look at visibility 0 takes nothing), `/resend` (a fresh message on its own queue, `lost` dropped: a full budget), `/discard`; `DeadLetters.tsx` on the Fleet page and, narrowed to the game, on Process; shown only when there are some.
- **Policy:** `DeadLetters` statement, ReceiveMessage / DeleteMessage / ChangeMessageVisibility on the dlq ONLY (pinned), + SetInstanceProtection + SuspendProcesses. Needs re-applying from Settings; until then the page says it cannot read the queue and the rest falls back.
Tests: backend/tests/test_box_loss.py (18, moto) + 1 in test_iam_policy.py, full suite 217 passed; typecheck clean; seen on a seeded preview with AWS stubbed. Not tested against real AWS. NOT MERGED: branch `fleet/box-loss`, on the user's word. CV side: the same branch name in the CV repo.

**MERGED into main 30 Nov (72d6fbe, the user's word on CV HANDOFF ein16-scrub-11; born again on ein16f, where the ASG's zone rebalance ended two busy boxes).** Conflicts: services/sync.py (main's `_live` and `box_lost` both kept) and this file. Backend 235 passed, 1 skipped, 3 failed -- the same three fail on main before the merge (test_iam_policy: `describe_availability_zones` unmapped; test_backfill_c19_and_monitor; the c19 events verdict test). Typecheck clean. To turn on (the user's): the operator policy from Settings, the worker role's three autoscaling actions, the container rebuilt, the next fleet start with the push tick.

### 6 Nov, best-view-1: PREVIEW HANDS THE GAME'S CALIBRATION TO THE RESHIP (CV HANDOFF best-view-1; user: "Yes, build it")
Every events.csv row now carries `best_viewed_on` (`cam_01` .. `cam_04`), chosen from each camera's picture on the pitch (CV
`pipeline/best_view.py`, `camera_views.json`). A zip built before it has no such file, and the zip holds no maps, so:
- **Preview** (`services/events._preview`): `run_calibration` fetches the run's rig bundle (plan.json `rig.key`), unpacks only
  `calib/camera_*/{homography,homography_corrected,roi,camera_pose}.json` into the job's work folder, passes `views=True` to CV
  `refresh_needed` (a zip without camera views now reads "lacks events.csv best_viewed_on" and gets a next version) and
  `calib=` to the reship. No key / not in the hub / unreadable = one note, the zip keeps what it has, never a failed preview.
- CV's `diff_rows` ignores a column only one version has, so the new column does not show every row red.
- Older CV checkouts keep working (`_takes`: the keywords go only to a CV that takes them).
Tests: backend/tests/test_best_view_calib.py (3). CV tests/test_best_view.py 10; the full CV suite 2,869 passed, 2 skipped, 3 failed = the two stale test_preflight asserts (fail on feature too) + test_events_reship's c19 byte-for-byte test, which now drops the new column before comparing (13 of 13 reship tests pass); the Console suite 197 passed, 1 failed = test_events' c19 verdict test, which fails the same way on main with the main CV checkout (the shots rules' added rows, code drift, not this change). MERGED into main on the user's word (f414cc8; CV f0de2d9), not
pushed. NEXT, the user's: rebuild the container (it imports CV in-process), then eve2f Verify -> Preview -> Apply = v7, Ship.
Checked on the real v6 with the merged code: every v6 column comes back identical, plus the column.

### 30 Nov, ein16-events-6: APPLY HANDS THE RUN'S PLANS TO THE RESHIP (CV HANDOFF ein16-events-6; user: "Plz. build both and also ... mention the source and the time")
Every events.csv row now also carries `best_view_source`: the `best_viewed_on` camera's own recording file and the time in it
(`GX030026.MP4 19:44.4`; CV `pipeline/video_sources.py`, `calib/video_sources.json`), so an event is checked on the raw footage.
A zip built before it has no map, and the map needs the run's clock, so Preview passes the job's plans: `kw["plans"] = job.plans`
to CV `reship` and `sources=` to CV `refresh_needed` (a zip without the map reads "lacks events.csv best_view_source" and gets a
next version -- which is also how ein16f's two new pass A laws reach a v2 with no verdict entered). Only to a CV that takes them
(`_takes`). Tests: backend/tests/test_best_view_calib.py +2. NEXT, the user's: REBUILD the container (`docker compose up -d
--build`: the backend is copied into the image, a restart kept the old code -- CV ein16-events-7), then ein16f Verify ->
Preview -> Apply (h1 then h2) -> Ship.
The user, after the rebuild: "It works now. But I still don't see the original camera's file name and timestamp" -- the
Console never showed `best_viewed_on` either. THE VERIFY CARD'S SOURCE LINE (`services/events.source_lines`, card field
`source`, `Events.tsx` under the 720p): for the camera picked, its recording file + the time in it at the strike and the
arrival, from the run's own clock (CV `video_sources.build` over the plans; any zip version), e.g. `source camera_02:
GX020026.MP4 · strike 4:05.0 · arrival 4:05.5`; {} with an older CV. Tests +2 (the synthetic clock + ein16f case 2 at the
times the user checked); typecheck clean. Not looked at in a browser (no local game with plans + zips); a rebuild again.

## EDGE RECORD (16 Nov 2026; built from the CV-TwoCamera cloud thread, twocam-23 there)

The user's design (CV-TwoCamera HANDOFF twocam-19 .. -23): a one-camera record from the phone or an NVR, its GPU work
on CV-TwoCamera's own worker (`cloud/edge_worker.py` there: boxes take units by claim files in the hub, no SQS, no IAM
change), the Console launching the boxes. A game of kind `edge`, role `edge`: Footage (the folder that holds the record
folder; `services/edge.inventory`) -> Copy (the copy box unchanged) -> Whistles (on proxy.mp4) -> Kit (Prepare: one
box, mode prep -> the plan + the k-means kit groups + their sheet; the labels -> `<m>/edge/kit_labels.json`) ->
Process (N boxes, mode process: kit fit, chunks, links) -> Clips (presigned links + a PowerShell script).
Files: `services/edge.py`, `api/edge.py`, `pages/game/EdgeKit.tsx`, `pages/game/EdgeProcess.tsx`; small hooks in
games (kind edge), sources (the edge inventory; the legacy route checks the record files), sync (run kinds edge_prep /
edge_proc), journey (`_edge_overview` from the snapshot; runs now carry progress units / done), fleet (`_run_instance`
profile + spot market, defaults unchanged), config (`twocam_repo`, the `/twocam` mount + git safe.directory), NewGame,
Game, Source. Tests: `tests/test_edge.py` 6 (the inventory, the job, the labels, the worker's own unit list, the whole
journey on moto); the suite 206 passed (+ the c19 events test that fails without these changes too). Looked at in the
dev preview (seeded SQLite): the journey, Kit, Process, the unit drawer. NOT run against AWS.

## AUTO CALIBRATION IN THE CONSOLE (1 Dec 2026, autocal-1; CV docs/calib_thread_autocal_in_console.md)

The GamescopeCalib thread's note (`GamescopeCalib\docs\main_thread_autocalib_in_pipeline.md`) asked for its auto run in
place of the hand route (run_calib W + autocalib_mark F). The user asked whether it could live IN the Console, both
being browser tools, and said to build it. Built: GamescopeCalib's own tool runs inside this container.

- **Mounts** (docker-compose): GamescopeCalib read-only at `/gscalib` (`GSCALIB_REPO`), the calibration folders at
  `/calibration` (`CALIB_ROOT`, default `D:/Gamescope/calibration`, read + written), the tool's page published on
  `127.0.0.1:8766` only. The image gains `ffmpeg` (the tool's ffprobe colour check). GamescopeCalib's work (sessions,
  saved rigs, the export's staging, the tool's log) lives on the data volume, `<data>/gscalib`.
- **Card 4 = "The maps: auto calibration"** (`pages/game/AutoCalibrate.tsx`, `services/autocal.py`, routes in
  `api/calibration.py`):
  1. **Auto calibrate** first unpacks the prep box's tar from the hub into the folder when the box's work is missing,
     or older than the latest prep box (CV `calib_prep.unpack_result`, mtimes kept).
  2. It writes the typed size into `calib\pitch_dims.json` and rig.json `dims` (`.bak` copies kept).
  3. It starts the tool (`scripts/gscalib_tool.py`: `python -m calibtool` with its server bound to 0.0.0.0 in the
     container), and the tool's auto run starts at once.
  - The card polls `GET /api/auto` through the backend.
  - At the names door it lists each camera's clicks; the user clicks in the tool's own page and presses Continue there.
  - PASS: **Export and use this calibration** runs `tools/export_cv.py --write --sync-constant --near-camera <the
    user's choice>`, then hands the folder's rig.json + calib/** to the upload's own check and bundling
    (`_take_folder`, shared with card 5).
  - A flat-map-only refusal shows a reason box (`--accept-flat`).
  - Ready: the tool closes.
- **The hand route** is folded under card 4 as the fallback; card 5 (upload) stays for it.
- **One tool at a time** (one port). New outlines or a new prep run close it. Its session stays on disk, so "Go on from
  the names door" resumes.
- **Checked:**
  - the launcher on the laptop on ein16, read-only with scratch work roots: the tool opened, the auto run started
    itself and stopped at the names door for camera_04 at 147 s; a foreign Host header got 403;
  - the export call against ein16's saved rig v002, stage only: the flat refusal, then OK with a reason;
  - the card in a seeded local preview (folder checks, the door, PASS + flat refusal).
- **Tests:** `tests/test_autocal.py` 16. The suite's 4 failures predate this work: three c19 data tests, and the IAM
  scan's `describe_availability_zones` from 7c81b44 (`send_signal` was added to its non-AWS list).
- **NOT run in the container yet. Next, the user's:**
  1. rebuild with `$env:AWS_DIR = "D:\Gamescope\Keys\console"`, then
     `docker compose -f D:\Gamescope\Console\docker-compose.yml up -d --build`;
  2. the first auto calibration on the next game's card 4;
  3. watch the decode (opencv-headless's avcodec) and Docker's memory against the 337.7 s laptop run.

## CAPTURE FROM THE PHONE STRAIGHT TO S3 (10 Dec 2026, capture-1; nothing built)

The user: the phone capture app uploads its recordings straight to S3 (links signed by the app team's API), replacing
Google Drive as the edge game's Footage + Copy. The app team's spec: `D:\Gamescope\MobileApp\CAPTURE_API.md` v1. Our
addendum for them (draft, the user sends it): `D:\Gamescope\API\CAPTURE_API_PIPELINE_ADDENDUM.md` -- processing stays
ours (the server writes `session.json` + `manifest.json` as the commit marker, S3 notifies an SQS queue of ours in
eu-west-2, we write `processing.json`; no match-video record at 8.5, our delivery registers H.264 per half); the capture
bucket in eu-west-2, our hub in us-east-1 (account 047824596258, role `gamescope-ingest` reads); S3's ListParts is the
truth at complete; a `NoSuchUpload` restarts the file; signed links via the regional endpoint with `Content-MD5` signed
and SDK default checksums off; tests on real S3 / MinIO. Open: the bucket's account, retention, then the Console's side
(the queue, the copy into the hub, the edge game started from a session).

capture-1b (10 Dec), the user: "The app team doesn't need to have any S3 ... They will directly upload to our S3";
retention fine; only the mosaic + the json files are needed, never the 4K. The addendum now: OUR bucket
`gamescope-capture-047824596258` in us-east-1 (no cross-region copy), their API server signs with a role in our account
(`gamescope-capture-signer`, PutObject / AbortMultipartUpload / ListMultipartUploadParts / GetObject on `capture/*` +
`capture-test/*`, assumed for 6 h, re-assumed under 2 h left so a 1-hour link never dies early), the bucket's events
ours, retention decided (done + 60 days), section 2.6 = the upload set (mosaic, coords, proxy, calib clip, small files;
`video_4k.mp4` never). Asked of them: their server's IAM role ARN, the OK on section 10 moving to us. Nothing created
in AWS: the bucket, the role and the queue are the user's to make.

capture-1c (10 Dec), the MobileApp thread's two points, both taken: (1) ROLE CHAINING caps an AssumeRole from a role's
credentials at 1 hour, so the 6-hour session of 3.3 would have failed and no link would ever be signed -- now one rule
for every setup: assume for 1 h, again under 40 min left; links `min(1800, credentials left - 300)` s, `/config`
`linkLifetimeS: 1800`; S3 checks a link's expiry when the PUT starts, so the phone asks 8.2 just in time for the parts
it can START within the lifetime (new 6.6: 4 parts first, then by measured speed, cap 50); test 4 adds a full file at
1 Mbit/s. (2) Field staff will not pair Drive: no Drive on field phones; they keep every recording, the 4K included,
until `processing.json` says `done`; a failed S3 upload = the USB copy as today (7.3).

capture-1d (10 Dec): the MobileApp thread's six wording edits (`MobileApp\ADDENDUM_FIXES_TO_CV.md`; CAPTURE_API.md is
now 1.1, in line with the addendum) all taken: version 1.1, "this one wins on S3 and processing (sections 8 to 11)",
the eu-west-2 sentence gone, 2.4 = one line (8.5 creates no match-video record and starts nothing), UPLOAD_RESTARTED
from 8.3 / 8.4 only (8.2 cannot see the loss; the phone's PUT gets 404 NoSuchUpload), `partsReceived` as ranges, 7.1
also from a signed-in joined phone. Their "which files a recording needs is your call": we process a recording with
`mosaic.mp4`, `coords.jsonl` and `proxy.mp4` (the edge game's NEEDED); the rest optional; without one of them, a USB copy.

capture-1e (10 Dec): the app team's Capture v1.1 API is live on their dev server, waiting for our signer role (their
server reads CAPTURE_S3_ROLE_ARN / CAPTURE_S3_EXTERNAL_ID, or signs with its own role when in 047824596258).
`scripts/capture_s3.ps1` (the user runs it; profile gamescope, us-east-1): `-Action setup -ServerRoleArn <their role>`
= the bucket `gamescope-capture-<acct>` (SSE-S3, public access blocked, owner enforced, TLS-only policy, unfinished
multipart aborted after 14 days), the queue `gamescope-capture-events` (14-day retention, only this bucket may send) +
S3 events on `capture/` for manifest.json / session.json (capture-test/ raises none), the role
`gamescope-capture-signer` trusting their role with a generated external id (kept on a re-run; their role in our
account = the policy on their own role, no signer) with PutObject / AbortMultipartUpload / ListMultipartUploadParts /
GetObject on capture/* + capture-test/*, ListBucket on those prefixes, PutObject on processing.json denied; it prints
the two values to send. `show`, `check-link -Url` (regional address, no SDK checksum parameters, Content-MD5 signed,
<= 1800 s; checked offline on a good and a bad link), `check-upload -Prefix [-Sha]` (manifest vs the objects),
`list-test`. Addendum: test 8 = 401 PASS_INVALID (the app team's choice), capture-test/ raises no events. Nothing run
against AWS.

capture-1f (10 Dec): SET UP in AWS by the user (`capture_s3.ps1 -Action setup`): the app team's API runs as the ECS
task role `GameScopeEcsClusterStack-TaskRole30FC0FBB-X0tJMxxZH5S4` in our own account 047824596258, so the inline
policy `gamescope-capture-sign` sits on that role (checked: Objects / List / NotProcessing as designed) and no signer
role exists. Bucket `gamescope-capture-047824596258` us-east-1 (public access blocked, AES256, TLS-only policy,
14-day abort, events on capture/ for manifest.json + session.json into `gamescope-capture-events`), all confirmed by
`show`. Told the app team: region us-east-1 explicitly (their API is in eu-west-2), HeadBucket answers 403 by design,
add the policy to their CDK stack (a replaced role loses it). Next: their first multipart upload under capture-test/,
then `check-link` and `check-upload -Sha`.

capture-1g (10 Dec): the app team's first signed link (a part link, capture-test/signing-check/...) PASSES check-link: regional
address, us-east-1, no SDK checksum parameters, content-md5 signed, 1800 s. Next: a full test upload in the real layout.

capture-1h (11 Dec): THE FIRST FULL UPLOAD FROM THE APP CHECKED (the user's S23 Ultra, 27 s, quick capture, session
91abe98d8be463f7, `capture-test/9a8db659-205c-47e4-827c-598c70b2ca8f/91abe98d8be463f7/c6dc6f0ca4ec/m_20261211_073440/`;
copy in `D:\Gamescope\MobileRecordings\capture_upload_test\`): all 11 files + manifest.json, no 4K; every size and
SHA-256 equal to the manifest; session.json `complete`, bytesTotal 40,924,497 = the files' sum. Content: mosaic 1536x1536
and proxy 1280x720 HEVC, 758 frames each, decode clean, = run_summary's 758 and coords.jsonl's mosaic records f0..f757;
tracks / global / global_low 378 passes, refine 300, crops 755; calib_4k 150 frames 3840x2160 = calib_4k.json. One
nit for the app team: session.json's `updatedAt` stays at `createdAt` when the file is rewritten. Kept in S3 as the
first fixture for the Console's S3 source (capture-test/ raises no events).

## A FULL GAME FROM 2 TO 4 PHONES, UPLOADED STRAIGHT TO S3: THE AGREED DESIGN (11 Dec 2026, capture-2; nothing built)

Designed with the user, one question at a time, after capture-1h. The user's reframe: a capture session is not an edge
game (one record, one camera). It is a FULL GAME FROM 2 TO 4 PHONES, each uploading on its own. There is no detection or
tracking on our side (the phones' boxes), but there is calibration and a join of the cameras, all in the Console.
Accuracy follows the number of cameras; the pipeline proceeds with any of 2-4.

Read on the way (not changed):
- today's edge game = one record = one camera, both halves in one proxy, four whistles (`services/edge.py` `job_for`;
  CV-TwoCamera `cloud/edge_worker.py` `halves_of`), the record read from the hub at `<m>/source/<dir>/<file>`;
- the Console's background sync runs only while someone is signed in (`services/sync.tick`, `STORE.latest()`);
- no Console code reads the capture bucket or the queue; `scripts/capture_s3.ps1` grants the Console nothing there;
- the four-phone fusion was proved in scratch on 21-22 Oct (CV HANDOFF mosaic-6 / -7,
  `Cobham-05-Sep\Mosaic\scripts\phone_world.py`), on the 4K rig's maps and the 4K window's frame lock. That route
  (raw phone tracks into CV's 9d / 9g / 9h) is NOT the one chosen; see 4.

### The decisions

1. **A new game kind, "Full game, phones"**, beside Full game / Small clip / Edge record (Edge record stays for one
   camera or an NVR).
2. **Footage = a capture session; the copy is S3 to the hub, done by the Console.** Server-side copy (same account,
   same region: no box, no Drive), into the match's `source/<camera>/<runId>/<file>`; sizes checked against
   `manifest.json` at the copy, the SHA-256 by the box that downloads the files anyway. The hub is the long home, the
   capture bucket a mailbox; the boxes need no rights on it.
3. **The queue `gamescope-capture-events` is read by the Console's own sync loop, while someone is signed in.** An
   event is only a prompt to re-read that session (`session.json` + its manifests) into the Console's list of
   sessions; S3's `s3:TestEvent` is dropped; a listing of `capture/` at start-up and hourly is the backstop. While
   nobody is signed in, messages wait in the queue (14 days).
4. **Per camera: CV-TwoCamera's edge chain** (chunks, box table, colour, kit, crops, reads, the occlusion chain, the
   link of each half: one id per player and a shirt number per camera). **Across cameras: a LIGHT JOIN** -- which ids
   of different cameras are one body (ground distance on the calibrated maps over shared frames, mutual best, the
   numbers as confirmation or veto; `match_join`'s logic across cameras instead of windows), positions from the camera
   that owns that part of the pitch (CV's zones), the ball from CV's ball stage, which takes any number of cameras. Not
   CV's full 9d / 9g / 9h on top: its laws would re-judge numbers the edge chain has settled.
5. **The kit: automatic, the operator only for what does not match.** Each camera's colour groups from the edge
   chain's kit step; groups of different cameras paired by the bodies two cameras see in their overlap (after
   calibration) and by colour; the teams named from `session.json`'s home / away colours. A group that matches
   nothing is put to the operator.
6. **Calibration: GamescopeCalib's auto run on card 4**, from the uploaded calibration clips (5 s of 4K at the start
   and the end of every recording), the players' feet from `coords.jsonl`, the sway from the proxy, the phone's lens
   data and gravity. The pitch outline is taken in the Console until the phone can mark it. Whether the auto run takes
   these inputs is GamescopeCalib's to answer (the note below).
7. **Ready.** Normally: `expectedCameras` cameras have said `finished` in `session.json` (the event on its rewrite
   tells us at once). A phone that never says it: every registered recording complete, at least 2 cameras, nothing
   new for 30 minutes = "probably complete", the operator confirms. "Process now" at any time.
8. **On ready, by itself:** the game (name = home v away, date = kick-off, the fixture, cameras named by
   `cameraNumber`), the copy into the hub, `processing.json` = `queued`. **The operator's:** the whistles, the outline,
   the calibration's names door, unmatched kit groups, the Process click. No GPU work starts without the operator.
9. **A camera's recordings on one clock** (CV's restart-1 rule): placed by wall time (`clock.jsonl` NTP checks,
   `startedAt`), a hole where the phone was stopped, no cut joins across a hole; one offset per camera (the NTP guess,
   then 7a2 from the players); the whistles marked once on one camera's proxy, carried to the others by the lock; the
   edge chain's chunks per recording, a camera's half linked across its recordings (the CV-TwoCamera worker's change:
   today it takes one record per match).
10. **`processing.json`** at the session prefix: `waiting` (seen, not ready: "Waiting for camera 3 of 4") -> `queued`
    (game made, copied, checked) -> `running` (the step) -> **`done` = the operator ACCEPTS the result** (a button,
    normally at Ship; `resultUrl` = the match in the app once delivered, else empty) | `failed` (the reason). The
    phones keep the 4K until `done`: a replay from the 4K is the only rescue of a bad on-phone detection
    (CV-TwoCamera's upside-down detector). The cost: phone storage, about 33 GB of 4K a match per phone.
11. **A quick capture** is processed and accepted like any game; its delivery waits for `session.json` to carry a
    `fixtureId` (the queue event on that rewrite opens Ship).
12. **Retention: the operator deletes.** The Console lists sessions whose `done` is more than 60 days old, with their
    sizes; the operator presses Delete. The hub keeps its copy.
13. **The 4K for debugging = the mosaic's tiles** (native 4K where the phone tiled a body; none on empty grass or an
    untracked player): fetched for inspect_rig / the viewer / the slice card (CV-TwoCamera's viewer `--record` cuts a
    box's tile already).

### Agreed with the MobileApp thread (its side built, PC-tested, not yet run on a phone)

Our ask `docs/ask_mobileapp_capture_ready_and_calib.md`, their reply `MobileApp\CONSOLE_READY_CALIB_REPLY.md`, ours
`docs/reply_mobileapp_ready_calib.md`, theirs `MobileApp\CONSOLE_CALIB_BUILT.md`, ours
`docs/reply_mobileapp_calib_built.md`, their last answer pasted by the user (all four points taken):
- **`cameraNumber` (1-4)**, a new 8.1 field carried into `session.json` (`cameraPosition` stays the kind of view);
  **`expectedCameras`** (2-4) set on the host at match setup, carried in the Invite code, changeable later;
  **`finished`** per camera (a new call; "Match over" / "More to record" after each STOP, sent once every recording of
  that phone has reached 8.5; a later recording clears it). The app team's part; the user sent it, they are on it.
- **Two calibration clips per recording, layout B**: `calib_4k.mp4/.json` (the first 5 s from 60 s on whose gravity
  readings lie within 0.2 deg of their mean, in the first half) and `calib_4k_end.mp4/.json` (the same, counted back
  from 60 s before STOP); none still = the stillest 5 s + `CALIB_WARN`; each json adds `gravity`, `gravity_samples`,
  `gravity_spread_deg`, `focus_dpt`, `chosen` (still / stillest / fixed / middle), `still_limit_deg`; under 190 s one
  pair from the middle. **The end pair is optional** in our readers (short recordings; the app team's allowlist).
- **`meta.json` `lens`**: Camera2's intrinsics, distortion, arrays, sensor, focal lengths, zoom, focus, the
  stabilisation modes requested and reported, `reported_changes`; OIS off where offered, EIS off; `telemetry.csv`
  gains gravity, focus and OIS once a second. S23 (camera service, not a recording): intrinsics [2730.93, 2737.70,
  2006.74, 1494.41, 0] on 4080 x 3060, distortion [0.0786, -0.1583, 0.0928, 0, 0], no distortion correction, a logical
  multi-camera; at 4K if the crop is the full array, fx about 2570 px, principal point about (1889, 1047), horizontal
  field of view about 73.5 deg (derived on both sides, not measured).
- **MARK PITCH on the phone**: wanted, not blocking; the user decides when.

### Waiting on others
- **GamescopeCalib**: `docs/note_gamescopecalib_phone_inputs.md` (the phone inputs + nine questions: 5 s clips with
  the phone's boxes and the proxy, clips at different match times, the lens prior, free focus, distortion correction,
  one physical lens, one calibration per recording or per clip, a PASS on 2-3 cameras, the outline door). The user
  passes it on.
- **The app team**: `cameraNumber`, `expectedCameras`, the `finished` call, `calib_4k_end.*` on the allowlist.
- **MobileApp**: the S23 test (the real `crop_region` and `reported`), then the Sony's lens values.

### Open (for the build, nothing decided)
- **AWS rights, the user's to set**: the Console's operator permission set gains `s3:ListBucket` + `s3:GetObject` on
  the capture bucket's `capture/*`, `s3:PutObject` on `capture/*/processing.json`, `s3:DeleteObject` on `capture/*`
  (retention), and `sqs:ReceiveMessage` / `DeleteMessage` / `ChangeMessageVisibility` on `gamescope-capture-events`;
  the S3-to-hub copy reads the one and writes the other. `capture_s3.ps1` grants none of this yet.
- **CV-TwoCamera's worker**: several cameras per match, several recordings per camera, a half linked across a
  camera's recordings; whether the kit step runs per camera (5) and where the automatic group matching lives.
- **The light join**: not designed beyond 4 (CV-TwoCamera `docs/INPUT_CONTRACT.md` section 4 left it open); how the
  joined world reaches CV's delivery (players / events / zip) is to be worked out.
- **A late recording** after processing started: the game shows as changed, the operator decides to run it again.
- **Below 2 cameras on a stretch**: that camera's ids ship unjoined there.
- **The Console's list of sessions**: its table and page are a build detail.
- **The addendum** (`D:\Gamescope\API\CAPTURE_API_PIPELINE_ADDENDUM.md`) updated the same day: the new `session.json`
  fields, the two new file names, decision 4 (ready), processing.json's `done`.

Next: the user decides what gets built, and in which order.

### capture-3 (11 Dec 2026): SESSIONS + COPY BUILT, on the user's go; not run against the real bucket

- **Settings**: an environment names `capture_bucket`, `capture_queue` (the events queue's URL; blank = the hourly
  listing only) and `capture_test` (also list `capture-test/`). Migration `0008` (the three columns + table
  `capture_session`: one row per session prefix, its `session.json`, the manifests read so far, the state, the
  game made from it, the last `processing.json` written).
- **`services/capture.py`**, run by the sync loop (`sync.tick`, while someone is signed in) for every environment with
  a capture bucket: the queue read (`s3:TestEvent` dropped, keys URL-decoded, a message deleted once its sessions are
  read again), the whole bucket listed at start-up and every hour (also by Look now), a manifest read once. The ready
  rule (decision 7): `expectedCameras` cameras `finished` with their manifests = READY; every registered recording
  complete or failed, 2+ cameras with a manifest, 30 min with nothing new = PROBABLE (Confirm); Process now at any
  time. A recording counts only with `mosaic.mp4`, `coords.jsonl` and `proxy.mp4` in its manifest.
- **On ready, by itself**: the game (role `phones`, slug from the teams' codes + day and month, name "home v away",
  played on = the kickoff's date, cameras `camera_0N` by `cameraNumber`, else by first recording), its source
  (kind `capture`) with a source file per file, and a `capture_copy` run: server-side S3 copy, one file at a time,
  into `<store prefix>/<slug>/source/<camera>/<runId>/<file>`, size checked against the manifest (the SHA-256 is
  kept on the file row for the box), a file already there at the right size not copied again, then
  `source/copy_manifest.json` and `processing.json` = `queued` "Uploaded and checked; waiting for analysis". A
  failed copy says which file; Copy again on the game's Footage tab.
- **processing.json for the phones**: `waiting` with a short detail (no minute counts, so one write per change), then
  `queued` after the copy. `running` / `done` / `failed` come with the stages after the copy.
- **Pages**: Phones in the rail (every session, its cameras and recordings, Confirm / Process now / Look now); a
  phones game shows Footage (the session + the copy) and Activity; its journey shows Calibration, Whistles, Kit,
  Process, Join as "not built yet". New game gains the card "Full game, phones", which points to Phones.
- **Rights**: the operator policy (`services/iam_policy.py`) adds, when the environment names them, ListBucket +
  GetObject on `capture/*` and `capture-test/*`, PutObject on `*/processing.json` only, and Receive / Delete /
  ChangeMessageVisibility on the capture queue. DeleteObject is not added: the retention Delete is not built.
- **Tests**: `tests/test_capture.py` (6, moto); the full suite 260 passed, 1 skipped, with the 4 failures that were there before
  (two c19 replays, one events replay, the IAM scan's `describe_availability_zones`). Checked in a seeded dev preview.
- **Not done**: the real bucket and queue (the user puts the two names in Settings, updates the permission set from
  the policy page, then Look now), retention, everything after the copy.

### capture-4 (2026-12-12): the app team's test uploads shown, never processed; Delete from the Console

The user: link checks now go to `capture-test/`; show them on Phones only to see how things are going, clearly marked
test, nothing processed, and a Delete button. Built:
- **capture-test/ is always read** (the Settings tick is gone; the `capture_test` column stays, unused). It has no
  queue events, so it is listed every 5 minutes (capture/ stays hourly; Look now reads both at once).
- **A test upload is never processed**: judged like a match (its cameras and recordings shown) but never made into a
  game, never copied; Confirm / Process now are not offered and the API answers 409. Its processing.json stays
  `waiting` with "Test upload: never processed; ..." (e.g. "...; every camera finished").
- **Phones**: the match sessions first, then a section "Test uploads (capture-test/)" under a note: for testing only,
  never processed, no game, nothing copied. Each test card carries the pill "Test only · never processed".
- **Delete** (any session without a game, test or not -- the two link checks that went under `capture/` included):
  the session leaves the page, the Console stops reading it and writing its processing.json, a match session will
  not be processed; the row stays marked (`deleted_at` / `deleted_by`, migration 0009) so a listing does not bring it
  back; the files in the capture bucket are NOT touched (no DeleteObject right asked for). "Show deleted (N)" lists
  them with Restore. A session with its game cannot be deleted (409). Audit `capture.delete` / `capture.restore`.
- **Tests**: `tests/test_capture.py` 8 (2 new); the full suite 262 passed, 1 skipped, with the same 4 failures as
  before. Checked in the seeded dev preview (the test section, Delete, Show deleted, Restore).
- **To use it**: rebuild with `scripts\console_up.ps1` (migration 0009 runs at start-up). No IAM change.

### capture-5 (2026-12-12): Download a phones session to the laptop

The user: "the option to download the files as well, for both (matches and test uploads); select a match and all the
cameras' files get downloaded". Built (`services/capture_download.py`):
- **Download** on every session card that is not deleted (a match or a test upload, with a game or without): every
  file under the session prefix -- each camera's recordings (manifest.json included), session.json, processing.json --
  into the laptop's phones folder `D:\Gamescope\MobileRecordings` (new mount `/phones`, `PHONES_ROOT` overrides), one
  folder per session: `<Home>_v_<Away>_<DD_Mon>_<session>` (a test upload's starts `TEST_`), inside it the bucket's
  layout with each camera id replaced by its camera name (`camera_01/<runId>/<file>`) and `download.json` (each key,
  where it went, its size). The confirm says roughly how much (the recordings' sizes in session.json).
- Before it starts: the session listed (the exact total), the disk checked (refused in words when the files to fetch
  do not fit). A file is written as `.part` and renamed once its size matches the bucket's; a file already whole in
  the folder is not fetched again, so Download again after a Stop, a failure, an expired sign-in or a Console restart
  carries on. Progress on the card (files, bytes, a bar, the file being fetched; the page reads every 3 s while one
  runs), Stop, Download again. It runs in a thread on the operator's sign-in. Nothing in the bucket is changed; no IAM
  change (GetObject on capture/* and capture-test/* was already there).
- Audit `capture.download` (folder, files, bytes) / `capture.download_cancel`; migration 0010 (`capture_session.download`).
- **Tests**: `tests/test_capture.py` 9 (1 new: the folder layout, sizes, the second run fetching only the file that
  changed, a stop, the API). Checked in the seeded dev preview (running, failed, interrupted, the confirm).
- **To use it**: `scripts\console_up.ps1` (the new mount needs the container made again, which `up -d` does).

### capture-6 (2026-12-13): Run edge on ONE recording of a session

The first real match through the capture app (Cobham FC v Westlands, 12 Dec, uploaded under capture-test/): three cameras
whole, the fourth filmed with the phone's own camera app, to be made into a record later. The user: process the three one
by one (the edge stage) and look, the results kept for the join. Built on their yes:
- **Run edge** on every complete recording in the Phones page's camera table, a match's or a test upload's. It makes an
  ordinary EDGE GAME of that one recording (`capture.make_edge_game`: role / kind `edge`, named "<Home> v <Away> ·
  camera_02", short id `<session id>c<camera>`, 12 characters at most) and copies its record from the capture bucket
  into `source/<camera>/<file>`: the mosaic, coords.jsonl, proxy.mp4, meta.json, run_summary.json (the other files stay
  in the bucket), with the phones' own copy (`capture_copy`: server-side, sizes checked against the manifest, Copy again).
  Then the edge stage's own steps, unchanged: whistles, Kit, Process, Clips. No box starts by itself.
- **The exception to "a test upload is never processed"**: the operator's click, one camera, audited (`capture.edge`,
  with `test: true`). The session is not made ready, gets no phones game, its processing.json does not change; the API
  still refuses Process now on it. The pill now says "Test only · not processed".
- One live edge game per recording (409 names it; the table links to it); archive it to run the recording again (a new
  short id, `...c2b`). Refused in words: a recording not complete, no such recording, a deleted session.
- The page's sessions and their edge games come from one statement. Footage and Copy of such a game = `PhoneFootage`
  (its one camera). The journey and `edge._copied` take a done `capture_copy` as the copy.
- A recording must hold the whole match: the edge job asks for all four whistles on one proxy. A camera stopped at
  half-time (two recordings) is not handled yet.
- **Checked**: `tests/test_capture.py` 10 (1 new, the API end to end on moto), the full suite 264 passed, 1 skipped, the same 4
  failures as before; the seeded dev preview (the table, the
  confirm, the game's Copy and Whistles tabs); and CV-TwoCamera's own first steps on a 900-frame cut of the 12 Dec
  camera_02 record (cut, e1 box table, e2 shirt colour: 25,382 boxes, 25,255 coloured), so the newer phone build reads.
  NOT run: the copy on the real buckets (no phones copy has run there yet), a box on this record.
- **To use it**: `scripts\console_up.ps1`. No migration, no new IAM right expected (GetObject on capture-test/* is there).

### The first edge run on an app recording: the link's clip failed, fixed in CV-TwoCamera (2026-12-13, twocam-68)

cobwes1212c2 (camera_02): the ids and numbers were made, the viewer clip failed after 27 minutes. All three phones'
`proxy.mp4` say 120 frames a second and run at 30 (one frame 10 ms late in the first second), and the packer trusted the
label. Fixed there (1d5cd3b): the clock from the frames, a 60-frame trial cut before the long one, the ids saved before
the clip (new step `ls`, named here in ecaa6aa). Not yet run on a box. To go on: no old box up, then "Add boxes". Run
edge on camera_01 / camera_03 only once camera_02's clips are in.

### The three phones of the 12 Dec match joined, a trial on the PC (2026-12-13; no Console code)

- `D:\Gamescope\CV-TwoCamera\join\` (its HANDOFF twocam-72): both halves on one pitch map, one shirt per man, a top-down
  page per half in `D:\Gamescope\EdgeClips\cobwes1212_join\h1|h2\index.html`. About 20 of 22 on the map at a moment.
- What the Console would need to hand it: every camera's linked halves, each phone's `meta.json`, `calib_4k.mp4`, `proxy.mp4`,
  the shared whistle, the team sheet with each keeper's shirt colour, and 5 or more pitch landmarks per camera (clicked by
  hand here). Not designed, not built: the join as a run, the ball, events, the app's zip.

### camera_04 of the 12 Dec match is 1080p (2026-12-13, looked at; nothing built)

`D:\\Gamescope\\Cobham_12_Dec\\20261212_135354.mp4` (11.4 GB, the phone's own camera app): 1920x1080, HEVC 10-bit HDR (HLG), 30 fps,
12.2 Mbit/s, 2:01:58 with sound. The halfway line looking towards the trees, opposite camera_02; by its file name it starts
about 54 s before camera_02 (three moments looked at agree; a measured offset is owed). Wider than camera_02 as well: the
median player is 58 px tall (234 boxes, 20 frames, YOLOv8x) against about 126 px in camera_02's 4K. Shirt numbers read
by eye from about 70 px up, not at 50-60. Good for positions, the second view and near players' numbers; not for far numbers.
MobileApp's `replay_v2.py` takes 3840x2160 only: this one must be enlarged and turned from HDR to normal colour first. To be
done after the three app cameras. The user: the rule against numbers on one or two weak reads waits.

### The MobileApp team's answers on the 12 Dec recordings (2026-12-13, for the join)

- **Clocks**: no time check succeeded on any phone (our reading too). Each phone's wall clock kept to its own boot clock
  within 0.6 ms over the match (checked here on the three clock.jsonl). That compares two clocks driven by ONE crystal:
  it rules out a jump, not a rate difference BETWEEN phones (10 ppm = 72 ms = 2 frames over two hours). So "one offset
  per phone" is a guess to test: measure the offset between cameras near the start AND near the end.
- **From app 2026.12.13** the cameras sync to the controller: use `cam_to_utc_ms` of the LAST line of clock.jsonl;
  `time_source` says where it came from, "phone" = not synced. Recordings before it that did reach a time server can hold
  a reading about 1.5 s off: ignore outliers.
- **camera_03 stays 3** (the session is right, its match.json says 4): the corner looking towards the trees, camera_04's
  place on 19 Sep. The fourth recording will be **camera_04**, probably the halfway line looking towards the trees (to be
  confirmed).

## THE PHONE MATCH, END TO END, WITHIN ONE HOUR: THE DESIGN (13 Dec 2026, capture-7; built 14 Dec, not yet run on AWS)

The user: the last phone finishes uploading, the cloud starts by itself, both halves are in the app within an hour, run from the
Console. It replaces capture-2's decisions 3, 4, 5, 7, 8 and 10 where they differ. **[U]** = the user said so; **[P]** = proposed
to the user and not objected to, still theirs to change.

### The run

| | Step | By itself how | Held when |
|---|---|---|---|
| 1 | Start | `expectedCameras` phones say `finished`; else 30 minutes quiet with 2 or more complete phones [U: a trigger; P: the 30 minutes] | fewer than 2 phones |
| 2 | Team sheet, fixtures | in `session.json`, from the app [U: the sheet is MANDATORY; P: typed in the app at set-up] | no sheet: held. No fixture: processed, delivery waits |
| 3 | Find the halves | the line-up at the first kick-off, everybody leaving at half-time and at the end; one clock carries it to every phone [P] | not found: the Console's whistle marks, as today |
| 4 | Every phone by itself | the edge chain, all pieces of all phones at once (CV-TwoCamera, unchanged) | a piece fails three times |
| 5 | Shirt colours | each phone's colour groups to the team whose colour (session.json) they point to, how bright they are and how many wear them at once; officials = the rest; keepers by `goalkeeperColour` [U: by itself] | two kits too close, or a big group like neither |
| 6 | Cameras on the pitch | 6 or more named pitch points per phone from the app, refined on the paint and on players two phones see (`join/make_rig.py`) [U: the points from the app] | the paint missed by more than a set distance |
| 7 | One clock | the phones' clocks, then measured on players two phones see | |
| 8 | Who is who across the phones | **THE NEW JOIN** (`CV-TwoCamera/join`) [U, 13 Dec: "The new one is way more accurate"], not CV's 9d / 9g / 9h | |
| 9 | Ball | CV's ball chain on all phones (`join/ball.py`) | |
| 10 | Possession, events, stats, the zip | CV's own code unchanged, through `join/deliver.py` | |
| 11 | The videos | the phones' 720p cut to the half on one clock, so frame n is the same moment everywhere | |
| 12 | The gate, then the app | all checks pass: each half goes to its own fixture by itself [U]. Not: held with the reason, one click ships it anyway [P] | see below |
| 13 | Verify | after delivery; a correction makes the next version, as today | |

THE GATE [P; the limits are to be set on 12 Dec]: the cameras on the paint; one player in two phones close together; named players at a
moment; a hidden phone's wrong share; never more than 11 a side; the ball found; two halves of a plausible length.

### Why the new join (measured 13 Dec; `D:\Gamescope\EdgeClips\cobwes1212_sidebyside`)

The first half of 12 Dec, minutes 10 to 20, the same boxes, colours, reads, clock and camera places for both; main given the
join's own cleaned-up ids:

| | CV's 9d / 9g / 9h | The join |
|---|---|---|
| Named at a moment, of 22 | 13.4 | 19.3 |
| Clear shirts: right / wrong / not named | 78.3 / 2.6 / 19.1 % | 98.7 / 1.0 / 0.3 % |
| The laptop's time | 18 min | under 1 min |

24 disagreements judged on the phones' 4K: the join right on 21, CV on 1, 2 mixed. The three join errors were one fault: two team-mates
cross and the phone swaps them. Those three are fixed; over a whole half the fix is a small gain (CV-TwoCamera twocam-76).

### Built, 13-14 Dec (CV-TwoCamera, twocam-76)

The crossing fix and `join/deliver.py`: both halves of 12 Dec from the join to CV's zips on the PC in 4 to 5 minutes: 4-1, the real score (the user), the five goals
it found all real on the video. Weak: the ball is seen a third of the time, so possession, passes and scorers are thin until the mobile
thread's ball detector comes. The join itself now takes about 4 minutes a half.

### The hour (minutes after the last upload; mostly estimates, the first real run measures it)

0-3 boxes; 3-25 every 5-minute piece of every phone at once (9 to 21 min each on cob1404) with the colours, the drift and the videos
beside them; 25-31 each phone's half linked; 31-35 the cameras placed; 35-39 the join; 39-46 the ball; 46-50 events and zip; 50-55
upload. About 55. Slack: a phone's pieces start when ITS upload is in. Three phones = 60 boxes' worth of the 64 AWS allows at
once (4 vCPU each, 256 in all); four phones need the limit raised to 384 vCPU (the user's request to AWS).

### Who starts it with nobody signed in [P]

The Console runs on the user's PC on the user's own sign-in, so it cannot. A small starter in AWS watches `gamescope-capture-events`; on "ready" it
starts one ordinary (no GPU) box for the match with its own limited rights; that box starts the GPU boxes, runs steps 5 to 12 and writes
the status files the Console reads today. The Console shows it, can start, stop and re-run it, and releases a held match. `done`
= delivered; a held match stays `running`, so the phones keep their 4K.

### The order of the build, each tried on 12 Dec

1. The join chosen. DONE. 2. CV's files from it. DONE. 3. Colours by themselves. DONE (twocam-77). 4. Halves by themselves. DONE
(twocam-78). 5. Cameras from named points. DONE (twocam-79). 6. The gate. DONE. 7. The videos. DONE. 8. All of it on AWS from one click in the
Console: BUILT, NOT YET RUN ON AWS (below). 9. Start and delivery by themselves: BUILT while a Console is signed in, off until switched on; with nobody
signed in: not built (it needs a small machine of its own in AWS, the user's decision).

Asks out: `docs/ask_mobileapp_auto_trigger_fixtures.md` (trigger, a fixture per half, the sheet, the pitch points); the ball is
`D:\Gamescope\CV-TwoCamera\docs\ASK_MOBILEAPP_BALL.md`.

## THE PHONE MATCH FROM ONE CLICK, AND BY ITSELF (14 Dec 2026, capture-8 and capture-9; built, not yet run on AWS)

The user: "Continue building the pending stuff mate. Yes, the request has been sent to the mobile thread. They are building it as we speak. Also, I
believe the camera clock upload was missing. That is being worked on as well". Both asks went out on 14 Dec.

**One click (capture-8).** A phones game has a Process tab (`PhoneMatch.tsx`, `api/phones.py`, `services/phones.py`). It says what the app did not send
(a team sheet, a shirt colour, a goalkeeper's colour, a phone's pitch points), and Start is grey until nothing is missing. What is missing can be given there as one JSON
file in the app's own words (`<m>/edge/extras.json`; its "points" = `{"camera_01": <pitch_points.json>}`). Start writes `<m>/edge/match.json` and launches boxes with CV-TwoCamera's
worker in mode "match": every phone's halves, kits and pieces, then one last unit that places the cameras, joins, finds the ball, cuts the videos, writes the app's files
and runs the gate. One table of units for all phones; then the result: "May go to the app", or "Held" with the reasons, and the files.
The files lie where the GoPro games' lie (`<m>/delivery/zips`, `<m>/delivery/proxies`, `delivery.json` with `"source": "phones"`), so the Ship tab works as it is: one fixture per half.

**A test upload as a match.** `capture-test/` is still never processed by itself; "Try it as a match" on the Phones page makes a game from one by hand.
For 12 Dec the missing part is ready: `D:\Gamescope\EdgeClips\auto1212\extras_12dec.json` (both sheets, the points read off the stills).

**By itself (capture-9, `services/autopilot.py`).** A switch on the Phones page, off until turned on. It calls the same routes as the buttons: a session quiet for 30 minutes with
two complete phones is confirmed; a copied match with nothing missing is started; a match the gate lets go is uploaded, each half to its own fixture, one after the other;
when the app has receipted every file the phones read "done". A match that waits or is held says why in `processing.json` and on the Phones page, and is never sent by itself. Boxes it starts run the
code the last start by hand pushed. It works while somebody is signed in to the Console; that is the piece missing for "nobody clicks".

**12 Dec from one job, on the laptop (the last unit's work, `join/match.py`; CV-TwoCamera twocam-79).** Nobody touched it: the gate says "may go", score 4-1 (2-0 at half-time), the same
shirt within 2 m of the by-hand version on 99.8 % of moments in both halves. Seconds: cameras placed 487, joined 183 + 135, ball 322 + 405, names checked 448 + 415 (beside the ball), app's files 181,
gate 13, videos 679 the first time. Side by side that is about 20 to 25 minutes for this last unit; what the per-phone units before it take on AWS is not measured for a whole match yet.

Tests on moto: `tests/test_phones.py`, `tests/test_autopilot.py` (the last upload to both halves in the app). Not handled yet: a phone that recorded in two parts, extra time, a spot box
lost in the last unit (it starts that unit again). Known before this and left: the operator policy lacks `ec2:DescribeAvailabilityZones` (`test_iam_policy` fails on it), three c19 tests fail on files no longer on the laptop.
