// Bonds: the form (terms, the schedule they make, filling from files with Gemini), each bond's
// sheet (its whole schedule, marking a payout as landed, taking one back) and the block that
// sits under a bonds holding on Platforms. A bond's worth is its principal still out; it earns
// interest, never ups and downs.

import { $, el, api, state, money, dateShort, dateFull, defaultPerson, peopleOptions, multiPerson, plural, icon, base64 } from "./core.js";
import { openSheet, openInfo, toast, row, stats, wide } from "./ui.js";
import { dateBox } from "./calendar.js";
import { defaultAccount } from "./entry.js";

const FREQUENCIES = [["1", "Monthly"], ["3", "Quarterly"], ["6", "Half-yearly"], ["9", "Every 9 months"], ["12", "Yearly"]];
const FILES = ".xlsx,.csv,.txt,.pdf,.png,.jpg,.jpeg,.webp";
let found = [];   // bonds Gemini read from the last files, until each is added or the list is closed

const rupeesOf = (paise) => (paise == null ? "" : paise / 100);
const accountOptions = (person) => {
  const own = state.meta.accounts.filter((a) => !person || String(a.person_id) === String(person));
  return (own.length ? own : state.meta.accounts).map((a) => ({ value: String(a.id), label: a.name }));
};

// ---------- the form ----------

// A bond as the form's values.
function formOf(b) {
  const parts = b.parts.map(([day, percent]) => ({ day, percent }));
  return {
    name: b.name, isin: b.isin, place_id: String(b.place_id),
    person_id: String(b.person_id), units: b.units, face: rupeesOf(b.face_paise), invested: rupeesOf(b.invested_paise),
    bought: b.bought, coupon: b.coupon, months: String(b.months), tds: b.tds, yield: b.yield ?? "",
    first_payout: b.first_payout, period_start: b.period_start, account_id: String(b.account_id ?? ""),
    in_bank_from: b.in_bank_from, paid_from: String(b.paid_from ?? ""), note: b.note,
    principal: parts.length > 1 ? "parts" : "maturity", maturity: parts[parts.length - 1].day, parts: parts.length > 1 ? parts : [],
  };
}

// Principal coming back in parts: a day and a % of the face value on each row.
function partsEditor(start, changed) {
  const list = el("div", { class: "parts" });
  const rows = [];
  const add = (p = { day: "", percent: "" }) => {
    const day = dateBox(p.day, { onchange: changed, "aria-label": "Day principal comes back" });
    const pct = el("input", { class: "input", type: "number", min: 0, max: 100, step: "0.01", value: p.percent, placeholder: "%",
      inputmode: "decimal", "aria-label": "Percent of the face value", oninput: changed });
    const line = el("div", { class: "part-row" }, day.input, pct,
      el("button", { type: "button", class: "icon-btn small", "aria-label": "Remove this part", onclick: () => {
        rows.splice(rows.indexOf(entry), 1);
        line.remove();
        changed();
      } }, icon("close")));
    const entry = { get: () => ({ day: day.get(), percent: pct.value }) };
    rows.push(entry);
    list.append(line);
  };
  (start.length ? start : [{}, {}]).forEach(add);
  const node = el("div", { class: "field" }, el("span", { text: "Principal back on (% of face value each time)" }), list,
    el("button", { type: "button", class: "btn small", style: "justify-self:start", onclick: () => { add(); changed(); } }, icon("plus"), "Add a part"));
  return { node, get: () => rows.map((r) => r.get()), show: (on) => { node.hidden = !on; } };
}

// The schedule the form's terms make, worked out by the server as it will be saved.
function scheduleTable(payouts, { actions } = {}) {
  const cols = actions ? 6 : 5;
  return el("div", { class: "table-scroll" },
    el("div", { class: "trend", role: "table", style: `grid-template-columns:repeat(${cols}, auto); min-width:${actions ? 560 : 440}px` },
      el("div", { class: "trend-row head", role: "row" }, ["Due", "Interest", "TDS", "Principal", "Lands", actions ? "" : null]
        .filter((t) => t != null).map((t, i) => el("span", { class: i ? "trend-num" : "", text: t }))),
      payouts.map((r) => el("div", { class: `trend-row ${r.status === "waiting" ? "" : "muted"}`, role: "row" },
        el("span", { text: dateFull(r.due) }),
        el("span", { class: "trend-num", text: money(r.interest_paise) }),
        el("span", { class: "trend-num", text: r.tds_paise ? money(r.tds_paise) : "–" }),
        el("span", { class: "trend-num", text: r.principal_paise ? money(r.principal_paise) : "–" }),
        el("b", { class: "trend-num", text: money(r.lands_paise) }),
        actions ? el("span", { class: "trend-num" }, actions(r)) : null))));
}

// Platforms are each person's own: theirs first, then names only others use (saving makes it
// theirs too, under the same name).
function platformOptions(person) {
  const own = state.meta.places.filter((p) => String(p.person_id) === String(person));
  const names = new Set(own.map((p) => p.name.toLowerCase()));
  const others = state.meta.places.filter((p) => !names.has(p.name.toLowerCase()) && !names.add(p.name.toLowerCase()));
  return [...own, ...others].map((p) => ({ value: String(p.id), label: p.name }));
}

export function bondSheet(b, preset = {}, { warnings = [], after } = {}) {
  const { meta } = state;
  const person = String(preset.person_id ?? b?.person_id ?? defaultPerson());
  const own = meta.places.filter((p) => String(p.person_id) === person);
  const values = b ? formOf(b) : {
    months: "1", tds: 10, principal: "maturity", in_bank_from: meta.today, person_id: person, paid_from: "",
    place_id: String(preset.place_id ?? (own.find((p) => p.kind === "platform") ?? own[0] ?? meta.places.find((p) => p.kind === "platform"))?.id ?? ""),
    account_id: String(defaultAccount(person) ?? ""), ...preset,
    ...(preset.place_id ? { place_id: String(preset.place_id) } : {}), ...(preset.months ? { months: String(preset.months) } : {}),
  };
  const preview = el("div", { class: "bond-preview" });
  let timer = null;
  const refresh = () => {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      const v = read();
      try {
        const p = await api("POST", "/api/bonds/preview", v);
        const left = p.payouts.filter((r) => r.status === "waiting");
        preview.replaceChildren(
          el("p", { class: "label", text: "The schedule these terms make" }),
          el("p", { class: "note", text: [
            `${plural(p.payouts.length, "payout")}, matures ${dateFull(p.maturity)}`,
            left.length < p.payouts.length && `${p.payouts.length - left.length} already in the bank (shown faded)`,
            left.length && `${plural(left.length, "payout")} still to land, ${money(p.left_lands_paise)}`,
          ].filter(Boolean).join(" · ") }),
          el("p", { class: "note", text: "Check the next few against the platform's upcoming repayments." }),
          scheduleTable(p.payouts));
      } catch (err) {
        preview.replaceChildren(el("p", { class: "note", text: `The schedule shows once the terms are filled: ${err.message}` }));
      }
    }, 250);
  };
  const parts = partsEditor(values.parts ?? [], refresh);
  const read = () => {
    const v = sheet.values();
    return { ...v, person_id: v.person_id ?? person, parts: v.principal === "parts" ? parts.get() : [] };
  };

  const picker = el("input", { type: "file", multiple: true, accept: FILES, hidden: true, onchange: () => readFiles(picker.files) });
  const intro = el("div", { class: "quick" },
    !b && el("div", { class: "quick-chips" },
      el("button", { type: "button", class: "btn small primary", onclick: () => picker.click() }, "Fill from files"), picker,
      el("span", { class: "note", text: "Platform reports, a pricing sheet, the bond's documents or screenshots, read by Gemini." })),
    warnings.length ? el("div", { class: "note wait" }, warnings.map((w) => el("p", { text: w }))) : null);

  const sheet = openSheet({
    title: b ? `Edit ${b.name}` : "Add a bond",
    submitLabel: b ? "Save" : "Add bond",
    intro,
    values,
    fields: [
      { name: "name", label: "Issuer", maxlength: 60, placeholder: "As the platform names it, e.g. Progfin", autofocus: true },
      { name: "isin", label: "ISIN", maxlength: 12, half: true, placeholder: "Optional" },
      { name: "place_id", label: "Held on", type: "select", half: true, options: (v) => platformOptions(v.person_id ?? person) },
      multiPerson() || meta.people.length > 1 ? { name: "person_id", label: "Whose", type: "select", half: true, options: peopleOptions() } : null,
      { name: "units", label: "Units", type: "number", min: 1, step: 1, half: true },
      { name: "face", label: "Face value per unit (₹)", type: "number", min: 0, half: true, hint: "When you bought, e.g. 10,000" },
      { name: "invested", label: "Paid in all (₹)", type: "number", min: 0, half: true, hint: "As the platform shows it, charges included" },
      { name: "bought", label: "Bought on", type: "date", half: true },
      { name: "coupon", label: "Interest (% a year)", type: "number", min: 0, step: "0.01", half: true, hint: "The coupon, not the XIRR or yield" },
      { name: "yield", label: "Yield / XIRR (%)", type: "number", min: 0, step: "0.01", half: true, placeholder: "Optional", hint: "Shown only" },
      { name: "months", label: "Interest paid", type: "select", half: true, options: FREQUENCIES.map(([value, label]) => ({ value, label })) },
      { name: "tds", label: "TDS held back (%)", type: "number", min: 0, step: "0.01", half: true, hint: "Usually 10; 0 if none is cut" },
      { name: "first_payout", label: "First payout that is yours", type: "date", half: true,
        hint: "Bought after a record date: that payout went to the seller" },
      { name: "period_start", label: "Its interest counted from", type: "date", optional: true, half: true,
        hint: "Empty: one full period before it. A new bond's first: its issue date" },
      { name: "account_id", label: "Payouts land in", type: "select", half: true, options: (v) => accountOptions(v.person_id ?? person) },
      { name: "in_bank_from", label: "Track payouts from", type: "date", half: true,
        hint: "Ones due before this day are already in the bank: counted, never logged" },
      { name: "paid_from", label: "Paid from", type: "select", half: true,
        options: (v) => [{ value: "", label: "Not logged in Spend" }, ...accountOptions(v.person_id ?? person)],
        hint: "Pick the account if Spend should show the money leaving" },
      { name: "note", label: "Note", maxlength: 200, half: true, placeholder: "Optional" },
      { name: "principal", label: "Principal comes back", type: "seg",
        options: [{ value: "maturity", label: "All at maturity" }, { value: "parts", label: "In parts" }] },
      { name: "maturity", label: "Matures on", type: "date", half: true, show: (v) => v.principal !== "parts" },
    ].filter(Boolean),
    extra: el("div", {}, parts.node, preview),
    onChange(name, v, set) {
      if (name === "person_id") {   // the same platform, as theirs if they have it
        const was = meta.places.find((p) => String(p.id) === String(v.place_id))?.name;
        const theirs = meta.places.find((p) => String(p.person_id) === String(v.person_id) && p.name === was);
        if (theirs) set("place_id", String(theirs.id));
      }
      parts.show(v.principal === "parts");
      refresh();
    },
    async onSubmit(v) {
      const body = { ...v, person_id: v.person_id ?? person, parts: v.principal === "parts" ? parts.get() : [] };
      const saved = b ? await api("PUT", `/api/bonds/${b.id}`, body) : await api("POST", "/api/bonds", body);
      found = found.filter((f) => f !== preset.from);
      await state.refresh();
      toast(b ? `${saved.name} saved` : `${saved.name} added`);
      if (after) setTimeout(after, 0);
    },
    onDelete: b && (async () => {
      await api("DELETE", `/api/bonds/${b.id}`);
      await state.refresh();
      toast(`${b.name} deleted`);
    }),
    deleteLabel: "Delete bond",
  });
  parts.show(values.principal === "parts");
  wide();
  refresh();
}

// ---------- reading files ----------

async function readFiles(list) {
  if (!list?.length) return;
  toast(`Reading ${plural(list.length, "file")} with Gemini…`);
  try {
    const files = await Promise.all([...list].map(async (f) => ({ name: f.name, data: base64(await f.arrayBuffer()) })));
    const result = await api("POST", "/api/bonds/read", { files });
    if (!result.bonds.length) {
      toast(result.warnings[0] || "No bond with principal still out was found in those files.");
      return;
    }
    found = result.bonds.map((g) => ({ ...g, warnings: result.warnings.filter((w) => w.toLowerCase().includes(g.name.toLowerCase().split(" ")[0])) }));
    if (found.length === 1) fill(found[0]);
    else chooser();
  } catch (err) {
    toast(err.message);
  }
}

// Bonds already in Budgy, to mark the ones found that are not new.
let known = [];
export const setKnownBonds = (bonds) => { known = bonds; };
const isKnown = (g) => known.some((b) => (g.isin && b.isin === g.isin) || b.name.toLowerCase() === g.name.toLowerCase());

function fill(g) {
  const warnings = [...g.warnings, g.coupon_worked_out ? `${g.name}: the interest rate was worked out from payouts, not read; check it.` : null,
    isKnown(g) ? `${g.name} looks like a bond already in Budgy.` : null].filter(Boolean);
  const preset = Object.fromEntries(Object.entries(g).filter(([k, v]) => v !== "" && v != null && !["warnings", "coupon_worked_out", "notes"].includes(k)));
  if (g.notes) preset.note = g.notes;
  bondSheet(null, { ...preset, from: g }, { warnings, after: found.length ? chooser : null });
}

function chooser() {
  if (!found.length) return;
  openInfo(`${plural(found.length, "bond")} found`,
    el("p", { class: "note", text: "Open each to check its terms and add it. Ones marked are already in Budgy." }),
    el("div", { class: "rows", style: "margin-top:8px" }, found.map((g) => row({
      title: [g.name, isKnown(g) && el("span", { class: "chip", text: "already added" })],
      sub: [g.units && `${g.units} units`, g.bought && ` · bought ${dateFull(g.bought)}`, g.coupon !== "" && ` · ${g.coupon}%`,
        g.maturity && ` · matures ${dateFull(g.maturity)}`],
      amount: g.invested !== "" ? money(Math.round(g.invested * 100)) : "",
      onclick: () => fill(g),
      label: `Add ${g.name}`,
    }))));
  wide();
}

// ---------- a bond and its payouts ----------

function payoutSheet(b, r) {
  const { meta } = state;
  const early = r.due > meta.today;
  openSheet({
    title: `${b.name} · ${dateFull(r.due)}`,
    submitLabel: "Log it",
    intro: el("p", { class: "note", style: "margin-bottom:14px", text:
      `Interest after TDS is logged as income${r.principal_paise ? `, and the ${money(r.principal_paise)} of principal as money back from investments (not income)` : ""}. ` +
      "Change the amounts if the bank shows something else." }),
    values: { day: early ? meta.today : r.due, account_id: String(b.account_id ?? defaultAccount(String(b.person_id)) ?? ""),
      interest: r.interest_paise / 100, tds: r.tds_paise / 100 },
    fields: [
      { name: "day", label: "Landed on", type: "date", half: true },
      { name: "account_id", label: "In", type: "select", half: true, options: accountOptions(b.person_id) },
      { name: "interest", label: "Interest before TDS (₹)", type: "number", min: 0, half: true },
      { name: "tds", label: "TDS (₹)", type: "number", min: 0, half: true,
        hint: (v) => `Lands ${money(Math.round((Number(v.interest) - Number(v.tds)) * 100) + r.principal_paise)}` },
    ],
    async onSubmit(v) {
      await api("POST", `/api/bonds/${b.id}/payouts`, { due: r.due, ...v });
      await state.refresh();
      toast(`${b.name}: ${money(Math.round((v.interest - v.tds) * 100) + r.principal_paise)} logged`);
    },
  });
  wide();
}

// Taking a payout back needs a second press, like deleting.
function undoButton(r, b) {
  let armed = false;
  const btn = el("button", { type: "button", class: "btn small", onclick: async () => {
    if (!armed) {
      armed = true;
      btn.textContent = "Take it back?";
      return;
    }
    try {
      await api("DELETE", `/api/bond-payouts/${r.payout_id}`);
      await state.refresh();
      toast(`${b.name}: payout of ${dateShort(r.due)} taken back`);
      $("sheet").close();
    } catch (err) {
      toast(err.message);
    }
  } }, "Undo");
  return btn;
}

const terms = (b) => [`${b.units} ${b.units === 1 ? "unit" : "units"}`, `${b.coupon}% ${b.frequency.toLowerCase()}`,
  b.yield != null && `${b.yield}% yield`, `matures ${dateFull(b.maturity)}`, b.isin].filter(Boolean).join(" · ");

// What you paid for the principal still out, its face value in brackets when that differs.
const locked = (paid, face) => (paid === face ? money(paid) : `${money(paid)} (${money(face)})`);
const interestTip = (x) => `In your bank, after TDS; ${money(x.interest_paise)} before TDS, of which ${money(x.tds_paise)} was held as TDS (claim it in your return)`;

export function bondInfo(b) {
  openInfo(b.name,
    el("p", { class: "note", text: terms(b) }),
    stats([
      ["Put in", money(b.invested_paise), "", `Bought ${dateFull(b.bought)}`],
      ["Locked in", locked(b.locked_paise, b.out_paise), "",
        `What you paid for the principal still out; in brackets its face value, what the issuer pays back. ${b.back_paise ? `${money(b.back_paise)} has come back` : "None has come back yet"}`],
      ["Interest got", money(b.interest_paise - b.tds_paise), "", interestTip(b)],
      ["Earned", money(b.earned_paise), b.earned_paise >= 0 ? "up" : "down",
        "Interest before TDS, plus the face value coming back, against what you paid. Interest built up since the last payout counts once it lands."],
    ]),
    el("div", { style: "margin-top:14px" }, scheduleTable(b.payouts, { actions: (r) =>
      r.status === "before" ? el("span", { class: "muted", text: "in bank" })
        : r.status === "got" ? el("span", {}, el("span", { class: "muted", text: `landed ${dateShort(r.day)} ` }), undoButton(r, b))
          : el("button", { type: "button", class: `btn small ${r.late ? "primary" : ""}`, onclick: () => payoutSheet(b, r) }, "Landed") })),
    b.note ? el("p", { class: "note", style: "margin-top:10px", text: b.note }) : null,
    el("div", { class: "sheet-extra" },
      el("button", { type: "button", class: "btn small", onclick: () => bondSheet(b) }, "Edit the bond")));
  wide();
}

// ---------- on Platforms ----------

// Under a bonds holding: what its bonds add up to, each bond, and the payouts coming up.
export function bondsBlock(h) {
  const list = h.bonds;
  // A sold bond can still owe a payout (sold after its record date): it comes up with the rest.
  const coming = [...list, ...(h.ended_bonds ?? [])].flatMap((b) => b.payouts.filter((r) => r.status === "waiting").map((r) => ({ ...r, b })))
    .sort((x, y) => (x.due < y.due ? -1 : x.due > y.due ? 1 : 0));
  const soon = coming.filter((r, i) => r.late || i < 5);
  // Every bond ever held here, matured and sold ones too (bonds.by_holding's totals).
  const t = h.bond_totals;
  return el("div", { class: "bonds" },
    stats([
      ["Total put in", money(t.invested_paise), "", "What you paid for every bond bought here, matured and sold ones too"],
      ["Locked in bonds", locked(t.locked_paise, t.out_paise), "",
        "What you paid for the principal still out in the bonds you hold now; in brackets its face value, what the issuers pay back"],
      ["Interest realised", money(t.interest_paise - t.tds_paise), "", interestTip(t)],
      ["Back in your bank", money(t.banked_paise), "",
        "Interest after TDS, principal repaid and what sales fetched: everything that reached your bank"],
    ]),
    el("div", { class: "table-scroll", style: "margin:12px 0 6px" },
      el("div", { class: "trend", role: "table", style: "grid-template-columns:minmax(150px, 1fr) repeat(6, auto); min-width:720px", "aria-label": `${h.name}, each bond` },
        el("div", { class: "trend-row head", role: "row" }, ["Bond", "Interest", "Put in", "Locked in", "Interest got", "Next payout", "Matures"]
          .map((t, i) => el("span", { class: i ? "trend-num" : "", text: t }))),
        // Held bonds first, then the ones sold or matured: a sold one still owed a payout in full colour,
        // dimmed once nothing more is coming.
        [...list, ...(h.ended_bonds ?? [])].map((b) => el("button", { type: "button", class: `trend-row drill${b.matured ? " ended" : ""}`, role: "row",
          onclick: () => bondInfo(b), "aria-label": `${b.name}, its schedule` },
          el("span", { class: "trend-name", title: [b.name, b.isin, `${b.units} units`].filter(Boolean).join(" · ") }, el("b", { text: b.name }),
            b.sold_on ? el("span", { class: "chip", text: "sold" }) : b.matured ? el("span", { class: "chip", text: "matured" }) : null),
          el("span", { class: "trend-num", text: `${b.coupon}% · ${b.frequency.toLowerCase()}` }),
          el("span", { class: "trend-num", text: money(b.invested_paise) }),
          el("span", { class: "trend-num", text: locked(b.locked_paise, b.out_paise),
            title: b.out_paise ? `${money(b.locked_paise)} of what you paid is still in it; ${money(b.out_paise)} face value comes back` : null }),
          el("span", { class: "trend-num", text: money(b.interest_paise - b.tds_paise), title: interestTip(b) }),
          el("span", { class: "trend-num", text: b.next ? `${dateShort(b.next.due)} · ${money(b.next.lands_paise)}` : "–" }),
          b.sold_on ? el("span", { class: "trend-num", text: `${dateFull(b.sold_on)} (sold)`, title: `Sold for ${money(b.sold_paise)}` })
            : el("span", { class: "trend-num", text: dateFull(b.maturity) }))))),
    soon.length ? [
      el("p", { class: "label", style: "margin-top:14px", text: "Coming up" }),
      el("div", { class: "rows" }, soon.map((r) => el("div", { class: "todo" },
        row({
          title: [r.b.name, r.late && el("span", { class: "chip due", text: "due" })],
          sub: `${dateFull(r.due)} · interest ${money(r.interest_paise - r.tds_paise)}${r.principal_paise ? ` + principal ${money(r.principal_paise)}` : ""}`,
          amount: money(r.lands_paise),
          onclick: () => bondInfo(r.b),
          label: `${r.b.name}, payout of ${dateFull(r.due)}`,
        }),
        el("button", { type: "button", class: `btn small ${r.late ? "primary" : ""}`, onclick: () => payoutSheet(r.b, r) }, "Landed"))))] : null);
}
