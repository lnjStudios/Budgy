// Spend > Analyse: one question at a time, asked with dropdowns that read as a sentence
// ("Show spent as the total, split by category, over days, for November, against last month").
// Sort, filters and ready-made questions open from buttons beside it. Entries for any range come
// from /api/entries; grouping, averaging and comparing happen here.

import { el, icon, api, state, FIXED_COLOR, categoryColors, money, rupees, short, pct, plural, longMonth, monthOnly, monthShort, dateShort, dateFull, dayFull, shiftMonth, whoQuery, multiPerson, mine, byName } from "./core.js";
import { card, cardHead, tipRows, toast, showTip, hideTip, fixedToggle, showFixed, fact, changeFact } from "./ui.js";
import { dateBox } from "./calendar.js";
import { columns } from "./charts.js";
import { fillDay } from "./usual.js";

// ---------- the question ----------

const MEASURES = { expense: "spent", income: "received", transfer: "moved", lent: "lent", repaid: "got back", borrowed: "borrowed", returned: "paid back" };
const VALUES = { sum: "the total", perday: "an average a day", count: "the number of entries", avg: "the average entry" };
const SPLITS = { none: "nothing", category: "category", tag: "tag", account: "account", person: "person", daytype: "weekday or weekend" };
const TIMES = { day: "days", week: "weeks", month: "months", weekday: "day of the week", none: "the whole period" };
const VERSUS = { none: "nothing", prev: "the period before", year: "a year earlier" };
// Splitting by person only means something with more than one person and no one picked at the top.
const splits = () => (multiPerson() ? SPLITS : Object.fromEntries(Object.entries(SPLITS).filter(([k]) => k !== "person")));
const NO_FILTERS = { category: "", without: "", account: "", tag: "", person: "", text: "", min: "", max: "" };

// Kept while you move between tabs and months.
// `sorts` orders the table, Notion style: [{ by, dir }], first rule first; empty means largest first.
const q = { measure: "expense", value: "sum", split: "category", time: "day", range: "month", from: "", to: "", vs: "none", sorts: [], ...NO_FILTERS };
const START = structuredClone(q);
const changed = () => Object.keys(START).some((k) => JSON.stringify(q[k]) !== JSON.stringify(START[k]));
// The one panel open under the question: "sort", "filters", "ideas" or null.
const open = { panel: null };

function ranges(ym) {
  const end = monthShort(ym);
  const [y, m] = ym.split("-").map(Number);
  const fy = m >= 4 ? y : y - 1;
  return { month: longMonth(ym), "3m": `3 months to ${end}`, "6m": `6 months to ${end}`, "12m": `12 months to ${end}`,
    fy: `the financial year ${fy}–${String(fy + 1).slice(2)}`, custom: "dates I pick" };
}

const valueWord = () => VALUES[q.value].replace(/^the |^an? /, "");
const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1);

// What the table can be sorted by, for the question as it stands. Keys of columns that are
// not shown (a bucket, Before, Change) drop out, and rules naming them are skipped.
function sortProps(ym) {
  const props = { value: cap(valueWord()), name: "Name" };
  if (q.value !== "count") props.count = "Entries";
  if (q.value !== "avg") props.avg = "Average entry";
  Object.assign(props, { largest: "Largest entry", days: "Days with entries", first: "First entry", last: "Last entry" });
  const bs = buckets(period(ym));
  if (q.time !== "none" && bs.length <= 6) for (const b of bs) props[`b:${b.key}`] = b.title;
  if (q.vs !== "none") Object.assign(props, { before: "Before", change: "Change" });
  return props;
}
const firstDir = (by) => (by === "name" || by === "first" ? "asc" : "desc");

// Ready-made questions. Each sets some words of the sentence and clears the filters.
function ideas(top) {
  const list = [
    ["Where did the money go?", "This month by category, biggest first.", { range: "month", split: "category", time: "none", vs: "none", value: "sum" }],
    ["Day by day", "Each day of the month, stacked by category. Ringed dots are days not logged.", { range: "month", split: "category", time: "day", vs: "none", value: "sum" }],
    ["This month against last", "Each category next to the same days of last month.", { range: "month", split: "category", time: "none", vs: "prev", value: "sum" }],
    ["Categories over three months", "Each category, month by month.", { range: "3m", split: "category", time: "month", vs: "none", value: "sum" }],
    ["A year, month by month", "Twelve months stacked by category. Click a month to open it.", { range: "12m", split: "category", time: "month", vs: "none", value: "sum" }],
    ["Which day of the week costs most?", "The average spend on each weekday over three months.", { range: "3m", split: "none", time: "weekday", vs: "none", value: "perday" }],
    ["Weekdays or weekends?", "The average day of each kind over three months.", { range: "3m", split: "daytype", time: "none", vs: "none", value: "perday" }],
    top && [`Day by day without ${top}`, `Leaves out ${top} so everyday spending shows.`, { range: "month", split: "category", time: "day", vs: "none", value: "sum", without: top }],
    ["How often, not how much", "The number of entries in each category this month.", { range: "month", split: "category", time: "none", vs: "none", value: "count" }],
    ["Spending by tag", "Tagged spending this month. An entry with two tags counts in both.", { range: "month", split: "tag", time: "none", vs: "none", value: "sum" }],
    ["Which account pays?", "This month's spending by the account it came from.", { range: "month", split: "account", time: "none", vs: "none", value: "sum" }],
    multiPerson() && ["Who spends what?", "This month split by whose account paid.", { range: "month", split: "person", time: "none", vs: "none", value: "sum" }],
    ["Against a year ago", "This month next to the same month last year.", { range: "month", split: "category", time: "none", vs: "year", value: "sum" }],
    ["Income over the year", "Money received, month by month.", { measure: "income", range: "12m", split: "category", time: "month", vs: "none", value: "sum" }],
  ];
  return list.filter(Boolean);
}

// ---------- dates (UTC day numbers, so no time zone or daylight shift creeps in) ----------

const ord = (day) => { const [y, m, d] = day.split("-").map(Number); return Date.UTC(y, m - 1, d) / 864e5; };
const fromOrd = (n) => new Date(n * 864e5).toISOString().slice(0, 10);
const addDays = (day, n) => fromOrd(ord(day) + n);
const monthEnd = (ym) => addDays(shiftMonth(ym, 1) + "-01", -1);
const weekday = (day) => (new Date(ord(day) * 864e5).getUTCDay() + 6) % 7;   // Monday 0
const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const WEEKDAY_NAMES = ["Mondays", "Tuesdays", "Wednesdays", "Thursdays", "Fridays", "Saturdays", "Sundays"];
const yearEarlier = (day) => {
  const back = `${Number(day.slice(0, 4)) - 1}${day.slice(4)}`;
  return back.endsWith("-02-29") ? back.replace("-29", "-28") : back;
};
const min = (a, b) => (a < b ? a : b);

function period(ym) {
  const months = { month: 1, "3m": 3, "6m": 6, "12m": 12 }[q.range];
  if (months) return { start: shiftMonth(ym, 1 - months) + "-01", end: monthEnd(ym), months };
  if (q.range === "fy") {
    const [y, m] = ym.split("-").map(Number);
    const fy = m >= 4 ? y : y - 1;
    return { start: `${fy}-04-01`, end: `${fy + 1}-03-31`, months: 12 };
  }
  const from = q.from || ym + "-01", to = q.to || monthEnd(ym);
  return from <= to ? { start: from, end: to, months: 0 } : { start: to, end: from, months: 0 };
}

function earlier(p) {
  if (q.vs === "year") return { start: yearEarlier(p.start), end: yearEarlier(p.end), months: p.months };
  if (p.months) return { start: shiftMonth(p.start.slice(0, 7), -p.months) + "-01", end: monthEnd(shiftMonth(p.end.slice(0, 7), -p.months)), months: p.months };
  const len = ord(p.end) - ord(p.start) + 1;
  return { start: addDays(p.start, -len), end: addDays(p.start, -1), months: 0 };
}

// A period in a figure's label: October, or Nov'25 when not this year, else the full name.
function shortPeriod(p) {
  if (p.months !== 1) return periodName(p);
  const ym = p.start.slice(0, 7);
  return ym.slice(0, 4) === state.meta.today.slice(0, 4) ? monthOnly(ym) : `${monthShort(ym)}'${ym.slice(2, 4)}`;
}

function periodName(p) {
  if (p.months === 1) return longMonth(p.start.slice(0, 7));
  const year = state.meta.today.slice(0, 4);
  const f = p.start.slice(0, 4) === year && p.end.slice(0, 4) === year ? dateShort : dateFull;
  return `${f(p.start)} to ${f(p.end)}`;
}

// ---------- fetching ----------

const cache = new Map();
export function forget() { cache.clear(); }

function load(p) {
  const url = `/api/entries?from=${p.start}&to=${p.end}${whoQuery("&")}`;
  if (!cache.has(url)) cache.set(url, api("GET", url).catch((err) => { cache.delete(url); throw err; }));
  return cache.get(url);
}

// ---------- grouping ----------

// Fixed costs (rent, EMIs, SIPs) form one row of their own under every split, kept below the
// everyday rows, never ranked with them, and drawn in FIXED_COLOR.
const fixedLabel = () => mine(state.meta.categories).find((c) => c.fixed)?.name || "Fixed costs";

function owner(t) {
  return state.meta.accounts.find((a) => a.id === t.account_id)?.person || "Shared";
}

const KEYS = {
  none: () => ["All"],
  category: (t) => [t.category || "No category"],
  tag: (t) => (t.tags.length ? t.tags : ["No tag"]),
  account: (t) => [t.account],
  person: (t) => [owner(t)],
  daytype: (t) => [weekday(t.day) >= 5 ? "Weekends" : "Weekdays"],
};
// Groups that a click can turn into a filter.
const DRILL = { category: "category", tag: "tag", account: "account", person: "person" };

function keep(t) {
  if (t.kind !== q.measure) return false;
  // Fixed costs follow the eye, unless picked as the only category.
  if (!q.category && !showFixed() && t.fixed) return false;
  if (q.category && t.category !== q.category) return false;
  if (q.without && t.category === q.without) return false;
  if (q.account && t.account !== q.account && t.to_account !== q.account) return false;
  if (q.tag && !t.tags.includes(q.tag)) return false;
  if (q.person && owner(t) !== q.person) return false;
  if (q.min !== "" && t.amount_paise < Number(q.min) * 100) return false;
  if (q.max !== "" && t.amount_paise > Number(q.max) * 100) return false;
  const text = q.text.trim().toLowerCase();
  if (text && ![t.note, t.category, t.account, t.person, ...t.tags].some((x) => x && x.toLowerCase().includes(text))) return false;
  return true;
}

// The time buckets of a period: [{ key, label, title, start, end }].
function buckets(p) {
  const out = [];
  if (q.time === "none") return [{ key: "all", label: "", title: periodName(p), start: p.start, end: p.end }];
  if (q.time === "weekday") {
    return WEEKDAYS.map((w, i) => ({ key: i, label: w, title: WEEKDAY_NAMES[i], start: p.start, end: p.end }));
  }
  const manyYears = p.start.slice(0, 4) !== p.end.slice(0, 4);
  if (q.time === "month") {
    for (let ym = p.start.slice(0, 7); ym <= p.end.slice(0, 7); ym = shiftMonth(ym, 1)) {
      out.push({ key: ym, label: manyYears ? `${monthShort(ym)} ${ym.slice(2, 4)}` : monthShort(ym), title: longMonth(ym),
        start: ym < p.start.slice(0, 7) ? p.start : ym + "-01", end: min(monthEnd(ym), p.end) });
    }
    out[0].start = p.start;
    return out;
  }
  const oneMonth = p.start.slice(0, 7) === p.end.slice(0, 7);
  if (q.time === "week") {
    for (let day = addDays(p.start, -weekday(p.start)); day <= p.end; day = addDays(day, 7)) {
      const start = day < p.start ? p.start : day;
      const end = min(addDays(day, 6), p.end);
      out.push({ key: day, label: dateShort(start), title: `${dateShort(start)} to ${dateShort(end)}`, start, end });
    }
    return out;
  }
  for (let day = p.start; day <= p.end; day = addDays(day, 1)) {
    out.push({ key: day, label: oneMonth ? String(Number(day.slice(8))) : dateShort(day), title: dayFull(day), start: day, end: day });
  }
  return out;
}

const bucketOf = (day) => (q.time === "none" ? "all" : q.time === "weekday" ? weekday(day)
  : q.time === "month" ? day.slice(0, 7) : q.time === "week" ? addDays(day, -weekday(day)) : day);

// How many days count towards "an average a day": only days that have happened,
// and with the weekday/weekend split only days of that kind.
function dayCount(start, end, seen, group) {
  let n = 0;
  for (let day = start; day <= min(end, seen); day = addDays(day, 1)) {
    if (group === "Weekdays" && weekday(day) >= 5) continue;
    if (group === "Weekends" && weekday(day) < 5) continue;
    n++;
  }
  return n;
}

/* Add up a period. Returns { groups: Map name -> cell, total: cell } where a cell is
   { sum, count, by: Map bucketKey -> { sum, count } }. Entries after `seen` are left out, and
   fixed costs too with `everyday`. Under a split, fixed costs add up in one row, fixedLabel(). */
function tally(entries, seen, everyday = false) {
  const cell = () => ({ sum: 0, count: 0, by: new Map(), max: 0, first: null, last: null, days: new Set() });
  const put = (c, key, paise, day) => {
    c.sum += paise; c.count += 1;
    c.max = Math.max(c.max, paise); c.days.add(day);
    if (!c.first || day < c.first) c.first = day;
    if (!c.last || day > c.last) c.last = day;
    const b = c.by.get(key) || { sum: 0, count: 0 };
    b.sum += paise; b.count += 1;
    c.by.set(key, b);
  };
  const groups = new Map(), total = cell(), fixed = fixedLabel();
  for (const t of entries) {
    if (t.day > seen || !keep(t) || (everyday && t.fixed)) continue;
    const key = bucketOf(t.day);
    put(total, key, t.amount_paise, t.day);
    for (const g of t.fixed && q.split !== "none" ? [fixed] : KEYS[q.split](t)) {
      if (!groups.has(g)) groups.set(g, cell());
      put(groups.get(g), key, t.amount_paise, t.day);
    }
  }
  return { groups, total };
}

// One number from a cell, in the chosen value. Counts come back x100 so charts can treat them like paise.
function valueOf(c, days) {
  if (!c) return 0;
  if (q.value === "count") return c.count * 100;
  if (q.value === "avg") return c.count ? c.sum / c.count : 0;
  if (q.value === "perday") return days ? c.sum / days : 0;
  return c.sum;
}
const fmt = (v) => (q.value === "count" ? String(Math.round(v / 100)) : rupees(v));
const tickFmt = (v) => (q.value === "count" ? String(Math.round(v / 100)) : short(v));

// Days for a bucket (or the whole period) of one group, weekdays counted one by one.
function daysFor(p, b, seen, group) {
  if (q.time === "weekday" && b) {
    let n = 0;
    for (let day = p.start; day <= min(p.end, seen); day = addDays(day, 1)) if (weekday(day) === b.key) n++;
    return n;
  }
  return b ? dayCount(b.start, b.end, seen, group) : dayCount(p.start, p.end, seen, group);
}

// ---------- the controls ----------

function pick(value, options, onchange, label) {
  return el("select", { class: "input select", "aria-label": label, onchange: (e) => onchange(e.target.value) },
    Object.entries(options).map(([v, text]) => el("option", { value: v, text, selected: String(value) === v })));
}

function controls(ctx, redo) {
  const { meta } = state;
  const set = (key) => (v) => { q[key] = v; redo(true); };
  const days = ranges(ctx.ym);
  const custom = q.range === "custom";
  const p = period(ctx.ym);
  const dayBox = (key, label) => dateBox(q[key] || (key === "from" ? p.start : p.end),
    { "aria-label": label, onchange: (e) => { q[key] = e.target.value; redo(true); } }).input;

  const ask = el("div", { class: "ask" },
    el("span", { text: "Show" }), pick(q.measure, MEASURES, set("measure"), "What to show"),
    el("span", { text: "as" }), pick(q.value, VALUES, set("value"), "How to count it"),
    el("span", { text: "split by" }), pick(q.split, splits(), set("split"), "Split by"),
    el("span", { text: "over" }), pick(q.time, TIMES, set("time"), "Over time"),
    el("span", { text: "for" }), pick(q.range, days, set("range"), "Period"),
    custom && dayBox("from", "From"), custom && el("span", { text: "to" }), custom && dayBox("to", "To"),
    el("span", { text: "compared with" }), pick(q.vs, VERSUS, set("vs"), "Compare with"));

  // ---- filters ----
  const names = (list) => Object.fromEntries([["", "any"], ...list.map((n) => [n, n])]);
  const cats = byName(mine(meta.categories)).filter((c) => q.measure !== "expense" || c.kind === "expense").map((c) => c.name);
  const text = el("input", { class: "input", type: "search", placeholder: "Words in the note", value: q.text, "aria-label": "Note contains" });
  let typing;
  text.addEventListener("input", () => { clearTimeout(typing); typing = setTimeout(() => { q.text = text.value; redo(false); }, 250); });
  const amount = (key, label) => el("input", { class: "input", type: "number", min: 0, placeholder: label, value: q[key], "aria-label": label,
    onchange: (e) => { q[key] = e.target.value; redo(true); } });
  const field = (label, control) => el("label", { class: "field-inline" }, el("span", { text: label }), control);
  const on = Object.keys(NO_FILTERS).filter((k) => q[k] !== "");
  const filters = () => [
    el("div", { class: "filter-grid" },
      field("Only category", pick(q.category, names(cats), set("category"), "Only category")),
      field("Leave out category", pick(q.without, names(cats), set("without"), "Leave out category")),
      field("Account", pick(q.account, names(mine(meta.accounts).map((a) => a.name)), set("account"), "Account")),
      field("Tag", pick(q.tag, names(meta.tags), set("tag"), "Tag")),
      multiPerson() && field("Person", pick(q.person, names([...meta.people.map((x) => x.name), "Shared"]), set("person"), "Person")),
      field("Note contains", text),
      field("At least ₹", amount("min", "No lower limit")),
      field("At most ₹", amount("max", "No upper limit"))),
    on.length ? el("div", { class: "panel-actions" }, el("button", { type: "button", class: "btn small", onclick: () => { Object.assign(q, NO_FILTERS); redo(true); } }, "Clear filters")) : null];

  // ---- ideas and how to read it ----
  const idea = ([title, about, preset]) => el("button", { type: "button", class: "idea",
    onclick: () => { Object.assign(q, { measure: "expense", sorts: [] }, NO_FILTERS, preset); open.panel = null; redo(true); } },
    el("b", { text: title }), el("span", { text: about }));
  const guide = () => [
    el("div", { class: "idea-grid" }, ideas(ctx.top).map(idea)),
    el("p", { class: "note", style: "margin-top:14px", text:
      "Read the line above as a sentence and change any word to ask something else. " +
      "\"An average a day\" divides by the days that have passed, so a month in progress is fair against a full one. " +
      "Comparisons stop at the same point in the earlier period, and on a chart the earlier period shows as a tick on each bar. " +
      "Click a row in the table to look only at that, and a day or month on the chart to open it." })];

  // ---- sort: rules applied in order, like Notion's ----
  const props = sortProps(ctx.ym);
  const rules = q.sorts.filter((r) => props[r.by]);
  const setRules = (list) => { q.sorts = list; redo(true); };
  const unused = Object.keys(props).filter((k) => !rules.some((r) => r.by === k));
  const sorter = () => [
    rules.length ? el("div", { class: "sort-rules" }, rules.map((r, i) => el("div", { class: "sort-rule" },
      el("span", { class: "note", text: i ? "then by" : "Sort by" }),
      pick(r.by, Object.fromEntries(Object.entries(props).filter(([k]) => k === r.by || unused.includes(k))),
        (by) => setRules(rules.map((x, j) => (j === i ? { by, dir: firstDir(by) } : x))), "Sort by"),
      pick(r.dir, { asc: "Ascending", desc: "Descending" }, (dir) => setRules(rules.map((x, j) => (j === i ? { ...x, dir } : x))), "Direction"),
      el("button", { type: "button", class: "icon-btn small", "aria-label": `Remove the sort by ${props[r.by]}`, title: "Remove",
        onclick: () => setRules(rules.filter((_, j) => j !== i)) }, icon("close")))))
      : el("p", { class: "note", text: `The table shows the largest ${valueWord()} first. Add a sort to order it another way.` }),
    el("div", { class: "panel-actions" },
      unused.length ? el("button", { type: "button", class: "btn small", onclick: () => setRules([...rules, { by: unused[0], dir: firstDir(unused[0]) }]) }, icon("plus"), "Add a sort") : null,
      rules.length ? el("button", { type: "button", class: "btn small", onclick: () => setRules([]) }, "Delete sort") : null)];

  // ---- the buttons beside the question, and the one panel they open ----
  if (open.panel === "sort" && q.split === "none") open.panel = null;
  const toggle = (name) => () => { open.panel = open.panel === name ? null : name; redo(true); };
  const tool = (name, label, count) => el("button", { type: "button", class: "icon-btn tool", title: label,
    "aria-label": count ? `${label}, ${count} on` : label, "aria-expanded": String(open.panel === name), onclick: toggle(name) },
    icon(name === "filters" ? "filter" : name), count ? el("span", { class: "badge", text: String(count) }) : null);
  const tools = el("div", { class: "ask-tools" },
    q.split !== "none" ? tool("sort", "Sort", rules.length) : null,
    tool("filters", "Filter", on.length),
    fixedToggle(() => redo(true), "tool"),
    el("div", { class: "ideas-pill" },
      el("button", { type: "button", "aria-expanded": String(open.panel === "ideas"), onclick: toggle("ideas") }, icon("bulb"), "Ideas to try"),
      changed() ? el("button", { type: "button", class: "reset", title: "Start over", "aria-label": "Start over: back to the default question, no filters or sorts",
        onclick: () => { Object.assign(q, structuredClone(START)); open.panel = null; redo(true); } }, icon("reset")) : null));
  const panels = { sort: ["Sort the table", sorter], filters: ["Filter", filters], ideas: ["Ideas to try", guide] };
  const panel = open.panel && el("div", { class: "ask-panel" },
    el("div", { class: "panel-head" }, el("b", { text: panels[open.panel][0] }),
      el("button", { type: "button", class: "icon-btn small", "aria-label": "Close", onclick: toggle(open.panel) }, icon("close"))),
    panels[open.panel][1]());

  return card({ class: "ask-card" }, el("div", { class: "ask-top" }, ask, tools), panel);
}

// ---------- the answer ----------

// A row's own little timeline, packed against the numbers. Each bar is scaled to the row's
// highest; hovering shows its value, lights up the same day in every row and names it in the header.
function spark(values, bs, partialLast, income) {
  const max = Math.max(...values, 1);
  const mark = (slot, i, on) => slot.closest(".trend")?.querySelectorAll(`.spark-slot[data-i="${i}"]`).forEach((n) => n.classList.toggle("hot", on));
  return el("span", { class: `spark${income ? " income" : ""}`, "aria-hidden": "true" }, values.map((v, i) => {
    const show = (e) => { mark(e.currentTarget, i, true); showTip(tipRows(bs[i].title, fmt(v)), e.clientX, e.clientY); };
    return el("span", { class: "spark-slot", "data-i": i, onpointerenter: show, onpointermove: show,
      onpointerleave: (e) => { mark(e.currentTarget, i, false); hideTip(); } },
      el("i", { class: !v ? "none" : partialLast && i === values.length - 1 ? "part" : null,
        style: v ? `height:${Math.max(6, (v / max) * 100)}%` : null }));
  }));
}

function answer(ctx, cur, prev, redo) {
  const today = state.meta.today;
  const { p, entries } = cur;
  const seen = min(p.end, today);
  const now = tally(entries, seen);
  const bs = buckets(p);
  const versus = q.vs !== "none";

  // The earlier period: cut to the same length for totals, whole for the ticks on the chart.
  let before = null, ticks = null;
  if (versus) {
    const length = ord(seen) - ord(p.start);
    const cut = min(prev.p.end, addDays(prev.p.start, Math.max(0, length)));
    before = { p: { ...prev.p, end: cut }, seen: cut, t: tally(prev.entries, cut), daily: tally(prev.entries, cut, true) };
    const whole = tally(prev.entries, min(prev.p.end, today));
    const pb = buckets(prev.p);
    ticks = bs.map((b, i) => {
      const other = q.time === "weekday" || q.time === "none" ? pb.find((x) => x.key === b.key) : pb[i];
      return other ? valueOf(whole.total.by.get(other.key), daysFor(prev.p, q.time === "none" ? null : other, min(prev.p.end, today))) : 0;
    });
  }

  if (!now.total.count) {
    return [null, card({}, el("p", { class: "empty", text: `Nothing ${MEASURES[q.measure]} in ${periodName(p)}${Object.keys(NO_FILTERS).some((k) => q[k] !== "") ? " with these filters" : ""}. Try a longer period or fewer filters.` }))];
  }

  // Groups, largest first in the chosen value.
  const groupDays = (g) => daysFor(p, null, seen, q.split === "daytype" ? g : undefined);
  const fixedName = fixedLabel();
  const all = [...now.groups].map(([name, c]) => ({ name, c, v: valueOf(c, groupDays(name)), fixed: name === fixedName }));
  const fixedRow = all.find((r) => r.fixed);
  const rows = all.filter((r) => !r.fixed).sort((a, b) => b.v - a.v);
  const top = q.split === "none" ? rows : rows.slice(0, 7);
  const rest = q.split === "none" ? [] : rows.slice(7);
  const colours = q.split === "none" ? [q.measure === "income" ? "var(--accent)" : "var(--spend)"]
    : q.split === "category" ? categoryColors(top.map((r) => r.name), q.measure === "income" ? "income" : "expense")
    : top.map((_, i) => `var(--s${i + 1})`);
  const stackable = q.split !== "none" && (q.value === "sum" || q.value === "count" || (q.value === "perday" && q.split !== "daytype"));
  const totalDays = daysFor(p, null, seen);
  const totalValue = valueOf(now.total, totalDays);
  // The figures speak of everyday spending; fixed costs get a figure of their own.
  // (Asked only about fixed costs, there is nothing else, so the figures are theirs.)
  const daily = tally(entries, seen, true);
  const base = daily.total.count ? daily : now;
  const fixedSum = now.total.sum - daily.total.sum;
  const everydayValue = valueOf(daily.total, totalDays);

  const cellValue = (c, b, g) => valueOf(c?.by.get(b.key), daysFor(p, b, seen, q.split === "daytype" ? g : undefined));

  // ---- figures ----
  let change = null;
  if (before) {
    const was = valueOf((base === daily ? before.daily : before.t).total, daysFor(before.p, null, before.seen));
    const is = valueOf(base.total, totalDays);
    change = was ? Math.round(((is - was) / was) * 100) : null;
  }
  const good = (c) => (q.measure === "income" ? (c > 0 ? "up" : c < 0 ? "down" : "") : q.measure === "expense" ? (c > 0 ? "down" : c < 0 ? "up" : "") : "");
  const { sum, count } = base.total;
  const label = MEASURES[q.measure][0].toUpperCase() + MEASURES[q.measure].slice(1);
  const facts = el("div", { class: "facts" },
    fact(label, money(sum), { hint: base === daily && fixedSum ? "Without fixed costs" : null }),
    fact("Per day", totalDays && sum ? rupees(sum / totalDays) : null, { hint: `Over ${plural(totalDays, "day")}` }),
    fact("Entries", count ? String(count) : null),
    fact("Per entry", count ? rupees(sum / count) : null, { hint: "Average entry" }),
    fact("Fixed costs", base === daily && fixedSum ? money(fixedSum) : null),
    versus && changeFact(shortPeriod(before.p), change, MEASURES[q.measure],
      q.measure === "income" ? true : q.measure === "expense" ? false : null),
    q.split !== "none" && rows[0] && fact(`Top ${SPLITS[q.split]}`, rows[0].name));

  // ---- chart ----
  let chartCard = null;
  if (q.time !== "none") {
    const chart = el("div", { class: "chart" });
    const logged = new Set(entries.filter((t) => t.kind === "expense").map((t) => t.day));
    const dots = q.time === "day" && q.measure === "expense";
    // A diamond in place of the dot: a fixed cost was paid that day (shown or not).
    const paidFixed = new Set(entries.filter((t) => t.kind === "expense" && t.fixed).map((t) => t.day));
    const items = bs.map((b, i) => {
      const parts = stackable ? [
        ...top.map((r, k) => ({ name: r.name, paise: cellValue(r.c, b, r.name), color: colours[k] })),
        ...(rest.length ? [{ name: "The rest", paise: rest.reduce((s, r) => s + cellValue(r.c, b, r.name), 0), color: "var(--s-owed)" }] : []),
        ...(fixedRow ? [{ name: fixedRow.name, paise: cellValue(fixedRow.c, b, fixedRow.name), color: FIXED_COLOR }] : []),
      ] : null;
      const paise = valueOf(now.total.by.get(b.key), daysFor(p, b, seen));
      return { ...b, paise, parts, target: ticks ? ticks[i] : 0, mark: dots && paidFixed.has(b.key),
        cls: q.measure === "income" ? "" : "spend",
        dot: dots ? (b.key > today ? "future" : logged.has(b.key) ? "on" : "off") : null };
    });
    const tip = (item) => {
      const lines = (item.parts || (q.split === "none" ? [] : top.map((r) => ({ name: r.name, paise: cellValue(r.c, item, r.name) }))))
        .filter((x) => x.paise > 0).sort((a, b) => b.paise - a.paise).slice(0, 6).map((x) => [x.name, fmt(x.paise)]);
      if (ticks) lines.push([shortPeriod(prev.p), fmt(item.target)]);
      const empty = dots && item.dot === "off" ? "Not logged · click to fill" : fmt(item.paise);
      return tipRows(item.title, empty, lines);
    };
    const onPick = q.time === "day" ? (item) => {
      if (item.key > today) return;
      if (dots && item.dot === "off") return fillDay(item.key).catch((err) => toast(err.message));
      ctx.goDay(item.key);
    } : q.time === "month" ? (item) => { Object.assign(q, { range: "month", time: "day" }); ctx.goMonth(item.key); } : null;
    columns(chart, { items, tip, onPick, tick: tickFmt, height: 260, maxBar: bs.length <= 12 ? 56 : 24,
      ariaLabel: `${VALUES[q.value]} ${MEASURES[q.measure]} over ${TIMES[q.time]} for ${periodName(p)}.` });
    const key = el("p", { class: "chart-key" },
      stackable && [...top.map((r, k) => el("span", {}, el("i", { style: `background:${colours[k]}` }), r.name)),
        rest.length ? el("span", {}, el("i", { style: "background:var(--s-owed)" }), `Other (${rest.length})`) : null,
        fixedRow ? el("span", {}, el("i", { style: `background:${FIXED_COLOR}` }), fixedRow.name) : null],
      ticks && el("span", {}, el("i", { class: "tick-key", style: "background:var(--text)" }), shortPeriod(prev.p)),
      dots && el("span", {}, el("i", { class: "ring", style: "box-shadow:inset 0 0 0 1.2px var(--text-3)" }), "Not logged"),
      dots && paidFixed.size ? el("span", {}, el("i", { class: "diamond", style: "background:var(--s7)" }), "Fixed cost paid") : null);
    const what = { sum: label, perday: `${label} per day`, count: "Entries", avg: "Average entry" }[q.value];
    chartCard = card({}, cardHead(`${what} by ${q.time === "weekday" ? "weekday" : TIMES[q.time].replace(/s$/, "")}`), chart, key);
  }

  // ---- table ----
  const showBuckets = q.time !== "none" && bs.length <= 6;
  const hasSpark = q.time !== "none" && bs.length > 1 && bs.length <= 62;
  const share = q.value === "sum" || q.value === "count";
  const partial = bs.at(-1).end >= today && bs.at(-1).start <= today;
  const num = (text) => el("span", { class: "trend-num", text });
  const head = [el("span", {}), hasSpark ? el("span", { class: "spark labels" }, bs.map((b, i) => el("span", { class: "spark-slot", "data-i": i }, el("em", { text: b.label })))) : null,
    ...(showBuckets ? bs.map((b) => num(b.label + (b.end >= today && b.start <= today ? " so far" : ""))) : []),
    num(showBuckets ? "All" : cap(valueWord())), share && q.split !== "tag" ? num("Share") : null,
    versus ? num("Before") : null, versus ? num("Change") : null].filter(Boolean);
  const name = hasSpark ? "minmax(110px, auto) minmax(160px, 1fr)" : "minmax(110px, 1.4fr)";
  const cols = `${name}${" minmax(70px, auto)".repeat(head.length - (hasSpark ? 2 : 1))}`;
  const withBefore = (r, total = false) => {
    const was = before ? (total ? valueOf(before.t.total, daysFor(before.p, null, before.seen))
      : valueOf(before.t.groups.get(r.name), daysFor(before.p, null, before.seen, q.split === "daytype" ? r.name : undefined))) : 0;
    return { ...r, was, diff: was ? Math.round(((r.v - was) / was) * 100) : null };
  };

  // Sort rules from the Sort panel, applied in order; rows start largest first, and the sort is stable.
  const props = sortProps(ctx.ym);
  const rules = q.sorts.filter((r) => props[r.by]);
  const sortKey = (r, by) => {
    if (by.startsWith("b:")) { const b = bs.find((x) => `b:${x.key}` === by); return cellValue(r.c, b, r.name); }
    return { value: r.v, name: r.name, count: r.c.count, avg: r.c.sum / r.c.count, largest: r.c.max, days: r.c.days.size,
      first: r.c.first, last: r.c.last, before: r.was, change: r.diff }[by];
  };
  const ordered = rows.map((r) => withBefore(r)).sort((a, b) => {
    for (const { by, dir } of rules) {
      const x = sortKey(a, by), y = sortKey(b, by);
      if (x == null || y == null) { if (x == y) continue; return x == null ? 1 : -1; }   // blanks last either way
      const c = typeof x === "string" ? x.localeCompare(y) : x - y;
      if (c) return dir === "asc" ? c : -c;
    }
    return 0;
  });

  const line = (r, total = false) => {
    const { was, diff } = r;
    const drill = !total && !r.fixed && DRILL[q.split] && !["No category", "No tag", "Shared"].includes(r.name);
    const cells = [
      el("span", { class: "trend-name", role: "rowheader" }, r.name),
      hasSpark ? spark(bs.map((b) => total ? valueOf(now.total.by.get(b.key), daysFor(p, b, seen)) : cellValue(r.c, b, r.name)), bs, partial, q.measure === "income") : null,
      ...(showBuckets ? bs.map((b) => el("span", { class: "trend-num", role: "cell", text: fmt(total ? valueOf(now.total.by.get(b.key), daysFor(p, b, seen)) : cellValue(r.c, b, r.name)) })) : []),
      el("span", { class: "trend-num", role: "cell" }, el("b", { text: fmt(r.v) })),
      share && q.split !== "tag" ? el("span", { class: "trend-num muted", role: "cell",
        text: total ? "100%" : r.fixed ? "–" : `${pct(r.v, base === daily ? everydayValue : totalValue)}%` }) : null,
      versus ? el("span", { class: "trend-num muted", role: "cell", text: was ? fmt(was) : "–" }) : null,
      versus ? el("span", { class: `trend-num ${diff ? good(diff) : ""}`, role: "cell", text: diff == null ? (r.v ? "new" : "–") : `${diff > 0 ? "+" : ""}${diff}%` }) : null,
    ].filter(Boolean);
    const node = el(drill ? "button" : "div", { class: `trend-row ${total ? "total" : ""} ${r.fixed ? "fixed-tier" : ""} ${drill ? "drill" : ""}`, role: "row",
      type: drill ? "button" : null,
      onclick: drill ? () => {
        q[DRILL[q.split]] = r.name;
        q.split = q.split === "category" ? "tag" : "category";
        open.panel = "filters";
        toast(`Only ${r.name} now. Change it under Filters.`);
        redo(true);
      } : null }, cells);
    return node;
  };
  const table = el("div", { class: "trend", role: "table", style: `grid-template-columns:${cols}`,
    "aria-label": `${VALUES[q.value]} ${MEASURES[q.measure]} by ${SPLITS[q.split]}` },
    el("div", { class: "trend-row head", role: "row" }, head),
    q.split !== "none" ? ordered.map((r) => line(r)) : null,
    q.split !== "none" && fixedRow ? line(withBefore(fixedRow)) : null,
    line(withBefore({ name: q.split === "none" ? `All ${MEASURES[q.measure]}` : "All", c: now.total, v: totalValue }, true), true));
  const tableCard = card({}, cardHead(q.split === "none" ? "In numbers" : `By ${SPLITS[q.split]}`,
    q.split === "tag" ? el("span", { class: "note", text: "An entry with two tags counts under both." }) : null),
    el("div", { class: "table-scroll" }, table));

  return [facts, chartCard, tableCard];
}

// ---------- the view ----------

/* ctx: { ym, top (largest category this month, for an idea), goDay(day), goMonth(ym), showFacts(node or null) } */
export function chartsView(ctx) {
  const ask = el("div", {});
  const result = el("div", { class: "stack" }, card({}, el("p", { class: "note", text: "Working it out…" })));
  let seq = 0;

  async function redo(withControls) {
    if (withControls) ask.replaceChildren(controls(ctx, redo));
    const mine = ++seq;
    const p = period(ctx.ym);
    try {
      const prevP = q.vs !== "none" ? earlier(p) : null;
      const [entries, prevEntries] = await Promise.all([load(p), prevP ? load(prevP) : null]);
      if (mine !== seq) return;
      // The figures go above the Spend tabs, where Days and Entries show the month's.
      const [facts, ...cards] = answer(ctx, { p, entries }, prevP && { p: prevP, entries: prevEntries }, redo);
      ctx.showFacts(facts);
      result.replaceChildren(...cards.filter(Boolean));
    } catch (err) {
      if (mine === seq) { ctx.showFacts(null); result.replaceChildren(card({}, el("p", { class: "empty", text: err.message }))); }
    }
  }
  redo(true);
  return el("div", { class: "stack" }, ask, result);
}
