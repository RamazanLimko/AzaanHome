/* AzaanHome – settings screen (touch screen and browsers on the LAN).
   Edits a draft copy of the settings; "Save" sends it to the server. File uploads, time actions,
   PIN and backup act immediately. */
(() => {
  "use strict";

  const KEY_NAMES = {
    fajr: "Fajr", custom_fajr: "Custom Fajr", sunrise: "Sunrise", dhuhr: "Dhuhr",
    jumuah: "Jumu'ah (Friday)", asr: "Asr", maghrib: "Maghrib", isha: "Isha",
  };
  const OPTIONAL_VISIBLE = new Set(["custom_fajr", "jumuah"]);
  const TABS = [
    ["prayers", "Prayers"], ["times", "Prayer times"], ["hijri", "Hijri date"],
    ["audio", "Audio"], ["clock", "Date & time"], ["wifi", "Wi-Fi"], ["calendar", "Calendar"], ["extras", "Extras"], ["access", "Access & backup"],
    ["updates", "Updates"],
  ];

  const root = document.getElementById("settings");
  const toast = (m) => window.azaanToast && window.azaanToast(m);

  let saved = null, draft = null, meta = null;
  let view = { tab: "prayers", prayer: null };
  let panel, saveBar;

  const UI = window.AzaanUI;
  const { h, api, ApiError, detailMessages, section, field, button, filePicker, statusLine,
    modal, showError, confirmBox, ensureAuth } = UI;
  const { toggle, stepper, slider, segmented, select, textInput, segmentedColumn } =
    UI.kit({ changed: () => changed(), render: () => render() });
  const clone = (o) => JSON.parse(JSON.stringify(o));
  const dirty = () => saved && JSON.stringify(saved) !== JSON.stringify(draft);
  const minutes = (n) => `${n} min`;

  // ================================================================= open / close / save

  async function open(tab, prayer) {
    if (tab) view.tab = tab;
    if (!(await ensureAuth())) return;
    try {
      [saved, meta] = await Promise.all([api("GET", "/api/settings"), api("GET", "/api/meta")]);
    } catch (e) {
      showError(e);
      return;
    }
    draft = clone(saved);
    view = { tab: view.tab, prayer: (view.tab === "prayers" && prayer) || null };
    build();
    root.hidden = false;
    document.body.classList.add("settings-open");
  }

  async function close() {
    if (dirty() && !(await confirmBox("Discard changes?", "Your changes have not been saved.", "Discard", "danger"))) return;
    root.hidden = true;
    root.replaceChildren();
    document.body.classList.remove("settings-open");
    if (window.azaanKeyboard) window.azaanKeyboard.hide();
  }

  async function save() {
    try {
      saved = await api("PUT", "/api/settings", draft);
      draft = clone(saved);
      meta = await api("GET", "/api/meta");
      toast("Settings saved");
      render();
    } catch (e) {
      showError(e);
    }
  }

  async function refreshMeta() {
    meta = await api("GET", "/api/meta");
  }

  function changed() {
    const d = dirty();
    saveBar.classList.toggle("visible", d);
    root.querySelector(".s-save").disabled = !d;
  }

  // ================================================================= layout

  function build() {
    panel = h("div", { class: "s-panel" });
    // "Unsaved changes" + Undo live in the top bar, next to Save, so nothing covers the controls.
    saveBar = h("div", { class: "s-dirty" },
      h("span", { class: "s-dirty-text" }, "Unsaved changes"),
      button("Undo", () => { draft = clone(saved); changed(); render(); }));
    const tabs = h("nav", { class: "s-tabs" }, TABS.map(([id, label]) =>
      h("button", { type: "button", "data-tab": id, onclick: () => { view = { tab: id, prayer: null }; render(true); } }, label)));
    root.replaceChildren(
      h("header", { class: "s-top" },
        h("button", { type: "button", class: "s-back", onclick: close, "aria-label": "Close settings" }, "‹ Home"),
        h("h2", {}, "Settings"),
        saveBar,
        h("button", { type: "button", class: "s-btn primary s-save", onclick: save, disabled: true }, "Save")),
      h("div", { class: "s-body" }, tabs, panel));
    render(true);
  }

  function render(resetScroll) {
    const scroll = resetScroll ? 0 : panel.scrollTop;
    root.querySelectorAll(".s-tabs button").forEach((b) => b.setAttribute("aria-current", String(b.dataset.tab === view.tab)));
    const renderers = { prayers: renderPrayers, times: renderTimes, hijri: renderHijri, audio: renderAudio, clock: renderClock, wifi: renderWifi, calendar: renderCalendar, extras: renderExtras, access: renderAccess, updates: renderUpdates };
    panel.replaceChildren(...[].concat(renderers[view.tab]()));
    panel.scrollTop = scroll;
    changed();
  }

  // ================================================================= Prayers tab

  function renderPrayers() {
    if (view.prayer) return renderPrayer(view.prayer);
    const list = h("div", { class: "s-list" }, meta.entry_order.map((key) => {
      const p = draft.prayers[key];
      const hidden = OPTIONAL_VISIBLE.has(key) && !p.visible;
      return h("button", { type: "button", class: "s-list-item", onclick: () => { view.prayer = key; render(true); } },
        h("span", { class: "s-li-main" },
          h("span", { class: "s-li-title", dir: "auto" }, p.label),
          h("span", { class: "s-li-sub" }, [KEY_NAMES[key], hidden ? "hidden" : null,
            p.azaan_enabled ? `azaan ${p.volume}%: ${fileLabel("audio", p.audio_file)}` : "azaan off",
            p.pre_azan.enabled ? `reminder: ${fileLabel("sounds", p.pre_azan.sound)}` : null,
            p.iqama.enabled ? "iqama" : null].filter(Boolean).join(" · "))),
        h("span", { class: "s-li-chev" }, "›"));
    }));
    return [section("Prayers", "Tap a prayer to change its name, azaan, volume, reminder and iqama.", list)];
  }

  // Display name for a file reference as stored in the settings ("fajr", "fajr.mp3", an upload id …).
  function fileLabel(kind, ref) {
    if (!ref) return "";
    const files = kind === "audio" ? meta.audio_files : meta.sounds;
    const f = files.find((x) => x.name === ref) || files.find((x) => x.stem === ref);
    return f ? f.label || f.name : `${ref} (missing)`;
  }

  function audioOptions(files, current) {
    const opts = files.map((f) => [f.name, f.label || f.name]); // value = file id, text = display name
    const match = files.find((f) => f.name === current || f.stem === current);
    if (current && !match) opts.unshift([current, `${current} (missing)`]);
    return { opts, value: match ? match.name : current };
  }

  function audioPicker(kind, get, set, { auto = null } = {}) {
    const files = kind === "audio" ? meta.audio_files : meta.sounds;
    const { opts, value } = audioOptions(files, get());
    if (auto) opts.unshift(["", auto]); // "" = automatic choice
    return h("div", { class: "s-row-wrap" },
      select(opts.length ? opts : [["", "No files – upload one"]], () => value, set),
      filePicker("Upload…", meta.audio_extensions.join(","), async (f) => {
        const up = await api("POST", `/api/files/${kind}?filename=${encodeURIComponent(f.name)}`, f);
        await refreshMeta();
        set(up.id);
        changed();
        toast(`Uploaded ${up.label}`);
        render();
      }));
  }

  function testButtons(kind, getFile, getVolume) {
    return h("div", { class: "s-row-wrap" },
      button("▶ Test", () => api("POST", "/api/audio/test", { kind: kind === "audio" ? "audio" : kind === "timer" ? "timer" : "sound", file: getFile(), volume: getVolume() })),
      button("■ Stop", () => api("POST", "/api/audio/stop")));
  }

  function renderPrayer(key) {
    const p = draft.prayers[key];
    const out = [h("button", { type: "button", class: "s-crumb", onclick: () => { view.prayer = null; render(true); } }, "‹ All prayers")];

    out.push(section(KEY_NAMES[key], null,
      field("Label", textInput(() => p.label, (v) => (p.label = v)), "Shown on the screen, any language"),
      OPTIONAL_VISIBLE.has(key) ? field("Show on screen", toggle(() => p.visible, (v) => (p.visible = v))) : null));

    if (key === "custom_fajr") out.push(customFajrSection());
    if (key === "jumuah") out.push(jumuahSection());

    out.push(section("Azaan", key === "custom_fajr" ? "Uses the same file as Fajr unless you choose another one." : null,
      field("Play azaan", toggle(() => p.azaan_enabled, (v) => (p.azaan_enabled = v))),
      p.azaan_enabled ? [
        field("Volume", slider(() => p.volume, (v) => (p.volume = v))),
        field("Audio file", audioPicker("audio", () => p.audio_file, (v) => (p.audio_file = v))),
        field("", testButtons("audio", () => p.audio_file, () => p.volume)),
      ] : null));

    const r = p.pre_azan;
    out.push(section("Reminder before the azaan", null,
      field("Reminder", toggle(() => r.enabled, (v) => (r.enabled = v))),
      r.enabled ? [
        field("Minutes before", stepper(() => r.minutes, (v) => (r.minutes = v), { min: 1, max: 120, format: minutes })),
        field("Show on screen", toggle(() => r.show, (v) => (r.show = v), { rerender: false })),
        field("Sound", audioPicker("sounds", () => r.sound, (v) => (r.sound = v))),
        field("Volume", slider(() => r.volume, (v) => (r.volume = v))),
        field("", testButtons("sounds", () => r.sound, () => r.volume)),
      ] : null));

    const q = p.iqama;
    out.push(section("Iqama", "Countdown from the azaan to the iqama.",
      field("Iqama", toggle(() => q.enabled, (v) => (q.enabled = v))),
      q.enabled ? [
        field("Minutes after azaan", stepper(() => q.minutes, (v) => (q.minutes = v), { min: 1, max: 120, format: minutes })),
        field("Show countdown", toggle(() => q.show, (v) => (q.show = v), { rerender: false })),
      ] : null));
    return out;
  }

  function customFajrSection() {
    const c = draft.times.custom_fajr;
    const today = meta.custom_fajr_today;
    const fixed = c.mode === "fixed";
    const msg = h("div");
    const hhmm = (m) => `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;
    let input;
    const check = () => {
      if (!today) { msg.replaceChildren(); return; }
      const lo = c.margin_minutes, hi = today.gap - c.margin_minutes;
      let ok, range;
      if (fixed) {
        // same rule as the minute modes: at least `margin` after Fajr and before Sunrise
        const [hh, mm] = String(c.fixed_time || "").split(":").map(Number);
        const afterFajr = hh * 60 + mm - today.fajr_minutes;
        ok = Number.isFinite(afterFajr) && afterFajr >= lo && afterFajr <= hi;
        range = `${hhmm(today.fajr_minutes + lo)}–${hhmm(today.fajr_minutes + hi)}`;
      } else {
        ok = c.minutes >= lo && c.minutes <= hi;
        range = `${lo}–${hi} min`;
      }
      msg.replaceChildren(statusLine(ok ? "ok" : "error", ok
        ? `Valid today (Fajr ${today.fajr}, Sunrise ${today.sunrise}; allowed ${range})`
        : `Outside today's allowed range of ${range} (Fajr ${today.fajr}, Sunrise ${today.sunrise}). It will be skipped and a red banner is shown.`));
      input.classList.toggle("invalid", !ok);
    };
    if (fixed) {
      input = h("input", { type: "time", class: "s-input s-time", value: c.fixed_time });
      input.addEventListener("change", () => { if (input.value) { c.fixed_time = input.value; changed(); check(); } });
    } else {
      input = stepper(() => c.minutes, (v) => (c.minutes = v), { min: 0, max: 240, format: minutes, after: check });
    }
    check();
    const limit = meta.csv.custom_fajr_year_limit;
    const hint = fixed
      ? "The same time every day. Days on which it is not between Fajr and Sunrise are skipped (red banner)."
      : (limit ? `Valid on every day of your prayer-times file up to ${limit} min.` : null);
    return section("Custom Fajr time", hint,
      field("Defined as", segmented([["after_fajr", "After Fajr"], ["before_sunrise", "Before Sunrise"], ["fixed", "Fixed time"]],
        () => c.mode, (v) => (c.mode = v))),
      fixed ? field("Time", input) : field("Minutes", input),
      msg);
  }

  function jumuahSection() {
    const j = draft.times.jumuah;
    return section("Jumu'ah time", "Shown and played on Fridays only.",
      field("Time", segmented([["dhuhr_offset", "Dhuhr ± minutes"], ["fixed", "Fixed time"]], () => j.mode, (v) => (j.mode = v))),
      j.mode === "fixed"
        ? field("Fixed time", (() => {
          const i = h("input", { type: "time", class: "s-input s-time", value: j.fixed_time });
          i.addEventListener("change", () => { if (i.value) { j.fixed_time = i.value; changed(); } });
          return i;
        })())
        : field("Minutes after Dhuhr", stepper(() => j.offset_minutes, (v) => (j.offset_minutes = v),
          { min: -180, max: 180, format: (v) => `${v > 0 ? "+" : ""}${v} min` })),
      field("Hide Dhuhr on Fridays", toggle(() => j.hide_dhuhr, (v) => (j.hide_dhuhr = v), { rerender: false })));
  }

  // ================================================================= Prayer times tab

  function renderTimes() {
    const t = draft.times, csv = meta.csv;
    const info = [];
    if (!csv.loaded) csv.problems.forEach((p) => info.push(statusLine("error", p)));
    else {
      if (csv.sample) info.push(statusLine("warning", "Sample timetable (calculated for Vienna) – upload your mosque's timetable below, or calculate the times for your place."));
      else if (csv.source && csv.source.kind === "calculated") info.push(statusLine("ok", `Calculated for ${csv.source.place} (${csv.source.method}) · ${csv.days} days`));
      else info.push(statusLine("ok", `${csv.days} days loaded${csv.has_feb29 ? "" : " · 29 Feb uses 28 Feb"}`));
      if (csv.dst_shifts) info.push(statusLine("warning", "This file already contains summer time (daylight saving)."));
    }
    let normalize = false;
    const normalizeBox = h("label", { class: "s-check" },
      h("input", { type: "checkbox", onchange: (e) => (normalize = e.target.checked) }),
      " Convert to winter time (only for files that contain summer time)");

    const out = [section("Prayer-times file", "CSV: date without year, then Fajr, Sunrise, Dhuhr, Asr, Maghrib, Isha.",
      ...info,
      csv.warnings && csv.warnings.length ? h("details", { class: "s-details" },
        h("summary", {}, `${csv.warnings.length} note(s)`), h("ul", {}, csv.warnings.map((w) => h("li", {}, w)))) : null,
      h("div", { class: "s-row-wrap" },
        filePicker("Upload CSV…", ".csv,text/csv", async (f) => {
          const r = await api("POST", `/api/csv?normalize=${normalize}`, f);
          await refreshMeta();
          const fresh = await api("GET", "/api/settings");
          saved.times.prayer_csv = draft.times.prayer_csv = fresh.times.prayer_csv;
          toast(r.normalized ? "Uploaded and converted to winter time" : "Prayer times uploaded");
          render();
        }, "primary"),
        button("Download", () => { location.href = "/api/csv"; })),
      normalizeBox)];

    out.push(section("Calculate for a place", "No timetable from your mosque? Search your city and AzaanHome calculates the prayer times (also sets the weather and Qibla location).",
      window.AzaanParts.calcPanel(async () => {
        // the server changed the timetable, daylight saving, weather and location: take those over, keep other edits
        const fresh = await api("GET", "/api/settings");
        for (const k of ["times", "weather", "location"]) { saved[k] = fresh[k]; draft[k] = clone(fresh[k]); }
        await refreshMeta();
        render();
      })));

    const dstConflict = t.dst_enabled && csv.dst_shifts;
    out.push(section("Daylight saving", "Off: the times are used exactly as in the file. On: the summer-time hour of the system time zone is added automatically.",
      field("Apply daylight saving", toggle(() => t.dst_enabled, (v) => (t.dst_enabled = v))),
      dstConflict ? statusLine("error", "Your file already contains summer time – the hour would be added twice. Turn this off or upload a winter-time file.") : null,
      t.dst_enabled ? field("Shift", segmented([["zone", "Time zone rules"], ["custom", "Custom"]],
        () => (t.dst_shift_minutes === null ? "zone" : "custom"),
        (v) => (t.dst_shift_minutes = v === "zone" ? null : 60))) : null,
      t.dst_enabled && t.dst_shift_minutes !== null
        ? field("Minutes", stepper(() => t.dst_shift_minutes, (v) => (t.dst_shift_minutes = v), { min: 1, max: 120, format: minutes }))
        : null));

    const f = t.forbidden;
    const offFmt = (v) => (v ? minutes(v) : "off");
    const fbStepper = (k) => stepper(() => f[k] || 0, (v) => (f[k] = v || null), { min: 0, max: 120, format: offFmt });
    out.push(section("Forbidden prayer times", "Shown as a red strip on the home screen. Set a period to 0 to switch it off.",
      field("Show forbidden times", toggle(() => f.enabled, (v) => (f.enabled = v))),
      f.enabled ? [
        field("After sunrise", fbStepper("after_sunrise_minutes")),
        field("Before Dhuhr (zenith)", fbStepper("before_dhuhr_minutes")),
        field("Before Maghrib", fbStepper("before_maghrib_minutes")),
      ] : null));
    return out;
  }

  // ================================================================= Hijri tab

  function renderHijri() {
    const hj = draft.hijri;
    const preview = h("div", { class: "s-preview", dir: "ltr" }, "…");
    const updatePreview = async () => {
      try {
        const r = await api("GET", `/api/hijri/preview?method=${hj.method}&adjust=${hj.adjust_days}`);
        preview.replaceChildren(...[String(r.day), hj.month_names[r.month - 1], String(r.year), "AH"]
          .flatMap((t, i) => (i ? [" ", h("bdi", {}, t)] : [h("bdi", {}, t)])));
      } catch { preview.textContent = ""; }
    };
    updatePreview();
    const names = h("div", { class: "s-grid2" }, hj.month_names.map((_, i) =>
      h("label", { class: "s-mini-field" }, h("small", {}, `Month ${i + 1}`),
        textInput(() => hj.month_names[i], (v) => (hj.month_names[i] = v)))));
    return [
      section("Hijri date", "Today, with the selected method and adjustment:", preview,
        field("Method", segmentedColumn(meta.hijri_methods.map((m) => [m.value, m.label]), () => hj.method,
          (v) => { hj.method = v; updatePreview(); })),
        field("Adjustment", stepper(() => hj.adjust_days, (v) => (hj.adjust_days = v),
          { min: -meta.hijri_max_adjust, max: meta.hijri_max_adjust, format: (v) => `${v > 0 ? "+" : ""}${v} day${Math.abs(v) === 1 ? "" : "s"}`, after: updatePreview }),
          "For local moon sighting"),
        field("New day starts at Maghrib", toggle(() => hj.change_at_maghrib, (v) => (hj.change_at_maghrib = v), { rerender: false }),
          "Off: at midnight")),
      section("Month names", "Write them in any language.", names),
    ];
  }

  // ================================================================= Audio tab

  function renderAudio() {
    const a = draft.audio;
    const devBox = h("div", {}, statusLine("muted", "Looking for audio outputs…"));
    const loadDevices = async () => {
      try {
        const devs = await api("GET", "/api/audio/devices");
        if (!devs.find((d) => d.id === a.device)) devs.push({ id: a.device, description: `${a.device} (not connected)` });
        devBox.replaceChildren(segmentedColumn(devs.map((d) => [d.id, d.description]), () => a.device, (v) => (a.device = v)));
      } catch (e) { devBox.replaceChildren(statusLine("error", e.message)); }
    };
    loadDevices();
    return [
      section("Output", "Save after choosing a device, then use Test.",
        devBox,
        h("div", { class: "s-row-wrap" }, button("Refresh list", loadDevices),
          button("▶ Test", () => api("POST", "/api/audio/test", { kind: "azaan", key: "fajr" })),
          button("■ Stop", () => api("POST", "/api/audio/stop")))),
      section("Master volume", "Applied on top of each prayer's volume.",
        field("Volume", slider(() => a.master_volume, (v) => (a.master_volume = v)))),
      section("Timer", "The sound and volume the kitchen timer rings with. Saved until you change it.",
        field("Sound", audioPicker("sounds", () => draft.timer.sound, (v) => (draft.timer.sound = v),
          { auto: meta.timer_auto_sound
            ? `Automatic (now: ${fileLabel("sounds", meta.timer_auto_sound)})`
            : "Automatic (a file named “timer” or “alarm”)" })),
        field("Volume", slider(() => draft.timer.volume, (v) => (draft.timer.volume = v))),
        field("Stops by itself after", stepper(() => draft.timer.auto_stop_minutes, (v) => (draft.timer.auto_stop_minutes = v), { min: 1, max: 120, format: minutes })),
        field("", testButtons("timer", () => draft.timer.sound, () => draft.timer.volume))),
      fileManager("audio", "Azaan files", "One file per prayer; choose them in the Prayers tab."),
      fileManager("sounds", "Reminder and alarm sounds", null),
    ];
  }

  function fileManager(kind, title, hint) {
    const files = kind === "audio" ? meta.audio_files : meta.sounds;
    const list = h("div", { class: "s-files" }, files.length ? files.map((f) =>
      h("div", { class: "s-file" },
        h("span", { class: "s-file-name" },
          h("span", { dir: "auto" }, f.label || f.name),
          f.label && f.label !== f.name ? h("small", { class: "s-file-id" }, f.name) : null),
        h("small", {}, `${(f.size / 1024 / 1024).toFixed(1)} MB`),
        button("▶", () => api("POST", "/api/audio/test", { kind: kind === "audio" ? "audio" : "sound", file: f.name, volume: 70 })),
        button("Rename", () => renameFile(kind, f)),
        button("Delete", async () => {
          if (!(await confirmBox("Delete file?", f.label || f.name, "Delete", "danger"))) return;
          await api("DELETE", `/api/files/${kind}/${encodeURIComponent(f.name)}`);
          await refreshMeta();
          render();
        }, "danger"))) : statusLine("muted", "No files yet."));
    return section(title, hint, list,
      filePicker("Upload…", meta.audio_extensions.join(","), async (f) => {
        const up = await api("POST", `/api/files/${kind}?filename=${encodeURIComponent(f.name)}`, f);
        await refreshMeta();
        toast(`Uploaded ${up.label}`);
        render();
      }));
  }

  // Only the display name changes: the stored file (its id) stays, so prayers, alarms and the timer keep working.
  async function renameFile(kind, f) {
    const input = h("input", { type: "text", class: "s-input", dir: "auto", value: f.label || f.name, maxlength: 80 });
    const err = h("div");
    const body = h("div", {},
      h("p", { class: "s-hint" }, "Only the name shown in the app changes. Prayers, alarms and the timer that use this file keep working."),
      input, err,
      f.label !== f.name ? h("p", { class: "s-hint" }, `File: ${f.name}`) : null);
    const renamed = await modal("Rename file", body, [["Cancel", false], ["Save", async () => {
      try {
        await api("PATCH", `/api/files/${kind}/${encodeURIComponent(f.name)}`, { label: input.value });
        return true;
      } catch (e) {
        err.replaceChildren(statusLine("error", e.messages ? e.messages.join(" ") : String(e)));
        return false; // keep the dialog open
      }
    }, "primary"]]);
    if (!renamed) return;
    await refreshMeta();
    toast("Renamed");
    render();
  }

  // ================================================================= Date & time tab

  function renderClock() {
    const g = draft.general;
    const statusBox = h("div", {}, statusLine("muted", "Reading the system clock…"));
    const tzBox = h("div");
    const manualBox = h("div");

    (async () => {
      let t;
      try { t = await api("GET", "/api/time"); } catch (e) { statusBox.replaceChildren(statusLine("error", e.message)); return; }
      statusBox.replaceChildren(
        statusLine(t.synchronized ? "ok" : "warning", t.synchronized ? "Clock synchronised with the internet" : "Clock not synchronised"),
        h("div", { class: "s-row-wrap" }, button("Sync now", async () => {
          const r = await api("POST", "/api/time/sync");
          toast(r.synchronized ? "Clock synchronised" : "Sync requested – this can take a minute");
          render();
        })));

      const [d, tm] = t.local.split("T");
      const dateI = h("input", { type: "date", class: "s-input s-time", value: d });
      const timeI = h("input", { type: "time", class: "s-input s-time", value: tm.slice(0, 5) });
      manualBox.replaceChildren(h("div", { class: "s-row-wrap" }, dateI, timeI,
        button("Set clock", async () => {
          if (!(await confirmBox("Set the clock?", `${dateI.value} ${timeI.value}`))) return;
          await api("POST", "/api/time/set", { local: `${dateI.value}T${timeI.value}` });
          toast("Clock set");
        })));

      const filter = h("input", { type: "search", class: "s-input", placeholder: "Search, e.g. Vienna" });
      const list = h("select", { class: "s-select", size: 6 });
      const fill = () => {
        const q = filter.value.trim().toLowerCase();
        list.replaceChildren(...t.timezones.filter((z) => !q || z.toLowerCase().includes(q)).slice(0, 300)
          .map((z) => h("option", { value: z, selected: z === t.timezone }, z)));
      };
      filter.addEventListener("input", fill);
      fill();
      tzBox.replaceChildren(
        statusLine("muted", `Current: ${t.timezone}`), filter, list,
        h("div", { class: "s-row-wrap" }, button("Use selected time zone", async () => {
          const name = list.value;
          if (!name || name === t.timezone) return;
          if (!(await confirmBox("Change the time zone?", `The system time zone will be set to ${name}.`))) return;
          await api("POST", "/api/time/timezone", { name });
          toast(`Time zone: ${name}`);
          render();
        }, "primary")));
    })();

    return [
      section("Clock", null, statusBox),
      section("Display", null,
        field("24-hour clock", toggle(() => g.clock_24h, (v) => (g.clock_24h = v), { rerender: false })),
        field("Azaan after a restart", stepper(() => g.boot_catchup_minutes, (v) => (g.boot_catchup_minutes = v),
          { min: 0, max: 60, format: (v) => (v ? `if ≤ ${v} min late` : "off") }),
          "Play a missed azaan when the Pi starts shortly after its time")),
      section("Time zone", "This is the time zone of the Raspberry Pi system.", tzBox),
      section("Set the clock manually", "Only needed without internet. Synchronisation corrects it later.", manualBox),
    ];
  }

  // ================================================================= Access & backup tab

  const { connectBox } = window.AzaanParts;

  // settings changed on the server (calculation, restore): load them again and redraw
  async function reloadAll() {
    [saved, meta] = await Promise.all([api("GET", "/api/settings"), api("GET", "/api/meta")]);
    draft = clone(saved);
    render();
  }

  // ================================================================= Wi-Fi tab

  function renderWifi() {
    return [section("Wi-Fi", "Networks in range; tap one to connect. The device remembers networks and reconnects by itself.",
      window.AzaanParts.wifiPanel())];
  }

  // restart AzaanHome / restart or shut down the device (after a confirmation)
  async function power(action, title, text, okLabel, done) {
    if (!(await confirmBox(title, text, okLabel, action === "poweroff" ? "danger" : "primary"))) return;
    await api("POST", `/api/system/${action}`);
    close();
    toast(done);
  }

  function renderAccess() {
    const pinBox = h("div");
    const logBox = h("div", { class: "s-log" }, statusLine("muted", "Loading…"));

    (async () => {
      const st = await (await fetch("/api/auth")).json();
      const p1 = h("input", { type: "password", class: "s-input", inputmode: "numeric", "data-kbd": "numeric", autocomplete: "new-password" });
      const p2 = h("input", { type: "password", class: "s-input", inputmode: "numeric", "data-kbd": "numeric", autocomplete: "new-password" });
      pinBox.replaceChildren(
        statusLine(st.pin_set ? "ok" : "warning", st.pin_set ? "A PIN is set." : "No PIN yet – set one so other devices cannot change settings."),
        field(st.pin_set ? "New PIN" : "PIN", p1), field("Repeat", p2),
        h("div", { class: "s-row-wrap" },
          button(st.pin_set ? "Change PIN" : "Set PIN", async () => {
            if (p1.value !== p2.value) throw new ApiError(["The PINs do not match"]);
            await api("POST", "/api/auth/pin", { pin: p1.value });
            toast("PIN saved");
            render();
          }, "primary"),
          !st.local ? button("Log out", async () => { await api("POST", "/api/auth/logout"); close(); }) : null));
    })();

    const loadLog = async () => {
      try {
        const entries = await api("GET", "/api/log");
        logBox.replaceChildren(...(entries.length ? entries.slice(0, 200).map((e) =>
          h("div", { class: "s-log-row" }, h("time", {}, e.time.replace("T", " ").slice(5, 16)), h("span", { dir: "auto" }, e.message)))
          : [statusLine("muted", "No events yet.")]));
      } catch (e) { logBox.replaceChildren(statusLine("error", e.message)); }
    };
    loadLog();

    let withAudio = false;
    return [
      section("Device", "Restart AzaanHome or the whole device, or shut it down before unplugging the power.",
        h("div", { class: "s-row-wrap" },
          button("Restart AzaanHome", () => power("restart-app", "Restart AzaanHome?",
            "Only the app restarts; the screen is back in a few seconds.", "Restart", "AzaanHome is restarting…")),
          button("Restart device", () => power("reboot", "Restart the device?",
            "The whole device restarts; AzaanHome is back after about a minute.", "Restart", "The device is restarting – back in about a minute…")),
          button("Shut down", () => power("poweroff", "Shut the device down?",
            "Use this before unplugging the power. To start it again, unplug the power and plug it back in. No azaan or alarm sounds while it is off.",
            "Shut down", "The device is shutting down – unplug the power when the screen is dark."), "danger"))),
      section("Setup guide", "The step-by-step guide from the first start: Wi-Fi, time zone, prayer times, sound, PIN and connecting your phone.",
        h("div", { class: "s-row-wrap" }, button("Start the setup guide", () => { close(); window.AzaanSetup && window.AzaanSetup.open(); }, "primary"))),
      section("Connect from another device", "Open the app on a phone, tablet or computer in the same network (Wi-Fi). Settings, alarms and the calendar ask for the PIN there.", connectBox()),
      section("PIN for other devices", "The touch screen never asks for the PIN.", pinBox),
      section("Backup", "Settings, alarms and the prayer-times file in one .zip file.",
        h("label", { class: "s-check" }, h("input", { type: "checkbox", onchange: (e) => (withAudio = e.target.checked) }), " Include audio files"),
        h("div", { class: "s-row-wrap" },
          button("Download backup", () => { location.href = `/api/backup?audio=${withAudio}`; }, "primary"),
          filePicker("Restore backup…", ".zip,application/zip", async (f) => {
            if (!(await confirmBox("Restore backup?", "All settings are replaced by the backup. The current settings are kept as an automatic backup.", "Restore", "danger"))) return;
            const r = await api("POST", "/api/backup", f);
            [saved, meta] = await Promise.all([api("GET", "/api/settings"), api("GET", "/api/meta")]);
            draft = clone(saved);
            toast(`Backup restored${r.audio_files ? ` (${r.audio_files} audio files)` : ""}`);
            render();
          }))),
      section("Event log", "Azaan played or skipped, uploads, clock changes and errors.",
        button("Refresh", loadLog), logBox),
    ];
  }

  // ================================================================= Updates tab

  function renderUpdates() {
    const u = draft.updates;
    const box = h("div", { class: "s-update" }, statusLine("muted", "Loading…"));
    let timer = null;
    const when = (iso) => new Date(iso).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" });
    const poll = () => {
      clearTimeout(timer);
      timer = setTimeout(async () => {
        if (!box.isConnected) return; // another tab was opened
        try { show(await api("GET", "/api/update")); } catch { poll(); } // restarting: try again
      }, 2000);
    };
    const install = async (st) => {
      const ok = await confirmBox(`Update to AzaanHome ${st.available}?`,
        "The new version is installed next to this one and started after a test; your settings, audio and timetable stay as they are, and a backup is made first. If the new version does not start, the current one comes back by itself. The screen reloads when it is done.",
        "Update now", "primary");
      if (!ok) return;
      show(await api("POST", "/api/update/install"));
    };
    // release notes (Markdown from the changelog): headings and list items, everything else as text
    const notes = (md) => {
      const plain = (t) => t.replace(/\*\*(.+?)\*\*/g, "$1").replace(/`([^`]+)`/g, "$1");
      const out = [];
      let last = null;
      for (const line of (md || "No release notes.").split("\n")) {
        const head = line.match(/^#+\s+(.*)/), item = line.match(/^\s*[-*]\s+(.*)/);
        if (head) out.push(last = h("div", { class: "s-notes-h" }, plain(head[1])));
        else if (item) out.push(last = h("div", { class: "s-notes-li" }, plain(item[1])));
        else if (/^\s+\S/.test(line) && last) last.textContent += ` ${plain(line.trim())}`; // wrapped line
        else if (line.trim()) out.push(last = h("div", {}, plain(line)));
        else last = null;
      }
      return h("div", { class: "s-notes", dir: "auto" }, out);
    };
    const show = (st) => {
      const parts = [field("Installed version", h("strong", {}, `AzaanHome ${st.version}`),
        st.kind === "release" ? "" : "installed from git")];
      if (st.rolled_back) {
        parts.push(statusLine("error", `The update to ${st.rolled_back.failed} did not start and was undone – ${st.rolled_back.running} is running.`),
          h("div", { class: "s-row-wrap" }, button("OK", async () => show(await api("POST", "/api/update/dismiss")))));
      }
      if (st.busy) parts.push(statusLine("muted", st.progress || "Updating…"));
      else if (st.installed) parts.push(statusLine("ok", `AzaanHome ${st.installed} is installed and starts with the next restart${st.progress && /restart the device/.test(st.progress) ? " – restart the device to start it" : " (in a moment)"}.`));
      else if (st.error) parts.push(statusLine("error", `The last update did not work: ${st.error}`));
      if (st.available && st.latest) {
        parts.push(statusLine("warning", `AzaanHome ${st.available} is available${st.latest.published ? ` (released ${when(st.latest.published)})` : ""}.`),
          h("details", { class: "s-details", open: true }, h("summary", {}, "What's new"),
            notes(st.latest.notes)));
        if (st.kind === "release") {
          if (!st.busy) parts.push(h("div", { class: "s-row-wrap" }, button(`Update to ${st.available}`, () => install(st), "primary")));
        } else {
          parts.push(statusLine("muted", "This copy was installed from git: update it with git pull and deploy/install.sh."));
        }
      } else if (st.latest) {
        parts.push(statusLine("ok", "AzaanHome is up to date."));
      }
      parts.push(h("p", { class: "s-hint" }, st.checked ? `Last checked: ${when(st.checked)}` : "Not checked yet."),
        st.check_error ? statusLine("warning", `Checking did not work: ${st.check_error}`) : null,
        h("div", { class: "s-row-wrap" }, button("Check now", async () => show(await api("POST", "/api/update/check")))));
      box.replaceChildren(...parts.filter(Boolean));
      if (st.busy) poll();
    };
    api("GET", "/api/update").then(show, (e) => box.replaceChildren(statusLine("error", e.message)));
    return [
      section("Version", "New versions are published on GitHub; AzaanHome checks once a day.", box),
      section("How to update", null,
        field("Updates", segmented([["manual", "Manual"], ["automatic", "Automatic"]], () => u.mode, (v) => (u.mode = v)),
          u.mode === "automatic"
            ? "New versions are installed at night (00:00–05:00), never close to a prayer, alarm or timer"
            : "You see a notice here and on the Settings button, and decide when to update")),
    ];
  }

  // ================================================================= Extras tab

  function timeInput(get, set) {
    const i = h("input", { type: "time", class: "s-input s-time", value: get() });
    i.addEventListener("change", () => { if (i.value) { set(i.value); changed(); } });
    return i;
  }

  function coordInput(get, set, placeholder) {
    const i = h("input", { type: "text", class: "s-input", inputmode: "decimal", "data-kbd": "decimal",
      placeholder, value: get() === null || get() === undefined ? "" : String(get()) });
    i.addEventListener("input", () => {
      const v = i.value.trim().replace(",", ".");
      set(v === "" || v === "-" || Number.isNaN(Number(v)) ? null : Number(v));
      changed();
      updateQibla();
    });
    return i;
  }

  let qiblaBox = null;
  async function updateQibla() {
    if (!qiblaBox) return;
    const { latitude: lat, longitude: lon } = draft.location;
    if (lat === null || lon === null || lat === undefined || lon === undefined) {
      qiblaBox.replaceChildren(statusLine("muted", "Enter latitude and longitude to see the Qibla direction."));
      return;
    }
    try {
      const q = await api("GET", `/api/qibla?lat=${lat}&lon=${lon}`);
      const compass = h("div", { class: "s-compass", html:
        `<svg viewBox="0 0 100 100" aria-hidden="true"><circle cx="50" cy="50" r="46"/>` +
        `<text x="50" y="14">N</text><text x="90" y="54">E</text><text x="50" y="94">S</text><text x="10" y="54">W</text>` +
        `<g transform="rotate(${q.bearing} 50 50)"><path d="M50 14 L57 52 L50 46 L43 52 Z"/></g></svg>` });
      qiblaBox.replaceChildren(h("div", { class: "s-qibla" }, compass,
        h("div", {}, h("div", { class: "s-qibla-deg" }, `${q.bearing}° ${q.point}`),
          h("small", {}, "Clockwise from true north. A phone compass may show magnetic north."))));
    } catch (e) { qiblaBox.replaceChildren(statusLine("error", e.message)); }
  }

  function renderExtras() {
    const n = draft.night, r = draft.ramadan, x = draft.extras, d = draft.display;
    const minutesFmt = (v) => `${v} min`;
    qiblaBox = h("div");
    updateQibla();
    const dua = h("textarea", { class: "s-input s-textarea", dir: "auto", rows: 3, maxlength: 1000 });
    dua.value = x.dua_text;
    dua.addEventListener("input", () => { x.dua_text = dua.value; changed(); });

    return [
      section("Night mode", meta.backlight
        ? "Dims the screen backlight at night. Tap the screen to brighten it for a moment."
        : "Darkens the screen at night (this display has no backlight control, so the picture is dimmed). Tap to brighten it for a moment.",
        field("Night mode", toggle(() => n.enabled, (v) => (n.enabled = v))),
        n.enabled ? [
          field("Period", segmented([["prayers", "Isha to Fajr"], ["fixed", "Fixed times"]], () => n.mode, (v) => (n.mode = v))),
          n.mode === "prayers" ? [
            field("Starts after Isha", stepper(() => n.after_isha_minutes, (v) => (n.after_isha_minutes = v), { min: 0, max: 300, step: 5, format: minutesFmt })),
            field("Ends before Fajr", stepper(() => n.before_fajr_minutes, (v) => (n.before_fajr_minutes = v), { min: 0, max: 300, step: 5, format: minutesFmt })),
          ] : [
            field("From", timeInput(() => n.start, (v) => (n.start = v))),
            field("Until", timeInput(() => n.end, (v) => (n.end = v))),
          ],
          field("Brightness at night", slider(() => n.brightness, (v) => (n.brightness = v))),
          field("Bright after a tap", stepper(() => n.wake_seconds, (v) => (n.wake_seconds = v), { min: 5, max: 600, step: 5, format: (v) => `${v} s` })),
        ] : null),

      section("Ramadan", "Shows Imsak and a countdown to Iftar (or to Imsak at night).",
        field("Ramadan mode", segmented([["auto", "Automatic"], ["on", "On"], ["off", "Off"]], () => r.mode, (v) => (r.mode = v)),
          "Automatic: during the Hijri month of Ramadan"),
        field("Imsak", stepper(() => r.imsak_minutes, (v) => (r.imsak_minutes = v), { min: 0, max: 60, format: (v) => `${v} min before Fajr` })),
        field("Iftar / Imsak countdown", toggle(() => r.show_countdown, (v) => (r.show_countdown = v), { rerender: false }))),

      section("Extra times", "Shown in the prayer list (without azaan). They can also be used for alarms.",
        field("Imsak (outside Ramadan)", toggle(() => x.show_imsak, (v) => (x.show_imsak = v), { rerender: false })),
        field("Duha", toggle(() => x.show_duha, (v) => (x.show_duha = v))),
        x.show_duha ? field("Duha time", stepper(() => x.duha_minutes, (v) => (x.duha_minutes = v), { min: 5, max: 120, format: (v) => `${v} min after sunrise` })) : null,
        field("Islamic midnight", toggle(() => x.show_midnight, (v) => (x.show_midnight = v), { rerender: false }), "Half of the night, Maghrib to Fajr"),
        field("Last third of the night", toggle(() => x.show_last_third, (v) => (x.show_last_third = v), { rerender: false }))),

      section("Islamic days", null,
        field("Show special days", toggle(() => x.islamic_days, (v) => (x.islamic_days = v)),
          "Ramadan, Eid, Arafah, Ashura, White Days …"),
        x.islamic_days ? field("Friday: Surah Al-Kahf reminder", toggle(() => x.friday_kahf, (v) => (x.friday_kahf = v), { rerender: false })) : null),

      section("Dua after the azaan", "Shown on the screen while the azaan plays.",
        field("Show dua", toggle(() => x.dua_after_azaan, (v) => (x.dua_after_azaan = v))),
        x.dua_after_azaan ? dua : null),

      weatherSection(),

      section("Location and Qibla", "Only used for the Qibla direction. Example for Vienna: 48.2082, 16.3738.",
        field("Latitude", coordInput(() => draft.location.latitude, (v) => (draft.location.latitude = v), "e.g. 48.2082")),
        field("Longitude", coordInput(() => draft.location.longitude, (v) => (draft.location.longitude = v), "e.g. 16.3738")),
        qiblaBox,
        field("Show Qibla on the home screen", toggle(() => x.qibla_on_home, (v) => (x.qibla_on_home = v), { rerender: false }))),

      section("Appearance", null,
        field("Theme", segmented([["dark", "Dark"], ["light", "Light"]], () => d.theme, (v) => (d.theme = v)), "Night mode always uses dark"),
        field("Geometric background", toggle(() => d.pattern, (v) => (d.pattern = v), { rerender: false }))),
    ];
  }

  // Weather: on/off and the location, chosen with a place search (Open-Meteo); saved with the other settings.
  let weatherResults = null; // last search: list of places, or an error text
  function weatherSection() {
    const w = draft.weather;
    let query = "";
    const results = h("div", { class: "s-list w-results" });
    const showResults = () => {
      if (weatherResults === null) { results.replaceChildren(); return; }
      if (typeof weatherResults === "string") { results.replaceChildren(statusLine("error", weatherResults)); return; }
      if (!weatherResults.length) { results.replaceChildren(statusLine("muted", "No place found.")); return; }
      results.replaceChildren(...weatherResults.map((p) => h("button", { type: "button", class: "s-list-item",
        onclick: () => {
          w.name = p.label; w.latitude = p.latitude; w.longitude = p.longitude;
          weatherResults = null; changed(); render();
        } },
        h("span", { class: "s-li-main" },
          h("span", { class: "s-li-title", dir: "auto" }, p.label),
          h("span", { class: "s-li-sub" }, `${p.latitude.toFixed(3)}, ${p.longitude.toFixed(3)}${p.timezone ? ` · ${p.timezone}` : ""}`)),
        h("span", { class: "s-li-chev" }, "›"))));
    };
    let searched = "";
    const search = async () => {
      if (window.azaanKeyboard) window.azaanKeyboard.hide(); // the on-screen keyboard would hide the results
      if (query.trim().length < 2) { weatherResults = "Type at least 2 letters."; showResults(); return; }
      searched = query;
      results.replaceChildren(statusLine("muted", "Searching…"));
      try { weatherResults = await api("GET", `/api/weather/search?q=${encodeURIComponent(query)}`); }
      catch (e) { weatherResults = e.messages ? e.messages.join(" ") : String(e); }
      showResults();
    };
    const input = textInput(() => query, (v) => (query = v), { placeholder: "Place, e.g. London or Makkah", maxlength: 100 });
    input.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); search(); } });
    // touch screen: type the place, tap "Done" on the on-screen keyboard -> results
    input.addEventListener("blur", () => { if (query.trim().length >= 2 && query !== searched) search(); });
    showResults();
    return section("Weather", "Current weather and forecast on the home screen (from Open-Meteo, updated every 15 minutes).",
      field("Show weather", toggle(() => w.enabled, (v) => (w.enabled = v))),
      w.enabled ? [
        field("Location", h("span", { dir: "auto" }, w.name),
          `${Number(w.latitude).toFixed(3)}, ${Number(w.longitude).toFixed(3)}`),
        field("Change location", h("div", { class: "w-search" }, input, button("Search", search))),
        results,
        field("When offline", segmented([["hide", "Hide the weather"], ["forecast", "Show the forecast"]],
          () => w.offline, (v) => (w.offline = v)),
          w.offline === "forecast"
            ? "Shows this hour from the last forecast, marked as forecast (up to 16 days)"
            : "Without internet for over 30 minutes the weather disappears until it is back"),
      ] : null);
  }

  // ================================================================= Calendar tab (Google Calendar)
  // Account actions (client, sign-in, sign-out) act at once; which calendars are shown etc. is saved with "Save".

  let calStatus = null;
  function renderCalendar() {
    const c = draft.calendar;
    const box = h("div", {}, statusLine("muted", "Reading the calendar status…"));
    const load = async () => {
      try { calStatus = await api("GET", "/api/calendar/status"); }
      catch (e) { box.replaceChildren(statusLine("error", e.message)); return; }
      box.replaceChildren(...calendarAccount(calStatus));
      calsBox.replaceChildren(...calendarList(calStatus, c));
      localBox.replaceChildren(...localCalendars(calStatus, c, load));
      defaultBox.replaceChildren(...defaultCalendar(calStatus, c));
    };
    const calsBox = h("div"), localBox = h("div"), defaultBox = h("div");
    load();
    return [
      section("Calendars on this device", "Your own calendars, stored only on this device – no account needed. Events can repeat and have a reminder that rings like an alarm.", localBox),
      section("New events", null, defaultBox),
      section("Google accounts", "Optional: also show and edit your Google calendars.", box),
      section("Google calendars", "Which Google calendars are shown.", calsBox),
      section("Home screen", null,
        field("Show the next event", toggle(() => c.show_next, (v) => (c.show_next = v), { rerender: false }),
          "A box next to the weather (other devices without the PIN only see \"Busy\"). Off: no box; the calendar opens from the date or the calendar icon at the bottom.")),
    ];
  }

  function calendarAccount(st) {
    const reload = () => render();
    if (!st.client_configured) {
      const id = h("input", { type: "text", class: "s-input", placeholder: "…apps.googleusercontent.com", maxlength: 200 });
      const secret = h("input", { type: "text", class: "s-input", placeholder: "Client secret", maxlength: 200 });
      return [
        h("p", { class: "s-hint" }, "One-time setup: in the Google Cloud Console create a project, enable the Google Calendar API and an OAuth client of type “Desktop app” (see the README). Then upload its JSON file or paste its ID and secret here."),
        filePicker("Upload client JSON…", ".json,application/json", async (f) => {
          let data;
          try { data = JSON.parse(await f.text()); } catch { throw new ApiError(["That is not a JSON file"]); }
          await api("POST", "/api/calendar/client", data);
          toast("Google client saved"); reload();
        }),
        field("Client ID", id), field("Client secret", secret),
        h("div", { class: "s-row-wrap" }, button("Save client", async () => {
          await api("POST", "/api/calendar/client", { client_id: id.value, client_secret: secret.value });
          toast("Google client saved"); reload();
        }, "primary")),
      ];
    }
    const { button: signInButton, manual } = signInParts(st.connected ? "+ Add another account" : "Sign in with Google", reload);
    if (!st.connected) {
      return [
        st.error ? statusLine("error", st.error) : null,
        h("p", { class: "s-hint" }, "Sign in with the Google account whose calendar you want to see. On the touch screen it finishes by itself; on a phone or computer you paste one address afterwards. More accounts can be added later."),
        h("div", { class: "s-row-wrap" }, signInButton,
          button("Remove client", async () => {
            if (!(await confirmBox("Remove the Google client?", "You can add it again later.", "Remove", "danger"))) return;
            await api("DELETE", "/api/calendar/client");
            toast("Removed"); reload();
          })),
        manual,
      ].filter(Boolean);
    }
    const when = st.updated ? new Date(st.updated).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" }) : "not yet";
    return [
      st.offline ? statusLine("error", `Offline – showing events from ${when}`)
        : st.error ? statusLine("error", st.error) : statusLine("ok", `Last sync ${when}`),
      h("div", { class: "s-list c-accounts" }, st.accounts.map((a) => h("div", { class: "s-list-item c-account" },
        h("span", { class: "s-li-main" },
          h("span", { class: "s-li-title" }, a.email),
          h("span", { class: "s-li-sub" }, ((n) => `${n} calendar${n === 1 ? "" : "s"}`)(st.calendars.filter((c) => c.account === a.email).length))),
        button("Sign out", async () => {
          if (!(await confirmBox(`Sign out ${a.email}?`, "Its calendars are removed from this device. The Google Calendar itself is not changed.", "Sign out", "danger"))) return;
          await api("POST", `/api/calendar/logout?email=${encodeURIComponent(a.email)}`);
          toast("Signed out"); reload();
        }, "danger")))),
      h("div", { class: "s-row-wrap" }, signInButton,
        button("Sync now", async () => { await api("POST", "/api/calendar/sync"); toast("Syncing…"); setTimeout(reload, 2500); })),
      manual,
    ];
  }

  // "Sign in with Google" / "+ Add another account": on the Pi Google returns to the app by itself; on other devices
  // the address of the page Google ends on (127.0.0.1, cannot be reached) is pasted.
  // What trips people up on Google's screens (shown before signing in)
  const GOOGLE_TIPS = () => h("ul", { class: "c-tips" },
    h("li", {}, "If Google says “Google hasn’t verified this app”: tap ", h("strong", {}, "Advanced"), ", then ",
      h("strong", {}, "Go to … (unsafe)"), " – not the blue “Back to safety” (that ends the sign-in)."),
    h("li", {}, "On the last screen ", h("strong", {}, "tick all boxes"), " (see your calendars, see and edit events), then ",
      h("strong", {}, "Continue"), "."));

  function signInParts(label, reload) {
    const pasted = h("input", { type: "text", class: "s-input", placeholder: "http://127.0.0.1:8080/api/calendar/oauth/callback?…" });
    const manual = h("div", { class: "c-manual", hidden: true },
      GOOGLE_TIPS(),
      h("p", { class: "s-hint" }, "Sign in in the window that opened (choose the account there). Google then shows a page that cannot be reached (127.0.0.1) – that is expected. Copy that page’s whole address from the address bar and paste it here:"),
      pasted,
      h("div", { class: "s-row-wrap" }, button("Finish sign-in", async () => {
        await api("POST", "/api/calendar/oauth/finish", { url: pasted.value });
        toast("Google account added"); reload();
      }, "primary")));
    const signIn = button(label, async () => {
      const r = await api("POST", "/api/calendar/login");
      if (r.local) { // the Pi itself: the screen switches to Google and comes back to 127.0.0.1 = this app
        const go = await modal("Sign in with Google", h("div", {},
          h("p", { class: "s-hint" }, "The screen now switches to Google. Two things to know:"), GOOGLE_TIPS(),
          h("p", { class: "s-hint" }, "Afterwards you come back here by yourself.")), [["Cancel", false], ["Continue", true, "primary"]]);
        if (go) location.href = r.url;
        return;
      }
      window.open(r.url, "_blank", "noopener");
      manual.hidden = false;
    }, "primary");
    return { button: signIn, manual };
  }

  function calendarList(st, c) {
    if (!st.connected) return [statusLine("muted", "Not connected – sign in above to show your Google calendars here.")];
    const google = st.calendars.filter((x) => !x.local);
    if (!google.length) return [statusLine("muted", "No calendars yet – they appear after the first sync.")];
    const multi = st.accounts.length > 1;
    const out = [];
    for (const a of st.accounts) {
      const cals = google.filter((x) => x.account === a.email);
      if (!cals.length) continue;
      if (multi) out.push(h("h4", { class: "c-acc-head" }, a.email));
      out.push(...cals.map((cal) => field(cal.name,
        toggle(() => !c.hidden.includes(cal.key), (v) => {
          c.hidden = v ? c.hidden.filter((x) => x !== cal.key) : [...c.hidden, cal.key];
        }, { rerender: false }),
        `${cal.primary ? "Primary · " : ""}${cal.writable ? "can add events" : "read only"}`)));
    }
    return out;
  }

  // the calendar new events go to: one of this device's or a writable Google calendar
  function defaultCalendar(st, c) {
    const writable = st.calendars.filter((x) => x.writable);
    const name = (x) => (x.local ? `${x.name} (this device)` : `${x.name} (${x.account})`);
    return [field("New events go to", select(writable.map((x) => [x.key, name(x)]),
      () => c.default_calendar || st.default_calendar, (v) => (c.default_calendar = v)))];
  }

  // calendars on this device: show/hide, rename, colour, add, delete (saved at once; show/hide with Save)
  function localCalendars(st, c, reload) {
    const colors = (meta && meta.calendar_colors) || ["#3a7bd5", "#0b8043", "#e67c73", "#f6bf26", "#8e24aa", "#039be5"];
    const editCal = async (cal) => {
      const nameIn = h("input", { type: "text", class: "s-input", value: cal ? cal.name : "", maxlength: 60, placeholder: "Name, e.g. Family" });
      let color = cal ? cal.color : colors[(st.local_calendars.length) % colors.length];
      const swatches = h("div", { class: "c-swatches" });
      const drawSwatches = () => swatches.replaceChildren(...colors.map((col) => h("button", { type: "button",
        class: `c-swatch${col === color ? " on" : ""}`, style: `background:${col}`, "aria-label": col,
        onclick: () => { color = col; drawSwatches(); } })));
      drawSwatches();
      const err = h("div");
      const actions = [["Cancel", false]];
      if (cal && st.local_calendars.length > 1) actions.push(["Delete", "delete", "danger"]);
      actions.push(["Save", async () => {
        try {
          if (cal) await api("PATCH", `/api/calendar/local/${encodeURIComponent(cal.key)}`, { name: nameIn.value, color });
          else await api("POST", "/api/calendar/local", { name: nameIn.value, color });
          return true;
        } catch (e) { err.replaceChildren(statusLine("error", e.messages ? e.messages.join(" ") : String(e))); return false; }
      }, "primary"]);
      const r = await modal(cal ? "Edit calendar" : "New calendar", h("div", { class: "c-editor" }, nameIn, h("div", { class: "s-label" }, "Colour"), swatches, err), actions);
      if (r === "delete") {
        if (!(await confirmBox(`Delete “${cal.name}”?`, "The calendar and all its events are removed from this device.", "Delete", "danger"))) return;
        try { await api("DELETE", `/api/calendar/local/${encodeURIComponent(cal.key)}`); toast("Calendar deleted"); } catch (e) { showError(e); }
      } else if (r) toast("Calendar saved");
      reload();
    };
    return [
      ...st.local_calendars.map((cal) => h("div", { class: "c-local-cal" },
        h("span", { class: "c-dot", style: `background:${cal.color}` }),
        h("span", { class: "c-local-name", dir: "auto" }, cal.name),
        toggle(() => !c.hidden.includes(cal.key), (v) => {
          c.hidden = v ? c.hidden.filter((x) => x !== cal.key) : [...c.hidden, cal.key];
        }, { rerender: false }),
        button("Edit", () => editCal(cal)))),
      h("div", { class: "s-row-wrap" }, button("+ New calendar", () => editCal(null), "primary")),
    ];
  }

  window.AzaanSettings = { open, close, isOpen: () => !root.hidden };
})();
