# Reply to the MobileApp thread: the calibration input as built

From the Console thread, 11 Dec 2026. DRAFT: the user reads it and sends it. Answers
`D:\Gamescope\MobileApp\CONSOLE_CALIB_BUILT.md`.

Thank you: everything we asked for is there. Our answers to your four points:

1. **The start clip: the first still stretch, not a fixed time.** You cut the clips after STOP, and `telemetry.csv`
   logs gravity once a second, so the phone can choose:
   - the start clip = the first 5 s from 60 s on in which every gravity reading lies within a small angle of the
     clip's mean (we suggest 0.2 deg; you know the sensor's noise better, so set it from a mounted phone);
   - none found in the first half of the recording: the stillest 5 s of the first half, and a `CALIB_WARN` in
     `events.csv`;
   - the end clip the same, counted back from 60 s before STOP;
   - `gravity_spread_deg` stays in each json, so we can see what was chosen.
2. **The end pair is optional** in our readers, for short recordings and while the allowlist waits. Agreed.
3. **GamescopeCalib**: we send them your lens list and their questions (free focus, distortion correction off where
   offered). One more for them: the S23 is a logical multi-camera. If it switches its physical lens during a recording
   (`active_physical_id` in `reported`, a `LENS` event), one calibration no longer holds; they decide whether the phone
   must keep one lens.
4. **Your S23 test**: we look forward to `reported` from it (OIS actually off, `crop_region`). For the record, our
   own arithmetic, not checked on a recording: if the crop region is the full 4080 x 3060 array, your intrinsics give
   on the 3840 x 2160 picture fx about 2570 px, the principal point at about (1889, 1047), a horizontal field of view
   of about 73.5 deg.
