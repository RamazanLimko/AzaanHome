/* AzaanHome – alarm screen: list of alarms and the alarm editor (touch screen and browsers on the LAN). */
(() => {
  "use strict";

  const UI = window.AzaanUI;
  const { h, api, section, field, button, filePicker, statusLine, showError, confirmBox, ensureAuth } = UI;
  const toast = UI.toast;
  const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  const KEY_NAMES = {
    fajr: "Fajr", custom_fajr: "Custom Fajr", sunrise: "Sunrise", dhuhr: "Dhuhr",
    jumuah: "Jumu'ah", asr: "Asr", maghrib: "Maghrib", isha: "Isha",
  };
  const NEW_ALARM = {
    label: "Alarm", enabled: true, kind: "clock", time: "06:00", anchor: "fajr", direction: "before", minutes: 15,
    repeat: "once", days: [], date: null, sound: "", volume: 80, fade_in_seconds: 20, snooze_minutes: 9,
    auto_stop_minutes: 10, skip_next: false,
  };

  const root = document.getElementById("alarms");
  let alarms = [], meta = null, labels = {};
  let editing = null, original = null; // draft alarm and its JSON when the editor opened
  let mode = "alarms"; // "alarms" | "timer" | "stopwatch"
  let viewTimer = null;
  const sw = { running: false, startedAt: 0, elapsed: 0, laps: [] }; // stopwatch, client side
  let panel, header;

  const clone = (o) => JSON.parse(JSON.stringify(o));
  const strip = (a) => { const c = clone(a); delete c.next; delete c.summary; return c; };
  const dirty = () => editing && JSON.stringify(strip(editing)) !== original;
  const pad = (n) => String(n).padStart(2, "0");
  const fmtMinutes = (m) => (m >= 60 ? `${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60} min` : ""}` : `${m} min`);
  const prayerName = (key) => labels[key] || KEY_NAMES[key] || key;

  const { toggle, stepper, slider, segmented, select, textInput } = UI.kit({ changed: () => changed(), render: () => render() });

  // ================================================================= open / close

  async function open() {
    if (!(await ensureAuth())) return;
    try {
      await load();
    } catch (e) {
      showError(e);
      return;
    }
    editing = null;
    build();
    root.hidden = false;
    document.body.classList.add("settings-open");
    clearInterval(viewTimer);
    viewTimer = setInterval(viewTick, 200);
  }

  async function load() {
    const [list, m, settings] = await Promise.all([api("GET", "/api/alarms"), api("GET", "/api/meta"), api("GET", "/api/settings")]);
    alarms = list;
    meta = m;
    timerCfg = settings.timer || null;
    labels = Object.fromEntries(Object.entries(settings.prayers).map(([k, p]) => [k, p.label]));
    for (const a of m.alarm_anchors || []) labels[a.key] = a.label;
  }

  // opened from another screen (the calendar): edit one alarm, then go back there
  let returnTo = null;
  async function openEditor(id, preset, onDone) {
    await open();
    if (root.hidden) return;
    returnTo = onDone || (() => {});
    root.classList.add("on-top");
    const a = id ? alarms.find((x) => x.id === id) : null;
    edit(a || null);
    if (!a && preset) {
      Object.assign(editing, preset);
      if (preset.date) onceMode = "date";
      original = JSON.stringify(editing);
      render(true);
    }
  }

  // after saving, deleting or "back": return to the screen that opened the editor
  function finishReturn() {
    if (!returnTo) return false;
    const done = returnTo;
    returnTo = null;
    editing = null;
    close();
    done();
    return true;
  }

  async function close() {
    if (editing && dirty() && !(await confirmBox("Discard changes?", "This alarm has not been saved.", "Discard", "danger"))) return;
    returnTo = null;
    root.classList.remove("on-top");
    root.hidden = true;
    root.replaceChildren();
    editing = null;
    clearInterval(viewTimer);
    document.body.classList.remove("settings-open");
    if (window.azaanKeyboard) window.azaanKeyboard.hide();
  }

  // ================================================================= layout

  function build() {
    header = h("header", { class: "s-top" });
    panel = h("div", { class: "s-panel a-panel" });
    root.replaceChildren(header, h("div", { class: "a-body" }, panel));
    render(true);
  }

  function renderHeader() {
    if (editing) {
      header.replaceChildren(
        h("button", { type: "button", class: "s-back", onclick: backToList }, returnTo ? "‹ Calendar" : "‹ Alarms"),
        h("h2", {}, editing.id ? "Edit alarm" : "New alarm"),
        h("button", { type: "button", class: "s-btn primary s-save", onclick: saveAlarm }, "Save"));
    } else {
      header.replaceChildren(
        h("button", { type: "button", class: "s-back", onclick: close }, "‹ Home"),
        h("h2", {}, { alarms: "Alarms", timer: "Timer", stopwatch: "Stopwatch" }[mode]),
        ...(mode === "alarms" ? [h("button", { type: "button", class: "s-btn primary", onclick: () => edit(null) }, "+ New alarm")] : []));
    }
  }

  function render(resetScroll) {
    const scroll = resetScroll ? 0 : panel.scrollTop;
    renderHeader();
    const content = editing ? renderEditor()
      : [modeTabs(), ...[].concat({ alarms: renderList, timer: renderTimer, stopwatch: renderStopwatch }[mode]())];
    panel.replaceChildren(...content);
    panel.scrollTop = scroll;
  }

  function changed() {
    if (editing) schedulePreview();
  }

  // ================================================================= list

  function whenText(a) {
    if (a.kind === "clock") return a.time;
    return `${fmtMinutes(a.minutes)} ${a.direction} ${prayerName(a.anchor)}`;
  }

  function nextText(a) {
    if (!a.enabled) return "Off";
    const n = a.next || [];
    if (!n.length) return a.repeat === "once" ? "Already rung" : "No time in the next days";
    if (n[0].skipped) return `Skipping ${n[0].day} ${n[0].time}` + (n[1] ? ` · then ${n[1].day} ${n[1].time}` : "");
    return `${n[0].day} ${n[0].time}`;
  }

  function renderList() {
    if (!alarms.length) {
      return [section(null, null,
        h("div", { class: "a-empty" },
          h("p", {}, "No alarms yet."),
          h("p", { class: "s-hint" }, "Alarms can ring at a clock time or a number of minutes before or after a prayer."),
          button("+ New alarm", () => edit(null), "primary")))];
    }
    const sorted = [...alarms].sort((x, y) => {
      const nx = x.enabled && x.next && x.next[0] ? x.next[0].at : "9";
      const ny = y.enabled && y.next && y.next[0] ? y.next[0].at : "9";
      return nx.localeCompare(ny);
    });
    return sorted.map((a) => {
      const big = a.kind === "clock" ? a.time : (a.next && a.next[0] ? a.next[0].time : "–");
      const t = toggle(() => a.enabled, async (v) => {
        a.enabled = v;
        try {
          Object.assign(a, await api("PUT", `/api/alarms/${a.id}`, strip(a)));
          toast(v ? `Alarm on · ${nextText(a)}` : "Alarm off");
        } catch (e) { a.enabled = !v; showError(e); }
        render();
      }, { rerender: false });
      return h("div", { class: `a-card${a.enabled ? "" : " off"}` },
        h("button", { type: "button", class: "a-main", onclick: () => edit(a) },
          h("div", { class: "a-time" }, big),
          h("div", { class: "a-lines" },
            h("div", { class: "a-label", dir: "auto" }, a.label),
            h("div", { class: "a-sub" }, [a.kind === "prayer" ? `${whenText(a)} · ${a.summary}` : a.summary,
              `♪ ${soundLabel(a.sound)}`].join(" · ")),
            h("div", { class: "a-next" }, nextText(a)))),
        h("div", { class: "a-toggle" }, t));
    });
  }

  // ================================================================= editor

  function edit(a) {
    editing = a ? strip(a) : clone(NEW_ALARM);
    if (!a) {
      const alarmSound = meta.sounds.find((f) => /alarm/i.test(f.stem) || /alarm/i.test(f.label || "")) || meta.sounds[0];
      editing.sound = alarmSound ? alarmSound.name : "alarm";
    }
    // a saved once-alarm always has a date (the server resolves "next time" to one)
    onceMode = a && a.repeat === "once" && a.date ? "date" : "next";
    original = JSON.stringify(editing);
    render(true);
  }

  async function backToList() {
    if (dirty() && !(await confirmBox("Discard changes?", "This alarm has not been saved.", "Discard", "danger"))) return;
    editing = null;
    if (finishReturn()) return;
    render(true);
  }

  async function saveAlarm() {
    try {
      const body = strip(editing);
      if (body.repeat === "once" && onceMode === "next") body.date = null;
      if (editing.id) await api("PUT", `/api/alarms/${editing.id}`, body);
      else await api("POST", "/api/alarms", body);
      await load();
      const saved = editing.id ? alarms.find((x) => x.id === editing.id) : alarms[alarms.length - 1];
      toast(saved ? `Saved · ${nextText(saved)}` : "Alarm saved");
      editing = null;
      if (finishReturn()) return;
      render(true);
    } catch (e) {
      showError(e);
    }
  }

  async function deleteAlarm() {
    if (!(await confirmBox("Delete alarm?", editing.label, "Delete", "danger"))) return;
    try {
      await api("DELETE", `/api/alarms/${editing.id}`);
      await load();
      editing = null;
      toast("Alarm deleted");
      if (finishReturn()) return;
      render(true);
    } catch (e) { showError(e); }
  }

  // live preview of the next ring times
  let previewEl = null, previewTimer = null, onceMode = "next";
  function schedulePreview() {
    clearTimeout(previewTimer);
    previewTimer = setTimeout(updatePreview, 250);
  }
  async function updatePreview() {
    if (!previewEl || !editing) return;
    const body = strip(editing);
    if (body.repeat === "once" && onceMode === "next") body.date = null;
    try {
      const r = await api("POST", "/api/alarms/preview", body);
      if (r.errors.length) previewEl.replaceChildren(statusLine("error", r.errors.join(" · ")));
      else if (!r.next.length) previewEl.replaceChildren(statusLine("warning", "This alarm will not ring in the next days."));
      else {
        const parts = r.next.map((n) => `${n.skipped ? "skipped: " : ""}${n.day} ${n.time}`);
        previewEl.replaceChildren(statusLine("ok", `Rings ${parts.join(", then ")}`));
      }
    } catch (e) { previewEl.replaceChildren(statusLine("error", e.message)); }
  }

  function renderEditor() {
    const a = editing;
    previewEl = h("div", {}, statusLine("muted", "…"));
    schedulePreview();
    const out = [];

    out.push(section(null, null,
      field("Label", textInput(() => a.label, (v) => (a.label = v))),
      previewEl));

    // ---- when
    const setTime = (H, M) => { a.time = `${pad(H)}:${pad(M)}`; };
    const whenSection = [
      field("Rings at", segmented([["clock", "Clock time"], ["prayer", "Prayer time"]], () => a.kind, (v) => (a.kind = v))),
    ];
    if (a.kind === "clock") {
      whenSection.push(field("Time", h("div", { class: "a-timepick" },
        stepper(() => Number(a.time.slice(0, 2)), (v) => setTime(v, Number(a.time.slice(3))), { min: 0, max: 23, wrap: true, format: pad }),
        h("span", { class: "a-colon" }, ":"),
        stepper(() => Number(a.time.slice(3)), (v) => setTime(Number(a.time.slice(0, 2)), v), { min: 0, max: 59, wrap: true, format: pad })),
      ));
    } else {
      whenSection.push(
        field("Prayer / time", segmented((meta.alarm_anchors || []).map((x) => [x.key, x.label]), () => a.anchor, (v) => (a.anchor = v), { rerender: false })),
        field("Before / after", segmented([["before", "Before"], ["after", "After"]], () => a.direction, (v) => (a.direction = v), { rerender: false })),
        field("Minutes", stepper(() => a.minutes, (v) => (a.minutes = v), { min: 0, max: 720, format: fmtMinutes })),
        a.anchor === "jumuah" ? statusLine("muted", "Jumu'ah exists on Fridays only.") : null,
        a.anchor === "custom_fajr" ? statusLine("muted", "Rings only on days when the custom Fajr time is valid.") : null);
    }
    out.push(section("When", a.kind === "prayer" ? "Recalculated every day from that day's prayer times." : null, ...whenSection));

    // ---- repeat
    const rep = [field("Repeat", segmented([["once", "Once"], ["days", "On weekdays"]], () => a.repeat, (v) => {
      a.repeat = v;
      if (v === "days" && !a.days.length) a.days = [0, 1, 2, 3, 4, 5, 6];
    }))];
    if (a.repeat === "once") {
      rep.push(field("Day", segmented([["next", "Next time"], ["date", "On a date"]], () => onceMode, (v) => {
        onceMode = v;
        if (v === "date" && !a.date) a.date = new Date().toISOString().slice(0, 10);
      })));
      if (onceMode === "date") {
        const d = h("input", { type: "date", class: "s-input s-time", value: a.date || "" });
        d.addEventListener("change", () => { a.date = d.value || null; changed(); });
        rep.push(field("Date", d, a.kind === "prayer" ? "Date of the prayer" : null));
      }
    } else {
      const chips = h("div", { class: "a-days" }, DAYS.map((name, i) => {
        const b = h("button", { type: "button", class: "a-day", "aria-pressed": String(a.days.includes(i)) }, name);
        b.addEventListener("click", () => {
          a.days = a.days.includes(i) ? a.days.filter((x) => x !== i) : [...a.days, i].sort();
          b.setAttribute("aria-pressed", String(a.days.includes(i)));
          changed();
        });
        return b;
      }));
      const quick = (label, days) => button(label, () => { a.days = days; render(); schedulePreview(); });
      rep.push(chips, h("div", { class: "s-row-wrap" },
        quick("Every day", [0, 1, 2, 3, 4, 5, 6]), quick("Mon–Fri", [0, 1, 2, 3, 4]), quick("Weekend", [5, 6])));
      rep.push(field("Skip next time", toggle(() => a.skip_next, (v) => (a.skip_next = v), { rerender: false }),
        "Skips one occurrence, then rings normally"));
    }
    out.push(section("Repeat", null, ...rep));

    // ---- sound
    const opts = meta.sounds.map((f) => [f.name, f.label || f.name]); // value = file id, text = display name
    const match = meta.sounds.find((f) => f.name === a.sound || f.stem === a.sound);
    if (a.sound && !match) opts.unshift([a.sound, `${a.sound} (missing)`]);
    out.push(section("Sound", meta.sounds.length ? null : "Upload a sound first (any mp3/ogg/wav file).",
      field("Sound", h("div", { class: "s-row-wrap" },
        select(opts.length ? opts : [["", "No sounds – upload one"]], () => (match ? match.name : a.sound), (v) => (a.sound = v)),
        filePicker("Upload…", meta.audio_extensions.join(","), async (f) => {
          const up = await api("POST", `/api/files/sounds?filename=${encodeURIComponent(f.name)}`, f);
          meta = await api("GET", "/api/meta");
          a.sound = up.id;
          toast(`Uploaded ${up.label}`);
          render();
        }))),
      field("Volume", slider(() => a.volume, (v) => (a.volume = v))),
      field("", h("div", { class: "s-row-wrap" },
        button("▶ Test", () => api("POST", "/api/audio/test", { kind: "sound", file: a.sound, volume: a.volume })),
        button("■ Stop", () => api("POST", "/api/audio/stop")))),
      field("Gradual increase", stepper(() => a.fade_in_seconds, (v) => (a.fade_in_seconds = v),
        { min: 0, max: 120, step: 5, format: (v) => (v ? `${v} s` : "off") })),
      field("Snooze", stepper(() => a.snooze_minutes, (v) => (a.snooze_minutes = v), { min: 1, max: 30, format: (v) => `${v} min` })),
      field("Stop automatically after", stepper(() => a.auto_stop_minutes, (v) => (a.auto_stop_minutes = v),
        { min: 1, max: 60, format: (v) => `${v} min` }))));

    if (a.id) out.push(h("div", { class: "s-row-wrap a-delete" }, button("Delete alarm", deleteAlarm, "danger")));
    return out;
  }

  // ================================================================= tabs: alarms / timer / stopwatch

  function modeTabs() {
    const wrap = h("div", { class: "s-seg a-modes", role: "tablist" });
    for (const [id, label] of [["alarms", "Alarms"], ["timer", "Timer"], ["stopwatch", "Stopwatch"]]) {
      wrap.append(h("button", { type: "button", role: "tab", "aria-checked": String(mode === id),
        onclick: () => { mode = id; render(true); } }, label));
    }
    return wrap;
  }

  const fmtClock = (sec) => {
    sec = Math.max(0, Math.floor(sec));
    const hh = Math.floor(sec / 3600), mm = Math.floor((sec % 3600) / 60), ss = sec % 60;
    return hh ? `${hh}:${pad(mm)}:${pad(ss)}` : `${pad(mm)}:${pad(ss)}`;
  };
  const fmtWatch = (ms) => {
    const t = Math.floor(ms / 100), tenths = t % 10, s = Math.floor(t / 10);
    return `${fmtClock(s)}.${tenths}`;
  };

  // Display name for a sound reference (file id or stem); missing files keep their reference.
  function soundLabel(ref) {
    if (!ref) return "no sound";
    const f = (meta.sounds || []).find((x) => x.name === ref) || (meta.sounds || []).find((x) => x.stem === ref);
    return f ? f.label || f.name : `${ref} (missing)`;
  }

  let timerRunningShown = null;
  let timerCfg = null;
  function viewTick() {
    if (root.hidden || editing) return;
    if (mode === "timer") {
      const t = window.azaanState && window.azaanState.alarms && window.azaanState.alarms.timer;
      if (!!t !== timerRunningShown) { render(); return; }
      const out = panel.querySelector(".a-big");
      if (t && out) out.textContent = fmtClock(t.seconds_left);
    } else if (mode === "stopwatch") {
      const out = panel.querySelector(".a-big");
      if (out) out.textContent = fmtWatch(sw.elapsed + (sw.running ? performance.now() - sw.startedAt : 0));
    }
  }

  let timerMin = 5, timerSec = 0, timerLabel = "Timer";
  async function startTimer(seconds) {
    try {
      window.azaanState = await api("POST", "/api/timer", { seconds, label: timerLabel || "Timer" });
      render();
    } catch (e) { showError(e); }
  }

  function renderTimer() {
    const t = window.azaanState && window.azaanState.alarms && window.azaanState.alarms.timer;
    timerRunningShown = !!t;
    if (t) {
      return section(null, null,
        h("div", { class: "a-big" }, fmtClock(t.seconds_left)),
        h("div", { class: "a-big-sub", dir: "auto" }, `${t.label} · rings at ${t.ends}`),
        h("div", { class: "s-row-wrap a-center" }, button("Cancel timer", async () => {
          window.azaanState = await api("DELETE", "/api/timer");
          render();
        }, "danger")));
    }
    const presets = h("div", { class: "a-presets" }, [1, 3, 5, 10, 15, 20, 30, 60].map((m) =>
      button(m === 60 ? "1 h" : `${m} min`, () => startTimer(m * 60))));
    const { stepper: st, textInput: ti } = UI.kit({});
    return [
      section("Quick start", "Rings with the timer sound below when the time is up. It keeps running when you leave this screen.", presets),
      section("Custom", null,
        field("Minutes", st(() => timerMin, (v) => (timerMin = v), { min: 0, max: 240 })),
        field("Seconds", st(() => timerSec, (v) => (timerSec = v), { min: 0, max: 55, step: 5 })),
        field("Label", ti(() => timerLabel, (v) => (timerLabel = v))),
        h("div", { class: "s-row-wrap" }, button("Start", () => {
          const total = timerMin * 60 + timerSec;
          if (total <= 0) { toast("Set a time first"); return; }
          return startTimer(total);
        }, "primary"))),
      section("Timer sound", "Used for every timer until you change it.",
        field("Sound", h("span", { dir: "auto" }, timerCfg && timerCfg.sound
          ? soundLabel(timerCfg.sound)
          : (meta.timer_auto_sound ? `Automatic (${soundLabel(meta.timer_auto_sound)})` : "Automatic"))),
        timerCfg ? field("Volume", h("span", {}, `${timerCfg.volume}% · stops after ${timerCfg.auto_stop_minutes} min`)) : null,
        h("div", { class: "s-row-wrap" }, button("Change…", async () => {
          await close();
          if (root.hidden && window.AzaanSettings) window.AzaanSettings.open("audio");
        }))),
    ];
  }

  function renderStopwatch() {
    const elapsed = () => sw.elapsed + (sw.running ? performance.now() - sw.startedAt : 0);
    const toggleRun = () => {
      if (sw.running) { sw.elapsed = elapsed(); sw.running = false; } else { sw.startedAt = performance.now(); sw.running = true; }
      render();
    };
    const laps = sw.laps.map((ms, i) => h("div", { class: "s-log-row" },
      h("time", {}, `Lap ${sw.laps.length - i}`), h("span", {}, fmtWatch(ms))));
    return section(null, "Runs on this screen only.",
      h("div", { class: "a-big" }, fmtWatch(elapsed())),
      h("div", { class: "s-row-wrap a-center" },
        button(sw.running ? "Pause" : (sw.elapsed ? "Continue" : "Start"), toggleRun, "primary"),
        sw.running ? button("Lap", () => { sw.laps.unshift(elapsed()); render(); }) : null,
        !sw.running && sw.elapsed ? button("Reset", () => { sw.elapsed = 0; sw.laps = []; render(); }) : null),
      laps.length ? h("div", { class: "s-log" }, laps) : null);
  }

  window.AzaanAlarms = { open, openEditor, close, isOpen: () => !root.hidden };
})();
