// The usual day: a template of everyday spends and the sheet that fills a missed day from it.

import { $, el, api, state, money, rupees, dayLabel, plural, whoQuery, defaultPerson, peopleOptions, multiPerson, ownedBy } from "./core.js";
import { card, cardHead, addButton, row, openSheet, toast } from "./ui.js";
import { openEntry, payerField, accountField, payerChanged, defaultAccount, categoryOptions, theirCategory } from "./entry.js";

const DAYS = [["all", "Every day"], ["weekdays", "Weekdays"], ["weekends", "Weekends"]];
const daysLabel = (key) => DAYS.find(([k]) => k === key)?.[1].toLowerCase();

// ---------- fill a day ----------

export async function fillDay(day) {
  const items = await api("GET", `/api/usual?day=${day}${whoQuery("&")}`);
  if (!items.length) return openEntry(null, { day });
  const key = (i) => `item${i.id}`;
  const showOwner = multiPerson();
  const { meta } = state;

  const other = el("button", { type: "button", class: "btn small", onclick: () => { $("sheet").close(); openEntry(null, { day }); } },
    "Add income or a transfer instead");
  openSheet({
    title: `Fill in ${dayLabel(day)}`,
    submitLabel: "Save these entries",
    // Items that fit this weekday come filled in; the rest are listed empty, ready to type.
    values: { ...Object.fromEntries(items.map((i) => [key(i), i.applies ? i.amount_paise / 100 : ""])),
      payer: defaultPerson(), account_id: defaultAccount(defaultPerson()) },
    fields: [
      ...items.map((i) => ({
        name: key(i), label: i.label, type: "number", min: 0, half: true,
        placeholder: i.applies ? "" : `usually ${rupees(i.amount_paise)}`,
        hint: [i.category, i.account, showOwner && i.person, !i.applies && `${daysLabel(i.days)} only`].filter(Boolean).join(" · "),
      })),
      // Half width only when it pairs with the last item, so its category and tags always share a row.
      { name: "x_amount", label: "Something else (₹)", type: "number", min: 0, half: items.length % 2 === 1, placeholder: "Optional" },
      { name: "x_category", label: "Its category", type: "select", half: true, show: (v) => v.x_amount !== "",
        options: (v) => categoryOptions({ ...v, kind: "expense" }) },
      { name: "x_tags", label: "Tags", type: "tags", placeholder: "office trip, gift", hint: "Enter picks a suggestion, a comma adds what you typed", half: true, show: (v) => v.x_amount !== "" },
      { ...payerField(), show: (v) => v.x_amount !== "" && multiPerson() },
      { ...accountField(), label: "Paid from", show: (v) => v.x_amount !== "" },
      { name: "x_note", label: "What was it", maxlength: 300, show: (v) => v.x_amount !== "" },
    ],
    onChange: (name, v, set) => payerChanged(name, { ...v, category_id: v.x_category },
      (field, value) => set(field === "category_id" ? "x_category" : field, value)),
    extra: el("div", { class: "sheet-extra" },
      el("p", { class: "note", text: "Change any amount that was different that day, or leave it empty to skip. Each one is saved as its own entry. The list comes from your usual day in Plan." }),
      other),
    async onSubmit(v) {
      const extras = v.x_amount ? [{ amount: v.x_amount, category_id: v.x_category, account_id: v.account_id, note: v.x_note, tags: v.x_tags }] : [];
      const result = await api("POST", "/api/usual/fill", { day, items: items.map((i) => ({ id: i.id, amount: v[key(i)] })), extras });
      await state.refresh();
      toast(`${plural(result.saved, "entry", "entries")} saved for ${dayLabel(day)}, ${rupees(result.total_paise)}`);
    },
  });
}

// ---------- the template, edited in Plan ----------

function usualSheet(item, days = "weekdays") {
  const { meta } = state;
  // Whose it is decides which categories and accounts it can use; inside a person's view, theirs.
  const many = multiPerson();
  const whose = (v) => (many ? v.person_id : defaultPerson());
  openSheet({
    title: item ? `Edit ${item.label}` : "Add to the usual day",
    values: item
      ? { label: item.label, amount: item.amount_paise / 100, category_id: item.category_id, account_id: item.account_id, days: item.days, person_id: item.person_id }
      : { days, person_id: defaultPerson() },
    fields: [
      { name: "label", label: "What is it", placeholder: "Commute to office, lunch, tiffin", maxlength: 40, autofocus: true },
      { name: "amount", label: "Usual amount (₹)", type: "number", min: 0, half: true, hint: "You can change it each time you fill a day" },
      { name: "category_id", label: "Category", type: "select", half: true,
        options: (v) => ownedBy(meta.categories, whose(v)).filter((c) => c.kind === "expense").map((c) => ({ value: String(c.id), label: c.name })) },
      { name: "account_id", label: "Paid from", type: "select", half: true,
        options: (v) => ownedBy(meta.accounts, whose(v)).map((a) => ({ value: String(a.id), label: a.name })) },
      { name: "person_id", label: "Whose", type: "select", half: true, options: peopleOptions(), show: () => many },
      { name: "days", label: "Which days", type: "seg", options: DAYS.map(([value, label]) => ({ value, label })) },
    ],
    onChange(name, v, set) {
      if (name !== "person_id") return;
      set("category_id", theirCategory(v.category_id, v.person_id));
      set("account_id", defaultAccount(v.person_id));
    },
    async onSubmit(v) {
      v = { ...v, person_id: whose(v) };
      if (item) await api("PUT", `/api/usual/${item.id}`, v);
      else await api("POST", "/api/usual", v);
      await state.refresh();
      toast("Usual day saved");
    },
    onDelete: item && (async () => {
      await api("DELETE", `/api/usual/${item.id}`);
      await state.refresh();
      toast("Removed from the usual day");
    }),
    deleteLabel: "Remove",
  });
}

// Which list the card shows: every-day items, weekday-only or weekend-only. Remembered in this browser.
const TAB = "budgy.usualTab";
let tab = (() => { try { return localStorage.getItem(TAB) || "weekdays"; } catch { return "weekdays"; } })();

export async function usualCard(attrs = {}) {
  const items = await api("GET", `/api/usual${whoQuery()}`);
  const showOwner = multiPerson();
  if (!DAYS.some(([k]) => k === tab)) tab = "weekdays";
  const sum = (list) => list.reduce((s, i) => s + i.amount_paise, 0);
  const daily = sum(items.filter((i) => i.days === "all"));
  const note = el("p", { class: "note" });
  const list = el("div", { class: "rows", style: "margin-top:8px" });

  const show = () => {
    for (const b of tabs.children) b.setAttribute("aria-pressed", String(b.dataset.tab === tab));
    const mine = items.filter((i) => i.days === tab);
    const own = sum(mine);
    note.textContent = !items.length
      ? "List what you spend on most days (commute, lunch, tiffin). A missed day can then be filled in one tap."
      : tab === "all"
        ? (mine.length ? `${rupees(own)} every day, weekday or weekend. A missed day on Home is filled from these, one entry per line.`
          : "Nothing for every day yet. Add what happens whatever the day (tiffin, dinner).")
        : `${mine.length ? `${rupees(own)} on top of the every-day ${rupees(daily)}` : `Nothing just for ${tab} yet, only the every-day ${rupees(daily)}`}: `
          + `about ${rupees(daily + own)} on a ${tab === "weekdays" ? "working day" : "weekend day"}.`;
    list.replaceChildren(...mine.map((i) => row({
      title: i.label,
      sub: [i.category, ` · ${i.account}`, showOwner && ` · ${i.person}`],
      amount: money(i.amount_paise),
      onclick: () => usualSheet(i), label: `Edit ${i.label}, ${money(i.amount_paise)}`,
    })));
  };
  const tabs = el("div", { class: "seg small", role: "group", "aria-label": "Which days" },
    DAYS.map(([key, label]) => el("button", { type: "button", "data-tab": key, onclick: () => {
      tab = key;
      try { localStorage.setItem(TAB, key); } catch { /* not kept */ }
      show();
    } }, label)));
  show();
  return card(attrs,
    cardHead("A usual day", addButton("Add", () => usualSheet(null, tab))),
    items.length ? tabs : null,
    note,
    list);
}
