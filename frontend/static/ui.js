/* AzaanHome – shared UI building blocks for the settings and alarm screens:
   DOM helper, API client (asks for the PIN when needed), sections/fields, buttons, dialogs, and
   touch-friendly controls. Controls are created through kit({changed, render}) so each screen decides
   what happens after a change. */
(() => {
  "use strict";

  function h(tag, attrs, ...children) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === undefined || v === null || v === false) continue;
      if (k === "class") e.className = v;
      else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
      else if (k === "html") e.innerHTML = v;
      else e.setAttribute(k, v === true ? "" : v);
    }
    for (const c of children.flat()) {
      if (c === null || c === undefined || c === false) continue;
      e.append(c instanceof Node ? c : document.createTextNode(String(c)));
    }
    return e;
  }

  class ApiError extends Error {
    constructor(messages, status = 0, detail = null) {
      super(messages.join("\n"));
      this.messages = messages;
      this.status = status;
      this.code = detail && typeof detail === "object" && !Array.isArray(detail) ? detail.code || null : null;
    }
  }

  function detailMessages(detail) {
    if (!detail) return ["Unknown error"];
    if (typeof detail === "string") return [detail];
    if (Array.isArray(detail)) return detail.map((d) => d.msg || JSON.stringify(d));
    if (detail.errors) return [].concat(detail.errors);
    if (detail.message) return [detail.message];
    return [JSON.stringify(detail)];
  }

  async function api(method, url, body, retried) {
    const init = { method, headers: {} };
    if (body instanceof Blob) init.body = body;
    else if (body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(body);
    }
    let r;
    try {
      r = await fetch(url, init);
    } catch {
      throw new ApiError(["Could not reach the app"]);
    }
    if (r.status === 401 && !retried) {
      if (await ensureAuth()) return api(method, url, body, true);
    }
    if (!r.ok) {
      let detail;
      try { detail = (await r.json()).detail; } catch { detail = r.statusText; }
      throw new ApiError(detailMessages(detail), r.status, detail);
    }
    const ct = r.headers.get("content-type") || "";
    return ct.includes("json") ? r.json() : r.blob();
  }

  function section(title, hint, ...children) {
    return h("section", { class: "s-section" },
      title ? h("h3", {}, title) : null,
      hint ? h("p", { class: "s-hint" }, hint) : null,
      ...children);
  }

  function field(label, control, hint) {
    return h("div", { class: "s-field" },
      h("div", { class: "s-label" }, h("span", {}, label), hint ? h("small", {}, hint) : null),
      h("div", { class: "s-control" }, control));
  }

  function button(label, onClick, variant = "") {
    const b = h("button", { type: "button", class: `s-btn ${variant}` }, label);
    b.addEventListener("click", async () => {
      b.disabled = true;
      try { await onClick(b); } catch (e) { showError(e); } finally { b.disabled = false; }
    });
    return b;
  }

  function filePicker(label, accept, onFile, variant = "") {
    const input = h("input", { type: "file", accept, hidden: true });
    const b = button(label, () => input.click(), variant);
    input.addEventListener("change", async () => {
      const f = input.files[0];
      input.value = "";
      if (!f) return;
      b.disabled = true;
      try { await onFile(f); } catch (e) { showError(e); } finally { b.disabled = false; }
    });
    return h("span", {}, b, input);
  }

  function statusLine(level, text) {
    return h("div", { class: `s-status ${level}` }, text);
  }

  function modal(title, body, actions) {
    return new Promise((resolve) => {
      const close = (v) => { overlay.remove(); resolve(v); };
      const overlay = h("div", { class: "s-modal-back" },
        h("div", { class: "s-modal", role: "dialog", "aria-modal": "true" },
          h("h3", {}, title),
          body,
          h("div", { class: "s-modal-actions" },
            actions.map(([label, value, variant]) => {
              const b = h("button", { type: "button", class: `s-btn ${variant || ""}` }, label);
              b.addEventListener("click", async () => {
                if (typeof value === "function") {
                  const r = await value();
                  if (r !== false) close(r);
                } else close(value);
              });
              return b;
            }))));
      document.body.append(overlay);
      const first = overlay.querySelector("input");
      if (first) setTimeout(() => first.focus(), 50);
    });
  }

  function showError(e) {
    const msgs = e && e.messages ? e.messages : [String(e && e.message ? e.message : e)];
    modal("Something went wrong", h("ul", { class: "s-errors" }, msgs.map((m) => h("li", {}, m))), [["OK", true, "primary"]]);
  }

  const confirmBox = (title, text, okLabel = "OK", variant = "primary") =>
    modal(title, h("p", {}, text), [["Cancel", false], [okLabel, true, variant]]);

  async function ensureAuth() {
    let st;
    try { st = await (await fetch("/api/auth")).json(); } catch { return false; }
    if (st.authenticated) return true;
    const pin = h("input", { type: "password", class: "s-input", inputmode: "numeric", autocomplete: "off", "data-kbd": "numeric" });
    const pin2 = h("input", { type: "password", class: "s-input", inputmode: "numeric", autocomplete: "off", "data-kbd": "numeric" });
    const err = h("p", { class: "s-error-text" });
    const creating = !st.pin_set;
    const body = h("div", { class: "s-pin" },
      h("p", {}, creating
        ? "Create a PIN (4–12 digits). Other devices will need it to change settings."
        : "Enter the PIN to change settings from this device."),
      field(creating ? "New PIN" : "PIN", pin),
      creating ? field("Repeat PIN", pin2) : null,
      err);
    return modal(creating ? "Create a PIN" : "PIN required", body, [
      ["Cancel", false],
      [creating ? "Create" : "Unlock", async () => {
        if (creating && pin.value !== pin2.value) { err.textContent = "The PINs do not match"; return false; }
        const r = await fetch(creating ? "/api/auth/pin" : "/api/auth/login", {
          method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ pin: pin.value }),
        });
        if (!r.ok) {
          err.textContent = detailMessages((await r.json()).detail).join(" ");
          return false;
        }
        return true;
      }, "primary"],
    ]);
  }

  // Controls that report changes through the screen's hooks.
  function kit(hooks) {
    const changed = () => hooks.changed && hooks.changed();
    const render = () => hooks.render && hooks.render();

    function toggle(get, set, { rerender = true } = {}) {
      const b = h("button", { type: "button", class: "s-toggle", role: "switch" }, h("span"));
      const paint = () => b.setAttribute("aria-checked", get() ? "true" : "false");
      b.addEventListener("click", () => {
        set(!get());
        paint();
        changed();
        if (rerender) render();
      });
      paint();
      return b;
    }

    function stepper(get, set, { min = 0, max = 999, step = 1, format = (v) => String(v), after, wrap = false } = {}) {
      const value = h("span", { class: "s-step-value" });
      const paint = () => (value.textContent = format(get()));
      function bump(dir) {
        const cur = get();
        let next = (cur ?? min) + dir * step;
        // wrap: 23 → 0 for hours, 59 → 0 for minutes
        next = wrap ? ((next - min) % (max - min + 1) + (max - min + 1)) % (max - min + 1) + min
          : Math.max(min, Math.min(max, next));
        if (next !== cur) {
          set(next);
          paint();
          changed();
          if (after) after();
        }
      }
      function repeatButton(label, dir, aria) {
        const b = h("button", { type: "button", class: "s-step-btn", "aria-label": aria }, label);
        let timer, delay;
        const stop = () => clearTimeout(timer);
        b.addEventListener("pointerdown", (e) => {
          e.preventDefault();
          bump(dir);
          delay = 450;
          const loop = () => { timer = setTimeout(() => { bump(dir); delay = Math.max(60, delay * 0.8); loop(); }, delay); };
          loop();
        });
        ["pointerup", "pointerleave", "pointercancel"].forEach((ev) => b.addEventListener(ev, stop));
        b.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") bump(dir); });
        return b;
      }
      paint();
      return h("div", { class: "s-stepper" }, repeatButton("−", -1, "Decrease"), value, repeatButton("+", 1, "Increase"));
    }

    function slider(get, set, { min = 0, max = 100, unit = "%" } = {}) {
      const out = h("span", { class: "s-slider-value" }, `${get()}${unit}`);
      const input = h("input", { type: "range", min, max, value: get(), class: "s-slider" });
      input.addEventListener("input", () => {
        set(Number(input.value));
        out.textContent = `${input.value}${unit}`;
        changed();
      });
      return h("div", { class: "s-slider-wrap" }, input, out);
    }

    function segmented(options, get, set, { rerender = true } = {}) {
      const wrap = h("div", { class: "s-seg", role: "radiogroup" });
      // repaint the highlight ourselves: with rerender: false nothing else would update it
      const paint = () => wrap.querySelectorAll("button").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.v === String(get()))));
      for (const [value, label] of options) {
        const b = h("button", { type: "button", role: "radio", "data-v": String(value), "aria-checked": String(get() === value) }, label);
        b.addEventListener("click", () => {
          set(value);
          paint();
          changed();
          if (rerender) render();
        });
        wrap.append(b);
      }
      return wrap;
    }

    function select(options, get, set, { rerender = false } = {}) {
      const s = h("select", { class: "s-select" },
        options.map(([v, label]) => h("option", { value: v, selected: v === get() }, label)));
      s.addEventListener("change", () => {
        set(s.value);
        changed();
        if (rerender) render();
      });
      return s;
    }

    function textInput(get, set, attrs = {}) {
      const i = h("input", { type: "text", class: "s-input", dir: "auto", value: get() ?? "", maxlength: 60, ...attrs });
      i.addEventListener("input", () => { set(i.value); changed(); });
      return i;
    }

    function segmentedColumn(options, get, set) {
      const wrap = h("div", { class: "s-radio-list", role: "radiogroup" });
      const paint = () => wrap.querySelectorAll("button").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.v === get())));
      for (const [value, label] of options) {
        wrap.append(h("button", { type: "button", role: "radio", "data-v": value,
          onclick: () => { set(value); paint(); changed(); } }, label));
      }
      paint();
      return wrap;
    }

    return { toggle, stepper, slider, segmented, select, textInput, segmentedColumn };
  }

  window.AzaanUI = {
    h, ApiError, detailMessages, api, section, field, button, filePicker, statusLine,
    modal, showError, confirmBox, ensureAuth, kit,
    toast: (m) => window.azaanToast && window.azaanToast(m),
  };
})();
