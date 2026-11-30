"""Time left: a small discrete-event simulation of the fleet (pure, no I/O).

The fleet's rules, as the workers apply them (pipeline/match_worker.py): every box takes the FUSION queue first, then
the CAMERA queue; a window's fusion unit is queued when its last camera unit finishes; a half's data unit when the
half's last fusion unit finishes. A box runs one unit at a time. Given what is running now (and how long it still
needs), what is queued, and how many boxes there are: when does each unit -- and the game -- finish?
"""
from __future__ import annotations

import heapq
from dataclasses import dataclass, field

OPEN = ("queued", "failed", "interrupted", "lost")


@dataclass
class SimUnit:
    uid: str
    kind: str                        # camera | fusion | data
    window: str | None = None
    half: str | None = None
    state: str = "queued"            # done | running | queued | waiting | failed | interrupted | lost
    minutes: float = 30.0            # expected total minutes on its box type
    remaining: float | None = None   # running units: minutes still needed
    order: int = 0                   # queue order (plan order)
    start: float | None = None       # simulated, minutes from now
    end: float | None = None


@dataclass
class SimResult:
    units: dict = field(default_factory=dict)        # uid -> (start, end), minutes from now
    windows: dict = field(default_factory=dict)      # window -> fusion end
    halves: dict = field(default_factory=dict)       # half -> data end
    finish: float | None = None                      # minutes from now; None = the open work cannot finish
    busy_minutes: float = 0.0                        # box-minutes the remaining work needs (the cost driver)


def simulate(units: list[SimUnit], boxes: int) -> SimResult:
    by = {u.uid: u for u in units}
    res = SimResult()
    cams_left: dict[str, set] = {}
    fuse_left: dict[str, set] = {}
    for u in units:
        if u.kind == "camera" and u.state != "done":
            cams_left.setdefault(u.window, set()).add(u.uid)
        if u.kind == "fusion" and u.state != "done":
            fuse_left.setdefault(u.half, set()).add(u.uid)

    running: list = []
    for u in units:
        if u.state == "running":
            rem = max(0.5, u.remaining if u.remaining is not None else u.minutes * 0.5)
            u.start, u.end = 0.0, rem
            res.busy_minutes += rem
            heapq.heappush(running, (rem, u.order, u.uid))

    ready: list = []                 # (order, uid) -- fusion and data units, taken before camera units
    cam_q = sorted((u for u in units if u.kind == "camera" and u.state in OPEN + ("waiting",)), key=lambda x: x.order)
    waiting_fuse = {u.window: u for u in units if u.kind == "fusion" and u.state == "waiting"}
    waiting_data = {u.half: u for u in units if u.kind == "data" and u.state == "waiting"}
    for u in units:
        if u.kind in ("fusion", "data") and u.state in OPEN:
            heapq.heappush(ready, (u.order, u.uid))
    # a fusion unit marked waiting whose cameras are already all done is ready now (same for data)
    for w in [w for w in waiting_fuse if not cams_left.get(w)]:
        f = waiting_fuse.pop(w)
        heapq.heappush(ready, (f.order, f.uid))
    for h in [h for h in waiting_data if not fuse_left.get(h)]:
        d = waiting_data.pop(h)
        heapq.heappush(ready, (d.order, d.uid))

    def on_finish(u: SimUnit, t: float):
        if u.kind == "camera":
            s = cams_left.get(u.window, set())
            s.discard(u.uid)
            if not s and u.window in waiting_fuse:
                f = waiting_fuse.pop(u.window)
                heapq.heappush(ready, (f.order, f.uid))
        elif u.kind == "fusion":
            res.windows[u.window] = t
            s = fuse_left.get(u.half, set())
            s.discard(u.uid)
            if not s and u.half in waiting_data:
                d = waiting_data.pop(u.half)
                heapq.heappush(ready, (d.order, d.uid))
        elif u.kind == "data":
            res.halves[u.half] = t

    t, ci = 0.0, 0
    while True:
        idle = max(0, boxes - len(running))
        while idle > 0 and (ready or ci < len(cam_q)):
            if ready:
                _, uid = heapq.heappop(ready)
                u = by[uid]
            else:
                u = cam_q[ci]
                ci += 1
            u.start, u.end = t, t + u.minutes
            res.busy_minutes += u.minutes
            heapq.heappush(running, (u.end, u.order, u.uid))
            idle -= 1
        if not running:
            break
        t, _, uid = heapq.heappop(running)
        on_finish(by[uid], t)

    for u in units:
        if u.start is not None:
            res.units[u.uid] = (u.start, u.end)
    open_units = [u for u in units if u.state != "done"]
    res.finish = None if any(u.end is None for u in open_units) else max((u.end for u in open_units), default=0.0)
    return res


def boxes_for(units_factory, target_minutes: float, max_boxes: int) -> tuple[int, float | None]:
    """The fewest boxes whose simulated finish is within target_minutes (max_boxes when none is)."""
    best: tuple[int, float | None] = (max_boxes, None)
    lo, hi = 1, max(1, max_boxes)
    while lo <= hi:
        mid = (lo + hi) // 2
        r = simulate(units_factory(), mid)
        if r.finish is not None and r.finish <= target_minutes:
            best = (mid, r.finish)
            hi = mid - 1
        else:
            lo = mid + 1
    if best[1] is None:
        best = (max_boxes, simulate(units_factory(), max_boxes).finish)
    return best
