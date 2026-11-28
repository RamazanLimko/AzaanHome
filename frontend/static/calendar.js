/* AzaanHome – calendar screen (FullCalendar, vendored in static/vendor/fullcalendar).
   Views: Month, Week, Work week (Mon–Fri), Day. Prayer times are drawn as labelled bands behind the events in the
   week and day views; tapping a day shows its prayer times and events. "Go to date" jumps to any date.
   Every day also shows its Hijri date from /api/hijri: the same method, adjustment and month names as the home
   screen; with "change at Maghrib" the Maghrib band marks where the next Hijri day begins.
   Events come from the calendars on this device (always there; repetition and reminders) and from Google
   Calendar when connected (/api/calendar/*). Alarms are shown as ⏰ entries and open in the alarm editor; an
   event's reminder rings like an alarm. */
(() => {
  "use strict";

  const UI = window.AzaanUI;
  const { h, api, statusLine, showError, modal, ensureAuth, confirmBox } = UI;
  const toast = UI.toast;
  const root = document.getElementById("calendar");
  const VIEWS = [["dayGridMonth", "Month"], ["timeGridWeek", "Week"], ["workWeek", "Work week"], ["timeGridDay", "Day"]];
  const PRAYER_MINUTES = 12; // height of a prayer band in the time grid

  let calendar = null, titleEl = null, titleHijri = null, viewSeg = null;
  let status = null; // /api/calendar/status: connected, calendars (writable …), default calendar
  let prayerCache = new Map(); // "YYYY-MM-DD" -> entries
  let hijriCache = new Map(); // "YYYY-MM-DD" -> {day, month, month_name, year, text, from_maghrib}

  const pad = (n) => String(n).padStart(2, "0");
  const isoDate = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  const clock24 = () => !(window.azaanState && window.azaanState.clock && window.azaanState.clock.ampm);
  const longDate = (d) => d.toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long", year: "numeric" });
  const fmtTime = (d) => d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", hour12: !clock24() });
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch { /* private mode: ignore */ } },
  };

  // ================================================================= data

  async function prayerDays(start, end) {
    const days = await api("GET", `/api/prayer-times?start=${isoDate(start)}&end=${isoDate(end)}`);
    for (const d of days) prayerCache.set(d.date, d.entries);
    return days;
  }

  // Hijri dates (from the server, so they always match the home screen); missing days are loaded in one request
  async function hijriDays(start, end) {
    let missing = false;
    for (let d = new Date(start); d < end; d.setDate(d.getDate() + 1)) if (!hijriCache.has(isoDate(d))) { missing = true; break; }
    if (!missing) return false;
    const days = await api("GET", `/api/hijri?start=${isoDate(start)}&end=${isoDate(end)}`);
    for (const d of days) hijriCache.set(d.date, d);
    return true;
  }
  const hijriOf = (date) => hijriCache.get(isoDate(date));
  // today after Maghrib: the date the home screen shows now (the next Hijri day has begun)
  const evening = (x) => (x && x.from_maghrib && x.date === isoDate(new Date()) && Date.now() >= Date.parse(x.from_maghrib.at)
    ? x.from_maghrib : null);
  const eveningMark = (x) => { const e = evening(x); return e ? h("span", { class: "c-hijri-now" }, ` ☾ ${e.day}`) : null; };
  const maghribNote = (x) => (x && x.from_maghrib ? `From Maghrib (${x.from_maghrib.time}): ${x.from_maghrib.text}` : "");

  // FullCalendar event source: prayer bands (not in the month view)
  const prayerSource = {
    id: "prayers",
    events: async (info, ok, fail) => {
      try {
        const [days] = await Promise.all([prayerDays(info.start, info.end), hijriDays(info.start, info.end).catch(() => false)]);
        ok(days.flatMap((d) => d.entries.map((e) => {
          const start = new Date(e.at);
          return {
            id: `p-${d.date}-${e.key}`, start, end: new Date(start.getTime() + PRAYER_MINUTES * 60000),
            display: "background", classNames: ["fc-prayer"],
            extendedProps: { prayer: true, key: e.key, label: e.label, time: e.time, date: d.date },
          };
        })));
      } catch (e) { fail(e); }
    },
  };

  // alarms (also prayer-relative ones) as small ⏰ entries; a tap opens the alarm editor
  const ALARM_MINUTES = 15;
  const alarmSource = {
    id: "alarms",
    events: async (info, ok) => {
      try {
        const list = await api("GET", `/api/calendar/alarms?start=${encodeURIComponent(info.startStr)}&end=${encodeURIComponent(info.endStr)}`);
        ok(list.map((a) => {
          const start = new Date(a.at);
          return { id: `a-${a.id}-${a.at}`, title: `⏰ ${a.label}`, start, end: new Date(start.getTime() + ALARM_MINUTES * 60000),
            classNames: ["fc-alarm"], extendedProps: { alarm: a } };
        }));
      } catch { ok([]); }
    },
  };

  // events of this device's calendars and of Google Calendar (when connected)
  const googleSource = {
    id: "google",
    events: async (info, ok) => {
      try {
        const r = await api("GET", `/api/calendar/events?start=${encodeURIComponent(info.startStr)}&end=${encodeURIComponent(info.endStr)}`);
        ok((r.events || []).map(toFcEvent));
        setStatus(r);
      } catch {
        ok([]);
      }
    },
  };

  function toFcEvent(e) {
    return {
      id: `g-${e.calendar_key}-${e.id}`, title: `${e.reminder != null ? "🔔 " : ""}${e.title || "(no title)"}`,
      start: e.start, end: e.end, allDay: e.all_day,
      backgroundColor: e.color || undefined, borderColor: e.color || undefined,
      classNames: e.editable ? [] : ["fc-readonly"], extendedProps: { google: e },
    };
  }

  let statusEl = null;
  function setStatus(r) {
    if (!statusEl) return;
    const when = r && r.updated ? new Date(r.updated).toLocaleString("en-GB", { dateStyle: "short", timeStyle: "short" }) : null;
    const text = !r ? "" : r.offline ? `Offline – events as of ${when || "the last sync"}` : (r.error || "");
    statusEl.textContent = text;
    statusEl.title = text;
    statusEl.hidden = !text;
  }

  // ================================================================= open / close

  const writable = () => (status ? status.calendars.filter((c) => c.writable && !c.hidden) : []);

  async function open(dateIso) {
    if (!(await ensureAuth())) return;
    try { status = await api("GET", "/api/calendar/status"); } catch { status = null; }
    hijriCache = new Map(); // the Hijri settings may have changed since the last time
    build();
    root.hidden = false;
    document.body.classList.add("settings-open");
    calendar.render();
    if (dateIso) calendar.gotoDate(dateIso);
    calendar.updateSize();
  }

  function close() {
    root.hidden = true;
    document.body.classList.remove("settings-open");
    if (calendar) { calendar.destroy(); calendar = null; }
    root.replaceChildren();
  }

  function build() {
    if (calendar) calendar.destroy();
    titleEl = h("h2", {}, "Calendar");
    titleHijri = h("span", { class: "c-title-hijri" });
    statusEl = h("span", { class: "c-status", hidden: true });
    const header = h("header", { class: "s-top c-top" },
      h("button", { type: "button", class: "s-back", onclick: close }, "‹ Home"),
      titleEl, titleHijri, statusEl,
      h("button", { type: "button", class: "s-btn", onclick: goToDate }, "Go to date"),
      h("button", { type: "button", class: "s-btn primary", onclick: () => addNew(calendar.getDate(), false) }, "+ New"));
    viewSeg = h("div", { class: "s-seg c-views", role: "radiogroup" }, VIEWS.map(([id, label]) =>
      h("button", { type: "button", role: "radio", "data-v": id, onclick: () => setView(id) }, label)));
    const toolbar = h("div", { class: "c-toolbar" },
      h("div", { class: "c-nav" },
        h("button", { type: "button", class: "s-btn c-arrow", "aria-label": "Previous", onclick: () => calendar.prev() }, "‹"),
        h("button", { type: "button", class: "s-btn", onclick: () => calendar.today() }, "Today"),
        h("button", { type: "button", class: "s-btn c-arrow", "aria-label": "Next", onclick: () => calendar.next() }, "›")),
      viewSeg);
    const el = h("div", { class: "c-cal" });
    root.replaceChildren(header, toolbar, el);

    const hm = { hour: "2-digit", minute: "2-digit", hour12: !clock24() };
    const startView = VIEWS.some(([id]) => id === store.get("azaan.calendar.view")) ? store.get("azaan.calendar.view") : "timeGridWeek";
    calendar = new FullCalendar.Calendar(el, {
      initialView: startView,
      headerToolbar: false,
      height: "100%",
      firstDay: 1,
      locale: "en-gb",
      nowIndicator: true,
      navLinks: false,
      dayMaxEvents: true,
      slotDuration: "00:30:00",
      slotLabelFormat: hm,
      eventTimeFormat: hm,
      scrollTime: `${pad(Math.max(0, new Date().getHours() - 1))}:00:00`,
      longPressDelay: 350,
      views: {
        workWeek: { type: "timeGrid", duration: { weeks: 1 }, hiddenDays: [0, 6] },
        dayGridMonth: { dayMaxEvents: 3 },
      },
      eventSources: startView === "dayGridMonth" ? [googleSource, alarmSource] : [prayerSource, googleSource, alarmSource],
      dayCellContent: dayCell,
      dayHeaderContent: dayHeader,
      // alarms: one line "⏰ 07:30 Wake up" (their short block has no room for two)
      eventContent: (arg) => (arg.event.extendedProps.alarm
        ? { domNodes: [h("div", { class: "fc-alarm-line" }, `⏰ ${arg.event.extendedProps.alarm.time} ${arg.event.extendedProps.alarm.label}`)] }
        : true),
      datesSet: onDatesSet,
      dateClick: (info) => {
        // time grid: a tap on a slot adds an event or an alarm there; month view: the day panel
        if (!info.allDay && info.view.type !== "dayGridMonth") addNew(info.date, true);
        else openDay(info.date);
      },
      eventClick: (info) => {
        info.jsEvent.preventDefault();
        const p = info.event.extendedProps;
        if (p.google) showEvent(p.google);
        if (p.alarm) editAlarm(p.alarm.id);
      },
      eventDidMount: (info) => {
        const p = info.event.extendedProps;
        if (p.prayer) { // background events have no title: add the label ourselves
          // at Maghrib the next Hijri day begins (when the home screen switches at Maghrib too)
          const next = p.key === "maghrib" && hijriCache.get(p.date) && hijriCache.get(p.date).from_maghrib;
          const label = `${p.label} ${p.time}`;
          info.el.append(h("span", { class: "fc-prayer-label" }, label,
            next ? h("span", { class: "fc-prayer-hijri" }, ` · ☾ ${next.day}`) : null));
          info.el.title = next ? `${label} – ${next.text} begins` : label;
        }
      },
    });
  }

  // month view: the Hijri day in each cell (with the month name on the 1st and in the first cell)
  function dayCell(arg) {
    if (arg.view.type !== "dayGridMonth") return true; // FullCalendar's default
    const x = hijriOf(arg.date);
    const nodes = [];
    if (x) {
      const first = x.day === 1 || isoDate(arg.date) === isoDate(arg.view.activeStart);
      const el = h("span", { class: `c-hijri${x.day === 1 ? " c-hijri-first" : ""}`, title: [x.text, maghribNote(x)].filter(Boolean).join("\n") },
        first ? `${x.day} ${x.month_name}` : String(x.day), eveningMark(x));
      nodes.push(el);
    }
    nodes.push(h("span", { class: "c-greg" }, arg.dayNumberText));
    return { domNodes: nodes };
  }

  // week and day views: the Hijri date under each day's heading
  function dayHeader(arg) {
    const x = arg.view.type === "dayGridMonth" ? null : hijriOf(arg.date);
    if (!x) return true;
    const text = arg.view.type === "timeGridDay" ? x.text : `${x.day} ${x.month_name}`;
    return { domNodes: [h("span", { class: "c-head" }, h("span", {}, arg.text),
      h("span", { class: "c-hijri", title: [x.text, maghribNote(x)].filter(Boolean).join("\n") }, text, eveningMark(x)))] };
  }

  // title: the Hijri month(s) of the shown dates next to the Gregorian title
  function hijriTitle(view) {
    const first = hijriOf(view.currentStart), last = hijriOf(new Date(view.currentEnd.getTime() - 86400000));
    if (!first || !last) return "";
    if (first.month === last.month && first.year === last.year) return `${first.month_name} ${first.year} AH`;
    return first.year === last.year
      ? `${first.month_name} – ${last.month_name} ${last.year} AH`
      : `${first.month_name} ${first.year} – ${last.month_name} ${last.year} AH`;
  }

  async function loadHijri(view) {
    try {
      const fresh = await hijriDays(view.activeStart, view.activeEnd);
      if (!calendar || calendar.view.type !== view.type || +calendar.view.activeStart !== +view.activeStart) return; // moved on
      if (fresh) { // new content functions make FullCalendar redraw the cells and headings
        calendar.setOption("dayCellContent", (a) => dayCell(a));
        calendar.setOption("dayHeaderContent", (a) => dayHeader(a));
      }
      titleHijri.textContent = hijriTitle(view);
    } catch { titleHijri.textContent = ""; }
  }

  function onDatesSet(info) {
    titleEl.textContent = info.view.title;
    titleHijri.textContent = hijriTitle(info.view);
    loadHijri(info.view);
    viewSeg.querySelectorAll("button").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.v === info.view.type)));
    // prayer bands only where there is a time grid
    const has = !!calendar.getEventSourceById("prayers");
    const want = info.view.type !== "dayGridMonth";
    if (want && !has) calendar.addEventSource(prayerSource);
    if (!want && has) calendar.getEventSourceById("prayers").remove();
  }

  function setView(id) {
    calendar.changeView(id);
    store.set("azaan.calendar.view", id);
  }

  // ================================================================= day panel and go to date

  async function openDay(date) {
    const day = isoDate(date);
    let entries = prayerCache.get(day);
    if (!entries) {
      try { entries = (await prayerDays(date, new Date(date.getFullYear(), date.getMonth(), date.getDate() + 1)))[0].entries; }
      catch (e) { showError(e); return; }
    }
    const dayStart = new Date(date.getFullYear(), date.getMonth(), date.getDate());
    const dayEnd = new Date(dayStart.getTime() + 86400000);
    const events = calendar.getEvents()
      .filter((e) => e.extendedProps.google && e.start < dayEnd && (e.end || e.start) >= dayStart)
      .sort((a, b) => a.start - b.start);
    try { await hijriDays(dayStart, dayEnd); } catch { /* the date is shown without it */ }
    const hj = hijriOf(date);
    const body = h("div", { class: "c-day" },
      hj ? h("p", { class: "c-day-hijri" }, hj.text) : null,
      hj && hj.from_maghrib ? h("p", { class: "s-hint" }, maghribNote(hj)) : null,
      h("h4", {}, "Prayer times"),
      entries.length
        ? h("div", { class: "c-prayers" }, entries.map((e) => h("div", { class: "c-prayer" },
          h("span", { dir: "auto" }, e.label), h("strong", {}, e.time))))
        : statusLine("muted", "No prayer times for this date (check the prayer-times file)."),
      h("h4", {}, "Events"),
      events.length
        ? h("div", { class: "c-events" }, events.map((e) => h("button", { type: "button", class: "c-event",
          style: e.backgroundColor ? `--ev:${e.backgroundColor}` : "",
          onclick: () => showEvent(e.extendedProps.google) },
          h("span", { class: "c-ev-time" }, e.allDay ? "All day" : `${fmtTime(e.start)}${e.end ? `–${fmtTime(e.end)}` : ""}`),
          h("span", { class: "c-ev-title", dir: "auto" }, e.title))))
        : statusLine("muted", "No events."));
    const actions = [["Close", null], ["Open day view", "day", writable().length ? "" : "primary"]];
    if (writable().length) actions.push(["+ New event", "new", "primary"]);
    const choice = await modal(longDate(date), body, actions);
    if (choice === "day") { calendar.gotoDate(date); setView("timeGridDay"); }
    if (choice === "new") openEditor(null, date);
  }

  async function goToDate() {
    const input = h("input", { type: "date", class: "s-input", value: isoDate(calendar.getDate()) });
    const body = h("div", {}, h("p", { class: "s-hint" }, "Shows that date with its prayer times and events."), input);
    const ok = await modal("Go to date", body, [["Cancel", false], ["Go", true, "primary"]]);
    if (!ok || !input.value) return;
    const [y, m, d] = input.value.split("-").map(Number);
    const date = new Date(y, m - 1, d);
    calendar.gotoDate(date);
    openDay(date);
  }

  // ================================================================= event details (read-only here; editing: Google part)

  const dateOf = (v) => (v.length === 10 ? (([y, m, d]) => new Date(y, m - 1, d))(v.split("-").map(Number)) : new Date(v));

  async function showEvent(e) {
    const start = dateOf(e.start);
    let when;
    if (e.all_day) {
      const last = new Date(dateOf(e.end).getTime() - 86400000); // Google: the end date is exclusive
      when = isoDate(last) === isoDate(start) ? `${longDate(start)} · all day` : `${longDate(start)} – ${longDate(last)}`;
    } else {
      when = `${longDate(start)} · ${fmtTime(start)}${e.end ? `–${fmtTime(new Date(e.end))}` : ""}`;
    }
    const body = h("div", { class: "c-detail" },
      h("p", {}, when),
      e.location ? h("p", { dir: "auto" }, `📍 ${e.location}`) : null,
      e.description ? h("p", { class: "c-desc", dir: "auto" }, e.description) : null,
      e.local && e.repeat !== "none" ? h("p", {}, `🔁 ${REPEAT_TEXT[e.repeat]}${e.repeat_until ? ` until ${longDate(dateOf(e.repeat_until))}` : ""}`) : null,
      e.local && e.reminder != null ? h("p", {}, `🔔 ${reminderText(e.reminder)} – rings like an alarm`) : null,
      e.calendar_name ? h("p", { class: "s-hint" },
        `Calendar: ${e.calendar_name}${e.local ? " (this device)" : status && status.accounts && status.accounts.length > 1 ? ` (${e.account})` : ""}${e.editable ? "" : " (read only)"}`) : null);
    const actions = [["Close", null, e.editable ? "" : "primary"]];
    if (e.editable) actions.unshift(["Delete", "delete", "danger"]), actions.push(["Edit", "edit", "primary"]);
    const choice = await modal(e.title || "(no title)", body, actions);
    if (choice === "edit") openEditor(e);
    if (choice === "delete") deleteEvent(e);
  }

  async function deleteEvent(e) {
    let scope = "this";
    if (e.local && e.recurring) {
      scope = await modal(`Delete “${e.title || "(no title)"}”?`, h("p", {}, "It repeats. Delete only this day, or every repetition?"),
        [["Cancel", null], ["Only this day", "this", "danger"], ["All", "all", "danger"]]);
      if (!scope) return;
    } else {
      const what = e.recurring ? "Only this occurrence of the repeating event is deleted."
        : e.local ? "It is removed from this device." : "It is removed from your Google Calendar.";
      if (!(await confirmBox(`Delete “${e.title || "(no title)"}”?`, what, "Delete", "danger"))) return;
    }
    try {
      await api("DELETE", `/api/calendar/events/${encodeURIComponent(e.calendar_key)}/${encodeURIComponent(e.id)}?scope=${scope}`);
      toast("Event deleted");
      calendar.refetchEvents();
    } catch (err) { showError(err); }
  }

  // ================================================================= event editor (new or existing)

  const hm = (d) => `${pad(d.getHours())}:${pad(d.getMinutes())}`;

  async function openEditor(ev, at, exactTime) {
    const cals = writable();
    if (!ev && !cals.length) return;
    let start, end, allDay = !!(ev && ev.all_day);
    if (ev && ev.local && ev.recurring) { // a repetition changes the whole series: edit it from its first day
      start = dateOf(ev.series_start);
      end = dateOf(ev.series_end); // all-day: the stored end is the last day itself
    } else if (ev) {
      start = dateOf(ev.start);
      end = ev.all_day ? new Date(dateOf(ev.end).getTime() - 86400000) : new Date(ev.end || ev.start);
    } else {
      start = new Date(at);
      if (!exactTime) { // from a day: the next full hour (today) or 09:00
        const now = new Date();
        const today = isoDate(start) === isoDate(now);
        start.setHours(today ? now.getHours() + 1 : 9, 0, 0, 0);
      }
      end = new Date(start.getTime() + 3600000);
    }
    const inp = (type, value, attrs = {}) => h("input", { type, class: "s-input", value, ...attrs });
    const title = inp("text", ev ? ev.title : "", { maxlength: 300, placeholder: "Title", dir: "auto" });
    const multi = status && status.accounts && status.accounts.length > 1;
    const calName = (c) => (multi && c.name !== c.account ? `${c.name} (${c.account})` : c.name);
    const calSel = h("select", { class: "s-select", disabled: !!ev },
      (ev ? [{ key: ev.calendar_key, name: ev.calendar_name, account: ev.account }] : cals).map((c) =>
        h("option", { value: c.key, selected: c.key === (ev ? ev.calendar_key : status.default_calendar) }, calName(c))));
    const allDayBox = h("input", { type: "checkbox", checked: allDay });
    const sDate = inp("date", isoDate(start)), sTime = inp("time", hm(start));
    const eDate = inp("date", isoDate(end)), eTime = inp("time", hm(end));
    const prayerSel = h("select", { class: "s-select" });
    const location = inp("text", ev ? ev.location : "", { maxlength: 500, placeholder: "Location", dir: "auto" });
    const notes = h("textarea", { class: "s-input s-textarea", maxlength: 4000, placeholder: "Notes", dir: "auto" });
    notes.value = ev ? ev.description : "";
    const timeRow = h("div", { class: "c-row" }, sTime, eTime);
    // this device's calendars: repetition and a reminder (rings like an alarm)
    const repeatSel = h("select", { class: "s-select" }, REPEATS.map(([v, t]) => h("option", { value: v, selected: v === ((ev && ev.repeat) || "none") }, t)));
    const until = inp("date", (ev && ev.repeat_until) || "");
    const untilRow = h("label", {}, "Repeat until (empty: no end)", until);
    const reminderSel = h("select", { class: "s-select" }, REMINDERS.map(([v, t]) => h("option", { value: v, selected: String(v) === String(ev && ev.reminder != null ? ev.reminder : "") }, t)));
    const localBox = h("div", { class: "c-local" },
      h("div", { class: "c-row" }, h("label", {}, "Repeat", repeatSel), h("label", {}, "Reminder", reminderSel)), untilRow);
    const isLocal = () => calSel.value.startsWith("local|");
    const syncLocal = () => { localBox.hidden = !isLocal(); untilRow.hidden = repeatSel.value === "none"; };
    calSel.addEventListener("change", syncLocal);
    repeatSel.addEventListener("change", syncLocal);

    const fillPrayers = async () => {
      const [y, m, d] = sDate.value.split("-").map(Number);
      let entries = prayerCache.get(sDate.value);
      if (!entries) {
        try { entries = (await prayerDays(new Date(y, m - 1, d), new Date(y, m - 1, d + 1)))[0].entries; } catch { entries = []; }
      }
      prayerSel.replaceChildren(h("option", { value: "" }, "Start at a prayer time…"),
        ...entries.map((e) => h("option", { value: hm(new Date(e.at)) }, `${e.label} · ${e.time}`)));
    };
    const syncAllDay = () => { timeRow.hidden = allDayBox.checked; prayerSel.hidden = allDayBox.checked; };
    allDayBox.addEventListener("change", syncAllDay);
    sDate.addEventListener("change", () => { if (eDate.value < sDate.value) eDate.value = sDate.value; fillPrayers(); });
    prayerSel.addEventListener("change", () => {
      if (!prayerSel.value) return;
      const dur = Math.max(15, (toMin(eTime.value) - toMin(sTime.value)) || 60);
      sTime.value = prayerSel.value;
      const endMin = toMin(prayerSel.value) + dur;
      eTime.value = `${pad(Math.floor((endMin % 1440) / 60))}:${pad(endMin % 60)}`;
      if (endMin >= 1440) { const [y, m, d] = sDate.value.split("-").map(Number); eDate.value = isoDate(new Date(y, m - 1, d + 1)); }
      else eDate.value = sDate.value;
    });
    syncAllDay();
    syncLocal();
    fillPrayers();

    const err = h("div");
    const body = h("div", { class: "c-editor" },
      title,
      h("label", {}, "Calendar", calSel),
      h("label", { class: "c-check" }, allDayBox, "All day"),
      h("div", { class: "c-row" }, h("label", {}, "Starts", sDate), h("label", {}, "Ends", eDate)),
      timeRow, prayerSel, localBox, location, notes,
      ev && ev.recurring ? h("p", { class: "c-note" }, ev.local ? "This event repeats: changes apply to every repetition."
        : "This is a repeating event: only this occurrence is changed.") : null,
      err);
    const saved = await modal(ev ? "Edit event" : "New event", body, [["Cancel", false], ["Save", async () => {
      const payload = {
        calendar_key: calSel.value, title: title.value, all_day: allDayBox.checked,
        start: allDayBox.checked ? sDate.value : `${sDate.value}T${sTime.value}`,
        end: allDayBox.checked ? eDate.value : `${eDate.value}T${eTime.value}`,
        location: location.value, description: notes.value,
      };
      if (isLocal()) {
        payload.repeat = repeatSel.value;
        payload.repeat_until = repeatSel.value === "none" ? "" : until.value;
        payload.reminder = reminderSel.value === "" ? null : Number(reminderSel.value);
      }
      try {
        if (ev) await api("PATCH", `/api/calendar/events/${encodeURIComponent(ev.calendar_key)}/${encodeURIComponent(ev.id)}`, payload);
        else await api("POST", "/api/calendar/events", payload);
        return true;
      } catch (e) {
        err.replaceChildren(statusLine("error", e.messages ? e.messages.join(" ") : String(e)));
        return false; // keep the editor open
      }
    }, "primary"]]);
    if (!saved) return;
    toast(ev ? "Event saved" : "Event created");
    calendar.refetchEvents();
  }

  const toMin = (t) => { const [a, b] = String(t || "0:0").split(":").map(Number); return a * 60 + b; };

  const REPEATS = [["none", "Does not repeat"], ["daily", "Every day"], ["weekly", "Every week"], ["monthly", "Every month"], ["yearly", "Every year"]];
  const REPEAT_TEXT = { daily: "Every day", weekly: "Every week", monthly: "Every month", yearly: "Every year" };
  const REMINDERS = [["", "No reminder"], [0, "At the start"], [5, "5 min before"], [10, "10 min before"], [15, "15 min before"],
    [30, "30 min before"], [60, "1 hour before"], [120, "2 hours before"], [1440, "1 day before"]];
  const reminderText = (m) => (m === 0 ? "At the start" : m % 1440 === 0 ? `${m / 1440} day(s) before` : m % 60 === 0 ? `${m / 60} hour(s) before` : `${m} min before`);

  // ================================================================= add: event or alarm

  async function addNew(at, exactTime) {
    const when = exactTime ? `${longDate(at)} · ${fmtTime(at)}` : longDate(at);
    const choice = await modal("Add", h("p", {}, when), [["Cancel", null], ["⏰ Alarm", "alarm"], ["📅 Event", "event", "primary"]]);
    if (choice === "event") openEditor(null, at, exactTime);
    if (choice === "alarm") {
      const t = exactTime ? at : (() => { const d = new Date(at); d.setHours(7, 0, 0, 0); return d; })();
      editAlarm(null, { time: hm(t), repeat: "once", date: isoDate(t), label: "Alarm" });
    }
  }

  // the alarm editor of the Alarms screen, opened on top of the calendar; back here afterwards
  function editAlarm(id, preset) {
    if (!window.AzaanAlarms || !window.AzaanAlarms.openEditor) return;
    window.AzaanAlarms.openEditor(id, preset, () => { if (calendar) calendar.refetchEvents(); });
  }

  window.AzaanCalendar = { open, close, isOpen: () => !root.hidden };
})();
