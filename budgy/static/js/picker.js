// Dropdowns: every <select> in the app opens this soft-UI option list instead of the browser's.
//
// The browser's own list can't be styled (on Firefox it is a plain dark box). installPicker() is
// called once at boot and listens on the document, so any <select> built anywhere, now or later,
// gets this list with no work at the call site. The <select> stays the source of truth: picking
// an option sets its value and fires `input` and `change`, so forms and handlers don't change.
// openPicker(select) opens it from code. A <select> with two or more <optgroup>s opens as columns side
// by side (each as wide as its longest option), with any options outside a group in a row below.

import { el } from "./core.js";

let picking = null; // { select, list, items, active, cols: [[first, end] item index of each column] }
let touchStart = null; // where a touch on a <select> began, so a scroll that starts there doesn't open it

const isPickable = (node) => node instanceof HTMLSelectElement && !node.multiple && node.size <= 1 && !node.disabled;
const selectOf = (target) => target?.closest?.("select");

function place(select, list) {
  const r = select.getBoundingClientRect();
  list.style.minWidth = r.width + "px";
  const h = list.offsetHeight;
  const below = window.innerHeight - r.bottom - 8;
  const top = h > below && r.top - 8 > below ? Math.max(8, r.top - h - 6) : r.bottom + 6;
  const left = Math.min(r.left, window.innerWidth - list.offsetWidth - 8);
  list.style.top = top + "px";
  list.style.left = Math.max(8, left) + "px";
}

function setActive(i) {
  const { items } = picking;
  if (!items.length) return;
  picking.active = (i + items.length) % items.length;
  items.forEach((b, n) => b.classList.toggle("active", n === picking.active));
  items[picking.active].scrollIntoView({ block: "nearest" });
}

export function closePicker(refocus = true) {
  if (!picking) return;
  const { select, list } = picking;
  picking = null;
  list.hidePopover();
  list.remove();
  select.removeAttribute("aria-expanded");
  if (refocus) select.focus({ preventScroll: true });
}

function choose(option) {
  const { select } = picking;
  closePicker();
  if (select.value === option.value) return;
  select.value = option.value;
  select.dispatchEvent(new Event("input", { bubbles: true }));
  select.dispatchEvent(new Event("change", { bubbles: true }));
}

export function openPicker(select) {
  closePicker(false);
  const shown = (o) => !o.disabled && !o.hidden;
  const groups = [...select.querySelectorAll("optgroup")].map((g) => [g.label, [...g.querySelectorAll("option")].filter(shown)])
    .filter(([, opts]) => opts.length);
  const columns = groups.length > 1;
  const loose = [...select.options].filter((o) => shown(o) && o.parentElement.tagName !== "OPTGROUP");
  // In columns, keys walk each column top to bottom, then the loose row.
  const options = columns ? [...groups.flatMap(([, opts]) => opts), ...loose] : [...select.options].filter(shown);
  const list = el("div", { class: `picker${columns ? " columns" : ""}`, popover: "manual", role: "listbox",
    "aria-label": select.getAttribute("aria-label") || "" });
  const items = options.map((o) => el("button", {
    type: "button", class: "picker-item", role: "option", tabindex: "-1",
    "aria-selected": String(o.selected), onclick: () => choose(o),
  }, el("span", { text: o.textContent })));
  const heading = (label) => el("div", { class: "picker-group", text: label });
  const cols = [];
  if (columns) {
    let at = 0;
    list.replaceChildren(
      el("div", { class: "picker-cols" }, groups.map(([label, opts]) => {
        cols.push([at, at + opts.length]);
        at += opts.length;
        return el("div", { class: "picker-col" }, heading(label), items.slice(at - opts.length, at));
      })));
    if (loose.length) list.append(el("div", { class: "picker-loose" }, items.slice(at)));   // replaceChildren would print a null
  } else {
    // An <optgroup>'s label heads its options; only the options take focus.
    list.replaceChildren(...items.flatMap((item, i) => {
      const group = options[i].parentElement;
      return group.tagName === "OPTGROUP" && group !== options[i - 1]?.parentElement ? [heading(group.label), item] : [item];
    }));
  }
  list.addEventListener("mousemove", (e) => {
    const i = items.indexOf(e.target.closest(".picker-item"));
    if (i >= 0 && i !== picking?.active) setActive(i);
  });
  // A popover joins the top layer, so it shows above an open modal sheet; it must also live inside
  // that sheet, because a modal makes everything outside it ignore clicks.
  (select.closest("dialog") || document.body).append(list);
  list.showPopover();
  picking = { select, list, items, active: 0, cols };
  select.setAttribute("aria-expanded", "true");
  place(select, list);
  setActive(Math.max(0, options.findIndex((o) => o.selected)));
}

function toggle(select) {
  if (picking?.select === select) return closePicker();
  select.focus({ preventScroll: true });
  openPicker(select);
}

// Left / right in columns: the same row of the next column (its last when shorter).
function sideways(step) {
  const { cols, active } = picking;
  const c = cols.findIndex(([a, b]) => active >= a && active < b);
  const to = cols[c + step];
  if (c < 0 || !to) return;
  setActive(Math.min(to[0] + active - cols[c][0], to[1] - 1));
}

function typeahead(key) {
  const { items, active } = picking;
  const k = key.toLowerCase();
  for (let n = 1; n <= items.length; n++) {
    const i = (active + n) % items.length;
    if (items[i].textContent.trim().toLowerCase().startsWith(k)) return setActive(i);
  }
}

function onKey(e) {
  if (picking) {
    const { items, active } = picking;
    const keys = {
      ArrowDown: () => setActive(active + 1), ArrowUp: () => setActive(active - 1),
      ...(picking.cols.length && { ArrowRight: () => sideways(1), ArrowLeft: () => sideways(-1) }),
      Home: () => setActive(0), End: () => setActive(items.length - 1),
      PageDown: () => setActive(Math.min(items.length - 1, active + 8)), PageUp: () => setActive(Math.max(0, active - 8)),
      Enter: () => items[active]?.click(), " ": () => items[active]?.click(),
      Escape: () => closePicker(), // preventDefault below keeps an open sheet from closing too
      Tab: () => closePicker(),
    };
    if (keys[e.key]) {
      if (e.key !== "Tab") { e.preventDefault(); e.stopPropagation(); }
      keys[e.key]();
    } else if (e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) {
      typeahead(e.key);
    }
    return;
  }
  const select = selectOf(e.target);
  if (!isPickable(select)) return;
  if (e.key === " " || e.key === "Enter" || e.key === "F4" || (e.altKey && (e.key === "ArrowDown" || e.key === "ArrowUp"))) {
    e.preventDefault();
    openPicker(select);
  }
}

export function installPicker() {
  document.addEventListener("pointerdown", (e) => {
    if (picking && !picking.list.contains(e.target) && selectOf(e.target) !== picking.select) closePicker(false);
  }, true);

  // Mouse: stopping mousedown is what keeps the browser's list from opening.
  document.addEventListener("mousedown", (e) => {
    const select = selectOf(e.target);
    if (!isPickable(select) || e.button !== 0) return;
    e.preventDefault();
    toggle(select);
  }, true);

  // Touch: open on lift (unless the finger moved, which is a scroll); stopping touchend also
  // cancels the mousedown and click that would otherwise open the phone's picker.
  document.addEventListener("touchstart", (e) => {
    const t = e.touches[0];
    touchStart = isPickable(selectOf(e.target)) ? { x: t.clientX, y: t.clientY } : null;
  }, { capture: true, passive: true });
  document.addEventListener("touchend", (e) => {
    const select = selectOf(e.target);
    if (!touchStart || !isPickable(select)) return;
    const t = e.changedTouches[0];
    const moved = Math.hypot(t.clientX - touchStart.x, t.clientY - touchStart.y) > 10;
    touchStart = null;
    e.preventDefault();
    if (!moved) toggle(select);
  }, { capture: true, passive: false });

  document.addEventListener("keydown", onKey, true);

  const away = (e) => { if (picking && !picking.list.contains(e.target)) closePicker(false); };
  window.addEventListener("scroll", away, true);
  window.addEventListener("resize", () => closePicker(false));
  window.addEventListener("hashchange", () => closePicker(false));
}
