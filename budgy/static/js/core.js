// Shared helpers: DOM building, money and date formatting, the API client and app state.

export const $ = (id) => document.getElementById(id);
const SVG_NS = "http://www.w3.org/2000/svg";

export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? "" : v);
  }
  // Any depth: a list of parts may hold lists of parts.
  for (const c of children.flat(Infinity)) if (c != null && c !== false && c !== "") node.append(c);
  return node;
}

export function svg(tag, attrs = {}) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  return node;
}

// Icons are fixed strings from this file, never user data.
const ICONS = {
  home: '<path d="M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/>',
  spend: '<path d="M4 6h16M4 12h16M4 18h10"/>',
  wealth: '<path d="M4 19V10M10 19V5M16 19v-7M22 19H2"/>',
  plan: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="4"/><path d="M12 3v2M12 19v2"/>',
  prefs: '<path d="M4 7h10M18 7h2M4 17h2M10 17h10"/><circle cx="16" cy="7" r="2"/><circle cx="8" cy="17" r="2"/>',
  download: '<path d="M12 4v11M7.5 11 12 15.5 16.5 11M5 19.5h14"/>',
  key: '<circle cx="8" cy="15" r="4.5"/><path d="m11.2 11.8 8.3-8.3M16.5 6.5l2.5 2.5M14 9l2 2"/>',
  check: '<path d="m5 12.5 4.5 4.5L19 7.5"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7.5v.5"/>',
  help: '<circle cx="12" cy="12" r="9"/><path d="M9.6 9.4a2.5 2.5 0 1 1 3.4 2.4c-.6.3-1 .8-1 1.5v.6M12 16.8v.2"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  up: '<path d="m5 15 7-7 7 7"/>',
  down: '<path d="m5 9 7 7 7-7"/>',
  left: '<path d="m15 5-7 7 7 7"/>',
  right: '<path d="m9 5 7 7-7 7"/>',
  calendar: '<rect x="3.5" y="5" width="17" height="15.5" rx="2.5"/><path d="M3.5 10h17M8 3v4M16 3v4"/>',
  close: '<path d="M6 6l12 12M18 6 6 18"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.5 1.5M17.5 17.5 19 19M5 19l1.5-1.5M17.5 6.5 19 5"/>',
  moon: '<path d="M20 14.5A8.5 8.5 0 0 1 9.5 4a8.5 8.5 0 1 0 10.5 10.5z"/>',
  bulb: '<path d="M9.5 18h5M10.5 21h3"/><path d="M12 3a6 6 0 0 0-3.7 10.7c.8.7 1.2 1.5 1.2 2.4v.4h5v-.4c0-.9.4-1.7 1.2-2.4A6 6 0 0 0 12 3z"/>',
  sort: '<path d="M7 4v16M3.5 16.5 7 20l3.5-3.5M17 20V4M13.5 7.5 17 4l3.5 3.5"/>',
  filter: '<path d="M4 5h16l-6 7.5V19l-4 2v-8.5z"/>',
  reset: '<path d="M4 12a8 8 0 1 0 2.4-5.7L4 8.5"/><path d="M4 4v4.5h4.5"/>',
  eye: '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="3"/>',
  report: '<path d="M7 3.5h7l4 4V20a.5.5 0 0 1-.5.5h-10A.5.5 0 0 1 7 20z"/><path d="M14 3.5V8h4M10 12h5M10 15.5h5"/>',
  sync: '<path d="M20 11a8 8 0 0 0-14.3-4.9L4 8"/><path d="M4 3.5V8h4.5"/><path d="M4 13a8 8 0 0 0 14.3 4.9L20 16"/><path d="M20 20.5V16h-4.5"/>',
  "eye-off": '<path d="M9.9 5.8A9.6 9.6 0 0 1 12 5.5c6 0 9.5 6.5 9.5 6.5a17 17 0 0 1-2.6 3.4M6.6 6.6C3.9 8.3 2.5 12 2.5 12S6 18.5 12 18.5c1.9 0 3.5-.6 4.9-1.5"/><path d="M9.9 9.9a3 3 0 0 0 4.2 4.2M3 3l18 18"/>',
};

export function icon(name) {
  const node = svg("svg", {
    viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", "stroke-width": "1.8",
    "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true",
  });
  node.innerHTML = ICONS[name];
  return node;
}

// ---------- money ----------

const whole = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 });
const withPaise = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", minimumFractionDigits: 2 });

export const money = (paise) => (paise % 100 === 0 ? whole : withPaise).format(paise / 100);
export const rupees = (paise) => whole.format(Math.round(paise / 100));
export const signed = (paise) => (paise > 0 ? "+" : paise < 0 ? "−" : "") + rupees(Math.abs(paise));

// Short Indian form for axes and tight spots: ₹85K, ₹4.5L, ₹1.2Cr.
export function short(paise) {
  const r = Math.abs(paise) / 100;
  const sign = paise < 0 ? "−" : "";
  const trim = (n) => n.toLocaleString("en-IN", { maximumFractionDigits: n >= 100 ? 0 : n >= 10 ? 1 : 2 });
  if (r >= 1e7) return `${sign}₹${trim(r / 1e7)}Cr`;
  if (r >= 1e5) return `${sign}₹${trim(r / 1e5)}L`;
  if (r >= 1e3) return `${sign}₹${trim(r / 1e3)}K`;
  return `${sign}₹${Math.round(r)}`;
}

export const pct = (part, wholeAmount) => (wholeAmount ? Math.round((part / wholeAmount) * 100) : 0);

// ---------- dates ----------

export const parseDay = (iso) => { const [y, m, d] = iso.split("-").map(Number); return new Date(y, m - 1, d || 1); };
const fmt = (iso, opts) => parseDay(iso).toLocaleDateString("en-IN", opts);
export const longMonth = (ym) => fmt(ym + "-01", { month: "long", year: "numeric" });
export const monthOnly = (ym) => fmt(ym + "-01", { month: "long" });
export const monthShort = (ym) => fmt(ym + "-01", { month: "short" });
// Dates read the Indian way, day first: 15th Nov'26 (dateFull), 15th Nov where the year is plain
// (dateShort), Sat 15th Nov (dayLabel), Sat · 15th Nov'26 (dayFull). Stored and sent as YYYY-MM-DD all the same.
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
export const dateShort = (iso) => { const d = parseDay(iso); return `${ordinal(d.getDate())} ${MONTHS[d.getMonth()]}`; };
export const dateFull = (iso) => `${dateShort(iso)}'${iso.slice(2, 4)}`;
export const dayLabel = (iso) => `${WEEKDAYS[parseDay(iso).getDay()]} ${dateShort(iso)}`;
export const dayFull = (iso) => `${WEEKDAYS[parseDay(iso).getDay()]} | ${dateFull(iso)}`;

export function shiftMonth(ym, by) {
  const [y, m] = ym.split("-").map(Number);
  const d = new Date(y, m - 1 + by, 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
}

export function ordinal(n) {
  const tail = n % 100;
  const suffix = tail >= 11 && tail <= 13 ? "th" : ["th", "st", "nd", "rd"][n % 10] || "th";
  return n + suffix;
}

export const plural = (n, one, many = one + "s") => `${n} ${n === 1 ? one : many}`;
export const sizeText = (bytes) => (bytes >= 1048576 ? `${(bytes / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`);

// ---------- API ----------

export async function api(method, path, body) {
  let res;
  try {
    res = await fetch(path, {
      method,
      headers: body ? { "Content-Type": "application/json" } : {},
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new Error("Budgy is not running. Start it again from the terminal, then retry.");
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || "Something went wrong saving that.");
  return data;
}

// Send a file as the request body, with its form fields in the query string.
// A file's bytes as base64, for files sent inside JSON (bond files, a CAS with its password).
export function base64(buffer) {
  const bytes = new Uint8Array(buffer);
  let text = "";
  for (let i = 0; i < bytes.length; i += 0x8000) text += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(text);
}

export async function upload(path, fields, file) {
  const query = new URLSearchParams({ ...fields, filename: file.name });
  let res;
  try {
    res = await fetch(`${path}?${query}`, { method: "POST", body: file });
  } catch {
    throw new Error("The file could not be sent. It may be too large, or Budgy is not running.");
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || "Something went wrong storing that file.");
  return data;
}

// ---------- theme (kept on this device) ----------

export function themeMode() {
  return document.documentElement.dataset.theme || "system";
}

export function setTheme(mode) {
  if (mode === "system") delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = mode;
  try {
    if (mode === "system") localStorage.removeItem("budgy-theme");
    else localStorage.setItem("budgy-theme", mode);
  } catch {}
}

// ---------- state ----------

export const state = {
  meta: null,
  who: "",          // "" = everyone, otherwise a person id as a string
  month: null,      // the month the Spend screen is showing
  refresh: null,    // set by main.js: reload meta and redraw the current screen
};

export const whoQuery = (prefix = "?") => (state.who ? `${prefix}who=${state.who}` : "");
export const thisMonth = () => state.meta.today.slice(0, 7);
export const defaultPerson = () => state.who || String(state.meta.people[0]?.id ?? "");
export const peopleOptions = () => state.meta.people.map((p) => ({ value: String(p.id), label: p.name }));
// Chart colours for categories shown together, by name: a category's own colour (picked in
// Prefs > Categories) if it has one, else the next of --s1..--s8 that no shown category has picked.
export function categoryColors(names, kind = "expense") {
  const own = names.map((n) => mine(state.meta.categories).find((c) => c.name === n && c.kind === kind)?.color);
  const free = [1, 2, 3, 4, 5, 6, 7, 8].filter((c) => !own.includes(c));
  return own.map((c) => `var(--s${c || free.shift() || 8})`);
}

// Fixed costs (rent, EMIs, SIPs) are a tier of their own: never ranked with everyday categories,
// drawn in this neutral wherever they are shown next to them.
export const FIXED_COLOR = "var(--text-2)";

export const multiPerson = () => state.meta.people.length > 1 && !state.who;

// Accounts and categories belong to a person. Lists show only the selected person's own;
// everyone's under Everyone. (meta keeps them all, so ids still find their names.)
export const ownedBy = (rows, person) => rows.filter((r) => String(r.person_id) === String(person));
export const mine = (rows) => (state.who ? ownedBy(rows, state.who) : rows);
// Each category name once (per kind), for lists across people: the server files an entry under
// its account owner's category of that name.
export const byName = (cats) => cats.filter((c, i) =>
  cats.findIndex((x) => x.kind === c.kind && x.name.toLowerCase() === c.name.toLowerCase()) === i);
