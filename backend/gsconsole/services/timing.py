"""The time model: how long a step takes on a box type for a window of N frames.

History first (median of finished step runs in the database, scaled by window length), the c19-measured catalog
defaults otherwise. Rebuilt per request -- a few hundred rows; no cache to go stale.
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from .. import catalog, models

REF_FRAMES = 8730            # the c19 window the catalog was measured on


@dataclass
class TimeModel:
    hist: dict = field(default_factory=dict)       # (step, itype) -> median minutes per REF_FRAMES
    hist_any: dict = field(default_factory=dict)   # step -> median minutes per REF_FRAMES (g6.2xlarge-equivalent)
    loops: dict = field(default_factory=dict)      # step -> extra runs per unit (share that re-ran)
    overhead: dict = field(default_factory=lambda: dict(catalog.OVERHEAD_MIN))

    def step(self, code: str, itype: str | None, frames: int | None = None) -> float:
        scale = (frames or REF_FRAMES) / REF_FRAMES
        if code == "data":
            scale = 1.0
        m = self.hist.get((code, itype or ""))
        if m is None:
            base = self.hist_any.get(code, catalog.step_info(code)["minutes"])
            m = base * catalog.TYPE_FACTOR.get(itype or "g6.2xlarge", 1.15)
        return max(0.05, m * scale)

    def unit(self, kind: str, itype: str | None, frames: int | None = None) -> float:
        if kind == "camera":
            steps = catalog.CAMERA_STEPS
        elif kind == "fusion":
            steps = catalog.FUSION_STEPS
        else:
            return self.step("data", itype) + self.overhead.get("data", 1.0)
        total = sum(self.step(s, itype, frames) * (1 + self.loops.get(s, catalog.LOOPED.get(s, 0.0) if kind == "fusion" else 0.0))
                    for s in steps)
        return total + self.overhead.get(kind, 1.0)

    def remaining(self, kind: str, itype: str | None, frames: int | None, done_steps: list[str],
                  current: str | None, current_elapsed_min: float) -> float:
        steps = catalog.CAMERA_STEPS if kind == "camera" else catalog.FUSION_STEPS if kind == "fusion" else ["data"]
        left = 0.0
        seen_current = current is None
        for s in steps:
            if s == current:
                seen_current = True
                left += max(0.2, self.step(s, itype, frames) - current_elapsed_min)
                continue
            if s in done_steps:
                continue
            if seen_current or current is None:
                left += self.step(s, itype, frames)
        return left + self.overhead.get(kind, 1.0) * 0.3


def build(s: Session) -> TimeModel:
    tm = TimeModel()
    rows = (s.query(models.StepRun.step, models.StepRun.itype, models.StepRun.duration_s, models.StepRun.frames,
                    models.StepRun.seq)
            .filter(models.StepRun.state == "done", models.StepRun.duration_s.isnot(None)).limit(200000).all())
    by: dict = {}
    by_step: dict = {}
    seq2: dict = {}
    seq1: dict = {}
    for step, itype, dur, frames, seq in rows:
        per_ref = (dur / 60.0) * (REF_FRAMES / frames if frames and step != "data" else 1.0)
        by.setdefault((step, itype or ""), []).append(per_ref)
        f = catalog.TYPE_FACTOR.get(itype or "", 1.15)
        by_step.setdefault(step, []).append(per_ref / f)
        if seq == 1:
            seq1[step] = seq1.get(step, 0) + 1
        elif seq == 2:
            seq2[step] = seq2.get(step, 0) + 1
    tm.hist = {k: statistics.median(v) for k, v in by.items() if len(v) >= 3}
    tm.hist_any = {k: statistics.median(v) for k, v in by_step.items() if len(v) >= 3}
    tm.loops = {k: seq2.get(k, 0) / v for k, v in seq1.items() if v >= 3 and seq2.get(k)}
    return tm
