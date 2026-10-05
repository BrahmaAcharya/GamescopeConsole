"""The Check: each window's acceptance numbers (written by its fusion unit as acceptance.json) judged against
thresholds from the operator's own history. Provisional until the first new game's sample tunes them:

- cameras agree (same body, two cameras, ground distance): i00021 passed at 0.70-1.13 m, i00019 failed at 2.5-4 m
- sway anchor: mask 'pitch' with >= 150 inliers; a fence ('off-pitch') anchor is the mode that broke i00019
- clock: the boxes' 7a2 shift of a camera; above 2 frames the app's videos and the data part (c19: -3..-5, once -12)
- paint check: projected painted lines vs the paint; Sep-19's camera_02 fix went 16.2 -> 5.2 px
- ground fit (9d2, when on): a larger correction means a worse map (smk h2 warped 3.4-7.8 m)
"""
from __future__ import annotations

PASS, LOOK, FAIL, INFO = "pass", "look", "fail", "info"
ORDER = {PASS: 0, INFO: 0, LOOK: 1, FAIL: 2}
THRESHOLDS = {"agree_pass_m": 1.2, "agree_look_m": 2.0, "sway_inliers": 150, "clock_look_f": 2.0,
              "paint_pass_px": 6.0, "paint_look_px": 12.0, "ground_look_m": 2.0}


def _item(key, label, state, detail):
    return {"key": key, "label": label, "state": state, "detail": detail}


def judge(metrics: dict | None) -> dict:
    """{state, items[]} for one window's acceptance.json; state = the worst item ('pending' when none yet)."""
    if not metrics:
        return {"state": "pending", "items": []}
    if metrics.get("error"):
        return {"state": LOOK, "items": [_item("error", "Acceptance numbers", LOOK, f"not collected: {metrics['error']}")]}
    t, items = THRESHOLDS, []
    for p in metrics.get("pairs") or []:
        med = p.get("median_m")
        if med is None:
            continue
        st = PASS if med <= t["agree_pass_m"] else LOOK if med <= t["agree_look_m"] else FAIL
        extra = f", {round(100 * p['in_gate'])}% in gate" if isinstance(p.get("in_gate"), (int, float)) and p["in_gate"] <= 1 \
            else (f", {p['in_gate']}% in gate" if p.get("in_gate") is not None else "")
        items.append(_item(f"agree:{p.get('a')}:{p.get('b')}", f"{p.get('a')} and {p.get('b')} agree", st,
                           f"median {med:.2f} m{extra} over {p.get('n', '?')} boxes (pass at most {t['agree_pass_m']} m)"))
    for cam, c in sorted((metrics.get("cameras") or {}).items()):
        sw = c.get("sway")
        if sw:
            ok_mode = sw.get("mode") == "pitch"
            n = sw.get("inliers") or 0
            st = PASS if ok_mode and n >= t["sway_inliers"] and not sw.get("weak") else LOOK if ok_mode else FAIL
            items.append(_item(f"sway:{cam}", f"{cam} sway anchor", st,
                               f"anchored on {sw.get('mode')}, {n} points" + (" (weak)" if sw.get("weak") else "") +
                               f" (needs the pitch and {t['sway_inliers']}+)"))
        if c.get("clock_shift_f") is not None:
            f = abs(c["clock_shift_f"])
            items.append(_item(f"clock:{cam}", f"{cam} clock", PASS if f <= t["clock_look_f"] else LOOK,
                               f"the boxes moved it {c['clock_shift_f']:+.0f} frames (look above {t['clock_look_f']:.0f})"))
        if c.get("paint_px") is not None:
            px = c["paint_px"]
            st = PASS if px <= t["paint_pass_px"] else LOOK if px <= t["paint_look_px"] else FAIL
            items.append(_item(f"paint:{cam}", f"{cam} paint check", st,
                               f"painted lines {px:.1f} px from the paint (pass at most {t['paint_pass_px']:.0f})"))
        if c.get("ground_fit_m") is not None:
            g = c["ground_fit_m"]
            items.append(_item(f"ground:{cam}", f"{cam} ground fit", INFO if g <= t["ground_look_m"] else LOOK,
                               f"corrected {g:.1f} m (larger = the map fits worse)"))
    nm = metrics.get("named")
    if nm:
        items.append(_item("named", "Named players", INFO, f"{nm.get('numbered', '?')} of {nm.get('players', '?')} named"))
    for p in metrics.get("problems") or []:
        items.append(_item("problem", "Note", LOOK, p))
    state = max((i["state"] for i in items), key=lambda x: ORDER[x], default=INFO)
    return {"state": state, "items": items}
