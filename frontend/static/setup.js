/* AzaanHome – setup guide: opens by itself on the touch screen at the first start (and from Settings → Access &
   backup). Wi-Fi, time zone, prayer times, sound and azaan recordings, PIN for other devices, connecting a phone.
   Every step can be skipped; the last page lists what is done and what is left. */
(() => {
  "use strict";

  const UI = window.AzaanUI;
  const { h, api, statusLine, button, field } = UI;
  const P = window.AzaanParts;
  const root = document.getElementById("setup");
  let step = 0, done = {}, timer = null;

  const STEPS = [
    { id: "welcome", title: "Welcome to AzaanHome", render: welcome, next: "Let's start" },
    { id: "wifi", title: "Connect to Wi-Fi", render: wifi },
    { id: "time", title: "Time zone and clock", render: time },
    { id: "prayers", title: "Prayer times", render: prayers },
    { id: "sound", title: "Speakers and azaan", render: sound },
    { id: "pin", title: "Protect the settings", render: pin },
    { id: "phone", title: "Use your phone or computer", render: phone },
    { id: "finish", title: "All set", render: finish, next: "Finish" },
  ];

  const p = (text) => h("p", { class: "g-text" }, text);
  const tip = (text) => h("p", { class: "g-tip" }, text);
  const errText = P.errText;

  // ================================================================= steps

  function welcome() {
    return [
      h("div", { class: "g-hero" }, "السلام عليكم"),
      p("Assalamu alaikum! AzaanHome shows the prayer times, plays the azaan and wakes you with alarms. This short guide sets up the most important things – it takes about five minutes."),
      h("ul", { class: "g-list" },
        h("li", {}, "Wi-Fi, time zone and your prayer times"),
        h("li", {}, "Speakers, azaan recordings and a PIN for the settings"),
        h("li", {}, "How to continue comfortably from your phone or computer")),
      tip("You can skip any step and do it later in Settings (the gear button on the home screen)."),
    ];
  }

  function wifi() {
    const panel = P.wifiPanel((st) => { if (st && st.connected) done.wifi = st.network; }, { compact: true });
    return [
      p("The internet keeps the clock exact (the Raspberry Pi has no clock battery), brings the weather and your calendar, and updates AzaanHome. Prayer times and the azaan also work without it."),
      panel,
      tip("Already connected, or connected by network cable? Then just continue.")
    ];
  }

  function time() {
    const box = h("div", {}, statusLine("muted", "Reading the clock…"));
    (async () => {
      let t;
      try { t = await api("GET", "/api/time"); } catch (e) { box.replaceChildren(statusLine("warning", "The clock cannot be read on this device.")); return; }
      const now = h("strong", { class: "g-clock" }, t.local.slice(11, 16));
      const sel = h("select", { class: "s-select" }, t.timezones.map((z) => h("option", { value: z, selected: z === t.timezone }, z.replace(/_/g, " "))));
      const msg = h("div");
      sel.addEventListener("change", async () => {
        try {
          await api("POST", "/api/time/timezone", { name: sel.value });
          const fresh = await api("GET", "/api/time");
          now.textContent = fresh.local.slice(11, 16);
          done.time = sel.value;
          msg.replaceChildren(statusLine("ok", `Time zone set to ${sel.value.replace(/_/g, " ")}.`));
        } catch (e) { msg.replaceChildren(statusLine("error", errText(e))); }
      });
      done.time = done.time || t.timezone;
      box.replaceChildren(
        field("Time now", now, t.synchronized ? "synchronised over the internet" : "not synchronised yet – it corrects itself once online"),
        field("Time zone", sel, "where this device is"),
        msg);
    })();
    return [p("Prayer times and alarms follow this clock. Check that the time zone is where you live; the time itself comes from the internet."), box];
  }

  function prayers() {
    const body = h("div");
    const choice = (title, text, onPick, current) => h("button", { type: "button", class: `g-choice${current ? " active" : ""}`, onclick: onPick },
      h("span", { class: "g-choice-title" }, title), h("span", { class: "g-choice-text" }, text));
    const show = (which) => {
      const cards = h("div", { class: "g-choices" },
        choice("Calculate for my city", "Search your city – the times are calculated for it", () => show("calc"), which === "calc"),
        choice("My mosque's timetable", "Upload the official timetable from your phone or computer", () => show("upload"), which === "upload"),
        choice("Later", "Keep the sample times for now", () => show("later"), which === "later"));
      let detail = null;
      if (which === "calc") {
        detail = P.calcPanel((r, place) => { done.prayers = `calculated for ${place.label.split(",")[0]}`; });
      } else if (which === "upload") {
        done.prayers = done.prayers || "upload";
        detail = h("div", { class: "g-box" },
          p("Most mosques publish a yearly timetable. Save it as a CSV file (a spreadsheet saved as “CSV”) with the columns: date, Fajr, Sunrise, Dhuhr, Asr, Maghrib, Isha – for example “Jan 1,06:07,07:45,12:03,13:57,16:14,17:52”."),
          p("Then, on your phone or computer, open AzaanHome (the last step of this guide shows how) and go to Settings → Prayer times → Upload CSV."));
      } else if (which === "later") {
        detail = h("div", { class: "g-box" },
          p("Until you set your own, the screen shows sample times calculated for Vienna, with an amber note at the top."),
          p("Later: Settings → Prayer times – upload your mosque's timetable or calculate the times for your city."));
      }
      body.replaceChildren(cards, detail || h("span"));
    };
    show(null);
    return [p("AzaanHome needs the prayer times of the place where you live. How do you want to set them?"), body];
  }

  function sound() {
    const box = h("div", {}, statusLine("muted", "Loading…"));
    (async () => {
      let settings, devices, files;
      try {
        [settings, devices, files] = await Promise.all([api("GET", "/api/settings"), api("GET", "/api/audio/devices"), api("GET", "/api/files/audio")]);
      } catch (e) { box.replaceChildren(statusLine("error", errText(e))); return; }
      const sel = h("select", { class: "s-select" }, devices.map((d) => h("option", { value: d.id, selected: d.id === settings.audio.device }, d.description)));
      const vol = h("input", { type: "range", min: 0, max: 100, step: 5, value: settings.audio.master_volume, class: "s-range" });
      const volText = h("span", { class: "g-vol" }, `${settings.audio.master_volume} %`);
      const save = async () => {
        settings.audio.device = sel.value;
        settings.audio.master_volume = Number(vol.value);
        try { settings = await api("PUT", "/api/settings", settings); done.sound = true; } catch (e) { UI.showError(e); }
      };
      sel.addEventListener("change", save);
      vol.addEventListener("input", () => (volText.textContent = `${vol.value} %`));
      vol.addEventListener("change", save);
      box.replaceChildren(
        field("Speakers", sel),
        field("Volume", h("div", { class: "g-volrow" }, vol, volText)),
        h("div", { class: "s-row-wrap" },
          button("Play a test sound", async () => { await save(); await api("POST", "/api/audio/test", { kind: "sound", file: "alarm", volume: 80 }); }, "primary"),
          button("Stop", () => api("POST", "/api/audio/stop"))),
        h("div", { class: "g-box" },
          h("strong", {}, files.length ? `Azaan recordings: ${files.length}` : "Azaan recordings"),
          p(files.length
            ? "Each prayer already has an azaan by Abdülkadir Şehitoğlu. Prefer another voice? Upload recordings from your phone or computer (Settings → Audio → Upload) and choose them per prayer in Settings → Prayers."
            : "There are no azaan recordings yet. Add them from your phone or computer: Settings → Audio → Upload (MP3 and other audio files), then choose one per prayer in Settings → Prayers."),
          p("Gentle alarm, timer and reminder melodies are already included.")));
    })();
    return [p("Choose the speakers and a comfortable volume, then play a test sound."), box];
  }

  function pin() {
    const box = h("div");
    (async () => {
      const st = await (await fetch("/api/auth")).json();
      const p1 = h("input", { type: "password", class: "s-input", inputmode: "numeric", "data-kbd": "numeric", autocomplete: "new-password", placeholder: "PIN (4–12 digits)" });
      const p2 = h("input", { type: "password", class: "s-input", inputmode: "numeric", "data-kbd": "numeric", autocomplete: "new-password", placeholder: "Repeat the PIN" });
      const msg = h("div");
      if (st.pin_set) done.pin = true;
      box.replaceChildren(
        st.pin_set ? statusLine("ok", "A PIN is set. You can change it here or skip this step.") : null,
        h("div", { class: "g-pin" }, p1, p2),
        h("div", { class: "s-row-wrap" }, button(st.pin_set ? "Change PIN" : "Set PIN", async () => {
          if (p1.value !== p2.value) { msg.replaceChildren(statusLine("error", "The two PINs are not the same.")); return; }
          try {
            await api("POST", "/api/auth/pin", { pin: p1.value });
            done.pin = true;
            p1.value = p2.value = "";
            msg.replaceChildren(statusLine("ok", "PIN saved. Remember it – phones and computers ask for it once."));
          } catch (e) { msg.replaceChildren(statusLine("error", errText(e))); }
        }, "primary")),
        msg);
    })();
    return [
      p("Everyone on your home network can open AzaanHome on their phone. With a PIN, only people who know it can change settings and alarms; looking at the times and stopping the azaan stay open to all."),
      box,
      tip("This touch screen never asks for the PIN. Without a PIN, the first phone that opens the settings is asked to create one."),
    ];
  }

  function phone() {
    return [
      p("Typing is easier on your phone, tablet or computer. Connect it to the same Wi-Fi as this device and scan the code (or type the address):"),
      P.connectBox(),
      h("div", { class: "g-box" },
        h("strong", {}, "What you can do there"),
        h("ul", { class: "g-list" },
          h("li", {}, "upload azaan recordings and your mosque's timetable"),
          h("li", {}, "set alarms, the weather location and night mode"),
          h("li", {}, "connect your Google Calendar"))),
    ];
  }

  function finish() {
    const box = h("div", {}, statusLine("muted", "Checking…"));
    (async () => {
      let state, files, auth;
      try { [state, files, auth] = await Promise.all([api("GET", "/api/meta"), api("GET", "/api/files/audio"), (await fetch("/api/auth")).json()]); }
      catch (e) { box.replaceChildren(statusLine("error", errText(e))); return; }
      let net = null;
      try { net = await api("GET", "/api/wifi"); } catch { /* not on a Pi */ }
      const csv = state.csv;
      const row = (ok, title, text) => h("li", { class: ok ? "ok" : "todo" }, h("span", { class: "g-mark" }, ok ? "✓" : "○"),
        h("span", {}, h("strong", {}, title), h("span", { class: "g-sub" }, text)));
      box.replaceChildren(h("ul", { class: "g-check" },
        row(!net || !net.available || net.connected, "Internet", net && net.available ? (net.connected ? `Wi-Fi: ${net.network}` : "not connected – Settings → Wi-Fi") : "connected by cable or not managed here"),
        row(!csv.sample && csv.loaded, "Prayer times", csv.sample ? "sample times – Settings → Prayer times" : csv.source && csv.source.kind === "calculated" ? `calculated for ${csv.source.place}` : "your timetable"),
        row(files.length > 0, "Azaan recordings", files.length ? `${files.length} uploaded` : "none yet – Settings → Audio (from your phone)"),
        row(auth.pin_set, "PIN for other devices", auth.pin_set ? "set" : "not set – Settings → Access & backup")),
        p("Settings are always behind the gear button on the home screen. This guide: Settings → Access & backup → Start the setup guide."));
    })();
    return [box];
  }

  // ================================================================= frame

  function draw() {
    const s = STEPS[step];
    const last = step === STEPS.length - 1;
    const dots = h("div", { class: "g-dots", "aria-label": `Step ${step + 1} of ${STEPS.length}` },
      STEPS.map((_, i) => h("i", { class: i === step ? "on" : i < step ? "past" : "" })));
    const back = step > 0 ? h("button", { type: "button", class: "s-btn", onclick: () => go(step - 1) }, "‹ Back") : h("span");
    const skip = step > 0 && !last ? h("button", { type: "button", class: "s-btn g-skip", onclick: () => go(step + 1) }, "Skip") : null;
    const next = h("button", { type: "button", class: "s-btn primary", onclick: () => (last ? finishGuide() : go(step + 1)) },
      s.next || "Next ›");
    const body = h("div", { class: "g-body" }, s.render());
    root.replaceChildren(h("div", { class: "g-card", role: "dialog", "aria-modal": "true", "aria-label": "Setup guide" },
      h("header", { class: "g-head" },
        h("div", { class: "g-step" }, `Step ${step + 1} of ${STEPS.length}`), dots,
        h("button", { type: "button", class: "g-close", "aria-label": "Close the guide", title: "Close (continue later)", onclick: () => close() }, "✕")),
      h("h2", { class: "g-title" }, s.title),
      body,
      h("footer", { class: "g-foot" }, back, h("span", { class: "g-spacer" }), skip, next)));
    body.scrollTop = 0;
  }

  function go(i) {
    step = Math.max(0, Math.min(STEPS.length - 1, i));
    draw();
  }

  async function finishGuide() {
    try { await api("POST", "/api/setup/done"); } catch { /* shown again next time */ }
    close();
    window.azaanToast && window.azaanToast("Setup finished – Bismillah!");
  }

  function open() {
    step = 0;
    done = {};
    root.hidden = false;
    document.body.classList.add("setup-open");
    draw();
  }

  // closing without finishing: the guide comes back at the next start of the touch screen
  function close() {
    root.hidden = true;
    document.body.classList.remove("setup-open");
    root.replaceChildren();
    clearTimeout(timer);
  }

  window.AzaanSetup = { open, close, isOpen: () => !root.hidden };
})();
