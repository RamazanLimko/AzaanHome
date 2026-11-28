/* AzaanHome – home screen client. Receives one state snapshot per second over a WebSocket. */
(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const params = new URLSearchParams(location.search);
  if (params.has("kiosk")) {
    document.documentElement.classList.add("kiosk");
    document.addEventListener("contextmenu", (e) => e.preventDefault());
  }
  if (params.get("theme")) document.documentElement.dataset.theme = params.get("theme");

  const BELL = '<svg viewBox="0 0 24 24"><path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.9 1.9 0 0 0 3.4 0"/></svg>';
  const BELL_OFF = '<svg viewBox="0 0 24 24"><path d="M8.7 3A6 6 0 0 1 18 8a21 21 0 0 0 .6 5M17 17H3s3-2 3-9a4.7 4.7 0 0 1 .3-1.7"/><path d="M10.3 21a1.9 1.9 0 0 0 3.4 0M2 2l20 20"/></svg>';
  const PLAY = '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="10"/><path d="M10 8.5v7l6-3.5z"/></svg>';
  const EXTRA = new Set(["sunrise"]);

  // Weather icons (24×24, stroked like the other icons); sun/moon gold, drops blue, lightning amber.
  const W_SUN = '<g class="w-sun"><circle cx="12" cy="12" r="4"/><path d="M12 2.5v2M12 19.5v2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M2.5 12h2M19.5 12h2M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4"/></g>';
  const W_MOON = '<g class="w-sun"><path d="M19.5 14.6A8 8 0 0 1 9.4 4.5a8 8 0 1 0 10.1 10.1z"/></g>';
  const W_SUN_SMALL = '<g class="w-sun"><circle cx="8.5" cy="8.5" r="3"/><path d="M8.5 2.6v1.3M2.6 8.5h1.3M4.3 4.3l.9.9M12.7 4.3l-.9.9M4.3 12.7l.9-.9"/></g>';
  const W_MOON_SMALL = '<g class="w-sun"><path d="M13 9.6A5 5 0 0 1 6.9 3.5a5 5 0 1 0 6.1 6.1z"/></g>';
  const W_CLOUD = '<path d="M6.5 19h11a4 4 0 0 0 .4-7.98 6 6 0 0 0-11.6 1.1A3.5 3.5 0 0 0 6.5 19z"/>';
  const W_CLOUD_SIDE = '<path d="M9 20.5h8.6a3.4 3.4 0 0 0 .3-6.8 5 5 0 0 0-9.6.8A3 3 0 0 0 9 20.5z"/>';
  const W_CLOUD_TOP = '<path d="M6.5 15h11a3.6 3.6 0 0 0 .3-7.2 5.5 5.5 0 0 0-10.6 1A3.1 3.1 0 0 0 6.5 15z"/>';
  const W_ICONS = {
    "clear-day": W_SUN,
    "clear-night": W_MOON,
    "partly-day": W_SUN_SMALL + W_CLOUD_SIDE,
    "partly-night": W_MOON_SMALL + W_CLOUD_SIDE,
    cloudy: W_CLOUD,
    fog: '<path d="M6.5 11h11M4 14.5h16M6.5 18h11"/><path d="M8 7.5a4.5 4.5 0 0 1 8.4 0"/>',
    drizzle: W_CLOUD_TOP + '<g class="w-drop"><path d="M8.5 18v.6M12.5 19v.6M16.5 18v.6M10.5 21.4v.6M14.5 21.4v.6"/></g>',
    rain: W_CLOUD_TOP + '<g class="w-drop"><path d="M8.5 17.5l-1 3.5M12.5 17.5l-1 3.5M16.5 17.5l-1 3.5"/></g>',
    showers: W_SUN_SMALL + '<path d="M9 16.5h8.6a3.4 3.4 0 0 0 .3-6.8 5 5 0 0 0-9.6.8A3 3 0 0 0 9 16.5z"/>' + '<g class="w-drop"><path d="M11 18.5l-.8 3M15 18.5l-.8 3M19 18.5l-.8 3"/></g>',
    freezing: W_CLOUD_TOP + '<g class="w-drop"><path d="M8.5 17.5l-1 3.5M16.5 17.5l-1 3.5"/></g><path d="M12 18v4M10.3 19l3.4 2M13.7 19l-3.4 2"/>',
    snow: W_CLOUD_TOP + '<path d="M8 18.5h.01M12 18.5h.01M16 18.5h.01M10 21.5h.01M14 21.5h.01" class="w-flake"/>',
    thunder: W_CLOUD_TOP + '<g class="w-bolt"><path d="M12.8 15l-2.6 3.6h3.4l-2.4 3.9"/></g>',
  };
  const wIcon = (name) => `<svg viewBox="0 0 24 24">${W_ICONS[name] || W_CLOUD}</svg>`;
  const deg = (t) => (t === null || t === undefined ? "--°" : `${Math.round(t)}°`);
  const FORBIDDEN = { after_sunrise: "after sunrise", before_dhuhr: "before Dhuhr (zenith)", before_maghrib: "before Maghrib" };

  function duration(sec) {
    sec = Math.max(0, Math.floor(sec));
    const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
    const mm = String(m).padStart(2, "0"), ss = String(s).padStart(2, "0");
    return h > 0 ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
  }

  function setText(el, text) {
    if (el.textContent !== text) el.textContent = text;
  }

  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  }

  // ---------------------------------------------------------------- render

  let lastPrayersKey = "";

  function renderPrayers(state) {
    const entries = state.entries || [];
    const cur = state.current, nxt = state.next;
    const curIdx = entries.findIndex((e) => cur && e.key === cur.key && e.time === cur.time);
    const rows = entries.map((e, i) => {
      const cls = ["row"];
      if (e.azaan) cls.push("azaan");
      if (EXTRA.has(e.key) || e.extra) cls.push("extra");
      if (i === curIdx) cls.push("current");
      else if (nxt && e.key === nxt.key && e.time === nxt.time) cls.push("next");
      else if (curIdx >= 0 && i < curIdx) cls.push("past");
      return { ...e, cls: cls.join(" ") };
    });
    const key = JSON.stringify(rows);
    if (key === lastPrayersKey) return;
    lastPrayersKey = key;
    const ul = $("prayers");
    ul.dataset.count = String(rows.length);
    ul.style.setProperty("--rows", String(Math.max(1, rows.length)));
    ul.replaceChildren(...rows.map((r) => {
      const li = el("li", r.cls);
      const name = el("span", "name", r.label);
      name.dir = "auto";
      const tag = el("span", "tag", r.cls.includes("current") ? "now" : "");
      let bell = el("span", "bell");
      if (!r.extra) {
        bell = el("button", "bell");
        bell.type = "button";
        bell.innerHTML = r.azaan ? BELL : BELL_OFF;
        bell.title = r.azaan ? `Azaan on – tap to mute ${r.label}` : `Azaan off – tap to turn on for ${r.label}`;
        bell.setAttribute("aria-label", bell.title);
        bell.setAttribute("aria-pressed", String(!r.azaan));
        bell.addEventListener("click", (ev) => { ev.stopPropagation(); toggleAzaan(r, bell); });
      }
      // ▶ on the Custom Fajr row: play its azaan now (only between Fajr and Custom Fajr; otherwise disabled)
      let play = el("span", "play");
      if (r.play) {
        play = el("button", "play");
        play.type = "button";
        play.innerHTML = PLAY;
        play.title = r.play.reason;
        play.setAttribute("aria-label", r.play.enabled ? `Play the ${r.label} azaan now` : r.play.reason);
        play.setAttribute("aria-disabled", String(!r.play.enabled));
        play.addEventListener("click", (ev) => { ev.stopPropagation(); playNow(r, play); });
      }
      li.append(name, tag, play, bell, el("span", "time", r.time));
      // tapping the row (not the bell) opens its settings: the prayer's page, or the Extras tab for Imsak, Duha …
      li.title = r.extra ? "Open the settings for the extra times" : `Open the settings for ${r.label}`;
      li.addEventListener("click", (ev) => {
        if (ev.target.closest("button.bell, button.play") || !window.AzaanSettings) return;
        if (r.extra) window.AzaanSettings.open("extras");
        else window.AzaanSettings.open("prayers", r.key);
      });
      return li;
    }));
  }

  // Calendar box next to the weather: the next event (or just the way into the calendar)
  let lastEventKey = "";
  function renderNextEvent(c) {
    const key = JSON.stringify(c || null);
    if (key === lastEventKey) return;
    lastEventKey = key;
    // "Show the next event" off: no bar at all; the calendar is then opened from the icon in the bottom bar
    const show = !c || c.show_next !== false;
    $("next-event").hidden = !show;
    $("open-calendar").hidden = show;
    const n = c && c.next;
    setText($("next-event-title"), n ? n.title : "Calendar");
    setText($("next-event-when"), n ? (n.running ? "Now" : n.when) : (c && c.connected ? "No upcoming events" : "Prayer times by date"));
    $("next-event").style.setProperty("--ev", n && n.color ? n.color : "var(--gold)");
    $("next-event").classList.toggle("has-event", !!n);
  }

  let lastWeatherKey = "";
  function renderWeather(w) {
    const btn = $("weather");
    btn.hidden = !w;
    if (!w) return;
    const key = JSON.stringify(w);
    if (key === lastWeatherKey) return;
    lastWeatherKey = key;
    // the server sends nothing (hidden) when switched off, before the first data, or offline with "hide"
    $("weather-icon").innerHTML = wIcon(w.icon);
    setText($("weather-temp"), deg(w.temperature));
    setText($("weather-sub"), w.offline ? "Forecast" : (w.stale ? `as of ${w.updated}` : w.text));
    btn.classList.toggle("stale", !!w.stale);
    btn.title = w.offline
      ? `${w.location}: offline – forecast for this hour (data from ${w.updated})`
      : `${w.location}: ${w.text}, updated ${w.updated}${w.error ? ` (${w.error})` : ""}`;
  }

  // Forecast: tap the weather box.
  async function openForecast() {
    const UI = window.AzaanUI;
    let f;
    try {
      const r = await fetch("/api/weather");
      f = await r.json();
    } catch {
      UI.showError(new UI.ApiError(["Could not reach the app"]));
      return;
    }
    const h = UI.h;
    let body;
    if (!f.available) {
      body = h("p", { class: "s-hint" }, f.offline || f.error
        ? `No weather available: ${f.error || "offline"}.` : "The weather is being loaded – try again in a moment.");
    } else {
      const c = f.current;
      const icon = (name, cls) => { const s = h("span", { class: `w-icon ${cls || ""}`, "aria-hidden": "true" }); s.innerHTML = wIcon(name); return s; };
      const dayName = (iso, i) => {
        if (i === 0) return "Today";
        if (i === 1) return "Tomorrow";
        const [y, m, d] = iso.split("-").map(Number);
        return new Date(y, m - 1, d).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" });
      };
      const rain = (p) => (p ? h("span", { class: "w-rain" }, `${p}%`) : h("span", { class: "w-rain none" }, ""));
      body = h("div", { class: "w-forecast" },
        f.offline ? h("p", { class: "w-offline" },
          `Offline – showing the forecast from ${f.updated}. "Now" is the forecast for this hour.`) : null,
        h("div", { class: "w-now" },
          icon(c.icon, "big"),
          h("div", {},
            h("div", { class: "w-now-temp" }, deg(c.temperature)),
            h("div", { class: "w-now-text" }, c.text)),
          h("div", { class: "w-now-details" }, // only the values that are known
            c.feels_like != null ? h("div", {}, `Feels like ${deg(c.feels_like)}`) : null,
            c.humidity != null ? h("div", {}, `Humidity ${c.humidity} %`) : null,
            c.wind != null ? h("div", {}, `Wind ${Math.round(c.wind)} km/h`) : null)),
        h("h4", {}, "Next hours"),
        h("div", { class: "w-hours" }, f.hourly.map((x) =>
          h("div", { class: "w-hour" }, h("span", { class: "w-h-time" }, x.time), icon(x.icon), h("span", { class: "w-h-temp" }, deg(x.temperature)), rain(x.precipitation_probability)))),
        h("h4", {}, f.daily.length > 1 ? `Next ${f.daily.length} days` : "Today"),
        h("div", { class: "w-days" }, f.daily.map((x, i) =>
          h("div", { class: "w-day" },
            h("span", { class: "w-d-name" }, dayName(x.date, i)),
            icon(x.icon),
            h("span", { class: "w-d-text" }, x.text),
            rain(x.precipitation_probability),
            h("span", { class: "w-d-temps" }, h("span", { class: "w-min" }, deg(x.min)), " / ", h("span", { class: "w-max" }, deg(x.max)))))),
        h("p", { class: `w-source${f.stale ? " stale" : ""}` },
          `Updated ${f.updated}${f.offline ? " (offline)" : f.stale ? " (no newer data yet)" : ""} · ${f.source}`));
    }
    const done = UI.modal(`Weather · ${f.location}`, body, [["Close", true, "primary"]]);
    const m = [...document.querySelectorAll(".s-modal")].pop();
    if (m) m.classList.add("w-modal");
    await done;
  }
  $("weather").addEventListener("click", openForecast);
  const openCalendar = () => window.AzaanCalendar && window.AzaanCalendar.open();
  $("next-event").addEventListener("click", openCalendar);
  $("dates").addEventListener("click", openCalendar);
  $("open-calendar").addEventListener("click", openCalendar);

  function renderBanners(banners) {
    const box = $("banners");
    const key = JSON.stringify(banners);
    if (box.dataset.key === key) return;
    box.dataset.key = key;
    document.body.dataset.banners = banners.length > 3 ? "many" : String(banners.length);
    box.replaceChildren(...banners.map((b) => {
      const d = el("div", `banner ${b.level}`, b.message);
      d.dir = "auto";
      return d;
    }));
  }

  // Each part is direction-isolated, so an Arabic month name never reorders the numbers around it.
  function renderHijri(state) {
    const p = state.hijri_parts, box = $("hijri");
    if (!p) return setText(box, state.hijri);
    const key = `${p.day}|${p.month}|${p.year}`;
    if (box.dataset.key === key) return;
    box.dataset.key = key;
    const parts = [String(p.day), p.month, String(p.year), "AH"].map((t) => el("bdi", "", t));
    box.replaceChildren(...parts.flatMap((s, i) => (i ? [document.createTextNode(" "), s] : [s])));
  }

  function renderChips(state) {
    const chips = [];
    if (state.iqama) chips.push(["iqama", `Iqama ${state.iqama.label}`, `${state.iqama.time} · ${duration(state.iqama.seconds)}`]);
    if (state.reminder) chips.push(["reminder", `${state.reminder.label}`, `in ${duration(state.reminder.seconds)}`]);
    if (state.forbidden) chips.push(["forbidden", "Forbidden time", `${FORBIDDEN[state.forbidden.key] || ""} · ${duration(state.forbidden.seconds)}`]);
    const alarms = state.alarms || { snoozed: [] };
    for (const s of alarms.snoozed) chips.push(["snoozed", `Snoozed: ${s.label}`, `until ${s.time} ✕`, `/api/alarms/${s.id}/dismiss`]);
    const rc = state.ramadan && state.ramadan.countdown;
    if (rc) chips.push(["ramadan", rc.kind === "iftar" ? "Iftar" : "Imsak", `${rc.time} · in ${duration(rc.seconds)}`]);
    if (alarms.timer) chips.push(["timer", alarms.timer.label, duration(alarms.timer.seconds_left)]);
    if (state.mute) chips.push(["muted", "Azaan muted", `until ${state.mute.day === "Today" ? "" : state.mute.day + " "}${state.mute.until} ✕`, "unmute"]);
    for (const note of state.islamic_days || []) chips.push(["islamic", note, ""]);
    if (state.qibla) chips.push(["qibla", "Qibla", `${state.qibla.bearing}° ${state.qibla.point}`]);
    const box = $("chips");
    const key = JSON.stringify(chips);
    if (box.dataset.key === key) return;
    box.dataset.key = key;
    box.replaceChildren(...chips.map(([cls, title, rest, id]) => {
      const c = el(id ? "button" : "span", `chip ${cls}`);
      const b = el("b", "", title);
      b.dir = "auto";
      c.append(b);
      if (rest) c.append(el("span", "", rest));
      if (id === "unmute") {
        c.type = "button";
        c.title = "Unmute";
        c.addEventListener("click", unmute);
      } else if (id) {
        c.type = "button";
        c.title = "Cancel snooze";
        c.addEventListener("click", () => post(id));
      }
      return c;
    }));
  }

  // The clock fills its column: measure its width in em (font, 12/24 h and AM/PM change it) and let CSS scale it.
  let clockShape = "";
  function fitClock(force) {
    const clock = document.querySelector(".clock");
    const hm = $("clock-hm").textContent;
    if (!clock || !/\d/.test(hm)) return; // not before the first real time ("--:--" is narrower)
    const shape = `${hm.replace(/\d/g, "8")}|${$("clock-ampm").textContent ? 1 : 0}`;
    if (!force && shape === clockShape) return;
    clockShape = shape;
    const size = parseFloat(getComputedStyle(clock).fontSize);
    if (size > 0) document.documentElement.style.setProperty("--clock-w", (clock.scrollWidth / size).toFixed(3));
  }
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(() => fitClock(true));
  window.addEventListener("resize", () => fitClock(true));

  // after an update the server runs a new version: load its page (scripts and styles may have changed)
  let loadedVersion = null;
  function checkVersion(state) {
    if (!state.version) return;
    if (loadedVersion && state.version !== loadedVersion) location.reload();
    loadedVersion = state.version;
  }

  // first start on the touch screen: the setup guide opens by itself (once per page load; closing it = later)
  let setupOffered = false;
  function maybeSetup(state) {
    if (setupOffered || !state.setup_needed || !document.documentElement.classList.contains("kiosk")) return;
    setupOffered = true;
    if (window.AzaanSetup) window.AzaanSetup.open();
  }

  function render(state) {
    checkVersion(state);
    maybeSetup(state);
    $("update-badge").hidden = !state.update_available;
    setText($("clock-hm"), state.clock.hm);
    setText($("clock-s"), state.clock.s);
    setText($("clock-ampm"), state.clock.ampm || "");
    fitClock(false);
    setText($("greg"), state.date);
    renderHijri(state);

    const nxt = state.next;
    if (nxt) {
      setText($("next-name"), nxt.label);
      setText($("next-time"), nxt.time);
      setText($("countdown"), duration(nxt.seconds));
      const cur = state.current;
      const total = cur ? cur.seconds + nxt.seconds : 0;
      $("progress-bar").style.width = total > 0 ? `${(100 * cur.seconds / total).toFixed(2)}%` : "0";
    } else {
      setText($("next-name"), "No prayer times loaded");
      setText($("next-time"), "");
      setText($("countdown"), "--:--");
    }

    renderPrayers(state);
    renderBanners(state.banners || []);
    renderWeather(state.weather);
    renderNextEvent(state.calendar);
    renderChips(state);

    renderAlarms(state);
    renderNight(state);

    const dua = $("dua");
    if (state.dua) setText(dua, state.dua);
    dua.hidden = !state.dua;
    window.azaanState = state;

    // While a sound plays, a large Stop card replaces the countdown card.
    const playing = state.playing;
    if (playing) {
      const what = { azaan: "Azaan", test: "Test", alarm: "Alarm", reminder: "Reminder" }[playing.kind] || "";
      setText($("stop-what"), `${what} · ${playing.label}`);
    }
    $("stop").hidden = !playing;
    document.body.classList.toggle("playing", !!playing);
    $("next-card").hidden = !!playing;
  }

  // Full-screen ringing alarm (not while it is held by the azaan: then the blue banner shows).
  let ringingId = null;
  function renderAlarms(state) {
    const a = state.alarms || { ringing: [], next: null };
    const badge = $("next-alarm");
    if (a.next) {
      setText(badge, a.next.day === "Today" || a.next.day === "Tomorrow" ? a.next.time : `${a.next.day.slice(0, 3)} ${a.next.time}`);
      badge.hidden = false;
      badge.title = `${a.next.label} · ${a.next.day} ${a.next.time}`;
    } else badge.hidden = true;
    const r = a.ringing.find((x) => !x.held);
    const ring = $("ring");
    if (r) {
      ringingId = r.id;
      setText($("ring-time"), state.clock.hm + (state.clock.ampm ? ` ${state.clock.ampm}` : ""));
      setText($("ring-label"), r.label);
      setText($("ring-snooze-min"), `${r.snooze_minutes} min`);
      if (ring.hidden) ring.hidden = false;
    } else if (!ring.hidden) {
      ring.hidden = true;
      ringingId = null;
    }
  }

  // Night mode: dim layer (also catches the first tap, which only wakes the screen) and theme.
  function renderNight(state) {
    const n = state.night || {};
    const d = state.display || { theme: "dark", pattern: true };
    const theme = n.active ? "dark" : (params.get("theme") || d.theme);
    if (document.documentElement.dataset.theme !== theme) document.documentElement.dataset.theme = theme;
    document.documentElement.classList.toggle("no-pattern", !d.pattern);
    document.body.classList.toggle("night", !!n.active);
    const dim = $("dim");
    if (n.dim) {
      dim.style.background = n.hardware ? "transparent" : `rgba(0, 0, 0, ${(0.92 * (100 - n.brightness) / 100).toFixed(2)})`;
      dim.hidden = false;
    } else dim.hidden = true;
  }

  $("dim").addEventListener("pointerdown", (e) => {
    e.preventDefault();
    $("dim").hidden = true;
    post("/api/display/wake");
  });

  // ▶ on the Custom Fajr row. Disabled outside Fajr … Custom Fajr: a tap only explains why.
  async function playNow(r, btn) {
    if (!r.play.enabled) { toast(r.play.reason); return; }
    if (btn.dataset.busy) return;
    btn.dataset.busy = "1";
    try {
      render(await window.AzaanUI.api("POST", "/api/custom_fajr/play"));
      toast(`${r.label}: azaan playing now – it will not play again at ${r.time}`);
    } catch (e) {
      window.AzaanUI.showError(e);
    } finally {
      delete btn.dataset.busy;
    }
  }

  // Bell in a prayer row: azaan on/off for that prayer (needs the PIN from other devices).
  async function toggleAzaan(r, bell) {
    const UI = window.AzaanUI;
    if (bell.disabled) return;
    bell.disabled = true;
    try {
      render(await UI.api("POST", `/api/prayers/${encodeURIComponent(r.key)}/azaan`, { enabled: !r.azaan }));
      toast(r.azaan ? `Azaan off for ${r.label}` : `Azaan on for ${r.label}`);
    } catch (e) {
      if (e.code !== "no_audio") { UI.showError(e); return; }
      const open = await UI.modal(`No azaan for ${r.label}`,
        UI.h("p", {}, `${e.messages[0]} Do you want to open the settings to set it up?`),
        [["No", false], ["Yes", true, "primary"]]);
      if (open && window.AzaanSettings) window.AzaanSettings.open("prayers", r.key);
    } finally {
      bell.disabled = false;
    }
  }

  // Quick mute (needs the PIN from other devices: AzaanUI.api asks for it).
  async function unmute() {
    try {
      render(await window.AzaanUI.api("DELETE", "/api/mute"));
      toast("Azaan unmuted");
    } catch (e) { window.AzaanUI.showError(e); }
  }

  $("mute-btn").addEventListener("click", async () => {
    const UI = window.AzaanUI;
    const muted = window.azaanState && window.azaanState.mute;
    const choice = await UI.modal(muted ? `Azaan muted until ${muted.until}` : "Mute the azaan",
      UI.h("p", {}, "No azaan and no reminders while muted. Alarms still ring."),
      [["Cancel", null], ...(muted ? [["Unmute", "unmute", "primary"]] : []),
        ["1 hour", 60], ["3 hours", 180], ["Rest of today", "midnight", muted ? "" : "primary"]]);
    if (choice === null || choice === undefined || choice === false) return;
    if (choice === "unmute") return unmute();
    try {
      const body = choice === "midnight" ? { until: "midnight" } : { minutes: choice };
      render(await UI.api("POST", "/api/mute", body));
      toast("Azaan muted");
    } catch (e) { UI.showError(e); }
  });

  async function post(url) {
    try {
      const res = await fetch(url, { method: "POST" });
      if (res.ok) render(await res.json());
      else toast("Could not do that");
    } catch {
      toast("Could not reach the app");
    }
  }

  $("ring-snooze").addEventListener("click", () => {
    if (!ringingId) return;
    $("ring").hidden = true;
    post(`/api/alarms/${ringingId}/snooze`);
  });
  $("ring-stop").addEventListener("click", () => {
    if (!ringingId) return;
    $("ring").hidden = true;
    post(`/api/alarms/${ringingId}/dismiss`);
  });

  // ---------------------------------------------------------------- actions

  let toastTimer;
  function toast(msg) {
    const t = $("toast");
    t.textContent = msg;
    t.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => (t.hidden = true), 2500);
  }

  $("stop").addEventListener("click", async () => {
    $("stop").hidden = true;
    $("next-card").hidden = false;
    try {
      const res = await fetch("/api/audio/stop", { method: "POST" });
      if (res.ok) render(await res.json());
    } catch {
      toast("Could not reach the app");
    }
  });

  window.azaanToast = toast;
  $("open-settings").addEventListener("click", () => window.AzaanSettings &&
    window.AzaanSettings.open(window.azaanState && window.azaanState.update_available ? "updates" : undefined));
  $("open-alarms").addEventListener("click", () => window.AzaanAlarms && window.AzaanAlarms.open());

  document.querySelectorAll("[data-soon]").forEach((b) =>
    b.addEventListener("click", () => toast(`${b.dataset.soon}: coming in the next version`)));

  // ---------------------------------------------------------------- connection

  let ws, retry = 0, downTimer;

  function connect() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    ws = new WebSocket(`${proto}://${location.host}/ws`);
    ws.onopen = () => {
      retry = 0;
      clearTimeout(downTimer);
      $("conn").classList.remove("down");
    };
    ws.onmessage = (ev) => {
      try { render(JSON.parse(ev.data)); } catch (e) { console.error(e); }
    };
    ws.onclose = () => {
      clearTimeout(downTimer);
      downTimer = setTimeout(() => $("conn").classList.add("down"), 3000);
      setTimeout(connect, Math.min(10000, 500 * 2 ** retry++));
    };
  }

  // first paint without waiting for the socket
  fetch("/api/state").then((r) => r.json()).then(render).catch(() => {});
  connect();
})();
