// The add / edit entry sheet, used from every screen. Also where a bill is split.

import { $, el, api, state, money, rupees, plural, dateShort, defaultPerson, peopleOptions, multiPerson, ownedBy, mine, byName } from "./core.js";
import { openSheet, openInfo, toast } from "./ui.js";
import { fillDay } from "./usual.js";
import { billBox } from "./receipts.js";

const NEW = "__new";
const ACCOUNT_LABEL = { expense: "Paid from", income: "Received in", transfer: "Moved from", lent: "Paid from", repaid: "Received in",
  borrowed: "Received in", returned: "Paid from" };
const PERSON_LABEL = { lent: "Lent to", repaid: "Paid back by", borrowed: "Borrowed from", returned: "Paid back to" };
// The four kinds of money owed share one choice ("Lent / borrowed") and a toggle for which
// way it went; the form's `kind` is then OWED and the entry's kind is in `owed`. Got back and
// paid back come off everything open with that person (worked out from /api/owed): all of
// what is left, or part of it, however many times money went their way.
// Shared with the Review sheet (sync.js): kindFields(), backFields(), personField(), amountShown(), formKind(), kindOf(), entryFrom(),
// and who paid: payerField(), accountField(), payerChanged(), ownerOf(), defaultAccount().
const OWED = "owed";
const KINDS = [["expense", "Spent"], ["income", "Received"], ["transfer", "Moved"], [OWED, "Lent / borrowed"]];
const DEBT_KINDS = [["lent", "Lent"], ["borrowed", "Borrowed"], ["repaid", "Got back"], ["returned", "Paid back"]];
const DEBT = DEBT_KINDS.map(([k]) => k);
const DEBT_HINT = { lent: "You gave them money they will pay back", borrowed: "They gave you money you will pay back",
  repaid: "They paid back money you lent them", returned: "You paid back money you borrowed from them" };
const options = (pairs) => pairs.map(([value, label]) => ({ value, label }));
// The form's values for an entry kind, and the entry kind from the form's values.
export const formKind = (kind) => (DEBT.includes(kind) ? { kind: OWED, owed: kind } : { kind, owed: "lent" });
export const kindOf = (v) => (v.kind === OWED ? v.owed : v.kind);
const BACK = { repaid: "lent", returned: "borrowed" };
const paysBack = (v) => v.kind === OWED && v.owed in BACK;
// Kind of entry, which way (for money owed) and with whom.
export const kindFields = () => [
  { name: "kind", label: "Kind of entry", type: "seg", options: options(KINDS) },
  { name: "owed", label: "Which way", type: "seg", show: (v) => v.kind === OWED, options: options(DEBT_KINDS), hint: (v) => DEBT_HINT[v.owed] },
];
// What is open with the named person, the way this pays back, for whoever owns the account
// picked (each person in the household keeps their own count with them).
const openWith = (debts, v) => {
  const name = (v.person || "").trim().toLowerCase();
  return debts.filter((d) => d.kind === BACK[v.owed] && d.person.toLowerCase() === name
    && (d.owner_id == null || !v.account_id || String(d.owner_id) === ownerOf(v.account_id)))
    .reduce((sum, d) => sum + d.left_paise, 0);
};
export const personField = (debts = []) => ({ name: "person", type: "name", placeholder: "Their name",
  show: (v) => v.kind === OWED, label: (v) => PERSON_LABEL[v.owed],
  hint: (v) => {
    if (!paysBack(v) || !v.person) return null;
    const left = openWith(debts, v);
    return !left ? `Nothing is open with ${v.person.trim()}`
      : v.owed === "repaid" ? `${v.person.trim()} owes you ${money(left)}` : `You owe ${v.person.trim()} ${money(left)}`;
  } });
// Paying back: all of what is open with them, or part of it.
export const backFields = (debts) => [
  { name: "back_all", label: "How much", type: "seg", show: paysBack,
    options: [{ value: "all", label: "All of what's left" }, { value: "part", label: "Part of it" }],
    hint: (v) => (v.back_all === "all" && openWith(debts, v) ? `${money(openWith(debts, v))}, which settles up` : null) },
];
// What to save from the form's values: the entry's own kind, and for a pay-back all of what is
// open with that person as the amount when that was picked.
export function entryFrom(form, debts) {
  const { owed, back_all, payer, ...v } = { ...form, kind: kindOf(form) };
  if (!(v.kind in BACK) || back_all !== "all") return v;
  if (!v.person) throw new Error(v.kind === "repaid" ? "Say who paid you back." : "Say who you paid back.");
  const left = openWith(debts, form);
  if (!left) throw new Error(`Nothing is open with ${v.person}.`);
  return { ...v, amount: left / 100 };
}
export const amountShown = (v) => !(paysBack(v) && v.back_all === "all");

// Who paid: with more than one person, "Paid from" lists only the payer's accounts. The form's
// `payer` is never saved; spending follows the account's owner.
// Inside one person's view there is no choosing: everything is theirs.
const many = () => multiPerson();
const MONEY_IN = ["income", "repaid", "borrowed"];
const ownAccounts = (person) => ownedBy(state.meta.accounts, person);
const personName = (id) => state.meta.people.find((p) => String(p.id) === String(id))?.name;
export const payerOf = (v) => (many() ? v.payer : defaultPerson());
// "Category": the payer's own categories of the entry's kind.
export const categoryOptions = (v) => ownedBy(state.meta.categories, payerOf(v)).filter((c) => c.kind === v.kind)
  .map((c) => ({ value: String(c.id), label: c.name }));
export const ownerOf = (accountId) => String(state.meta.accounts.find((a) => String(a.id) === String(accountId))?.person_id ?? "");
// A person's default account (set in Prefs > General > People), else their first.
export function defaultAccount(person) {
  const own = ownAccounts(person);
  const chosen = state.meta.people.find((p) => String(p.id) === String(person))?.default_account_id;
  return String((own.find((a) => a.id === chosen) ?? own[0])?.id ?? "");
}
export const payerField = () => ({ name: "payer", type: "select", half: true, show: many, options: peopleOptions(),
  label: (v) => (MONEY_IN.includes(kindOf(v)) ? "Received by" : v.kind === "transfer" ? "Moved by" : "Paid by") });
// "Paid from": the payer's accounts; under Everyone, everyone's while the payer has none.
export function accountField({ choose = false, hint, width = { half: many() } } = {}) {
  const empty = (v) => !ownAccounts(payerOf(v)).length;
  const noneOwn = (v) => many() && empty(v);
  return { name: "account_id", type: "select", ...width, label: (v) => ACCOUNT_LABEL[kindOf(v)],
    options: (v) => [...(choose ? [{ value: "", label: "Choose…" }] : []),
      ...(noneOwn(v) ? state.meta.accounts : ownAccounts(payerOf(v))).map((a) => ({
        value: String(a.id), label: noneOwn(v) && a.person ? `${a.name} · ${a.person}` : a.name }))],
    hint: (v) => (noneOwn(v) ? `${personName(v.payer)} has no accounts yet, so everyone's are listed. Add theirs in Plan.`
      : empty(v) ? `${personName(payerOf(v))} has no accounts yet. Add one in Plan.` : hint?.(v)) };
}
// A person's category matching another one (same name and kind; their fixed costs for fixed costs), as an id or "".
export function theirCategory(categoryId, person) {
  const cats = state.meta.categories;
  const was = cats.find((c) => String(c.id) === String(categoryId));
  const theirs = was && ownedBy(cats, person).find((c) => c.kind === was.kind
    && (was.fixed ? c.fixed : c.name.toLowerCase() === was.name.toLowerCase()));
  return theirs ? String(theirs.id) : "";
}
// Picking who paid picks their default account, and their category of the same name.
export function payerChanged(name, v, set) {
  if (name !== "payer") return;
  set("account_id", defaultAccount(v.payer));
  if (v.category_id) set("category_id", theirCategory(v.category_id, v.payer));
}
const START_TITLE = { repaid: (p) => `${p} paid back`, returned: (p) => `Paying back ${p}`, lent: (p) => `Lending to ${p}`, borrowed: (p) => `Borrowing from ${p}` };

// Your part of a shared bill, in rupees, or null if the form does not say yet.
function myShare(v) {
  const total = Number(v.amount);
  if (!total) return null;
  if (v.split === "equal") return Math.round((total / Math.max(2, Number(v.split_people) || 2)) * 100) / 100;
  if (v.split === "custom") return v.split_mine === "" ? null : Number(v.split_mine);
  return total;
}

// openEntry(txn) edits an entry; openEntry(null, { day, kind, person, ... }) starts a new one.
export async function openEntry(txn, start = {}) {
  const { meta } = state;
  if (txn?.source === "bond") return bondEntry(txn);
  if (txn?.source === "holding") return holdingEntry(txn);
  if (txn?.source === "commitment") return commitmentEntry(txn);
  if (txn && ["to_wealth", "from_wealth"].includes(txn.kind)) return investedEntry(txn);
  let debts, saved;
  try {
    [debts, saved] = await Promise.all([api("GET", `/api/owed${txn ? `?editing=${txn.id}` : ""}`),
      txn ? api("GET", `/api/transactions/${txn.id}/documents`) : []]);
  } catch (err) {
    return toast(err.message);
  }
  const bills = billBox(saved);
  // "Moved to": under Everyone anyone's account, so each says whose; else only the person's own
  // (plus the one an entry being edited already moved to).
  const accounts = meta.accounts.filter((a) => mine([a]).length || a.id === txn?.to_account_id).map((a) => ({
    value: String(a.id), label: many() && a.person ? `${a.name} · ${a.person}` : a.name,
  }));
  const startAccount = String(start.account_id ?? defaultAccount(defaultPerson()));
  const splitting = (v) => !txn && v.kind === "expense" && v.split && v.split !== "none";

  // Shortcuts from the usual day: one tap fills the form, or hands over to the whole-day sheet.
  const usual = txn || start.kind ? [] : meta.usual.filter((u) => !state.who || String(u.person_id) === state.who);
  const quick = usual.length ? el("div", { class: "quick" },
    el("p", { class: "label", text: "From your usual day" }),
    el("div", { class: "quick-chips" },
      el("button", { type: "button", class: "btn small primary", onclick: () => {
        const day = sheet.values().day || meta.today;
        $("sheet").close();
        fillDay(day).catch((err) => toast(err.message));
      } }, "Whole usual day"),
      usual.map((u) => el("button", { type: "button", class: "btn small", onclick: () => {
        sheet.set("kind", "expense");
        sheet.set("amount", u.amount_paise / 100);
        sheet.set("category_id", String(u.category_id));
        sheet.set("payer", ownerOf(u.account_id));
        sheet.set("account_id", String(u.account_id));
        sheet.set("note", u.label);
      } }, `${u.label} ${rupees(u.amount_paise)}`)))) : null;

  const sheet = openSheet({
    intro: quick,
    title: txn ? "Edit entry" : start.person && START_TITLE[start.kind] ? START_TITLE[start.kind](start.person) : "Add an entry",
    submitLabel: txn ? "Save changes" : "Save entry",
    values: txn ? {
      ...formKind(txn.kind), amount: txn.amount_paise / 100, category_id: txn.category_id,
      payer: ownerOf(txn.account_id), account_id: txn.account_id, to_account_id: txn.to_account_id, day: txn.day,
      note: txn.note, tags: txn.tags.join(", "), person: txn.person ?? "", links: txn.links.join("\n"),
      back_all: "part",
    } : { day: meta.today, split: "none", split_people: 2, back_all: "all",
      ...start, payer: ownerOf(startAccount) || defaultPerson(), account_id: startAccount, ...formKind(start.kind ?? "expense") },
    fields: [
      ...kindFields(),
      personField(debts),
      ...backFields(debts),
      { name: "amount", type: "number", placeholder: "0", half: true, min: 0, autofocus: true, show: amountShown,
        label: (v) => (splitting(v) ? "Whole bill (₹)" : "Amount (₹)") },
      { name: "day", label: "Date", type: "date", half: true },
      { name: "category_id", label: "Category", type: "select", half: true, show: (v) => v.kind === "expense" || v.kind === "income",
        options: (v) => [...categoryOptions(v), { value: NEW, label: "Add a new category…" }] },
      { name: "new_category", label: "New category name", placeholder: "e.g. Medicine", maxlength: 40,
        show: (v) => (v.kind === "expense" || v.kind === "income") && v.category_id === NEW },
      payerField(),
      accountField({ width: { half: true } }),
      { name: "to_account_id", label: "Moved to", type: "select", half: true, show: (v) => v.kind === "transfer",
        options: (v) => accounts.filter((a) => a.value !== v.account_id) },
      // Splitting a bill you paid: your share is spending, the rest is owed back to you.
      { name: "split", label: "Shared with someone?", type: "select", half: true, show: (v) => !txn && v.kind === "expense",
        options: [{ value: "none", label: "No, all mine" }, { value: "equal", label: "Split equally" }, { value: "custom", label: "My share is…" }] },
      { name: "split_people", label: "People, you included", type: "number", min: 2, step: 1, half: true, show: (v) => splitting(v) && v.split === "equal" },
      { name: "split_mine", label: "My share (₹)", type: "number", min: 0, half: true, show: (v) => splitting(v) && v.split === "custom" },
      { name: "split_person", label: "Who owes you the rest", type: "name", placeholder: "A name, or \"Flatmates\"", half: true, show: splitting,
        hint: (v) => {
          const share = myShare(v);
          return share == null || share >= Number(v.amount) ? null
            : `${money(Math.round(share * 100))} counts as your spending; ${money(Math.round((v.amount - share) * 100))} is owed back to you.`;
        } },
      { name: "note", label: "Note", placeholder: "Where, what, anything worth remembering", maxlength: 300, half: true },
      { name: "tags", label: "Tags", type: "tags", placeholder: "office trip, gift", half: true, tip: "Enter picks a suggestion, a comma adds what you typed", show: (v) => v.kind === "expense" || v.kind === "income" },
      { name: "links", label: "Links and references", type: "textarea", rows: 2, half: true,
        placeholder: "Order page, invoice no., UPI ref: one per line", tip: "Anything that helps find it again; web addresses open from the bills box" },
    ],
    extra: bills.node,
    onChange: payerChanged,
    async onSubmit(form) {
      const v = entryFrom(form, debts);
      if (!v.amount) throw new Error("Enter the amount.");
      if (v.category_id === NEW) {
        if (!v.new_category) throw new Error("Give the new category a name.");
        const created = await api("POST", "/api/categories", { name: v.new_category, kind: v.kind, person_id: payerOf(form) });
        meta.categories.push(created);
        v.category_id = created.id;
      }
      let saved = txn;
      if (txn) {
        await api("PUT", `/api/transactions/${txn.id}`, v);
      } else if (splitting(v)) {
        const share = myShare(v);
        if (share == null || share <= 0 || share >= Number(v.amount)) throw new Error("Your share has to be more than zero and less than the whole bill.");
        if (!v.split_person) throw new Error("Say who owes you the rest.");
        const rest = Math.round((v.amount - share) * 100) / 100;
        saved = await api("POST", "/api/transactions", { ...v, amount: share });   // the bill goes with your share
        await api("POST", "/api/transactions", { kind: "lent", amount: rest, day: v.day, account_id: v.account_id,
          person: v.split_person, note: v.note ? `Split: ${v.note}` : "Split bill" });
      } else {
        saved = await api("POST", "/api/transactions", v);
      }
      // The entry is saved by now, so a bill that fails is reported, not a reason to save again.
      const failed = await bills.save(saved.id);
      await state.refresh();
      toast(failed.length ? `Entry saved, but not ${failed.join("; ")}`
        : txn ? "Changes saved" : splitting(v) ? "Saved, and the rest is marked as owed to you" : "Entry saved");
    },
    onDelete: txn && (async () => {
      await api("DELETE", `/api/transactions/${txn.id}`);
      await state.refresh();
      toast(txn.receipts ? "Entry deleted. Its bills stay in Review > Documents." : "Entry deleted");
    }),
    deleteLabel: "Delete entry",
  });
  // Laid out wide, two fields to a row, stretching when one is hidden (app.css `.sheet.entry`), the bills box beside "Links".
  const dialog = $("sheet");
  dialog.classList.add("entry");
  dialog.addEventListener("close", () => dialog.classList.remove("entry"), { once: true });
  const form = bills.node.closest("form");
  form.querySelector(".fields").append(bills.node);
  bills.listen(form, () => sheet.values().links);
}

// Money to or from an investment, added from a bank statement: nothing in Wealth hangs on it.
function investedEntry(t) {
  const p = entryParts(t);
  openInfo(`${p.title} · ${money(t.amount_paise)}`,
    el("p", { class: "note", text: `${p.detail}, ${dateShort(t.day)}. Added from a bank statement. Values in Wealth do not change with it.` }),
    el("div", { class: "sheet-extra" },
      el("button", { type: "button", class: "btn small danger", onclick: async () => {
        try {
          await api("DELETE", `/api/transactions/${t.id}`);
          $("sheet").close();
          await state.refresh();
          toast("Entry deleted");
        } catch (err) {
          toast(err.message);
        }
      } }, "Delete it")));
}

// An entry a bond made (a payout landing, or what a bond cost) is changed on the bond, not here.
// Deleting a payout's entry takes the whole payout back.
function bondEntry(t) {
  const p = entryParts(t);
  const payout = t.kind !== "to_wealth";
  const sale = String(t.source_ref ?? "").startsWith("bond-sale:");
  openInfo(`${p.title} · ${money(t.amount_paise)}`,
    el("p", { class: "note", text: `${p.detail}, ${dateShort(t.day)}. ` + (sale
      ? "What a bond fetched when it was sold, from the platform's report. Taking it back makes the bond held again."
      : payout
      ? "Logged when a bond payout was marked as landed. Change it in Wealth > Platforms, or take the payout back here."
      : "What a bond cost, logged from its \"Paid from\". Change it on the bond in Wealth > Platforms.") }),
    el("div", { class: "sheet-extra" },
      el("a", { class: "btn small", href: "#wealth", onclick: () => $("sheet").close() }, "Open Wealth"),
      payout && el("button", { type: "button", class: "btn small danger", onclick: async () => {
        try {
          await api("DELETE", `/api/transactions/${t.id}`);
          $("sheet").close();
          await state.refresh();
          toast(sale ? "Sale taken back" : "Payout taken back");
        } catch (err) {
          toast(err.message);
        }
      } }, sale ? "Take the sale back" : "Take the payout back")));
}

// Which account money into or out of Wealth went through, changed after the fact: another of the
// owner's accounts, or none (the entry goes; the holding keeps its value, a SIP stays paid).
function accountSwitch(t, out) {
  const theirs = state.meta.accounts.filter((a) => a.person_id === t.owner_id);
  const pick = el("select", { class: "input select", "aria-label": out ? "Paid from" : "Went into" },
    [...theirs.map((a) => el("option", { value: a.id, text: a.name, selected: a.id === t.account_id })),
      el("option", { value: "", text: "Not tracked in Accounts" })]);
  const save = el("button", { type: "button", class: "btn small primary", hidden: true, onclick: async () => {
    try {
      await api("PUT", `/api/transactions/${t.id}/account`, { account_id: pick.value });
      $("sheet").close();
      await state.refresh();
      toast(pick.value ? `Now on ${pick.selectedOptions[0].text}` : "Entry removed; the value in Wealth stays");
    } catch (err) {
      toast(err.message);
    }
  } }, "Save");
  pick.addEventListener("change", () => { save.hidden = Number(pick.value) === t.account_id; });
  return el("div", { class: "field" }, el("label", { class: "label", text: out ? "Paid from" : "Went into" }),
    el("div", { style: "display:flex; gap:10px; align-items:center" }, pick, save));
}

// Paying an investment commitment (a SIP) from Plan: money into Wealth, not spending.
function commitmentEntry(t) {
  const p = entryParts(t);
  openInfo(`${p.title} · ${money(t.amount_paise)}`,
    el("p", { class: "note", style: "margin-bottom:14px", text: `${p.detail}, ${dateShort(t.day)}. Logged when ${t.note} was paid in Plan: money put into investments, not spending. Deleting it un-pays it.` }),
    accountSwitch(t, true),
    el("div", { class: "sheet-extra" },
      el("button", { type: "button", class: "btn small danger", onclick: async () => {
        try {
          await api("DELETE", `/api/transactions/${t.id}`);
          $("sheet").close();
          await state.refresh();
          toast(`${t.note} un-paid`);
        } catch (err) {
          toast(err.message);
        }
      } }, "Delete it")));
}

// Money put into or taken out of a holding (the emergency fund) from Wealth: deleting it takes the move back.
function holdingEntry(t) {
  const p = entryParts(t);
  openInfo(`${p.title} · ${money(t.amount_paise)}`,
    el("p", { class: "note", style: "margin-bottom:14px", text: `${p.detail}, ${dateShort(t.day)}. Logged when money was ${t.kind === "to_wealth"
      ? "put into" : "taken out of"} ${t.note || "a holding"} in Wealth. Taking it back also takes it off ${t.note || "the holding"}'s value; changing the account below does not.` }),
    accountSwitch(t, t.kind === "to_wealth"),
    el("div", { class: "sheet-extra" },
      el("a", { class: "btn small", href: "#wealth", onclick: () => $("sheet").close() }, "Open Wealth"),
      el("button", { type: "button", class: "btn small danger", onclick: async () => {
        try {
          await api("DELETE", `/api/transactions/${t.id}`);
          $("sheet").close();
          await state.refresh();
          toast("Taken back");
        } catch (err) {
          toast(err.message);
        }
      } }, "Take it back")));
}

// How one entry reads in a list; shared by Home and Spend.
export function entryParts(t) {
  const where = t.kind === "transfer" ? `${t.account} to ${t.to_account}` : t.account;
  const title = { transfer: "Moved", lent: `Lent to ${t.person}`, repaid: `${t.person} paid back`,
    borrowed: `Borrowed from ${t.person}`, returned: `Paid back ${t.person}`,
    to_wealth: ["holding", "commitment"].includes(t.source) ? `Into ${t.note}` : "Invested",
    from_wealth: t.source === "holding" ? `Out of ${t.note}` : "Back from investments" }[t.kind] ?? t.category;
  // A fixed cost's note names the commitment (Rent, Large Cap), so it belongs in the title.
  const fixed = t.fixed && t.note;
  const kept = [t.receipts && plural(t.receipts, "bill"), t.links?.length && plural(t.links.length, "link")].filter(Boolean).join(", ");
  const detail = t.note && !fixed && t.source !== "holding" ? `${t.note}, ${where}` : where;
  return {
    title: fixed ? `${title} · ${t.note}` : title,
    detail: kept ? `${detail} · ${kept}` : detail,
    amountClass: ["income", "repaid", "borrowed", "from_wealth"].includes(t.kind) ? "in" : t.kind === "expense" ? "" : "moved",
  };
}

// ---------- bulk edit ----------

const NOTE_OPS = { keep: "Leave as is", set: "Replace with", append: "Add at the end", prepend: "Add at the start", replace: "Find and replace", clear: "Clear" };
const TAG_OPS = { keep: "Leave as is", add: "Add", remove: "Remove", set: "Replace all with", clear: "Clear all" };
const SET_OPS = { keep: "Leave as is", set: "Change to" };
const DAY_OPS = { keep: "Leave as is", set: "Change to", shift: "Move by some days" };
const choices = (o) => Object.entries(o).map(([value, label]) => ({ value, label }));

// Changing many entries at once (Spend > Entries > Edit): one sheet for every field an entry has; each starts at "Leave as is". Fields that only some
// kinds of entry have (category, moved to, person) show only when every ticked entry has them.
export function openBulkEdit(list, done) {
  const { meta } = state;
  const kinds = new Set(list.map((t) => t.kind));
  const only = kinds.size === 1 ? [...kinds][0] : null;
  const owedOnly = [...kinds].every((k) => DEBT.includes(k));
  const accounts = mine(meta.accounts).map((a) => ({ value: String(a.id), label: multiPerson() && a.person ? `${a.name} · ${a.person}` : a.name }));
  const op = (name, label, ops) => ({ name: `${name}_op`, label, type: "select", options: choices(ops), half: true });
  const when = (name, ...ops) => (v) => ops.includes(v[`${name}_op`]);
  const fields = [
    op("note", "Note", NOTE_OPS),
    { name: "note_find", label: "Find", half: true, maxlength: 300, show: when("note", "replace") },
    { name: "note", half: true, maxlength: 300, show: when("note", "set", "append", "prepend", "replace"),
      label: (v) => (v.note_op === "replace" ? "Replace it with" : "Words") },
    op("tags", "Tags", TAG_OPS),
    { name: "tags", label: "These tags", type: "tags", placeholder: "Type and press Enter", show: when("tags", "add", "remove", "set") },
    (only === "expense" || only === "income") && op("category", "Category", SET_OPS),
    (only === "expense" || only === "income") && { name: "category_id", label: "New category", type: "select", half: true, show: when("category", "set"),
      options: byName(mine(meta.categories)).filter((c) => c.kind === only).map((c) => ({ value: String(c.id), label: c.name })) },
    op("account", only === "income" ? "Paid into" : "Account", SET_OPS),
    { name: "account_id", label: "New account", type: "select", half: true, options: accounts, show: when("account", "set") },
    only === "transfer" && op("to_account", "Moved to", SET_OPS),
    only === "transfer" && { name: "to_account_id", label: "New account", type: "select", half: true, options: accounts, show: when("to_account", "set") },
    owedOnly && op("person", "Person", SET_OPS),
    owedOnly && { name: "person", label: "Name", type: "name", half: true, show: when("person", "set") },
    op("day", "Date", DAY_OPS),
    { name: "day", label: "New date", type: "date", half: true, show: when("day", "set") },
    { name: "day_shift", label: "Days (−1 is a day earlier)", type: "number", step: "1", half: true, show: when("day", "shift") },
    op("amount", "Amount", SET_OPS),
    { name: "amount", label: "New amount (₹)", type: "number", min: 0, half: true, show: when("amount", "set") },
  ].filter(Boolean);
  const values = Object.fromEntries(fields.filter((f) => f.name.endsWith("_op")).map((f) => [f.name, "keep"]));
  values.day = meta.today;

  openSheet({
    title: `Edit ${plural(list.length, "entry", "entries")}`,
    intro: el("p", { class: "note", style: "margin-bottom:12px", text: kinds.size > 1
      ? "These are different kinds of entry, so only what they all have can be changed. Anything left as is stays as it was."
      : "Anything left as is stays as it was." }),
    submitLabel: `Change ${plural(list.length, "entry", "entries")}`,
    fields, values,
    onSubmit: async (v) => {
      const changes = {};
      const put = (field, opName, extra) => { if (v[opName] && v[opName] !== "keep") changes[field] = { op: v[opName], ...extra }; };
      put("note", "note_op", { value: v.note, find: v.note_find });
      put("tags", "tags_op", { value: v.tags });
      put("category_id", "category_op", { value: v.category_id });
      put("account_id", "account_op", { value: v.account_id });
      put("to_account_id", "to_account_op", { value: v.to_account_id });
      put("person", "person_op", { value: v.person });
      put("day", "day_op", { value: v.day_op === "shift" ? v.day_shift : v.day });
      put("amount", "amount_op", { value: v.amount });
      if (!Object.keys(changes).length) throw new Error("Choose something to change.");
      const r = await api("POST", "/api/transactions/bulk", { ids: list.map((t) => t.id), changes });
      done?.();
      toast(`Changed ${plural(r.updated, "entry", "entries")}.`);
      await state.refresh();
    },
  });
}
