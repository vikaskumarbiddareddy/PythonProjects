"use strict";

const $ = (sel, el = document) => el.querySelector(sel);
const DOW = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const MAGIC = "Magic Speed 5";

const state = { weekShown: null, openDay: null, current: "today" };

function localToday() {
  const d = new Date();
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
}

async function api(path, opts = {}) {
  const sep = path.includes("?") ? "&" : "?";
  let res;
  try {
    res = await fetch(`${path}${sep}today=${localToday()}`, {
      headers: { "Content-Type": "application/json" },
      ...opts,
    });
  } catch {
    throw new Error("App server isn't running. Tap the Marathon shortcut (or run `marathon` in Termux).");
  }
  if (res.status === 401) throw new Error("Signed out. Run `marathon` in Termux to sign back in.");
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Request failed");
  return data;
}

function toast(msg, ms = 2800) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => t.classList.remove("show"), ms);
}

const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

const shortDay = (iso) => `${DOW[(new Date(iso + "T12:00:00").getDay() + 6) % 7]} ${new Date(iso + "T12:00:00").getDate()}`;
const MONTH = (iso) => new Date(iso + "T12:00:00").toLocaleDateString(undefined, { month: "short" });

function weekRange(days) {
  const first = days[0].date, last = days[days.length - 1].date;
  const day = (iso) => new Date(iso + "T12:00:00").getDate();
  return MONTH(first) === MONTH(last)
    ? `${MONTH(first)} ${day(first)} – ${day(last)}`
    : `${MONTH(first)} ${day(first)} – ${MONTH(last)} ${day(last)}`;
}

function fmtDate(iso, opts = { weekday: "short", day: "numeric", month: "short" }) {
  return new Date(iso + "T12:00:00").toLocaleDateString(undefined, opts);
}

/* ---------- workout rendering (shared by Today and Week) ---------- */

function stepLabel(s) {
  const amount = s.km ? `${+s.km.toFixed(2)} km` : `${s.sec >= 60 ? s.sec / 60 + " min" : s.sec + " s"}`;
  const names = { warmup: "Warm-up", cooldown: "Cool-down", recovery: "Jog recovery" };
  if (names[s.type]) return `${names[s.type]} ${amount}`;
  if (s.zone === "R") return `Stride ${amount}`;
  if (!s.zone) return `${amount} hard effort`;
  return `${amount} ${s.zone_name || ""}`.trim();
}

function renderSteps(steps) {
  const total = steps.filter((s) => s.type === "session").length;
  let n = 0;
  return `<ul class="steps">${steps.map((s) => s.type === "session"
    ? `<li class="session"><b>Session ${++n} of ${total}</b><span class="muted">${esc(s.title)}</span></li>`
    : s.type === "repeat"
    ? `<li class="repeat"><div class="rep-head">Repeat ${s.reps}×</div><ul>${s.steps.map(stepLi).join("")}</ul></li>`
    : stepLi(s)).join("")}</ul>`;
}

function stepLi(s) {
  const pace = s.pace ? s.pace : s.zone === "R" ? "fast, relaxed" : s.type === "recovery" ? "easy jog" : !s.zone ? "all out" : "";
  return `<li><span>${esc(stepLabel(s))}</span><span class="pace">${esc(pace)}</span></li>`;
}

function shoeChip(shoe) {
  if (!shoe) return "";
  return `<span class="chip ${shoe === MAGIC ? "fast" : ""}"><span class="dot"></span>${esc(shoe)}</span>`;
}

function statusChip(w) {
  const map = { done: ["✓ Done", "status-done"], partial: ["½ Partial", ""], missed: ["✕ Missed", "status-missed"] };
  const s = w.state === "missed" ? "missed" : w.status;
  return map[s] ? `<span class="chip ${map[s][1]}">${map[s][0]}</span>` : "";
}

function fmtDuration(s) {
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  return (h ? `${h}:${String(m).padStart(2, "0")}` : `${m}`) + `:${String(sec).padStart(2, "0")}`;
}

function actualLine(w) {
  if (w.actual_km == null && !w.actual_time_s) return "";
  const parts = [];
  if (w.actual_km != null) parts.push(`${w.actual_km} km`);
  if (w.actual_time_s) parts.push(fmtDuration(w.actual_time_s));
  if (w.actual_km && w.actual_time_s) parts.push(`${fmtDuration(Math.round(w.actual_time_s / w.actual_km))} /km`);
  if (w.avg_hr) parts.push(`♥ ${w.avg_hr}`);
  return `<div class="actual"><b>${w.garmin_activity_id ? "⌚ From Garmin" : "Logged"}:</b> ${parts.map((p) => `<span>${p}</span>`).join(" · ")}</div>`;
}

function workoutCard(w, { hero = false, garmin = false, pull = false } = {}) {
  const pullButton = pull && w.status === "planned" ? `
    <button class="btn block" data-act="pull">⤵ Do a later workout today</button>
    <div class="pull-panel" hidden></div>` : "";
  if (w.kind === "rest") {
    return `<div class="card ${hero ? "hero" : ""}" data-date="${w.date}"><h2>Rest day</h2>
      <p class="muted">${esc(w.notes || "Recover well.")}</p>${pullButton}</div>`;
  }
  const isTest = Boolean(w.test_distance_km);  // time trials and races: the result updates paces
  return `
  <div class="card ${hero ? "hero" : ""}" data-date="${w.date}">
    <div class="row between wrap">
      <span class="eyebrow">${esc(w.kind === "quality" ? "Workout" : w.kind)} · ${fmtDate(w.date)}</span>
      ${statusChip(w)}
    </div>
    <h2 style="margin-top:6px">${esc(w.title)}</h2>
    <div class="row between" style="margin-top:8px">
      <div class="big-km">${w.planned_km}<small> km</small></div>
      ${shoeChip(w.shoe)}
    </div>
    ${w.moved_from ? `<p class="moved">↔ Moved from ${fmtDate(w.moved_from)}${w.replaced ? ` · replaces ${esc(w.replaced)}` : ""}</p>` : ""}
    ${w.notes ? `<p class="muted small">${esc(w.notes)}</p>` : ""}
    ${w.hr_hint ? `<p class="small muted">♥ ${esc(w.hr_hint)}</p>` : ""}
    ${actualLine(w)}
    ${w.steps.some((s) => s.type === "session") ? `<p class="small muted">Two sessions: do them together or
      split them (e.g. morning and evening). On your watch they're separate workouts.</p>` : ""}
    ${renderSteps(w.steps)}
    <div class="btn-row">
      <button class="btn ${w.status === "done" ? "selected primary" : ""}" data-act="done">✓ Done</button>
      <button class="btn ${w.status === "partial" ? "selected" : ""}" data-act="partial">½ Partial</button>
      <button class="btn ${w.status === "skipped" ? "selected" : ""}" data-act="skipped">✕ Skip</button>
    </div>
    <details ${isTest && w.status !== "done" && w.state !== "future" ? "open" : ""}>
      <summary>${!isTest ? "Add details" : w.kind === "race" ? "Log your race result" : "Log your test result"}</summary>
      <form class="log">
        ${isTest ? `<label class="full">${w.kind === "race" ? "Finish time" : "Test result"} (${w.test_distance_km} km, h:mm:ss)
          <input name="test_time" inputmode="numeric" placeholder="${w.test_distance_km > 10 ? "2:20:00" : "28:30"}"></label>` : ""}
        <label>Distance (km)<input name="actual_km" type="number" step="0.01" inputmode="decimal" value="${w.actual_km ?? ""}"></label>
        <label>Total time<input name="actual_time" inputmode="numeric" placeholder="1:05:00"></label>
        <label>Effort (1–10)<input name="rpe" type="number" min="1" max="10" inputmode="numeric" value="${w.rpe ?? ""}"></label>
        <label>Note<input name="comment" value="${esc(w.comment ?? "")}"></label>
        <button class="btn primary full" style="grid-column:1/-1" data-act="save">Save as done</button>
      </form>
    </details>
    ${garmin && w.state !== "missed" && !["done", "partial"].includes(w.status) ? `
      <button class="btn block" data-act="garmin">${w.garmin_workout_id ? "↻ Re-send to watch" : "⌚ Send to watch"}</button>` : ""}
    ${w.kind !== "race" && w.status === "planned" && w.actual_km == null ? `
      <button class="btn block" data-act="move">↔ Move to another day</button>
      <div class="move-panel" hidden></div>` : ""}
    ${pullButton}
  </div>`;
}

function bindWorkoutCard(root, onChange) {
  root.querySelectorAll(".card[data-date]").forEach((card) => {
    const day = card.dataset.date;
    card.addEventListener("click", async (e) => {
      const btn = e.target.closest("[data-act]");
      if (!btn) return;
      e.preventDefault();
      const act = btn.dataset.act;
      try {
        if (act === "move") {
          await showMoveOptions(card, day);
          return;
        } else if (act === "pull") {
          await showPullOptions(card);
          return;
        } else if (act === "pull-to") {
          const r = await api(`/api/workouts/${btn.dataset.from}/move`, { method: "POST",
            body: JSON.stringify({ to: day, mode: btn.dataset.mode }) });
          const msg = [btn.dataset.mode === "add" ? "Added to today" : "Moved to today", r.warning, r.garmin_error]
            .filter(Boolean).join(". ");
          toast(msg, r.warning || r.garmin_error ? 7000 : 2800);
        } else if (act === "move-to") {
          const r = await api(`/api/workouts/${day}/move`, { method: "POST",
            body: JSON.stringify({ to: btn.dataset.to, mode: btn.dataset.mode }) });
          const verb = { add: "Added to", push: "Moved (and pushed the rest along) to" }[btn.dataset.mode] || "Moved to";
          const msg = [`${verb} ${fmtDate(btn.dataset.to)}`, r.warning, r.garmin_error].filter(Boolean).join(". ");
          toast(msg, r.warning || r.garmin_error ? 7000 : 2800);
          state.openDay = btn.dataset.to;
        } else if (act === "garmin") {
          btn.disabled = true;
          btn.textContent = "Sending…";
          await api("/api/garmin/push", { method: "POST", body: JSON.stringify({ date: day }) });
          toast("Sent to Garmin — sync your watch");
        } else if (act === "save") {
          const f = new FormData(card.querySelector("form"));
          const body = { status: "done" };
          for (const [k, v] of f.entries()) if (v !== "") body[k] = k === "actual_km" || k === "rpe" ? Number(v) : v;
          await api(`/api/workouts/${day}/log`, { method: "POST", body: JSON.stringify(body) });
          toast(body.test_time ? "Result saved — paces updated" : "Saved");
        } else {
          const current = card.querySelector(`[data-act="${act}"]`).classList.contains("selected");
          const status = current ? "planned" : act;
          await api(`/api/workouts/${day}/log`, { method: "POST", body: JSON.stringify({ status }) });
          toast(status === "done" ? "Nice work! 🔥" : status === "planned" ? "Cleared" : "Logged");
        }
        onChange();
      } catch (err) {
        toast(err.message);
        btn.disabled = false;
        if (act === "garmin") btn.textContent = "⌚ Send to watch";
      }
    });
  });
}

const MODE_LABEL = { add: "＋ Add", replace: "Replace", push: "Push ⟶", swap: "Swap" };
const MODE_HELP = `<p class="small muted">On a day that already has a run —
  <b>Add</b>: do both that day as one session. <b>Replace</b>: that run is skipped (week total drops).
  <b>Push</b>: that run moves to the next day, and so on until a rest day. <b>Swap</b>: the two runs trade days.</p>`;

// Buttons for one target day. act/attrs say what a tap does (move this card's workout there,
// or pull that workout here).
function modeButtons(kind, modes, act, attrs) {
  if (kind === "rest") return `<button class="btn primary" data-act="${act}" ${attrs} data-mode="swap">Move here</button>`;
  return modes.map((m) => `<button class="btn" data-act="${act}" ${attrs} data-mode="${m}">${MODE_LABEL[m]}</button>`).join("");
}

async function showMoveOptions(card, day) {
  const panel = card.querySelector(".move-panel");
  if (!panel.hidden) { panel.hidden = true; return; }
  const { options } = await api(`/api/workouts/${day}/move-options`);
  panel.innerHTML = !options.length
    ? `<p class="muted small">No free day in the next 7 days.</p>`
    : `<p class="small muted">Move to a day in the next 7 days:</p>` + options.map((o) => `
      <div class="move-opt">
        <div><b>${fmtDate(o.date)}</b>${o.other_week ? ` <span class="chip">next week</span>` : ""}
          <div class="muted small">${o.kind === "rest" ? "Rest day" : esc(o.title)}</div></div>
        <div class="mode-btns">${modeButtons(o.kind, o.modes, "move-to", `data-to="${o.date}"`)}</div>
      </div>`).join("") +
      (options.some((o) => o.kind !== "rest") ? MODE_HELP : "") +
      (options.some((o) => o.other_week)
        ? `<p class="small muted">Moving into next week moves its distance there too.</p>` : "");
  panel.hidden = false;
}

async function showPullOptions(card) {
  const panel = card.querySelector(".pull-panel");
  if (!panel.hidden) { panel.hidden = true; return; }
  const { today_kind, options } = await api("/api/pull-options");
  panel.innerHTML = !options.length
    ? `<p class="muted small">No later workouts in the next 3 weeks.</p>`
    : `<p class="small muted">Bring a later workout to today:</p>` + options.map((o) => `
      <div class="move-opt">
        <div><b>${fmtDate(o.date)}</b> <span class="chip">W${o.week}</span>
          <div class="muted small">${esc(o.title)}${o.planned_km ? ` · ${o.planned_km} km` : ""}</div></div>
        <div class="mode-btns">${today_kind === "rest"
          ? `<button class="btn primary" data-act="pull-to" data-from="${o.date}" data-mode="swap">Do today</button>`
          : modeButtons("run", ["add", "replace", "push", "swap"], "pull-to", `data-from="${o.date}"`)}</div>
      </div>`).join("") + (today_kind !== "rest" ? MODE_HELP.replace("On a day that already has a run", "Today already has a run") : "");
  panel.hidden = false;
}

function todayBanners(d) {
  if (d.late_run) {
    const l = d.late_run;
    return `<div class="card banner">
      <p>⌚ Garmin found a <b>${l.km} km</b> run on ${fmtDate(l.day)}, a rest day.
        Count it as <b>${fmtDate(l.missed)}'s ${esc(l.title)}</b>?</p>
      <div class="row" style="gap:8px"><button class="btn primary" data-banner="late-accept">Yes, count it</button>
        <button class="btn" data-banner="late-dismiss">No</button></div></div>`;
  }
  if (d.missed) {
    const m = d.missed;
    return `<div class="card banner">
      <p>⚠️ You missed <b>${fmtDate(m.date)}'s ${esc(m.title)}</b>${m.planned_km ? ` (${m.planned_km} km)` : ""}.</p>
      ${m.mode === "replace" ? `<p class="small muted">Today's ${esc(m.today_title)} will be skipped.</p>` : ""}
      <button class="btn primary" data-banner="do-missed" data-from="${m.date}" data-mode="${m.mode}">
        Do it today instead${m.mode === "replace" ? ` of ${esc(m.today_title)}` : ""}</button></div>`;
  }
  return "";
}

function bindBanners(el, today) {
  el.querySelectorAll("[data-banner]").forEach((b) => b.addEventListener("click", async () => {
    try {
      if (b.dataset.banner === "late-accept") {
        await api("/api/late-run/accept", { method: "POST" });
        toast("Counted. Nice work! 🔥");
      } else if (b.dataset.banner === "late-dismiss") {
        await api("/api/late-run/dismiss", { method: "POST" });
      } else {
        const r = await api(`/api/workouts/${b.dataset.from}/move`, { method: "POST",
          body: JSON.stringify({ to: today, mode: b.dataset.mode }) });
        const msg = ["Moved to today", r.warning, r.garmin_error].filter(Boolean).join(". ");
        toast(msg, r.warning || r.garmin_error ? 7000 : 2800);
      }
      refresh();
    } catch (err) { toast(err.message); }
  }));
}

/* ---------- Today ---------- */

async function renderToday() {
  const d = await api("/api/dashboard");
  const race = d.next_race;
  const countdown = !race ? "" : race.days === 0 ? ` · 🏁 ${race.label} today!` : ` · 🏁 ${race.label} in ${race.days}d`;
  $("#topWeek").textContent = `Week ${d.week}/${d.total_weeks}${countdown}`;
  $("#topTitle").textContent = fmtDate(d.today, { weekday: "long", day: "numeric", month: "long" });
  $("#streakPill span").textContent = d.streaks.current_days;

  const el = $("#view-today");
  if (!d.workout) {
    el.innerHTML = `<div class="card"><h2>No workout today</h2><p class="muted">Your plan runs from week 1 to race day.</p></div>`;
    return;
  }
  el.innerHTML = `
    ${todayBanners(d)}
    ${workoutCard(d.workout, { hero: true, garmin: d.garmin_configured, pull: true })}
    ${d.tomorrow ? `<div class="card"><div class="eyebrow">Tomorrow</div>
      <div class="row between" style="margin-top:4px"><h3>${esc(d.tomorrow.title)}</h3>
      <span class="muted small">${d.tomorrow.planned_km ? d.tomorrow.planned_km + " km" : ""}</span></div>
      ${d.tomorrow.shoe ? `<div style="margin-top:8px">${shoeChip(d.tomorrow.shoe)}</div>` : ""}</div>` : ""}
    <div class="stats">
      <div class="stat"><div class="v">${d.streaks.runs_done}/${d.streaks.runs_due}</div><div class="l">Runs completed</div></div>
      <div class="stat"><div class="v">${d.predicted_marathon}</div><div class="l">Predicted marathon</div></div>
    </div>`;
  bindBanners(el, d.today);
  bindWorkoutCard(el, refresh);
}

/* ---------- Week ---------- */

async function renderWeek() {
  const q = state.weekShown ? `?week=${state.weekShown}` : "";
  const d = await api(`/api/week${q}`);
  state.weekShown = d.week;
  const today = localToday();
  const dash = await api("/api/dashboard");
  const pct = d.planned_km ? Math.min(100, (d.done_km / d.planned_km) * 100) : 0;

  const el = $("#view-week");
  el.innerHTML = `
    <div class="week-nav">
      <button class="btn" data-nav="-1" ${d.week <= 1 ? "disabled" : ""} aria-label="Previous week">‹</button>
      <div style="text-align:center"><h2>Week ${d.week} · ${weekRange(d.workouts)}</h2><div class="muted small">${esc(d.phase)}</div></div>
      <button class="btn" data-nav="1" ${d.week >= d.total_weeks ? "disabled" : ""} aria-label="Next week">›</button>
    </div>
    <div class="card">
      <div class="row between small"><span>${d.done_km} of ${d.planned_km} km</span><span class="muted">${Math.round(d.completion * 100)}% of runs</span></div>
      <div class="bar" style="margin-top:8px"><span style="width:${pct}%"></span></div>
    </div>
    <div class="card" style="padding:4px 16px">
      ${d.workouts.map((w, i) => {
        const icon = { done: "✓", partial: "½", missed: "✕" }[w.state] || (w.kind === "rest" ? "" : "○");
        const open = state.openDay === w.date;
        return `
        <div class="day ${w.kind === "rest" ? "rest" : ""} ${w.date === today ? "is-today" : ""}" data-day="${w.date}">
          <div class="dow"><span>${DOW[i]}</span><b>${new Date(w.date + "T12:00:00").getDate()}</b><span class="mon">${MONTH(w.date)}</span></div>
          <div class="info"><div class="t">${esc(w.title)}</div>
            ${w.shoe ? `<div class="muted small">${esc(w.shoe)}</div>` : ""}
            ${w.moved_to ? `<div class="moved small">→ moved to ${shortDay(w.moved_to)}</div>` : ""}
            ${w.moved_from ? `<div class="moved small">↔ from ${shortDay(w.moved_from)}${w.replaced ? ` · replaces ${esc(w.replaced)}` : ""}</div>` : ""}</div>
          <div class="km">${w.planned_km ? w.planned_km + " km" : ""}</div>
          <div class="state-icon ${w.state}">${icon}</div>
        </div>
        ${open && w.kind !== "rest" ? `<div class="day-detail">${workoutCard(w, { garmin: dash.garmin_configured })}</div>` : ""}`;
      }).join("")}
    </div>
    ${d.workouts.some((w) => w.original) ? `<button class="btn block" id="undoMoves">↺ Undo this week's moves</button>` : ""}
    ${dash.garmin_configured ? `
      <button class="btn primary block" id="pushWeek">⌚ Send this week to watch</button>
      <button class="btn block" id="syncGarmin">↻ Get finished runs from Garmin</button>` : ""}`;

  el.querySelectorAll("[data-nav]").forEach((b) => b.addEventListener("click", () => {
    state.weekShown += Number(b.dataset.nav);
    state.openDay = null;
    renderWeek().catch((e) => toast(e.message));
  }));
  el.querySelectorAll(".day").forEach((row) => row.addEventListener("click", () => {
    state.openDay = state.openDay === row.dataset.day ? null : row.dataset.day;
    renderWeek().catch((e) => toast(e.message));
  }));
  const um = $("#undoMoves", el);
  if (um) um.addEventListener("click", async () => {
    if (!confirm("Put this week's moved workouts back on their original days? Days in other weeks that were part of the same moves are restored too.")) return;
    try {
      const r = await api(`/api/weeks/${d.week}/undo-moves`, { method: "POST" });
      toast(r.garmin_error || "Week restored", r.garmin_error ? 7000 : 2800);
      state.openDay = null;
      refresh();
    } catch (err) { toast(err.message); }
  });
  const pw = $("#pushWeek", el);
  if (pw) pw.addEventListener("click", async () => {
    pw.disabled = true;
    pw.textContent = "Sending…";
    try {
      const r = await api("/api/garmin/push", { method: "POST", body: JSON.stringify({ week: d.week }) });
      toast(`Sent ${r.pushed.length} workouts — sync your watch`);
    } catch (e) { toast(e.message); }
    renderWeek();
  });
  const sg = $("#syncGarmin", el);
  if (sg) sg.addEventListener("click", async () => {
    sg.disabled = true;
    sg.textContent = "Syncing…";
    try { await garminSync(true); } catch (e) { toast(e.message); }
    refresh();
  });
  bindWorkoutCard(el, refresh);
}

/* ---------- Streaks / heatmap ---------- */

const STATE_LABEL = { done: "Done", partial: "Partial", rest: "Rest day", missed: "Missed", today: "Today — pending", future: "Upcoming" };

async function renderStreaks() {
  const d = await api("/api/heatmap");
  const s = d.streaks;
  const months = calendarMonths(d.days);
  const thisMonth = localToday().slice(0, 7);
  let current = months.findIndex((m) => m.key === (state.calMonth || thisMonth));
  if (current < 0) current = thisMonth < months[0].key ? 0 : months.length - 1;
  const el = $("#view-streaks");
  el.innerHTML = `
    <div class="stats">
      <div class="stat"><div class="v">🔥 ${s.current_days}</div><div class="l">Current streak (days)</div></div>
      <div class="stat"><div class="v">${s.longest_days}</div><div class="l">Longest streak (days)</div></div>
      <div class="stat"><div class="v">${s.perfect_weeks}</div><div class="l">Perfect weeks in a row</div></div>
      <div class="stat"><div class="v">${s.runs_due ? Math.round((s.runs_done / s.runs_due) * 100) : 100}%</div><div class="l">Runs completed</div></div>
    </div>
    <div class="card">
      <div class="cal-head">
        <button class="btn" id="calPrev" aria-label="Previous month">‹</button>
        <div style="text-align:center"><h3 id="calTitle"></h3><div class="small muted" id="calSummary"></div></div>
        <button class="btn" id="calNext" aria-label="Next month">›</button>
      </div>
      <div class="cal-dows">${DOW.map((n) => `<span>${n[0]}</span>`).join("")}</div>
      <div class="cal-scroller" id="calScroller">
        ${months.map((m) => `
          <div class="cal-month" role="grid" aria-label="${m.label}">
            ${Array.from({ length: m.lead }, () => `<span class="cal-blank"></span>`).join("")}
            ${m.cells.map(({ c, i }) => `<button class="cal-day ${c.state}" data-i="${i}"
                aria-label="${fmtDate(c.date)}: ${esc(c.title)} — ${STATE_LABEL[c.state]}">${Number(c.date.slice(8))}</button>`).join("")}
          </div>`).join("")}
      </div>
      <input type="range" id="calSlider" class="cal-slider" min="0" max="${months.length - 1}" step="1"
        aria-label="Month" value="${current}">
      <div class="row between small muted"><span>${months[0].short}</span><span>${months[months.length - 1].short}</span></div>
      <div class="legend">
        <span><i style="background:var(--hm-done)"></i>Done</span>
        <span><i style="background:var(--hm-partial)"></i>Partial</span>
        <span><i style="background:var(--hm-rest)"></i>Rest</span>
        <span><i style="box-shadow:inset 0 0 0 1.5px var(--critical)"></i>Missed</span>
        <span><i style="box-shadow:inset 0 0 0 1px var(--border)"></i>Upcoming</span>
      </div>
      <div class="hm-tip muted" id="hmTip">Swipe or slide between months. Tap a day to see it. Rest days keep your streak alive.</div>
    </div>`;

  const scroller = $("#calScroller", el), slider = $("#calSlider", el);
  // scroll: "smooth"/"auto" moves the strip there; "none" only updates the labels (used while swiping,
  // so a swipe or a smooth scroll in progress is never redirected).
  const showMonth = (idx, scroll) => {
    idx = Math.max(0, Math.min(months.length - 1, idx));
    state.calMonth = months[idx].key;
    slider.value = idx;
    $("#calTitle").textContent = months[idx].label;
    $("#calSummary").textContent = months[idx].summary;
    $("#calPrev").disabled = idx === 0;
    $("#calNext").disabled = idx === months.length - 1;
    const left = idx * scroller.clientWidth;
    if (scroll !== "none" && Math.abs(scroller.scrollLeft - left) > 2) scroller.scrollTo({ left, behavior: scroll });
  };
  let ticking = false;
  scroller.addEventListener("scroll", () => {
    if (ticking) return;
    ticking = true;
    requestAnimationFrame(() => {
      ticking = false;
      const idx = Math.round(scroller.scrollLeft / scroller.clientWidth);
      if (months[idx] && months[idx].key !== state.calMonth) showMonth(idx, "none");
    });
  });
  slider.addEventListener("input", () => showMonth(Number(slider.value), "smooth"));
  $("#calPrev").addEventListener("click", () => showMonth(Number(slider.value) - 1, "smooth"));
  $("#calNext").addEventListener("click", () => showMonth(Number(slider.value) + 1, "smooth"));
  showMonth(current, "auto");

  el.querySelectorAll(".cal-day").forEach((cell) => cell.addEventListener("click", () => {
    el.querySelectorAll(".cal-day.sel").forEach((c) => c.classList.remove("sel"));
    cell.classList.add("sel");
    const c = d.days[cell.dataset.i];
    $("#hmTip").innerHTML = `<b>${fmtDate(c.date)}</b> · Week ${c.week}<br>${esc(c.title)}${c.km ? ` · ${c.km} km` : ""} — <b>${STATE_LABEL[c.state]}</b>`;
  }));
}

// The plan's days grouped by calendar month, each with the blank cells before its 1st (weeks start Monday).
function calendarMonths(days) {
  const months = [];
  days.forEach((c, i) => {
    const key = c.date.slice(0, 7);
    let m = months[months.length - 1];
    if (!m || m.key !== key) {
      const first = new Date(key + "-01T12:00:00");
      m = { key, cells: [], lead: (first.getDay() + 6) % 7,
            label: first.toLocaleDateString(undefined, { month: "long", year: "numeric" }),
            short: first.toLocaleDateString(undefined, { month: "short", year: "numeric" }) };
      months.push(m);
    }
    m.cells.push({ c, i });
  });
  for (const m of months) {
    // A plan that starts mid-month gets blanks for the earlier days too.
    m.lead += Number(m.cells[0].c.date.slice(8)) - 1;
    const runs = m.cells.filter(({ c }) => c.state !== "rest" && c.state !== "future");
    const done = runs.filter(({ c }) => c.state === "done" || c.state === "partial");
    const km = done.reduce((t, { c }) => t + (c.km || 0), 0);
    m.summary = runs.length ? `${done.length} of ${runs.length} runs · ${Math.round(km)} km` : "Upcoming";
  }
  return months;
}

/* ---------- Progress ---------- */

async function renderProgress() {
  const d = await api("/api/progress");
  const el = $("#view-progress");
  const h = d.half;
  el.innerHTML = `
    ${h && h.days >= 0 ? `
    <div class="card hero">
      <div class="eyebrow">🏁 Half marathon · ${fmtDate(h.date)} · ${h.days === 0 ? "today" : `${h.days} days`}</div>
      <div class="row between" style="margin-top:4px;align-items:baseline">
        <div class="hero-time">${h.goal}</div><div class="muted">${h.goal_pace} /km</div>
      </div>
      <div class="muted small">Race goal · current fitness predicts <b>${h.predicted}</b></div>
      <div class="goal-grid">
        ${h.options.map((o) => `
          <button class="btn goal-opt ${o.time === h.goal ? "selected primary" : ""}" data-goal="${o.time}">
            <span class="g-label">${o.label}${o.label === h.recommended ? " ★" : ""}</span>
            <b>${o.time.replace(/:00$/, "")}</b>
            <span class="g-sub">${o.pace}/km · 5K ${o.five_k}</span>
          </button>`).join("")}
      </div>
      <p class="small muted" style="margin-bottom:0">★ fits your current fitness.${h.next_test
        ? ` Your ${esc(h.next_test.title.replace(/ time trial$/, " test"))} on ${fmtDate(h.next_test.date, { day: "numeric", month: "short" })} updates it;`
        : ""}
        "5K" shows the test time each goal needs. Changing the goal updates every half-pace workout. Re-send the week to your watch afterwards.</p>
    </div>` : ""}

    <div class="card ${h && h.days >= 0 ? "" : "hero"}">
      <div class="eyebrow">Predicted marathon today</div>
      <div class="hero-time">${d.predicted_marathon}</div>
      <div class="muted small">Half marathon equivalent ${d.predicted_half} · fitness (VDOT) ${d.vdot}</div>
      <div class="goal-bar" aria-label="Progress toward goal"><span style="width:${Math.min(100, d.goal_progress * 100)}%"></span></div>
      <div class="row between small"><span class="muted">Start</span><span><b>${Math.round(d.goal_progress * 100)}%</b> of the way to <b>${d.goal}</b> (VDOT ${d.goal_vdot})</span></div>
      <p class="small muted" style="margin-bottom:0">
        ${d.bonus > 0 ? `Your paces are <b>+${d.bonus} VDOT</b> faster than your last test because you kept up with training. ` : ""}
        ${d.next_bonus_in ? `Complete ${d.next_bonus_in} more full week${d.next_bonus_in > 1 ? "s" : ""} (90%+ of runs) to speed your paces up again.` : "Maximum consistency bonus reached — your next test sets new paces."}
      </p>
    </div>

    <div class="card" id="weightCard"></div>

    <div class="card">
      <h3>Your training paces</h3>
      <table style="margin-top:8px"><thead><tr><th>Zone</th><th>Pace /km</th></tr></thead><tbody>
        ${d.zones.map((z) => `<tr><td>${z.name}</td><td>${z.fast} – ${z.slow}</td></tr>`).join("")}
      </tbody></table>
    </div>

    <div class="card">
      <div class="row between"><h3>Heart rate</h3>
        <form id="hrForm" class="row" style="gap:6px">
          <label class="small muted row" style="gap:6px">Max
            <input name="max_hr" type="number" min="140" max="230" inputmode="numeric" value="${d.max_hr}" style="width:72px;padding:6px 8px"></label>
          <button class="btn" style="min-height:36px;padding:6px 10px">Save</button>
        </form>
      </div>
      <table style="margin-top:8px"><thead><tr><th>Zone</th><th>bpm</th></tr></thead><tbody>
        ${d.hr_zones.map((z) => `<tr><td>${z.name}</td><td>${z.low} – ${z.high}</td></tr>`).join("")}
      </tbody></table>
      <p class="small muted" style="margin-bottom:0">Estimated from age 36. If Garmin shows a measured max
        (Settings → User Settings → Heart Rate Zones), enter it above.</p>
    </div>

    <div class="card">
      <h3>Shoes</h3>
      ${d.shoes.map((s) => `
        <div style="margin-top:12px">
          <div class="row between small"><span>${shoeChip(s.name)}</span><span class="muted">${s.km} / ${s.retire_km} km</span></div>
          <div class="bar" style="margin-top:6px"><span style="width:${Math.min(100, (s.km / s.retire_km) * 100)}%;${s.name === MAGIC ? "background:var(--shoe-fast)" : ""}"></span></div>
        </div>`).join("")}
    </div>

    <div class="card">
      <h3>🏁 Races &amp; PRs</h3>
      ${d.races.prs.length ? `<div class="pr-grid">${d.races.prs.map((p) => `
        <div class="pr"><div class="l">${esc(p.distance)}</div><div class="v">${p.time}</div>
          <div class="l">${fmtDate(p.date, { day: "numeric", month: "short", year: "2-digit" })}</div></div>`).join("")}</div>` : ""}
      <ul class="race-list">${d.races.results.map((r) => `
        <li class="${r.kind === "estimate" ? "estimate" : ""}">
          <div class="row between">
            <b>${esc(r.name)}</b>
            <span class="race-time">${r.time}</span>
          </div>
          <div class="row between small muted wrap">
            <span>${fmtDate(r.date, { day: "numeric", month: "short", year: "numeric" })} · ${esc(r.distance)} ·
              ${r.kind === "race" ? "🏁 Race" : r.kind === "test" ? "⏱ Time trial" : "Estimate"}</span>
            <span>${r.pace} /km${r.avg_hr ? ` · ♥ ${r.avg_hr}` : ""} · VDOT ${r.vdot}</span>
          </div>
          ${r.is_pr || r.faster_by_s != null || r.manual ? `<div class="row small" style="gap:8px;margin-top:4px">
            ${r.is_pr ? `<span class="chip pr-chip">🏆 PR</span>` : ""}
            ${r.faster_by_s > 0 ? `<span class="muted">${fmtDuration(r.faster_by_s)} faster than your previous ${esc(r.distance)}</span>`
              : r.faster_by_s != null && r.faster_by_s < 0 ? `<span class="muted">${fmtDuration(-r.faster_by_s)} off your best</span>` : ""}
            ${r.manual ? `<button class="btn link-btn" data-del-race="${r.id}" aria-label="Remove">Remove</button>` : ""}
          </div>` : ""}
        </li>`).join("")}</ul>
      <details><summary>Add another race</summary>
        <form class="log" id="fitForm" style="margin-top:10px">
          <label class="full">Name (optional)<input name="name" maxlength="60" placeholder="City 10K"></label>
          <label>Distance<select name="distance_km">
            <option value="5">5K</option><option value="10">10K</option>
            <option value="21.0975">Half</option><option value="42.195">Marathon</option>
            <option value="other">Other…</option></select></label>
          <label>Other distance (km)<input name="other_km" type="number" step="0.01" inputmode="decimal" placeholder="15"></label>
          <label>Date<input name="date" type="date" value="${localToday()}" max="${localToday()}" required></label>
          <label>Time<input name="time" placeholder="28:30" inputmode="numeric" required></label>
          <button class="btn primary" style="grid-column:1/-1">Add race</button>
        </form>
        <p class="small muted">Races in your plan are listed automatically when you log their result.</p>
      </details>
    </div>

    <div class="card">
      <h3>Backup</h3>
      <p class="muted small">Your training log lives only on this phone. Save a backup now and then
        (e.g. to Google Drive). Backups never include your Garmin login.</p>
      <div class="row" style="gap:8px">
        <a class="btn primary" style="flex:1;text-align:center;text-decoration:none" href="/api/backup?today=${localToday()}" download>⬇ Save backup</a>
        <label class="btn" style="flex:1;text-align:center">⬆ Restore<input type="file" id="restoreFile" accept="application/json,.json" hidden></label>
      </div>
    </div>`;

  renderWeight();

  el.querySelectorAll("[data-goal]").forEach((b) => b.addEventListener("click", async () => {
    try {
      await api("/api/half-goal", { method: "POST", body: JSON.stringify({ time: b.dataset.goal }) });
      toast(`Race goal ${b.dataset.goal.replace(/:00$/, "")}: half-pace workouts updated`);
      renderProgress();
    } catch (err) { toast(err.message); }
  }));
  $("#hrForm", el).addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/api/max-hr", { method: "POST", body: JSON.stringify({ max_hr: Number(new FormData(e.target).get("max_hr")) }) });
      toast("Max heart rate saved");
      renderProgress();
    } catch (err) { toast(err.message); }
  });

  $("#restoreFile", el).addEventListener("change", async (e) => {
    const file = e.target.files[0];
    e.target.value = "";
    if (!file || !confirm(`Replace ALL training data on this phone with "${file.name}"?`)) return;
    try {
      await api("/api/restore", { method: "POST", body: await file.text() });
      toast("Backup restored");
      refresh();
    } catch (err) { toast(err.message === "Request failed" ? "That file isn't a valid backup" : err.message); }
  });

  $("#fitForm", el).addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = new FormData(e.target);
    const km = f.get("distance_km") === "other" ? Number(f.get("other_km")) : Number(f.get("distance_km"));
    if (!km) { toast("Enter the race distance"); return; }
    try {
      await api("/api/fitness", { method: "POST", body: JSON.stringify({
        date: f.get("date"), distance_km: km, time: f.get("time"), name: f.get("name") || null }) });
      toast("Race added — paces updated");
      renderProgress();
    } catch (err) { toast(err.message); }
  });
  el.querySelectorAll("[data-del-race]").forEach((b) => b.addEventListener("click", async () => {
    if (!confirm("Remove this race from your list?")) return;
    try {
      await api(`/api/fitness/${b.dataset.delRace}`, { method: "DELETE" });
      renderProgress();
    } catch (err) { toast(err.message); }
  }));
}

/* ---------- Weight ---------- */

function weightChart(entries) {
  if (entries.length < 2) return `<p class="muted small">Add a couple of weigh-ins to see your trend.</p>`;
  const W = 340, H = 140, padL = 34, padR = 8, padT = 10, padB = 22;
  const t = entries.map((e) => new Date(e.date + "T12:00:00").getTime());
  const kg = entries.map((e) => e.kg);
  let lo = Math.min(...kg), hi = Math.max(...kg);
  const pad = Math.max(0.5, (hi - lo) * 0.15);
  lo = Math.floor((lo - pad) * 2) / 2; hi = Math.ceil((hi + pad) * 2) / 2;
  const t0 = t[0], t1 = t[t.length - 1];
  const x = (v) => padL + ((v - t0) / (t1 - t0)) * (W - padL - padR);
  const y = (v) => padT + (1 - (v - lo) / (hi - lo)) * (H - padT - padB);
  const pts = entries.map((e, i) => [x(t[i]), y(e.kg)]);
  const path = pts.map(([px, py], i) => `${i ? "L" : "M"}${px.toFixed(1)},${py.toFixed(1)}`).join("");
  const mid = (lo + hi) / 2;
  const short = (iso) => fmtDate(iso, { day: "numeric", month: "short" });
  return `
    <svg class="wchart" viewBox="0 0 ${W} ${H}" role="img" aria-label="Weight trend from ${short(entries[0].date)} to ${short(entries.at(-1).date)}">
      ${[hi, mid, lo].map((v) => `<line x1="${padL}" x2="${W - padR}" y1="${y(v)}" y2="${y(v)}" class="grid"/>
        <text x="${padL - 6}" y="${y(v) + 4}" text-anchor="end">${v.toFixed(1)}</text>`).join("")}
      <text x="${padL}" y="${H - 4}">${short(entries[0].date)}</text>
      <text x="${W - padR}" y="${H - 4}" text-anchor="end">${short(entries.at(-1).date)}</text>
      <path d="${path}" class="line"/>
      ${pts.map(([px, py], i) => `<circle cx="${px}" cy="${py}" r="${entries.length > 30 ? 2.5 : 4}" class="pt" data-i="${i}"/>`).join("")}
      ${pts.map(([px], i) => {
        const left = i ? (pts[i - 1][0] + px) / 2 : padL, right = i < pts.length - 1 ? (pts[i + 1][0] + px) / 2 : W - padR;
        return `<rect x="${left}" y="0" width="${right - left}" height="${H}" class="hit" data-i="${i}"/>`;
      }).join("")}
    </svg>
    <div class="hm-tip muted small" id="wTip">Tap the chart to see a weigh-in.</div>`;
}

async function renderWeight() {
  const el = $("#weightCard");
  if (!el) return;
  const d = await api("/api/weight");
  const change = d.change_kg == null ? "" :
    `<span class="muted small">${d.change_kg > 0 ? "+" : ""}${d.change_kg} kg since ${fmtDate(d.entries[0].date, { day: "numeric", month: "short" })}</span>`;
  el.innerHTML = `
    <div class="row between"><h3>Weight</h3>${change}</div>
    ${d.latest ? `<div class="big-km" style="margin-top:4px">${d.latest.kg}<small> kg · ${fmtDate(d.latest.date, { day: "numeric", month: "short" })}</small></div>` : ""}
    ${weightChart(d.entries)}
    <form class="inline" id="weightForm" style="margin-top:12px">
      <label>Weight (kg)<input name="kg" type="number" step="0.1" min="20" max="300" inputmode="decimal" required></label>
      <label>Date<input name="date" type="date" value="${localToday()}" max="${localToday()}" required></label>
      <button class="btn primary">Save</button>
    </form>
    ${state.garmin ? `<label class="small muted row" style="margin-top:8px"><input type="checkbox" name="to_garmin" form="weightForm" checked style="width:auto"> Also save to Garmin Connect</label>` : ""}
    ${d.entries.length ? `<details><summary>All weigh-ins (${d.entries.length})</summary>
      <table style="margin-top:8px"><tbody>${d.entries.slice().reverse().map((e) => `
        <tr><td>${fmtDate(e.date)}</td><td>${e.kg} kg</td>
        <td style="text-align:right"><button class="btn" style="min-height:32px;padding:4px 10px" data-del="${e.id}" aria-label="Delete">✕</button></td></tr>`).join("")}
      </tbody></table></details>` : ""}`;

  el.querySelectorAll(".wchart .hit").forEach((r) => r.addEventListener("click", () => {
    const e = d.entries[r.dataset.i];
    el.querySelectorAll(".wchart .pt").forEach((c) => c.classList.toggle("sel", c.dataset.i === r.dataset.i));
    $("#wTip").innerHTML = `<b>${fmtDate(e.date)}</b> · ${e.kg} kg${e.note ? ` · ${esc(e.note)}` : ""}`;
  }));
  el.querySelectorAll("[data-del]").forEach((b) => b.addEventListener("click", async () => {
    await api(`/api/weight/${b.dataset.del}`, { method: "DELETE" });
    renderWeight();
  }));
  $("#weightForm").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const f = new FormData(ev.target);
    try {
      const r = await api("/api/weight", { method: "POST", body: JSON.stringify({
        kg: Number(f.get("kg")), date: f.get("date"), to_garmin: f.get("to_garmin") === "on" }) });
      toast(r.garmin_saved === true ? "Saved here and in Garmin" : r.garmin_saved === false ? "Saved here (Garmin didn't accept it)" : "Weight saved");
      renderWeight();
    } catch (err) { toast(err.message); }
  });
}

/* ---------- shell ---------- */

const RENDER = { today: renderToday, week: renderWeek, streaks: renderStreaks, progress: renderProgress };

function show(view) {
  state.current = view;
  document.querySelectorAll(".view").forEach((v) => v.classList.toggle("active", v.id === `view-${view}`));
  document.querySelectorAll(".tabbar button").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
  RENDER[view]().catch((e) => toast(e.message));
}

async function garminSync(force = false) {
  const r = await api(`/api/garmin/sync${force ? "?force=true" : ""}`, { method: "POST" });
  if (r.updated.length) toast(`⌚ ${r.updated.length} run${r.updated.length > 1 ? "s" : ""} synced from Garmin`);
  else if (force) toast(r.unplanned.length ? "No new planned runs (extra runs on rest days ignored)" : "Up to date with Garmin");
  return r.updated.length > 0;
}

async function autoSync() {
  if (!state.garmin) return;
  try { if (await garminSync()) refresh(); } catch (e) { /* stay quiet on background sync */ }
}

function refresh() {
  RENDER[state.current]().catch((e) => toast(e.message));
  if (state.current !== "today") api("/api/dashboard").then((d) => { $("#streakPill span").textContent = d.streaks.current_days; });
}

document.querySelectorAll(".tabbar button").forEach((b) => b.addEventListener("click", () => show(b.dataset.view)));
document.addEventListener("visibilitychange", () => { if (!document.hidden) { refresh(); autoSync(); } });
show("today");
api("/api/dashboard").then((d) => { state.garmin = d.garmin_configured; autoSync(); }).catch(() => {});
if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
