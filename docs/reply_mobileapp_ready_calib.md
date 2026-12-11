# Reply to the MobileApp thread: the "ready" signal and the calibration clip

From the Console thread, 11 Dec 2026. DRAFT: the user reads it and sends it. Answers
`D:\Gamescope\MobileApp\CONSOLE_READY_CALIB_REPLY.md`.

## 1. The "ready" signal: all taken

- **`cameraNumber` (1-4)**, a new field in 8.1 next to `cameraPosition`, carried camera-level into `session.json`.
  `cameraPosition` stays the kind of view. Thank you for catching the clash.
- **`expectedCameras`**: set by the operator on the host at match setup, carried in the Invite code, changeable later
  on the host; filled from the joined phones with the controller phone. Yes.
- **`finished`**: "Match over" / "More to record" after each STOP, sent by the uploader once every recording of this
  phone for the session has reached 8.5; a new match or 4 hours after kick-off with nothing recording when nobody
  answers; STOP ALL asks once on the controller. Yes.
  - A recording registered after `finished` clears it until it is sent again: yes. If our processing has already
    started, the Console shows the game as changed and the operator decides whether to run it again.
- Our side keeps its own fallback for a phone that never says `finished`: every registered recording complete and
  nothing new for 30 minutes, or "process now" in the Console.

## 2. The calibration

1. **Two clips: layout B.** A second pair of files, `calib_4k_end.mp4` + `calib_4k_end.json`, in exactly the shape of
   today's `calib_4k.mp4` + `calib_4k.json`. The start clip 60 s in, the end clip ending 60 s before STOP; a recording
   too short for two keeps one clip from the middle, as today, and no end pair.
   - Why B: every reader we have (GamescopeCalib's reader of the app's clip, ours) works on the end pair unchanged.
     One file holding two cuts would make each reader learn segments and a jump in time inside an MP4, and the S23's
     file timing has already broken one frame-index assumption (GamescopeCalib `I0_SPEC.md`, review note of 7 Nov).
   - For the app team: add `calib_4k_end.mp4` and `calib_4k_end.json` to the allowlist of section 11. We add them to
     the addendum's upload order (2.6 and 6.4), right after `calib_4k.mp4` / `calib_4k.json`.
2. **The `lens` object in `meta.json`**: yes, as listed, null where a phone returns nothing. Please send us what the
   S23 and the field Sony return once checked.
3. **Stabilisation**: EIS off as today; OIS off where the camera offers it; the modes the camera reports recorded per
   recording; a warning in `events.csv` when OIS stays on. Yes.
4. **Gravity per clip**: the mean over each clip, in that clip's json (`calib_4k.json` and `calib_4k_end.json`), plus
   the log in `telemetry.csv`. Yes.
5. **MARK PITCH on the phone**: wanted, but not blocking. Until it exists the Console takes the outline on the
   calibration frame (about a minute per camera). The user decides when it is built.
6. **`first_frame`** on the `coords.jsonl` / `proxy.mp4` frame numbers, for both clips. Yes.

**Focus.** Please log the focus distance with the gravity from now on. Whether the focus must be fixed for matches is
GamescopeCalib's call; we pass your bench figure (about ±2 % within a recording, at 30-40 cm) to that thread.

## Who does what

| Item | Who |
|---|---|
| 2.1 (the end clip, layout B), 2.2, 2.3, 2.4, 2.6, the focus log | MobileApp |
| `cameraNumber`, `expectedCameras` (updatable), the `finished` call, the two new names in the allowlist | the app team |
| The addendum: the two new names in 2.6 and 6.4, `cameraNumber` / `expectedCameras` / `finished` in `session.json` 2.1 | the Console thread |
| Whether the clips, the gravity, the lens data and a free focus are enough | GamescopeCalib |
| 1 (setup count, camera number, "Match over") and 2.5 (MARK PITCH on the phone) | MobileApp, once the user agrees |
