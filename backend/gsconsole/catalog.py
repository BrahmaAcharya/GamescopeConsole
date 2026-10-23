"""Every step in words. The codes (9c, 9h ...) appear only in a step's details panel.

`minutes` = the default expected time on g6.2xlarge for a 5-minute window, measured from the 90 c19 unit logs
(29 Sep 2026, median per step). The time model replaces them with the database's own history as runs accumulate.
"""
from __future__ import annotations

STEPS = [
    # code, side, name, what it does, default minutes (g6.2xlarge, 8,730-frame window)
    ("8b", "camera", "Measure camera wobble", "Tracks the fence and stands to undo mast sway frame by frame", 2.7),
    ("9c", "camera", "Find players and the ball", "Detects and tracks every person and the ball; saves player crops", 19.2),
    ("9b", "camera", "Read shirt numbers", "Picks the legible crops and reads the numbers", 6.5),
    ("9b2", "camera", "Check which way players face", "Pose check, so only square-on reads can name a player", 2.5),
    ("9a", "fusion", "Put every camera on the pitch", "Projects each camera's tracks through its map", 2.5),
    ("9a2", "fusion", "Check the camera maps agree", "Box-to-box check between cameras", 0.8),
    ("7a2", "fusion", "Fine-tune the camera clocks", "Measures frame offsets from player motion", 3.4),
    ("7c", "fusion", "Locate the cameras in 3D", "Camera positions from standing players", 0.5),
    ("9c2", "fusion", "Spot the referee", "Dark-kit officials kept out of the teams", 0.1),
    # singlecam-4: only in a run whose game has a team sheet (no sheet = the step does not exist and is skipped)
    ("9b3", "fusion", "Apply the team sheet", "A number read off a team's sheet becomes the sheet's number (21 read for a 2)", 0.1),
    ("9d", "fusion", "Fuse the cameras into one pitch", "One track per player and one ball, with numbers and teams", 3.5),
    ("9d2", "fusion", "Correct ground drift", "A small per-window correction of each camera's map", 0.8),
    ("9e", "fusion", "Audit teams by shirt colour", "Fixes boxes whose colour contradicts their team", 2.4),
    ("9f", "fusion", "Smooth player paths", "A steady position and speed channel", 0.4),
    ("10", "fusion", "Possession and passes", "Who has the ball, passes, turnovers", 0.1),
    ("9g", "fusion", "Hand each zone to its best camera", "The custody world: one owner camera per zone", 1.8),
    ("9h", "fusion", "Name every player", "The era chain: names from square-on reads, carried by continuity", 2.2),
    ("data", "data", "Build the half's dataset", "Collect the windows, join them into one half, possession, package the zip", 2.5),
]

BY_CODE = {s[0]: {"code": s[0], "side": s[1], "name": s[2], "what": s[3], "minutes": s[4], "order": i}
           for i, s in enumerate(STEPS)}

CAMERA_STEPS = [s[0] for s in STEPS if s[1] == "camera"]
FUSION_STEPS = [s[0] for s in STEPS if s[1] == "fusion"]

# Steps the fleet runs a second time today (the 9a -> 9a2 -> 7a2 and 9d -> 9d2 loops: ~11 of ~36 fusion minutes)
LOOPED = {"9a": 0.78, "9a2": 0.78, "7a2": 0.78, "9d": 1.0, "9d2": 1.0}   # share of c19 units that re-ran them

# Restoring inputs + saving a checkpoint after each step (median per unit, c19)
OVERHEAD_MIN = {"camera": 0.8, "fusion": 6.4, "data": 1.0}

# Box-type speed relative to g6.2xlarge (c19 medians, step sums)
TYPE_FACTOR = {"g6.2xlarge": 1.0, "g5.2xlarge": 0.98, "g6.xlarge": 1.12, "g5.xlarge": 1.28}

INGEST_STAGES = [
    ("census", "Read the file indexes", "Frames, fps and keyframes of every chapter, from the file index alone"),
    ("copy", "Copy footage", "Chapters that overlap play, from the source to S3"),
    ("cut", "Cut the halves and windows", "Lossless cuts on one clock, each proved frame-exact"),
    ("push", "Store the cuts", "Windows, halves and the plan to the hub"),
    ("queue", "Queue the work", "Every camera unit on the queue -- the fleet runs from here"),
    ("videos", "Make the 720p videos", "One video per camera per half, proved frame-exact"),
]

PREP_STAGES = [            # the calibration prep box (CV calib_prep; its log lines "prep: ...")
    ("fetch", "Fetch the clip and your outlines", "Every camera's calibration clip + the outlines you uploaded"),
    ("kits", "Kit colours", "Measured only when you uploaded none"),
    ("sway", "Anti-wobble", "Each camera's sway, and its reference frame (the clip's first frame)"),
    ("boxes", "Find every player and the ball", "Every camera, two at once"),
    ("pack", "Pack the results", "Sway, boxes, tracks and ball -- the crops stay on the box"),
]

DELIVER_STAGES = [
    ("plan", "Plan the videos", "Every half, every camera, its pieces"),
    ("proxies", "Make the 720p videos", "Encode and prove each video"),
    ("data", "Build the datasets", "Collect, join, possession, zip"),
    ("upload", "Upload to the app", "Videos, registration, then the dataset"),
]


def step_info(code: str) -> dict:
    return BY_CODE.get(code, {"code": code, "side": "?", "name": code, "what": "", "minutes": 1.0, "order": 99})


def public() -> dict:
    return {"steps": list(BY_CODE.values()), "ingest": [dict(zip(("code", "name", "what"), x)) for x in INGEST_STAGES],
            "prep": [dict(zip(("code", "name", "what"), x)) for x in PREP_STAGES],
            "deliver": [dict(zip(("code", "name", "what"), x)) for x in DELIVER_STAGES],
            "overhead": OVERHEAD_MIN, "type_factor": TYPE_FACTOR}
