// Shared interface pieces: the form sheet, the tooltip, the toast and small card parts.

import { $, el, icon, state } from "./core.js";
import { dateBox, monthBox } from "./calendar.js";

// ---------- tooltip ----------

export function showTip(nodes, x, y) {
  const tip = $("tooltip");
  tip.replaceChildren(...nodes);
  tip.hidden = false;
  const r = tip.getBoundingClientRect();
  let left = x + 14, top = y + 14;
  if (left + r.width > window.innerWidth - 8) left = x - r.width - 14;
  if (top + r.height > window.innerHeight - 8) top = y - r.height - 14;
  tip.style.left = Math.max(8, left) + "px";
  tip.style.top = Math.max(8, top) + "px";
}

export function hideTip() {
  $("tooltip").hidden = true;
}

export const tipRows = (title, total, rows = []) => [
  el("div", { class: "tt-title", text: title }),
  el("div", { class: "tt-total", text: total }),
  ...rows.map(([name, value]) => el("div", { class: "tt-row" }, el("span", { text: name }), el("span", { text: value }))),
];

// ---------- hover hints ----------
//
// Every `title` in the app shows as a soft-UI hint instead of the browser's own box. installTips()
// is called once at boot: on first hover an element's title moves to data-tip (so the browser never
// shows its own) and the hint appears below it after a short pause, at once when moving from one
// hint to the next. Mouse only; any press, key or scroll hides it.

let tipNode = null, tipFor = null, tipTimer = null;

function placeHint(target) {
  const r = target.getBoundingClientRect();
  const w = tipNode.offsetWidth, h = tipNode.offsetHeight;
  const top = r.bottom + 8 + h > window.innerHeight - 8 ? r.top - h - 8 : r.bottom + 8;
  const left = Math.min(Math.max(8, r.left + r.width / 2 - w / 2), window.innerWidth - w - 8);
  tipNode.style.top = Math.max(8, top) + "px";
  tipNode.style.left = left + "px";
}

function showHint(target) {
  tipNode ??= el("div", { class: "hint-tip", popover: "manual", role: "tooltip" });
  if (tipNode.matches(":popover-open")) tipNode.hidePopover();
  // Inside an open sheet, or a modal dialog would cover it.
  (target.closest("dialog") || document.body).append(tipNode);
  tipNode.textContent = target.dataset.tip;
  tipNode.showPopover();
  placeHint(target);
}

function hideHint() {
  clearTimeout(tipTimer);
  tipFor = null;
  if (tipNode?.matches(":popover-open")) tipNode.hidePopover();
}

export function installTips() {
  document.addEventListener("pointerover", (e) => {
    if (e.pointerType !== "mouse") return;
    const target = e.target.closest?.("[title], [data-tip]");
    if (target?.hasAttribute("title")) {
      const text = target.getAttribute("title");
      target.removeAttribute("title");
      target.dataset.tip = text;
      if (target.getAttribute("aria-label") !== text) target.setAttribute("aria-description", text);
    }
    if (target === tipFor) return;
    const warm = tipNode?.matches(":popover-open");
    hideHint();
    if (!target?.dataset.tip) return;
    tipFor = target;
    tipTimer = setTimeout(() => showHint(target), warm ? 0 : 450);
  }, true);
  document.addEventListener("pointerout", (e) => {
    if (tipFor && !tipFor.contains(e.relatedTarget)) hideHint();
  }, true);
  for (const type of ["pointerdown", "keydown", "wheel"]) document.addEventListener(type, hideHint, true);
  window.addEventListener("scroll", hideHint, true);
  window.addEventListener("hashchange", hideHint);
}

// ---------- toast ----------

let toastTimer;
export function toast(message) {
  const node = $("toast");
  node.textContent = message;
  node.hidden = false;
  clearTimeout(toastTimer);
  // Long messages (a sync or check result) stay up long enough to read.
  toastTimer = setTimeout(() => { node.hidden = true; }, Math.max(2600, message.length * 60));
}

// ---------- small parts ----------

export const card = (attrs, ...children) => el("section", { ...attrs, class: `card ${attrs.class || ""}` }, ...children);

export const cardHead = (title, ...actions) =>
  el("div", { class: "card-head" }, el("h2", { text: title, style: "margin-right:auto" }), ...actions);

// Fixed costs (rent, EMIs, SIPs) are hidden from Home's pie, Spend's Days chart and Analyse unless
// this eye is pressed. One setting for all three, remembered in this browser. `cls` sizes the button.
export const showFixed = () => { try { return localStorage.getItem("budgy.showFixed") === "1"; } catch { return false; } };
export function fixedToggle(onChange, cls = "small") {
  const on = showFixed();
  const label = on ? "Hide fixed costs" : "Show fixed costs";
  return el("button", { type: "button", class: `icon-btn ${cls}`, title: label, "aria-label": label, "aria-pressed": String(on),
    onclick: () => { try { localStorage.setItem("budgy.showFixed", on ? "0" : "1"); } catch { /* not kept */ } onChange(); } },
    icon(on ? "eye" : "eye-off"));
}

export function addButton(label, onclick) {
  return el("button", { type: "button", class: "btn small", onclick }, icon("plus"), label);
}

// The strip of figures over Spend and Analyse, worded the same in both: a short label, the value,
// any detail in the hover hint. A figure with nothing to say (value null) is left out.
export const fact = (label, value, { cls = "", hint, onclick } = {}) => value == null ? null
  : el(onclick ? "button" : "div", { type: onclick ? "button" : null, class: `fact ${onclick ? "link-fact" : ""}`, title: hint, onclick },
    el("span", { text: label }), el("b", { class: cls, text: value }));

// "vs October: +12%". `more` is how much more there was than before, in percent (null: nothing then).
// `goodWhenUp` colours it: more spending is bad (false), more income good (true), null leaves it plain.
export function changeFact(name, more, what, goodWhenUp) {
  if (more == null) return null;
  const cls = !more || goodWhenUp == null ? "" : (more > 0) === goodWhenUp ? "up" : "down";
  return fact(`vs ${name}`, more ? `${more > 0 ? "+" : "−"}${Math.abs(more)}%` : "same",
    { cls, hint: more ? `${Math.abs(more)}% ${more > 0 ? "more" : "less"} ${what} than ${name}` : `The same as ${name}` });
}

// Each pair is [name, value, class, hover hint].
export function stats(pairs) {
  return el("dl", { class: "stats" }, pairs.map(([name, value, cls, tip]) =>
    el("div", { class: "stat", title: tip || null }, el("dt", { text: name }), el("dd", { text: value, class: cls || "" }))));
}

// A row in a list: title and sub-line on the left, amount and side-note on the right.
export function row({ title, sub, amount, side, amountClass = "", onclick, label }) {
  const parts = [
    el("span", { class: "row-title" }, title),
    el("span", { class: `row-amount ${amountClass}`, text: amount }),
    sub != null && el("span", { class: "row-sub" }, sub),
    side != null && el("span", { class: "row-side" }, side),
  ];
  return onclick
    ? el("button", { type: "button", class: "row", onclick, "aria-label": label }, parts)
    : el("div", { class: "row" }, parts);
}

// Replace only the children that changed, so a note being listened to, a log left open or a
// dropdown in use stays put when the rest is drawn again. `items`: [key, signature, build].
export function patch(box, items) {
  const old = new Map([...box.children].map((c) => [c.dataset.key, c]));
  const same = items.length === box.children.length
    && items.every(([key, sig], i) => box.children[i].dataset.key === key && box.children[i].dataset.sig === sig);
  if (same) return;
  box.replaceChildren(...items.map(([key, sig, build]) => {
    const was = old.get(key);
    if (was && was.dataset.sig === sig) return was;
    const node = build();
    node.dataset.key = key;
    node.dataset.sig = sig;
    return node;
  }));
}

// Some sheets are wider than the rest (bonds' schedule tables, a person's calendar); back to
// normal once closed.
export function wide() {
  const dialog = $("sheet");
  if (dialog.classList.contains("wide")) return;
  dialog.classList.add("wide");
  dialog.addEventListener("close", () => dialog.classList.remove("wide"), { once: true });
}

// ---------- an information sheet ----------

// The same dialog as the form sheet, holding whatever is given: a panel of choices, or help text.
export function openPanel(title, ...content) {
  const dialog = $("sheet");
  dialog.replaceChildren(
    el("div", { class: "sheet-head" },
      el("h2", { id: "sheet-title", text: title }),
      el("button", { type: "button", class: "icon-btn", "aria-label": "Close", onclick: () => dialog.close() }, icon("close"))),
    ...content.flat(Infinity).filter((c) => c != null && c !== false && c !== ""));
  if (!dialog.open) dialog.showModal();
}

export function openInfo(title, ...content) {
  openPanel(title, ...content, el("div", { class: "sheet-actions" },
    el("button", { type: "button", class: "btn primary", onclick: () => $("sheet").close() }, "Got it")));
}

// ---------- tag field ----------
//
// Tags typed as chips: a comma or Enter turns what was typed into a tag, which pops in so you
// can see it was taken. Backspace in the empty box removes the last one, × removes any.
// While typing, existing tags that match are suggested: Enter takes the highlighted one,
// a comma takes exactly what was typed (a new tag). The value is the tags joined with ", "
// (text still being typed counts too).
//
// The same box picks one name (type "name": the person money is lent to or borrowed from):
// one chip at most, names keep their capitals, the names used before are offered as soon as
// the box is focused, and a typed name that matches one but for case takes that one's spelling.

const MAX_TAG = 30; // ledger._clean_tags allows the same
const cleanTag = (t) => t.split(/\s+/).filter(Boolean).join(" ").replace(/^#+/, "").toLowerCase();
const cleanName = (t) => t.split(/\s+/).filter(Boolean).join(" ");
const TAGS = { clean: cleanTag, max: MAX_TAG, known: () => state.meta?.tags || [], noun: "tag", listLabel: "Your tags" };
const NAMES = { clean: cleanName, max: 40, known: () => state.meta?.debt_people || [], noun: "name", listLabel: "Names used before", single: true };

function flash(node, cls) {
  node.classList.remove(cls);
  void node.offsetWidth; // restart the animation if it is already running
  node.classList.add(cls);
  node.addEventListener("animationend", () => node.classList.remove(cls), { once: true });
}

function tagInput(start, placeholder, id, kind = TAGS) {
  const { clean, max, known, noun, single } = kind;
  const same = (a, b) => a.toLowerCase() === b.toLowerCase();
  const tags = new Map(); // name -> chip
  const text = el("input", { type: "text", id, class: "tag-text", autocomplete: "off", enterkeyhint: "done" });
  const box = el("div", { class: "input tag-input" }, text);
  const changed = () => text.dispatchEvent(new Event("change", { bubbles: true }));
  const showPlaceholder = () => {
    text.placeholder = tags.size ? "" : placeholder || "";
    if (single) text.hidden = tags.size > 0; // one name: the chip stands in for the box
  };

  function remove(name) {
    tags.get(name)?.remove();
    tags.delete(name);
    showPlaceholder();
    changed();
  }

  // Returns false when the text can't be a tag, so it stays in the box to be fixed.
  function add(raw, { quiet = false } = {}) {
    let name = clean(raw);
    if (!name) return true;
    if (name.length > max) { flash(box, "bad"); return false; }
    if (single) name = known().find((k) => same(k, name)) ?? name;
    if (tags.has(name)) { flash(tags.get(name), "again"); return true; }
    if (single && tags.size) return false;
    const chip = el("span", { class: "tag-chip" }, el("span", { text: name }),
      el("button", { type: "button", class: "tag-x", "aria-label": `Remove ${noun} ${name}`,
        onclick: () => { remove(name); text.focus(); } }, icon("close")));
    tags.set(name, chip);
    box.insertBefore(chip, text);
    if (!quiet) { flash(chip, "new"); changed(); }
    showPlaceholder();
    return true;
  }

  const commit = () => { if (add(text.value)) text.value = ""; };

  // ----- suggestions from the tags already in use (state.meta.tags, refreshed after each save) -----
  const list = el("div", { class: "picker tag-suggest", popover: "manual", role: "listbox", "aria-label": kind.listLabel });
  let shown = [], active = 0;
  const place = () => {
    const r = box.getBoundingClientRect();
    list.style.minWidth = Math.min(r.width, 260) + "px";
    const below = window.innerHeight - r.bottom - 8;
    list.style.top = (list.offsetHeight > below && r.top > below ? r.top - list.offsetHeight - 6 : r.bottom + 6) + "px";
    list.style.left = r.left + "px";
  };
  const hide = () => {
    shown = [];
    if (!list.isConnected) return;
    list.hidePopover();
    list.remove();
    window.removeEventListener("scroll", place, true);
    text.removeAttribute("aria-expanded");
  };
  const highlight = (i) => {
    active = i;
    [...list.children].forEach((b, n) => b.classList.toggle("active", n === i));
    list.children[i]?.scrollIntoView({ block: "nearest" });
  };
  const take = (name) => { add(name); text.value = ""; hide(); };
  const marked = (name, q) => {
    const at = name.toLowerCase().indexOf(q.toLowerCase());
    if (!q || at < 0) return [name];
    return [name.slice(0, at), el("mark", { text: name.slice(at, at + q.length) }), name.slice(at + q.length)];
  };
  function suggest() {
    const q = clean(text.value).toLowerCase();
    // Ones that start with what was typed come first; the list from the server is already in order
    // (tags A to Z, names latest first). A name box offers the names before anything is typed.
    const starts = (t) => t.toLowerCase().startsWith(q);
    shown = (q || (single && !tags.size)) ? known().filter((t) => !tags.has(t) && t.toLowerCase().includes(q))
      .sort((a, b) => starts(b) - starts(a)).slice(0, single ? 8 : 6) : [];
    if (!shown.length) return hide();
    list.replaceChildren(...shown.map((name) => el("button", {
      type: "button", class: "picker-item", role: "option", tabindex: "-1",
      onpointerdown: (e) => e.preventDefault(), // keep focus in the box, so blur doesn't add the half-typed text
      onclick: () => { take(name); text.focus(); },
      onmousemove: () => highlight(shown.indexOf(name)),
    }, el("span", {}, marked(name, q)))));
    if (!list.isConnected) {
      // A popover draws above the open sheet; it lives inside it so the sheet's modal keeps it clickable.
      (box.closest("dialog") || document.body).append(list);
      list.showPopover();
      window.addEventListener("scroll", place, true);
      text.setAttribute("aria-expanded", "true");
    }
    place();
    highlight(0);
  }

  // Watching the value (not the key) also catches pasted lists and phone keyboards.
  text.addEventListener("input", () => {
    if (/^\s/.test(text.value)) text.value = text.value.trimStart(); // the space typed after a comma
    if (text.value.includes(",")) {
      const parts = text.value.split(",");
      const rest = parts.pop().trimStart();
      const left = parts.filter((p) => !add(p)).map((p) => p.trim()); // ones that can't be tags stay to be fixed
      text.value = [...left, rest].filter(Boolean).join(", ");
    }
    suggest();
  });
  text.addEventListener("keydown", (e) => {
    if (shown.length) {
      const move = { ArrowDown: 1, ArrowUp: -1 }[e.key];
      if (move) { e.preventDefault(); return highlight((active + move + shown.length) % shown.length); }
      if (e.key === "Enter") { e.preventDefault(); return take(shown[active]); }
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); return hide(); } // close the list, not the sheet
    }
    if (e.key === "Enter" && text.value.trim()) { e.preventDefault(); commit(); }
    else if (e.key === "Backspace" && !text.value && tags.size) { e.preventDefault(); remove([...tags.keys()].pop()); }
  });
  if (single) text.addEventListener("focus", suggest);
  text.addEventListener("blur", () => { hide(); commit(); });
  box.addEventListener("click", (e) => { if (e.target === box) text.focus(); });

  const put = (value) => {
    for (const chip of tags.values()) chip.remove();
    tags.clear();
    text.value = "";
    (Array.isArray(value) ? value : String(value ?? "").split(",")).forEach((t) => add(t, { quiet: true }));
    showPlaceholder();
  };
  put(start);
  const get = () => [...tags.keys(), clean(text.value)].filter(Boolean).join(", ");
  return { input: box, get, put };
}

// ---------- the form sheet ----------
//
// openSheet({ title, fields, values, submitLabel, onSubmit, onDelete, deleteLabel })
//
// A field is { name, label, type, ... }:
//   type      text | number | date | month | password | file | select | seg | swatch | tags | name
//   options   [{ value, label }] or (values) => [...]   (select, seg and swatch; a swatch option
//             also has `color`, a CSS colour, or none for a plain "Auto" choice)
//   show      (values) => boolean, re-checked on every change
//   label     string or (values) => string
//   half      take half the row
//   multi     a seg where several can be on, read as "a,b"
//   hint      string or (values) => string
//   optional  a date or month field offers Clear
//   placeholder, min, max, step
// onSubmit(values) may throw; the message is shown in the sheet and it stays open.
// onChange(name, values, set) runs when a field changes; set(name, value) fills another field.
// intro and extra are optional nodes shown above the fields and above the buttons.
// Returns { set(name, value), values() } so shortcuts outside the fields can fill them.

// `confirmDelete: false`: the delete button acts on the first press (it opens a sheet that asks).
export function openSheet({ title, fields, values = {}, submitLabel = "Save", onSubmit, onDelete, deleteLabel = "Delete", confirmDelete = true, onChange, intro, extra }) {
  const dialog = $("sheet");
  const controls = new Map();
  const error = el("p", { class: "form-error", role: "alert", hidden: true });

  const read = () => {
    const out = {};
    for (const [name, c] of controls) out[name] = c.get();
    return out;
  };

  const optionsOf = (f, current) => (typeof f.options === "function" ? f.options(current) : f.options);

  function build(f) {
    // `tip`: guidance shown on hovering the label, where a hint underneath would cost a line.
    const labelNode = el("span", { title: f.tip });
    let input, get, put, settle, setOptions = () => {};
    const start = values[f.name] ?? f.value ?? "";

    if (f.type === "seg") {
      // `multi`: several can be on at once; the value is them comma-separated ("0,6").
      const group = `sheet-${f.name}`;
      const on = f.multi ? String(start).split(",").map((v) => v.trim()) : [String(start)];
      input = el("div", { class: "seg", role: f.multi ? "group" : "radiogroup" }, optionsOf(f, values).map((o) =>
        el("label", {},
          el("input", { type: f.multi ? "checkbox" : "radio", name: group, value: o.value, checked: on.includes(String(o.value)) }),
          el("span", { text: o.label }))));
      get = () => [...input.querySelectorAll("input:checked")].map((i) => i.value).join(",");
    } else if (f.type === "swatch") {
      const group = `sheet-${f.name}`;
      input = el("div", { class: "swatches", role: "radiogroup" }, optionsOf(f, values).map((o) => {
        const dot = el("span", { class: o.color ? "" : "auto", text: o.color ? "" : "Auto" });
        if (o.color) dot.style.background = o.color;
        return el("label", { title: o.label },
          el("input", { type: "radio", name: group, value: o.value, checked: String(o.value) === String(start), "aria-label": o.label }),
          dot);
      }));
      get = () => input.querySelector("input:checked")?.value ?? "";
    } else if (f.type === "select") {
      input = el("select", { class: "input select" });
      // The value asked for (to start with, then picked or set from code). Options can depend on
      // fields built after this one ("Category" on "Paid by"), so it is chosen as soon as an option
      // has it; until then the first option shows.
      let wanted = String(start);
      setOptions = (current) => {
        const opts = optionsOf(f, current);
        input.replaceChildren(...opts.map((o) => el("option", { value: o.value, text: o.label })));
        if (opts.some((o) => String(o.value) === wanted)) input.value = wanted;
      };
      settle = () => { wanted = input.value; };
      // On "input" too: it comes before "change", and the sheet re-syncs options on it, which
      // would otherwise put the old value back before "change" could keep the new one.
      input.addEventListener("input", settle);
      input.addEventListener("change", settle);
      get = () => input.value;
    } else if (f.type === "tags" || f.type === "name") {
      // The label must point at the text box, or clicking it would press the first chip's ×.
      ({ input, get, put } = tagInput(start, f.placeholder, `sheet-${f.name}`, f.type === "name" ? NAMES : TAGS));
    } else if (f.type === "date" || f.type === "month") {
      ({ input, get, put } = (f.type === "date" ? dateBox : monthBox)(start, {}, { clear: f.optional }));
    } else if (f.type === "textarea") {
      input = el("textarea", { class: "input", rows: f.rows ?? 2, placeholder: f.placeholder, maxlength: f.maxlength });
      input.value = start;
      get = () => input.value.trim();
    } else if (f.type === "file") {
      input = el("input", { class: "input", type: "file", accept: f.accept });
      get = () => input.files[0] || null;
    } else {
      input = el("input", {
        class: "input", type: f.type || "text", placeholder: f.placeholder,
        autocomplete: f.type === "password" ? "off" : null,
        inputmode: f.type === "number" ? "decimal" : null,
        min: f.min, max: f.max, step: f.step ?? (f.type === "number" ? "0.01" : null),
        maxlength: f.maxlength, value: start,
      });
      get = () => input.value.trim();
    }
    const hintNode = f.hint && el("span", { class: "hint" });
    const wrap = el("label", { class: `field ${f.half ? "half" : ""}`, for: f.type === "tags" || f.type === "name" ? `sheet-${f.name}` : null }, labelNode, input, hintNode);
    controls.set(f.name, { f, wrap, labelNode, hintNode, get, put, settle, setOptions, input });
    return wrap;
  }

  function sync() {
    // Options first (they can depend on other fields, built before or after: hence twice), then visibility and labels.
    for (let pass = 0; pass < 2; pass++) for (const c of controls.values()) c.setOptions(read());
    const current = read();
    for (const c of controls.values()) {
      c.wrap.hidden = c.f.show ? !c.f.show(current) : false;
      c.labelNode.textContent = typeof c.f.label === "function" ? c.f.label(current) : c.f.label;
      if (c.hintNode) {
        const hint = typeof c.f.hint === "function" ? c.f.hint(current) : c.f.hint;
        c.hintNode.textContent = hint || "";
        c.hintNode.hidden = !hint;
      }
    }
  }

  let armed = false;
  const deleteBtn = onDelete ? el("button", { type: "button", class: "btn danger" }, deleteLabel) : null;
  const saveBtn = el("button", { type: "submit", class: "btn primary" }, submitLabel);

  async function run(action) {
    error.hidden = true;
    saveBtn.disabled = true;
    try {
      await action();
      dialog.close();
    } catch (err) {
      error.textContent = err.message;
      error.hidden = false;
    } finally {
      saveBtn.disabled = false;
    }
  }

  const form = el("form", { novalidate: true },
    el("div", { class: "sheet-head" },
      el("h2", { id: "sheet-title", text: title }),
      el("button", { type: "button", class: "icon-btn", "aria-label": "Close", onclick: () => dialog.close() }, icon("close"))),
    intro,
    el("div", { class: "fields" }, fields.map(build)),
    extra,
    error,
    el("div", { class: "sheet-actions" },
      saveBtn,
      el("button", { type: "button", class: "btn", onclick: () => dialog.close() }, "Cancel"),
      deleteBtn));

  // Fill a field from code. Options are refreshed first, since they may depend on other fields.
  const set = (name, value) => {
    const c = controls.get(name);
    if (!c) return;
    if (c.put) {
      c.put(value);
    } else if (c.f.type === "seg" || c.f.type === "swatch") {
      const on = c.f.multi ? String(value).split(",").map((v) => v.trim()) : [String(value)];
      for (const radio of c.input.querySelectorAll("input")) radio.checked = on.includes(radio.value);
    } else {
      c.setOptions(read());
      c.input.value = value;
      c.settle?.();
    }
  };

  form.addEventListener("change", (e) => {
    if (onChange) {
      const changed = [...controls].find(([, c]) => c.input.contains(e.target));
      if (changed) onChange(changed[0], read(), set);
    }
    sync();
  });
  // Fields that depend on what is being typed appear straight away, not only on leaving the box.
  form.addEventListener("input", sync);
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const current = read();
    // Hidden fields are not part of what was asked, so leave them out.
    for (const [name, c] of controls) if (c.wrap.hidden) delete current[name];
    run(() => onSubmit(current));
  });
  deleteBtn?.addEventListener("click", () => {
    if (!armed && confirmDelete) {
      armed = true;
      deleteBtn.textContent = "Yes, delete it for good";
      return;
    }
    run(onDelete);
  });

  dialog.replaceChildren(form);
  sync();
  if (!dialog.open) dialog.showModal();
  const first = fields.find((f) => f.autofocus) || fields.find((f) => f.type !== "seg" && f.type !== "swatch");
  controls.get(first?.name)?.input.focus?.();
  return { set: (name, value) => { set(name, value); sync(); }, values: read };
}
