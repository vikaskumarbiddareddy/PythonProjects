"""26-week marathon plan generator.

Workouts are stored as structured steps that reference pace zones (E/M/T/I/R,
plus H = half-marathon goal pace), not absolute paces, so every future workout
speeds up automatically when the runner's fitness (VDOT) or race goal changes.

Week layout (4 run days, long run Saturday):
    Mon rest | Tue quality | Wed rest | Thu easy/steady | Fri rest | Sat long | Sun recovery
"""

from dataclasses import dataclass, field
from datetime import date, timedelta

PEGASUS = "Pegasus 42"
MAGIC_SPEED = "Magic Speed 5"

# (weekly km, long run km) per week, 1-indexed. Every 4th week is a cutback.
WEEKS = [
    # Base 1-8
    (30, 12), (32, 13), (35, 14), (28, 11), (36, 15), (38, 16), (40, 17), (32, 13),
    # Build 9-16
    (42, 18), (44, 19), (46, 21), (36, 16), (47, 22), (49, 21.1), (50, 24), (40, 18),
    # Marathon-specific 17-23
    (54, 25), (57, 27), (60, 29), (46, 20), (62, 32), (60, 28), (52, 24),
    # Taper 24-26
    (44, 22), (34, 16), (20, 0),
]
PLAN_WEEKS = len(WEEKS)

# Optional half-marathon race on the Sunday of week 6, prepared in weeks 3-6
# with a recovery week 7. Planned km per week for that block:
HALF_WEEKS = range(3, 8)
HALF_RACE_WEEK = 6
HALF_BLOCK_KM = {3: 36, 4: 38, 5: 32, 6: 37, 7: 25}

# Optional second half-marathon race on the Sunday of week 14 (replacing the solo
# half-marathon test), sharpened in weeks 11-14 and recovered from in week 15.
# Only the listed days change; the marathon build around them stays as it was.
HALF2_RACE_WEEK = 14

# Eased weeks (e.g. coming back from a niggle): Tuesday becomes an easy 5 km, Thursday an
# easy run without strides, and the long run stays but may be cut short.
EASED_NOTE = "Eased week (calf): easy effort, no strides or speed work, wear the Pegasus."

# Coming back after a break: a first easy run on the Sunday before comeback_week, then two
# lighter weeks and a slightly trimmed third, after which the plan continues as written.
COMEBACK_NOTE = "Back after a break: easy effort, stop if the calf complains."


def _comeback(rel: int, week: int, tue_km: float, thu_km: float, long_km: float, half_race_2: bool) -> dict:
    """Day specs replacing the plan `rel` weeks after the comeback starts (-1 = the Sunday before)."""
    if rel == -1:
        return {6: (6, "recovery", "Easy 5 km (first run back)", [run(5)],
                    f"{COMEBACK_NOTE} Finish feeling you could do more.", None)}
    if rel == 0:
        long = round(long_km * 0.75)
        return {1: (1, "easy", "Easy 6 km + strides", [run(5.5), strides(4)],
                    f"{COMEBACK_NOTE} Skip the strides if the calf feels them.", None),
                3: (3, "easy", f"Easy {round(thu_km * 0.8):g} km", [run(round(thu_km * 0.8))], COMEBACK_NOTE, None),
                5: (5, "long", f"Long run {long:g} km", [run(long)], COMEBACK_NOTE, None)}
    if rel == 1:
        long = round(long_km * 0.9)
        return {1: (1, "quality", "Cruise intervals 3 x 1.5 km",
                    quality_session([repeat(3, run(1.5, "T"), jog(120))], 9),
                    "First workout back: controlled, not all-out.", None),
                5: (5, "long", f"Long run {long:g} km", [run(long)], "", None)}
    if rel == 2:
        long = long_km - 2
        finish = 4 if half_race_2 and week == 11 else 0
        return {1: (1, "quality", "Intervals 5 x 1 km", quality_session([repeat(5, run(1, "I"), jog(120))], tue_km),
                    "", None),
                5: (5, "long", f"Long run {long:g} km" + (f", last {finish} km @ half pace" if finish else ""),
                    [run(long - finish), run(finish, "H")] if finish else [run(long)],
                    "Finish at your half-marathon goal pace: controlled, not racing." if finish else "", None)}
    return {}


def phase_for(week: int, half: bool = False) -> str:
    if half and week in HALF_WEEKS:
        return "Recovery" if week > HALF_RACE_WEEK else "Half-marathon prep"
    if week <= 8:
        return "Base"
    if week <= 16:
        return "Build"
    if week <= 23:
        return "Marathon-specific"
    return "Taper"


# --- step helpers -----------------------------------------------------------

def wu(km=2.0):
    return {"type": "warmup", "km": km, "zone": "E"}


def cd(km=1.5):
    return {"type": "cooldown", "km": km, "zone": "E"}


def run(km=None, zone="E", sec=None):
    return {"type": "run", "km": km, "sec": sec, "zone": zone}


def jog(sec):
    return {"type": "recovery", "sec": sec, "zone": None}


def repeat(n, *steps):
    return {"type": "repeat", "reps": n, "steps": list(steps)}


RECOVERY_KM_PER_MIN = 0.13  # rough jog distance used for planned-km estimates


def steps_km(steps) -> float:
    total = 0.0
    for s in steps:
        if s["type"] == "repeat":
            total += s["reps"] * steps_km(s["steps"])
        elif s.get("km"):
            total += s["km"]
        elif s.get("sec"):
            total += s["sec"] / 60 * RECOVERY_KM_PER_MIN
    return total


def quality_session(main, total_km, wu_km=2.0):
    """Warm-up + main set + cool-down that fills the session out to total_km."""
    main_km = steps_km(main)
    cd_km = max(1.5, round(total_km - wu_km - main_km, 1))
    return [wu(wu_km), *main, cd(cd_km)]


def strides(n=6):
    return repeat(n, run(sec=20, zone="R"), jog(60))


# --- workout model ----------------------------------------------------------

@dataclass
class Workout:
    date: date
    week: int
    phase: str
    kind: str  # rest | easy | recovery | long | quality | test | race
    title: str
    steps: list = field(default_factory=list)
    shoe: str | None = None
    notes: str = ""
    test_distance_km: float | None = None  # set for time trials -> updates fitness

    @property
    def planned_km(self) -> float:
        return round(steps_km(self.steps), 1)


def _tuesday(week: int, km: float) -> tuple[str, str, list, float | None]:
    """(title, kind, steps, test_distance) for the week's quality session."""
    q = lambda title, main, wu_km=2.0: (title, "quality", quality_session(main, km, wu_km), None)
    match week:
        case 1 | 8:
            return ("Easy + strides", "easy", [run(round(km - 1.5, 1)), strides(6)], None)
        case 2:
            return q("Fartlek 6 x 1 min", [repeat(6, run(sec=60, zone="I"), jog(120))])
        case 3:
            return q("Fartlek 8 x 1 min", [repeat(8, run(sec=60, zone="I"), jog(120))])
        case 4:
            return ("5K time trial", "test", quality_session([run(5, None)], km), 5.0)
        case 5:
            return q("Cruise intervals 3 x 1.5 km", [repeat(3, run(1.5, "T"), jog(120))])
        case 6:
            return q("Cruise intervals 4 x 1.5 km", [repeat(4, run(1.5, "T"), jog(120))])
        case 7:
            return q("Hill repeats 8 x 60 s", [repeat(8, run(sec=60, zone=None), jog(90))])
        case 9:
            return q("Intervals 5 x 1 km", [repeat(5, run(1, "I"), jog(120))])
        case 10:
            return q("Tempo 2 x 3 km", [repeat(2, run(3, "T"), jog(180))])
        case 11:
            return q("Intervals 6 x 1 km", [repeat(6, run(1, "I"), jog(120))])
        case 12 | 20:
            return ("10K time trial", "test", quality_session([run(10, None)], km), 10.0)
        case 13:
            return q("Tempo 6 km", [run(6, "T")])
        case 14:
            return ("Easy + strides (race week)", "easy", [run(round(km - 1.5, 1)), strides(4)], None)
        case 15:
            return q("Tempo 4 x 2 km", [repeat(4, run(2, "T"), jog(120))])
        case 16:
            return q("Intervals 6 x 800 m", [repeat(6, run(0.8, "I"), jog(120))])
        case 17 | 21:
            return q("Tempo 3 x 3 km", [repeat(3, run(3, "T"), jog(150))])
        case 18:
            return q("Tempo 2 x 4 km", [repeat(2, run(4, "T"), jog(180))])
        case 19:
            return q("Tempo 5 x 1.6 km", [repeat(5, run(1.6, "T"), jog(120))])
        case 22:
            return q("Marathon pace 10 km", [run(10, "M")])
        case 23:
            return q("Tempo 4 x 1.6 km", [repeat(4, run(1.6, "T"), jog(120))])
        case 24:
            return q("Tempo 3 x 2 km", [repeat(3, run(2, "T"), jog(120))])
        case 25:
            return q("Marathon pace 6 km", [run(6, "M")])
        case 26:
            return q("Sharpener 4 x 1 km @ MP", [repeat(4, run(1, "M"), jog(90))], 1.5)
    raise ValueError(week)


# Long runs with a marathon-pace finish: week -> km at M pace.
LONG_MP_KM = {15: 5, 17: 8, 19: 10, 22: 14, 23: 8, 24: 8}


def _long_run(week: int, km: float) -> tuple[str, str, list, float | None]:
    if week == 14:
        return ("Half marathon test race", "test", [wu(1.5), run(21.1, None), cd(1.0)], 21.0975)
    mp = LONG_MP_KM.get(week)
    if mp:
        return (f"Long run {km:g} km, last {mp} km @ MP", "long", [run(km - mp), run(mp, "M")], None)
    return (f"Long run {km:g} km", "long", [run(km)], None)


def _thursday(week: int, km: float) -> tuple[str, list]:
    if week >= 17 and week not in (20, 26):
        mp = 3 if week < 21 else 5
        return (f"Steady {km:g} km with {mp} km @ MP", [run(round(km - mp - 1, 1)), run(mp, "M"), run(1)])
    if week <= 8:
        return (f"Easy {km:g} km + strides", [run(round(km - 1, 1)), strides(4)])
    return (f"Easy {km:g} km", [run(km)])


def _half_block(week: int) -> list[tuple]:
    """Day specs (offset, kind, title, steps, notes, test_km) for runs in the half-marathon block."""
    match week:
        case 3:
            return [
                (1, "quality", "Cruise intervals 3 x 1.5 km",
                 quality_session([repeat(3, run(1.5, "T"), jog(120))], 9), "", None),
                (3, "easy", "Easy 7 km + strides", [run(6), strides(4)], "", None),
                (5, "long", "Long run 15 km, last 3 km @ half pace", [run(12), run(3, "H")],
                 "Finish at your half-marathon goal pace: controlled, not racing.", None),
                (6, "recovery", "Recovery 5 km", [run(5)], "Very easy. Slower than you think.", None),
            ]
        case 4:
            return [
                (1, "test", "5K time trial", quality_session([run(5, None)], 9),
                 "All-out effort. Your result updates your paces and picks your Dec 6 race goal.", 5.0),
                (3, "easy", "Easy 7 km", [run(7)], "", None),
                (5, "long", "Long run 18 km", [run(18)], "Your longest run before the race. Keep it easy.", None),
                (6, "recovery", "Recovery 4 km", [run(4)], "Very easy. Slower than you think.", None),
            ]
        case 5:
            return [
                (1, "quality", "Half pace 3 x 2 km",
                 quality_session([repeat(3, run(2, "H"), jog(120))], 10), "Lock in your race pace.", None),
                (3, "easy", "Easy 6 km", [run(6)], "", None),
                (5, "long", "Race rehearsal 12 km, 6 km @ half pace", [run(4), run(6, "H"), run(2)],
                 "Wear your Magic Speed 5 and race-day kit; practise your drinks and gels.", None),
                (6, "recovery", "Recovery 4 km", [run(4)], "Very easy. Slower than you think.", None),
            ]
        case 6:
            return [
                (1, "quality", "Sharpener 4 x 1 km @ half pace",
                 quality_session([repeat(4, run(1, "H"), jog(90))], 8), "Short and sharp. Race week.", None),
                (3, "easy", "Easy 5 km", [run(5)], "", None),
                (5, "easy", "Shakeout 3 km + strides", [run(2), strides(4)], "Loosen up. Lay out your kit.", None),
                (6, "race", "HALF MARATHON RACE", [run(21.1, "H")],
                 "First 5 km 5-10 s/km slower than goal, settle into goal pace, push from 16 km if you feel strong.",
                 21.0975),
            ]
        case 7:
            note = "Recovery week after the race: no workouts, keep it truly easy."
            return [
                (1, "easy", "Easy 5 km", [run(5)], note, None),
                (3, "easy", "Easy 6 km", [run(6)], note, None),
                (5, "long", "Easy long run 10 km", [run(10)], note, None),
                (6, "recovery", "Recovery 4 km", [run(4)], "Very easy. Slower than you think.", None),
            ]
    raise ValueError(week)


def _second_half(week: int) -> dict[int, tuple]:
    """Day specs (offset, kind, title, steps, notes, test_km) that replace the normal plan
    around the week-14 half-marathon race, keyed by day offset."""
    specs = {
        11: [(5, "long", "Long run 21 km, last 5 km @ half pace", [run(16), run(5, "H")],
              "Finish at your half-marathon goal pace: controlled, not racing.", None)],
        13: [(1, "quality", "Half pace 3 x 3 km", quality_session([repeat(3, run(3, "H"), jog(150))], 13),
              "Race pace, relaxed and even.", None),
             (5, "long", "Race rehearsal 20 km, last 6 km @ half pace", [run(14), run(6, "H")],
              "Wear your Magic Speed 5 and race kit; practise your drinks and gels.", None)],
        14: [(1, "quality", "Sharpener 4 x 1 km @ half pace",
              quality_session([repeat(4, run(1, "H"), jog(90))], 8), "Short and sharp. Race week.", None),
             (3, "easy", "Easy 6 km", [run(6)], "", None),
             (5, "easy", "Shakeout 3 km + strides", [run(2), strides(4)], "Loosen up. Lay out your kit.", None),
             (6, "race", "HALF MARATHON RACE",  [run(21.1, "H")],
              "First 5 km 5-10 s/km slower than goal, settle into goal pace, push from 16 km if you feel strong. "
              "Your result resets your marathon paces.", 21.0975)],
        15: [(1, "easy", "Easy 6 km + strides", [run(5), strides(4)],
              "Recovery after the race: keep it truly easy.", None),
             (5, "long", "Long run 20 km", [run(20)], "Easy all the way: the marathon build resumes next week.", None)],
    }
    return {spec[0]: spec for spec in specs.get(week, [])}


# --- extended season: Feb 21 half marathon, then a late-June marathon --------
# After the Jan 31 race was cancelled, the plan runs 35 weeks: weeks 1-11 as before
# (including the comeback), then weeks 12-35 below, built around a half marathon on
# Sunday Feb 21 (week 17) and the marathon on Sunday June 27 (week 35).
EXTENDED_WEEKS = 35
SPRING_FROM_WEEK = 12
TEST_NOTE = "All-out effort. Your result updates your training paces."
# From the week after the Feb 21 race, a fifth weekly run: an easy Wednesday (km per week).
# Race week (35) and the recovery week (18) stay at four days.
WEDNESDAY_KM = {19: 6, 20: 6, 21: 6, 22: 5, 23: 7, 24: 7, 25: 7, 26: 6, 27: 7, 28: 8, 29: 8, 30: 6,
                31: 8, 32: 8, 33: 7, 34: 5}
HALF_KM = 21.0975


def _spring_week(week: int) -> tuple[str, dict[int, tuple]]:
    """(phase, {offset: (kind, title, steps, notes, test_km)}) for weeks 12-35. Days not
    listed are rest days. From week 19 an easy Wednesday run is added (WEDNESDAY_KM)."""
    def q(title, main, km, notes=""):
        return ("quality", title, quality_session(main, km), notes, None)

    def easy(km, extra=""):
        return ("easy", f"Easy {km:g} km{extra}", [run(km), strides(4)] if extra else [run(km)], "", None)

    def steady(km, mp):
        return ("easy", f"Steady {km:g} km with {mp:g} km @ MP", [run(km - mp - 1), run(mp, "M"), run(1)], "", None)

    def long(km, finish=0, zone="M", notes=""):
        tag = {"M": "MP", "H": "half pace"}[zone]
        title = f"Long run {km:g} km" + (f", last {finish:g} km @ {tag}" if finish else "")
        return ("long", title, [run(km - finish), run(finish, zone)] if finish else [run(km)], notes, None)

    def ten_k():
        return ("test", "10K time trial", quality_session([run(10, None)], 13.5), TEST_NOTE, 10.0)

    rec = lambda km: ("recovery", f"Recovery {km:g} km", [run(km)], "Very easy. Slower than you think.", None)
    reps = lambda n, km, zone, jog_s=120: [repeat(n, run(km, zone), jog(jog_s))]
    weeks = {
        # Half-marathon build (goal pace = zone H)
        12: ("Half-marathon build", {1: ten_k(), 3: easy(8), 5: long(16), 6: rec(5)}),
        13: ("Half-marathon build", {1: q("Tempo 2 x 3 km", reps(2, 3, "T", 180), 11), 3: easy(8, " + strides"),
                                     5: long(19, 4, "H"), 6: rec(6)}),
        14: ("Half-marathon build", {1: q("Intervals 6 x 1 km", reps(6, 1, "I"), 11), 3: easy(9),
                                     5: long(20), 6: rec(6)}),
        15: ("Half-marathon build", {1: q("Half pace 3 x 3 km", reps(3, 3, "H", 150), 13, "Race pace, relaxed and even."),
                                     3: easy(8),
                                     5: long(18, 8, "H", "Race rehearsal: Magic Speed 5, race kit, drinks and gels."),
                                     6: rec(6)}),
        16: ("Half-marathon build", {1: q("Tempo 3 x 2 km", reps(3, 2, "T"), 10), 3: easy(7),
                                     5: long(14, 3, "H"), 6: rec(5)}),
        17: ("Half-marathon race week", {
            1: q("Sharpener 4 x 1 km @ half pace", reps(4, 1, "H", 90), 8, "Short and sharp. Race week."),
            3: easy(6),
            5: ("easy", "Shakeout 3 km + strides", [run(2), strides(4)], "Loosen up. Lay out your kit.", None),
            6: ("race", "HALF MARATHON RACE", [run(21.1, "H")],
                "First 5 km 5-10 s/km slower than goal, settle into goal pace, push from 16 km if you feel strong. "
                "Your result resets your marathon paces.", HALF_KM)}),
        18: ("Recovery", {1: ("easy", "Easy 5 km", [run(5)], "Recovery week after the race.", None), 3: easy(7),
                          5: long(12), 6: rec(5)}),
        # Marathon base and build (marathon pace = zone M, from your fitness)
        19: ("Marathon base", {1: easy(8, " + strides"), 3: easy(9), 5: long(18), 6: rec(6)}),
        20: ("Marathon base", {1: q("Tempo 2 x 3 km", reps(2, 3, "T", 180), 11), 3: easy(9), 5: long(20), 6: rec(7)}),
        21: ("Marathon base", {1: q("Intervals 5 x 1 km", reps(5, 1, "I"), 10), 3: steady(10, 3),
                               5: long(22), 6: rec(7)}),
        22: ("Marathon base", {1: ten_k(), 3: easy(7), 5: long(16), 6: rec(5)}),
        23: ("Marathon build", {1: q("Tempo 6 km", [run(6, "T")], 10), 3: easy(10), 5: long(24), 6: rec(7)}),
        24: ("Marathon build", {1: q("Intervals 6 x 1 km", reps(6, 1, "I"), 11), 3: steady(10, 4),
                                5: long(26, 6), 6: rec(7)}),
        25: ("Marathon build", {1: q("Tempo 3 x 3 km", reps(3, 3, "T", 150), 13), 3: easy(10),
                                5: long(28), 6: rec(8)}),
        26: ("Marathon build", {1: q("Intervals 5 x 1 km", reps(5, 1, "I"), 10), 3: easy(8),
                                5: ("test", "Half marathon time trial", [wu(1.5), run(21.1, None), cd(1.0)],
                                    "Race it! Your result updates your training paces.", HALF_KM),
                                6: rec(4)}),
        # Marathon-specific
        27: ("Marathon-specific", {1: easy(8, " + strides"), 3: steady(10, 4), 5: long(26, 8), 6: rec(7)}),
        28: ("Marathon-specific", {1: q("Tempo 2 x 4 km", reps(2, 4, "T", 180), 13), 3: easy(11),
                                   5: long(29), 6: rec(8)}),
        29: ("Marathon-specific", {1: q("Tempo 5 x 1.6 km", reps(5, 1.6, "T"), 13), 3: steady(11, 5),
                                   5: long(30, 10), 6: rec(8)}),
        30: ("Marathon-specific", {1: ten_k(), 3: easy(8), 5: long(20), 6: rec(5)}),
        31: ("Marathon-specific", {1: q("Tempo 3 x 3 km", reps(3, 3, "T", 150), 13), 3: steady(11, 5),
                                   5: long(32), 6: rec(8)}),
        32: ("Marathon-specific", {1: q("Marathon pace 12 km", [run(12, "M")], 16), 3: easy(10),
                                   5: long(28, 14), 6: rec(8)}),
        # Taper
        33: ("Taper", {1: q("Tempo 4 x 1.6 km", reps(4, 1.6, "T"), 12), 3: easy(9), 5: long(24, 8), 6: rec(6)}),
        34: ("Taper", {1: q("Tempo 3 x 2 km", reps(3, 2, "T"), 10), 3: steady(9, 6), 5: long(16), 6: rec(5)}),
        35: ("Taper", {
            1: q("Sharpener 4 x 1 km @ MP", reps(4, 1, "M", 90), 8),
            3: easy(6),
            5: ("easy", "Shakeout 3 km + strides", [run(2), strides(4)], "Loosen up. Lay out your kit.", None),
            6: ("race", "MARATHON RACE DAY", [run(42.2, "M")],
                "Start 5-10 s/km slower than goal pace for the first 5 km.", 42.195)}),
    }
    phase, days = weeks[week]
    if week in WEDNESDAY_KM:
        km = WEDNESDAY_KM[week]
        days = {**days, 2: ("easy", f"Easy {km:g} km", [run(km)], "Fifth run of the week: easy and conversational.",
                            None)}
    return phase, days


def _spring_weeks(start: date) -> list[Workout]:
    out = []
    for week in range(SPRING_FROM_WEEK, EXTENDED_WEEKS + 1):
        phase, days = _spring_week(week)
        monday = start + timedelta(weeks=week - 1)
        for offset in range(7):
            kind, title, steps, notes, test_km = days.get(offset, (
                "rest", "Rest day", [], "Rest before the long run." if offset == 4 else
                ("Mobility or an easy walk is fine." if offset == 0 else ""), None))
            shoe = _shoe_for(kind, steps) if kind != "rest" else None
            out.append(Workout(monday + timedelta(days=offset), week, phase, kind, title, list(steps), shoe,
                               notes, test_km))
    return out


def _shoe_for(kind: str, steps) -> str:
    fast = {"T", "I", "R", "M", "H"}

    def fast_km(ss):
        return sum(
            (s["reps"] * fast_km(s["steps"])) if s["type"] == "repeat"
            else (s.get("km") or 0) if s.get("zone") in fast else 0
            for s in ss
        )

    if kind in ("test", "race"):
        return MAGIC_SPEED
    # Plated shoe for proper workouts and MP rehearsals; daily trainer for the rest.
    return MAGIC_SPEED if fast_km(steps) >= 4 else PEGASUS


def generate_plan(start: date, race_day: date, first_run: date | None = None,
                  half_race: date | None = None, half_race_2: date | None = None,
                  eased_weeks: tuple[int, ...] = (), comeback_week: int | None = None) -> list[Workout]:
    """start must be a Monday; race_day is the Sunday of week 26, or of week 35 for the
    extended season (weeks 12-35 from _spring_week, with the Feb 21 half marathon).

    Runs scheduled before first_run become rest days (an easier entry into week 1).
    half_race, if given, must be the Sunday of week 6 and replaces weeks 3-7 with
    the half-marathon block. half_race_2, if given, must be the Sunday of week 14 and
    adjusts weeks 11-15 around that race. eased_weeks are turned into easy weeks
    (see EASED_NOTE); races and time trials in them are left alone. comeback_week starts
    a return-to-training ramp after a break (see _comeback).
    """
    if start.weekday() != 0:
        raise ValueError("Plan must start on a Monday")
    extended = race_day == start + timedelta(weeks=EXTENDED_WEEKS - 1, days=6)
    if not extended and race_day != start + timedelta(weeks=PLAN_WEEKS - 1, days=6):
        raise ValueError("Race day must be the Sunday of the final plan week")
    if extended and half_race_2:
        raise ValueError("The extended plan has its own Feb 21 half marathon")
    if half_race and half_race != start + timedelta(weeks=HALF_RACE_WEEK - 1, days=6):
        raise ValueError(f"Half-marathon race must be the Sunday of week {HALF_RACE_WEEK}")
    if half_race_2 and half_race_2 != start + timedelta(weeks=HALF2_RACE_WEEK - 1, days=6):
        raise ValueError(f"Second half-marathon race must be the Sunday of week {HALF2_RACE_WEEK}")

    workouts: list[Workout] = []
    for i, (week_km, long_km) in enumerate(WEEKS):
        week = i + 1
        if extended and week >= SPRING_FROM_WEEK:
            break
        monday = start + timedelta(weeks=i)
        phase = phase_for(week, half=bool(half_race))
        overrides = _second_half(week) if half_race_2 else {}
        if half_race_2 and week == HALF2_RACE_WEEK:
            phase = "Half-marathon race week"
        elif half_race_2 and week == HALF2_RACE_WEEK + 1:
            phase = "Recovery"
        day = lambda offset: monday + timedelta(days=offset)

        rest_km = week_km - long_km
        tue_km, thu_km, sun_km = (round(rest_km * f) for f in (0.40, 0.35, 0.25))
        if week == 26:
            tue_km, thu_km, sun_km = 8, 6, 0
        eased = {}
        if week in eased_weeks:
            phase = "Eased week"
            eased = {1: (1, "easy", "Easy 5 km (no strides)", [run(5)], f"{EASED_NOTE} Stop if it hurts.", None),
                     3: (3, "easy", f"Easy {thu_km:g} km (no strides)", [run(thu_km)], EASED_NOTE, None)}
        comeback = {}
        if comeback_week:
            comeback = _comeback(week - comeback_week, week, tue_km, thu_km, long_km, bool(half_race_2))
            if comeback_week <= week <= comeback_week + 1:
                phase = "Comeback"

        def add(offset, kind, title, steps=(), notes="", test_km=None):
            if offset in overrides:
                offset, kind, title, steps, notes, test_km = overrides[offset]
            if offset in eased and kind not in ("rest", "test", "race"):
                offset, kind, title, steps, notes, test_km = eased[offset]
            elif eased and kind == "long":  # keep the long run, with permission to cut it short
                notes = f"{EASED_NOTE} Cut it to 10 km if Tuesday or Thursday didn't feel right."
            if offset in comeback and kind not in ("rest", "test", "race"):
                offset, kind, title, steps, notes, test_km = comeback[offset]
            if first_run and day(offset) < first_run and kind != "rest":
                kind, title, steps, notes, test_km = "rest", "Rest day", (), f"Training starts {first_run:%A}.", None
            steps = list(steps)
            shoe = _shoe_for(kind, steps) if kind != "rest" else None
            workouts.append(Workout(day(offset), week, phase, kind, title, steps, shoe, notes, test_km))

        add(0, "rest", "Rest day", notes="Mobility or an easy walk is fine.")

        if half_race and week in HALF_WEEKS:
            runs = {spec[0]: spec for spec in _half_block(week)}
            for offset in range(1, 7):
                if offset in runs:
                    add(*runs[offset])
                else:
                    add(offset, "rest", "Rest day", notes="Rest before the long run." if offset == 4 else "")
            continue

        title, kind, steps, test_km = _tuesday(week, tue_km)
        # Time trials run long; take the excess off Sunday to protect the cutback week.
        excess = steps_km(steps) - tue_km
        if kind == "test" and excess > 0 and sun_km:
            sun_km = max(3, round(sun_km - excess))
        notes = "All-out effort. Your result updates your training paces." if kind == "test" else ""
        add(1, kind, title, steps, notes, test_km)

        add(2, "rest", "Rest day")

        title, steps = _thursday(week, thu_km)
        add(3, "easy", title, steps)

        add(4, "rest", "Rest day", notes="Rest before the long run.")

        if week == 26:
            add(5, "easy", "Shakeout 3 km + strides", [run(2), strides(4)])
            add(6, "race", "MARATHON RACE DAY", [run(42.2, "M")],
                notes="Start 5-10 s/km slower than goal pace for the first 5 km.", test_km=42.195)
            continue

        title, kind, steps, test_km = _long_run(week, long_km)
        notes = "Race it! Your result updates your training paces." if kind == "test" else ""
        add(5, kind, title, steps, notes, test_km)

        add(6, "recovery", f"Recovery {sun_km:g} km", [run(sun_km)],
            notes="Very easy. Slower than you think.")
    if extended:
        workouts += _spring_weeks(start)
    return workouts
