"""The Check: each window's acceptance numbers (written by its fusion unit as acceptance.json) judged against
thresholds from the operator's own history. Provisional until the first new game's sample tunes them:

- cameras agree: INFORMATION ONLY for now (review of CV c3c9d65, 5 Oct). 9a2's box-to-box table pools every box of
  camera A, bodies camera B never detected included, so its median measures how much the two cameras' detections
  overlap as much as how well the maps agree: on c19's good maps it reads 0.78-2.81 m (every window LOOK or FAIL under
  the old 1.2 / 2.0 m bars). The co-travelling median (0.70-1.13 m on i00021, 0.61-1.13 m on c19) is capped at the
  1.5 m gate and stayed 0.88-1.05 m while i00001's camera_04 far half was ~20 m off. Neither is a same-body
  calibration error; a coverage-aware number is owed on the CV side before this item is graded again.
- sway anchor: mask 'pitch' with >= 150 inliers; a fence ('off-pitch') anchor is the mode that broke i00019
- clock: the boxes' 7a2 shift of a camera; above 2 frames the app's videos and the data part (c19: -3..-5, once -12);
  a camera 7a2 could NOT measure (clock_state unmeasured / refused / unconfirmed / corrected / no-marker) is a LOOK --
  0.0 there means "never measured", not "verified" (c19: camera_02 in 7 of 18 windows)
- paint check: projected painted lines vs the paint; Sep-19's camera_02 fix went 16.2 -> 5.2 px. NEVER A PASS (second
  review, 5 Oct): it scores only the line samples that land inside the dilated pitch outline, so a map that pushes lines
  out of it improves its own score -- on i00001, maps shifted 8-20 m and Sep-23's broken camera_04 map scored as well as
  or better than the verified ones. It shows its numbers and asks for a LOOK only when they are bad (fewer than half the
  samples found paint, or 12+ px); a sound, shift-sensitive score is owed on the CV side.
- ground fit (9d2, when on): a larger correction means a worse map (smk h2 warped 3.4-7.8 m)
"""
from __future__ import annotations

PASS, LOOK, FAIL, INFO = "pass", "look", "fail", "info"
ORDER = {PASS: 0, INFO: 0, LOOK: 1, FAIL: 2}
THRESHOLDS = {"sway_inliers": 150, "clock_look_f": 2.0, "paint_look_px": 12.0, "paint_found_min": 0.5,
              "ground_look_m": 2.0}
UNMEASURED = {"unmeasured": "7a2 found no confident path: the clock ships as cut, unverified",
              "refused": "7a2 measured an offset and did not write it (a drift refusal or a refused write): unverified",
              "unconfirmed": "7a2 corrected it in an earlier pass and could not re-measure it",
              "corrected": "7a2 corrected it in its last pass and never re-measured it",
              "no-marker": "7a2 left no measurement: unverified"}


def _item(key, label, state, detail):
    return {"key": key, "label": label, "state": state, "detail": detail}


def _m(x):
    return "?" if not isinstance(x, (int, float)) else f"{x:.2f} m"


def _pct(x):
    return "?" if not isinstance(x, (int, float)) else (f"{round(100 * x)}%" if x <= 1 else f"{x}%")


def judge(metrics: dict | None) -> dict:
    """{state, items[]} for one window's acceptance.json; state = the worst item ('pending' when none yet)."""
    if not metrics:
        return {"state": "pending", "items": []}
    if metrics.get("error"):
        return {"state": LOOK, "items": [_item("error", "Acceptance numbers", LOOK, f"not collected: {metrics['error']}")]}
    t, items = THRESHOLDS, []
    for p in metrics.get("pairs") or []:
        if p.get("median_m") is None and p.get("co_travel_median_m") is None:
            continue
        items.append(_item(f"agree:{p.get('a')}:{p.get('b')}", f"{p.get('a')} and {p.get('b')} boxes", INFO,
                           f"co-travelling track pairs {_m(p.get('co_travel_median_m'))} over "
                           f"{p.get('co_travel_pairs', '?')} pairs; nearest box {_m(p.get('median_m'))}, "
                           f"{_pct(p.get('in_gate'))} in gate over {p.get('n', '?')} boxes (includes bodies the other "
                           f"camera never detected; not graded)"))
    for cam, c in sorted((metrics.get("cameras") or {}).items()):
        sw = c.get("sway")
        if sw:
            ok_mode = sw.get("mode") == "pitch"
            n = sw.get("inliers") or 0
            st = PASS if ok_mode and n >= t["sway_inliers"] and not sw.get("weak") else LOOK if ok_mode else FAIL
            items.append(_item(f"sway:{cam}", f"{cam} sway anchor", st,
                               f"anchored on {sw.get('mode')}, {n} points" + (" (weak)" if sw.get("weak") else "") +
                               f" (needs the pitch and {t['sway_inliers']}+)"))
        cs, shift = c.get("clock_state"), c.get("clock_shift_f")
        if cs in UNMEASURED:
            res = c.get("clock_residual_f")
            moved = f"; the boxes moved it {shift:+.0f} frames" if shift else ""
            measured = f"; 7a2 measured {res:+.1f} f" if isinstance(res, (int, float)) and cs in ("refused", "corrected") \
                else ""
            items.append(_item(f"clock:{cam}", f"{cam} clock", LOOK, UNMEASURED[cs] + measured + moved))
        elif shift is not None:
            res = c.get("clock_residual_f")
            items.append(_item(f"clock:{cam}", f"{cam} clock", PASS if abs(shift) <= t["clock_look_f"] else LOOK,
                               f"the boxes moved it {shift:+.0f} frames (look above {t['clock_look_f']:.0f})" +
                               (f"; re-measured at {res:+.1f}" if res is not None and cs == "verified" else "")))
        if c.get("paint_px") is not None:
            # never a pass: the score is blind to a map that shifts lines out of the outline (module doc)
            px, found, allpx = c["paint_px"], c.get("paint_found"), c.get("paint_all_px")
            has_found = isinstance(found, (int, float))
            bad = px > t["paint_look_px"] or (has_found and found < t["paint_found_min"]) \
                or (isinstance(allpx, (int, float)) and allpx > t["paint_look_px"])
            worst = min(((v.get("found", 1.0), k) for k, v in (c.get("paint_lines") or {}).items()), default=None)
            items.append(_item(f"paint:{cam}", f"{cam} paint check", LOOK if bad else INFO,
                               f"painted lines {px:.1f} px from the paint" +
                               (f"; {_pct(found)} of the line samples found paint" if has_found else "") +
                               (f", {allpx:.1f} px over all of them" if has_found and isinstance(allpx, (int, float))
                                else "") +
                               (f"; worst line {worst[1]} at {_pct(worst[0])}" if worst and worst[0] < 0.9 else "") +
                               " (not graded: it cannot see a map shifted off the outline -- the eye check decides)"))
        if c.get("ground_fit_m") is not None:
            g = c["ground_fit_m"]
            items.append(_item(f"ground:{cam}", f"{cam} ground fit", INFO if g <= t["ground_look_m"] else LOOK,
                               f"corrected {g:.1f} m (larger = the map fits worse)"))
    nm = metrics.get("named")
    if nm:
        extra = "".join(f", {nm[k]} {w}" for k, w in (("unclaimed", "unnamed bodies"), ("officials", "official rows"))
                        if nm.get(k))
        items.append(_item("named", "Named players", INFO,
                           f"{nm.get('numbered', '?')} of {nm.get('players', '?')} named" + extra))
    clocked = {f"{cam}: 7a2" for cam, c in (metrics.get("cameras") or {}).items() if c.get("clock_state") in UNMEASURED}
    for p in metrics.get("problems") or []:
        if not any(p.startswith(k) for k in clocked):       # the camera's clock item says it already
            items.append(_item("problem", "Note", LOOK, p))
    worst = max((ORDER[i["state"]] for i in items), default=0)
    state = next(s for s, r in ((FAIL, 2), (LOOK, 1)) if r == worst) if worst else \
        (PASS if any(i["state"] == PASS for i in items) else INFO)      # PASS and INFO tie: a graded pass shows
    return {"state": state, "items": items}


MISSING_GRACE_S = 900            # > the worker's ACCEPT_TIMEOUT_S (600): a slow collection is late, not missing


def judge_window(metrics: dict | None, fusion_state: str | None, ended_at, now) -> dict:
    """The window's Check: judge(metrics), except that a fusion unit done more than MISSING_GRACE_S ago with no
    numbers reads 'missing' (LOOK), never 'waiting' for good. The Check tab and the journey share it."""
    if metrics is None and fusion_state == "done" and ended_at is not None \
            and (now - ended_at).total_seconds() > MISSING_GRACE_S:
        return missing()
    return judge(metrics)


def missing() -> dict:
    """A window whose fusion unit finished more than MISSING_GRACE_S ago with no acceptance.json: LOOK, never
    'waiting' for good (the file lands seconds after done.json; a box lost in between, or a failed write, leaves
    none -- a re-delivered message is skipped as done, so nothing writes it later)."""
    return {"state": LOOK, "items": [_item("missing", "Acceptance numbers", LOOK,
                                           "the window's fusion unit finished without writing acceptance.json -- "
                                           "check this window by eye, or re-run it from its last step")]}
