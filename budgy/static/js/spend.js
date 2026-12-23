// Spend: the full ledger for one month, looked at one way at a time.
//   Days      the month's everyday spending against the daily limit, then the picked day's entries
//   Entries   every entry, filtered and sorted; Edit ticks many to change together
//   Analyse   ask anything of the entries: group, compare, filter (explore.js)
//   Review    (the button at the right, not a tab) notes from the Telegram chat waiting for
//             approval, and their history (sync.js), a bank statement to merge (statement.js), or
//             the bills, statements and tax papers kept (documents.js).
//             Its colour says how many notes are waiting.

import { el, icon, api, state, FIXED_COLOR, money, rupees, longMonth, monthOnly, dayLabel, dayFull, dateShort, shiftMonth, thisMonth, whoQuery, plural, mine } from "./core.js";
import { card, cardHead, row, tipRows, openInfo, toast, fixedToggle, showFixed, fact, changeFact, wide } from "./ui.js";
import { columns } from "./charts.js";
import { openEntry, entryParts, openBulkEdit } from "./entry.js";
import { fillDay } from "./usual.js";
import { chartsView, forget } from "./explore.js";
import { syncView } from "./sync.js";
import { statementView } from "./statement.js";
import { documentsView } from "./documents.js";

const VIEWS = [["days", "Days"], ["entries", "Entries"], ["analyse", "Analyse"]];
// The Review button turns from plain to coloured as notes wait, and to the warning colour
// once they pile up: this many, or the oldest this many days old. No count is shown.
const PILED_COUNT = 6;
const PILED_DAYS = 3;

function syncButton(pressed, onclick) {
  const { count, oldest } = state.meta.sync_waiting;
  const days = oldest ? (Date.now() - new Date(oldest)) / 86400000 : 0;
  const level = !count ? "" : count >= PILED_COUNT || days >= PILED_DAYS ? "piled" : "some";
  const said = !count ? "Nothing waiting" : `${plural(count, "note")} waiting · oldest ${dateShort(oldest.slice(0, 10))}`;
  return el("button", { type: "button", class: `btn sync-btn ${level}`, "aria-pressed": String(pressed), title: said,
    "aria-label": `Review notes and bank statements. ${said}`, onclick }, "Review");
}
const KIND_NAMES = { expense: "Spent", income: "Received", transfer: "Moved", lent: "Lent", repaid: "Got back", borrowed: "Borrowed", returned: "Paid back",
  to_wealth: "Invested", from_wealth: "Back from investments" };
const SORTS = {
  newest: ["Newest first", (a, b) => b.day.localeCompare(a.day) || b.id - a.id],
  oldest: ["Oldest first", (a, b) => a.day.localeCompare(b.day) || a.id - b.id],
  largest: ["Largest first", (a, b) => b.amount_paise - a.amount_paise],
};

// What the screen is showing; kept while you move between tabs.
// `ticking` is the Entries view's bulk-edit mode; `ticked` holds the entry ids picked in it.
const ui = { view: "days", review: "telegram", picked: null, q: "", kind: "", category: "", account: "", tag: "", sort: "newest", ticking: false };
const ticked = new Set();

export function entryRow(t, showDay = false, open = true) {
  const p = entryParts(t);
  return row({
    title: p.title,
    sub: [showDay && `${dateShort(t.day)} · `, p.detail, ...t.tags.map((tag) => el("span", { class: "tag", text: tag }))],
    amount: money(t.amount_paise), amountClass: p.amountClass,
    onclick: open ? () => openEntry(t) : null,
    label: `Edit ${p.title} ${money(t.amount_paise)} on ${dayLabel(t.day)}`,
  });
}

// ---------- the strip of month figures ----------

// Money owed, in one sheet: every lent, borrowed and paid-back entry (/api/owed/history), seen
// for everyone, one way (owed to you / you owe) or one person, picked from the dropdown at the top.
// Paying back is of the person, not of one entry: one pay-back covers however many times money
// went their way, oldest first, so each lent or borrowed entry carries what is still left on it.
// Two views: a list (still open first, then what is settled with the pay-backs among it by date, dimmed) and a
// calendar (open entries red, settled green, pay-backs plain; a day lists its entries).
// `pick` is "all", "lent", "borrowed" or a person's name.
const OWED_VIEW = "budgy.personView";
const WAYS = [["all", "Everyone"], ["lent", "Owed to you"], ["borrowed", "You owe"]];
const WAY_KINDS = { lent: ["lent", "repaid"], borrowed: ["borrowed", "returned"] };

export async function owedSheet(pick = "all") {
  let all;
  try {
    all = await api("GET", `/api/owed/history${whoQuery()}`);
  } catch (err) {
    return toast(err.message);
  }
  // People, those with money still open first (most first), then the settled ones by name.
  const people = new Map();
  for (const t of all) {
    const key = t.person.toLowerCase();
    if (!people.has(key)) people.set(key, { name: t.person, lent: 0, borrowed: 0 });
    if (t.left_paise) people.get(key)[t.kind] += t.left_paise;
  }
  const ranked = [...people.values()].sort((a, b) =>
    (b.lent + b.borrowed) - (a.lent + a.borrowed) || a.name.localeCompare(b.name));
  if (!WAYS.some(([k]) => k === pick)) pick = people.get(String(pick).toLowerCase())?.name || "all";

  let view = (() => { try { return localStorage.getItem(OWED_VIEW) || "list"; } catch { return "list"; } })();
  const head = el("div"), body = el("div"), extra = el("div", { class: "sheet-extra inline" });
  const standing = (p) => [p.lent && `owes you ${money(p.lent)}`, p.borrowed && `you owe ${money(p.borrowed)}`].filter(Boolean).join(", ") || "settled";
  const chooser = el("select", { class: "input select", "aria-label": "Whose money" },
    el("optgroup", { label: "Show" }, WAYS.map(([k, label]) => el("option", { value: k }, label))),
    ranked.length ? el("optgroup", { label: "People" },
      ranked.map((p) => el("option", { value: p.name }, `${p.name} · ${standing(p)}`))) : null);
  chooser.addEventListener("change", () => { pick = chooser.value; show(); });
  const toggle = el("div", { class: "seg small", role: "group", "aria-label": "View" },
    [["list", "List"], ["calendar", "Calendar"]].map(([key, label]) => el("button", { type: "button", "data-view": key,
      onclick: () => { view = key; try { localStorage.setItem(OWED_VIEW, key); } catch { /* not kept */ } show(); } }, label)));

  const show = () => {
    chooser.value = pick;
    const person = WAY_KINDS[pick] || pick === "all" ? null : people.get(pick.toLowerCase());
    const list = person ? all.filter((t) => t.person.toLowerCase() === person.name.toLowerCase())
      : pick === "all" ? all : all.filter((t) => WAY_KINDS[pick].includes(t.kind));
    const sum = (kind) => list.filter((t) => t.kind === kind).reduce((s, t) => s + t.amount_paise, 0);
    const left = (kind) => list.filter((t) => t.kind === kind).reduce((s, t) => s + (t.left_paise || 0), 0);
    const net = left("lent") - left("borrowed");
    head.replaceChildren(el("div", { class: "facts" },
      fact("Lent", sum("lent") ? money(sum("lent")) : null),
      fact("Got back", sum("repaid") ? money(sum("repaid")) : null),
      fact("Borrowed", sum("borrowed") ? money(sum("borrowed")) : null),
      fact("Paid back", sum("returned") ? money(sum("returned")) : null),
      person
        ? fact(net > 0 ? "Owes you" : net < 0 ? "You owe" : "Now", net ? money(Math.abs(net)) : "Settled up")
        : [fact("Owed to you", left("lent") ? money(left("lent")) : null),
           fact("You owe", left("borrowed") ? money(left("borrowed")) : null),
           !left("lent") && !left("borrowed") && list.length ? fact("Now", "Settled up") : null]));
    // Under everyone or one way, each person is a button to look at just them.
    const shown = person ? [] : ranked.filter((p) => pick === "all" || p[pick] > 0);
    body.replaceChildren(...[   // replaceChildren would print a null, so the empty part is dropped first
      shown.length ? el("div", { class: "owed-people" }, shown.map((p) => {
        const owing = pick === "all" ? p.lent - p.borrowed : p[pick];
        return el("button", { type: "button", class: `btn small ${owing ? "" : "plain"}`, title: standing(p),
          onclick: () => { pick = p.name; show(); } }, p.name, owing ? el("span", { class: owing > 0 ? "owed-in" : "owed-out", text: money(Math.abs(owing)) }) : null);
      })) : null,
      !list.length ? el("p", { class: "note", text: person ? `Nothing with ${person.name} yet.`
        : pick === "all" ? "Nothing lent or borrowed yet." : "Nothing this way yet." })
        : view === "calendar" ? owedCalendar(list, !person) : owedList(list, !person)].filter(Boolean));
    for (const b of toggle.children) b.setAttribute("aria-pressed", String(b.dataset.view === view));
    const add = (label, entry, primary) => el("button", { type: "button", class: `btn small ${primary ? "primary" : ""}`,
      onclick: () => openEntry(null, entry) }, label);
    extra.replaceChildren(...(person ? [
      person.lent > 0 && add("Got it back", { kind: "repaid", person: person.name }, true),
      person.borrowed > 0 && add("Pay back", { kind: "returned", person: person.name }, true),
      add("Lend more", { kind: "lent", person: person.name }),
      add("Borrow", { kind: "borrowed", person: person.name }),
    ] : [add("Lend money", { kind: "lent" }), add("Borrow money", { kind: "borrowed" })]).filter(Boolean));
  };
  show();
  wide();
  openInfo("Money owed", el("div", { class: "owed-top" }, chooser, toggle), head, body, extra);
}

// Where an entry with a person stands: still open, settled, or a pay-back.
const debtState = (t) => (t.left_paise == null ? "back" : t.left_paise > 0 ? "open" : "settled");

// An open entry has its own Got back / Pay back beside it, for what is left on it. Paying back is
// still of the person (oldest first), so it settles their oldest open entry when that is another.
function debtLine(t, named) {
  const line = row({
    title: named ? `${KIND_NAMES[t.kind]} · ${t.person}` : KIND_NAMES[t.kind],
    amount: money(t.amount_paise), amountClass: ["repaid", "borrowed"].includes(t.kind) ? "in" : "moved",
    sub: [dateShort(t.day), t.note && ` · ${t.note}`, ` · ${t.account}`],
    side: t.left_paise == null ? null : t.left_paise > 0 ? `${money(t.left_paise)} left` : "settled",
    onclick: () => openEntry(t), label: `Edit ${KIND_NAMES[t.kind]} ${money(t.amount_paise)} on ${dayLabel(t.day)}`,
  });
  if (debtState(t) !== "open") return line;
  const back = t.kind === "lent" ? "repaid" : "returned";
  return el("div", { class: "debt-line" }, line,
    el("button", { type: "button", class: "btn small", title: `${money(t.left_paise)} left on this one`,
      onclick: () => openEntry(null, { kind: back, person: t.person, back_all: "part", amount: t.left_paise / 100,
        account_id: t.account_id, note: t.note || "" }) }, back === "repaid" ? "Got back" : "Pay back"));
}

// The list comes newest first; it is split, keeping that order in each part.
function owedList(list, named) {
  const part = (title, rows, total, cls = "") => rows.length ? [
    el("div", { class: "day-head" }, el("span", { text: title }), total != null && el("span", { text: money(total) })),
    el("div", { class: `rows ${cls}` }, rows.map((t) => debtLine(t, named)))] : [];
  const open = list.filter((t) => debtState(t) === "open");
  const done = list.filter((t) => debtState(t) !== "open");
  return el("div", {},
    part("Still open", open, null),
    part("Settled", done, null, "dim"));
}

// A month at a time, Monday first, opening on the latest month with an open entry (else the
// latest with any). Each day shows its entries as coloured marks (with the name when the list
// holds several people); clicking a day lists them.
function owedCalendar(list, named) {
  const months = [...new Set(list.map((t) => t.day.slice(0, 7)))].sort();
  const openMonths = list.filter((t) => debtState(t) === "open").map((t) => t.day.slice(0, 7)).sort();
  let ym = openMonths.at(-1) || months.at(-1);
  let picked = null;
  const byDay = new Map();
  for (const t of list) byDay.set(t.day, [...(byDay.get(t.day) || []), t]);
  const wrap = el("div", { class: "owed-cal" });
  const pad = (n) => String(n).padStart(2, "0");
  const render = () => {
    const [y, m] = ym.split("-").map(Number);
    const lead = (new Date(y, m - 1, 1).getDay() + 6) % 7;   // Monday first
    const days = new Date(y, m, 0).getDate();
    const today = state.meta.today;
    const arrow = (by) => el("button", { type: "button", class: "icon-btn small", "aria-label": by < 0 ? "Previous month" : "Next month",
      disabled: by < 0 ? ym <= months[0] : ym >= months.at(-1),
      onclick: () => { ym = shiftMonth(ym, by); picked = null; render(); } }, icon(by < 0 ? "left" : "right"));
    const cells = [];
    for (let i = 0; i < lead; i++) cells.push(el("span"));
    for (let d = 1; d <= days; d++) {
      const day = `${ym}-${pad(d)}`, here = byDay.get(day) || [];
      const marks = here.map((t) => el("span", { class: `debt-mark debt-${debtState(t)}`,
        text: [debtState(t) === "back" && "↩", money(t.amount_paise), named && t.person].filter(Boolean).join(" ") }));
      const cls = ["debt-day", here.length && "has", day === today && "today", day === picked && "active"].filter(Boolean).join(" ");
      cells.push(here.length
        ? el("button", { type: "button", class: cls,
          title: `${dayFull(day)}: ${here.map((t) => `${KIND_NAMES[t.kind]} ${money(t.amount_paise)} ${t.person}`).join(", ")}`,
          onclick: () => { picked = picked === day ? null : day; render(); } }, el("span", { class: "debt-num", text: d }), marks)
        : el("span", { class: cls }, el("span", { class: "debt-num", text: d })));
    }
    const shown = picked ? byDay.get(picked) : list.filter((t) => t.day.startsWith(ym));
    wrap.replaceChildren(
      el("div", { class: "cal-head" }, arrow(-1), el("span", { class: "cal-title", text: longMonth(ym) }), arrow(1)),
      el("div", { class: "debt-grid" },
        ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"].map((w) => el("span", { class: "cal-wd", text: w, "aria-hidden": "true" })),
        cells),
      el("div", { class: "debt-legend" },
        el("span", { class: "debt-mark debt-open", text: "Still open" }),
        el("span", { class: "debt-mark debt-settled", text: "Settled" }),
        el("span", { class: "debt-mark debt-back", text: "↩ Paid back" })),
      el("div", { class: "day-head" }, el("span", { text: picked ? dayLabel(picked) : longMonth(ym) })),
      el("div", { class: "rows" }, shown.map((t) => debtLine(t, named))));
  };
  render();
  return wrap;
}

// Everyday spending and fixed costs (rent, EMIs, SIPs) are reported apart: the month's rent says nothing new.
function summary(d, owed) {
  const spent = d.total_paise - d.fixed_paise, before = d.prev_total_paise - d.prev_fixed_paise;
  const change = before ? Math.round(((spent - before) / before) * 100) : null;
  const left = (kind) => owed.filter((d) => d.kind === kind).reduce((s, d) => s + d.left_paise, 0);
  const owedTotal = left("lent");
  const oweTotal = left("borrowed");
  const perDay = d.days_elapsed && spent ? rupees(spent / d.days_elapsed) : null;
  return el("div", { class: "facts" },
    fact("Spent", money(spent), { hint: d.fixed_paise ? "Without fixed costs" : null }),
    fact("Per day", perDay, { hint: `Over ${plural(d.days_elapsed, "day")}` }),
    changeFact(monthOnly(d.prev_month), change, "spent", false),
    fact("Fixed costs", d.fixed_paise ? money(d.fixed_paise) : null),
    fact("Logged", d.days_elapsed ? `${d.days_logged} of ${plural(d.days_elapsed, "day")}` : null, { hint: "Days with entries" }),
    fact("Received", d.income_paise ? money(d.income_paise) : null),
    fact("Owed to you", owedTotal ? money(owedTotal) : null, { onclick: () => owedSheet("lent") }),
    fact("You owe", oweTotal ? money(oweTotal) : null, { onclick: () => owedSheet("borrowed") }));
}

// ---------- Days ----------

// Everyday spending for each day: spending in categories that pay a fixed cost (rent, EMIs)
// is left out, as in the plan, so the bars compare fairly with the daily limit.
function everyday(d) {
  const sums = new Map();
  for (const t of d.transactions) {
    if (t.kind === "expense" && t.status === "confirmed" && !t.fixed) sums.set(t.day, (sums.get(t.day) || 0) + t.amount_paise);
  }
  return sums;
}

// Fixed costs paid on each day of the month, as [{ name, paise }]: entries in the fixed-costs category.
// A commitment marked paid with "already logged" logs none, so it shows through the entry logged before.
function fixedByDay(d) {
  const out = new Map();
  const add = (day, name, paise) => out.set(day, [...(out.get(day) || []), { name, paise }]);
  for (const t of d.transactions) {
    if (t.kind === "expense" && t.status === "confirmed" && t.fixed) add(t.day, t.note || t.category, t.amount_paise);
  }
  return out;
}

function daysView(d, plan, paint) {
  const today = state.meta.today;
  const inMonth = (day) => day && day.slice(0, 7) === d.month;
  if (!inMonth(ui.picked)) ui.picked = inMonth(today) ? today : d.by_day.at(-1).day;
  const fail = (err) => toast(err.message);

  // ---- the month at a glance ----
  const limit = plan.free_paise > 0 ? Math.floor(plan.free_paise / plan.days_in_month) : 0;
  const sums = everyday(d);
  const fixed = fixedByDay(d);
  const withFixed = showFixed();
  const fixedOn = (day) => (fixed.get(day) || []).reduce((s, f) => s + f.paise, 0);
  const past = d.by_day.filter((x) => x.day <= today);
  const over = limit ? past.filter((x) => (sums.get(x.day) || 0) > limit).length : 0;
  const chart = el("div", { class: "chart" });
  columns(chart, {
    ariaLabel: `${withFixed ? "Spending, fixed costs included," : "Everyday spending"} for each day of ${longMonth(d.month)}${limit ? `, against a limit of ${rupees(limit)} a day` : ""}.`,
    height: 240, limit, limitLabel: limit ? `${rupees(limit)}/day` : "",
    items: d.by_day.map((x, i) => {
      const paise = sums.get(x.day) || 0;
      const isOver = limit && paise > limit;
      // With fixed costs shown they stack on top; over or under the limit is still everyday spending alone.
      const extra = withFixed ? fixedOn(x.day) : 0;
      return { label: String(i + 1), day: x.day, paise: paise + extra, everyday: paise, picked: x.day === ui.picked,
        cls: isOver ? "spend" : "", mark: fixed.has(x.day),
        parts: extra ? [{ paise, color: isOver ? "var(--spend)" : "var(--accent)" }, { paise: extra, color: FIXED_COLOR }] : undefined,
        dot: x.day > today ? "future" : x.logged ? "on" : "off" };
    }),
    tip: (item) => tipRows(dayFull(item.day),
      item.day > today ? "Upcoming" : item.dot === "off" && !item.mark ? "Not logged" : money(item.paise),
      [...(limit && item.day <= today ? [[item.everyday > limit ? "Over limit" : "Under limit", rupees(Math.abs(limit - item.everyday))]] : []),
        ...(fixed.get(item.day) || []).map((f) => [`Fixed: ${f.name}`, money(f.paise)])]),
    onPick: (item) => { if (item.day <= today) { ui.picked = item.day; paint(); } },
  });
  const glance = card({},
    cardHead(`Daily spending in ${monthOnly(d.month)}`,
      limit && past.length ? el("span", { class: `note ${over ? "down" : "up"}`, text: over ? `${plural(over, "day")} over limit` : "All days within limit" }) : null,
      fixedToggle(paint)),
    chart,
    el("p", { class: "chart-key" },
      el("span", {}, el("i", { style: "background:var(--accent)" }), limit ? "Under limit" : "Spent"),
      limit && el("span", {}, el("i", { style: "background:var(--spend)" }), "Over limit"),
      withFixed && fixed.size ? el("span", { title: "Not counted against the limit" }, el("i", { style: `background:${FIXED_COLOR}` }), "Fixed costs") : null,
      limit && el("span", { title: "Free to spend ÷ days in the month" }, el("i", { class: "dashed" }), "Daily limit"),
      el("span", {}, el("i", { class: "ring", style: "box-shadow:inset 0 0 0 1.2px var(--text-3)" }), "Not logged"),
      fixed.size ? el("span", {}, el("i", { class: "diamond", style: "background:var(--s7)" }), "Fixed cost paid") : null,
      !limit && el("span", { text: "Add an income in Plan for a daily limit" })));

  // ---- the picked day ----
  const list = d.transactions.filter((t) => t.day === ui.picked);
  const spent = list.filter((t) => t.kind === "expense").reduce((s, t) => s + t.amount_paise, 0);
  const future = ui.picked > today;
  const dayEveryday = sums.get(ui.picked) || 0;
  const verdict = limit && !future && dayEveryday
    ? el("span", { class: `note ${dayEveryday > limit ? "down" : "up"}`, text: dayEveryday > limit ? `${rupees(dayEveryday - limit)} over the limit` : `${rupees(limit - dayEveryday)} under the limit` })
    : null;
  const dayCard = card({},
    cardHead(dayLabel(ui.picked), verdict, el("span", { class: "group-total", text: spent ? money(spent) : "" })),
    list.length
      ? el("div", { class: "rows" }, list.map((t) => entryRow(t)))
      : el("p", { class: "empty", text: future ? "This day has not happened yet." : "Nothing logged on this day." }),
    !future && el("div", { class: "pane-actions" },
      el("button", { type: "button", class: `btn small ${list.length ? "" : "primary"}`, onclick: () => fillDay(ui.picked).catch(fail) }, "Usual day"),
      el("button", { type: "button", class: "btn small", onclick: () => openEntry(null, { day: ui.picked }) }, icon("plus"), "Add an entry")));

  return el("div", { class: "stack" }, glance, dayCard);
}

// ---------- Entries ----------

function entriesView(d, paint) {
  const { meta } = state;
  const uniq = (values) => [...new Set(values.filter(Boolean))].sort();
  const pick = (key, label, options) => el("select", { class: "input select", "aria-label": label,
    onchange: (e) => { ui[key] = e.target.value; paint(); } },
    el("option", { value: "", text: label }),
    options.map(([value, text]) => el("option", { value, text, selected: ui[key] === value })));

  const q = ui.q.trim().toLowerCase();
  const shown = d.transactions.filter((t) =>
    (!ui.kind || t.kind === ui.kind) && (!ui.category || t.category === ui.category) &&
    (!ui.account || t.account === ui.account || t.to_account === ui.account) && (!ui.tag || t.tags.includes(ui.tag)) &&
    (!q || [t.note, t.category, t.account, t.person, ...t.tags].some((x) => x && x.toLowerCase().includes(q))))
    .sort(SORTS[ui.sort][1]);
  const spent = shown.filter((t) => t.kind === "expense").reduce((s, t) => s + t.amount_paise, 0);
  const filtered = ui.q || ui.kind || ui.category || ui.account || ui.tag;

  const search = el("input", { class: "input", type: "search", placeholder: "Search notes, categories, people", value: ui.q, "aria-label": "Search entries" });
  search.addEventListener("input", () => {
    ui.q = search.value;
    paint();
    // Repainting replaces the box, so put the cursor back where it was.
    const again = document.querySelector(".filters input[type=search]");
    again?.focus();
    again?.setSelectionRange(ui.q.length, ui.q.length);
  });

  // ---- Edit: tick entries (shift-click for a run) and change them together ----
  for (const id of ticked) if (!shown.some((t) => t.id === id)) ticked.delete(id);   // only what the filters show
  const all = el("input", { type: "checkbox", "aria-label": "Tick every entry shown" });
  const count = el("span");
  const editTicked = el("button", { type: "button", class: "btn small primary", onclick: () => openBulkEdit(shown.filter((t) => ticked.has(t.id)), () => ticked.clear()) });
  const boxes = shown.map((t) => el("input", { type: "checkbox", checked: ticked.has(t.id),
    "aria-label": `Tick ${entryParts(t).title}, ${money(t.amount_paise)} on ${dayLabel(t.day)}` }));
  const sync = () => {
    const n = ticked.size;
    count.textContent = n ? `${n} of ${shown.length} ticked` : "Tick entries to change them together";
    editTicked.textContent = `Edit ${plural(n, "entry", "entries")}`;
    editTicked.disabled = !n;
    all.checked = n > 0 && n === shown.length;
    all.indeterminate = n > 0 && n < shown.length;
    boxes.forEach((b) => b.parentElement?.classList.toggle("on", b.checked));
  };
  let last = null;
  boxes.forEach((b, i) => b.addEventListener("click", (e) => {
    const [from, to] = e.shiftKey && last != null ? [Math.min(last, i), Math.max(last, i)] : [i, i];
    for (let k = from; k <= to; k++) { boxes[k].checked = b.checked; b.checked ? ticked.add(shown[k].id) : ticked.delete(shown[k].id); }
    last = i;
    sync();
  }));
  all.addEventListener("change", () => {
    shown.forEach((t, i) => { boxes[i].checked = all.checked; all.checked ? ticked.add(t.id) : ticked.delete(t.id); });
    sync();
  });
  const mode = (on) => () => { ui.ticking = on; ticked.clear(); paint(); };

  const head = ui.ticking
    ? el("div", { class: "note filter-count" }, el("label", { class: "tick-all" }, all, count), editTicked,
        el("button", { type: "button", class: "btn small", onclick: mode(false) }, "Done"))
    : el("div", { class: "note filter-count" },
        `${plural(shown.length, "entry", "entries")}${spent ? `, ${money(spent)} spent` : ""}`,
        filtered && el("button", { type: "button", class: "btn small", onclick: () => { Object.assign(ui, { q: "", kind: "", category: "", account: "", tag: "" }); paint(); } }, "Clear filters"),
        shown.length ? el("button", { type: "button", class: "btn small push", onclick: mode(true) }, "Edit") : null);
  const list = ui.ticking
    ? shown.map((t, i) => el("label", { class: "tick-row" }, boxes[i], entryRow(t, true, false)))
    : shown.map((t) => entryRow(t, true));
  if (ui.ticking) sync();

  return card({},
    el("div", { class: "filters" },
      search,
      pick("kind", "Any kind", uniq(d.transactions.map((t) => t.kind)).map((k) => [k, KIND_NAMES[k]])),
      pick("category", "Any category", uniq(d.transactions.map((t) => t.category)).map((c) => [c, c])),
      pick("account", "Any account", mine(meta.accounts).map((a) => [a.name, a.name])),
      pick("tag", "Any tag", uniq(d.transactions.flatMap((t) => t.tags)).map((t) => [t, t])),
      el("select", { class: "input select", "aria-label": "Sort", onchange: (e) => { ui.sort = e.target.value; paint(); } },
        Object.entries(SORTS).map(([value, [text]]) => el("option", { value, text, selected: ui.sort === value })))),
    head,
    shown.length
      ? [el("div", { class: "rows" }, list), listTotal(shown)]
      : el("p", { class: "empty", text: filtered ? "Nothing matches these filters." : `Nothing logged in ${longMonth(d.month)} yet.` }));
}

// The foot of the list: what the entries shown add up to, kind by kind (spent and received never mix).
function listTotal(shown) {
  const sums = new Map();
  for (const t of shown) sums.set(t.kind, (sums.get(t.kind) || 0) + t.amount_paise);
  const order = Object.keys(KIND_NAMES).filter((k) => sums.has(k));
  return el("div", { class: "list-total" },
    el("span", { class: "list-total-label" }, "Total", el("small", { text: plural(shown.length, "entry", "entries") })),
    el("div", { class: "list-total-sums" }, order.map((k) => el("span", { class: "list-total-sum" },
      el("small", { text: KIND_NAMES[k] }), el("b", { class: k === "income" ? "up" : "", text: money(sums.get(k)) })))));
}

// Review: the Telegram notes, a bank statement beside what Spend has, and the papers kept from both.
const REVIEWS = [["telegram", "Telegram", syncView], ["statement", "Bank statement", statementView],
  ["documents", "Documents", documentsView]];
function reviewView(paint) {
  return el("div", {},
    el("div", { class: "seg scroll review-tabs", role: "group", "aria-label": "Review" }, REVIEWS.map(([key, label]) =>
      el("button", { type: "button", "aria-pressed": String(ui.review === key), onclick: () => { ui.review = key; paint(); } }, label))),
    REVIEWS.find(([key]) => key === ui.review)[2]());
}

// ---------- screen ----------

export async function render(host) {
  const ym = state.month || thisMonth();
  const [d, plan, owed] = await Promise.all([
    api("GET", `/api/month?m=${ym}${whoQuery("&")}`),
    api("GET", `/api/plan?m=${ym}${whoQuery("&")}`),
    api("GET", `/api/owed${whoQuery()}`),
  ]);
  forget();   // entries may have changed since Analyse last fetched them
  const isCurrent = ym === thisMonth();
  const go = (month) => { state.month = month; state.refresh(); };
  const body = el("div", {});
  const tabs = el("div", { class: "seg scroll", role: "group", "aria-label": "View" });
  const sync = el("div", { class: "toolbar-end" });

  // Switching view or filter redraws from what is already loaded; nothing is fetched again.
  // The strip above the tabs: the month's figures for Days and Entries; Analyse puts its own there
  // for whatever period it asks about.
  const figures = summary(d, owed);
  const top = el("div", {}, figures);

  function paint() {
    top.replaceChildren(...(ui.view === "analyse" || ui.view === "sync" ? [] : [figures]));
    tabs.replaceChildren(...VIEWS.map(([key, label]) =>
      el("button", { type: "button", "aria-pressed": String(ui.view === key), onclick: () => { ui.view = key; paint(); } }, label)));
    sync.replaceChildren(syncButton(ui.view === "sync", () => { ui.view = "sync"; paint(); }));
    body.replaceChildren(ui.view === "sync" ? reviewView(paint)
      : ui.view === "entries" ? entriesView(d, paint)
      : ui.view === "analyse" ? chartsView({
          ym, top: d.by_category.find((c) => !c.fixed)?.name,
          goDay: (day) => { Object.assign(ui, { view: "days", picked: day }); day.slice(0, 7) === ym ? paint() : go(day.slice(0, 7)); },
          goMonth: (month) => go(month),
          showFacts: (node) => top.replaceChildren(...(node ? [node] : [])),
        })
      : daysView(d, plan, paint));
  }

  host.replaceChildren(
    el("div", { class: "page-head" },
      el("h1", { text: "Spend" }),
      !isCurrent && el("button", { type: "button", class: "btn small", onclick: () => go(thisMonth()) }, "This month"),
      el("div", { class: "month-nav" },
        el("button", { type: "button", class: "icon-btn", "aria-label": "Previous month", onclick: () => go(shiftMonth(ym, -1)) }, icon("left")),
        el("span", { class: "month-label", "aria-live": "polite", text: longMonth(ym) }),
        el("button", { type: "button", class: "icon-btn", "aria-label": "Next month", onclick: () => go(shiftMonth(ym, 1)) }, icon("right")))),
    top,
    el("div", { class: "toolbar" }, tabs, sync),
    body);
  paint();
}
