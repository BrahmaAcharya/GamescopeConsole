# For the GamescopeCalib thread: calibrating a match filmed by 2 to 4 phones

From the Console thread, 11 Dec 2026. DRAFT: the user reads it and sends it. Nothing built on our side yet.

## Why

The phone capture app now uploads straight to our S3 bucket. A session is processed as a full game from 2 to 4
phones, every step in the Console:

1. each phone's recording through CV-TwoCamera's edge chain (one id per player and a shirt number per camera);
2. the cameras calibrated onto one pitch: **your auto run, card 4 of the Console's Calibration page**;
3. a light join of the cameras' ids, positions from the camera that owns that part of the pitch.

The 4K video never leaves the phone. Your auto run would get, per camera, these files instead.

## What each camera gives you

Per recording (a camera has one recording per half, or one for the match):

| File | What | Your use, as we see it |
|---|---|---|
| `calib_4k.mp4` + `.json` | 5 s of the full 4K, from the first still stretch after 60 s | the paint at 4K |
| `calib_4k_end.mp4` + `.json` | 5 s ending about 60 s before STOP; optional (short recordings, and until the app team's allowlist takes the names) | a second pose: did the phone move during the recording? |
| `proxy.mp4` | the whole picture, 1280 x 720 HEVC, 30 fps, the whole recording | sway; the frame lock from the players |
| `coords.jsonl` | every player box the phone tracked, in 4K pixels, per frame | the players' feet, in place of the box's 9c boxes you used on ein16 |
| `meta.json` `lens` | Camera2's intrinsics [fx, fy, cx, cy, s] and distortion [k1, k2, k3, p1, p2] in active-array pixels, the sensor, the stabilisation modes requested and reported, `reported_changes` | a lens prior |
| each clip's json | `first_frame` on the proxy / coords frame numbers, `gravity` [x, y, z] m/s^2 (phone axes: x right, y up, z out of the screen, upright portrait), `gravity_spread_deg`, `focus_dpt` | the camera's tilt and roll, as the GoPro's GRAV |
| `clock.jsonl` | NTP checks of the phone's clock | a first frame lock between phones (in the 27 s test: offset 20.9 ms, round trip 94 ms) |

The MobileApp thread's full description: `D:\Gamescope\MobileApp\CONSOLE_CALIB_BUILT.md`. The converting rule for the
lens figures is theirs (section "Turning the lens figures into 4K pixels"): the intrinsics are in active-array
pixels; the recorded 3840 x 2160 is the reported `crop_region` cut to 16:9 around its centre and scaled; a phone
hung upside down (`mount.rotate180`) turns the principal point to (W - cx, H - cy).

The S23 (from its camera service, not yet from a recording): intrinsics [2730.93, 2737.70, 2006.74, 1494.41, 0] on a
4080 x 3060 array, distortion [0.0786, -0.1583, 0.0928, 0, 0], 6.3 mm f/1.7, no distortion correction offered (so the
distortion applies to the recorded picture), focus calibration "approximate", a logical multi-camera. Our arithmetic,
if the crop region is the full array: fx about 2570 px at 4K, principal point about (1889, 1047), horizontal field of
view about 73.5 deg.

A first real upload (27 s, before the lens and gravity fields; one clip): S3
`capture-test/9a8db659-205c-47e4-827c-598c70b2ca8f/91abe98d8be463f7/c6dc6f0ca4ec/m_20261211_073440/`, local copy
`D:\Gamescope\MobileRecordings\capture_upload_test\`.

## Our questions

1. Does the auto run solve a camera from one or two 5 s clips at 4K for the paint, with the players' feet and the
   frame lock taken over the whole match from `coords.jsonl` and the proxy? What would you need in place of the box's
   boxes and sway?
2. The phones start recording at different moments, so the clips of different cameras are at different match times.
   Is that a problem for the paint? (The players' lock is over the whole match.)
3. The lens prior: is Camera2's description enough as a prior, and what do you do with a phone that leaves it empty
   (the MobileApp thread says many do)?
4. **Focus** is free, with `focus_dpt` logged. MobileApp measured about +-2 % change of scale within one recording on
   the bench (a laptop 30-40 cm away); at a pitch's distances it should be far smaller, not measured. Must the phone fix
   its focus for matches?
5. **Distortion correction**: on a phone that offers it (perhaps the field Sony), should the phone turn it off, as it
   does OIS?
6. **The logical multi-camera**: if the S23 switches its physical lens during a recording (`active_physical_id`, a
   `LENS` event), one calibration no longer holds. Must the phone keep one lens?
7. **Two poses per recording** (start and end clip): one calibration per recording with the sway between them, or a
   calibration per clip?
8. **2 to 4 cameras**: does the auto run's PASS need 4 cameras, or does it judge 2 or 3 the same way?
9. **The pitch outline**: until the phone can mark it, the Console takes it on the calibration frame (about a minute
   per camera). Anything else you want from the human door on a phone rig?
