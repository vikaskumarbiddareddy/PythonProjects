import os
from collections import defaultdict
from datetime import date, timedelta

import pytest

from app import paces, progress
from app.plan import MAGIC_SPEED, PEGASUS, WEEKS, generate_plan

START, RACE = date(2026, 10, 26), date(2027, 4, 25)
JSON = {"content-type": "application/json"}  # the server requires it on every write


# --- paces ------------------------------------------------------------------

def test_vdot_matches_daniels_tables():
    # Daniels: VDOT 30 -> half 2:21:04, marathon 4:49:17
    assert abs(paces.predict_time_s(30, paces.HALF_KM) - paces.parse_time("2:21:04")) < 60
    assert abs(paces.predict_time_s(30, paces.MARATHON_KM) - paces.parse_time("4:49:17")) < 120


def test_current_fitness_and_goal():
    vdot = paces.vdot_from_race(paces.HALF_KM, paces.parse_time("2:30:00"))
    assert 27.5 < vdot < 28.5
    assert 44 < paces.vdot_for_goal(paces.MARATHON_KM, paces.parse_time("3:30:00")) < 45.5


def test_zones_are_ordered_fastest_last():
    z = paces.zone_paces(28)
    assert z["E"][1] > z["M"][0] > z["T"][0] > z["I"][0] > z["R"][0]
    for fast, slow in z.values():
        assert fast < slow


def test_parse_time():
    assert paces.parse_time("2:30:00") == 9000
    assert paces.parse_time("28:30") == 1710
    with pytest.raises(ValueError):
        paces.parse_time("90")


# --- plan -------------------------------------------------------------------

@pytest.fixture(scope="module")
def plan():
    return generate_plan(START, RACE)


def test_plan_covers_every_day_to_race(plan):
    assert len(plan) == 26 * 7
    assert plan[0].date == START and plan[-1].date == RACE
    assert plan[-1].kind == "race"


def test_four_runs_per_week_long_run_saturday(plan):
    by_week = defaultdict(list)
    for w in plan:
        by_week[w.week].append(w)
    for week, items in by_week.items():
        assert sum(w.kind != "rest" for w in items) == 4, week
        assert [w.date.weekday() for w in items if w.kind == "rest"] == [0, 2, 4]
        if week not in (14, 26):
            assert items[5].kind == "long"


def test_first_run_turns_earlier_runs_into_rest():
    plan = generate_plan(START, RACE, first_run=date(2026, 10, 29))
    week1 = [w for w in plan if w.week == 1]
    assert [w.kind for w in week1] == ["rest", "rest", "rest", "easy", "rest", "long", "recovery"]
    assert week1[1].steps == [] and week1[1].shoe is None
    assert sum(w.kind != "rest" for w in plan if w.week == 2) == 4


def test_weekly_volume_close_to_target(plan):
    totals = defaultdict(float)
    for w in plan:
        totals[w.week] += w.planned_km
    for week, (target, _) in enumerate(WEEKS[:-1], start=1):  # race week includes the marathon
        assert abs(totals[week] - target) <= 4, (week, totals[week], target)


def test_shoes(plan):
    for w in plan:
        if w.kind == "rest":
            assert w.shoe is None
        elif w.kind in ("test", "race"):
            assert w.shoe == MAGIC_SPEED
        elif w.kind in ("recovery",) or w.title.startswith("Easy"):
            assert w.shoe == PEGASUS


def test_peak_long_run_and_tests(plan):
    assert max(w.planned_km for w in plan if w.kind == "long") == 32
    tests = [(w.week, w.test_distance_km) for w in plan if w.kind == "test"]
    assert tests == [(4, 5.0), (12, 10.0), (14, 21.0975), (20, 10.0)]


# --- streaks ----------------------------------------------------------------

def _rows(statuses: list[str], start=START):
    """Build workout dicts from a compact list: 'r' rest, 'd' done, 'p' partial, 's' skipped, '.' planned."""
    mapping = {"r": ("rest", "planned"), "d": ("easy", "done"), "p": ("easy", "partial"),
               "s": ("easy", "skipped"), ".": ("easy", "planned")}
    rows = []
    for i, c in enumerate(statuses):
        kind, status = mapping[c]
        rows.append({"date": (start + timedelta(days=i)).isoformat(), "week": i // 7 + 1, "kind": kind,
                     "status": status, "title": "x", "planned_km": 5, "actual_km": None})
    return rows


def test_streak_counts_rest_and_ignores_pending_today():
    rows = _rows("rdrdrd.")
    s = progress.streaks(rows, START + timedelta(days=6))
    assert s["current_days"] == 6
    assert s["runs_done"] == 3 and s["runs_due"] == 3


def test_missed_run_breaks_streak():
    rows = _rows("rdr.rdd")
    s = progress.streaks(rows, START + timedelta(days=6))
    assert s["current_days"] == 3
    assert s["longest_days"] == 3


def test_perfect_weeks():
    rows = _rows("rdrdrdd" + "rdrprdd" + "rdrdrdd" + "rd.....")
    s = progress.streaks(rows, START + timedelta(days=22))
    assert s["perfect_weeks"] == 1  # week 3 only; week 2 had a partial, week 4 in progress


# --- adaptive fitness -------------------------------------------------------

def test_consistency_bonus_and_reset_by_test():
    rows = _rows("rdrdrdd" * 7)
    tests = [{"id": 1, "date": START.isoformat(), "vdot": 28.0, "distance_km": 21.1, "time_s": 9000}]
    today = START + timedelta(weeks=7)
    fit = progress.training_fitness(rows, tests, today)
    # Week 1 starts on the test day so it is excluded; weeks 2-7 complete -> two bonus blocks.
    assert fit["bonus"] == 1.0 and fit["vdot"] == 29.0

    tests.append({"id": 2, "date": (START + timedelta(weeks=6)).isoformat(), "vdot": 30.0,
                  "distance_km": 10, "time_s": 3500})
    fit = progress.training_fitness(rows, tests, today)
    assert fit["bonus"] == 0 and fit["vdot"] == 30.0


def test_missed_week_resets_consecutive_count():
    rows = _rows("rdrdrdd" + "rdrdrdd" + "rdrdrdd" + "rsrsrdd" + "rdrdrdd")
    tests = [{"id": 1, "date": (START - timedelta(days=1)).isoformat(), "vdot": 28.0}]
    fit = progress.training_fitness(rows, tests, START + timedelta(weeks=5))
    assert fit["bonus"] == 0.5 and fit["consistent_weeks"] == 1


# --- garmin payload ---------------------------------------------------------

def test_garmin_workout_payload(plan):
    from app.garmin import build_workout

    w = next(x for x in plan if x.week == 5 and x.kind == "quality")
    payload = build_workout({"week": w.week, "title": w.title, "steps": w.steps, "shoe": w.shoe,
                             "notes": w.notes, "planned_km": w.planned_km}, paces.zone_paces(28.0)).to_dict()
    steps = payload["workoutSegments"][0]["workoutSteps"]
    assert [s["stepType"]["stepTypeKey"] for s in steps] == ["warmup", "repeat", "cooldown"]
    rep = steps[1]
    assert rep["numberOfIterations"] == 3
    interval = rep["workoutSteps"][0]
    assert interval["targetType"]["workoutTargetTypeKey"] == "pace.zone"
    fast, slow = paces.zone_paces(28.0)["T"]
    assert interval["targetValueOne"] == pytest.approx(1000 / slow)
    assert interval["targetValueTwo"] == pytest.approx(1000 / fast)
    assert [s["stepOrder"] for s in (steps[0], rep, *rep["workoutSteps"], steps[2])] == [1, 2, 3, 4, 5]
    assert steps[0]["targetType"]["workoutTargetTypeKey"] == "no.target"


# --- API --------------------------------------------------------------------

@pytest.fixture()
def client(tmp_path, monkeypatch):
    from app import db
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as c:
        yield c


def test_api_flow(client):
    assert client.get("/api/dashboard?today=2026-10-27").json()["workout"]["kind"] == "rest"  # starts Thursday
    t = "today=2026-10-29"
    d = client.get(f"/api/dashboard?{t}").json()
    assert d["week"] == 1 and d["workout"]["title"] == "Easy 6 km + strides"
    assert d["workout"]["steps"][0]["pace"].endswith("/km")

    r = client.post(f"/api/workouts/2026-10-29/log?{t}", json={"status": "done", "actual_km": 6.4})
    assert r.status_code == 200
    s = client.get(f"/api/heatmap?{t}").json()["streaks"]
    assert s["current_days"] == 4 and s["runs_done"] == 1

    assert client.get(f"/api/week?{t}").json()["done_km"] == 6.4
    assert client.post(f"/api/workouts/2026-10-27/log?{t}", json={"status": "done"}).status_code == 400


def test_test_result_updates_paces(client):
    t = "today=2026-11-17"
    before = client.get(f"/api/progress?{t}").json()
    r = client.post(f"/api/workouts/2026-11-17/log?{t}", json={"status": "done", "test_time": "30:00"})
    assert r.status_code == 200
    after = client.get(f"/api/progress?{t}").json()
    assert after["measured_vdot"] > before["measured_vdot"]
    assert len(after["tests"]) == 2
    # re-logging replaces rather than duplicates the result
    client.post(f"/api/workouts/2026-11-17/log?{t}", json={"status": "done", "test_time": "29:30"})
    assert len(client.get(f"/api/progress?{t}").json()["tests"]) == 2


def test_garmin_not_configured(client, monkeypatch):
    for k in ("GARMIN_EMAIL", "GARMIN_PASSWORD"):
        monkeypatch.delenv(k, raising=False)
    from app import garmin
    monkeypatch.setattr(garmin, "TOKEN_DIR", "/nonexistent")
    r = client.post("/api/garmin/push?today=2026-10-29", json={"date": "2026-10-29"})
    assert r.status_code == 400 and "not set up" in r.json()["detail"]


def test_app_key_required(client, monkeypatch):
    from app import main
    monkeypatch.setattr(main, "APP_KEY", "s3cret")
    assert client.get("/api/dashboard").status_code == 401
    assert client.get("/?key=wrong").status_code == 401
    r = client.get("/?key=s3cret", follow_redirects=False)
    assert r.status_code == 307 and "marathon_key" in r.headers["set-cookie"]
    client.cookies.set("marathon_key", "s3cret")
    assert client.get("/api/dashboard?today=2026-10-27").status_code == 200


# --- Garmin -> app sync -----------------------------------------------------

def test_fetch_runs_merges_days_and_filters_type():
    from app.garmin import fetch_runs

    class FakeApi:
        def get_activities_by_date(self, start, end):
            return [
                {"activityId": 1, "startTimeLocal": "2026-10-29 07:00:00", "distance": 4000, "duration": 1800,
                 "averageHR": 140, "activityType": {"typeKey": "running"}},
                {"activityId": 2, "startTimeLocal": "2026-10-29 18:00:00", "distance": 2000, "duration": 900,
                 "averageHR": 155, "activityType": {"typeKey": "treadmill_running"}},
                {"activityId": 3, "startTimeLocal": "2026-10-30 07:00:00", "distance": 20000, "duration": 3600,
                 "activityType": {"typeKey": "cycling"}},
            ]

    runs = fetch_runs(FakeApi(), "2026-10-26", "2026-10-31")
    assert list(runs) == ["2026-10-29"]
    assert runs["2026-10-29"] == {"km": 6.0, "time_s": 2700, "ids": ["1", "2"], "avg_hr": 145}


def test_match_runs_rules():
    from app.garmin import match_runs

    def w(day, kind="easy", status="planned", planned=6.0, gid=None):
        return {"date": day, "kind": kind, "status": status, "planned_km": planned, "garmin_activity_id": gid}

    run = lambda km: {"km": km, "time_s": 2400, "ids": ["9"], "avg_hr": 150}
    workouts = [w("d1"), w("d2"), w("d3", kind="rest"), w("d4", status="done"), w("d5", status="done", gid="8"),
                w("d6", status="skipped"), w("d7", kind="test", planned=9)]
    runs = {"d1": run(6.1), "d2": run(4.0), "d3": run(5), "d4": run(6), "d5": run(6.2), "d6": run(6), "d7": run(3)}
    updates, unplanned = match_runs(workouts, runs)
    result = {u["date"]: u["status"] for u in updates}
    assert result == {"d1": "done", "d2": "partial", "d5": "done", "d6": "done", "d7": "done"}
    assert unplanned == ["d3"]  # run on a rest day; d4 was logged by hand and is left alone


def test_sync_endpoint(client, monkeypatch):
    from app import garmin
    monkeypatch.setattr(garmin, "login", lambda: object())
    monkeypatch.setattr(garmin, "fetch_runs", lambda api, s, e: {
        "2026-10-29": {"km": 6.3, "time_s": 2900, "ids": ["42"], "avg_hr": 147}})
    r = client.post("/api/garmin/sync?today=2026-10-30", headers=JSON).json()
    assert r["updated"] == ["2026-10-29"]
    w = client.get("/api/week?today=2026-10-30").json()["workouts"][3]
    assert (w["status"], w["actual_km"], w["avg_hr"], w["garmin_activity_id"]) == ("done", 6.3, 147, "42")
    assert client.post("/api/garmin/sync?today=2026-10-30", headers=JSON).json()["skipped"]  # throttled
    assert not client.post("/api/garmin/sync?today=2026-10-30&force=true", headers=JSON).json()["skipped"]


# --- weight -----------------------------------------------------------------

def test_weight_entries(client):
    assert client.get("/api/weight").json() == {"entries": [], "latest": None, "change_kg": None}
    client.post("/api/weight", json={"date": "2026-10-26", "kg": 78.4})
    client.post("/api/weight", json={"date": "2026-11-02", "kg": 77.9})
    client.post("/api/weight", json={"date": "2026-11-02", "kg": 77.6})  # same day replaces
    d = client.get("/api/weight").json()
    assert [e["kg"] for e in d["entries"]] == [78.4, 77.6]
    assert d["change_kg"] == -0.8 and d["latest"]["date"] == "2026-11-02"
    assert client.post("/api/weight", json={"date": "2026-11-03", "kg": 5}).status_code == 422
    client.delete(f"/api/weight/{d['entries'][0]['id']}", headers=JSON)
    assert len(client.get("/api/weight").json()["entries"]) == 1


def test_migration_adds_columns(tmp_path, monkeypatch):
    import sqlite3
    from app import db
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE workouts (id INTEGER PRIMARY KEY, date TEXT UNIQUE NOT NULL, week INTEGER NOT NULL, "
                "phase TEXT NOT NULL, kind TEXT NOT NULL, title TEXT NOT NULL, steps TEXT NOT NULL, shoe TEXT, "
                "planned_km REAL NOT NULL, notes TEXT NOT NULL DEFAULT '', test_distance_km REAL, "
                "status TEXT NOT NULL DEFAULT 'planned', actual_km REAL, actual_time_s INTEGER, rpe INTEGER, "
                "comment TEXT, garmin_workout_id TEXT)")
    old.commit(); old.close()
    monkeypatch.setattr(db, "DB_PATH", path)
    db.init_db()
    with db.connect() as conn:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(workouts)")}
    assert {"garmin_activity_id", "avg_hr"} <= cols


# --- security & backup ------------------------------------------------------

def test_writes_must_be_json(client):
    r = client.post("/api/weight", data={"date": "2026-11-01", "kg": "70"})  # what a cross-site form sends
    assert r.status_code == 415
    assert client.delete("/api/weight/1").status_code == 415


def test_backup_round_trip(client):
    t = "today=2026-10-29"
    client.post(f"/api/workouts/2026-10-29/log?{t}", json={"status": "done", "actual_km": 6.1})
    client.post("/api/weight", json={"date": "2026-10-29", "kg": 78.0})
    r = client.get(f"/api/backup?{t}")
    assert "marathon-backup-2026-10-29.json" in r.headers["content-disposition"]
    backup = r.json()
    assert set(backup["tables"]) == {"settings", "workouts", "fitness", "weights", "shoes"}
    assert not any(w in str(backup).lower() for w in ("password", "token", "oauth"))

    client.post(f"/api/workouts/2026-10-29/log?{t}", json={"status": "skipped"})
    client.delete(f"/api/weight/{backup['tables']['weights'][0]['id']}", headers=JSON)
    assert client.post("/api/restore", json=backup).json() == {"ok": True}
    assert client.get(f"/api/week?{t}").json()["workouts"][3]["status"] == "done"
    assert client.get("/api/weight").json()["latest"]["kg"] == 78.0

    assert client.post("/api/restore", json={"app": "other"}).status_code == 400
    assert client.get(f"/api/week?{t}").json()["workouts"][3]["status"] == "done"  # untouched


def test_host_check(tmp_path, monkeypatch):
    import importlib
    from fastapi.testclient import TestClient
    from app import db, main
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "h.db")
    monkeypatch.setenv("ALLOWED_HOSTS", "127.0.0.1,localhost")
    fresh = importlib.reload(main)
    try:
        with TestClient(fresh.app, base_url="http://127.0.0.1:8765") as c:
            assert c.get("/api/weight").status_code == 200
        with TestClient(fresh.app, base_url="http://evil.example") as c:
            assert c.get("/api/weight").status_code == 400
    finally:
        monkeypatch.delenv("ALLOWED_HOSTS")
        importlib.reload(main)


# --- Dec 6 half-marathon block ----------------------------------------------

HALF = date(2026, 12, 6)


@pytest.fixture(scope="module")
def half_plan():
    return generate_plan(START, RACE, date(2026, 10, 29), HALF)


def test_half_block_structure(half_plan):
    from app.plan import HALF_BLOCK_KM
    by_week = defaultdict(list)
    for w in half_plan:
        by_week[w.week].append(w)
    for week, km in HALF_BLOCK_KM.items():
        items = by_week[week]
        assert sum(w.kind != "rest" for w in items) == 4
        assert [w.date.weekday() for w in items if w.kind == "rest"] == [0, 2, 4]
        assert abs(sum(w.planned_km for w in items) - km) <= 1, week
    race = next(w for w in half_plan if w.date == HALF)
    assert (race.kind, race.test_distance_km, race.shoe) == ("race", 21.0975, MAGIC_SPEED)
    assert race.steps[0]["zone"] == "H"
    assert max(w.planned_km for w in by_week[4] + by_week[5] + by_week[6] if w.kind == "long") == 18
    assert all(w.kind in ("rest", "easy", "long", "recovery") for w in by_week[7])  # recovery week
    assert by_week[4][1].kind == "test" and "race goal" in by_week[4][1].notes
    # Weeks outside the block are the normal marathon plan.
    normal = generate_plan(START, RACE, date(2026, 10, 29))
    assert [(w.date, w.title) for w in half_plan if w.week in (1, 2) or w.week >= 8] == \
           [(w.date, w.title) for w in normal if w.week in (1, 2) or w.week >= 8]


def test_half_race_must_be_week_6_sunday():
    with pytest.raises(ValueError):
        generate_plan(START, RACE, half_race=date(2026, 12, 5))


def test_half_goal_zone_and_hr():
    z = paces.zone_paces(30.3, paces.parse_time("2:10:00"))
    assert list(z) == ["E", "M", "H", "T", "I", "R"]
    assert paces.fmt_pace(sum(z["H"]) / 2) == "6:10"
    assert "H" not in paces.zone_paces(30.3)
    assert paces.max_hr_for_age(36) == 183 and paces.easy_hr_ceiling(183) == 143


def test_garmin_targets_half_pace(half_plan):
    from app.garmin import build_workout
    w = next(x for x in half_plan if x.title.startswith("Half pace 3 x 2 km"))
    zones = paces.zone_paces(30.3, paces.parse_time("2:10:00"))
    payload = build_workout({"week": w.week, "title": w.title, "steps": w.steps, "shoe": w.shoe,
                             "notes": w.notes, "planned_km": w.planned_km}, zones).to_dict()
    interval = payload["workoutSegments"][0]["workoutSteps"][1]["workoutSteps"][0]
    fast, slow = zones["H"]
    assert interval["targetType"]["workoutTargetTypeKey"] == "pace.zone"
    assert interval["targetValueOne"] == pytest.approx(1000 / slow)


def test_new_install_has_half_block_and_2_20_start(client):
    t = "today=2026-11-03"
    p = client.get(f"/api/progress?{t}").json()
    assert p["tests"][0]["time"] == "2:20:00" and p["tests"][0]["vdot"] == 30.3
    assert p["half"]["goal"] == "2:15:00" and p["half"]["recommended"] == "C"
    assert {o["label"]: o["five_k"] for o in p["half"]["options"]}["Stretch"] == "24:59"
    assert p["max_hr"] == 183 and p["hr_zones"][0]["high"] == 143
    d = client.get(f"/api/dashboard?{t}").json()
    assert d["next_race"] == {"date": "2026-12-06", "label": "Half", "days": 33}
    w5 = client.get(f"/api/week?week=5&{t}").json()
    assert w5["phase"] == "Half-marathon prep"
    tue = w5["workouts"][1]
    assert tue["steps"][1]["steps"][0]["pace"] == "6:19–6:29 /km"  # 2:15 goal pace +-5 s
    assert w5["workouts"][3]["hr_hint"] == "Easy effort: keep heart rate under 143 bpm"


def test_set_half_goal_and_max_hr(client):
    t = "today=2026-11-03"
    assert client.post("/api/half-goal", json={"time": "2:05:00"}).status_code == 200
    w5 = client.get(f"/api/week?week=5&{t}").json()
    assert w5["workouts"][1]["steps"][1]["steps"][0]["pace"] == "5:50–6:00 /km"
    assert client.get(f"/api/progress?{t}").json()["half"]["goal"] == "2:05:00"
    assert client.post("/api/half-goal", json={"time": "9:99"}).status_code == 400
    assert client.post("/api/half-goal", json={"time": "0:50:00"}).status_code == 400
    assert client.post("/api/max-hr", json={"max_hr": 188}).status_code == 200
    assert client.get(f"/api/progress?{t}").json()["hr_zones"][0]["high"] == 147
    assert client.post("/api/max-hr", json={"max_hr": 90}).status_code == 422


def test_revision_upgrades_existing_phone_install(tmp_path, monkeypatch):
    """A database from the previous version gets the half block on future unlogged days only."""
    import json as _json
    from app import db
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "phone.db")
    db.init_db()
    old_plan = generate_plan(START, RACE, date(2026, 10, 29))
    with db.connect() as conn:  # rewind it to how the previous version left it
        conn.execute("DELETE FROM settings WHERE key IN ('plan_revision', 'half_race', 'half_goal_s', 'max_hr')")
        conn.execute("UPDATE fitness SET time_s = 9000, vdot = 27.9 WHERE source = 'initial'")
        for w in old_plan:
            conn.execute("UPDATE workouts SET week=?, phase=?, kind=?, title=?, steps=?, shoe=?, planned_km=?, "
                         "notes=?, test_distance_km=? WHERE date=?",
                         (w.week, w.phase, w.kind, w.title, _json.dumps(w.steps), w.shoe, w.planned_km, w.notes,
                          w.test_distance_km, w.date.isoformat()))
        conn.execute("UPDATE workouts SET status='done', actual_km=8 WHERE date='2026-11-03'")  # logged today
        conn.execute("UPDATE workouts SET status='skipped' WHERE date='2026-11-12'")  # future but already logged
        old_nov12 = conn.execute("SELECT title FROM workouts WHERE date='2026-11-12'").fetchone()["title"]
        db._apply_revisions(conn, today=date(2026, 11, 3))
        rows = {r["date"]: dict(r) for r in conn.execute("SELECT * FROM workouts")}
        settings = {r["key"]: _json.loads(r["value"]) for r in conn.execute("SELECT * FROM settings")}
        initial = conn.execute("SELECT * FROM fitness WHERE source = 'initial'").fetchone()
    assert rows["2026-11-03"]["status"] == "done" and rows["2026-11-03"]["actual_km"] == 8
    assert rows["2026-11-12"]["status"] == "skipped" and rows["2026-11-12"]["title"] == old_nov12
    assert rows["2026-12-06"]["title"] == "HALF MARATHON RACE"
    assert rows["2026-11-21"]["title"] == "Long run 18 km"
    assert rows["2026-10-31"]["title"] == "Long run 12 km"  # past days untouched
    # Upgrading from the first version applies every revision, ending on the Jan 31 race goal.
    assert settings["plan_revision"] == 7 and settings["half_goal_s"] == 6840 and settings["max_hr"] == 183
    assert settings["race_day"] == "2027-06-27" and settings["half_race_2"] is None
    assert settings["eased_weeks"] == [8] and settings["comeback_week"] == 9
    assert initial["time_s"] == 8400 and round(initial["vdot"], 1) == 30.3
    with db.connect() as conn:  # running it again changes nothing
        before = [dict(r) for r in conn.execute("SELECT * FROM workouts")]
        db._apply_revisions(conn, today=date(2026, 11, 3))
        assert [dict(r) for r in conn.execute("SELECT * FROM workouts")] == before


def test_half_race_result_resets_paces(client):
    t = "today=2026-12-06"
    before = client.get(f"/api/progress?{t}").json()["measured_vdot"]
    r = client.post(f"/api/workouts/2026-12-06/log?{t}", json={"status": "done", "test_time": "2:08:30"})
    assert r.status_code == 200
    p = client.get(f"/api/progress?{t}").json()
    assert p["measured_vdot"] > before and p["tests"][-1]["time"] == "2:08:30"
    assert p["half"]["date"] == "2027-02-21"  # once logged, the card moves on to the next race


def test_app_files_are_revalidated_and_versioned(client):
    import hashlib
    from app.main import STATIC
    r = client.get("/")
    assert r.headers["cache-control"] == "no-cache"
    version = hashlib.sha256((STATIC / "app.js").read_bytes()).hexdigest()[:10]
    assert f'src="/static/app.js?v={version}"' in r.text
    assert "/static/style.css?v=" in r.text
    assert client.get(f"/static/app.js?v={version}").headers["cache-control"] == "no-cache"
    assert client.get("/sw.js").headers["cache-control"] == "no-cache"


# --- moving workouts --------------------------------------------------------
# Week 3 (Nov 9-15): Mon rest, Tue cruise intervals, Wed rest, Thu easy 7, Fri rest,
# Sat long 15 (last 3 @ half pace), Sun recovery 5.

def _week(client, t, n=3):
    return {w["date"]: w for w in client.get(f"/api/week?week={n}&today={t}").json()["workouts"]}


def _move(client, src, dst, mode="swap", t="2026-11-11"):
    return client.post(f"/api/workouts/{src}/move?today={t}", json={"to": dst, "mode": mode})


def test_missed_run_moves_to_rest_day(client):
    t = "2026-11-11"  # Wed, the day after missing Tuesday's workout
    d = client.get(f"/api/dashboard?today={t}").json()
    assert d["missed"] == {"date": "2026-11-10", "title": "Cruise intervals 3 x 1.5 km", "planned_km": 9.0,
                           "mode": "swap", "today_title": "Rest day"}
    before = client.get(f"/api/week?week=3&today={t}").json()["planned_km"]
    r = _move(client, "2026-11-10", t)
    assert r.status_code == 200 and r.json()["warning"] is None
    w = _week(client, t)
    assert w["2026-11-11"]["title"] == "Cruise intervals 3 x 1.5 km" and w["2026-11-11"]["moved_from"] == "2026-11-10"
    assert w["2026-11-10"]["kind"] == "rest" and w["2026-11-10"]["moved_to"] == "2026-11-11"
    assert w["2026-11-12"]["title"] == "Easy 7 km + strides"  # the next run is untouched
    assert client.get(f"/api/week?week=3&today={t}").json()["planned_km"] == before
    assert client.get(f"/api/dashboard?today={t}").json()["missed"] is None
    # Yesterday is now a rest day, so it no longer breaks the streak.
    days = {c["date"]: c["state"] for c in client.get(f"/api/heatmap?today={t}").json()["days"]}
    assert days["2026-11-10"] == "rest" and days["2026-11-11"] == "today"


def test_missed_long_run_replaces_sunday_recovery(client):
    t = "2026-11-15"
    assert client.get(f"/api/dashboard?today={t}").json()["missed"]["mode"] == "replace"
    before = client.get(f"/api/week?week=3&today={t}").json()["planned_km"]
    assert _move(client, "2026-11-14", t, "replace", t).status_code == 200
    w = _week(client, t)
    assert w[t]["title"].startswith("Long run 15 km") and w[t]["replaced"] == "Recovery 5 km"
    assert w["2026-11-14"]["kind"] == "rest"
    assert client.get(f"/api/week?week=3&today={t}").json()["planned_km"] == pytest.approx(before - 5)  # total drops


def test_swap_two_runs_and_back_to_back_warning(client):
    t = "2026-11-09"
    r = _move(client, "2026-11-12", "2026-11-14", "swap", t)  # Thu easy <-> Sat long
    assert r.status_code == 200
    w = _week(client, t)
    assert w["2026-11-12"]["title"].startswith("Long run") and w["2026-11-12"]["moved_from"] == "2026-11-14"
    assert w["2026-11-14"]["title"] == "Easy 7 km + strides" and w["2026-11-14"]["moved_from"] == "2026-11-12"
    # The Tue workout moved to Wed now sits right before Thursday's (swapped-in) long run.
    assert _move(client, "2026-11-10", "2026-11-11", "swap", t).json()["warning"].startswith("Hard days back to back")


def test_move_rules(client):
    t = "2026-11-11"
    assert _move(client, "2026-11-12", "2026-11-19", t=t).status_code == 400  # more than 7 days ahead
    assert _move(client, "2026-11-12", "2026-11-09", t=t).status_code == 400  # into the past
    assert _move(client, "2026-11-11", "2026-11-13", t=t).status_code == 400  # rest day as source
    near_race = "2026-12-04"
    assert _move(client, "2026-12-06", "2026-12-07", t=near_race).status_code == 400  # race is fixed
    assert _move(client, "2026-12-05", "2026-12-06", "replace", t=near_race).status_code == 400  # can't replace it
    client.post(f"/api/workouts/2026-11-12/log?today={t}", json={"status": "done"})
    assert _move(client, "2026-11-12", "2026-11-13", t=t).status_code == 400  # already logged
    opts = client.get(f"/api/workouts/2026-11-14/move-options?today={t}").json()["options"]
    assert [(o["date"], o["modes"], o["other_week"]) for o in opts] == [
        ("2026-11-11", ["swap"], False), ("2026-11-13", ["swap"], False),
        ("2026-11-15", ["add", "replace", "push", "swap"], False), ("2026-11-16", ["swap"], True),
        ("2026-11-17", ["add", "replace", "push", "swap"], True), ("2026-11-18", ["swap"], True)]


def test_move_into_next_week_and_undo_both(client):
    t = "2026-11-15"  # Sunday of week 3
    w3 = client.get(f"/api/week?week=3&today={t}").json()["planned_km"]
    w4 = client.get(f"/api/week?week=4&today={t}").json()["planned_km"]
    assert _move(client, "2026-11-15", "2026-11-16", t=t).status_code == 200  # Sun recovery -> Mon
    assert _week(client, t, 4)["2026-11-16"]["title"] == "Recovery 5 km"
    assert client.get(f"/api/week?week=3&today={t}").json()["planned_km"] == pytest.approx(w3 - 5)
    assert client.get(f"/api/week?week=4&today={t}").json()["planned_km"] == pytest.approx(w4 + 5)
    # Undo from either week restores both, so the run is never planned twice.
    assert client.post(f"/api/weeks/4/undo-moves?today={t}", headers=JSON).status_code == 200
    assert _week(client, t)["2026-11-15"]["title"] == "Recovery 5 km"
    assert _week(client, t, 4)["2026-11-16"]["kind"] == "rest"
    assert _week(client, t, 4)["2026-11-16"]["original"] is None


def test_missed_sunday_run_offered_on_monday(client):
    d = client.get("/api/dashboard?today=2026-11-16").json()
    assert d["missed"]["date"] == "2026-11-15" and d["missed"]["mode"] == "swap"


def test_warning_close_to_race(client):
    r = _move(client, "2026-12-01", "2026-12-04", t="2026-12-01")  # Tue sharpener to Fri before Sun race
    assert r.json()["warning"] == "Only 2 days before half marathon race: keep it short and easy."


def test_undo_week_moves(client):
    t = "2026-11-09"
    original = _week(client, t)
    _move(client, "2026-11-14", "2026-11-15", "replace", t)
    _move(client, "2026-11-10", "2026-11-11", "swap", t)
    assert client.post(f"/api/weeks/3/undo-moves?today={t}", headers=JSON).status_code == 200
    after = _week(client, t)
    keys = ("kind", "title", "planned_km", "moved_from", "moved_to", "replaced", "original")
    assert all({k: after[d][k] for k in keys} == {k: original[d][k] for k in keys} for d in original)
    assert client.post(f"/api/weeks/3/undo-moves?today={t}", headers=JSON).status_code == 400  # nothing left
    _move(client, "2026-11-10", "2026-11-11", "swap", t)
    client.post(f"/api/workouts/2026-11-11/log?today={t}", json={"status": "done"})
    assert client.post(f"/api/weeks/3/undo-moves?today={t}", headers=JSON).status_code == 400  # logged


def test_no_shortcut_when_next_run_already_came(client):
    # Tue missed, today is Thu (an easy run day): Tuesday's window has closed.
    assert client.get("/api/dashboard?today=2026-11-12").json()["missed"] is None


def test_garmin_follows_moves(tmp_path, monkeypatch):
    from app import db, moves
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "g.db")
    db.init_db()
    with db.connect() as conn:
        conn.execute("UPDATE workouts SET garmin_workout_id = 'w14' WHERE date = '2026-11-14'")
        conn.execute("UPDATE workouts SET garmin_workout_id = 'w15' WHERE date = '2026-11-15'")
        r = moves.move(conn, "2026-11-14", "2026-11-15", "replace", date(2026, 11, 9))
        assert r["garmin"] == [("push", "2026-11-15"), ("delete", "w15")]
        row = conn.execute("SELECT garmin_workout_id FROM workouts WHERE date = '2026-11-15'").fetchone()
        assert row["garmin_workout_id"] == "w14"  # travels with the workout, re-sent for the new date


def test_late_garmin_run_counts_as_missed_workout(client, monkeypatch):
    from app import garmin
    monkeypatch.setattr(garmin, "login", lambda: object())
    monkeypatch.setattr(garmin, "fetch_runs", lambda api, s, e: {
        "2026-11-11": {"km": 9.1, "time_s": 3300, "ids": ["77"], "avg_hr": 150}})
    t = "2026-11-11"
    assert client.post(f"/api/garmin/sync?today={t}", headers=JSON).json()["late_run"] is True
    d = client.get(f"/api/dashboard?today={t}").json()
    assert d["late_run"]["missed"] == "2026-11-10" and d["missed"] is None
    assert client.post(f"/api/late-run/accept?today={t}", headers=JSON).status_code == 200
    w = _week(client, t)
    assert w[t]["title"] == "Cruise intervals 3 x 1.5 km" and w[t]["status"] == "done" and w[t]["actual_km"] == 9.1
    assert w["2026-11-10"]["kind"] == "rest"
    assert client.get(f"/api/dashboard?today={t}").json()["late_run"] is None


def test_plan_revisions_leave_moved_days_alone(tmp_path, monkeypatch):
    from app import db, moves
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "r.db")
    db.init_db()
    with db.connect() as conn:
        moves.move(conn, "2026-11-14", "2026-11-15", "replace", date(2026, 11, 9))
        conn.execute("DELETE FROM settings WHERE key = 'plan_revision'")
        db._apply_revisions(conn, today=date(2026, 11, 9))
        assert conn.execute("SELECT kind FROM workouts WHERE date = '2026-11-14'").fetchone()["kind"] == "rest"


def test_add_as_additional_workout(client):
    t = "2026-11-09"
    w = _week(client, t)
    r = _move(client, "2026-11-12", "2026-11-15", "add", t)  # Thu easy 7 onto Sun recovery 5
    assert r.status_code == 200
    after = _week(client, t)
    sun = after["2026-11-15"]
    assert sun["title"] == "Recovery 5 km + Easy 7 km + strides"
    assert sun["planned_km"] == pytest.approx(w["2026-11-15"]["planned_km"] + w["2026-11-12"]["planned_km"])
    assert sun["kind"] == "easy"  # two session markers + both workouts' steps
    assert len(sun["steps"]) == 2 + len(w["2026-11-15"]["steps"]) + len(w["2026-11-12"]["steps"])
    assert after["2026-11-12"]["kind"] == "rest"
    # The week total is unchanged: nothing was dropped.
    assert sum(x["planned_km"] for x in after.values()) == pytest.approx(sum(x["planned_km"] for x in w.values()))


def test_push_moves_existing_run_to_next_day(client):
    t = "2026-11-09"
    assert _move(client, "2026-11-10", "2026-11-12", "push", t).status_code == 200  # Tue workout onto Thu
    w = _week(client, t)
    assert w["2026-11-12"]["title"] == "Cruise intervals 3 x 1.5 km"
    assert w["2026-11-13"]["title"] == "Easy 7 km + strides" and w["2026-11-13"]["moved_from"] == "2026-11-12"
    assert w["2026-11-10"]["kind"] == "rest"
    assert w["2026-11-14"]["title"].startswith("Long run 15 km")  # stops at the rest day it filled


def test_push_cascades_into_next_week_and_undo_restores_all(client):
    t = "2026-11-09"
    original = {**_week(client, t), **_week(client, t, 4)}
    assert _move(client, "2026-11-12", "2026-11-14", "push", t).status_code == 200  # Thu easy onto Sat long
    w = {**_week(client, t), **_week(client, t, 4)}
    assert w["2026-11-14"]["title"] == "Easy 7 km + strides"
    assert w["2026-11-15"]["title"].startswith("Long run 15 km")       # Sat long -> Sun
    assert w["2026-11-16"]["title"] == "Recovery 5 km"                  # Sun recovery -> Mon (was rest)
    assert w["2026-11-17"]["title"] == "5K time trial"                  # untouched
    assert w["2026-11-12"]["kind"] == "rest"
    assert client.post(f"/api/weeks/3/undo-moves?today={t}", headers=JSON).status_code == 200
    w = {**_week(client, t), **_week(client, t, 4)}
    assert all(w[d]["title"] == original[d]["title"] and w[d]["original"] is None for d in original)


def test_push_into_own_day_is_a_swap_and_race_blocks(client):
    t = "2026-11-09"
    assert _move(client, "2026-11-14", "2026-11-12", "push", t).status_code == 200  # Sat long onto Thu
    w = _week(client, t)
    assert w["2026-11-12"]["title"].startswith("Long run") and w["2026-11-13"]["title"] == "Easy 7 km + strides"
    assert w["2026-11-14"]["kind"] == "rest"  # Thu's run stopped at Fri, the first free day
    r = _move(client, "2026-12-03", "2026-12-05", "push", "2026-12-01")  # would shove the shakeout onto the race
    assert r.status_code == 400 and "half marathon race" in r.json()["detail"]


def test_pull_later_workout_to_today(client):
    t = "2026-11-11"  # Wed, a rest day
    opts = client.get(f"/api/pull-options?today={t}").json()
    assert opts["today_kind"] == "rest"
    dates = [o["date"] for o in opts["options"]]
    assert dates[0] == "2026-11-12" and "2026-11-24" in dates and "2026-12-06" not in dates  # no race
    assert _move(client, "2026-11-24", t, "swap", t).status_code == 200  # week 5 workout to today
    assert _week(client, t)[t]["title"] == "Half pace 3 x 2 km"
    assert _week(client, t, 5)["2026-11-24"]["kind"] == "rest"


def test_add_cleans_up_both_garmin_workouts(tmp_path, monkeypatch):
    from app import db, moves
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "a.db")
    db.init_db()
    with db.connect() as conn:
        conn.execute("UPDATE workouts SET garmin_workout_id = 'a' WHERE date = '2026-11-12'")
        conn.execute("UPDATE workouts SET garmin_workout_id = 'b' WHERE date = '2026-11-15'")
        r = moves.move(conn, "2026-11-12", "2026-11-15", "add", date(2026, 11, 9))
        assert r["garmin"] == [("delete", "a"), ("delete", "b"), ("push", "2026-11-15")]


def test_added_workout_becomes_two_garmin_workouts(client):
    from app import garmin
    t = "2026-11-09"
    _move(client, "2026-11-12", "2026-11-15", "add", t)  # Thu easy 7 onto Sun recovery 5
    sun = _week(client, t)["2026-11-15"]
    assert [s["title"] for s in sun["steps"] if s["type"] == "session"] == ["Recovery 5 km", "Easy 7 km + strides"]
    assert [title for title, _ in garmin.sessions(sun)] == ["Recovery 5 km", "Easy 7 km + strides"]

    class FakeApi:
        def __init__(self):
            self.uploaded, self.scheduled, self.deleted = [], [], []
        def upload_running_workout(self, wk):
            self.uploaded.append(wk.to_dict())
            return {"workoutId": 100 + len(self.uploaded)}
        def schedule_workout(self, wid, day):
            self.scheduled.append((wid, day))
        def delete_workout(self, wid):
            self.deleted.append(wid)

    api = FakeApi()
    ids = garmin.push(api, {**sun, "garmin_workout_id": "7,8"}, paces.zone_paces(30.3))
    assert ids == "101,102" and api.deleted == ["7", "8"]
    assert api.scheduled == [("101", "2026-11-15"), ("102", "2026-11-15")]
    assert [w["workoutName"] for w in api.uploaded] == [
        "W3 Session 1 of 2: Recovery 5 km", "W3 Session 2 of 2: Easy 7 km + strides"]
    # Each watch workout has only its own steps, and the planned total still adds both.
    assert all(s["stepType"]["stepTypeKey"] != "session" for w in api.uploaded
               for s in w["workoutSegments"][0]["workoutSteps"])
    assert sun["planned_km"] == pytest.approx(5 + 6.7)


def test_adding_onto_a_two_session_day_keeps_sessions(tmp_path, monkeypatch):
    import json as _json
    from app import db, moves
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "s.db")
    db.init_db()
    with db.connect() as conn:
        today = date(2026, 11, 9)
        moves.move(conn, "2026-11-12", "2026-11-15", "add", today)
        moves.move(conn, "2026-11-10", "2026-11-15", "add", today)
        steps = _json.loads(conn.execute("SELECT steps FROM workouts WHERE date = '2026-11-15'").fetchone()["steps"])
    assert [s["title"] for s in steps if s["type"] == "session"] == [
        "Recovery 5 km", "Easy 7 km + strides", "Cruise intervals 3 x 1.5 km"]


# --- Jan 31 half marathon (week 14) -----------------------------------------

JAN_HALF = date(2027, 1, 31)


def test_january_half_block():
    base = generate_plan(START, RACE, date(2026, 10, 29), HALF)
    plan = generate_plan(START, RACE, date(2026, 10, 29), HALF, JAN_HALF)
    changed = {n.date: n for o, n in zip(base, plan) if (o.title, o.steps) != (n.title, n.steps)}
    assert sorted(changed) == [date(2027, 1, 9), date(2027, 1, 19), date(2027, 1, 23), date(2027, 1, 26),
                               date(2027, 1, 28), date(2027, 1, 30), date(2027, 1, 31), date(2027, 2, 2),
                               date(2027, 2, 6)]
    race = changed[JAN_HALF]
    assert (race.kind, race.test_distance_km, race.steps[0]["zone"], race.shoe) == ("race", 21.0975, "H", MAGIC_SPEED)
    assert changed[date(2027, 1, 30)].title == "Shakeout 3 km + strides"
    assert changed[date(2027, 2, 2)].kind == "easy"  # no hard tempo two days after the race
    assert [w for w in plan if w.date == date(2027, 1, 12)][0].title == "10K time trial"  # checkpoint kept
    assert not any(w.kind == "test" and w.week == 14 for w in plan)  # the solo test is replaced by the race
    with pytest.raises(ValueError):
        generate_plan(START, RACE, half_race_2=date(2027, 1, 30))


def test_revision_3_upgrades_a_december_install(tmp_path, monkeypatch):
    """A phone on revision 2 (Dec race done, some days moved and logged) gets the Jan race block."""
    import json as _json
    from app import db, moves
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "dec.db")
    db.init_db()
    rev2 = generate_plan(START, RACE, date(2026, 10, 29), HALF)
    with db.connect() as conn:  # rewind to how revision 2 left it
        conn.execute("DELETE FROM settings WHERE key = 'half_race_2'")
        db.set_setting(conn, "plan_revision", 2)
        db.set_setting(conn, "half_goal_s", 7500)
        for w in rev2:
            conn.execute("UPDATE workouts SET title=?, kind=?, steps=?, planned_km=?, test_distance_km=?, shoe=? "
                         "WHERE date=?", (w.title, w.kind, _json.dumps(w.steps), w.planned_km, w.test_distance_km,
                                          w.shoe, w.date.isoformat()))
        conn.execute("UPDATE workouts SET status='done', actual_km=21.05 WHERE date='2026-12-06'")
        moves.move(conn, "2027-01-26", "2027-01-27", "swap", date(2027, 1, 25))  # a future day already moved
        db._apply_revisions(conn, today=date(2026, 12, 7))
        rows = {r["date"]: dict(r) for r in conn.execute("SELECT * FROM workouts")}
        goal = db.get_setting(conn, "half_goal_s")
    # Later revisions apply too: the Jan 31 race was cancelled for the Feb 21 one.
    assert rows["2027-02-21"]["title"] == "HALF MARATHON RACE" and goal == 6840
    assert rows["2027-01-31"]["title"] == "Recovery 6 km"
    assert rows["2026-12-06"]["status"] == "done"  # logged history untouched
    assert rows["2027-01-27"]["title"] == "Easy + strides (race week)"  # moved days left as the runner set them


def test_progress_shows_next_half_after_december(client):
    with __import__("app.db", fromlist=["x"]).connect() as conn:
        __import__("app.db", fromlist=["x"]).set_setting(conn, "half_goal_s", 6840)
    p = client.get("/api/progress?today=2026-12-07").json()
    h = p["half"]
    assert h["date"] == "2027-02-21" and h["days"] == 76 and h["goal"] == "1:54:00" and h["goal_pace"] == "5:24"
    assert [o["time"] for o in h["options"]] == ["1:50:00", "1:54:00", "1:58:00", "2:02:00"]
    d = client.get("/api/dashboard?today=2026-12-07").json()
    assert d["next_race"]["date"] == "2027-02-21" and d["next_race"]["label"] == "Half"


def test_logged_race_today_moves_on_to_the_next(client):
    from app import db
    with db.connect() as conn:
        db.set_setting(conn, "half_goal_s", 6840)
    t = "today=2026-12-06"
    assert client.get(f"/api/dashboard?{t}").json()["next_race"]["date"] == "2026-12-06"  # race morning
    client.post(f"/api/workouts/2026-12-06/log?{t}", json={"status": "done", "test_time": "2:04:37"})
    d = client.get(f"/api/dashboard?{t}").json()
    assert d["next_race"] == {"date": "2027-02-21", "label": "Half", "days": 77}
    h = client.get(f"/api/progress?{t}").json()["half"]
    assert h["date"] == "2027-02-21" and h["goal"] == "1:54:00"


# --- races & PRs ------------------------------------------------------------

def test_race_history_and_prs(client):
    t = "today=2026-12-06"
    client.post(f"/api/workouts/2026-11-17/log?{t}", json={"status": "done", "test_time": "27:00"})
    client.post(f"/api/workouts/2026-12-06/log?{t}", json={"status": "done", "test_time": "2:04:37"})
    from app import db
    with db.connect() as conn:
        conn.execute("UPDATE workouts SET avg_hr = 165 WHERE date = '2026-12-06'")
        conn.execute("UPDATE workouts SET avg_hr = 163 WHERE date = '2026-11-17'")
    client.post("/api/fitness", json={"date": "2026-11-29", "distance_km": 5, "time": "27:40", "name": "Parkrun"})
    r = client.get(f"/api/progress?{t}").json()["races"]
    names = [(x["date"], x["name"], x["kind"], x["time"], x["is_pr"]) for x in r["results"]]
    assert names == [
        ("2026-12-06", "Half marathon race", "race", "2:04:37", True),
        ("2026-11-29", "Parkrun", "race", "27:40", False),
        ("2026-11-17", "5K time trial", "test", "27:00", True),
        ("2026-10-26", "Starting point (estimate)", "estimate", "2:20:00", False),
    ]
    half, parkrun, tt, _ = r["results"]
    assert half["pace"] == "5:54" and half["avg_hr"] == 165 and half["faster_by_s"] is None  # estimate isn't a race
    assert tt["avg_hr"] is None  # time trial HR includes the warm-up, so it isn't shown
    assert parkrun["faster_by_s"] == -40 and parkrun["manual"] is True
    assert [(p["distance"], p["time"]) for p in r["prs"]] == [("5K", "27:00"), ("Half marathon", "2:04:37")]
    # Hand-added races can be removed; plan results can't from here.
    assert client.delete(f"/api/fitness/{parkrun['id']}", headers=JSON).status_code == 200
    assert client.delete(f"/api/fitness/{tt['id']}", headers=JSON).status_code == 400


def test_new_pr_reports_improvement(client):
    client.post("/api/fitness", json={"date": "2026-11-20", "distance_km": 10, "time": "58:00", "name": "Trail 10K"})
    client.post("/api/fitness", json={"date": "2027-01-12", "distance_km": 10, "time": "54:30"})
    r = client.get("/api/progress?today=2027-01-13").json()["races"]
    latest = r["results"][0]
    assert (latest["name"], latest["is_pr"], latest["faster_by_s"]) == ("Race", True, 210)
    assert ("10K", "54:30") in [(p["distance"], p["time"]) for p in r["prs"]]
    from app.races import distance_label
    assert distance_label(15) == "15 km" and distance_label(21.1) == "Half marathon"


# --- eased week (calf niggle, week 8) ---------------------------------------

def test_eased_week_plan():
    args = (START, RACE, date(2026, 10, 29), HALF, JAN_HALF)
    normal, eased = generate_plan(*args), generate_plan(*args, eased_weeks=(8,))
    changed = {n.date: n for o, n in zip(normal, eased) if (o.title, o.steps, o.notes) != (n.title, n.steps, n.notes)}
    assert sorted(changed) == [date(2026, 12, 15), date(2026, 12, 17), date(2026, 12, 19)]
    tue, thu, sat = (changed[date(2026, 12, d)] for d in (15, 17, 19))
    assert (tue.title, tue.planned_km, tue.shoe) == ("Easy 5 km (no strides)", 5.0, PEGASUS)
    assert all(s["type"] != "repeat" for s in tue.steps + thu.steps)  # no strides
    assert sat.planned_km == 13 and "Cut it to 10 km" in sat.notes
    assert all(w.phase == "Eased week" for w in eased if w.week == 8)
    # Races and time trials are never eased.
    test_week = generate_plan(*args, eased_weeks=(4, 14))
    assert [w.kind for w in test_week if w.date in (date(2026, 11, 17), date(2027, 1, 31))] == ["test", "race"]


def test_revision_4_eases_week_8_on_a_december_install(tmp_path, monkeypatch):
    import json as _json
    from app import db, moves
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "calf.db")
    db.init_db()
    rev3 = generate_plan(START, RACE, date(2026, 10, 29), HALF, JAN_HALF)
    with db.connect() as conn:  # rewind to how revision 3 left it
        db.set_setting(conn, "plan_revision", 3)
        db.set_setting(conn, "eased_weeks", [])
        for w in rev3:
            conn.execute("UPDATE workouts SET title=?, kind=?, steps=?, planned_km=?, notes=?, shoe=?, phase=? "
                         "WHERE date=?", (w.title, w.kind, _json.dumps(w.steps), w.planned_km, w.notes, w.shoe,
                                          w.phase, w.date.isoformat()))
        conn.execute("UPDATE workouts SET status='done', actual_km=6 WHERE date='2026-12-10'")  # the Thursday run
        moves.move(conn, "2026-12-20", "2026-12-21", "swap", date(2026, 12, 14))  # a week-8 day already moved
        db._apply_revisions(conn, today=date(2026, 12, 12))
        rows = {r["date"]: dict(r) for r in conn.execute("SELECT * FROM workouts")}
    assert rows["2026-12-15"]["title"] == "Easy 5 km (no strides)" and rows["2026-12-15"]["planned_km"] == 5
    assert rows["2026-12-17"]["title"] == "Easy 7 km (no strides)"
    assert rows["2026-12-10"]["status"] == "done"  # logged run untouched
    assert rows["2026-12-21"]["title"] == "Recovery 5 km"  # the moved day stays where the runner put it
    assert rows["2026-12-22"]["title"] == "Easy 6 km + strides"  # revision 5 (comeback) then eases week 9


# --- comeback after the calf break (from Sun Dec 20) -------------------------

def test_comeback_ramp():
    args = (START, RACE, date(2026, 10, 29), HALF, JAN_HALF)
    before, after = generate_plan(*args, eased_weeks=(8,)), generate_plan(*args, eased_weeks=(8,), comeback_week=9)
    changed = {n.date: n for o, n in zip(before, after) if (o.title, o.steps) != (n.title, n.steps)}
    assert sorted(changed) == [date(2026, 12, 20), date(2026, 12, 22), date(2026, 12, 24), date(2026, 12, 26),
                               date(2026, 12, 29), date(2027, 1, 2), date(2027, 1, 5), date(2027, 1, 9)]
    assert changed[date(2026, 12, 20)].title == "Easy 5 km (first run back)"
    assert changed[date(2026, 12, 22)].kind == "easy" and changed[date(2026, 12, 26)].planned_km == 14
    assert changed[date(2027, 1, 9)].title == "Long run 19 km, last 4 km @ half pace"
    weekly = defaultdict(float)
    for w in after:
        weekly[w.week] += w.planned_km
    assert [round(weekly[w]) for w in (9, 10, 11)] == [32, 41, 44]  # a steady ramp back
    # The 10K test, the Jan 31 race and everything from week 12 on are untouched.
    assert [(o.title, o.steps) for o in before if o.week >= 12] == [(n.title, n.steps) for n in after if n.week >= 12]


def test_revision_5_restarts_training_on_a_december_install(tmp_path, monkeypatch):
    import json as _json
    from app import db
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "back.db")
    db.init_db()
    rev4 = generate_plan(START, RACE, date(2026, 10, 29), HALF, JAN_HALF, eased_weeks=(8,))
    with db.connect() as conn:
        db.set_setting(conn, "plan_revision", 4)
        db.set_setting(conn, "comeback_week", None)
        for w in rev4:
            conn.execute("UPDATE workouts SET title=?, kind=?, steps=?, planned_km=?, notes=? WHERE date=?",
                         (w.title, w.kind, _json.dumps(w.steps), w.planned_km, w.notes, w.date.isoformat()))
        conn.execute("UPDATE workouts SET status='skipped' WHERE date='2026-12-19'")  # skipped while injured
        db._apply_revisions(conn, today=date(2026, 12, 20))
        rows = {r["date"]: dict(r) for r in conn.execute("SELECT * FROM workouts")}
    assert rows["2026-12-20"]["title"] == "Easy 5 km (first run back)"
    assert rows["2026-12-22"]["title"] == "Easy 6 km + strides"
    assert rows["2026-12-19"]["status"] == "skipped" and rows["2026-12-19"]["title"] == "Long run 13 km"
    assert rows["2027-02-21"]["title"] == "HALF MARATHON RACE"  # revision 6 moved the race


# --- extended season: Feb 21 half, June 27 marathon --------------------------

JUNE_RACE = date(2027, 6, 27)


def test_extended_season_plan():
    plan = generate_plan(START, JUNE_RACE, date(2026, 10, 29), HALF, eased_weeks=(8,), comeback_week=9)
    assert len(plan) == 35 * 7 and plan[-1].date == JUNE_RACE and plan[-1].kind == "race"
    by_date = {w.date: w for w in plan}
    feb = by_date[date(2027, 2, 21)]
    assert (feb.kind, feb.test_distance_km, feb.steps[0]["zone"], feb.week) == ("race", 21.0975, "H", 17)
    assert by_date[date(2027, 2, 20)].title == "Shakeout 3 km + strides"
    assert by_date[date(2027, 1, 31)].kind == "recovery"  # the cancelled race is gone
    assert by_date[date(2027, 4, 25)].kind == "recovery"  # the old marathon date is a normal day now
    tests = [(w.date, w.title) for w in plan if w.kind == "test" and w.date > date(2027, 1, 1)]
    assert tests == [(date(2027, 1, 12), "10K time trial"), (date(2027, 3, 23), "10K time trial"),
                     (date(2027, 4, 24), "Half marathon time trial"), (date(2027, 5, 18), "10K time trial")]
    weekly = defaultdict(float)
    for w in plan:
        weekly[w.week] += w.planned_km
    assert max(weekly.values()) <= 73 and max(w.planned_km for w in plan if w.kind == "long") == 32
    assert all(w.date.weekday() in (0, 2, 4) for w in plan if w.kind == "rest" and 12 <= w.week <= 18)
    # Five run days from week 19 (an easy Wednesday); race week stays at four.
    runs = defaultdict(int)
    for w in plan:
        runs[w.week] += w.kind != "rest"
    assert all(runs[k] == 5 for k in range(19, 35)) and runs[18] == 4 and runs[35] == 4
    assert all(w.date.weekday() in (0, 4) for w in plan if w.kind == "rest" and 19 <= w.week <= 34)
    assert by_date[date(2027, 3, 3)].title == "Easy 6 km" and by_date[date(2027, 3, 3)].shoe == PEGASUS
    # Weeks 1-11 are the same as before (the comeback included), so history and the ramp stay put.
    old = generate_plan(START, RACE, date(2026, 10, 29), HALF, eased_weeks=(8,), comeback_week=9)
    assert [(w.date, w.title) for w in plan if w.week <= 11] == [(w.date, w.title) for w in old if w.week <= 11]


def test_revision_6_extends_a_december_install(tmp_path, monkeypatch):
    import json as _json
    from app import db
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "season.db")
    db.init_db()
    rev5 = generate_plan(START, RACE, date(2026, 10, 29), HALF, JAN_HALF, eased_weeks=(8,), comeback_week=9)
    with db.connect() as conn:  # rewind to how revision 5 left it: 26 weeks, Jan 31 race
        conn.execute("DELETE FROM workouts WHERE date > '2027-04-25'")
        db.set_setting(conn, "plan_revision", 5)
        db.set_setting(conn, "race_day", "2027-04-25")
        db.set_setting(conn, "half_race_2", "2027-01-31")
        db.set_setting(conn, "comeback_week", 9)
        db.set_setting(conn, "eased_weeks", [8])
        for w in rev5:
            conn.execute("UPDATE workouts SET title=?, kind=?, steps=?, planned_km=?, test_distance_km=? "
                         "WHERE date=?", (w.title, w.kind, _json.dumps(w.steps), w.planned_km,
                                          w.test_distance_km, w.date.isoformat()))
        conn.execute("UPDATE workouts SET status='done', actual_km=5.1 WHERE date='2026-12-20'")  # first run back
        db._apply_revisions(conn, today=date(2026, 12, 22))
        rows = {r["date"]: dict(r) for r in conn.execute("SELECT * FROM workouts")}
    assert len(rows) == 35 * 7 and rows["2027-06-27"]["title"] == "MARATHON RACE DAY"
    assert rows["2027-02-21"]["title"] == "HALF MARATHON RACE" and rows["2027-01-31"]["kind"] == "recovery"
    assert rows["2027-04-25"]["kind"] == "recovery" and rows["2027-05-29"]["title"] == "Long run 32 km"
    assert rows["2026-12-20"]["status"] == "done" and rows["2026-12-26"]["title"] == "Long run 14 km"


def test_app_shows_35_weeks(client):
    t = "today=2026-12-22"
    d = client.get(f"/api/dashboard?{t}").json()
    assert d["total_weeks"] == 35 and d["week"] == 9
    assert d["next_race"] == {"date": "2027-02-21", "label": "Half", "days": 61}
    assert client.get(f"/api/week?week=35&{t}").json()["workouts"][6]["title"] == "MARATHON RACE DAY"
    assert len(client.get(f"/api/heatmap?{t}").json()["days"]) == 245


def test_race_card_names_the_next_test(client):
    h = client.get("/api/progress?today=2026-12-22").json()["half"]
    assert h["next_test"] == {"date": "2027-01-12", "title": "10K time trial"}
    assert client.get("/api/progress?today=2027-01-13").json()["half"]["next_test"] is None
