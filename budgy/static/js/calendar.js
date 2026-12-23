// Date and month fields with our own calendar. The browser's date and month inputs open a picker
// that can't be styled and follows the browser's language (mm/dd/yyyy, a white box on dark pages).
//
// dateBox(value, attrs, opts) and monthBox(value, attrs, opts) return { input, get, put }. `input`
// is a button reading 15th Nov'26 (or November 2026); a hidden input inside it holds YYYY-MM-DD
// (YYYY-MM) and fires `input` and `change` when a day is picked, so forms and handlers work as they
// did with a native input. `on*` handlers in attrs go on that hidden input, the rest on the button.
// opts.clear adds a Clear button (an optional field).
//
// Open: arrows move by day and week (by month in the month view), PageUp / PageDown by month (year),
// Enter or Space picks, Escape closes. Closed: up and down step the value by one.

import { el, icon, state, dateFull, longMonth, shiftMonth } from "./core.js";

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const WEEK = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]; // Monday first, as Analyse's weeks

// UTC day numbers, so no time zone or daylight shift creeps in.
const ord = (day) => { const [y, m, d] = day.split("-").map(Number); return Date.UTC(y, m - 1, d) / 864e5; };
const fromOrd = (n) => new Date(n * 864e5).toISOString().slice(0, 10);
const addDays = (day, n) => fromOrd(ord(day) + n);
const weekday = (day) => (new Date(ord(day) * 864e5).getUTCDay() + 6) % 7;
const daysIn = (ym) => new Date(Date.UTC(+ym.slice(0, 4), +ym.slice(5, 7), 0)).getUTCDate();
const addMonths = (day, n) => {
  const ym = shiftMonth(day.slice(0, 7), n);
  return `${ym}-${String(Math.min(+day.slice(8), daysIn(ym))).padStart(2, "0")}`;
};
function today() {
  if (state.meta?.today) return state.meta.today;
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

let open = null; // { ctl, pop, view: "days" | "months", cursor: YYYY-MM-DD }

function box(months, value, attrs, { clear = false } = {}) {
  const handlers = {}, rest = {};
  for (const [k, v] of Object.entries(attrs)) (k.startsWith("on") ? handlers : rest)[k] = v;
  const hidden = el("input", { type: "hidden", value: value || "", ...handlers });
  const face = el("span", { class: "date-face" });
  const button = el("button", { type: "button", class: "input date-box", "aria-haspopup": "dialog", ...rest }, face, icon("calendar"), hidden);
  const show = () => {
    const v = hidden.value;
    face.textContent = v ? (months ? longMonth(v) : dateFull(v)) : months ? "Pick a month" : "Pick a date";
    face.classList.toggle("empty", !v);
  };
  const ctl = { button, hidden, months, clear, show };
  button.addEventListener("click", () => (open?.ctl === ctl ? close() : openCalendar(ctl)));
  button.addEventListener("keydown", (e) => {
    if (open || (e.key !== "ArrowUp" && e.key !== "ArrowDown")) return;
    e.preventDefault();
    const by = e.key === "ArrowUp" ? 1 : -1, v = hidden.value;
    if (!v) set(ctl, months ? today().slice(0, 7) : today());
    else set(ctl, months ? shiftMonth(v, by) : addDays(v, by));
  });
  show();
  return { input: button, get: () => hidden.value, put: (v) => { hidden.value = v ?? ""; show(); } };
}

export const dateBox = (value, attrs = {}, opts) => box(false, value, attrs, opts);
export const monthBox = (value, attrs = {}, opts) => box(true, value, attrs, opts);

function set(ctl, value) {
  ctl.hidden.value = value;
  ctl.show();
  ctl.hidden.dispatchEvent(new Event("input", { bubbles: true }));
  ctl.hidden.dispatchEvent(new Event("change", { bubbles: true }));
}

function pick(value) {
  const { ctl } = open;
  close();
  if (value !== ctl.hidden.value) set(ctl, value);
}

// PageUp / PageDown and the arrows in the head: a month in the days view, a year in the month view.
function page(by) {
  open.cursor = addMonths(open.cursor, open.view === "days" ? by : 12 * by);
  render();
}

function render() {
  const { ctl, pop, view, cursor } = open;
  const now = today(), chosen = ctl.hidden.value;
  const ym = cursor.slice(0, 7), year = cursor.slice(0, 4);
  const arrow = (by) => el("button", { type: "button", class: "icon-btn small", tabindex: "-1",
    "aria-label": view === "days" ? (by < 0 ? "Previous month" : "Next month") : (by < 0 ? "Previous year" : "Next year"),
    onclick: () => page(by) }, icon(by < 0 ? "left" : "right"));
  const title = view === "days"
    ? el("button", { type: "button", class: "cal-title", tabindex: "-1", title: "Pick a month",
      onclick: () => { open.view = "months"; render(); } }, longMonth(ym))
    : el("span", { class: "cal-title", text: year });

  let grid;
  if (view === "days") {
    const first = `${ym}-01`, start = addDays(first, -weekday(first));
    grid = el("div", { class: "cal-grid", role: "grid" },
      WEEK.map((w) => el("span", { class: "cal-wd", text: w.slice(0, 2), "aria-hidden": "true" })),
      Array.from({ length: 42 }, (_, i) => {
        const day = addDays(start, i);
        const cls = ["cal-day", day.slice(0, 7) !== ym && "out", day === now && "today", day === cursor && "active"].filter(Boolean).join(" ");
        return el("button", { type: "button", class: cls, tabindex: "-1", "aria-label": dateFull(day),
          "aria-selected": String(day === chosen), "aria-current": day === now ? "date" : null, onclick: () => pick(day) }, String(+day.slice(8)));
      }));
  } else {
    grid = el("div", { class: "cal-grid months" }, MONTHS.map((m, i) => {
      const value = `${year}-${String(i + 1).padStart(2, "0")}`;
      const cls = ["cal-day", value === now.slice(0, 7) && "today", value === ym && "active"].filter(Boolean).join(" ");
      return el("button", { type: "button", class: cls, tabindex: "-1", "aria-label": longMonth(value),
        "aria-selected": String(value === (ctl.months ? chosen : chosen.slice(0, 7))),
        onclick: () => {
          if (ctl.months) return pick(value);
          const day = Math.min(+cursor.slice(8), daysIn(value)); // 31st Jan -> 28th Feb
          Object.assign(open, { view: "days", cursor: `${value}-${String(day).padStart(2, "0")}` });
          render();
        } }, m);
    }));
  }

  pop.replaceChildren(
    el("div", { class: "cal-head" }, arrow(-1), title, arrow(1)),
    grid,
    el("div", { class: "cal-foot" },
      el("button", { type: "button", class: "btn small", tabindex: "-1", onclick: () => pick(ctl.months ? now.slice(0, 7) : now) },
        ctl.months ? "This month" : "Today"),
      ctl.clear && el("button", { type: "button", class: "btn small", tabindex: "-1", onclick: () => pick("") }, "Clear")));
  place();
}

function place() {
  const { ctl, pop } = open;
  const r = ctl.button.getBoundingClientRect();
  const h = pop.offsetHeight, w = pop.offsetWidth;
  const below = window.innerHeight - r.bottom - 8;
  const top = h > below && r.top - 8 > below ? Math.max(8, r.top - h - 6) : r.bottom + 6;
  pop.style.top = top + "px";
  pop.style.left = Math.max(8, Math.min(r.left, window.innerWidth - w - 8)) + "px";
}

function onKey(e) {
  const { ctl, view } = open;
  const steps = view === "days" ? { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 } : { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -3, ArrowDown: 3 };
  if (e.key === "Tab") return close(false);
  if (!(e.key in steps) && !["PageUp", "PageDown", "Enter", " ", "Escape"].includes(e.key)) return;
  e.preventDefault(); // Escape must close the calendar, not the sheet around it
  e.stopPropagation();
  if (e.key === "Escape") return close();
  if (e.key === "Enter" || e.key === " ") {
    if (view === "days") return pick(open.cursor);
    if (ctl.months) return pick(open.cursor.slice(0, 7));
    open.view = "days";
  } else if (e.key === "PageUp" || e.key === "PageDown") {
    return page(e.key === "PageUp" ? -1 : 1);
  } else {
    open.cursor = view === "days" ? addDays(open.cursor, steps[e.key]) : addMonths(open.cursor, steps[e.key]);
  }
  render();
}

const onAway = (e) => { if (!open.pop.contains(e.target) && !open.ctl.button.contains(e.target)) close(false); };
const onScroll = (e) => { if (!open.pop.contains(e.target)) close(false); };
const quietly = () => close(false);

function openCalendar(ctl) {
  close(false);
  const pop = el("div", { class: "cal", popover: "manual", role: "dialog", "aria-label": ctl.months ? "Pick a month" : "Pick a date" });
  pop.addEventListener("mousedown", (e) => e.preventDefault()); // keep focus (and the keys) on the field
  // A popover joins the top layer, so it shows above an open sheet; it must also live inside that
  // sheet, because a modal dialog makes everything outside it ignore clicks.
  (ctl.button.closest("dialog") || document.body).append(pop);
  pop.showPopover();
  const v = ctl.hidden.value;
  open = { ctl, pop, view: ctl.months ? "months" : "days", cursor: v ? (ctl.months ? `${v}-01` : v) : today() };
  ctl.button.setAttribute("aria-expanded", "true");
  render();
  document.addEventListener("keydown", onKey, true);
  document.addEventListener("pointerdown", onAway, true);
  window.addEventListener("scroll", onScroll, true);
  window.addEventListener("resize", quietly);
  window.addEventListener("hashchange", quietly);
}

function close(refocus = true) {
  if (!open) return;
  const { ctl, pop } = open;
  open = null;
  document.removeEventListener("keydown", onKey, true);
  document.removeEventListener("pointerdown", onAway, true);
  window.removeEventListener("scroll", onScroll, true);
  window.removeEventListener("resize", quietly);
  window.removeEventListener("hashchange", quietly);
  pop.hidePopover();
  pop.remove();
  ctl.button.removeAttribute("aria-expanded");
  if (refocus) ctl.button.focus({ preventScroll: true });
}
