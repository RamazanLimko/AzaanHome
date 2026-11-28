/* AzaanHome – building blocks shared by the settings screen and the setup guide:
   Wi-Fi (scan, connect, forget, country), prayer times calculated for a place, connecting another device (QR). */
(() => {
  "use strict";

  const UI = window.AzaanUI;
  const { h, api, statusLine, button, field, modal, confirmBox, showError } = UI;
  const kit = UI.kit({ changed: () => {}, render: () => {} });
  const toast = (m) => window.azaanToast && window.azaanToast(m);
  const errText = (e) => (e && e.messages ? e.messages.join(" ") : String(e && e.message ? e.message : e));

  // ================================================================= QR code and "connect from another device"

  // QR code as SVG (vendor/qrcode-generator); dark on white, so phone cameras read it in both themes
  function qrSvg(text) {
    if (typeof window.qrcode !== "function") return null;
    const qr = window.qrcode(0, "M");
    qr.addData(text);
    qr.make();
    const n = qr.getModuleCount(), m = 4; // quiet zone of 4 modules
    let d = "";
    for (let r = 0; r < n; r++) for (let c = 0; c < n; c++) if (qr.isDark(r, c)) d += `M${c + m} ${r + m}h1v1h-1z`;
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", `0 0 ${n + 2 * m} ${n + 2 * m}`);
    svg.setAttribute("class", "s-qr");
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", `QR code for ${text}`);
    svg.setAttribute("shape-rendering", "crispEdges");
    const bg = document.createElementNS(ns, "rect");
    bg.setAttribute("width", "100%");
    bg.setAttribute("height", "100%");
    bg.setAttribute("fill", "#fff");
    const path = document.createElementNS(ns, "path");
    path.setAttribute("d", d);
    path.setAttribute("fill", "#000");
    svg.append(bg, path);
    return svg;
  }

  // this device's current addresses and port, read live from the server
  function connectBox() {
    const box = h("div", { class: "s-connect" }, statusLine("muted", "Looking up the address…"));
    const load = async () => {
      let net;
      try { net = await api("GET", "/api/network"); } catch (e) { box.replaceChildren(statusLine("error", errText(e))); return; }
      if (net.only_this_device) {
        box.replaceChildren(statusLine("warning", "The app was started for this device only (AZAAN_HOST=127.0.0.1), so other devices cannot connect."));
        return;
      }
      if (!net.addresses.length) {
        box.replaceChildren(statusLine("warning", "No network connection – connect this device to Wi-Fi or a network cable first."),
          h("div", { class: "s-row-wrap" }, button("Refresh", load)));
        return;
      }
      const [main, ...others] = net.addresses;
      const via = (i) => (/^(wl|wlan)/.test(i) ? "Wi-Fi" : /^(eth|en)/.test(i) ? "network cable" : i);
      const label = (a) => [via(a.interface), a.kind === "vpn" ? "VPN" : a.kind === "public" ? "public" : ""].filter(Boolean).join(" · ");
      box.replaceChildren(
        h("div", { class: "s-connect-main" },
          qrSvg(main.url),
          h("div", { class: "s-connect-text" },
            h("div", { class: "s-connect-url" }, main.url),
            h("div", { class: "s-hint" }, `Address ${main.address} · port ${net.port}${label(main) ? ` · ${label(main)}` : ""}`),
            h("p", { class: "s-hint" }, "Scan the code with the phone's camera, or type the address into its browser."))),
        others.length || net.name ? h("div", { class: "s-connect-more" },
          h("div", { class: "s-label" }, "Also works"),
          ...others.map((a) => h("div", { class: "s-connect-alt" }, h("strong", {}, a.url), label(a) ? h("span", { class: "s-hint" }, ` ${label(a)}`) : null)),
          net.name ? h("div", { class: "s-connect-alt" }, h("strong", {}, net.name.url),
            h("span", { class: "s-hint" }, " by name – on most iPhones and computers, not on every Android phone")) : null) : null,
        h("p", { class: "s-hint" }, "The address can change when the router gives this device a new one; this page always shows the current one. To keep it fixed, reserve the address for this device in the router (DHCP reservation)."),
        h("div", { class: "s-row-wrap" }, button("Refresh", load)));
    };
    load();
    return box;
  }

  // ================================================================= place search and calculated prayer times

  function placeSearch(onPick, placeholder = "City, e.g. London or Makkah") {
    let query = "", searched = "";
    const results = h("div", { class: "w-results" });
    const show = (list) => {
      if (typeof list === "string") { results.replaceChildren(statusLine("error", list)); return; }
      if (!list.length) { results.replaceChildren(statusLine("muted", "No place found – try another spelling.")); return; }
      results.replaceChildren(...list.map((p) => h("button", { type: "button", class: "s-list-item",
        onclick: () => { results.replaceChildren(); onPick(p); } },
        h("span", { class: "s-li-main" },
          h("span", { class: "s-li-title", dir: "auto" }, p.label),
          h("span", { class: "s-li-sub" }, `${p.latitude.toFixed(3)}, ${p.longitude.toFixed(3)}${p.timezone ? ` · ${p.timezone}` : ""}`)),
        h("span", { class: "s-li-chev" }, "›"))));
    };
    const search = async () => {
      if (query.trim().length < 2) { show("Type at least 2 letters."); return; }
      searched = query;
      results.replaceChildren(statusLine("muted", "Searching…"));
      try { show(await api("GET", `/api/weather/search?q=${encodeURIComponent(query)}`)); }
      catch (e) { show(errText(e)); }
    };
    const input = kit.textInput(() => query, (v) => (query = v), { placeholder, maxlength: 100 });
    input.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); search(); } });
    input.addEventListener("blur", () => { if (query.trim().length >= 2 && query !== searched) search(); });
    return h("div", {}, h("div", { class: "w-search" }, input, button("Search", search)), results);
  }

  // the place is in another time zone than this device: offer to switch the device's time zone
  function tzFix(current, wanted) {
    const box = h("div", { class: "s-calc-tz" },
      statusLine("warning", `This device uses the time zone ${current}, the place is in ${wanted}. For the right times, both must match.`));
    box.append(h("div", { class: "s-row-wrap" }, button(`Use ${wanted.replace(/_/g, " ")} on this device`, async () => {
      try {
        await api("POST", "/api/time/timezone", { name: wanted });
        box.replaceChildren(statusLine("ok", `Time zone set to ${wanted.replace(/_/g, " ")}.`));
      } catch (e) { box.replaceChildren(statusLine("error", errText(e))); }
    }, "primary")));
    return box;
  }

  // Prayer times calculated for a place (also sets the weather and Qibla location). onDone(result) after saving.
  function calcPanel(onDone) {
    const box = h("div", { class: "s-calc" });
    let place = null, methods = null, method = "mwl", hanafi = false;
    const draw = () => {
      if (!place) {
        box.replaceChildren(placeSearch(async (p) => {
          place = p;
          try {
            const r = await api("GET", `/api/prayer-times/methods?country=${encodeURIComponent(p.country_code || "")}`);
            methods = r.methods;
            method = r.suggested.method;
            hanafi = r.suggested.hanafi;
          } catch (e) { methods = [{ value: "mwl", label: "Muslim World League" }]; }
          draw();
        }));
        return;
      }
      const methodSel = h("select", { class: "s-select" }, methods.map((m) =>
        h("option", { value: m.value, selected: m.value === method }, m.label)));
      methodSel.addEventListener("change", () => (method = methodSel.value));
      const hanafiBox = h("input", { type: "checkbox", checked: hanafi, onchange: (e) => (hanafi = e.target.checked) });
      const result = h("div");
      box.replaceChildren(
        field("Place", h("span", { dir: "auto" }, place.label), place.timezone || ""),
        field("Method", methodSel, "Suggested for this country; ask your mosque which one it uses"),
        h("label", { class: "s-check" }, hanafiBox, " Hanafi Asr (later Asr time, common in Turkey and South Asia)"),
        h("div", { class: "s-row-wrap" },
          button("Calculate prayer times", async () => {
            result.replaceChildren(statusLine("muted", "Calculating…"));
            try {
              const r = await api("POST", "/api/prayer-times/calculate", { name: place.label.split(",")[0], latitude: place.latitude,
                longitude: place.longitude, timezone: place.timezone, method, hanafi });
              result.replaceChildren(statusLine("ok", `Prayer times for ${place.label.split(",")[0]} are set (${r.csv.days} days).`),
                r.timezone_differs ? tzFix(r.system_timezone, place.timezone) : null);
              toast("Prayer times calculated");
              if (onDone) onDone(r, place);
            } catch (e) { result.replaceChildren(statusLine("error", errText(e))); }
          }, "primary"),
          button("Other place", () => { place = null; draw(); })),
        result,
        h("p", { class: "s-hint" }, "Calculated times can differ by a few minutes from your mosque's timetable. When you get the official timetable, upload it in Settings → Prayer times."));
    };
    draw();
    return box;
  }

  // ================================================================= Wi-Fi

  const bars = (signal) => h("span", { class: "s-wifi-bars", title: `${signal}%`, "aria-label": `signal ${signal}%` },
    [1, 30, 55, 80].map((t) => h("i", { class: signal >= t ? "on" : "" })));

  // onChange(status) after connecting/forgetting; options.compact: no saved-networks section
  function wifiPanel(onChange, options = {}) {
    const box = h("div", { class: "s-wifi" }, statusLine("muted", "Looking for Wi-Fi…"));
    let status = null, nets = null, local = true;
    api("GET", "/api/auth").then((a) => (local = a.local), () => {});

    const askPassword = (ssid, hidden = false) => {
      const name = kit.textInput(() => ssid || "", (v) => (ssid = v), { placeholder: "Network name", maxlength: 32 });
      const pw = h("input", { type: "password", class: "s-input", placeholder: "Password", maxlength: 63, autocomplete: "off" });
      const show = h("input", { type: "checkbox", onchange: (e) => (pw.type = e.target.checked ? "text" : "password") });
      const err = h("div");
      const body = h("div", { class: "s-wifi-form" },
        hidden ? name : h("p", { class: "s-hint" }, "Enter the Wi-Fi password (it is often on a sticker on the router)."),
        pw, h("label", { class: "s-check" }, show, " Show password"), err);
      return modal(hidden ? "Other network" : `Connect to “${ssid}”`, body, [["Cancel", false], ["Connect", async () => {
        if (!ssid) { err.replaceChildren(statusLine("error", "Enter the network name.")); return false; }
        err.replaceChildren(statusLine("muted", "Connecting… (this can take up to a minute)"));
        try {
          status = await api("POST", "/api/wifi/connect", { ssid, password: pw.value, hidden });
          return true;
        } catch (e) { err.replaceChildren(statusLine("error", errText(e))); return false; }
      }, "primary"]]);
    };

    const connect = async (n) => {
      if (n.active) {
        const forget = await modal(n.ssid, h("p", {}, `Connected${status.address ? ` · address ${status.address}` : ""}.`),
          [["Close", false], ["Forget this network", true, "danger"]]);
        if (forget) await forgetNet(n.ssid);
        return;
      }
      if (!local && !(await confirmBox("Change the Wi-Fi?", "This phone or computer may lose its connection to AzaanHome if the device moves to another network.", "Continue"))) return;
      let ok = false;
      if (n.secure && !n.saved) ok = await askPassword(n.ssid);
      else {
        try { status = await api("POST", "/api/wifi/connect", { ssid: n.ssid, password: "" }); ok = true; }
        catch (e) { ok = n.secure ? await askPassword(n.ssid) : (showError(e), false); }
      }
      if (ok) { toast(`Connected to ${status.network || n.ssid}`); if (onChange) onChange(status); load(false); }
    };

    const forgetNet = async (name) => {
      if (!(await confirmBox(`Forget “${name}”?`, "The device will not connect to it by itself any more.", "Forget", "danger"))) return;
      try { status = await api("POST", "/api/wifi/forget", { name }); toast("Network forgotten"); if (onChange) onChange(status); load(false); }
      catch (e) { showError(e); }
    };

    const countryBox = async () => {
      let list = [];
      try { list = await api("GET", "/api/wifi/countries"); } catch { /* shown empty */ }
      const sel = h("select", { class: "s-select" }, h("option", { value: "" }, "Choose your country…"),
        list.map((c) => h("option", { value: c.code, selected: c.code === status.country }, c.name)));
      return h("div", { class: "s-wifi-country" },
        statusLine("warning", "Wi-Fi is switched off until the country is set (Wi-Fi rules differ by country)."),
        field("Country", sel),
        h("div", { class: "s-row-wrap" }, button("Turn on Wi-Fi", async () => {
          if (!sel.value) throw new Error("Choose your country first.");
          status = await api("POST", "/api/wifi/country", { code: sel.value });
          toast("Wi-Fi country set");
          load(true);
        }, "primary")));
    };

    const draw = async () => {
      const parts = [];
      if (!status.available) { box.replaceChildren(statusLine("warning", status.message || "Wi-Fi is not available on this device.")); return; }
      parts.push(status.connected
        ? statusLine("ok", `Connected to ${status.network}${status.signal ? ` · signal ${status.signal}%` : ""}${status.address ? ` · ${status.address}` : ""}`)
        : statusLine("warning", "Not connected to Wi-Fi."));
      if (status.blocked) { parts.push(await countryBox()); box.replaceChildren(...parts); return; }
      if (nets === null) parts.push(statusLine("muted", "Searching for networks…"));
      else if (typeof nets === "string") parts.push(statusLine("error", nets));
      else if (!nets.length) parts.push(statusLine("muted", "No networks found. Move closer to the router and search again."));
      else {
        parts.push(h("div", { class: "s-list s-wifi-list" }, nets.map((n) => h("button", { type: "button", class: `s-list-item${n.active ? " active" : ""}`, onclick: () => connect(n) },
          h("span", { class: "s-li-main" },
            h("span", { class: "s-li-title", dir: "auto" }, n.ssid),
            h("span", { class: "s-li-sub" }, [n.active ? "Connected" : n.saved ? "Saved" : "", n.secure ? "🔒 secured" : "open network"].filter(Boolean).join(" · "))),
          bars(n.signal)))));
      }
      parts.push(h("div", { class: "s-row-wrap" },
        button("Search again", () => load(true)),
        button("Other network…", async () => { if (await askPassword("", true)) { toast("Connected"); if (onChange) onChange(status); load(false); } })));
      if (!options.compact && status.saved && status.saved.length) {
        parts.push(h("details", { class: "s-details" }, h("summary", {}, `Saved networks (${status.saved.length})`),
          h("div", { class: "s-list" }, status.saved.map((name) => h("div", { class: "s-list-item static" },
            h("span", { class: "s-li-main" }, h("span", { class: "s-li-title", dir: "auto" }, name)),
            button("Forget", () => forgetNet(name), "danger"))))));
      }
      if (!local) parts.push(statusLine("muted", "You are changing the Wi-Fi from another device: if the device moves to another network, this page loses its connection."));
      box.replaceChildren(...parts);
    };

    const load = async (rescan) => {
      try { status = await api("GET", "/api/wifi"); } catch (e) { box.replaceChildren(statusLine("error", errText(e))); return; }
      nets = null;
      await draw();
      if (!status.available || status.blocked) return;
      try { nets = await api("GET", `/api/wifi/networks?rescan=${rescan ? "true" : "false"}`); } catch (e) { nets = errText(e); }
      if (box.isConnected || !rescan) await draw();
    };
    load(true);
    return box;
  }

  window.AzaanParts = { qrSvg, connectBox, placeSearch, calcPanel, wifiPanel, errText };
})();
