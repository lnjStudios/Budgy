// Prefs, by area: each tab holds that area's settings, lists and outside connections together.
// General (household-wide: theme, people, how long logs stay, backup, import / export), Categories (two sub tabs:
// Spending's categories, tags and accounts; Wealth's settings, brokers, places and holding types),
// Automation (the voice-note chat and the models that read notes; Automate Phone), Reminders.
// (Documents are in Spend > Review.)

import { $, el, icon, api, base64, sizeText, state, themeMode, setTheme, money, dateShort, dateFull, dayFull, ordinal, plural, whoQuery, defaultPerson, peopleOptions, multiPerson } from "./core.js";
import { card, cardHead, addButton, row, openSheet, openInfo, openPanel, toast } from "./ui.js";
import { showAccounts, showIncome, scheduleText } from "./plan.js";
import { goBack, snapWhen } from "./snapshots.js";

// The open tab (and Categories' sub tab) is kept for the session, so coming back from a
// broker's login lands on it again. The old Spending and Wealth tabs are Categories' sub tabs now.
const SUBS = ["spending", "wealth"];
let section, sub = sessionStorage.getItem("prefs.sub") || "spending";
const open = (name) => {
  if (SUBS.includes(name)) [name, sub] = ["categories", name];
  section = name;
  sessionStorage.setItem("prefs.section", name);
  sessionStorage.setItem("prefs.sub", sub);
};
open(sessionStorage.getItem("prefs.section") || "general");

export function show(name) {
  open(name);
  if (location.hash === "#prefs") state.refresh();
  else location.hash = "#prefs";
}

// ---------- settings fields (saved as typed) ----------

async function savePref(body) {
  try {
    await api("PUT", "/api/prefs", body);
    await state.refresh();
    toast("Saved");
  } catch (err) {
    toast(err.message);
  }
}
// A div, not a label: the theme control holds its own labels, and labels cannot nest.
const field = (label, control, hint, half) => el("div", { class: `field ${half ? "half" : ""}` }, el("span", { text: label }), control,
  hint && el("span", { class: "hint", text: hint }));
const number = (key, label, attrs) => el("input", { class: "input", type: "number", value: state.meta.prefs[key], "aria-label": label, ...attrs,
  onchange: (e) => savePref({ [key]: e.target.value }) });

// ---------- lists ----------

const CAT_KINDS = [{ value: "expense", label: "Spending" }, { value: "income", label: "Income" }];
const uses = (n, one, many) => `${n} ${n === 1 ? one : many}`;

// The eight chart colours (--s1..--s8), by name for screen readers and tooltips.
const COLOR_NAMES = ["Blue", "Orange", "Green", "Amber", "Pink", "Leaf green", "Violet", "Red"];
const colorOptions = (taken = () => null) => COLOR_NAMES.map((name, i) => {
  const by = taken(i + 1);
  return { value: String(i + 1), label: by ? `${name} (now ${by})` : name, color: `var(--s${i + 1})` };
});
const dot = (color) => el("span", { class: "swatch", style: `display:inline-block;margin-right:8px;background:${color}` });

// Each person has their own categories. A new one is the selected person's; under Everyone, say whose.
function categorySheet(c, all) {
  const inUse = c && (c.entries || c.other_uses);
  const others = c ? all.filter((x) => x.kind === c.kind && x.person_id === c.person_id && x.id !== c.id) : [];
  openSheet({
    title: c ? `Edit ${c.name}` : "Add a category",
    submitLabel: c ? "Save" : "Add",
    values: c ? { name: c.name, kind: c.kind, into: "", color: c.color ?? "" } : { kind: "expense", color: "", person_id: defaultPerson() },
    fields: [
      { name: "name", label: "Name", maxlength: 40, autofocus: !c, show: (v) => !v.into },
      !c && multiPerson() && { name: "person_id", label: "Whose", type: "select", options: peopleOptions() },
      { name: "kind", label: "For", type: "seg", options: CAT_KINDS, show: () => !inUse,
        hint: c ? null : "Spending categories show up for spent entries, income ones for received" },
      { name: "color", label: "Colour in charts", type: "swatch", show: (v) => !v.into,
        options: [{ value: "", label: "Automatic, by its rank in each chart" }, ...colorOptions()],
        hint: (v) => (v.color ? "Always this colour on Home's pie and in Analyse; the others fill the colours left."
          : "Takes the next free colour by its rank in each chart.") },
      c && others.length && { name: "into", label: "Merge into", type: "select",
        options: [{ value: "", label: "Don't merge" }, ...others.map((x) => ({ value: String(x.id), label: x.name }))],
        hint: (v) => (v.into
          ? `Moves ${uses(c.entries, "entry", "entries")}${c.other_uses ? ", and the commitments and usual-day items using it," : ""} into that category, then removes ${c.name}.`
          : "For two categories that mean the same thing") },
    ].filter(Boolean),
    async onSubmit(v) {
      if (v.into) {
        const r = await api("POST", `/api/categories/${c.id}/merge`, { into: v.into });
        await state.refresh();
        return toast(`${c.name} merged into ${r.name}`);
      }
      if (c) await api("PUT", `/api/categories/${c.id}`, { name: v.name, kind: v.kind ?? c.kind, color: v.color });
      else await api("POST", "/api/categories", { ...v, person_id: v.person_id ?? defaultPerson() });
      await state.refresh();
      toast("Category saved");
    },
    // A category in use is merged, not deleted, so no entry is left without one.
    onDelete: c && !inUse && (async () => {
      await api("DELETE", `/api/categories/${c.id}`);
      await state.refresh();
      toast(`${c.name} removed`);
    }),
    deleteLabel: "Remove category",
  });
}

// Inside a person's view, renaming or removing a tag touches only their entries.
function tagSheet(t) {
  const whose = state.who && state.meta.people.length > 1 ? ` on ${state.meta.people.find((p) => String(p.id) === state.who)?.name}'s entries` : "";
  openSheet({
    title: `Edit #${t.name}`,
    values: { name: t.name },
    fields: [{ name: "name", label: "Name", maxlength: 30, autofocus: true,
      hint: `Rename it to a tag you already have and the two become one${whose}` }],
    async onSubmit(v) {
      const r = await api("PUT", `/api/tags/${t.id}${whoQuery()}`, v);
      await state.refresh();
      toast(r.merged ? `Merged into #${r.name}` : "Tag saved");
    },
    async onDelete() {
      await api("DELETE", `/api/tags/${t.id}${whoQuery()}`);
      await state.refresh();
      toast(`#${t.name} removed`);
    },
    deleteLabel: `Remove from ${uses(t.entries, "entry", "entries")}`,
  });
}

// What a person owns, in words, for the remove hint.
const THINGS = { accounts: ["account", "accounts"], incomes: ["income", "incomes"], commitments: ["commitment", "commitments"],
  holdings: ["holding", "holdings"], goals: ["goal", "goals"], usual_items: ["usual-day item", "usual-day items"],
  reminders: ["reminder", "reminders"], documents: ["document", "documents"] };
const ownsText = (owns) => Object.entries(owns).map(([t, n]) => uses(n, ...THINGS[t])).join(", ");

// The only place a person is added. Adding starts a new person, or imports one from another Budgy's export file (importChoice when the file
// holds several people). Removing opens removeSheet, which hands their things over or deletes them.
function personSheet(p, senders = []) {
  const others = p ? state.meta.people.filter((x) => x.id !== p.id) : state.meta.people;
  const linkedTo = (key) => others.find((x) => x.telegram === key)?.name;
  const own = p ? state.meta.accounts.filter((a) => a.person_id === p.id) : [];
  const fresh = (v) => !!p || v.from !== "file";
  openSheet({
    title: p ? `Edit ${p.name}` : "Add a person",
    submitLabel: p ? "Save" : "Add",
    values: p ? { name: p.name, telegram: p.telegram ?? "", default_account_id: String(p.default_account_id ?? "") }
      : { from: "new", telegram: "" },
    fields: [
      !p && { name: "from", label: "Start", type: "seg", options: [{ value: "new", label: "Someone new" }, { value: "file", label: "Import from another Budgy" }],
        hint: (v) => (fresh(v) ? null : "From the .zip that Export made, on another laptop's Budgy or this one (someone removed earlier). A backup works too") },
      { name: "name", label: "Name", placeholder: "A family member", maxlength: 40, autofocus: true,
        hint: p ? null : (v) => (fresh(v) ? "They get their own income, commitments, accounts, holdings and goals"
          : "Empty: the name in the file. They come back with everything of theirs it holds") },
      !p && { name: "file", label: "Export file", type: "file", accept: ".zip,application/zip", show: (v) => !fresh(v) },
      !p && { name: "password", label: "Its password", type: "password", maxlength: 200, show: (v) => !fresh(v),
        hint: "The one typed when they were exported. For a backup, its recovery key" },
      // Who they are in the voice chat (everyone who has written there, so no typing their name):
      // their notes are read against their accounts and usual day.
      senders.length && { name: "telegram", label: "Who they are in the Telegram chat", type: "select", show: fresh,
        options: [{ value: "", label: "Not linked" }, ...senders.map((x) =>
          ({ value: x.key, label: linkedTo(x.key) ? `${x.name} (now ${linkedTo(x.key)})` : x.name }))],
        hint: "Notes they send are read against their own accounts and usual day." },
      own.length && { name: "default_account_id", label: "Default account", type: "select",
        options: [{ value: "", label: own.length === 1 ? `None (${own[0].name}, their only one, is used)` : "None" },
          ...own.map((a) => ({ value: String(a.id), label: a.name }))],
        hint: "Picked first when they pay in an entry form, and used for their voice notes that name no account (marked so you can check it)." },
    ].filter(Boolean),
    async onSubmit(v) {
      if (!fresh(v)) {
        const opened = await openFile(v);
        if (opened.info.people.length > 1) return void setTimeout(() => importChoice(opened, { addOnly: true, name: v.name }));
        return bringIn(opened, opened.info.people[0].id, v.name);
      }
      const body = { name: v.name };
      if (senders.length) body.telegram = v.telegram;
      if (own.length) body.default_account_id = v.default_account_id;
      const person = await api(p ? "PUT" : "POST", p ? `/api/people/${p.id}` : "/api/people", body);
      await state.refresh();
      toast(p ? "Saved" : `${person.name} added`);
    },
    onDelete: p && others.length && (() => void setTimeout(() => removeSheet(p))),
    confirmDelete: false,
    deleteLabel: `Remove ${p?.name}`,
  });
}

// Their things change hands or go with them; either way an export can be saved first, so they
// can be brought back later (People > Add, from an export file).
function removeSheet(p) {
  const others = state.meta.people.filter((x) => x.id !== p.id);
  const owns = Object.keys(p.owns).length ? ownsText(p.owns) : "";
  openSheet({
    title: `Remove ${p.name}?`,
    submitLabel: `Remove ${p.name}`,
    values: { things: "hand", into: String(others[0].id), export: owns ? "1" : "" },
    fields: [
      { name: "things", label: "Their things", type: "seg",
        options: [{ value: "hand", label: "Hand them to someone" }, { value: "delete", label: "Delete them" }],
        hint: (v) => (!owns ? "They own nothing yet." : v.things === "delete"
          ? `${owns} are deleted for good, with every entry in those accounts. Money moved between them and someone else's accounts stays in that account's balance.`
          : `${owns} move over, with every entry logged in those accounts. Nothing is deleted.`) },
      { name: "into", label: "Hand them to", type: "select", options: others.map((x) => ({ value: String(x.id), label: x.name })),
        show: (v) => v.things === "hand" },
      { name: "export", label: `Export ${p.name} first`, type: "seg", options: [{ value: "1", label: "Yes" }, { value: "", label: "No" }],
        hint: (v) => (v.export ? `Downloaded before anything changes, to bring ${p.name} back later from People > Add` : null) },
      ...passwordFields((v) => !!v.export),
    ],
    async onSubmit(v) {
      const saved = v.export ? await downloadExport(p.id, checkedPassword(v)) : null;
      const r = await api("POST", `/api/people/${p.id}/remove`, { things: v.things, into: v.into });
      await state.refresh();
      const went = r.into ? `their things are now ${others.find((x) => x.id === r.into)?.name}'s` : "with their things";
      toast(`${p.name} removed, ${went}${saved ? `. Saved ${saved}: keep its password` : ""}`);
    },
  });
}

// Each person with who they are in the Telegram chat and their default account.
function peopleCard(data) {
  const senderName = (key) => data.senders.find((x) => x.key === key)?.name;
  const accountName = (id) => state.meta.accounts.find((a) => a.id === id)?.name;
  const unlinked = data.senders.filter((x) => !data.people.some((p) => p.telegram === x.key));
  return card({},
    cardHead("People", addButton("Add", () => personSheet(null, data.senders))),
    el("div", { class: "rows" }, data.people.map((p) => row({
      title: p.name,
      sub: [p.telegram ? `Telegram: ${senderName(p.telegram) ?? "linked"}` : "Not linked in Telegram",
        p.default_account_id && accountName(p.default_account_id) ? ` · Default: ${accountName(p.default_account_id)}` : ""],
      amount: "", onclick: () => personSheet(p, data.senders), label: `Edit ${p.name}`,
    }))),
    unlinked.length > 0 && el("p", { class: "note wait", style: "margin-top:10px", text:
      `Writing in the chat but not linked to anyone: ${unlinked.map((x) => x.name).join(", ")}. Open a person to link them.` }));
}

const PLACE_KINDS = [["broker", "Broker or app"], ["bank", "Bank"], ["platform", "Platform"], ["government", "Government scheme"], ["other", "Other"]];
const placeKind = (kind) => PLACE_KINDS.find(([k]) => k === kind)?.[1] ?? kind;

// Each person has their own places. A new one is the selected person's; under Everyone, say whose.
function placeSheet(p) {
  openSheet({
    title: p ? `Edit ${p.name}` : "Add a place",
    submitLabel: p ? "Save" : "Add",
    values: p ? { name: p.name, kind: p.kind } : { kind: "broker", person_id: defaultPerson() },
    fields: [
      { name: "name", label: "Name", placeholder: "Groww, ICICI Bank, EPFO", maxlength: 40, half: true, autofocus: true },
      { name: "kind", label: "Kind", type: "select", half: true, options: PLACE_KINDS.map(([value, label]) => ({ value, label })) },
      !p && !state.who && multiPerson() && { name: "person_id", label: "Whose", type: "select", options: peopleOptions() },
    ].filter(Boolean),
    async onSubmit(v) {
      if (p) await api("PUT", `/api/places/${p.id}`, v);
      else await api("POST", "/api/places", { ...v, person_id: v.person_id ?? defaultPerson() });
      await state.refresh();
      toast(p ? "Saved" : `${v.name} added`);
    },
    // Holdings carry history, so only an empty place can go.
    onDelete: p && !p.holdings && (async () => {
      await api("DELETE", `/api/places/${p.id}`);
      await state.refresh();
      toast(`${p.name} removed`);
    }),
    deleteLabel: "Remove this place",
  });
}

// Adding a holding type, or renaming one and changing its colour. Built-in types Budgy files
// things under (`kept`) cannot be deleted; any other is deleted from its own sheet (deleteClassSheet).
function classSheet(c, all) {
  const colorsLeft = all.filter((x) => !x.liability).length < 8;
  const holder = (color) => all.find((x) => x.color === color && x.key !== c?.key)?.label;
  openSheet({
    title: c ? `Edit ${c.label}` : "Add a holding type",
    submitLabel: c ? "Save" : "Add",
    values: c ? { name: c.label, color: c.color ?? "" } : { name: "", liability: colorsLeft ? "0" : "1" },
    intro: c?.kept && el("p", { class: "note", style: "margin-bottom:16px", text: `${c.kept}, so it can be renamed but not deleted.` }),
    fields: [
      { name: "name", label: "Name", maxlength: 30, autofocus: true, placeholder: c ? "" : "e.g. Crypto, Real estate",
        hint: c?.default ? `Clear the box to go back to "${c.default}".` : null },
      c && !c.liability && { name: "color", label: "Colour in the Wealth charts", type: "swatch", options: colorOptions(holder),
        hint: (v) => (holder(Number(v.color)) ? `${holder(Number(v.color))} takes ${c.color ? "this one's colour" : "no colour"} in exchange, so every kind of asset keeps its own.`
          : "Each kind of asset has a colour of its own.") },
      !c && { name: "liability", label: "It is", type: "seg",
        options: [{ value: "0", label: "Something owned" }, { value: "1", label: "Something owed" }],
        hint: (v) => (v.liability === "1" ? "Counts against net worth, like a loan; shown in grey."
          : colorsLeft ? "Counts in net worth and gets its own colour in the charts."
          : "All eight chart colours are taken, one per kind of asset. Delete or merge one first.") },
    ].filter(Boolean),
    async onSubmit(v) {
      if (c) await api("PUT", `/api/classes/${c.key}`, { name: v.name, color: v.color ?? "" });
      else await api("POST", "/api/classes", v);
      await state.refresh();
      toast(c ? "Saved" : `${v.name} added`);
    },
    extra: c && !c.kept && el("p", { class: "note", style: "margin-top:14px" }, "Not needed any more? ",
      el("button", { type: "button", class: "link", onclick: () => deleteClassSheet(c, all) }, "Delete it for good"), "."),
  });
}

// Deleting a holding type for good: its holdings move to another type on the same side, or go with it.
function deleteClassSheet(c, all) {
  const others = all.filter((x) => x.key !== c.key && x.liability === c.liability);
  const n = uses(c.holdings, "holding", "holdings");
  openSheet({
    title: `Delete ${c.label} for good`,
    submitLabel: "Delete for good",
    values: { holdings: others.length ? "move" : "delete", into: others[0]?.key ?? "" },
    intro: el("p", { class: "note", style: "margin-bottom:16px", text: c.holdings
      ? `${c.label} has ${n}. This cannot be undone.`
      : `Nothing is filed under ${c.label}. This cannot be undone.` }),
    fields: c.holdings ? [
      { name: "holdings", label: `Its ${n}`, type: "seg",
        options: [...(others.length ? [{ value: "move", label: "Move them" }] : []), { value: "delete", label: "Delete them too" }],
        hint: (v) => (v.holdings === "delete" ? "They and every value recorded for them leave your net worth and its history." : null) },
      { name: "into", label: "Move them to", type: "select", show: (v) => v.holdings === "move",
        options: others.map((x) => ({ value: x.key, label: x.label })),
        hint: c.liability ? "Only to another owed type" : "Only to another kind of asset" },
    ] : [],
    async onSubmit(v) {
      await api("POST", `/api/classes/${c.key}/delete`, v);
      await state.refresh();
      toast(`${c.label} deleted`);
    },
  });
}

// Same rule as Wealth: each asset type has its own colour, anything owed is grey.
const classColor = (c) => (c.color ? `var(--s${c.color})` : "var(--s-owed)");

// Spending: what entries are filed under, and where the accounts are kept.
async function spendingSection() {
  const data = await api("GET", `/api/lists${whoQuery()}`);   // categories and tags: only the selected person's
  // Spending and Income, each a list that folds under its heading (kept for the session).
  const kindList = ({ value: kind, label }) => {
    const people = multiPerson() ? state.meta.people : [null];
    const count = data.categories.filter((c) => c.kind === kind).length;
    const body = el("div", {}, people.flatMap((p) => group(kind, p)));
    const key = `prefs.fold.cat.${kind}`;
    let open = sessionStorage.getItem(key) !== "0";
    const toggle = el("button", { type: "button", class: "icon-btn small" });
    const show = () => {
      body.hidden = !open;
      const tip = `${open ? "Hide" : "Show"} ${label.toLowerCase()} categories`;
      toggle.replaceChildren(icon(open ? "up" : "down"));
      toggle.dataset.tip = tip;
      toggle.setAttribute("aria-label", tip);
      toggle.setAttribute("aria-expanded", String(open));
    };
    toggle.onclick = () => {
      open = !open;
      sessionStorage.setItem(key, open ? "1" : "0");
      show();
    };
    show();
    return [el("div", { class: "cat-head" }, el("h3", { text: label }), el("span", { class: "muted", text: String(count) }), toggle), body];
  };
  const group = (kind, person) => {
    const list = data.categories.filter((c) => c.kind === kind && (!person || c.person_id === person.id));
    return [
      person && el("div", { class: "day-head" }, el("span", { text: person.name }), el("span", { text: String(list.length) })),
      el("div", { class: "rows" }, list.map((c, i) => el("div", { class: "todo" },
        row({
          title: c.color ? [dot(`var(--s${c.color})`), c.name] : c.name,
          sub: [c.entries ? uses(c.entries, "entry", "entries") : "not used yet", c.other_uses ? " · in the plan" : null],
          amount: "", onclick: () => categorySheet(c, data.categories), label: `Edit category ${c.name}`,
        }),
        arrow("up", c, list[i - 1]),
        arrow("down", c, list[i + 1])))),
    ];
  };
  // Swap a category with its neighbour of the same kind; the order is the one forms offer.
  const arrow = (dir, c, other) => el("button", {
    type: "button", class: "icon-btn small", disabled: !other, "aria-label": `Move ${c.name} ${dir}`,
    onclick: async () => {
      const ids = data.categories.map((x) => x.id);
      const a = ids.indexOf(c.id), b = ids.indexOf(other.id);
      [ids[a], ids[b]] = [ids[b], ids[a]];
      try {
        await api("PUT", "/api/categories/order", { ids });
        await state.refresh();
      } catch (err) {
        toast(err.message);
      }
    },
  }, icon(dir));
  const elsewhere = (title, text, label, onclick) => el("div", { class: "key-row" },
    el("div", {}, el("div", { class: "row-title", text: title }), el("p", { class: "note", text })),
    el("button", { type: "button", class: "btn small", onclick }, label));

  return el("div", { class: "grid" },
    card({ class: "span-5 fill" },
      cardHead("Accounts"),
      el("div", { class: "key-list" },
        elsewhere("Kept in Plan", "Bank, cash, wallets and UPI Lite, with their balances. Add, reconcile, hide or delete them there.", "Open", showAccounts))),
    card({ class: "span-7 fill" },
      cardHead("Tags"),
      data.tags.length
        ? [el("p", { class: "note", text: "Tags are added while logging. Open one to rename, merge or remove it." }),
           el("div", { class: "quick-chips", style: "margin-top:12px" }, data.tags.map((t) =>
             el("button", { type: "button", class: "btn small", onclick: () => tagSheet(t), "aria-label": `Edit tag ${t.name}` },
               `#${t.name}`, el("span", { class: "muted", text: ` ${t.entries}` }))))]
        : el("p", { class: "empty", text: "No tags yet. Add them while logging an entry (office, trip, guests)." })),
    card({},
      cardHead("Categories", addButton("Add", () => categorySheet(null, data.categories))),
      el("p", { class: "note", text: `${state.meta.people.length > 1 ? "Each person has their own; pick someone at the top to see only theirs. " : ""}The arrows set the order entry forms list them in. Open one to rename, colour, merge or remove it; a category with entries is merged rather than removed, so nothing is left unfiled. Categories without a colour of their own take one by rank in each chart.` }),
      CAT_KINDS.flatMap(kindList)));
}

// Wealth: its settings, the brokers synced from, where holdings sit and what types they are.
async function wealthSection() {
  const [data, connections] = await Promise.all([api("GET", `/api/lists${whoQuery()}`), api("GET", "/api/connections")]);
  // A broker logs in once and syncs into one person's holdings: with someone picked at the top,
  // only theirs is listed, and one already set up for someone else is not offered again.
  const person = state.who && state.meta.people.find((p) => String(p.id) === String(state.who));
  const syncsInto = (c) => String(c.person_id ?? state.meta.people[0]?.id);
  const brokers = connections.filter((c) => c.group === "investments" && (!person || !added(c) || syncsInto(c) === String(person.id)));
  const shared = person ? ` Shared by the household; the counts are ${person.name}'s.` : "";
  return el("div", { class: "grid" },
    card({ class: "span-7" },
      cardHead("Wealth"),
      el("div", { class: "fields" },
        field("Planned growth a year (%)", number("growth_pct", "Planned growth a year, percent", { min: 0, max: 40, step: 0.5 }),
          "For the dotted plan line on net worth", true),
        field("Emergency fund target (months)", number("emergency_months", "Emergency fund target, months of living", { min: 1, max: 24, step: 1 }),
          "Months of living it should cover", true),
        field("A value is old after (days)", number("stale_days", "A value is old after, days", { min: 7, max: 365, step: 1 }),
          "Holdings not updated for this long are marked \"update due\"", true))),
    card({ class: "span-5" },
      cardHead("Brokers", addPicker(brokers.filter((c) => !added(c)), "Add a broker")),
      el("p", { class: "note", text: "Read by the sync button on the Stocks and Mutual funds cards in Wealth; Sync now makes the holdings the first time. Holdings elsewhere sync from a CAS PDF. Budgy only reads holdings, never places orders." }),
      brokers.some(added) ? el("div", { class: "key-list" }, brokers.filter(added).map(keyRow))
        : el("p", { class: "empty", style: "padding:10px 0", text: person ? `No broker syncs into ${person.name}'s holdings.` : "No broker added yet." })),
    foldCard("Places", { key: "places", cls: "span-7", actions: [addButton("Add", () => placeSheet())] },
      el("p", { class: "note", text: `Where holdings sit: brokers and apps, banks, schemes. Each person has their own list${person ? `; these are ${person.name}'s` : multiPerson() ? "; pick someone at the top to see only theirs" : ""}. A place can be removed once nothing is held there.` }),
      el("div", { class: "rows", style: "margin-top:8px" }, data.places.map((p) => row({
        title: p.name, sub: [placeKind(p.kind), !person && multiPerson() ? ` · ${p.person}` : "",
          ` · ${p.holdings ? uses(p.holdings, "holding", "holdings") : "nothing held"}`],
        amount: "", onclick: () => placeSheet(p), label: `Edit ${p.name}`,
      })))),
    foldCard("Holding types", { key: "types", cls: "span-5", actions: [addButton("Add", () => classSheet(null, data.classes))] },
      el("p", { class: "note", text: `Each kind of asset has its own colour in the Wealth charts, so there can be eight at most; owed types are grey. Open one to rename it, change its colour or delete it.${shared}` }),
      el("div", { class: "rows", style: "margin-top:8px" }, data.classes.map((c) => row({
        title: [dot(classColor(c)), c.label],
        sub: [c.liability ? "owed · " : "", c.holdings ? uses(c.holdings, "holding", "holdings") : "none yet"],
        amount: "", onclick: () => classSheet(c, data.classes), label: `Edit ${c.label}`,
      })))));
}

// ---------- reminders ----------

const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const WEEKDAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const andList = (list) => (list.length > 1 ? list.slice(0, -1).join(", ") + " and " + list.at(-1) : list[0]);

// How a reminder repeats, in words: "every month on the 1st and 16th", "every Sunday", "every 7 days".
const repeatText = (r) => {
  if (r.repeat === "days") return `every ${r.every_days} days`;
  const days = r.days.split(",").map(Number);
  if (r.repeat === "week") return days.length === 7 ? "every day" : `every ${andList(days.map((d) => (days.length > 2 ? WEEKDAYS : WEEKDAY_NAMES)[d]))}`;
  return `every month on the ${andList(days.map(ordinal))}`;
};

function reminderSheet(r, preset = {}) {
  const repeat = r?.repeat ?? preset.repeat ?? "month";
  const is = (kind) => (v) => v.repeat === kind;
  openSheet({
    title: r ? "Edit reminder" : "Add a reminder",
    values: r
      ? { title: r.title, person_id: r.person_id ?? "", repeat,
          days: repeat === "month" ? r.days.replaceAll(",", ", ") : "1",
          weekdays: repeat === "week" ? r.days : "6",
          every_days: r.every_days ?? "7", due_from: r.due_from ?? state.meta.today }
      : { person_id: "", days: "1", weekdays: "6", every_days: "7", due_from: state.meta.today, ...preset, repeat },
    fields: [
      { name: "title", label: "Remind me to", placeholder: "Drop in the SBI statement", maxlength: 80, autofocus: true },
      { name: "repeat", label: "Repeats", type: "seg", options: [{ value: "month", label: "Days of the month" },
        { value: "week", label: "Days of the week" }, { value: "days", label: "Every few days" }] },
      { name: "days", label: "Days of the month", placeholder: "1, 16", half: true, hint: "Up to four, separated by commas", show: is("month") },
      { name: "weekdays", label: "On", type: "seg", multi: true, show: is("week"),
        options: WEEKDAYS.map((label, i) => ({ value: String(i), label })) },
      { name: "every_days", label: "Every how many days", type: "number", min: 2, max: 366, step: 1, half: true, placeholder: "7", show: is("days") },
      { name: "due_from", label: "First on", type: "date", half: true, show: is("days"),
        hint: "Then again every so many days from that date" },
      { name: "person_id", label: "Whose", type: "select", half: true, options: [{ value: "", label: "Everyone" }, ...peopleOptions()] },
    ],
    async onSubmit(v) {
      if (v.repeat === "week") v.days = v.weekdays;
      delete v.weekdays;
      if (r) await api("PUT", `/api/reminders/${r.id}`, v);
      else await api("POST", "/api/reminders", v);
      await state.refresh();
      toast("Reminder saved");
    },
    onDelete: r && (async () => {
      await api("DELETE", `/api/reminders/${r.id}`);
      await state.refresh();
      toast("Reminder removed");
    }),
  });
}

async function done(r) {
  await api("POST", `/api/reminders/${r.id}/done`);
  await state.refresh();
  toast("Marked done");
}

// One reminder line with a Done button beside it; also used on Home. A commitment's reminder
// (from Plan) is done by paying it, an income's by entering what came: Home passes `act`
// (Pay / Enter); elsewhere it opens Plan.
export function reminderRow(r, showOwner, act) {
  const when = !r.due ? `Next on ${dateShort(r.next_day)}`
    : r.days_to > 0 ? `Due in ${plural(r.days_to, "day")}, on ${dateShort(r.due_day)}`
    : r.days_to === 0 ? "Due today" : `${plural(-r.days_to, "day")} overdue`;
  const commitment = r.commitment_id != null;
  const income = r.income_id != null;
  const fromPlan = commitment || income;
  return el("div", { class: "todo" },
    row({
      title: [r.title, r.due && el("span", { class: "chip due", text: r.days_to > 0 ? "soon" : "due" })],
      sub: [income && r.due ? `Credited on the ${ordinal(r.payday)}` : when,
        commitment ? ` · ${scheduleText(r)}, fixed cost in Plan` : income ? ", income in Plan" : ` · ${repeatText(r)}`,
        showOwner && r.person && ` · ${r.person}`],
      amount: commitment ? money(r.amount_paise) : income ? `usual ${money(r.amount_paise)}` : "",
      onclick: income ? showIncome : commitment ? () => { location.hash = "#plan"; } : () => reminderSheet(r),
      label: fromPlan ? `${r.title}, in Plan` : `Edit reminder: ${r.title}`,
    }),
    r.due && (fromPlan
      ? act && el("button", { type: "button", class: "btn small primary", onclick: act }, commitment ? "Pay" : "Enter")
      : el("button", { type: "button", class: "btn small", onclick: () => done(r) }, "Done")));
}

async function remindersSection(showOwner) {
  const list = await api("GET", `/api/reminders${whoQuery()}`);
  const ideas = [
    ["Bank statement, twice a month", { title: "Drop in the bank statement", days: "1, 16" }],
    ["Investment values, monthly", { title: "Refresh investment values", days: "1" }],
    ["Train pass", { title: "Renew the train pass", days: "25" }],
    ["Weekly money check, Sundays", { title: "Look over the week's spending", repeat: "week", weekdays: "6" }],
  ];
  return el("div", { class: "grid" },
    card({ class: "span-7" },
      cardHead("Reminders", addButton("Add", () => reminderSheet())),
      el("p", { class: "note", text: "For the jobs nothing can do for you. A reminder shows on Home from its day until you mark it done. Fixed costs in Plan with Remind me on are listed too, done when paid, and each income from its payday until what came is entered." }),
      list.length
        ? el("div", { class: "rows", style: "margin-top:8px" }, list.map((r) => reminderRow(r, showOwner)))
        : el("p", { class: "empty", text: "No reminders yet. Start from one of the ideas." })),
    el("div", { class: "span-5 stack" },
      card({},
        cardHead("Timing"),
        el("div", { class: "fields" },
          field("Show reminders early by (days)", number("remind_ahead", "Show reminders this many days early", { min: 0, max: 15, step: 1 }),
            "How long before its day a reminder or fixed cost appears on Home"))),
      card({},
        cardHead("Ideas"),
        el("div", { class: "idea-list" }, ideas.map(([label, values]) =>
          el("button", { type: "button", class: "btn", onclick: () => reminderSheet(null, values) }, label))))));
}

// ---------- connections ----------

// Links leave the app, so they open in a new tab and carry no reference back.
const outLink = (l) => el("a", { class: "link", href: l.url, target: "_blank", rel: "noopener noreferrer" }, l.label);

function connectionHelp(c) {
  openInfo(`Getting the ${c.name} details`,
    el("ol", { class: "steps" }, c.help.steps.map((s) => el("li", { text: s }))),
    el("p", { class: "label", style: "margin-top:18px", text: "Links" }),
    el("ul", { class: "link-list" }, c.help.links.map((l) => el("li", {}, outLink(l)))),
    el("div", { class: "sheet-extra" },
      el("button", { type: "button", class: "btn small", onclick: () => connectionSheet(c) }, c.ready ? "Change the saved details" : "I have them, set it up")));
}

function connectionSheet(c) {
  const isNew = !c.fields.some((f) => f.set);
  const tg = c.key === "telegram";
  openSheet({
    intro: el("div", { style: "margin-bottom:16px" },
      isNew && el("p", { class: "note", style: "margin-bottom:6px", text: c.used_for }),
      el("p", { class: "note" }, "Get these from ", outLink(c.help.links[0]), ", or follow the ",
        el("button", { type: "button", class: "link", onclick: () => connectionHelp(c) }, "steps"), ".")),
    title: isNew ? `Add ${c.name}` : c.name,
    submitLabel: isNew ? "Add" : "Save",
    values: { ...Object.fromEntries(c.fields.filter((f) => !f.secret).map((f) => [f.name, f.value])),
      ...(tg ? { chat: chatValue(c.chat_title) } : {}) },
    fields: [...c.fields.map((f) => ({
      name: f.name, label: f.label, type: f.secret ? "password" : "text", maxlength: 300,
      placeholder: f.secret && f.set ? "Saved. Leave empty to keep it" : "",
      hint: f.hint || (f.secret ? "Stored on this computer and never shown again" : null),
    })), ...(tg ? telegramFields(c) : [])],
    async onSubmit(v) {
      await api("PUT", `/api/connections/${c.key}`, v);
      if (tg) return telegramAfterSave(c, v);
      await state.refresh();
      toast(`${c.name} saved`);
    },
    onDelete: c.fields.some((f) => f.set) && (async () => {
      await api("DELETE", `/api/connections/${c.key}`);
      await state.refresh();
      toast(`${c.name} details removed`);
    }),
    deleteLabel: "Remove saved details",
  });
}

// Verify asks Kite who is logged in and what it can read; it saves nothing. Without
// today's login it offers one that comes back here (then=check) instead of syncing.
async function kiteCheck() {
  try {
    const result = await api("POST", "/api/kite/check");
    openInfo(result.ok ? "Kite is connected" : "Kite is not connected yet",
      el("p", { text: result.message }),
      el("p", { class: "note", style: "margin-top:12px", text: "Budgy only reads from Kite: your profile, stock holdings and mutual fund holdings. It never places or changes orders." }),
      result.needs_login && el("div", { class: "sheet-extra" },
        el("a", { class: "btn small primary", href: `/kite/login?then=check` }, "Log in to Kite")));
  } catch (err) {
    toast(err.message);
  }
}

// A broker's sync from Prefs: makes its holdings the first time (afterwards each holding's own
// button in Wealth does it). Kite logs in in the browser once a day; its callback syncs.
async function brokerSync(c) {
  const person = c.person_id ?? state.who;
  if (c.key === "kite" && !state.meta.kite.linked) {
    location.href = `/kite/login${person ? `?who=${person}` : ""}`;
    return;
  }
  try {
    const result = await api("POST", `/api/${c.key}/sync${person ? `?who=${person}` : ""}`);
    await state.refresh();
    toast(result.message);
  } catch (err) {
    toast(err.message);
  }
}

// Verify Groww: log in with the saved key and read the holdings; nothing is written to Wealth.
async function growwCheck() {
  try {
    const result = await api("POST", "/api/groww/check");
    openInfo(result.ok ? "Groww is connected" : "Groww is not connected yet",
      el("p", { text: result.message }),
      el("p", { class: "note", style: "margin-top:12px", text: "Budgy only reads from Groww: stock holdings and their last prices. It never places or changes orders." }));
  } catch (err) {
    toast(err.message);
  }
}

// Verify the routes: each model answers one tiny request (one request on its plan); nothing is kept.
async function routesCheck() {
  try {
    const r = await api("POST", "/api/ai/check");
    const slot = { primary: "Main", fallback: "Fallback" };
    openInfo(r.ok ? "Notes can be read" : "A model needs a look",
      el("ul", { class: "link-list" }, r.results.map((x) => el("li", {},
        el("span", { class: `chip ${x.ok ? "ok" : "due"}`, style: "margin:0 8px 0 0", text: slot[x.slot] }), x.message))),
      el("p", { class: "note", style: "margin-top:12px", text: "Each model was asked for one tiny answer. It counts as one request on its plan; nothing is kept." }));
  } catch (err) {
    toast(err.message);
  }
}

// A round button that opens an outside page in a new tab, carrying no reference back.
const outIcon = (href, text, label) => el("a", { class: "icon-btn small", href, target: "_blank", rel: "noopener noreferrer",
  "aria-label": label, title: label }, text);

// Who reads notes: a provider and one of its models for the main route and the fallback.
// Only providers with their key (or address) saved are offered.
function routesPicker() {
  const holder = el("div", { class: "routes" }, el("span", { class: "note", text: "Loading…" }));
  api("GET", "/api/ai/routes").then((d) => {
    const chosen = { primary: d.primary, fallback: d.fallback };
    const lists = {};   // provider -> its models, once listed
    const nameOf = (key) => d.providers.find((p) => p.key === key)?.name ?? key;
    const save = async () => {
      try {
        const r = await api("PUT", "/api/ai/routes", chosen);
        Object.assign(chosen, { primary: r.primary, fallback: r.fallback });
        toast(r.fallback ? `Notes go to ${nameOf(r.primary.provider)} ${r.primary.model}, then ${nameOf(r.fallback.provider)} ${r.fallback.model}`
          : `Notes go to ${nameOf(r.primary.provider)} ${r.primary.model}`);
      } catch (err) {
        toast(err.message);
      }
    };
    const slot = (key, title, hint) => {
      const route = () => chosen[key];
      const offered = d.providers.filter((p) => p.ready || p.key === route()?.provider);
      const help = el("span");
      const models = el("select", { class: "input select", "aria-label": `${title}: model`, disabled: true,
        onchange: (e) => { chosen[key] = { ...route(), model: e.target.value }; save(); } },
        el("option", { text: route() ? route().model : "No model" }));
      // Fill the model list for a provider; with no model chosen yet, take its first and save.
      const fill = async (provider) => {
        help.replaceChildren(outIcon(d.providers.find((p) => p.key === provider).models_page, "?",
          `About ${nameOf(provider)}'s models (opens their page)`));
        models.disabled = true;
        models.replaceChildren(el("option", { text: "Loading models…" }));
        try {
          lists[provider] ??= (await api("GET", `/api/ai/models?provider=${provider}`)).models;
        } catch (err) {
          models.replaceChildren(el("option", { text: route()?.model || "Could not list models" }));
          return toast(err.message);
        }
        const list = lists[provider];
        const current = route()?.model;
        const options = !current || list.some((m) => m.id === current) ? list : [{ id: current, label: `${current} (not offered now)` }, ...list];
        models.replaceChildren(...options.map((m) => el("option", { value: m.id, selected: m.id === current,
          text: m.label === m.id ? m.id : `${m.label} · ${m.id}` })));
        models.disabled = !options.length;
        if (!current && options.length) {
          chosen[key] = { provider, model: options[0].id };
          save();
        }
      };
      const providers = el("select", { class: "input select", "aria-label": `${title}: provider`,
        onchange: (e) => {
          const provider = e.target.value;
          if (!provider) {
            chosen[key] = null;
            models.disabled = true;
            models.replaceChildren(el("option", { text: "No model" }));
            help.replaceChildren();
            return save();
          }
          chosen[key] = { provider, model: "" };
          fill(provider);
        } },
        key === "fallback" && el("option", { value: "", text: "None", selected: !route() }),
        offered.map((p) => el("option", { value: p.key, selected: p.key === route()?.provider,
          text: p.ready ? p.name : `${p.name} (not set up)` })));
      if (route()) fill(route().provider);
      return el("div", { class: "field" }, el("span", { text: title }),
        el("div", { class: "route-row" }, providers, models, help), el("span", { class: "hint", text: hint }));
    };
    holder.replaceChildren(
      slot("primary", "Main", "Asked first, for every note."),
      slot("fallback", "Fallback", "Asked when the main one is busy, over its limit, unreachable or has not answered within a minute. One from another provider also covers the main one being down."));
  }).catch((err) => holder.replaceChildren(el("span", { class: "note", text: `Could not load: ${err.message}` })));
  return holder;
}

// ---------- Telegram login, inside its sheet: phone, code (and two-step password), then the chat ----------
//
// Not logged in, the sheet asks for the phone number too; logged in, which chat Budgy reads.
// A group is picked by its invite link, so Budgy never asks Telegram for your chats or contacts.

// Each step is its own sheet; the next opens once the one before has closed.
const then = (next) => (result) => setTimeout(() => next(result));
const SAVED = "Saved Messages";

const chatFields = (current) => [
  { name: "chat", label: "Chat Budgy reads", type: "seg",
    options: [{ value: "me", label: SAVED }, { value: "group", label: "A group" }] },
  { name: "link", label: "Group's invite link", maxlength: 200, placeholder: "https://t.me/+…", show: (v) => v.chat === "group",
    hint: current && current !== SAVED
      ? `Now reading "${current}". Paste a link only to switch to another group.`
      : "In Telegram: open the group > its name > Invite link, copy it. Budgy looks up only that group, never your chats or contacts." },
];
const chatValue = (current) => (current && current !== SAVED ? "group" : "me");

function telegramFields(c) {
  if (!c.chat_title) {
    return [{ name: "phone", label: "Phone number, to log in", type: "tel", maxlength: 20,
      hint: "Telegram sends a code to the app. +91 is added to a 10-digit number. Leave empty to only save the keys" }];
  }
  return chatFields(c.chat_title);
}

// The chosen chat, saved when it changed. Returns the message to show, or null.
async function saveChat(v, current) {
  if (v.chat === "group" && v.link) return (await api("POST", "/api/telegram/chat", { link: v.link })).message;
  if (v.chat === "group" && chatValue(current) !== "group") throw new Error("Paste the group's invite link.");
  if (v.chat === "me" && current !== SAVED) return (await api("POST", "/api/telegram/chat", { chat: "me" })).message;
  return null;
}

async function telegramAfterSave(c, v) {
  if (c.chat_title) {
    const message = await saveChat(v, c.chat_title);
    await state.refresh();
    return toast(message ?? "Telegram saved");
  }
  if (!v.phone) {
    await state.refresh();
    return toast("Telegram saved. Add your phone number in it to log in");
  }
  telegramNext(await api("POST", "/api/telegram/code", { phone: v.phone }));
}

function telegramNext(r) {
  then({ code: telegramCode, password: telegramPassword, chat: telegramChat }[r.step])(r);
}

function telegramCode(r) {
  const again = el("button", { type: "button", class: "link", onclick: async () => {
    try {
      const sent = await api("POST", "/api/telegram/code", { again: true });
      toast(`New code sent ${sent.sent_to ?? ""}`);
    } catch (err) {
      toast(err.message);
    }
  } }, "Send a new code");
  openSheet({
    title: "Type the login code",
    submitLabel: "Log in",
    intro: el("p", { class: "note" }, `Telegram sent a code to ${r.phone} ${r.sent_to}. Type it here and never share it with anyone. `, again),
    fields: [{ name: "code", label: "Code", autofocus: true, maxlength: 12 }],
    onSubmit: async (v) => telegramNext(await api("POST", "/api/telegram/sign-in", v)),
  });
}

function telegramPassword() {
  openSheet({
    title: "Two-step password",
    submitLabel: "Log in",
    intro: el("p", { class: "note", text: "Your account has a two-step password (Telegram > Settings > Privacy and Security). It goes straight to Telegram and is not kept." }),
    fields: [{ name: "password", label: "Password", type: "password", autofocus: true, maxlength: 200 }],
    onSubmit: async (v) => telegramNext(await api("POST", "/api/telegram/sign-in", v)),
  });
}

function telegramChat(r) {
  openSheet({
    title: "Which chat should Budgy use?",
    submitLabel: "Use this chat",
    values: { chat: "me" },
    intro: el("p", { class: "note", text: `Logged in as ${r.name}. Budgy reads voice notes from this one chat and replies there, nothing else. A group lets your partner drop notes and ask for /report too; make it in Telegram first. The login shows in Telegram under Settings > Devices, where you can end it any time.` }),
    fields: chatFields(null),
    async onSubmit(v) {
      const message = await saveChat(v, null);
      await state.refresh();
      toast(message);
    },
  });
}

// One saved connection: what it is for, how to get it, Verify where there is one, Set up or Change.
function keyRow(c) {
  const verify = { kite: kiteCheck, groww: growwCheck }[c.key];
  const tg = c.key === "telegram" && c.ready;   // shows the chat read; logging in and the chat are in its sheet
  return el("div", { class: "key-row" },
    el("div", {},
      el("div", { class: "row-title" }, c.name, el("span", { class: `chip ${c.ready ? "ok" : "due"}`, text: c.ready ? "set" : "not set" }),
        tg && el("span", { class: `chip ${c.chat_title ? "ok" : "due"}`, text: c.chat_title ? `reading ${c.chat_title}` : "not logged in" })),
      el("p", { class: "note", text: c.used_for })),
    el("button", { type: "button", class: "icon-btn small", "aria-label": `How to get the ${c.name} details`, onclick: () => connectionHelp(c) }, icon("info")),
    verify && c.ready && el("button", { type: "button", class: "btn small", onclick: verify }, "Verify"),
    c.group === "investments" && c.ready && el("button", { type: "button", class: "btn small", onclick: () => brokerSync(c) }, "Sync now"),
    el("button", { type: "button", class: `btn small ${c.ready && !(tg && !c.chat_title) ? "" : "primary"}`, onclick: () => connectionSheet(c) },
      !c.ready ? "Set up" : tg && !c.chat_title ? "Log in" : "Change"));
}

// A dropdown of the connections not added yet; picking one opens its sheet to type the key.
function addPicker(rest, label) {
  if (!rest.length) return null;
  const select = el("select", { class: "input select", "aria-label": label, style: "width:auto",
    onchange: (e) => {
      const c = rest.find((x) => x.key === e.target.value);
      e.target.value = "";
      if (c) connectionSheet(c);
    } },
    el("option", { value: "", text: label, selected: true }),
    rest.map((c) => el("option", { value: c.key, text: c.name })));
  return select;
}

const added = (c) => c.fields.some((f) => f.set);

// Automation: the chat voice notes are dropped in and the models that read them. Global: one chat and one set of models for the household.
function automationCards(list) {
  const ai = list.filter((c) => c.group === "ai");
  return [
    foldCard("Voice notes: Telegram and models", { key: "voice", open: true },
      el("p", { class: "note", text: "Drop a voice note, a text or a bill photo in the Telegram chat. A language model reads it, and the entries it proposes wait in Spend > Review, read against the sender's own accounts once they are linked to a person under People. Keys are saved on this computer, outside the database, and never shown again." }),
      el("div", { class: "key-list" }, list.filter((c) => c.group === "chat").map(keyRow)),
      el("div", { class: "card-head", style: "margin:18px 0 0" },
        el("p", { class: "label", style: "margin-right:auto", text: "Model providers" }),
        addPicker(ai.filter((c) => !added(c)), "Add a model provider")),
      ai.some(added) ? el("div", { class: "key-list" }, ai.filter(added).map(keyRow))
        : el("p", { class: "empty", style: "padding:10px 0", text: "None added yet. Gemini's free tier is the easiest start; Groq makes a fast free fallback." }),
      el("div", { class: "card-head", style: "margin:18px 0 0" },
        el("p", { class: "label", style: "margin-right:auto", text: "Who reads notes" }),
        el("button", { type: "button", class: "btn small", onclick: routesCheck }, "Verify")),
      routesPicker()),
    phoneCard(list.find((c) => c.key === "bot")),
  ];
}

// A card that folds away under its title, opened or closed by the arrow at its right (kept for the
// tab's session, so a save that redraws Prefs leaves it as it was). `open`: how it starts.
function foldCard(title, { key, actions = [], open: start = false, cls = "" }, ...children) {
  const body = el("div", {}, ...children);
  const kept = sessionStorage.getItem(`prefs.fold.${key}`);
  let open = kept ? kept === "1" : start;
  const toggle = el("button", { type: "button", class: "icon-btn small" });
  const show = () => {
    body.hidden = !open;
    const label = open ? `Hide ${title}` : `Show ${title}`;
    toggle.replaceChildren(icon(open ? "up" : "down"));
    toggle.dataset.tip = label;   // the hover hint (installTips), changing with the state
    toggle.setAttribute("aria-label", label);
    toggle.setAttribute("aria-expanded", String(open));
  };
  toggle.onclick = () => {
    open = !open;
    sessionStorage.setItem(`prefs.fold.${key}`, open ? "1" : "0");
    show();
  };
  show();
  return card({ class: cls }, cardHead(title, ...actions, toggle), body);
}

// Automate Phone: the payment form for each person's phone (phone.py), built from what Budgy knows of
// them now, through the app picked at the side (kept on this device): Budgy's own, or an automation app
// set up by a file Budgy makes. The bot is the same for all of them. Only the selected person's phone;
// everyone's under Everyone.
const PHONE_APPS = [
  { key: "budgy", label: "Budgy app", install: installBudgy,
    about: "After each payment Budgy's app asks what it was, and it logs bills, voice notes and cash on the spot. Install it on each phone, then Sync to phone: scan the code once in the app. After that Budgy sends the phone its new form and reminders by itself each time it starts." },
  { key: "tasker", label: "Tasker", store: "net.dinglisch.android.taskerm", file: "Budgy.prj.xml", download: "/api/phone-form/tasker",
    about: "After each payment a form pops up on the phone. Install Tasker, set it up once with the button here, then scan Sync to phone with the phone's camera. After that Budgy sends the phone its new form by itself when it starts.",
    steps: ["Scan it on the phone (same Wi-Fi) and download Budgy.prj.xml.", "In Tasker, hold the house at the bottom left, then Import Project. Go up to the Download folder and pick the file.", "Press the tick at the top, and allow what Tasker asks for: messages, notifications and accessibility (it notices GPay closing).", "For cash and the rest: add Tasker's Task Shortcut widget and pick Budgy add a spend."] },
  { key: "macrodroid", label: "MacroDroid", store: "com.arlosoft.macrodroid", file: "Budgy.mdr", download: "/api/phone-form/mdr",
    about: "After each payment a form pops up on the phone. Install MacroDroid, set it up once with the button here, then scan Sync to phone with the phone's camera. After that Budgy sends the phone its new form by itself when it starts.",
    steps: ["Scan it on the phone (same Wi-Fi) and download Budgy.mdr.", "Import it in MacroDroid's Export/Import."] },
];

const qrBox = (svg, label) => {
  const code = el("div", { class: "qr", role: "img", "aria-label": label });
  code.innerHTML = svg;   // drawn by Budgy itself (phone._qr)
  return code;
};

// Budgy's own app, from its GitHub: the newest version, as a QR for the phone.
async function installBudgy() {
  const a = await api("GET", "/api/phone-form/app");
  openInfo(`Install Budgy ${a.name}`, qrBox(a.svg, "QR code to download Budgy's app"),
    el("ol", { class: "note steps" },
      el("li", { text: "Scan it on an Android phone. It downloads from Budgy's GitHub." }),
      el("li", { text: "Open the file and allow installs from that browser when Android asks." }),
      el("li", { text: "If Play Protect stops it: More details > Install anyway. Where that is not offered, use Install over Wi-Fi." })),
    el("p", { class: "note", style: "margin-top:12px", text: "After that it updates itself." }),
    el("div", { class: "sheet-extra" }, el("a", { class: "btn small", href: a.url }, icon("download"), "Download here")));
}

// The same app put on the phone from this computer, over its Wireless debugging (budgy/adb.py): for when the
// download is blocked. `typed`: what the phone shows, for one that cannot scan or be heard (Tailscale).
async function installOverWifi(typed, started) {
  const phoneSays = el("div", { class: "phone-wait", role: "status" }), code = el("div"), sheet = $("sheet");
  const steps = [
    "Put the phone and this computer on the same Wi-Fi. Another phone's hotspot works; this phone's own does not.",
    "On the phone, open Settings > About phone and tap Build number 7 times. That turns on Developer options (Android 11 or newer).",
    "In Developer options turn on Wireless debugging, then tap its name to open it.",
    "Tap Pair device with QR code, and scan the code below with the scanner that opens. Not with the camera app: it takes the code for a Wi-Fi network and cannot join it.",
  ];
  let job = started ?? await api("POST", "/api/phone-form/install");
  const { id } = job;
  openPanel("Install over Wi-Fi", !typed && el("ol", { class: "note steps", style: "margin-bottom:16px" }, steps.map((text) => el("li", { text }))), code, phoneSays,
    el("p", { class: "note", style: "margin-top:12px", text: "Budgy turns Wireless debugging off again when it is done. Some bank apps refuse to open while Developer options is on: turn that off yourself." }),
    el("div", { class: "sheet-extra" }, el("button", { type: "button", class: "btn small", onclick: () => typeCode(typed) }, "Type a code instead")),
    el("div", { class: "sheet-actions" }, el("button", { type: "button", class: "btn", onclick: () => sheet.close() }, "Cancel")));
  let drawn = "";
  const open = () => sheet.open && sheet.contains(phoneSays);
  while (open()) {
    if (job.svg !== drawn) code.replaceChildren(...((drawn = job.svg) ? [qrBox(job.svg, "QR code to pair the phone")] : []));
    if (job.state === "done") {
      openInfo("Install over Wi-Fi", bigTick("Installed", "Budgy is open on the phone. Sync to phone comes next"));
      return;
    }
    if (job.state === "failed" || job.state === "stopped") {
      phoneSays.replaceChildren(el("span", { class: "due", text: job.say || "Stopped: another install was started." }),
        el("button", { type: "button", class: "btn small", onclick: () => (typed ? typeCode(typed) : installOverWifi().catch((err) => toast(err.message))) }, "Try again"));
      return;
    }
    phoneSays.replaceChildren(el("span", { class: "spinner", "aria-hidden": "true" }), el("span", { text: job.say }));
    await new Promise((next) => setTimeout(next, 1000));
    job = await api("GET", `/api/phone-form/install?id=${id}`).catch((err) => ({ state: "failed", say: err.message, svg: "" }));
  }
  api("POST", "/api/phone-form/install/stop", { id }).catch(() => {});   // closed before it was done
}

function typeCode(values = {}) {
  openSheet({
    values,
    title: "Install with a code",
    submitLabel: "Install",
    intro: el("p", { class: "note", style: "margin-bottom:16px", text: "For a phone elsewhere on your Tailscale, or one the QR does not reach. On the phone open Wireless debugging and tap Pair device with pairing code. Keep that box open while you type." }),
    fields: [
      { name: "address", label: "Phone's address", placeholder: "100.64.0.7", autofocus: true, hint: "Its Tailscale address (in the Tailscale app), or on the same Wi-Fi the one in the box, before the colon" },
      { name: "code", label: "Pairing code", placeholder: "123456", half: true },
      { name: "pair_port", label: "Port in that box", placeholder: "37123", half: true, tip: "The number after the colon in the pairing box" },
      { name: "port", label: "Port on the page behind it", placeholder: "41235", tip: "Under IP address and port on the Wireless debugging page. It differs from the one in the box" },
    ],
    async onSubmit(v) {
      const job = await api("POST", "/api/phone-form/install", v);
      setTimeout(() => installOverWifi({ ...v, code: "" }, job).catch((err) => toast(err.message)));   // once this sheet has closed
    },
  });
}

// Tasker's project or MacroDroid's macros: a QR downloads the file on the phone over Wi-Fi; Download saves it here.
async function setUpApp(app) {
  const s = await api("GET", `/api/phone-form/setup?file=${app.file}`);
  openInfo(`Set up ${app.label}`, qrBox(s.svg, `QR code to download the ${app.label} setup`),
    el("ol", { class: "note steps" }, app.steps.map((text) => el("li", { text }))),
    el("div", { class: "sheet-extra" }, el("a", { class: "btn small", href: app.download, download: app.file }, icon("download"), "Download here")));
}

// A big tick, inside the sheet that was waiting for it.
const bigTick = (title, about) => el("div", { class: "synced", role: "status" },
  el("span", { class: "synced-mark" }, svgTick()), el("b", { text: title }), el("small", { text: about }));

// The phone form's own tick (phone_form.html's #done), drawn in as it appears.
function svgTick() {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("viewBox", "0 0 24 24");
  s.innerHTML = '<path d="M4 12.5l5.5 5.5L20 7" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" pathLength="1"/>';
  return s;
}

function phoneCard(bot) {
  const get = async (p, copy) => api("GET", `/api/phone-form?who=${p.id}${copy ? "&copy=1" : ""}`);
  const attempt = (work) => async () => {
    try {
      await work();
    } catch (err) {
      toast(err.message);
    }
  };
  const people = state.who ? state.meta.people.filter((p) => String(p.id) === String(state.who)) : state.meta.people;
  // Each phone's Wi-Fi address and how the last send went, filled in once fetched.
  const said = new Map(people.map((p) => [p.id, el("small", { class: "muted", style: "display:block; margin-top:2px" })]));
  let phones = {};
  const sayPhone = (p) => {
    const ph = phones[p.id] ?? {}, last = ph.last;
    said.get(p.id).replaceChildren(
      ph.address ? `Phone at ${ph.address}` : ph.seen ? `Phone last seen at ${ph.seen}` : "Not seen yet: scan Sync to phone on it once",
      last ? ` · last sent ${dateShort(last.at.slice(0, 10))}, ${last.at.slice(11, 16)}: ${last.ok ? "picked up" : "not picked up"}` : "",
      " · ", el("button", { type: "button", class: "link", onclick: () => addressSheet(p) }, ph.address ? "change" : "set a name"));
  };
  const refreshPhones = () => api("GET", "/api/phone-form/phones").then((d) => { phones = d; people.forEach(sayPhone); }).catch(() => {});
  function addressSheet(p) {
    openSheet({
      title: `${p.name}'s phone`,
      submitLabel: "Save",
      values: { address: phones[p.id]?.address ?? "" },
      intro: el("p", { class: "note", style: "margin-bottom:16px", text: `Budgy finds the phone where it last fetched its form${phones[p.id]?.seen ? ` (${phones[p.id].seen})` : ""}, and that follows the phone each time it fetches. A name here is only needed when that is not enough: if the router hands it a new address between fetches.` }),
      fields: [{ name: "address", label: "Name or address (optional)", placeholder: "pixel-7.lan, or a Tailscale name", autofocus: true,
        hint: "A name your router's DNS or Tailscale knows; tried first, then the last-seen address. Empty: the last-seen address only" }],
      async onSubmit(v) {
        await api("PUT", `/api/phone-form/address?who=${p.id}`, v);
        await refreshPhones();
      },
    });
  }
  refreshPhones();
  const rows = (app) => el("div", { class: "key-list" }, people.map((p) => el("div", { class: "key-row" },
      el("div", { class: "row-title" }, `${app.label} on ${p.name}'s phone`, said.get(p.id)),
      el("button", { type: "button", class: "btn small", onclick: attempt(async () => {
        // Sandboxed and without the bot's token: it can be tried, nothing is sent.
        const page = el("iframe", { class: "phone-preview", sandbox: "allow-scripts", title: `${p.name}'s phone form` });
        page.srcdoc = (await get(p)).html;
        openInfo(`${p.name}'s phone form`, page, el("p", { class: "note", style: "margin-top:12px", text: "Only a preview: Save sends nothing here." }));
      }) }, "Preview"),
      el("button", { type: "button", class: "btn small", onclick: attempt(async () => {
        const s = await api("GET", `/api/phone-form/sync?who=${p.id}`);
        const code = qrBox(s.svg, `QR code to sync ${p.name}'s phone form`);
        // Budgy asks the phone to fetch at once (when it knows where it is) and waits; scanning the
        // QR does the same. Either way, the tick shows once the phone has fetched it.
        const status = el("div", { class: "phone-wait", role: "status" });
        const sheet = $("sheet");
        const wait = async () => {
          status.replaceChildren(el("span", { class: "spinner", "aria-hidden": "true" }),
            el("span", { text: phones[p.id]?.seen || phones[p.id]?.address ? `Asking ${p.name}'s phone to update… or scan the code` : app.key === "budgy" ? "Scan the code in Budgy's app on the phone" : "Scan the code on the phone" }));
          code.hidden = false;
          const r = await api("POST", `/api/phone-form/push?who=${p.id}`).catch((err) => ({ ok: false, said: err.message }));
          refreshPhones();
          if (!sheet.open || !sheet.contains(status)) return;   // closed meanwhile
          // MacroDroid or Tasker, still on the phone, answers when Budgy's app does not.
          const wrong = r.ok && app.key === "budgy" && r.by === "other" ? "Tasker or MacroDroid took it, not Budgy's app. Open Budgy on the phone, then try again." : r.ok ? "" : r.said;
          if (!wrong) {
            code.hidden = true;
            status.replaceChildren(bigTick("Synced", `${p.name}'s phone has the latest form`));
          } else {
            status.replaceChildren(el("span", { class: "due", text: wrong }), el("button", { type: "button", class: "btn small", onclick: wait }, "Try again"));
          }
        };
        openInfo(`Sync ${p.name}'s phone`, code, status,
          el("div", { class: "sheet-extra inline" },
            el("button", { type: "button", class: "btn small", onclick: attempt(async () => {
              await navigator.clipboard.writeText(s.scan);   // what the QR says, so it carries the Tailscale address too
              toast("Update link copied");
            }) }, "Copy link"),
            app.key === "macrodroid" && el("button", { type: "button", class: "btn small", onclick: attempt(async () => {
              const page = await get(p, true);
              await navigator.clipboard.writeText(page.html);
              toast(page.token ? "Copied with the bot token" : "Copied without a bot token: save it above first");
            }) }, "Copy HTML")),
          app.key === "macrodroid" && el("p", { class: "note", style: "margin-top:12px", text: "To paste by hand: the Budgy form scene's Web View, HTML. That replaces its loader, so syncs stop until Budgy.mdr is imported again." }));
        wait();
      }) }, "Sync to phone"))));
  const panel = el("div"), about = el("p", { class: "note" }), buttons = el("div", { style: "display:flex; gap:12px" });
  let key = localStorage.getItem("budgy.phoneWith") || "budgy";
  const draw = () => {
    const app = PHONE_APPS.find((a) => a.key === key) || PHONE_APPS[0];
    about.textContent = app.about;
    buttons.replaceChildren(
      app.key === "budgy" ? el("button", { type: "button", class: "btn small", title: "When the download is blocked", onclick: attempt(() => installOverWifi()) }, "Install over Wi-Fi") : "",
      app.install ? el("button", { type: "button", class: "btn small primary", onclick: attempt(app.install) }, "Install")
        : el("a", { class: "btn small", href: `https://play.google.com/store/apps/details?id=${app.store}`, target: "_blank", rel: "noopener" }, "Install"),
      app.file ? el("button", { type: "button", class: "btn small primary", onclick: attempt(() => setUpApp(app)) }, `Set up ${app.label}`) : "");
    panel.replaceChildren(rows(app));
  };
  const picker = el("select", { class: "input select", "aria-label": "App on the phone", style: "width:auto",
    onchange: (e) => { key = e.target.value; localStorage.setItem("budgy.phoneWith", key); draw(); } },
    PHONE_APPS.map((a) => el("option", { value: a.key, text: a.label, selected: a.key === key })));
  draw();
  return foldCard("Automate Phone", { key: "phone" },
    about,
    bot && el("div", { class: "key-list" }, keyRow(bot)),
    el("div", { class: "key-list" }, el("div", { class: "key-row" },
      el("div", { class: "row-title", style: "display:flex; align-items:center; gap:12px" }, "App on the phone", picker), buttons)),
    panel);
}

// ---------- export and import ----------

// The password is the owner's own: Budgy never keeps it, so it is typed twice, with a nudge on
// what makes one they will still remember.
const PASSWORD_HINT = "At least 8 characters you will remember: a pet's name with a date works, like Bholu14Feb2019. Budgy does not keep it and nobody can reset it";
const passwordFields = (show) => [
  { name: "password", label: "Password", type: "password", maxlength: 200, hint: PASSWORD_HINT, show },
  { name: "again", label: "Password again", type: "password", maxlength: 200, show },
];
function checkedPassword(v) {
  if (v.password !== v.again) throw new Error("The two passwords are not the same.");
  return v.password;
}

// Ask for an export (`who`: a person id, or "" for everyone) and save it as a download; its file name.
async function downloadExport(who, password) {
  let res;
  try {
    res = await fetch("/api/export", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ who, password }) });
  } catch {
    throw new Error("Budgy is not running. Start it again, then retry.");
  }
  if (!res.ok) throw new Error((await res.json().catch(() => ({}))).error || "The export could not be made.");
  const name = /filename="([^"]+)"/.exec(res.headers.get("Content-Disposition") || "")?.[1] || "budgy-export.zip";
  const url = URL.createObjectURL(await res.blob());
  el("a", { href: url, download: name }).click();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
  return name;
}

const whoOptions = () => [{ value: "", label: "Everyone" }, ...peopleOptions()];
const holds = (x) => [plural(x.accounts, "account"), plural(x.entries, "entry", "entries"), plural(x.holdings, "holding"),
  plural(x.documents, "document")].join(", ");

function exportSheet(who = "") {
  openSheet({
    title: "Export",
    submitLabel: "Export",
    values: { who: String(who) },
    intro: el("p", { class: "note", style: "margin-bottom:14px", text: "A .zip locked (AES-256) with a password you choose. One person's holds only their accounts and entries, plan, wealth and documents, and brings them back later as a person of their own, here or in another Budgy. Everyone's holds the whole household, like a backup. API keys and the Telegram login are never in it." }),
    fields: [
      { name: "who", label: "Whose", type: "select", options: whoOptions() },
      ...passwordFields(),
    ],
    async onSubmit(v) {
      const name = await downloadExport(v.who, checkedPassword(v));
      toast(`Saved ${name}. Keep its password: without it the file cannot be opened`);
    },
  });
}

// A file is read once to see what it holds; then importChoice says what to do with it.
async function openFile(v) {
  if (!v.file) throw new Error("Choose the export's .zip file.");
  const file = base64(await v.file.arrayBuffer());
  return { file, password: v.password, info: await api("POST", "/api/import/peek", { file, password: v.password }) };
}

async function bringIn({ file, password }, person, name) {
  const r = await api("POST", "/api/import/person", { file, password, person, name });
  await state.refresh();
  toast(`${r.name} added: ${holds(r)}`);
}

function importSheet() {
  openSheet({
    title: "Import",
    submitLabel: "Open",
    intro: el("p", { class: "note", style: "margin-bottom:14px", text: "An export from Budgy, or a backup. Nothing changes until you choose what to do with it." }),
    fields: [
      { name: "file", label: "File", type: "file", accept: ".zip,application/zip" },
      { name: "password", label: "Password", type: "password", maxlength: 200,
        hint: "The one typed when it was exported. For a backup, its recovery key (left empty, this Budgy's own is tried)" },
    ],
    async onSubmit(v) {
      const opened = await openFile(v);
      setTimeout(() => importChoice(opened));
    },
  });
}

// One of the file's people joins as a new person (any file); a household's can instead replace
// everything here, as a restore does.
function importChoice(opened, { addOnly = false, name = "" } = {}) {
  const { info } = opened;
  const household = info.scope === "household";
  const byId = (id) => info.people.find((x) => String(x.id) === String(id)) ?? info.people[0];
  const nameFor = (x) => (x.taken ? "" : x.name);
  const made = info.made ? `, made ${stamp(info.made)}` : "";
  const what = household ? `${info.backup ? "A backup" : "An export of everyone"}${made}` : `An export of ${info.people[0].name}${made}`;
  openSheet({
    title: household ? "Import from a household's file" : `Import ${info.people[0].name}`,
    submitLabel: "Import",
    values: { what: "add", person: String(info.people[0].id), name: name || nameFor(info.people[0]) },
    intro: el("div", { style: "margin-bottom:14px" },
      el("p", { class: "note", text: `${what}.` }),
      info.people.map((x) => el("p", { class: "note", style: "margin:4px 0 0", text: `${x.name}: ${holds(x)}` }))),
    fields: [
      household && !addOnly && { name: "what", label: "Do", type: "seg",
        options: [{ value: "add", label: "Add one person from it" }, { value: "replace", label: "Replace everything here" }],
        hint: (v) => (v.what === "replace" ? "Everything in Budgy becomes what the file holds. What is here now is saved first, as a zip next to the database in the data folder" : null) },
      info.people.length > 1 && { name: "person", label: "Who", type: "select", show: (v) => v.what !== "replace",
        options: info.people.map((x) => ({ value: String(x.id), label: x.name })) },
      { name: "name", label: "Their name here", maxlength: 40, show: (v) => v.what !== "replace",
        hint: (v) => (byId(v.person).taken ? `${byId(v.person).name} is already here: give them another name` : "They join as a person of their own, with everything of theirs") },
    ].filter(Boolean),
    onChange(changed, v, set) {
      if (changed === "person") set("name", nameFor(byId(v.person)));
    },
    async onSubmit(v) {
      if (v.what === "replace") {
        const r = await api("POST", "/api/import/replace", { file: opened.file, password: opened.password });
        toast(`Replaced with ${plural(r.counts.entries, "entry", "entries")}. The old data is in ${r.kept}`);
        return void setTimeout(() => location.reload(), 1500);
      }
      await bringIn(opened, byId(v.person).id, v.name);
    },
  });
}

// Export (whose, then a password) beside Import (a file, then what to do with it).
function transferCard() {
  const pick = el("select", { class: "input select", "aria-label": "Whose things to export" },
    whoOptions().map((o) => el("option", { value: o.value, text: o.label, selected: o.value === String(state.who ?? "") })));
  return card({},
    el("div", { class: "card-head", style: "margin:0" },
      el("h2", { text: "Import / export" }),
      el("span", { class: "note", text: "One person or everyone, as a .zip locked with a password you choose" })),
    el("div", { class: "backup-main" },
      el("div", { class: "backup-side" },
        el("div", { class: "row-title", text: "Export" }),
        el("p", { class: "note", text: "One person's things only, to keep or bring back later; or the whole household" }),
        el("div", { class: "backup-pick" }, pick,
          el("button", { type: "button", class: "btn primary", onclick: () => exportSheet(pick.value) }, "Export"))),
      el("div", { class: "backup-side" },
        el("div", { class: "row-title", text: "Import" }),
        el("p", { class: "note", text: "Someone from an export (or a backup) joins as a new person; a household's file can also replace everything" }),
        el("button", { type: "button", class: "btn", onclick: importSheet }, "Import a file"))));
}

// ---------- backup ----------

// Putting a backup from the folder back: one warning, and the key only for a zip another Budgy made.
function restoreSheet(f) {
  const when = stamp(f.made);
  openSheet({
    title: `Restore the backup of ${when}?`,
    submitLabel: "Yes, replace everything",
    intro: el("div", { style: "margin-bottom:14px" },
      el("p", { class: "note", text: "Everything in Budgy becomes what this backup holds: entries, plan, wealth, documents and voice notes. API keys and the Telegram login stay as they are." }),
      el("p", { class: "form-error", style: "margin:10px 0 0", text: `Everything done in Budgy after ${when} goes. What is here now is saved first, as a zip next to the database in the data folder.` })),
    fields: [
      { name: "key", label: "Recovery key", type: "password", maxlength: 200,
        hint: "Only for a backup another Budgy made, say from the old laptop. Left empty, this Budgy's own key opens it" },
    ],
    async onSubmit(v) {
      const r = await api("POST", "/api/backup/auto/restore", { name: f.name, key: v.key });
      toast(`Restored ${plural(r.counts.entries, "entry", "entries")} from ${when}. The old data is in ${r.kept}`);
      setTimeout(() => location.reload(), 1500);
    },
  });
}

const BACKUP_DUE_DAYS = 30;
const stamp = (iso) => `${dayFull(iso.slice(0, 10))}, ${iso.slice(11, 16)}`;

async function saveAuto(body) {
  try {
    await api("PUT", "/api/backup/auto", body);
    toast("Saved");
  } catch (err) {
    toast(err.message);
  }
  await state.refresh();
}

async function backupNow(e) {
  e.currentTarget.disabled = true;
  try {
    const r = await api("POST", "/api/backup/auto/run");
    toast(`Saved ${r.last_file}`);
  } catch (err) {
    toast(err.message);
  }
  await state.refresh();
}

// The key that locks automatic backups: shown on asking, to be copied somewhere off this laptop.
async function keySheet() {
  const { key } = await api("POST", "/api/backup/key");
  openSheet({
    title: "Recovery key",
    submitLabel: "I have saved it",
    intro: el("div", { style: "margin-bottom:14px" },
      el("p", { class: "note", text: "Automatic backups are locked with this key. Budgy keeps it on this laptop, so they open here without it; anywhere else, or after this laptop is lost, they open only with it. Put it in a password manager or write it down." }),
      el("div", { style: "display:flex; gap:10px; align-items:center; margin-top:14px" },
        el("code", { style: "font-size:17px; letter-spacing:.04em; user-select:all; overflow-wrap:anywhere", text: key }),
        el("button", { type: "button", class: "btn small", onclick: async () => {
          await navigator.clipboard.writeText(key).then(() => toast("Copied"), () => toast("Copy it by hand"));
        } }, "Copy"))),
    fields: [],
    async onSubmit() {
      await saveAuto({ key_saved: true });
    },
  });
}

// The schedule and folder, then Restore and Back up now (the recovery key an icon beside it). Off
// greys out (and disables) everything automatic; the key greys but still opens; Restore stays.
function backupCard(auto, snaps) {
  const lastDay = state.meta.last_backup;
  const days = lastDay ? Math.round((new Date(state.meta.today) - new Date(lastDay)) / 86400000) : null;
  const due = days == null || days > BACKUP_DUE_DAYS;
  const onOff = el("div", { class: "seg switch", role: "radiogroup", "aria-label": "Automatic backups", title: "Automatic backups, checked every hour while Budgy runs" },
    [["", "Off"], ["1", "On"]].map(([value, label]) => el("label", {},
      el("input", { type: "radio", name: "auto-backup", value, checked: auto.on === !!value, onchange: () => saveAuto({ on: !!value }) }),
      el("span", { text: label }))));
  const numberBox = (name, label, max) => el("input", { class: "input", type: "number", min: 1, max, step: 1, value: auto[name],
    "aria-label": label, onchange: (e) => saveAuto({ [name]: e.target.value }) });
  const status = auto.error ? el("p", { class: "form-error", text: auto.error })
    : el("p", { class: "note", text: [
      auto.last_at ? `Last one ${stamp(auto.last_at)}` : "No automatic backup yet",
      auto.on && (auto.due ? "next within the hour while Budgy runs" : `next ${stamp(auto.next_at)}`),
    ].filter(Boolean).join(" · ") });
  const pick = el("select", { class: "input select", "aria-label": "Backup to restore", disabled: !auto.files.length },
    auto.files.length ? auto.files.map((f, i) => el("option", { value: f.name, text: `${stamp(f.made)} · ${sizeText(f.size)}${i ? "" : " · latest"}` }))
      : el("option", { text: "No backups in the folder yet" }));
  const kept = snaps.filter((x) => x.done_at);
  const keyOn = auto.on && !auto.key_saved;

  return card({},
    el("div", { class: "card-head", style: "margin:0" },
      el("h2", { text: "Backup" }),
      el("span", { class: `chip ${due ? "due" : "ok"}`, text: lastDay ? `last ${days === 0 ? "today" : dateFull(lastDay)}` : "never backed up" }),
      el("span", { class: "note", style: "margin-right:auto",
        title: "Everything typed into Budgy: the database (entries, accounts, plan, wealth, bonds, goals), documents and voice notes, locked with the recovery key. API keys and the Telegram login stay out; add them again after restoring.",
        text: "Locked .zips of everything" }),
      el("span", { class: "note", text: "Automatic" }),
      onOff),
    el("fieldset", { class: "auto-part", disabled: !auto.on },
      el("div", { class: "fields backup-settings" },
        field("Every (days)", numberBox("every_days", "Back up every, days", 366), "Checked every hour while Budgy runs", true),
        field("Keep the last", numberBox("keep", "Automatic backups kept", 100), "Older ones in the folder go", true),
        field("Folder", el("input", { class: "input", value: auto.folder, placeholder: auto.default_folder, "aria-label": "Backup folder",
          onchange: (e) => saveAuto({ folder: e.target.value }) }),
          "Empty: the default. A pen drive, or an SMB or SFTP share mounted as a folder (Files app, fstab, rclone mount)"))),
    el("div", { class: "backup-main" },
      el("div", { class: `backup-side${auto.on ? "" : " off"}` },
        el("div", { class: "row-title", text: "Back up" }),
        status,
        el("div", { class: "backup-now" },
          // The recovery key, out of the way but kept: a dot on it until a copy is saved.
          el("button", { type: "button", class: "icon-btn tool", "aria-label": "Recovery key",
            title: auto.key_saved ? "Recovery key (saved): opens these backups on another laptop"
              : "Recovery key: copy it somewhere safe, it opens these backups on another laptop if this one is lost",
            onclick: () => keySheet().catch((err) => toast(err.message)) },
            icon("key"), keyOn ? el("span", { class: "key-dot" }) : null),
          el("button", { type: "button", class: "btn primary", disabled: !auto.on, onclick: backupNow, title: `Into ${auto.path}, without waiting for the schedule` }, "Back up now"))),
      el("div", { class: "backup-side" },
        el("div", { class: "row-title" }, "Restore",
          el("span", { class: "note", text: ` · ${plural(auto.files.length, "backup")} in the folder` })),
        el("p", { class: "note", text: "Budgy goes back to the one picked. What is here now is saved first" }),
        el("div", { class: "backup-pick" }, pick,
          el("button", { type: "button", class: "btn danger", disabled: !auto.files.length,
            onclick: () => restoreSheet(auto.files.find((f) => f.name === pick.value)) }, "Restore")))),
    kept.length > 0 && el("div", { class: "key-list" },
      kept.map((x) => el("div", { class: "key-row" },
        el("div", {},
          el("div", { class: "row-title", text: `Before ${x.label}` }),
          el("p", { class: "note", text: [x.detail, snapWhen(x), `kept until ${dayFull(x.until)}`].filter(Boolean).join(" · ") })),
        el("button", { type: "button", class: "btn small", title: "Budgy as it was then; everything done since goes", onclick: () => goBack(x) }, "Go back")))));
}

// General: the household-wide settings. How Budgy looks, opens and keeps logs, the people, then backup and import / export.
async function general() {
  const { meta } = state;
  const [data, auto, snaps] = await Promise.all([api("GET", "/api/lists"), api("GET", "/api/backup/auto"), api("GET", "/api/snapshots")]);
  const theme = el("div", { class: "seg", role: "radiogroup", "aria-label": "Theme" },
    [["system", "System"], ["light", "Light"], ["dark", "Dark"]].map(([value, label]) =>
      el("label", {},
        el("input", { type: "radio", name: "pref-theme", value, checked: themeMode() === value, onchange: () => setTheme(value) }),
        el("span", { text: label }))));
  const startWho = el("select", { class: "input select", "aria-label": "Open Budgy showing", onchange: (e) => savePref({ start_who: e.target.value }) },
    el("option", { value: "", text: "Everyone", selected: !meta.prefs.start_who }),
    meta.people.map((p) => el("option", { value: p.id, text: p.name, selected: String(p.id) === meta.prefs.start_who })));

  return el("div", { class: "grid" },
    card({ class: "span-7" },
      cardHead("App settings"),
      el("div", { class: "fields" },
        field("Theme", theme, "Kept on this device", true),
        field("Open Budgy showing", startWho, "Who is picked at the top when Budgy opens", true),
        field("Keep voice and model logs (days)", number("voice_keep_days", "Keep voice notes and model logs, days", { min: 1, max: 365, step: 1 }),
          "After a note is dealt with in Review", true),
        field("Keep Review history (days)", number("history_keep_days", "Keep Review history, days", { min: 7, max: 3650, step: 1 }),
          "What was said and what it became. Entries always stay", true))),
    el("div", { class: "span-5" }, peopleCard(data)),
    backupCard(auto, snaps),
    transferCard());
}

// ---------- screen ----------

// Categories: Spending's lists or Wealth's, one sub tab each.
async function categoriesSection() {
  const body = await (sub === "wealth" ? wealthSection() : spendingSection());
  return el("div", {},
    el("div", { class: "seg scroll review-tabs", role: "group", "aria-label": "Categories" },
      [["spending", "Spending"], ["wealth", "Wealth"]].map(([key, label]) =>
        el("button", { type: "button", "aria-pressed": String(key === sub), onclick: () => { open(key); state.refresh(); } }, label))),
    body);
}

async function automationSection() {
  return el("div", { class: "grid" }, ...automationCards(await api("GET", "/api/connections")));
}

const SECTIONS = [
  ["general", "General", general],
  ["categories", "Categories", categoriesSection],
  ["automation", "Automation", automationSection],
  ["reminders", "Reminders", remindersSection],
];

export async function render(host) {
  const current = SECTIONS.find(([key]) => key === section) || SECTIONS[0];
  const body = await current[2](multiPerson());
  host.replaceChildren(
    el("div", { class: "page-head" },
      el("h1", { text: "Preferences" }),
      el("div", { class: "seg scroll", role: "group", "aria-label": "Section" }, SECTIONS.map(([key, label]) =>
        el("button", { type: "button", "aria-pressed": String(key === current[0]), onclick: () => { open(key); state.refresh(); } }, label)))),
    body);
}
