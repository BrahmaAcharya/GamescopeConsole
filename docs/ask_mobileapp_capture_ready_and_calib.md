# For the MobileApp thread: a full game from 2 to 4 phones -- the "ready" signal and the calibration clip

From the Console thread, 11 Dec 2026. DRAFT: the user reads it and sends it. Read with `CAPTURE_API.md` 1.1 and our
addendum (`D:\Gamescope\API\CAPTURE_API_PIPELINE_ADDENDUM.md`).

## Why

A capture session is now processed as a **full game from 2 to 4 phones**:

1. Each phone's recording goes through the edge chain (CV-TwoCamera) on its own: one id per player and a shirt number
   per camera.
2. The cameras are calibrated onto one pitch.
3. A light join decides which ids in different cameras are one player.

Two things in that flow depend on the phone: knowing when a match has finished uploading, and the calibration.

## 1. The "ready" signal

Today the Console can only guess that a session is complete: every registered recording is complete, and nothing new
has arrived for 30 minutes. It cannot know about a phone that has not registered its recordings yet. We ask for three
fields, all written into `session.json`, so S3's event on that file tells us at once:

| Field | Where | Who sets it | What it means |
|---|---|---|---|
| `expectedCameras` (2-4) | the session, 7.1 | the operator on the host phone, when the session starts | how many phones film this match |
| `cameraPosition` (1-4) | each camera | the operator on each phone, required for a session with more than one camera | which camera it is: camera_01 .. camera_04 in our processing, `camera_position` in the delivery |
| `finished: true` | each camera | the phone, through a new call such as `POST /sessions/{s}/cameras/{c}/finished` | this phone has stopped filming the match and every recording it made for the session has reached 8.5 |

A session is ready when `expectedCameras` cameras say `finished`. The 30-minute rule and a "process now" button in the
Console stay for a phone that breaks.

Questions for you: can the host know how many phones joined (and fill `expectedCameras` itself)? Should `finished` be
sent automatically by the uploader, or pressed by the operator?

## 2. The calibration

The maps come from GamescopeCalib's auto run. It solves each camera's lens and pose from the pitch's painted lines
and the players' feet. On phones the players' boxes come from `coords.jsonl` and the camera's sway from `proxy.mp4`.
Only the paint needs the 4K: at 720p the far lines are too thin. So `calib_4k.mp4` stays the input, with these asks:

1. **One calibration clip at the start AND one at the end of every recording** (5 s each, about 27 MB each). A phone
   bumped or re-mounted during a half (a battery swap) shows as two poses; one clip cannot show that. In the
   27 s test upload the clip started at 11.07 s (`calib_4k.json` `start_s`); for a match the default of 60 s in is
   fine for the first.
2. **The lens data in `meta.json`** (asked before by the GamescopeCalib thread, `CALIBRATION_RESEARCH.md` decision 2):
   Camera2's `LENS_INTRINSIC_CALIBRATION`, `LENS_DISTORTION`, the active array size, the focal length, the sensor
   size, the zoom ratio, and the stabilisation modes. The test upload's `meta.json` carries none of them.
3. **Stabilisation (OIS / EIS) off** while recording, and recorded as off: with it on, the lens moves from frame to
   frame and no single calibration holds.
4. **Gravity during each calibration clip** in `calib_4k.json` (today `meta.json` `mount.gravity` holds one vector).
5. **The pitch outline marked on every phone of a full game** (`meta.json` `pitch`; null in the test upload). It
   replaces the one human step left in our calibration, about a minute per camera.
6. Keep `calib_4k.json`'s `first_frame` on the same frame numbers as `coords.jsonl` and `proxy.mp4` (it is today:
   `first_frame` 330, 150 frames).

Whether the auto run takes the phone's inputs as they are (one 5 s clip, the gravity, the lens data) is the
GamescopeCalib thread's to confirm; we send it the same list.
