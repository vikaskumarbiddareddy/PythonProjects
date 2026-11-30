"""Push planned workouts to Garmin Connect (and on to the watch) via the unofficial
`garminconnect` library.

Credentials come from GARMIN_EMAIL / GARMIN_PASSWORD; login tokens are cached in
GARMIN_TOKENS (default: data/garmin_tokens) so the password is only used once.
"""

import os
from pathlib import Path

from garminconnect import Garmin
from garminconnect.workout import ExecutableStep, RepeatGroup, RunningWorkout, WorkoutSegment

from . import paces
from .plan import steps_km

TOKEN_DIR = os.environ.get("GARMIN_TOKENS", str(Path(__file__).resolve().parent.parent / "data" / "garmin_tokens"))

STEP_TYPES = {"warmup": 1, "cooldown": 2, "run": 3, "recovery": 4, "repeat": 6}
STEP_KEYS = {"warmup": "warmup", "cooldown": "cooldown", "run": "interval", "recovery": "recovery", "repeat": "repeat"}
NO_TARGET = {"workoutTargetTypeId": 1, "workoutTargetTypeKey": "no.target", "displayOrder": 1}
PACE_TARGET = {"workoutTargetTypeId": 6, "workoutTargetTypeKey": "pace.zone", "displayOrder": 6}
DISTANCE = {"conditionTypeId": 3, "conditionTypeKey": "distance", "displayOrder": 3, "displayable": True}
TIME = {"conditionTypeId": 2, "conditionTypeKey": "time", "displayOrder": 2, "displayable": True}
ITERATIONS = {"conditionTypeId": 7, "conditionTypeKey": "iterations", "displayOrder": 7, "displayable": False}
# Warm-up, cool-down and strides are effort-based; no pace alerts on those.
TARGETED_ZONES = {"E", "M", "H", "T", "I"}


class GarminError(RuntimeError):
    pass


def configured() -> bool:
    return bool(os.environ.get("GARMIN_EMAIL") and os.environ.get("GARMIN_PASSWORD")) or Path(TOKEN_DIR).exists()


def login() -> Garmin:
    if not configured():
        raise GarminError("Garmin is not set up: set GARMIN_EMAIL and GARMIN_PASSWORD on the server.")
    # Not return_on_mfa: that mode skips saving tokens, forcing a password login on every push.
    api = Garmin(os.environ.get("GARMIN_EMAIL"), os.environ.get("GARMIN_PASSWORD"), prompt_mfa=_no_mfa)
    api.login(TOKEN_DIR)
    return api


def _no_mfa() -> str:
    raise GarminError("Garmin asked for a 2-step verification code; run `python -m app.garmin_login` once.")


def _step(s: dict, order: int, zones: dict) -> tuple[ExecutableStep | RepeatGroup, int]:
    """Convert one plan step; returns the Garmin step and the next free stepOrder."""
    kind = s["type"]
    step_type = {"stepTypeId": STEP_TYPES[kind], "stepTypeKey": STEP_KEYS[kind], "displayOrder": STEP_TYPES[kind]}
    if kind == "repeat":
        children, child_order = [], order + 1
        for child in s["steps"]:
            built, child_order = _step(child, child_order, zones)
            children.append(built)
        group = RepeatGroup(
            stepOrder=order, stepType=step_type, numberOfIterations=s["reps"], workoutSteps=children,
            endCondition=ITERATIONS, endConditionValue=float(s["reps"]), skipLastRestStep=True,
        )
        return group, child_order

    if s.get("km"):
        end, value = DISTANCE, s["km"] * 1000
    else:
        end, value = TIME, s["sec"]

    target, lo, hi = NO_TARGET, None, None
    zone = s.get("zone")
    if kind == "run" and zone in TARGETED_ZONES:
        fast, slow = zones[zone]
        target, lo, hi = PACE_TARGET, 1000 / slow, 1000 / fast  # m/s; slower pace is the lower limit

    return ExecutableStep(
        stepOrder=order, stepType=step_type, endCondition=end, endConditionValue=value,
        targetType=target, targetValueOne=lo, targetValueTwo=hi,
        description=paces.ZONE_NAMES.get(zone) if zone else None,
    ), order + 1


def sessions(w: dict) -> list[tuple[str, list]]:
    """Split a day's steps into its sessions. A combined day (two workouts added to one day)
    marks each session's start with a {"type": "session"} step; a normal day is one session."""
    out, title, current = [], w["title"], []
    for s in w["steps"]:
        if s["type"] == "session":
            if current:
                out.append((title, current))
            title, current = s["title"], []
        else:
            current.append(s)
    if current:
        out.append((title, current))
    return out


def delete_all(api: Garmin, ids: str | None) -> None:
    """Remove the watch workouts behind a stored id ("123" or "123,456" for a two-session day)."""
    for workout_id in (ids or "").split(","):
        if workout_id:
            try:
                api.delete_workout(workout_id)
            except Exception:
                pass  # already deleted in Garmin Connect


def build_workout(w: dict, zones: dict, title: str | None = None, steps: list | None = None) -> RunningWorkout:
    """zones: seconds-per-km ranges from paces.zone_paces (including the race goal).
    title/steps build one session of a multi-session day; by default the whole day."""
    if steps is None:
        steps = [s for s in w["steps"] if s["type"] != "session"]
    garmin_steps, order = [], 1
    for s in steps:
        built, order = _step(s, order, zones)
        garmin_steps.append(built)
    return RunningWorkout(
        workoutName=f"W{w['week']} {title or w['title']}"[:80],
        description=f"Shoe: {w['shoe']}. {w['notes']}".strip(),
        estimatedDurationInSecs=int(steps_km(steps) * zones["E"][1]),
        workoutSegments=[WorkoutSegment(segmentOrder=1, sportType={"sportTypeId": 1, "sportTypeKey": "running"},
                                        workoutSteps=garmin_steps)],
    )


def push(api: Garmin, w: dict, zones: dict) -> str:
    """Upload + schedule a day's workout, replacing any copy pushed earlier.

    A two-session day becomes two separate watch workouts on the same date (e.g. morning
    and evening). Returns the Garmin workout id(s), comma-separated.
    """
    delete_all(api, w.get("garmin_workout_id"))
    parts, ids = sessions(w), []
    for i, (title, steps) in enumerate(parts, start=1):
        name = title if len(parts) == 1 else f"Session {i} of {len(parts)}: {title}"
        created = api.upload_running_workout(build_workout(w, zones, name, steps))
        workout_id = str(created["workoutId"])
        api.schedule_workout(workout_id, w["date"])
        ids.append(workout_id)
    return ",".join(ids)


# --- Garmin -> app: completed runs ------------------------------------------

PARTIAL_BELOW = 0.8  # a run under 80% of the planned distance counts as partial


def fetch_runs(api: Garmin, start: str, end: str) -> dict[str, dict]:
    """Running activities between two dates, merged per local calendar day."""
    days: dict[str, dict] = {}
    for a in api.get_activities_by_date(start, end):
        if "running" not in (a.get("activityType") or {}).get("typeKey", ""):
            continue
        day = a["startTimeLocal"][:10]
        d = days.setdefault(day, {"km": 0.0, "time_s": 0, "ids": [], "hr_weighted": 0.0})
        secs = a.get("duration") or 0
        d["km"] += (a.get("distance") or 0) / 1000
        d["time_s"] += secs
        d["ids"].append(str(a["activityId"]))
        d["hr_weighted"] += (a.get("averageHR") or 0) * secs
    for d in days.values():
        d["avg_hr"] = round(d.pop("hr_weighted") / d["time_s"]) if d["time_s"] else None
        d["km"] = round(d["km"], 2)
    return days


def match_runs(workouts: list[dict], runs: dict[str, dict]) -> tuple[list[dict], list[str]]:
    """Decide which planned workouts the Garmin runs complete.

    Returns (updates, unplanned_days). Workouts the runner logged by hand are left alone;
    ones filled by an earlier sync are refreshed.
    """
    updates, unplanned = [], []
    by_date = {w["date"]: w for w in workouts}
    for day, run in sorted(runs.items()):
        w = by_date.get(day)
        if not w or w["kind"] == "rest":
            unplanned.append(day)
            continue
        if w["status"] in ("done", "partial") and not w.get("garmin_activity_id"):
            continue
        full = w["kind"] in ("test", "race") or run["km"] >= PARTIAL_BELOW * w["planned_km"]
        updates.append({
            "date": day, "status": "done" if full else "partial", "actual_km": run["km"],
            "actual_time_s": run["time_s"], "avg_hr": run["avg_hr"], "garmin_activity_id": ",".join(run["ids"]),
        })
    return updates, unplanned
