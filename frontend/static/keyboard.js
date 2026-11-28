/* On-screen keyboard for the touch screen (only active in kiosk mode, ?kiosk=1).
   Layouts: English, Arabic, symbols, and a number pad for PIN/number fields (data-kbd="numeric"). */
(() => {
  "use strict";
  if (!document.documentElement.classList.contains("kiosk")) return;

  const LAYOUTS = {
    en: ["1234567890", "qwertyuiop", "asdfghjkl'", "⇧zxcvbnm-⌫"],
    ar: ["1234567890", "ضصثقفغعهخحجد", "شسيبلاتنمكطذ", "ئءؤرىةوزظ⌫"],
    sym: ["1234567890", "-/:;()&@\"", ".,?!'#%*+=", "_[]{}<>~|⌫"],
  };
  const NUMPAD = ["123", "456", "789", "⌫0✓"];
  const DECIMAL = ["123", "456", "789", "-0.", "⌫✓"];
  const TEXT_TYPES = new Set(["text", "search", "password", "tel", "url", "email"]);

  let target = null, layout = "en", shift = false;
  const kb = document.createElement("div");
  kb.className = "osk";
  kb.hidden = true;
  kb.setAttribute("aria-hidden", "true");
  document.body.append(kb);

  // keep focus in the input while tapping keys
  kb.addEventListener("pointerdown", (e) => e.preventDefault());
  kb.addEventListener("mousedown", (e) => e.preventDefault());

  function key(label, action, cls = "") {
    const b = document.createElement("button");
    b.type = "button";
    b.className = `osk-key ${cls}`;
    b.textContent = label;
    b.addEventListener("click", () => action(label));
    return b;
  }

  function insert(text) {
    if (!target) return;
    const max = target.maxLength > 0 ? target.maxLength : Infinity;
    const start = target.selectionStart ?? target.value.length;
    const end = target.selectionEnd ?? target.value.length;
    if (target.value.length - (end - start) + text.length > max) return;
    target.setRangeText(text, start, end, "end");
    target.dispatchEvent(new Event("input", { bubbles: true }));
  }

  function backspace() {
    if (!target) return;
    let start = target.selectionStart ?? target.value.length;
    const end = target.selectionEnd ?? target.value.length;
    if (start === end && start > 0) {
      // remove a whole surrogate pair (emoji/rare characters)
      const code = target.value.charCodeAt(start - 1);
      start -= code >= 0xdc00 && code <= 0xdfff && start > 1 ? 2 : 1;
    }
    target.setRangeText("", start, end, "end");
    target.dispatchEvent(new Event("input", { bubbles: true }));
  }

  function moveCaret(dir) {
    if (!target) return;
    const pos = Math.max(0, Math.min(target.value.length, (target.selectionStart ?? 0) + dir));
    target.setSelectionRange(pos, pos);
  }

  function done() {
    if (target) target.blur();
    hide();
  }

  function render() {
    kb.replaceChildren();
    const decimal = target && target.dataset.kbd === "decimal";
    const numeric = target && (decimal || target.dataset.kbd === "numeric" || target.inputMode === "numeric");
    kb.classList.toggle("numeric", !!numeric);
    if (numeric) {
      for (const row of decimal ? DECIMAL : NUMPAD) {
        const r = document.createElement("div");
        r.className = "osk-row";
        for (const ch of row) {
          if (ch === "⌫") r.append(key("⌫", backspace, "fn"));
          else if (ch === "✓") r.append(key("Done", done, "fn primary"));
          else r.append(key(ch, insert));
        }
        kb.append(r);
      }
      return;
    }
    const rows = LAYOUTS[layout];
    rows.forEach((row) => {
      const r = document.createElement("div");
      r.className = "osk-row";
      for (const ch of row) {
        if (ch === "⇧") r.append(key("⇧", () => { shift = !shift; render(); }, `fn${shift ? " active" : ""}`));
        else if (ch === "⌫") r.append(key("⌫", backspace, "fn"));
        else {
          const label = shift && layout === "en" ? ch.toUpperCase() : ch;
          r.append(key(label, (l) => { insert(l); if (shift) { shift = false; render(); } }));
        }
      }
      kb.append(r);
    });
    const bottom = document.createElement("div");
    bottom.className = "osk-row";
    bottom.append(
      key(layout === "sym" ? "abc" : "?123", () => { layout = layout === "sym" ? "en" : "sym"; render(); }, "fn"),
      key(layout === "ar" ? "EN" : "عربي", () => { layout = layout === "ar" ? "en" : "ar"; render(); }, "fn"),
      key("‹", () => moveCaret(-1), "fn"),
      key("space", () => insert(" "), "space"),
      key("›", () => moveCaret(1), "fn"),
      key("Done", done, "fn primary"));
    kb.append(bottom);
  }

  function show(input) {
    target = input;
    render();
    kb.hidden = false;
    document.body.classList.add("osk-open");
    document.documentElement.style.setProperty("--osk-height", `${kb.offsetHeight}px`);
    setTimeout(() => keepVisible(input), 30);
  }

  // Scroll the nearest scrollable container so the input sits just above the keyboard.
  function keepVisible(input) {
    const limit = window.innerHeight - kb.offsetHeight - 12;
    const rect = input.getBoundingClientRect();
    if (rect.bottom <= limit && rect.top >= 0) return;
    let box = input.parentElement;
    while (box && box !== document.body) {
      const style = getComputedStyle(box);
      if (/(auto|scroll)/.test(style.overflowY) && box.scrollHeight > box.clientHeight) break;
      box = box.parentElement;
    }
    if (!box || box === document.body) return;
    box.scrollTop += rect.bottom - limit + Math.min(40, Math.max(0, limit - rect.height) / 3);
  }

  function hide() {
    target = null;
    kb.hidden = true;
    document.body.classList.remove("osk-open");
  }

  document.addEventListener("focusin", (e) => {
    const el = e.target;
    if (((el instanceof HTMLInputElement && TEXT_TYPES.has(el.type)) || el instanceof HTMLTextAreaElement) && !el.readOnly) show(el);
  });
  document.addEventListener("focusout", (e) => {
    if (e.target === target) setTimeout(() => { if (document.activeElement !== target) hide(); }, 0);
  });

  window.azaanKeyboard = { hide };
})();
