// Plan: the fixed monthly income, what is committed out of it, and what is free.

import { el, api, state, money, rupees, short, pct, longMonth, monthOnly, monthShort, ordinal, plural, thisMonth, whoQuery, mine,
  defaultPerson, peopleOptions, multiPerson, dateShort } from "./core.js";
import { defaultAccount } from "./entry.js";
import { card, cardHead, addButton, row, openSheet, toast, tipRows } from "./ui.js";
import { columns, splitBar, meter } from "./charts.js";
import { usualCard } from "./usual.js";

const COLORS = { needs: "var(--s1)", wants: "var(--s5)", invest: "var(--s3)", goals: "var(--s4)", spent: "var(--s2)",
  fixedOver: "var(--s7)", lent: "var(--s6)", free: "var(--s-owed)" };

// Lent this month less what came back. Below zero, money lent earlier came back and is free again.
const lentOut = (p) => p.lent_paise - p.repaid_paise;

// ---------- pieces shared with Home ----------

export function freeCard(p, attrs = {}) {
  if (!p.baseline_paise) {
    return card(attrs,
      el("p", { class: "label", text: "Free to spend" }),
      el("p", { class: "note", style: "margin:10px 0 16px", text: "Set a monthly income and Budgy will work out what is free to spend after rent, EMIs and investments." }),
      el("a", { class: "btn primary", href: "#plan" }, "Set up the plan"));
  }
  const over = p.left_paise < 0;
  const lines = [];
  if (over) lines.push(`Over by ${rupees(-p.left_paise)} this month.`);
  else if (p.is_current) lines.push(`${rupees(p.per_day_paise)} a day for the ${plural(p.days_left, "day")} left.`);
  const lent = lentOut(p);
  if (lent > 0) lines.push(`${rupees(lent)} lent this month is not back yet.`);
  else if (lent < 0) lines.push(`${rupees(-lent)} paid back to you is free again.`);
  if (p.fixed_over_paise > 0) lines.push(`Fixed costs came to ${rupees(p.fixed_over_paise)} more than planned.`);
  else if (p.fixed_over_paise < 0) lines.push(`Fixed costs came to ${rupees(-p.fixed_over_paise)} less than planned.`);
  if (p.estimated && p.is_current) lines.push("Counting the usual income until this month's is entered in Plan.");
  if (p.next_payday) {
    lines.push(p.next_payday.in_days === 0 ? "Payday is today."
      : `Next payday in ${plural(p.next_payday.in_days, "day")} (${dateShort(p.next_payday.day)}).`);
  }
  return card(attrs,
    el("p", { class: "label", text: `Free to spend · ${longMonth(p.month)}` }),
    el("p", { class: `figure ${over ? "down" : ""}` }, rupees(Math.abs(p.left_paise)), el("small", { text: over ? " over" : " left" })),
    meter(p.free_paise - p.left_paise, p.free_paise, p.is_current ? p.days_elapsed / p.days_in_month : null),
    el("div", { class: "meter-legend" },
      el("span", { text: [`${rupees(p.spent_paise)} spent`, lent > 0 && `${rupees(lent)} lent`,
        p.fixed_over_paise > 0 && `${rupees(p.fixed_over_paise)} extra fixed`].filter(Boolean).join(" · ") }),
      el("span", { text: `of ${rupees(p.free_paise)} free` })),
    el("p", { class: "note", style: "margin-top:12px", text: lines.join(" ") }));
}

export function incomeSplit(p) {
  const parts = [
    { label: "Needs", paise: p.needs_paise, color: COLORS.needs },
    ...(p.wants_paise ? [{ label: "Wants", paise: p.wants_paise, color: COLORS.wants }] : []),
    { label: "Investments", paise: p.invest_paise, color: COLORS.invest },
    ...(p.goals_paise ? [{ label: "Goals", paise: p.goals_paise, color: COLORS.goals }] : []),
    ...(p.fixed_over_paise > 0 ? [{ label: "Fixed costs over plan", paise: p.fixed_over_paise, color: COLORS.fixedOver }] : []),
    { label: "Everyday spending", paise: p.spent_paise, color: COLORS.spent },
    ...(lentOut(p) > 0 ? [{ label: "Lent, not back yet", paise: lentOut(p), color: COLORS.lent }] : []),
    { label: "Still free", paise: Math.max(0, p.left_paise), color: COLORS.free },
  ];
  return splitBar(parts, Math.max(p.income_paise, parts.reduce((s, x) => s + x.paise, 0)));
}

// ---------- sheets ----------

function incomeSheet(line) {
  openSheet({
    title: line ? `Edit ${line.label}` : "Add an income",
    values: line
      ? { person_id: line.person_id, label: line.label, amount: line.monthly_paise / 100, payday: line.payday, effective_from: line.effective_from,
          account_id: String(line.account_id ?? "") }
      : { person_id: defaultPerson(), label: "Salary", payday: 1, effective_from: thisMonth(), account_id: defaultAccount(defaultPerson()) ?? "" },
    fields: [
      { name: "label", label: "What is it", placeholder: "Salary", maxlength: 40, half: true },
      { name: "person_id", label: "Whose", type: "select", options: peopleOptions(), half: true },
      { name: "amount", label: "Usual take-home a month (₹)", type: "number", min: 0, half: true, autofocus: true,
        hint: "What usually lands after tax and PF. Plans and predictions use it; each month's real figure is entered in Plan" },
      { name: "payday", label: "Day it is credited", type: "number", min: 1, max: 31, step: 1, half: true },
      { name: "account_id", label: "Credited to", type: "select",
        options: (v) => [...state.meta.accounts.filter((a) => String(a.person_id) === String(v.person_id))
          .map((a) => ({ value: String(a.id), label: a.name })), { value: "", label: "Not tracked in Accounts" }],
        hint: (v) => (v.account_id ? "Entering the month's figure logs it there as income" : "Entering the month's figure logs nothing") },
      { name: "effective_from", label: "From which month", type: "month",
        hint: line ? "Got a raise? Pick the month it starts. Earlier months keep the old figure." : null },
    ],
    async onSubmit(v) {
      // A different starting month is a new figure (a raise), not a correction.
      const correction = line && v.effective_from === line.effective_from;
      const saved = correction ? await api("PUT", `/api/incomes/${line.id}`, v) : await api("POST", "/api/incomes", v);
      await state.refresh();
      toast(saved?.landed ? `Income saved; ${plural(saved.landed, "figure")} typed before now ${saved.landed === 1 ? "lands" : "land"} in the account as an entry` : "Income saved");
    },
    onDelete: line && (async () => {
      await api("DELETE", `/api/incomes/${line.id}`);
      await state.refresh();
      toast("Income removed");
    }),
    deleteLabel: "Remove this figure",
  });
}

// An income line: this month's real figure, typed straight into the big box (Enter or leaving it
// saves, emptying it goes back to the usual), with the usual figure under it.
const plainRupees = (paise) => rupees(paise).replace(/[^\d,]/g, "");

function incomeLine(i, p, showOwner) {
  const entered = i.actual_paise != null;
  const landed = !p.is_current || p.days_elapsed >= Math.min(i.payday, p.days_in_month);
  const was = entered ? String(i.actual_paise / 100) : "";
  const typed = () => box.value.replace(/[,₹\s]/g, "");
  // Typing shows the button; nothing is saved until it is pressed (or Enter).
  const box = el("input", { class: "input figure-input", inputmode: "decimal", autocomplete: "off",
    placeholder: plainRupees(i.monthly_paise), value: entered ? plainRupees(i.actual_paise) : null,
    "aria-label": `${i.label} credited in ${monthOnly(p.month)}`,
    onfocus: () => box.select(),
    oninput: () => show(),
    onkeydown: (e) => {
      if (e.key === "Enter" && !save.hidden) save.click();
      if (e.key === "Escape") { box.value = entered ? plainRupees(i.actual_paise) : ""; show(); box.blur(); }
    } });
  const save = el("button", { type: "button", class: "btn small primary", hidden: true, onclick: () => commit() });
  const nudge = el("small", { class: "due", hidden: true, text: "No salary account yet" });
  function show() {
    const amount = typed(), changed = amount !== was;
    save.hidden = !changed;
    nudge.hidden = !changed || amount === "" || Boolean(i.account);
    save.textContent = amount === "" ? "Back to the usual" : i.account ? `Save in ${i.account}` : "Choose where it lands";
  }
  async function put(amount) {
    const r = await api("PUT", `/api/incomes/${i.id}/actual`, { month: p.month, amount });
    await state.refresh();
    toast(amount === "" ? `${i.label} back to the usual figure` : actualSaid(i.label, p.month, r));
  }
  function commit() {
    const amount = typed();
    if (amount !== "" && !i.account) return landSheet(i, () => put(amount));
    put(amount).catch((err) => {
      box.value = entered ? plainRupees(i.actual_paise) : "";
      show();
      toast(err.message);
    });
  }
  const gap = entered ? i.actual_paise - i.monthly_paise : 0;
  const under = !entered ? (landed ? `not entered yet · using the usual ${rupees(i.monthly_paise)}` : `usual ${rupees(i.monthly_paise)}, used until it is in`)
    : gap ? `${rupees(Math.abs(gap))} ${gap > 0 ? "over" : "under"} the usual ${rupees(i.monthly_paise)}` : `the usual ${rupees(i.monthly_paise)}`;
  return el("div", { class: "todo income-line" },
    row({
      title: [i.label, !entered && landed && p.is_current && el("span", { class: "chip due", text: "enter it" })],
      sub: [showOwner && `${i.person} · `, `credited on the ${ordinal(i.payday)}`, i.account ? ` into ${i.account}` : " · not tracked in Accounts"],
      onclick: () => incomeSheet(i), label: `Edit ${i.label}`,
    }),
    el("label", { class: "income-box" },
      el("span", { class: "figure-wrap" }, el("span", { class: "figure-unit", text: "₹" }), box),
      el("small", { class: !entered && landed ? "due" : null, text: under }),
      nudge, save));
}

// A line with no account, asked where a figure landed: picking one marks it as the line's account
// (this month and later ones log there); "Plan only" saves the figure without an entry.
function landSheet(i, then) {
  const theirs = state.meta.accounts.filter((a) => a.person_id === i.person_id);
  openSheet({
    title: `Where did ${i.label} land?`,
    submitLabel: "Save",
    intro: el("p", { class: "note", style: "margin-bottom:16px", text: `${i.label} has no account yet, so a figure saved now counts in Plan only. Pick the account it is credited to and it is logged there as income, and Spend and Wealth count it too.` }),
    values: { account_id: defaultAccount(i.person_id) || String(theirs[0]?.id ?? "") },
    fields: [{ name: "account_id", label: "Credited to", type: "select",
      options: [...theirs.map((a) => ({ value: String(a.id), label: a.name })), { value: "", label: "Nowhere: Plan only" }],
      hint: (v) => (v.account_id ? `Marks it as the ${i.label.toLowerCase()} account; change it from Accounts any time` : "Spend and Wealth will not see it") }],
    async onSubmit(v) {
      if (v.account_id) await api("PUT", `/api/incomes/${i.id}/account`, { account_id: v.account_id });
      await then();
    },
  });
}

// The person's salary line: one called Salary, else their largest income.
const salaryLine = (incomes, personId) => incomes.filter((i) => i.person_id === personId)
  .sort((a, b) => (b.label.toLowerCase() === "salary") - (a.label.toLowerCase() === "salary"))[0];


// A figure saved: with no account on the line it counts in Plan only, and that is easy to miss.
export const actualSaid = (label, month, r) => (r.amount_paise && !r.transaction_id
  ? `${label} for ${monthOnly(month)} saved in Plan only: it has no account, so Spend and Wealth do not see it. Click ${label} to pick where it lands.`
  : `${label} for ${monthOnly(month)} saved${r.transaction_id ? ", with its entry in Spend" : ""}`);

// How often it goes out, in words: "on the 5th", "every 28 days".
export const scheduleText = (c) => (c.every_days ? `every ${c.every_days} days` : c.day_of_month ? `on the ${ordinal(c.day_of_month)}` : "");

function commitmentSheet(c, kind = "need") {
  const byDays = (v) => v.repeat === "days";
  openSheet({
    title: c ? `Edit ${c.name}` : "Add a commitment",
    values: c
      ? { kind: c.kind, name: c.name, amount: c.amount_paise / 100, day_of_month: c.day_of_month ?? "", person_id: c.person_id,
          repeat: c.every_days ? "days" : "month", every_days: c.every_days ?? "", due_from: c.every_days ? c.next_day : state.meta.today,
          remind: c.remind ? "1" : "0", account_id: String(c.account_id ?? "") }
      : { kind, person_id: defaultPerson(), repeat: "month", due_from: state.meta.today, remind: "1", account_id: "" },
    fields: [
      { name: "kind", label: "Kind", type: "seg", options: [{ value: "need", label: "Need" }, { value: "want", label: "Want" }, { value: "invest", label: "Investment" }],
        hint: "A want is good to have but could go: Netflix, YouTube Premium" },
      { name: "name", label: "Name", placeholder: "Rent, Netflix, Jio recharge", maxlength: 40, autofocus: true },
      { name: "repeat", label: "Goes out", type: "seg", options: [{ value: "month", label: "On a day of the month" }, { value: "days", label: "Every few days" }],
        hint: (v) => (byDays(v) ? "For plans that run a set number of days, like a 28-day recharge: the date moves every month" : null) },
      { name: "amount", label: (v) => (byDays(v) ? "Each time (₹)" : "Each month (₹)"), type: "number", min: 0, half: true },
      { name: "day_of_month", label: "Day it goes out", type: "number", min: 1, max: 31, step: 1, half: true, placeholder: "Optional",
        show: (v) => !byDays(v) },
      { name: "every_days", label: "Every how many days", type: "number", min: 7, max: 366, step: 1, half: true, placeholder: "28",
        show: byDays },
      { name: "due_from", label: "Next due on", type: "date", half: true, show: byDays,
        hint: "Paying it moves this on: from its due date, or from the day you paid if that was later" },
      { name: "person_id", label: "Whose", type: "select", options: peopleOptions(), half: true },
      { name: "account_id", label: "Usually paid from", type: "select", half: true,
        options: (v) => [{ value: "", label: "Ask when paying" },
          ...state.meta.accounts.filter((a) => String(a.person_id) === String(v.person_id)).map((a) => ({ value: String(a.id), label: a.name }))],
        hint: (v) => (v.kind === "invest" ? "Paying it logs money put into investments from here, not spending" : "Pay offers this account first") },
      { name: "remind", label: "Remind me", type: "seg", half: true, options: [{ value: "1", label: "Yes" }, { value: "0", label: "No" }],
        hint: (v) => (v.remind !== "1" ? null : byDays(v) || v.day_of_month ? "Shows in Reminders a few days before it is due (set in Prefs) until it is paid"
          : "Give it a day to be reminded on") },
    ],
    async onSubmit(v) {
      if (c) await api("PUT", `/api/commitments/${c.id}`, v);
      else await api("POST", "/api/commitments", v);
      await state.refresh();
      toast("Commitment saved");
    },
    onDelete: c && (async () => {
      await api("DELETE", `/api/commitments/${c.id}`);
      await state.refresh();
      toast("Commitment removed");
    }),
  });
}

// ---------- accounts ----------

const ACCOUNT_KINDS = [["bank", "Bank"], ["cash", "Cash"], ["wallet", "Wallet"], ["card", "Card"]];
const kindLabel = (kind) => ACCOUNT_KINDS.find(([k]) => k === kind)?.[1] ?? kind;
const kindOptions = ACCOUNT_KINDS.map(([value, label]) => ({ value, label }));

const REASONS = [
  ["opening", "Just correct the balance (first time, or a typo)"],
  ["missing", "Missing cash"],
  ["untracked", "Spending I did not log"],
  ["rounding", "Rounding"],
];

function newAccountSheet() {
  openSheet({
    title: "Add an account",
    submitLabel: "Add",
    values: { kind: "bank", person_id: defaultPerson() },
    fields: [
      { name: "name", label: "Name", placeholder: "SBI savings, Cash, UPI Lite, R-Wallet", maxlength: 40, autofocus: true,
        hint: "GPay and other UPI apps pay from your bank, so add the bank, not the app" },
      { name: "kind", label: "Kind", type: "select", half: true, options: kindOptions },
      { name: "person_id", label: "Whose", type: "select", half: true, options: peopleOptions() },
      { name: "actual", label: "In it now (₹)", type: "number", min: 0, placeholder: "Optional",
        hint: "Its balance today. Entries from now on move it." },
    ],
    async onSubmit(v) {
      const a = await api("POST", "/api/accounts", v);
      if (v.actual) await api("POST", `/api/accounts/${a.id}/balance`, { actual: v.actual, reason: "opening" });
      await state.refresh();
      toast(`${a.name} added`);
    },
  });
}

// `line`: the owner's salary line (salaryLine), if they have one; the sheet's toggle makes this
// account the one it lands in, or takes that back.
function accountSheet(a, line) {
  const body = (v, archived) => ({ name: v.name, kind: v.kind, person_id: v.person_id, archived });
  const differs = (v) => v.actual !== "" && Math.round(Number(v.actual) * 100) !== a.balance_paise;
  const was = line?.account_id === a.id ? "1" : "0";
  openSheet({
    title: `Edit ${a.name}`,
    values: { name: a.name, kind: a.kind, person_id: a.person_id, reason: "opening", salary: was },
    fields: [
      { name: "name", label: "Name", maxlength: 40 },
      { name: "kind", label: "Kind", type: "select", half: true, options: kindOptions },
      { name: "person_id", label: "Whose", type: "select", half: true, options: peopleOptions() },
      line && { name: "salary", label: `${line.label} account`, type: "seg", show: (v) => String(v.person_id) === String(a.person_id),
        options: [{ value: "1", label: "Yes" }, { value: "0", label: "No" }],
        hint: (v) => (v.salary === "1"
          ? `${line.label} lands here: entering the month's figure in Income logs it here${line.account && line.account_id !== a.id ? `, not in ${line.account}` : ""}`
          : `Not where ${line.label.toLowerCase()} lands${line.account_id === a.id ? "; it will be in Plan only until another account is marked" : ""}`) },
      // Entries add up to a balance; say what is really there and the gap is accounted for.
      { name: "actual", label: "What is really in it now (₹)", type: "number", min: 0, placeholder: String(a.balance_paise / 100),
        hint: (v) => (differs(v)
          ? `Budgy has ${money(a.balance_paise)}, so this is ${money(Math.abs(Math.round(v.actual * 100) - a.balance_paise))} ${Number(v.actual) * 100 < a.balance_paise ? "less" : "more"}.`
          : `Budgy has ${money(a.balance_paise)} from your entries. Leave empty if that is right.`) },
      { name: "reason", label: "What is the difference", type: "select", show: differs,
        options: REASONS.map(([value, label]) => ({ value, label })),
        hint: "Anything but the first choice is recorded as an entry dated today: spending if money is missing, income if there is more" },
    ].filter(Boolean),
    async onSubmit(v) {
      await api("PUT", `/api/accounts/${a.id}`, body(v, false));
      let landed = 0;
      if (line && v.salary !== was && String(v.person_id) === String(a.person_id)) {
        landed = (await api("PUT", `/api/incomes/${line.id}/account`, { account_id: v.salary === "1" ? a.id : "" })).landed;
      }
      if (differs(v)) await api("POST", `/api/accounts/${a.id}/balance`, { actual: v.actual, reason: v.reason });
      await state.refresh();
      toast(landed ? `Account saved; ${plural(landed, "figure")} of ${line.label} typed before ${landed === 1 ? "is" : "are"} logged here` : "Account saved");
    },
    // Entries logged against it stay; it just stops being offered for new ones.
    async onDelete() {
      await api("PUT", `/api/accounts/${a.id}`, body({ name: a.name, kind: a.kind, person_id: a.person_id }, true));
      await state.refresh();
      toast(`${a.name} hidden`);
    },
    deleteLabel: "Stop using this account",
    extra: el("p", { class: "note", style: "margin-top:14px" }, "Hiding keeps its entries and can be undone. Made by mistake? ",
      el("button", { type: "button", class: "link", onclick: () => deleteAccountSheet(a) }, "Delete it for good"), "."),
  });
}

// Deleting for good: its entries move to another account, or go with it.
function deleteAccountSheet(a) {
  const others = mine(state.meta.accounts).filter((x) => x.id !== a.id);
  const n = plural(a.entries, "entry", "entries");
  openSheet({
    title: `Delete ${a.name} for good`,
    submitLabel: "Delete for good",
    values: { entries: others.length ? "move" : "delete", into: String(others[0]?.id ?? "") },
    intro: el("p", { class: "note", style: "margin-bottom:16px", text: a.entries
      ? `${a.name} has ${n}. This cannot be undone.`
      : `Nothing was ever logged in ${a.name}. This cannot be undone.` }),
    fields: a.entries ? [
      { name: "entries", label: `Its ${n}`, type: "seg",
        options: [...(others.length ? [{ value: "move", label: "Move them" }] : []), { value: "delete", label: "Delete them too" }],
        hint: (v) => (v.entries === "delete"
          ? "Spending and income in them leave your totals. Money moved to or from other accounts leaves those balances as they are."
          : null) },
      { name: "into", label: "Move them to", type: "select", show: (v) => v.entries === "move",
        options: others.map((x) => ({ value: String(x.id), label: x.name })),
        hint: "They keep counting in your totals; that account's balance changes by them" },
    ] : [],
    async onSubmit(v) {
      await api("POST", `/api/accounts/${a.id}/delete`, v);
      await state.refresh();
      toast(`${a.name} deleted`);
    },
  });
}

async function bringBack(a) {
  try {
    await api("PUT", `/api/accounts/${a.id}`, { name: a.name, kind: a.kind, person_id: a.person_id, archived: false });
    await state.refresh();
    toast(`${a.name} is back`);
  } catch (err) {
    toast(err.message);
  }
}

function accountsCard(showOwner, incomes) {
  const accounts = mine(state.meta.accounts);
  const hidden = mine(state.meta.hidden_accounts);
  return card({ id: "accounts" },
    cardHead("Accounts", addButton("Add", newAccountSheet)),
    el("p", { class: "note", text: "Banks, cash and wallets you pay from. Open one to correct its balance." }),
    accounts.length
      ? el("div", { class: "rows", style: "margin-top:8px" }, accounts.map((a) => {
          const line = salaryLine(incomes, a.person_id);
          return row({
              title: [a.name, line?.account_id === a.id && el("span", { class: "chip ok", title: `${line.label} is credited here; change it in the account's sheet`, text: line.label.toLowerCase() })],
              sub: [kindLabel(a.kind), showOwner && a.person && ` · ${a.person}`],
              amount: money(a.balance_paise),
              onclick: () => accountSheet(a, line), label: `Edit ${a.name}`,
            });
        }))
      : el("p", { class: "empty", text: "No accounts yet." }),
    hidden.length ? [
      el("div", { class: "day-head", style: "margin-top:14px" }, el("span", { text: "Hidden" }), el("span", { text: String(hidden.length) })),
      el("div", { class: "rows" }, hidden.map((a) => el("div", { class: "todo" },
        row({ title: a.name, sub: [kindLabel(a.kind), ` · ${plural(a.entries, "entry", "entries")}`, showOwner && a.person && ` · ${a.person}`],
          amount: money(a.balance_paise), onclick: () => deleteAccountSheet(a), label: `Delete ${a.name} for good` }),
        el("button", { type: "button", class: "btn small", onclick: () => bringBack(a) }, "Bring back")))),
    ] : null);
}

// Opened from elsewhere (Prefs > Categories): go to Plan and bring the accounts card into view.
let focus = null;
function showIn(id) {
  focus = id;
  if (location.hash === "#plan") state.refresh();
  else location.hash = "#plan";
}
export const showAccounts = () => showIn("accounts");
// From an income's reminder: the income card, its first box waiting to be typed in.
export const showIncome = () => showIn("income");

// ---------- goals ----------

function goalSheet(g) {
  openSheet({
    title: g ? `Edit ${g.name}` : "Add a goal",
    values: g
      ? { name: g.name, target: g.target_paise / 100, by: g.by_month ?? "", monthly: g.monthly_paise ? g.monthly_paise / 100 : "", person_id: g.person_id }
      : { person_id: defaultPerson() },
    fields: [
      { name: "name", label: "Saving for", placeholder: "New phone, bike, a trip", maxlength: 60, autofocus: true },
      { name: "target", label: "How much it costs (₹)", type: "number", min: 0, half: true },
      { name: "by", label: "By when", type: "month", half: true, hint: "Optional", optional: true },
      { name: "monthly", label: "Set aside each month (₹)", type: "number", min: 0, half: true, placeholder: "Optional",
        hint: "Comes off what is free to spend" },
      { name: "person_id", label: "Whose", type: "select", options: peopleOptions(), half: true },
    ],
    async onSubmit(v) {
      if (g) await api("PUT", `/api/goals/${g.id}`, v);
      else await api("POST", "/api/goals", v);
      await state.refresh();
      toast("Goal saved");
    },
    onDelete: g && (async () => {
      await api("DELETE", `/api/goals/${g.id}`);
      await state.refresh();
      toast("Goal deleted");
    }),
    deleteLabel: "Delete goal",
  });
}

function moveSheet(g) {
  openSheet({
    title: `Money for ${g.name}`,
    values: { direction: "in", amount: g.monthly_paise ? g.monthly_paise / 100 : "", day: state.meta.today },
    fields: [
      { name: "direction", label: "What happened", type: "seg", options: [{ value: "in", label: "Put in" }, { value: "out", label: "Took out" }] },
      { name: "amount", label: "Amount (₹)", type: "number", min: 0, half: true, autofocus: true },
      { name: "day", label: "On", type: "date", half: true },
    ],
    async onSubmit(v) {
      await api("POST", "/api/goals/move", { ...v, goal_id: g.id });
      await state.refresh();
      toast(v.direction === "out" ? "Taken out" : "Added to the goal");
    },
  });
}

function goalStatus(g) {
  if (g.done) return ["reached", "ok"];
  if (g.overdue) return ["date passed", "due"];
  if (g.on_track === true) return ["on track", "ok"];
  if (g.on_track === false) return ["behind", "due"];
  return null;
}

function goalsCard(goals, showOwner) {
  const saved = goals.reduce((s, g) => s + g.saved_paise, 0);
  return card({},
    cardHead("Goals", addButton("Add", () => goalSheet())),
    goals.length
      ? [
          el("p", { class: "note", text: `${rupees(saved)} saved across ${plural(goals.length, "goal")}` }),
          el("div", { class: "goal-grid" }, goals.map((g) => {
            const status = goalStatus(g);
            const facts = [
              g.monthly_paise ? `${rupees(g.monthly_paise)}/month` : "No monthly amount",
              g.by_month && !g.done ? `needs ${rupees(g.needed_monthly_paise)}/month for ${monthShort(g.by_month)}'${g.by_month.slice(2, 4)}` : null,
              g.last_move ? `added ${dateShort(g.last_move)}` : "nothing added yet",
            ].filter(Boolean);
            return el("div", { class: "goal" },
              el("div", { class: "goal-head" },
                el("button", { type: "button", class: "goal-name", onclick: () => goalSheet(g), "aria-label": `Edit goal ${g.name}` },
                  g.name, showOwner && el("span", { class: "muted", text: ` · ${g.person}` })),
                status && el("span", { class: `chip ${status[1]}`, text: status[0] })),
              el("p", { class: "figure mid" }, rupees(g.saved_paise), el("small", { text: ` of ${rupees(g.target_paise)}` })),
              meter(g.saved_paise, g.target_paise),
              el("p", { class: "note", text: facts.join(" · ") }),
              el("div", { style: "margin-top:12px" }, addButton("Add money", () => moveSheet(g))));
          })),
        ]
      : el("p", { class: "empty", text: "Saving for a phone, a bike or a trip? Add it with what it costs, and track what you have put away." }));
}

// ---------- screen ----------

export async function render(host) {
  const [p, usual, goals] = await Promise.all([
    api("GET", `/api/plan?m=${thisMonth()}${whoQuery("&")}`),
    usualCard(),
    api("GET", `/api/goals${whoQuery()}`),
  ]);
  const showOwner = multiPerson();

  const incomeRows = p.incomes.length
    ? el("div", { class: "rows" }, p.incomes.map((i) => incomeLine(i, p, showOwner)))
    : el("p", { class: "empty", text: "No income yet. Add your take-home salary to start the plan." });

  const commitGroup = (kind, title, total, emptyText) => {
    const list = p.commitments.filter((c) => c.kind === kind);
    return [
      el("div", { class: "day-head" }, el("span", { text: title }), el("span", { text: money(total) })),
      list.length
        ? el("div", { class: "rows" }, list.map((c) => row({
            title: c.name,
            sub: [showOwner && c.person, showOwner && scheduleText(c) && " · ", scheduleText(c),
              c.every_days && c.month_paise !== c.amount_paise && ` · ${c.month_paise ? `${c.month_paise / c.amount_paise} times` : "not"} this month`,
              c.loan && `${scheduleText(c) || showOwner ? " · " : ""}pays off ${c.loan.name}, ${rupees(c.loan.owed_paise)} left${c.loan.clear_by ? `, clear by ${monthShort(c.loan.clear_by)}'${c.loan.clear_by.slice(2, 4)}` : ""}`,
              c.paid && el("span", { class: "chip ok", text: "paid" })],
            amount: money(c.amount_paise),
            side: c.in_days == null ? null : c.in_days < 0 ? `${plural(-c.in_days, "day")} overdue` : c.in_days === 0 ? "today" : `in ${plural(c.in_days, "day")}`,
            onclick: () => commitmentSheet(c), label: `Edit ${c.name}, ${money(c.amount_paise)} a month`,
          })))
        : el("p", { class: "empty", text: emptyText }),
    ];
  };

  const chart = el("div", { class: "chart" });
  const history = p.history.filter((h) => h.has_baseline || h.spent_paise);

  host.replaceChildren(
    el("div", { class: "page-head" },
      el("h1", { text: "Plan" }),
      el("p", { class: "sub", text: "Your income for the month, what is already spoken for, and what is yours to spend." })),
    el("div", { class: "grid" },
      freeCard(p, { class: "span-5 fill" }),
      card({ class: "span-7 fill" },
        cardHead(`Where ${money(p.income_paise)} goes in ${monthOnly(p.month)}`),
        p.baseline_paise ? incomeSplit(p) : el("p", { class: "empty", text: "Add an income below to see the split." }),
        p.baseline_paise ? el("p", { class: "note", style: "margin-top:14px", text: [
          `${pct(p.invest_paise + p.goals_paise, p.income_paise)}% saved before spending.`,
          p.estimated ? "Using the usual income until this month's is entered."
            : p.income_paise !== p.baseline_paise && `${rupees(Math.abs(p.income_paise - p.baseline_paise))} ${p.income_paise > p.baseline_paise ? "more" : "less"} came in than usual.`,
          p.other_income_paise > 0 && `${rupees(p.other_income_paise)} other income came in, not counted here.`,
        ].filter(Boolean).join(" ") }) : null),
      el("div", { class: "span-5 stack fill" }, usual, accountsCard(showOwner, p.incomes)),
      el("div", { class: "span-7 stack fill" },
        card({ id: "income" },
          cardHead(`Income · ${monthOnly(p.month)}`, addButton("Add", () => incomeSheet())),
          incomeRows),
        card({},
          cardHead("Committed every month", addButton("Add", () => commitmentSheet())),
          ...commitGroup("need", "Needs", p.needs_paise, "Rent, EMIs, insurance and bills go here."),
          ...commitGroup("want", "Wants", p.wants_paise, "Netflix, YouTube Premium and other subscriptions you could do without go here."),
          ...commitGroup("invest", "Investments", p.invest_paise, "SIPs, RDs and other money you put away go here."))),
      goalsCard(goals, showOwner),
      history.length > 1 && card({},
        cardHead("Spending by month",
          el("p", { class: "chart-key" },
            el("span", {}, el("i", { style: "background:var(--spend)" }), "Spent"),
            el("span", {}, el("i", { class: "tick-key", style: "background:var(--text)" }), "Free to spend"))),
        chart)));

  if (focus) {
    const target = document.getElementById(focus);
    target?.scrollIntoView({ block: "start" });
    if (focus === "income") target?.querySelector(".income-line:has(.chip.due) input, .figure-input")?.focus({ preventScroll: true });
    focus = null;
  }

  if (history.length > 1) {
    columns(chart, {
      height: 220, maxBar: 44, labelEvery: 1,
      ariaLabel: "Everyday spending for each of the last months, against what was free to spend.",
      items: history.map((h) => ({ label: monthShort(h.month), month: h.month, paise: h.spent_paise, target: h.free_paise, cls: "spend" })),
      tip: (h) => tipRows(longMonth(h.month), money(h.paise), h.target
        ? [["Free to spend", money(h.target)], [h.paise > h.target ? "Over" : "Under", short(Math.abs(h.target - h.paise))]] : []),
    });
  }
}
