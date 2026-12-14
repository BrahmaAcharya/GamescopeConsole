# To the MobileApp thread (and, through it, the app team): start by itself, deliver by itself

13 Dec 2026, from the phone pipeline thread. The user's goal: the last phone finishes uploading, the cloud starts by itself, and the
result is in the app within ONE HOUR, for both halves, with nobody clicking. Four things are missing. The ball is a separate ask
(`D:\Gamescope\CV-TwoCamera\docs\ASK_MOBILEAPP_BALL.md`).

What the 12 Dec match sent (`session.json`): `fixtureId` null, `expectedCameras` null, every camera `finished` false,
`teamId` null, no team sheet. Nothing could have started by itself, and nothing could have been delivered.

## 1. "All uploads are done"

Already agreed (v1.1 of the capture API, section 2.1), not in the 12 Dec file:
- `expectedCameras` (2 to 4), set on the host phone at match set-up;
- `finished: true` per camera, once every recording of that phone has been uploaded.

We start when `expectedCameras` cameras say `finished`. No extra call is needed: the rewrite of `session.json` is the trigger.
If a phone never says it, we go on 30 minutes after the last file with the phones that are complete (two at least).

## 2. A fixture PER HALF

The app keeps one dataset per fixture, so each half is delivered to its own. `session.json` holds one `fixtureId`. Please add:

```json
"fixtures": { "h1": "<match uuid>", "h2": "<match uuid>" }
```

`fixtureId` stays as it is for everything else. Rules: both are the MATCH uuids (the page's Copy ID); they may arrive
later than the recordings (the file is rewritten, we deliver then); a capture without them is processed and waits.
**If the app team would rather have one fixture hold both halves, say so: that is better for everybody, and then one id is enough.**

## 3. The team sheet (the user: mandatory)

A phone match is not processed without one. Entered once on the host phone at set-up, both teams, sent in `session.json`:

```json
"teamSheet": {
  "home": { "goalkeeperColour": "#6a3fa0",
            "players": [ { "number": 1, "name": "A. Hardy", "starts": true, "goalkeeper": true },
                         { "number": 12, "name": "D. Brown", "starts": false } ] },
  "away": { "goalkeeperColour": "#f08020", "players": [ ... ] }
}
```

- Numbers and who starts are needed; names may be empty. 11 starters a side, exactly one goalkeeper among them.
- `goalkeeperColour`: the shirt the keeper wears today. He wears neither his team's colour nor the referee's, and the number alone does
  not tell him from a referee. A colour picker with about ten colours is enough.
- `home.colours` / `away.colours`: the shirts worn TODAY (the 12 Dec file had them right). We sort the teams by them.
- A change after kick-off (a late swap) rewrites the file; we use the last one before we start.

## 4. Where the cameras stand: named points of the pitch

We place each phone on the pitch from at least 6 named points in its own picture. On 12 Dec they were read off the stills by eye.
The user is looking at a line model in the app to find them; tapping them at set-up does as well. Per recording, a file
`pitch_points.json` beside `meta.json` (or the same block inside it):

```json
{ "picture": [3840, 2160], "frame": 1800, "source": "model",
  "points": [ { "name": "halfway_near", "x": 1670, "y": 2096, "confidence": 0.93 } ] }
```

- `frame` = the frame of `video_4k.mp4` the points are on; best the first frame of `calib_4k.mp4`.
- Pixels of the 4K picture as recorded, lens bend included. Nothing needs to be corrected.
- 6 points or more, spread over the picture, not all on one line. Within about 25 px is enough: the rest is refined on the paint.
- Names, as the phone sees the pitch (near = the touchline it stands on; left and right as seen): `corner_near_left`,
  `corner_near_right`, `corner_far_left`, `corner_far_right`, `halfway_near`, `halfway_far`, `circle_near`, `circle_far` (where the
  halfway line cuts the circle), `circle_left`, `circle_right`, `centre_spot`; and per end (`left` / `right`): `box_near_<end>`,
  `box_far_<end>` (the penalty box's corners in the field), `box_line_near_<end>`, `box_line_far_<end>` (the same box on the goal line),
  `six_near_<end>`, `six_far_<end>`, `six_line_near_<end>`, `six_line_far_<end>`, `spot_<end>`.
  A phone on a corner calls "near" the touchline side it stands on.
- A point the model is not sure of: leave it out. A wrong name costs more than a missing point.

## What we answer

`processing.json` as agreed: `waiting`, `queued`, `running`, `done` or `failed`. `done` now means delivered into the app, by itself. A
match our checks hold back stays `running` with the reason in the message, so the phones keep their 4K.

Please tell us: which of these the app team must do and which you can, and when a build carrying them can film a match.
