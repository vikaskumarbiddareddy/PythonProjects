"""Finished races and time trials as a history list, with personal records per distance.

Built from the fitness table (every logged race, test result and manually added race)
joined to the plan day it came from, for its title and heart rate.
"""

from . import paces

DISTANCES = [(5.0, "5K"), (10.0, "10K"), (paces.HALF_KM, "Half marathon"), (paces.MARATHON_KM, "Marathon")]


def distance_label(km: float) -> str:
    for d, label in DISTANCES:
        if abs(km - d) < 0.05:
            return label
    return f"{km:g} km"


def _clock(seconds: float) -> str:
    """1:04:37, or 27:00 under an hour."""
    text = paces.fmt_time(seconds)
    return text[2:] if text.startswith("0:") else text


def _name(title: str) -> str:
    """'HALF MARATHON RACE' -> 'Half marathon race'; other titles as they are."""
    return title[0] + title[1:].lower() if title.isupper() else title


def history(tests: list[dict], workouts_by_date: dict[str, dict]) -> dict:
    """{"results": newest first, "prs": best per distance}. A result is a PR when it beat
    every earlier result at that distance; the starting estimate never counts."""
    results, best = [], {}
    for t in sorted(tests, key=lambda t: (t["date"], t["id"])):
        w = workouts_by_date.get(t["source"].split(":", 1)[1]) if t["source"].startswith("workout:") else None
        if t["source"] == "initial":
            kind, name = "estimate", "Starting point (estimate)"
        elif w:
            kind, name = ("race" if w["kind"] == "race" else "test"), _name(w["title"])
        else:
            kind, name = "race", t.get("name") or "Race"
        label = distance_label(t["distance_km"])
        previous = best.get(label)
        is_pr = kind != "estimate" and (previous is None or t["time_s"] < previous["time_s"])
        entry = {
            "id": t["id"], "date": t["date"], "name": name, "kind": kind, "distance": label,
            "distance_km": t["distance_km"], "time": _clock(t["time_s"]),
            "pace": paces.fmt_pace(t["time_s"] / t["distance_km"]), "vdot": round(t["vdot"], 1),
            # Heart rate only for races: a time trial's average includes its warm-up and cool-down.
            "avg_hr": w["avg_hr"] if w and kind == "race" else None,
            "is_pr": is_pr,
            "faster_by_s": previous["time_s"] - t["time_s"] if previous and kind != "estimate" else None,
            "manual": t["source"] == "manual",
        }
        results.append(entry)
        if is_pr:
            best[label] = {**entry, "time_s": t["time_s"]}
    prs = [{k: v for k, v in best[label].items() if k != "time_s"} for _, label in DISTANCES if label in best]
    prs += [{k: v for k, v in e.items() if k != "time_s"} for label, e in best.items()
            if label not in {lbl for _, lbl in DISTANCES}]
    return {"results": results[::-1], "prs": prs}
