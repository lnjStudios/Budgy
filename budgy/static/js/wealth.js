// Wealth: net worth across every place money sits.

import { $, el, icon, api, base64, state, money, rupees, short, signed, pct, monthShort, dateShort, dateFull, dayFull, whoQuery, defaultPerson,
  peopleOptions, multiPerson, plural, thisMonth, ownedBy } from "./core.js";
import { card, cardHead, addButton, stats, row, openSheet, openInfo, toast, tipRows } from "./ui.js";
import { line, pie, meter } from "./charts.js";
import { showAccounts } from "./plan.js";
import { owedSheet } from "./spend.js";
import { payCommitment, paidButton } from "./home.js";
import { bondSheet, bondsBlock, setKnownBonds } from "./bonds.js";
import { defaultAccount } from "./entry.js";

const NEW = "__new";
let view = "overview";
let focusPlace = null;   // a platform to scroll to when Platforms opens (from a bonds holding on Overview)
let emis = [];   // need commitments a loan can be paid off by, from the last /api/wealth

// Colour follows the holding type (each asset type keeps its own for life), never its rank.
const classColor = (key) => {
  const color = state.meta.asset_classes.find((c) => c.key === key)?.color;
  return color ? `var(--s${color})` : "var(--s-owed)";
};
const isOwed = (key) => state.meta.asset_classes.find((c) => c.key === key)?.liability;
// The emergency fund is the holdings of its own type: counted in net worth, shown on its own card.
const EMERGENCY = "emergency";
const isEmergency = (h) => h.asset_class === EMERGENCY;

// ---------- sheet ----------

// `preset` fills a new holding (the emergency fund card starts one of its own type).
function holdingSheet(h, placeId, preset = {}) {
  const { meta } = state;
  // Places are each person's own: the list follows "Whose", and a place opened from Platforms
  // brings its owner with it.
  const theirs = (person) => ownedBy(meta.places, person);
  const placeOptions = (v) => theirs(v.person_id).map((p) => ({ value: String(p.id), label: p.name }));
  const person = String(meta.places.find((p) => p.id === placeId)?.person_id ?? defaultPerson());
  openSheet({
    title: h ? `Update ${h.name}` : isOwed(preset.asset_class) ? "Add a loan" : "Add a holding",
    submitLabel: h ? "Save" : isOwed(preset.asset_class) ? "Add loan" : "Add holding",
    values: h
      ? { value: h.value_paise / 100, invested: h.invested_paise == null ? "" : h.invested_paise / 100, day: meta.today,
          name: h.name, place_id: h.place_id, asset_class: h.asset_class, person_id: h.person_id, note: h.note,
          rate: h.rate ?? "", commitment_id: h.commitment_id ? String(h.commitment_id) : "" }
      : { day: meta.today, place_id: placeId ?? theirs(person)[0]?.id ?? NEW, asset_class: "stocks", person_id: person, ...preset },
    fields: [
      !h && { name: "name", label: "Name", maxlength: 60, autofocus: true,
        placeholder: isOwed(preset.asset_class) ? "Car loan, home loan, personal loan" : "Stocks, Nifty 50 index fund, Savings account" },
      !h && { name: "place_id", label: "Where it is held", type: "select", half: true,
        options: (v) => [...placeOptions(v), { value: NEW, label: "Add a new place…" }] },
      !h && { name: "asset_class", label: "What it is", type: "select", half: true,
        options: meta.asset_classes.map((c) => ({ value: c.key, label: c.label })) },
      !h && { name: "new_place", label: "New place name", placeholder: "e.g. ICICI Bank, Groww, EPFO", maxlength: 40, show: (v) => v.place_id === NEW },
      { name: "value", type: "number", min: 0, half: true, autofocus: !!h,
        label: (v) => (isOwed(v.asset_class) ? "Owed now (₹)" : "Worth now (₹)") },
      { name: "invested", label: "Put in so far (₹)", type: "number", min: 0, half: true, placeholder: "Optional",
        show: (v) => !isOwed(v.asset_class), hint: "Leave empty for bank balances" },
      { name: "rate", label: "Interest (% a year)", type: "number", min: 0, step: "0.01", half: true, placeholder: "Optional",
        show: (v) => isOwed(v.asset_class) },
      { name: "commitment_id", label: "Paid off by", type: "select", half: true, show: (v) => isOwed(v.asset_class),
        hint: "Paying this EMI lowers what is owed",
        options: (v) => [{ value: "", label: "No EMI" },
          ...emis.filter((c) => String(c.person_id) === String(v.person_id) && (!c.holding_id || c.holding_id === h?.id))
            .map((c) => ({ value: String(c.id), label: `${c.name} · ${money(c.amount_paise)}` })),
          { value: NEW, label: "Add a new EMI…" }] },
      { name: "emi_amount", label: "EMI (₹ a month)", type: "number", min: 0, half: true,
        show: (v) => isOwed(v.asset_class) && v.commitment_id === NEW },
      { name: "emi_day", label: "Paid on day", type: "number", min: 1, max: 31, half: true, placeholder: "Optional",
        show: (v) => isOwed(v.asset_class) && v.commitment_id === NEW },
      { name: "day", label: "As of", type: "date", half: true },
      { name: "person_id", label: "Whose", type: "select", options: peopleOptions(), half: true },
      h && { name: "name", label: "Name", maxlength: 60 },
      h && { name: "place_id", label: "Where it is held", type: "select", half: true, options: placeOptions },
      h && { name: "asset_class", label: "What it is", type: "select", half: true,
        options: meta.asset_classes.map((c) => ({ value: c.key, label: c.label })) },
      { name: "note", label: "Note", placeholder: "Folio, account number ending, anything useful", maxlength: 200 },
    ].filter(Boolean),
    onChange(name, v, set) {
      // Someone else's: their place of the same name, else their first, else a new one.
      if (name !== "person_id") return;
      const was = meta.places.find((p) => String(p.id) === String(v.place_id))?.name;
      const list = theirs(v.person_id);
      set("place_id", String((list.find((p) => p.name === was) ?? list[0])?.id ?? (h ? v.place_id : NEW)));
    },
    async onSubmit(v) {
      if (v.value === "") throw new Error("Enter what it is worth now.");
      if (v.place_id === NEW) {
        if (!v.new_place) throw new Error("Give the new place a name.");
        const place = await api("POST", "/api/places", { name: v.new_place, person_id: v.person_id });
        meta.places.push(place);
        v.place_id = place.id;
      }
      if (!isOwed(v.asset_class)) v.commitment_id = v.rate = "";
      if (v.commitment_id === NEW) {   // the EMI is a need commitment in Plan, like rent
        if (!(Number(v.emi_amount) > 0)) throw new Error("Enter the EMI.");
        const c = await api("POST", "/api/commitments", { person_id: v.person_id, name: `${v.name || h.name} EMI`,
          amount: v.emi_amount, kind: "need", day_of_month: v.emi_day ?? "" });
        v.commitment_id = c.id;
      }
      if (h) {
        await api("PUT", `/api/holdings/${h.id}`, v);
        await api("POST", "/api/snapshots", { holding_id: h.id, day: v.day, value: v.value, invested: v.invested ?? "" });
      } else {
        await api("POST", "/api/holdings", v);
      }
      await state.refresh();
      toast(h ? "Value updated" : "Holding added");
    },
    onDelete: h && (async () => {
      await api("DELETE", `/api/holdings/${h.id}`);
      await state.refresh();
      toast("Holding deleted");
    }),
    deleteLabel: "Delete holding",
  });
}

// What a holding is made of: each stock or fund from the last Kite or Groww sync, or each bond.
const count = (q) => Number(q).toLocaleString("en-IN", { maximumFractionDigits: 3 });
const itemWords = (h) => ({ mf: ["funds", "units"], bonds: ["bonds", "units"] }[h.asset_class] ?? ["stocks", "shares"]);

function itemsSheet(h) {
  const unit = itemWords(h)[1];
  openInfo(`${h.name} · ${h.items.length}`,
    el("p", { class: "note", text: `${money(h.value_paise)} · ${h.note ? `${h.note}, ` : "as of "}${dateFull(h.as_of)}` }),
    el("div", { class: "rows", style: "margin-top:8px" }, h.items.map((i) => {
      const gain = i.value_paise - i.invested_paise;
      return row({
        title: i.name,
        sub: [i.detail && `${i.detail} · `, `${count(i.quantity)} ${unit}`,
          i.quantity ? ` · avg ${money(Math.round(i.invested_paise / i.quantity))}` : ""],
        amount: money(i.value_paise),
        side: el("span", { class: gain >= 0 ? "up" : "down",
          text: `${signed(gain)}${i.invested_paise ? ` (${pct(gain, i.invested_paise)}%)` : ""}` }),
      });
    })),
    el("div", { class: "sheet-extra" },
      el("button", { type: "button", class: "btn small", onclick: () => holdingSheet(h) }, "Edit the holding")));
}

// ---------- screen ----------

// Spend's accounts and debts are worked out from entries: they open where those are kept.
async function openFromSpend(h) {
  if (h.source === "account") showAccounts();
  else owedSheet(h.debtor);
}

const monthYear = (ym) => `${monthShort(ym)}'${ym.slice(2, 4)}`;

// A bonds holding: its bonds held now, or ended ones (sold or matured) still listed.
const hasBonds = (h) => h.bonds?.length || h.ended_bonds?.length;

// A bonds holding is worked out from its bonds: on Overview it says what is next and opens
// its platform, where everything about them is.
function bondsRow(h, showOwner, where) {
  const next = h.next_payout;
  return row({
    title: [h.name, h.payouts_due ? el("span", { class: "chip due", text: plural(h.payouts_due, "payout") + " due" }) : null],
    sub: [where, ` · ${plural(h.bonds.length, "bond")}${h.ended_bonds.length ? ` held, ${h.ended_bonds.length} sold or matured` : ""}`, next && ` · next ${money(next.lands_paise)} on ${dateShort(next.due)}`,
      showOwner && ` · ${h.person}`],
    amount: money(h.value_paise),
    onclick: view === "platforms" ? null : () => { view = "platforms"; focusPlace = h.place_id; state.refresh(); },
    label: `${h.name}, ${money(h.value_paise)}: open on Platforms`,
  });
}

// `where` is the other grouping: the platform on Overview, the type on Platforms.
function holdingRow(h, showOwner, where, open = holdingSheet) {
  if (hasBonds(h)) return bondsRow(h, showOwner, where);
  if (h.source !== "holding") {
    return row({
      title: h.name,
      sub: [h.source === "account" ? `Spend account${h.kind === "card" ? " · card" : ""}` : "Spend · lent and borrowed",
        showOwner && h.person && ` · ${h.person}`],
      amount: (h.liability ? "−" : "") + money(h.value_paise),
      onclick: () => openFromSpend(h),
      label: `${h.name}, ${money(h.value_paise)}, from Spend`,
    });
  }
  const gain = h.gain_paise == null ? null
    : `${signed(h.gain_paise)} (${h.invested_paise ? pct(h.gain_paise, h.invested_paise) : 0}%)`;
  const emi = h.emi && [` · EMI ${money(h.emi.amount_paise)}`,
    h.emi.months_left == null ? " never clears at this EMI" : h.emi.months_left ? ` · clear by ${monthYear(h.emi.clear_by)}` : ""];
  return row({
    title: [h.name, h.stale && el("span", { class: "chip due", text: "update due" })],
    sub: [where, h.items.length ? ` · ${h.items.length} ${itemWords(h)[0]}` : "",
      h.rate != null && h.liability ? ` · ${h.rate}%` : "", emi,
      showOwner && ` · ${h.person}`, ` · as of ${dateShort(h.as_of)}`],
    amount: (h.liability ? "−" : "") + money(h.value_paise),
    side: gain && el("span", { class: h.gain_paise >= 0 ? "up" : "down", text: gain }),
    onclick: () => open(h),
    label: `Update ${h.name}, ${money(h.value_paise)}`,
  });
}

// ---------- syncing a type ----------
//
// One button per type card (stocks, mutual funds, bonds). Every broker the type's holdings use
// syncs once (Kite brings stocks and Coin funds together); holdings no broker reads take a file:
// a CAS PDF, or for bonds Wint's Master Report (it rewrites them: the file wins) or a CAS (it only
// checks them). Each sync leaves a before / after report, shown straight after and kept as the
// card's "last sync".

const SYNCED = ["stocks", "mf", "bonds"];
const TYPE_WORDS = { stocks: "stocks", mf: "mutual funds", bonds: "bonds" };

function syncTip(holdings) {
  const by = [...new Set(holdings.map((h) => h.sync).filter(Boolean).map((s) => (s.ready ? s.name : `${s.name} (not set up)`)))];
  return `Sync: ${by.join(", ")}`;
}

// Sync one or more types (a platform can hold several): brokers run, then the first type still
// wanting a file opens its sheet, else what changed. `who`: a platform's owner, else the person picked.
async function syncType(keys, button, who = state.who) {
  button.disabled = true;
  button.replaceChildren(el("span", { class: "spinner" }));
  try {
    const said = [], reports = [];
    let file = null;
    for (const key of keys) {
      const r = await api("POST", `/api/wealth/sync?type=${key}${who != null ? `&who=${who}` : ""}`);
      if (r.login) {               // Kite wants today's login; its callback syncs and comes back here
        location.href = r.login;
        return;
      }
      said.push(...r.messages, ...r.warnings);
      reports.push(...r.reports.filter((x) => !reports.some((y) => y.holding === x.holding && y.at === x.at)));
      if (r.file && !file) file = [key, r.file];
    }
    if (file) {
      if (said.length) toast([...new Set(said)].join(" "));
      return statementSheet(file[0], file[1], reports);
    }
    await state.refresh();
    if (reports.length) reportSheet(reports);
    toast([...new Set(said), reports.length ? "" : "Nothing changed since the last sync."].filter(Boolean).join(" "));
  } catch (err) {
    toast(err.message);
  } finally {
    button.disabled = false;
    button.replaceChildren(icon("sync"));
  }
}

// The file for holdings no broker reads. `earlier`: reports from brokers synced just before.
function statementSheet(key, people, earlier = []) {
  const bonds = key === "bonds";
  const pdf = (v) => v.file?.name?.toLowerCase().endsWith(".pdf");
  openSheet({
    title: `Sync ${TYPE_WORDS[key]} from a file`,
    submitLabel: "Sync",
    values: { person_id: String(state.who ?? people[0]) },
    intro: el("p", { class: "note", text: bonds
      ? "Drop Wint Wealth's Master Report (Reports > Other reports > Master Report): Budgy makes your bonds there match it, adding, selling and logging payouts as it shows, then lists what changed. Or drop a CAS from NSDL or CDSL to check your bonds against your demat account; that changes nothing."
      : key === "mf"
      ? "Drop a CAS: from CAMS or KFintech (camsonline.com or MF Central, every fund you hold) or NSDL / CDSL's monthly one. It is read here, never sent anywhere. Funds already synced from Kite are left out, and your other funds typed by hand become part of it."
      : "Drop the CAS NSDL or CDSL emails you each month (shares are only in that one). It is read here, never sent anywhere. Shares already synced from Kite or Groww are left out." }),
    fields: [
      people.length > 1 && { name: "person_id", label: "Whose", type: "select",
        options: people.map((id) => ({ value: String(id), label: state.meta.people.find((p) => p.id === id)?.name ?? "?" })) },
      { name: "file", label: bonds ? "Wint's Master Report (.xlsx) or a CAS (.pdf)" : "CAS (.pdf)", type: "file",
        accept: bonds ? ".xlsx,.pdf" : ".pdf,application/pdf" },
      { name: "password", label: "PDF password", type: "password", show: pdf,
        hint: "NSDL / CDSL: your PAN in capitals. CAMS / KFintech: the one you set when asking for it. Not kept." },
    ].filter(Boolean),
    async onSubmit(v) {
      if (!v.file) throw new Error(bonds ? "Choose the report or the CAS." : "Choose the CAS PDF.");
      if (pdf(v) && !v.password) throw new Error("Enter the PDF's password.");
      const r = await api("POST", "/api/wealth/statement", { asset_class: key, person_id: v.person_id ?? people[0],
        name: v.file.name, file: base64(await v.file.arrayBuffer()), password: v.password ?? "" });
      await state.refresh();
      const all = [...r.reports, ...earlier];
      if (!all.length && !r.check) toast("Nothing changed: the file matches what Budgy already has.");
      else setTimeout(() => reportSheet(all, r.check));   // once this sheet has closed
    },
  });
}

// What one or more syncs changed: per holding, its value before and after and each line's change.
const STATUS = { new: "new", gone: "gone", changed: "changed", price: "price moved", added: "added", "added, sold": "added, sold",
  "added, matured": "added, matured", sold: "sold", matured: "matured", removed: "removed", same: "same" };

function reportSheet(reports, check = null) {
  const qty = (n) => (n == null ? "–" : count(n));
  const amount = (p) => (p == null ? "–" : money(p));
  const side = (q, p) => (q == null && p == null ? "–" : `${qty(q)} · ${amount(p)}`);
  const one = (r) => {
    const moved = r.rows.filter((x) => x.status !== "same");
    const same = r.rows.length - moved.length;
    const change = (x) => (x.after_paise ?? 0) - (x.before_paise ?? 0);
    return el("div", { class: "sync-report" },
      el("p", { class: "label", text: `${r.holding} · ${r.source}` }),
      el("p", { class: "note", text: `${dateFull(r.as_of)} · worth ${amount(r.before_paise)} → ${amount(r.after_paise)}` +
        (r.before_paise != null ? ` (${signed((r.after_paise ?? 0) - r.before_paise)})` : "") + ` · synced ${r.at.replace("T", " ").slice(0, 16)}` }),
      moved.length ? el("div", { class: "table-scroll", style: "margin:6px 0" },
        el("div", { class: "trend", role: "table", style: "grid-template-columns:minmax(140px, 1fr) repeat(4, auto); min-width:560px", "aria-label": `${r.holding}, what changed` },
          el("div", { class: "trend-row head", role: "row" }, ["Name", "", "Before", "After", "Change"].map((t, i) => el("span", { class: i > 1 ? "trend-num" : "", text: t }))),
          moved.map((x) => el("div", { class: "trend-row", role: "row" },
            el("span", { class: "trend-name", title: [x.name, x.detail].filter(Boolean).join(" · ") }, el("b", { text: x.name })),
            el("span", {}, el("span", { class: "chip", text: STATUS[x.status] ?? x.status })),
            el("span", { class: "trend-num", text: side(x.before_qty, x.before_paise) }),
            el("span", { class: "trend-num", text: side(x.after_qty, x.after_paise) }),
            el("span", { class: `trend-num ${change(x) >= 0 ? "up" : "down"}`, text: signed(change(x)) }))))) : null,
      el("p", { class: "note", text: moved.length ? (same ? `${plural(same, "other line")} unchanged.` : "") : `Nothing changed: ${plural(same, "line")} as before.` }),
      r.changes.length ? el("ul", { class: "note sync-list" }, r.changes.map((c) => el("li", { text: c }))) : null,
      r.warnings.length ? el("ul", { class: "note sync-list warn" }, r.warnings.map((c) => el("li", { text: c }))) : null);
  };
  if (!reports.length && check) return bondsCheck(check);
  openInfo(reports.length > 1 ? "Latest changes" : "Latest change report", reports.map(one),
    check ? el("div", { class: "sheet-extra" }, el("button", { type: "button", class: "btn small", onclick: () => bondsCheck(check) }, "Bonds vs the CAS")) : null);
  const dialog = $("sheet");
  dialog.classList.add("wide");
  dialog.addEventListener("close", () => dialog.classList.remove("wide"), { once: true });
}

// Bonds in demat are in the NSDL / CDSL CAS. Their value here comes from each bond's schedule,
// more exact than the CAS's price, so the CAS only checks them: units, bonds missing on either side.
function bondsCheck(r) {
  const units = (n) => plural(n, "unit");
  const add = (g) => bondSheet(null, { ...Object.fromEntries(Object.entries(g).filter(([k, x]) => x !== "" && x != null && !["value_paise", "coupon_worked_out", "notes"].includes(k))) },
    { warnings: [`From the CAS: ${g.name}. A CAS has no purchase date, price or repayment plan; fill those in from the platform.`],
      after: () => bondsCheck({ ...r, found: r.found.filter((x) => x !== g) }) });
  const all = r.matched.length + r.differ.length + r.missing.length + r.found.length;
  openInfo(`Bonds vs the CAS of ${dateFull(r.day)}`,
    el("p", { class: "note", text: !all ? "The CAS lists no bonds, and none of yours had principal out on its day."
      : r.differ.length + r.missing.length + r.found.length === 0 ? `All ${plural(r.matched.length, "bond")} match, units and all.`
      : `${plural(r.matched.length, "bond")} match.` }),
    r.differ.length ? [el("p", { class: "label", style: "margin-top:14px", text: "Units differ" }),
      el("div", { class: "rows" }, r.differ.map((b) => row({ title: b.name, sub: b.isin,
        amount: `${units(b.units)} here`, side: `${units(b.cas_units)} in the CAS` })))] : null,
    r.found.length ? [el("p", { class: "label", style: "margin-top:14px", text: "In the CAS, not in Budgy" }),
      el("div", { class: "rows" }, r.found.map((g) => row({ title: g.name,
        sub: [g.isin, g.units !== "" && ` · ${units(g.units)}`, g.coupon !== "" && ` · ${g.coupon}%`, g.maturity && ` · matures ${dateFull(g.maturity)}`],
        amount: g.value_paise ? money(g.value_paise) : "", side: "Add", onclick: () => add(g), label: `Add ${g.name}` })))] : null,
    r.missing.length ? [el("p", { class: "label", style: "margin-top:14px", text: "In Budgy, not in the CAS" }),
      el("p", { class: "note", text: "Sold, repaid early, or held outside demat? Drop Wint's Master Report to bring them up to date." }),
      el("div", { class: "rows" }, r.missing.map((b) => row({ title: b.name, sub: b.isin || "no ISIN saved", amount: units(b.units) })))] : null);
}

// A type card's head: its sync button, and its last sync, newest first, to open again.
function typeHead(g) {
  return syncHead(g.title, g.net, SYNCED.includes(g.key) ? g.holdings : []);
}

// A card's head with its sync button (for the syncable types among `holdings`) and its last sync.
function syncHead(title, total, holdings, who) {
  const head = el("div", { class: "group-head" }, el("h2", { text: title }), el("span", { class: "group-total", text: money(total) }));
  const synced = holdings.filter((h) => h.sync && SYNCED.includes(h.asset_class));
  if (!synced.length) return head;
  const keys = SYNCED.filter((k) => synced.some((h) => h.asset_class === k));
  const last = synced.map((h) => h.last_sync).filter(Boolean).sort((a, b) => (a.at < b.at ? 1 : -1));
  const button = el("button", { type: "button", class: "icon-btn small", title: syncTip(synced), "aria-label": `Sync ${title}`,
    onclick: () => syncType(keys, button, who) }, icon("sync"));
  if (last.length) {
    head.append(el("button", { type: "button", class: "icon-btn small", title: `Latest change report · ${dayFull(last[0].at.slice(0, 10))}`,
      "aria-label": `Latest change report for ${title}`, onclick: () => reportSheet(last) }, icon("report")));
  }
  head.append(button);
  return head;
}

const placeName = (h) => (h.source === "holding" ? state.meta.places.find((p) => p.id === h.place_id)?.name : "Spend");
// Each person has their own places, so under Everyone two can share a name: say whose.
const placeTitle = (p) => (p.person && !state.who && multiPerson() ? `${p.name} · ${p.person}` : p.name);
const net = (holdings) => holdings.reduce((s, h) => s + (h.liability ? -h.value_paise : h.value_paise), 0);

// Spend's side (accounts, card dues, money lent and borrowed) sits under Bank & cash, owed
// lines below the rest; typed loans have their own card, the emergency fund too.
function byType(w) {
  const cash = state.meta.asset_classes.find((c) => c.key === "cash")?.label ?? "Bank & cash";
  const signedValue = (h) => (h.liability ? -h.value_paise : h.value_paise);
  const map = new Map();
  for (const h of w.places.flatMap((p) => p.holdings).filter((x) => !isEmergency(x) && (x.source !== "holding" || !x.liability))) {
    const title = h.source === "holding" ? h.class_label : cash;
    if (!map.has(title)) map.set(title, { key: h.source === "holding" ? h.asset_class : "cash", holdings: [] });
    map.get(title).holdings.push(h);
  }
  return [...map].map(([title, { key, holdings }]) => ({ title, key, holdings: holdings.sort((a, b) => signedValue(b) - signedValue(a)), net: net(holdings) }))
    .sort((a, b) => b.net - a.net);
}

// What moved between two points of the timeline, by type (Bank & cash, Bonds, ...), biggest first.
// Owed types are negative in `parts`, so a loan or card going up shows as a minus.
function movers(before, after) {
  if (!before?.parts || !after?.parts) return [];
  return [...new Set([...Object.keys(before.parts), ...Object.keys(after.parts)])].filter((k) => k.startsWith("t:"))
    .map((k) => [focusLabel(k), (after.parts[k] ?? 0) - (before.parts[k] ?? 0)])
    .filter(([label, paise]) => label && Math.abs(paise) >= 100)
    .sort((a, b) => Math.abs(b[1]) - Math.abs(a[1]));
}
const moverText = ([label, paise]) => `${label} ${signed(paise)}`;

export function changeNote(w) {
  if (w.month_change_paise == null) return null;
  const [before, now] = w.timeline.slice(-2);
  const moved = movers(before, now);
  return [
    el("p", { class: "note" },
      el("span", { class: w.month_change_paise >= 0 ? "up" : "down", text: signed(w.month_change_paise) }),
      ` since ${dateShort(before.day)}`),
    moved.length ? el("p", { class: "note movers", title: moved.map(moverText).join("\n") },
      moved.slice(0, 3).map(([label, paise], i) => [i ? " · " : "", `${label} `,
        el("span", { class: paise >= 0 ? "up" : "down", text: signed(paise) })])) : null,
  ];
}

// Actual net worth (solid; dimmed while not everything held today had a value yet) against
// the plan (dotted), which runs six months past today. Only the points in `range` are kept.
function healthPoints(health, w, range) {
  const byDay = new Map(w.timeline.map((t) => [t.day, t]));
  const from = rangeFrom(range, w.today);
  const shown = health.points.filter((pt) => pt.day >= from || pt.net_paise == null);
  const long = shown.filter((pt) => pt.net_paise != null).length > 13;
  return shown.map((pt) => ({
    ...pt, ...(byDay.get(pt.day) || {}),
    paise: pt.net_paise, guide: pt.plan_paise, faint: pt.partial, label: pointLabel(pt.day, w.today, long),
  }));
}

const pointLabel = (day, today, long) => (day === today ? "Now" : `${monthShort(day.slice(0, 7))}${long ? `'${day.slice(2, 4)}` : ""}`);

// What the chart shows: everything, or one place ("p:<id>", Spend's side "p:spend") or type ("t:<key>").
let focus = (() => { try { return localStorage.getItem("budgy.wealthFocus") || "all"; } catch { return "all"; } })();

function focusLabel(key) {
  const { meta } = state;
  if (key === "all") return "Net worth";
  if (key === "p:spend") return "Spend's accounts";
  const place = key.startsWith("p:") && meta.places.find((p) => String(p.id) === key.slice(2));
  return key.startsWith("p:") ? place && placeTitle(place)
    : meta.asset_classes.find((c) => c.key === key.slice(2))?.label;
}

// Every place and type the timeline has held (matured or emptied ones too), biggest now first.
function focusGroups(w) {
  const now = w.timeline[w.timeline.length - 1].parts;
  const keys = [...new Set(w.timeline.flatMap((t) => Object.keys(t.parts)))].filter(focusLabel)
    .sort((a, b) => Math.abs(now[b] ?? 0) - Math.abs(now[a] ?? 0));
  return [["Places", keys.filter((k) => k.startsWith("p:"))], ["Types", keys.filter((k) => k.startsWith("t:"))]];
}

// One place or type over time, from the first month it held anything.
function focusPoints(w, range, key) {
  const from = rangeFrom(range, w.today);
  const shown = w.timeline.filter((t) => t.day >= from);
  const start = shown.findIndex((t) => t.parts[key]);
  const kept = start < 0 ? shown.slice(-1) : shown.slice(start);
  return kept.map((t) => ({ day: t.day, paise: t.parts[key] ?? 0, label: pointLabel(t.day, w.today, kept.length > 13) }));
}

// How far back the net worth chart looks. 0 months: since the financial year began.
const RANGES = [["6m", "6M", 6], ["fy", "FY", 0], ["1y", "1Y", 12], ["all", "All", null]];
let range = (() => { try { return localStorage.getItem("budgy.wealthRange") || "1y"; } catch { return "1y"; } })();

// The first day a range shows: a month-end, so it starts on a point of the timeline.
function rangeFrom(key, today) {
  const months = (RANGES.find(([k]) => k === key) || RANGES[3])[2];
  if (months == null) return "";
  const [y, m] = today.split("-").map(Number);
  if (months === 0) return `${m >= 4 ? y : y - 1}-03-31`;
  const d = new Date(y, m - months, 0);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

// Ranges that show something All does not, each once.
function ranges(w) {
  const first = w.timeline[0]?.day ?? w.today;
  const seen = new Set();
  return RANGES.filter(([key, , months]) => {
    const from = rangeFrom(key, w.today);
    if (months != null && (from <= first || seen.has(from))) return false;
    seen.add(from);
    return true;
  });
}

const percent = (rate) => `${Math.round(rate * 100)}%`;

function livingNote(l) {
  const everyday = l.estimated
    ? `everyday ${rupees(l.everyday_paise)} (the usual day's estimate${l.months ? `, above the ${plural(l.months, "month")} logged` : ""})`
    : `everyday ${rupees(l.everyday_paise)} (average of ${plural(l.months, "month")})`;
  return `A month of living ≈ ${rupees(l.paise)}: needs ${rupees(l.needs_paise)} + ${everyday}.`;
}

function healthCard(h, w) {
  const g = h.goal_saving, sp = h.spent;
  const tiles = [
    h.vs_plan_paise == null ? null
      : ["vs plan", `${short(Math.abs(h.vs_plan_paise))} ${h.vs_plan_paise >= 0 ? "ahead" : "behind"}`, h.vs_plan_paise >= 0 ? "up" : "down"],
    g.goals && g.needed_rate != null ? ["Goal saving", `${percent(g.put_in_rate)} of ${percent(g.needed_rate)}`,
      g.put_in_paise >= g.needed_paise ? "up" : "",
      `Goals need ${rupees(g.needed_paise)} this month; ${rupees(g.put_in_paise)} went in so far. ` +
      "A goal with a date needs what is left over the months left; one without, ₹3,000 or 5% of income, whichever is smaller. SIPs are not counted."] : null,
    sp.rate == null ? null : ["Spent of income", percent(sp.rate), sp.rate <= 1 ? "up" : "down",
      `${rupees(sp.spent_paise)} spent of ${rupees(sp.income_paise)} income, ${sp.months.map(monthShort).join(", ")}. ` +
      (sp.rate <= 1 ? `${rupees(sp.income_paise - sp.spent_paise)} was left over.` : `${rupees(sp.spent_paise - sp.income_paise)} more than came in.`) +
      " SIPs paid from Plan are saving, not spending."],
    h.emergency_months == null ? null : ["Emergency fund", h.emergency_paise ? `${h.emergency_months} months` : "Empty", "", livingNote(h.living)],
    h.owed_ratio == null ? null : ["Owed vs owned", percent(h.owed_ratio), "", `${rupees(w.owed_paise)} owed against ${rupees(w.assets_paise)} owned`],
  ].filter(Boolean);
  return card({},
    cardHead("Financial health"),
    stats(tiles),
    el("p", { class: "note", style: "margin-top:14px", text:
      (h.started ? `Plan: net worth on ${dateFull(h.started)} (the financial year's start, or once everything you hold had a value if later) + ${rupees(h.monthly_paise)}/month saved, growing ${h.growth_pct}%/year (rate in Prefs > Categories). ` : "") +
      (h.month_cost_paise ? livingNote(h.living) : "") }));
}

// ---------- loans and their EMIs ----------

// A loan's EMI is a fixed cost in Plan: it is paid here, on Home or in Plan alike, and paying
// it logs the entry and lowers what is owed. `commits` are this month's, from /api/plan.
function loansCard(w, commits, showOwner, span) {
  const loans = w.places.flatMap((p) => p.holdings).filter((h) => h.source === "holding" && h.liability)
    .sort((a, b) => b.value_paise - a.value_paise);
  const owed = loans.reduce((s, h) => s + h.value_paise, 0);
  const emis = loans.filter((h) => h.emi);
  const monthly = emis.reduce((s, h) => s + h.emi.amount_paise, 0);
  const interest = loans.reduce((s, h) => s + (h.interest_paise ?? 0), 0);
  // Shorter than a holding row: the button says whether this month's EMI is paid.
  const due = (c) => (c.paid || c.in_days == null ? null
    : el("span", { class: c.in_days <= 3 ? "down" : "", text:
      c.in_days < 0 ? ` · ${plural(-c.in_days, "day")} overdue` : c.in_days === 0 ? " · due today" : ` · due in ${plural(c.in_days, "day")}` }));
  const loanRow = (h) => {
    const c = h.emi && commits.find((x) => x.id === h.emi.id);
    const r = row({
      title: [h.name, h.stale && el("span", { class: "chip due", text: "update due" })],
      sub: [placeName(h), h.rate != null ? ` · ${h.rate}%` : "", h.emi && ` · EMI ${money(h.emi.amount_paise)}`,
        h.emi && (h.emi.months_left == null ? " · never clears at this EMI" : h.emi.months_left ? ` · clear by ${monthYear(h.emi.clear_by)}` : ""),
        showOwner && ` · ${h.person}`, c && due(c)],
      amount: `−${money(h.value_paise)}`,
      onclick: () => holdingSheet(h),
      label: `Update ${h.name}, ${money(h.value_paise)} owed`,
    });
    if (!c) return r;
    return el("div", { class: "todo" }, r,
      c.paid ? paidButton(c, thisMonth())
        : el("button", { type: "button", class: "btn small primary", onclick: () => payCommitment(c, thisMonth()) }, "Pay EMI"));
  };
  return card({ class: `${span} fill` },
    cardHead("Loans & EMIs",
      el("button", { type: "button", class: "btn small primary",
        onclick: () => holdingSheet(null, null, { asset_class: "loan" }) }, "Add a loan")),
    loans.length
      ? [el("p", { class: "figure", text: money(owed) }),
          monthly || interest ? el("p", { class: "note", text: [
            monthly && `${money(monthly)} a month in EMIs (fixed costs)`,
            interest && `${rupees(interest)} of it interest this month`].filter(Boolean).join(" · ") }) : null,
          el("div", { class: "rows", style: "margin-top:12px" }, loans.map(loanRow))]
      : el("p", { class: "empty", text: "No loans. Add one with its EMI: the EMI joins your fixed costs, and paying it lowers what is owed." }),
    el("p", { class: "note", style: "margin-top:12px", text:
      "Card dues and money borrowed from people are worked out from Spend and sit under Bank & cash." }));
}

// ---------- emergency fund ----------

// Money put in or taken out becomes a new value for that day, and an entry on the Spend account it came
// from or went to (none for money Spend does not track). Deleting that entry in Spend takes the move back.
function emergencySheet(funds) {
  const { meta } = state;
  const fundOf = (v) => (funds.length > 1 ? funds.find((x) => String(x.id) === v.fund) : funds[0]);
  // The fund owner's accounts; everyone's when they have none.
  const accounts = (f) => (ownedBy(meta.accounts, f.person_id).length ? ownedBy(meta.accounts, f.person_id) : meta.accounts);
  openSheet({
    title: "Emergency fund",
    submitLabel: "Save",
    values: { fund: String(funds[0].id), move: "in", day: meta.today, account_id: defaultAccount(funds[0].person_id) },
    fields: [
      funds.length > 1 && { name: "fund", label: "Which one", type: "select",
        options: funds.map((f) => ({ value: String(f.id), label: `${f.name} · ${placeName(f)} · ${money(f.value_paise)}` })) },
      { name: "move", label: "Money", type: "seg", half: true,
        options: [{ value: "in", label: "Put in" }, { value: "out", label: "Taken out" }] },
      { name: "amount", label: "Amount (₹)", type: "number", min: 0, half: true, autofocus: true },
      { name: "account_id", type: "select", half: true, label: (v) => (v.move === "out" ? "Into" : "From"),
        options: (v) => [...accounts(fundOf(v)).map((a) => ({ value: String(a.id), label: a.name })),
          { value: "", label: "Not tracked in Accounts" }],
        hint: (v) => (v.account_id ? "" : "Only the fund's value changes.") },
      { name: "day", label: "On", type: "date", half: true },
    ].filter(Boolean),
    onChange(name, v, set) {
      if (name === "fund") set("account_id", defaultAccount(fundOf(v).person_id));
    },
    async onSubmit(v) {
      const f = fundOf(v);
      const amount = Number(v.amount);
      if (!(amount > 0)) throw new Error("Enter how much.");
      const r = await api("POST", "/api/holdings/move", { holding_id: f.id, way: v.move, amount, day: v.day, account_id: v.account_id });
      await state.refresh();
      const account = meta.accounts.find((a) => String(a.id) === v.account_id)?.name;
      toast(`${f.name} is now ${money(r.value_paise)}${account ? `, logged on ${account}` : ""}`);
    },
  });
}

function emergencyCard(w, health, showOwner) {
  const funds = w.places.flatMap((p) => p.holdings).filter(isEmergency);
  const total = funds.reduce((s, h) => s + h.value_paise, 0);
  const months = state.meta.prefs.emergency_months;
  const target = months * health.month_cost_paise;
  const start = () => holdingSheet(null, null, { name: "Emergency fund", asset_class: EMERGENCY });
  return card({},
    cardHead("Emergency fund",
      funds.length ? el("button", { type: "button", class: "btn small", onclick: start }, "Add another place") : null,
      el("button", { type: "button", class: "btn small primary", onclick: funds.length ? () => emergencySheet(funds) : start },
        funds.length ? "Put in or take out" : "Start one")),
    funds.length
      ? [el("p", { class: "figure", text: money(total) }),
          target ? [meter(total, target),
            el("div", { class: "meter-legend" },
              el("span", { text: health.emergency_months == null ? "" : `Covers ${health.emergency_months} months` }),
              el("span", { text: total >= target ? `${months}-month target reached` : `${rupees(target - total)} to go of ${rupees(target)}` }))]
            : el("p", { class: "note", text: "Set up the plan to see how many months it covers." }),
          el("div", { class: "rows", style: "margin-top:12px" }, funds.map((h) => holdingRow(h, showOwner, placeName(h))))].flat()
      : el("p", { class: "empty", text: `Money kept aside for a bad month: a job gap, a hospital bill. ${target ? `${months} months of living is about ${rupees(target)}.` : ""}` }),
    el("p", { class: "note", style: "margin-top:12px", text: `Counted in net worth. Target: ${months} months of living (Prefs > Categories).` }));
}

// ---------- the two views ----------

function overview(w, health, plan, showOwner) {
  const assets = w.by_class.filter((c) => !c.liability);
  const hasAny = w.places.some((p) => p.holdings.length);
  const plot = el("div");
  const groups = byType(w);
  const cashGroup = groups.filter((g) => g.key === "cash");
  const typed = groups.filter((g) => g.key !== "cash");
  const choices = ranges(w);
  if (!choices.some(([key]) => key === range)) range = "all";
  const pills = choices.length > 1 ? el("div", { class: "seg small", role: "group", "aria-label": "How far back" },
    choices.map(([key, label]) => el("button", { type: "button", "aria-pressed": String(range === key), onclick: (e) => {
      range = key;
      try { localStorage.setItem("budgy.wealthRange", key); } catch { /* not kept */ }
      for (const b of pills.children) b.setAttribute("aria-pressed", String(b === e.currentTarget));
      draw();
    } }, label))) : null;
  const focusChoices = focusGroups(w);
  if (focus !== "all" && !focusChoices.some(([, keys]) => keys.includes(focus))) focus = "all";
  const title = el("p", { class: "label" });
  const head = el("div");
  const foot = el("div");
  const show = hasAny ? el("select", { class: "input select", "aria-label": "Show", style: "width:auto",
    onchange: (e) => {
      focus = e.target.value;
      try { localStorage.setItem("budgy.wealthFocus", focus); } catch { /* not kept */ }
      draw();
    } },
    el("option", { value: "all", text: "Everything", selected: focus === "all" }),
    focusChoices.map(([label, keys]) => keys.length ? el("optgroup", { label },
      keys.map((k) => el("option", { value: k, text: focusLabel(k), selected: focus === k }))) : null)) : null;
  const cards = [
    card({ class: "span-7 fill" },
      el("div", { style: "display:flex; align-items:center; justify-content:space-between; gap:12px" }, title, show),
      head,
      hasAny ? plot : el("p", { class: "empty", style: "margin-top:12px", text: "Add what you hold at each platform and bank, and your net worth builds up here." }),
      foot),
    card({ class: "span-5 fill fit-pie" },
      cardHead("What it is made of"),
      assets.length
        ? pie(assets.map((c) => ({ label: c.label, paise: c.paise, color: classColor(c.key) })), w.assets_paise, short(w.assets_paise))
        : el("p", { class: "empty", text: "Your split across stocks, funds, deposits and the rest shows up here." })),
    hasAny ? healthCard(health, w) : null,
    // Bank & cash (Spend's accounts) runs full width, its rows in two columns; the other types
    // are half width, the loans beside the last when that leaves a gap; the emergency fund last, full width.
    ...[...cashGroup, ...typed].map((g) => card({ class: g.key === "cash" ? "" : "span-6 fill" },
      typeHead(g),
      el("div", { class: g.key === "cash" ? "rows two-col" : "rows" },
        g.holdings.map((h) => holdingRow(h, showOwner, placeName(h), h.items.length ? itemsSheet : holdingSheet))))),
    loansCard(w, plan.commitments, showOwner, typed.length % 2 ? "span-6" : ""),
    emergencyCard(w, health, showOwner),
  ];
  // A fresh chart each time: line() keeps watching the box it drew in.
  const draw = () => {
    title.textContent = focusLabel(focus);
    if (focus === "all") {
      head.replaceChildren(el("p", { class: "figure", text: money(w.net_paise) }), ...(changeNote(w) ?? []).filter(Boolean));
      foot.replaceChildren(stats([
        ["Assets", money(w.assets_paise)],
        ["Owed", money(w.owed_paise)],
        ["Gain", `${signed(w.gain_paise)}${w.invested_paise ? ` (${pct(w.gain_paise, w.invested_paise)}%)` : ""}`,
          w.gain_paise > 0 ? "up" : w.gain_paise < 0 ? "down" : ""],
      ]));
    }
    if (!hasAny) return;
    const points = focus === "all" ? healthPoints(health, w, range) : focusPoints(w, range, focus);
    const chart = el("div", { class: "chart" });
    plot.replaceChildren(
      el("div", { style: "display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:8px 16px; margin-top:10px" },
        el("p", { class: "chart-key" },
          el("span", {}, el("i", { class: "tick-key", style: "background:var(--accent)" }), focusLabel(focus)),
          points.some((pt) => pt.faint) ? el("span", { title: `Before ${dateFull(health.complete_from)} some of what you hold had no value in Budgy yet, so these months count less than you had.` },
            el("i", { class: "faint" }), "Not all tracked yet") : null,
          focus === "all" && health.started ? el("span", {}, el("i", { class: "tick-key dotted" }), "Plan") : null),
        pills),
      chart);
    if (focus === "all") return drawChart(chart, points);
    // One place or type: what it holds now, the change since the last month-end and across the range.
    const now = points[points.length - 1], prev = points[points.length - 2], first = points[0];
    const moved = now.paise - first.paise;
    head.replaceChildren(el("p", { class: "figure", text: money(now.paise) }),
      prev ? el("p", { class: "note" }, el("span", { class: now.paise >= prev.paise ? "up" : "down", text: signed(now.paise - prev.paise) }),
        ` since ${dateShort(prev.day)}`) : "");
    foot.replaceChildren(stats([
      [first === now ? "Now" : `On ${dateFull(first.day)}`, money(first.paise)],
      ["Now", money(now.paise)],
      ["Change", `${signed(moved)}${first.paise > 0 ? ` (${pct(moved, first.paise)}%)` : ""}`, moved > 0 ? "up" : moved < 0 ? "down" : ""],
    ].slice(first === now ? 1 : 0)));
    line(chart, {
      points, height: 240,
      ariaLabel: `${focusLabel(focus)} at the end of each month, now ${money(now.paise)}.`,
      tip: (pt, before) => tipRows(dayFull(pt.day), money(pt.paise), before ? [["Change", signed(pt.paise - before.paise)]] : []),
    });
  };
  // Under a point's figures: what moved since the point before it, by type.
  const moved = (prev, pt) => {
    const rows = prev ? movers(prev, pt).slice(0, 6) : [];
    return rows.length ? [el("div", { class: "tt-head", text: `Since ${dateShort(prev.day)}` }),
      ...rows.map(([label, paise]) => el("div", { class: "tt-row" }, el("span", { text: label }),
        el("span", { class: paise >= 0 ? "up" : "down", text: signed(paise) })))] : [];
  };
  const drawChart = (chart, points) => line(chart, {
    points,
    height: 240,
    ariaLabel: `Net worth at the end of each month, now ${money(w.net_paise)}, against the plan.`,
    tip: (pt, prev) => (pt.net_paise == null
      ? tipRows(`${dayFull(pt.day)} · plan`, rupees(pt.plan_paise))
      : [...tipRows(dayFull(pt.day), money(pt.net_paise), [
          ["Assets", rupees(pt.assets_paise)], ["Owed", rupees(pt.owed_paise)],
          ...(pt.partial ? [["Not all tracked yet", ""]] : []),
          ...(prev ? [["Change", signed(pt.net_paise - prev.net_paise)]] : []),
          ...(pt.guide != null ? [["Plan", rupees(pt.plan_paise)], [pt.net_paise >= pt.plan_paise ? "Ahead" : "Behind", short(Math.abs(pt.net_paise - pt.plan_paise))]] : []),
        ]), ...moved(prev, pt)]),
  });
  return [cards, draw];
}

// Every stock or fund in a synced holding, as a table on the page.
function itemsTable(h) {
  const unit = itemWords(h)[1].replace(/^./, (c) => c.toUpperCase());
  const head = ["Name", unit, "Avg price", "Put in", "Worth now", "Gain"];
  // The name takes what is left (long ones end in "…", in full on hover); numbers fit their content.
  return el("div", { class: "table-scroll", style: "margin:6px 0 14px" },
    el("div", { class: "trend", role: "table",
      style: "grid-template-columns:minmax(150px, 1fr) repeat(5, auto); min-width:600px", "aria-label": `${h.name}, each holding` },
      el("div", { class: "trend-row head", role: "row" }, head.map((t, i) => el("span", { class: i ? "trend-num" : "", text: t }))),
      h.items.map((i) => {
        const gain = i.value_paise - i.invested_paise;
        return el("div", { class: "trend-row", role: "row" },
          el("span", { class: "trend-name", title: [i.name, i.detail, i.code].filter(Boolean).join(" · ") },
            el("b", { text: i.name }), i.detail ? el("span", { class: "muted", text: ` · ${i.detail}` }) : null),
          el("span", { class: "trend-num", text: count(i.quantity) }),
          el("span", { class: "trend-num", text: i.quantity ? money(Math.round(i.invested_paise / i.quantity)) : "–" }),
          el("span", { class: "trend-num", text: money(i.invested_paise) }),
          el("span", { class: "trend-num", text: money(i.value_paise) }),
          el("span", { class: `trend-num ${gain >= 0 ? "up" : "down"}`,
            text: `${signed(gain)}${i.invested_paise ? ` (${pct(gain, i.invested_paise)}%)` : ""}` }));
      })));
}

// Bonds are bought on platforms (Wint Wealth and the like), or wherever some already are. A
// platform holding bonds offers only "Add a bond": what is held there is its bonds.
const holdsBonds = (p) => p.holdings.some(hasBonds);
const bondButton = (p) => (p.kind === "platform" || holdsBonds(p)
  ? addButton("Add a bond", () => bondSheet(null, { place_id: p.id, person_id: p.person_id }))
  : null);
const addButtons = (p) => [holdsBonds(p) ? null : addButton(`Add to ${p.name}`, () => holdingSheet(null, p.id)), bondButton(p)];

function platforms(w, showOwner) {
  const held = w.places.filter((p) => p.holdings.length);
  const empty = w.places.filter((p) => !p.holdings.length);
  return [
    ...held.map((p) => {
      const tracked = p.holdings.filter((h) => h.gain_paise != null);
      const putIn = tracked.reduce((s, h) => s + h.invested_paise, 0);
      const gain = tracked.reduce((s, h) => s + h.gain_paise, 0);
      return card({ id: p.id == null ? null : `place-${p.id}` },
        syncHead(placeTitle(p), p.net_paise, p.id == null ? [] : p.holdings, p.person_id),
        stats([
          // What is actually held: each stock or fund a sync lists, each bond, else the holding itself.
          ["Holdings", String(p.holdings.reduce((s, h) => s + (h.bonds.length || h.items.length || 1), 0))],
          tracked.length ? ["Put in", money(putIn)] : null,
          tracked.length ? ["Gain", `${signed(gain)}${putIn ? ` (${pct(gain, putIn)}%)` : ""}`, gain > 0 ? "up" : gain < 0 ? "down" : ""] : null,
          ["Share of assets", `${pct(p.holdings.filter((h) => !h.liability).reduce((s, h) => s + h.value_paise, 0), w.assets_paise)}%`],
        ].filter(Boolean)),
        el("div", { class: "rows", style: "margin-top:12px" }, p.holdings.flatMap((h) =>
          [holdingRow(h, showOwner, h.class_label), h.items.length ? itemsTable(h) : null, hasBonds(h) ? bondsBlock(h) : null])),
        el("div", { class: "quick-chips", style: "margin-top:12px" }, p.id == null
          ? el("button", { type: "button", class: "btn small", onclick: showAccounts }, "Accounts in Plan")
          : addButtons(p)));
    }),
    empty.length ? el("div", { class: "page-head", style: "margin:10px 0 0" }, el("h1", { style: "font-size:20px", text: "Nothing held yet" })) : null,
    ...empty.map((p) => card({ class: "span-4" },
      el("div", { class: "group-head" }, el("h2", { text: placeTitle(p) })),
      el("div", { class: "quick-chips" }, addButtons(p)))),
  ];
}

const VIEWS = [["overview", "Overview"], ["platforms", "Platforms"]];

export async function render(host) {
  const [w, health, plan] = await Promise.all([
    api("GET", `/api/wealth${whoQuery()}`),
    api("GET", `/api/health${whoQuery()}`),
    api("GET", `/api/plan?m=${thisMonth()}${whoQuery("&")}`),
  ]);
  emis = w.emis;
  setKnownBonds(w.places.flatMap((p) => p.holdings).flatMap((h) => [...h.bonds, ...h.ended_bonds]));
  const showOwner = multiPerson();
  const tabs = el("div", { class: "seg", role: "group", "aria-label": "View" }, VIEWS.map(([key, label]) =>
    el("button", { type: "button", "aria-pressed": String(view === key), onclick: () => { view = key; state.refresh(); } }, label)));
  const [body, draw] = view === "platforms" ? [platforms(w, showOwner), null] : overview(w, health, plan, showOwner);

  host.replaceChildren(
    el("div", { class: "page-head" },
      el("h1", { text: "Wealth" }),
      el("button", { type: "button", class: "btn primary", onclick: () => holdingSheet() }, "Add a holding"),
      w.stale_count ? el("p", { class: "sub", text:
        `${plural(w.stale_count, "value is", "values are")} over ${w.stale_days} days old: open the ones marked "update due".` }) : null),
    el("div", { class: "toolbar" }, tabs),
    el("div", { class: "grid" }, body));
  draw?.();
  if (view === "platforms" && focusPlace != null) {
    document.getElementById(`place-${focusPlace}`)?.scrollIntoView({ behavior: "smooth", block: "start" });
    focusPlace = null;
  }
}
