// Spend > Review > Bank statement: drop the PDF and merge it like a branch. The server pairs its
// rows with the account's entries (budgy/statement.py); here they make one table in date order, yours
// beside the bank's, a side left blank when only the other has it. Two dates never share a line
// (unless you pair them). Where the two differ the bank's is taken until you say otherwise.
// Every choice is sent as it is made (PUT /api/statements/:id) and the review drawn again from the
// answer, so leaving halfway loses nothing. Nothing in Spend changes until Merge. Below, past merges.

import { el, api, icon, state, base64, money, plural, dateShort, dateFull, dayLabel, dayFull, defaultPerson, ownedBy, mine, multiPerson } from "./core.js";
import { card, cardHead, openSheet, openInfo, toast, patch, wide } from "./ui.js";
import { entryParts } from "./entry.js";
import { entryLink } from "./sync.js";
import { owedSheet } from "./spend.js";
import { goBack, snapWhen } from "./snapshots.js";

const MAX_BYTES = 15 * 1024 * 1024;
const btn = (label, onclick, cls = "") => el("button", { type: "button", class: `btn small ${cls}`, onclick }, label);
const period = (s) => `${dateShort(s.first)} to ${dateFull(s.last)}`;
const account = (id) => state.meta.accounts.find((a) => String(a.id) === String(id));
const category = (id) => state.meta.categories.find((c) => String(c.id) === String(id));

// What money out, and money in, can have been.
const OUT = [["expense", "Spent"], ["transfer", "Moved to another account"], ["lent", "Lent to someone"],
  ["returned", "Paid back to someone"], ["to_wealth", "Put into an investment or savings"]];
const IN = [["income", "Received"], ["transfer", "Moved from another account"], ["repaid", "Someone paid you back"],
  ["borrowed", "Borrowed from someone"], ["from_wealth", "Back from an investment or savings"]];
const DEBT = ["lent", "repaid", "borrowed", "returned"];
const hasCategory = (kind) => kind === "expense" || kind === "income";

// A form's entry is ready to add once it says what it was.
const complete = (e) => (hasCategory(e.kind) ? Boolean(e.category_id) : DEBT.includes(e.kind) ? Boolean(e.person)
  : e.kind === "transfer" ? Boolean(e.account_id && e.to_account_id) : true);

// An entry still to be made, in a few words.
function describe(e, r) {
  const other = r.amount_paise < 0 ? e.to_account_id : e.account_id;
  const what = { transfer: `Moved ${r.amount_paise < 0 ? "to" : "from"} ${account(other)?.name ?? "?"}`, lent: `Lent to ${e.person}`,
    returned: `Paid back ${e.person}`, repaid: `${e.person} paid back`, borrowed: `Borrowed from ${e.person}`,
    to_wealth: "Invested", from_wealth: "Back from investments" }[e.kind] ?? category(e.category_id)?.name ?? "no category yet";
  return [what, e.note !== what && e.note].filter(Boolean).join(" · ");
}

const entryLine = (t) => {
  const p = entryParts(t);
  return [p.title, t.note && !p.title.includes(t.note) && t.note].filter(Boolean).join(" · ");
};

export function statementView() {
  const host = el("div", {}, el("p", { class: "empty", text: "Loading…" }));
  api("GET", "/api/statements").then((d) => {
    host.replaceChildren(el("div", { class: "grid" },
      d.open ? reviewCards(d.open) : dropCard(d),
      d.history.length ? card({}, cardHead("Past statements", !d.open && undoButton(d.snapshot)), historyTable(d.history)) : null));
  }).catch((err) => host.replaceChildren(el("p", { class: "card empty", role: "alert", text: err.message })));
  return host;
}

// Small, in the corner of Past statements: Budgy as it was before the last statement, for a week after its merge.
const undoButton = (snap) => snap && el("button", { type: "button", class: "icon-btn small",
  title: `Go back to before the last statement (${snap.detail}), as Budgy was on ${snapWhen(snap)}. Kept until ${dayFull(snap.until)}`,
  "aria-label": "Go back to before the last statement", onclick: () => goBack(snap) }, icon("reset"));

// ---------- dropping a statement ----------

function dropCard(d) {
  const accounts = mine(state.meta.accounts).filter((a) => a.kind !== "cash");
  const person = state.meta.people.find((p) => String(p.id) === defaultPerson());
  const start = [d.last_account_id, person?.default_account_id].find((id) => accounts.some((a) => a.id === id))
    ?? accounts.find((a) => a.kind === "bank")?.id;
  const which = el("select", { class: "input select", "aria-label": "Which account it is for" }, accounts.map((a) =>
    el("option", { value: a.id, selected: a.id === start, text: multiPerson() && a.person ? `${a.name} · ${a.person}` : a.name })));
  const status = el("p", { class: "note", role: "status", hidden: true });
  const password = el("input", { class: "input", type: "password", autocomplete: "off", placeholder: "PDF password", "aria-label": "PDF password" });
  const unlock = el("form", { class: "statement-unlock", hidden: true, onsubmit: (e) => { e.preventDefault(); send(); } },
    password, el("button", { type: "submit", class: "btn small primary" }, "Open it"));
  const chooser = el("input", { type: "file", accept: ".pdf,application/pdf", hidden: true, onchange: () => { take(chooser.files[0]); chooser.value = ""; } });
  const drop = el("button", { type: "button", class: "bill-drop statement-drop", onclick: () => chooser.click() },
    el("b", { text: "Drop the latest statement here" }), el("span", { text: "or click to choose the PDF" }));
  let file = null;

  const say = (text, wrong = false) => {
    status.hidden = !text;
    status.textContent = text;
    status.className = wrong ? "form-error" : "note";
  };
  function take(f) {
    if (!f) return;
    if (!f.name.toLowerCase().endsWith(".pdf")) return say("Drop the statement as a PDF.", true);
    if (f.size > MAX_BYTES) return say("That PDF is over 15 MB; a statement is far smaller.", true);
    file = f;
    password.value = "";
    unlock.hidden = true;
    send();
  }
  async function send() {
    if (!which.value) return say("Add the account in Plan first.", true);
    drop.disabled = true;
    say(`Reading ${file.name}…`);
    try {
      const r = await api("POST", "/api/statements", { file: base64(await file.arrayBuffer()), name: file.name,
        account_id: which.value, password: password.value });
      if (!r.locked) return await state.refresh();
      unlock.hidden = false;
      say(r.wrong ? "That password did not open it. Try again." : `${file.name} is locked. Type the password the bank gave for it.`, r.wrong);
      password.focus();
    } catch (err) {
      say(err.message, true);
    } finally {
      drop.disabled = false;
    }
  }

  const waiting = state.meta.sync_waiting.count;
  const node = card({},
    cardHead("Match a bank statement", el("label", { class: "statement-for" }, "For", which)),
    drop, chooser, unlock, status,
    waiting > 0 && el("p", { class: "note wait", text: `${plural(waiting, "note")} from Telegram still ${waiting === 1 ? "waits" : "wait"} to be approved. Do those first, or the bank's rows for them will look new.` }),
    el("p", { class: "note", text: "SBI's account statement PDF. It is read on this computer and sent nowhere; the PDF is kept in Documents. Overlapping an earlier statement is fine: rows merged before are left out. Nothing in Spend changes until you press Merge." }));
  node.addEventListener("dragover", (e) => {
    if (!e.dataTransfer?.types.includes("Files")) return;
    e.preventDefault();
    drop.classList.add("over");
  });
  node.addEventListener("dragleave", (e) => { if (!node.contains(e.relatedTarget)) drop.classList.remove("over"); });
  node.addEventListener("drop", (e) => {
    drop.classList.remove("over");
    if (!e.dataTransfer?.files.length) return;
    e.preventDefault();
    take(e.dataTransfer.files[0]);
  });
  return node;
}

// ---------- the open review ----------

function reviewCards(first) {
  let s = first;
  const own = () => ownedBy(state.meta.categories, s.person_id);
  let queue = Promise.resolve();
  // One change after another, each drawn from the server's answer. Throws to the sheet it came from.
  const send = (change) => {
    const run = queue.then(() => api("PUT", `/api/statements/${s.id}`, change)).then((r) => { s = r; draw(); });
    queue = run.catch(() => {});
    return run;
  };
  const choose = (r, choice) => send({ rows: { [r.id]: choice } }).catch((err) => toast(err.message));
  const chooseEntry = (t, choice) => send({ entries: { [t.id]: choice } }).catch((err) => { toast(err.message); draw(true); });

  // ---------- sheets ----------

  // What a bank row was. The amount and account are the bank's; `t` is the entry being changed, if any.
  function rowSheet(r, t) {
    const out = r.amount_paise < 0;
    const e = t ? { ...t, person: t.person ?? "" } : r.choice?.do === "add" ? r.choice.entry : r.fill.entry;
    const kinds = out ? OUT : IN;
    const line = r.fill.entry.income_id;
    const others = state.meta.accounts.filter((a) => a.id !== s.account_id);
    openSheet({
      title: t ? "Change your entry" : "What was this?",
      submitLabel: t ? "Use this" : "Add it like this",
      intro: el("p", { class: "note", style: "margin-bottom:16px", text: `${money(Math.abs(r.amount_paise))} ${out ? "left" : "came into"} ${s.account} on ${dateShort(r.day)}. ${r.text}` }),
      values: { kind: e.kind, category_id: e.category_id ?? "", other: (out ? e.to_account_id : e.account_id) ?? "", person: e.person ?? "",
        day: t ? r.day : e.day, note: e.note ?? "", tags: (e.tags ?? []).join(", "), line: r.choice?.do === "add" && !e.income_id ? "" : line ?? "" },
      fields: [
        { name: "kind", label: "What was it", type: "select", options: kinds.map(([value, label]) => ({ value, label })),
          hint: (v) => (v.kind.endsWith("_wealth") ? "Neither spending nor income. The value in Wealth is not changed by this." : null) },
        { name: "category_id", label: "Category", type: "select", show: (v) => hasCategory(v.kind), autofocus: true,
          options: (v) => [{ value: "", label: "Choose…" }, ...own().filter((c) => c.kind === v.kind).map((c) => ({ value: String(c.id), label: c.name }))] },
        line && { name: "line", label: "Counts as", type: "select", show: (v) => v.kind === "income",
          options: [{ value: String(line), label: `${r.fill.entry.note} for this month, in Plan` }, { value: "", label: "Other income" }] },
        { name: "other", label: out ? "Moved to" : "Moved from", type: "select", show: (v) => v.kind === "transfer",
          options: [{ value: "", label: "Choose…" }, ...others.map((a) => ({ value: String(a.id), label: a.person && a.person_id !== s.person_id ? `${a.name} · ${a.person}` : a.name }))] },
        { name: "person", label: "Who", type: "name", placeholder: "Their name", show: (v) => DEBT.includes(v.kind) },
        { name: "day", label: "Date", type: "date" },
        { name: "note", label: "Note", maxlength: 300 },
        { name: "tags", label: "Tags", type: "tags", show: (v) => hasCategory(v.kind) },
      ].filter(Boolean),
      extra: out && !t && el("p", { class: "note", style: "margin-top:12px", text: "Paid for someone else too? Add the split in Spend instead; it pairs up with this row by itself." }),
      onSubmit: (v) => {
        const ends = v.kind !== "transfer" ? [s.account_id, null] : out ? [s.account_id, v.other] : [v.other, s.account_id];
        const entry = { kind: v.kind, amount: Math.abs(r.amount_paise) / 100, day: v.day, account_id: ends[0], to_account_id: ends[1],
          category_id: v.category_id, person: v.person, note: v.note, tags: v.tags, income_id: v.line || null };
        return send({ rows: { [r.id]: t ? { do: "edit", entries: [t.id], entry } : { do: "add", entry } } });
      },
    });
  }

  function linkSheet(r) {
    const out = r.amount_paise < 0;
    const off = (t) => Math.abs(t.amount_paise - Math.abs(r.amount_paise)) + 100 * Math.abs(new Date(t.day) - new Date(r.day)) / 86400000;
    const could = s.only.filter((t) => ["income", "repaid", "borrowed", "from_wealth"].includes(t.kind) !== out || t.kind === "transfer")
      .sort((a, b) => off(a) - off(b));
    if (!could.length) return toast("Every entry on this account is already paired with a row.");
    openSheet({
      title: "Which entry is this?",
      submitLabel: "Pair them",
      intro: el("p", { class: "note", style: "margin-bottom:16px", text: `${r.payee}, ${money(Math.abs(r.amount_paise))} on ${dateShort(r.day)}.` }),
      values: { entry: String(could[0].id), figures: "bank" },
      fields: [
        { name: "entry", label: "Your entry", type: "select", options: could.map((t) => ({ value: String(t.id), label: `${money(t.amount_paise)} · ${dateShort(t.day)} · ${entryLine(t)}` })) },
        { name: "figures", label: "Amount and date", type: "seg", options: [{ value: "bank", label: "Use the bank's" }, { value: "mine", label: "Keep mine" }] },
      ],
      onSubmit: (v) => send({ rows: { [r.id]: { do: v.figures, entries: [Number(v.entry)] } } }),
    });
  }

  function mergeSheet() {
    const did = (what) => s.rows.filter((r) => what.includes(r.choice.do)).length;
    const left = (what) => s.only.filter((t) => t.choice.do === what).length;
    const inWealth = s.rows.filter((r) => r.choice.do === "bank" && ["bond", "holding"].includes(r.entries[0].source)).length;
    const lines = [[did(["mine"]), "already right"], [did(["bank", "edit"]), `changed to match the bank${inWealth ? `, ${inWealth} of them in Wealth too` : ""}`], [did(["add", "bond"]), "added"],
      [did(["skip"]), "left out"], [left("move"), "moved to another account"], [left("delete"), "deleted"], [left("keep"), "only in Budgy, kept as they are"]].filter(([n]) => n);
    const gap = s.closing_paise - s.after_paise;
    openSheet({
      title: "Merge into Spend",
      submitLabel: "Merge",
      intro: el("ul", { class: "merge-list" }, lines.map(([n, what]) => el("li", {}, el("b", { text: n }), ` ${what}`))),
      values: { fix: "yes" },
      fields: gap && !s.newer ? [{ name: "fix", label: `${s.account} on ${dateFull(s.last)}`, type: "seg",
        options: [{ value: "yes", label: `Bank's ${money(s.closing_paise)}` }, { value: "no", label: `Leave ${money(s.after_paise)}` }],
        hint: (v) => (v.fix === "yes" ? `Moves the account's starting balance by ${money(Math.abs(gap))} ${gap < 0 ? "down" : "up"}; no entry is made for it.` : `Stays ${money(Math.abs(gap))} ${gap < 0 ? "above" : "below"} the bank.`) }] : [],
      async onSubmit(v) {
        await api("POST", `/api/statements/${s.id}/merge`, { fix_balance: v.fix !== "no" });
        await state.refresh();
        toast("Statement merged");
      },
    });
  }

  // ---------- rows ----------

  const outcome = (r) => {
    const c = r.choice;
    if (c.do === "mine") return r.state === "matched" ? "The same" : "Keeping yours";
    if (c.do === "bank") return ["Taking the bank's", r.entries[0].source === "bond" ? "corrects the bond too" : r.entries[0].source === "holding" && "corrects it in Wealth too"].filter(Boolean).join("; ");
    if (c.do === "edit") return `Changing yours to ${describe(c.entry, r)}`;
    if (c.do === "bond") return `New entry: what ${r.fill.bond?.name ?? "the bond"} cost`;
    if (c.do === "skip") return "Leaving it out";
    return `New entry: ${describe(c.entry, r)}`;
  };
  const undo = (r) => btn("Undo", () => choose(r, null));
  const tick = (cls = "") => el("span", { class: `merge-tick ${cls}`, "aria-hidden": "true" }, !cls && icon("check"));
  const mark = (differs, text) => el("span", { class: differs ? "differs" : "", text });
  const blank = (cls, text) => el("div", { class: `side ${cls} blank` }, el("span", { class: "side-what", text }));
  const side = (cls, name, title, amount, ...more) => el("div", { class: `side ${cls}` },
    el("span", { class: "side-what", title, text: name }), el("b", {}, amount), more.some(Boolean) && el("small", {}, more));
  // Money in is told by its plus.
  const signed = (paise) => `${paise > 0 ? "+" : ""}${money(Math.abs(paise))}`;

  function line(cls, day, first, mark_, ...cells) {
    return el("div", { class: `match ${cls} ${first ? "first" : ""}` },
      el("span", { class: "match-day" }, el("span", { class: first ? "" : "visually-hidden", text: dayLabel(day) })), mark_, cells);
  }

  // A bank row, with your entry beside it when there is one.
  function bankLine(r, first) {
    const ts = r.entries, total = ts.reduce((sum, t) => sum + t.amount_paise, 0), amount = Math.abs(r.amount_paise);
    const shared = ts.length ? s.rows.filter((o) => o.entries.some((t) => t.id === ts[0].id)).length : 0;
    const off = r.state === "conflict" && total !== amount;
    const elsewhere = r.why === "account" || ts.some((t) => t.account_id !== s.account_id && t.to_account_id !== s.account_id);
    const day = ts[0] && ts[0].day !== r.day;
    const yours = ts.length
      ? side("mine", ts.map(entryLine).join(" + "), ts.map(entryLine).join(" + "), mark(off, signed(Math.sign(r.amount_paise) * total)),
        day && mark(true, dateShort(ts[0].day)), elsewhere && mark(true, ts[0].account), shared > 1 && `one entry for ${shared} payments`)
      : blank("mine", "Not in Budgy");
    const picked = r.choice?.do;
    const settled = r.choice && !r.overpaid;
    return line([r.state, settled ? "done" : "open", picked && `took-${picked}`].filter(Boolean).join(" "), r.day, first, tick(settled ? "" : "open"),
      yours, side("bank", r.payee, r.text, mark(off, signed(r.amount_paise))), said(rowStatus(r)),
      el("div", { class: "match-act" }, ts.length ? pairActions(r) : newActions(r)));
  }

  function pairActions(r) {
    const ids = r.entries.map((t) => t.id), picked = r.choice?.do;
    const addIt = () => (complete(r.fill.entry) ? choose(r, { do: "add", entry: r.fill.entry }) : rowSheet(r));
    if (r.state === "matched" && !r.chosen) return [btn("Not the same", addIt, "quiet")];
    if (r.state === "matched") return [undo(r)];
    const pick = (key, label, onclick, hint) => el("button", { type: "button", class: "btn small", "aria-pressed": String(picked === key), title: hint, onclick }, label);
    const typed = r.entries.length === 1 && !["bond", "holding"].includes(r.entries[0].source);
    return [
      r.overpaid && btn("Money owed", () => owedSheet(r.overpaid.person), "primary"),
      !r.stuck && pick("bank", "Use bank's", () => choose(r, { do: "bank", entries: ids }), "Same payment; take the bank's amount, date and account"),
      pick("mine", "Keep mine", () => choose(r, { do: "mine", entries: ids }), "Same payment; leave my entry as it is"),
      typed && pick("edit", "Edit", () => rowSheet(r, r.entries[0]), "Same payment; take the bank's amount and change the rest"),
      pick("add", "Keep both", addIt, "Two different payments; keep mine and add the bank's"),
      // Back to the bank's is one of the buttons; an entry of another day was paired by hand, so that can be undone.
      r.chosen && (picked !== "bank" || r.entries[0].day !== r.day) && undo(r)];
  }

  function newActions(r) {
    const e = r.choice?.do === "add" ? r.choice.entry : r.fill.entry;
    const spend = e.kind === "expense" && !["skip", "bond"].includes(r.choice?.do) && !r.fill.bond;
    const set = (entry) => choose(r, { do: "add", entry });
    const near = nearOf(r);
    return [
      r.overpaid && btn("Money owed", () => owedSheet(r.overpaid.person), "primary"),
      near && btn(`Same as ${dateShort(near.day)}`, () => choose(r, { do: "bank", entries: [near.id] })),
      near && complete(e) && btn("Add it", () => set(e)),
      spend && !(near && complete(e)) && el("select", { class: "input select small", "aria-label": `Category for ${r.payee}`, onchange: (ev) => set({ ...e, category_id: ev.target.value }) },
        !e.category_id && el("option", { value: "", text: "Category…" }),
        own().filter((c) => c.kind === "expense").map((c) => el("option", { value: c.id, selected: String(c.id) === String(e.category_id), text: c.name }))),
      !r.choice && !spend && !near && complete(e) && btn(`Add as ${describe(e, r)}`, () => set(e), "primary"),
      r.choice?.do !== "skip" && btn(spend ? "More" : "Change", () => rowSheet(r)),
      !r.chosen && !near && btn("Pair", () => linkSheet(r)),
      r.chosen ? undo(r) : btn("Leave out", () => choose(r, { do: "skip" }))];
  }

  // Where a line stands, in its own column: pending (waits for you), same (both agree), changed
  // (settled, but not as the two had it: the bank's taken, yours kept, added, left out, moved,
  // deleted) or only (only in Budgy, kept). The Show filter goes by it.
  const nearOf = (r) => !r.choice && !r.entries.length && s.only.find((t) => t.id === r.near);
  function rowStatus(r) {
    const near = nearOf(r);
    if (r.overpaid) return { tone: "pending", text: r.overpaid.said, title: r.overpaid.why };
    if (!r.choice) {
      return { tone: "pending", text: near ? `Same as ${entryLine(near)} on ${dateShort(near.day)}?`
        : r.entries.length ? r.stuck || "Same payment, or one from each account?" : r.fill.why };
    }
    const same = r.state === "matched" && r.choice.do === "mine";
    return { tone: same ? "same" : "changed", text: outcome(r), title: !r.chosen && !r.entries.length ? r.fill.why : null };
  }
  function onlyStatus(t) {
    const c = t.choice;
    if (t.source === "bond") return { tone: "only", text: "Kept: made by a bond" };
    if (c.do === "move") return { tone: "changed", text: `Moving it to ${account(c.account_id)?.name ?? "another account"}` };
    if (c.do === "delete") return { tone: "changed", text: t.source === "holding" ? "Deleting it; Wealth keeps its value" : "Deleting it" };
    return { tone: "only", text: "Only in Budgy, kept" };
  }
  const said = ({ tone, text, title }) => el("span", { class: `match-said ${tone}`, title, text });

  const moveTo = () => state.meta.accounts.filter((a) => a.person_id === s.person_id && a.id !== s.account_id);
  const movable = (t) => t.kind !== "transfer" && !["bond", "holding"].includes(t.source);
  const asChoice = (v) => (v.startsWith("move:") ? { do: "move", account_id: Number(v.slice(5)) } : { do: v });
  // An entry of yours the bank does not have.
  function onlyLine(t, first) {
    const now = t.choice.do === "move" ? `move:${t.choice.account_id}` : t.choice.do;
    const into = ["income", "repaid", "borrowed", "from_wealth"].includes(t.kind) || t.to_account_id === s.account_id;
    return line(`only ${t.choice.do === "keep" ? "" : `done took-${t.choice.do}`}`, t.day, first, t.choice.do === "keep" ? tick("same") : tick(),
      side("mine", entryLine(t), entryLine(t), signed(into ? t.amount_paise : -t.amount_paise),
        t.twin && el("span", { class: "chip due", title: "Same day, amount, category and note as another entry", text: "entered twice?" })),
      blank("bank", "Not at the bank"), said(onlyStatus(t)),
      el("div", { class: "match-act" }, t.source !== "bond" && el("select", { class: "input select small", "aria-label": `What to do with ${entryLine(t)}`, onchange: (ev) => chooseEntry(t, asChoice(ev.target.value)) },
          [["keep", "Keep as it is"], ...(movable(t) ? moveTo().map((a) => [`move:${a.id}`, `It was ${a.name}`]) : []),
            ["delete", t.source === "holding" ? "Delete, keep Wealth's value" : "Delete"]]
            .map(([value, text]) => el("option", { value, text, selected: value === now })))));
  }

  // ---------- the cards ----------

  const bar = el("div", { class: "card merge-bar" });
  // What to show: every line, or one kind of standing (pending, cleared, ...). Kept for the session.
  let show = sessionStorage.getItem("budgy.statementShow") || "all";
  const shown = el("select", { class: "input select small", "aria-label": "Which lines to show", onchange: () => {
    show = shown.value;
    sessionStorage.setItem("budgy.statementShow", show);
    draw();
  } });
  // Only in Budgy, shown: one choice for all of them.
  const toAll = el("select", { class: "input select small", "aria-label": "Set every entry the bank does not have", onchange: () => {
    const c = asChoice(toAll.value);
    const entries = Object.fromEntries(s.only.filter((t) => (c.do === "move" ? movable(t) : t.source !== "bond")).map((t) => [t.id, c]));
    send({ entries }).catch((err) => toast(err.message)).finally(() => { toAll.value = ""; });
  } }, el("option", { value: "", text: "Set all of them…" }), el("option", { value: "keep", text: "Keep as they are" }),
    moveTo().map((a) => el("option", { value: `move:${a.id}`, text: `They were ${a.name}` })));
  const lines = el("div", { class: "matches" });
  const nothing = el("p", { class: "empty", hidden: true });
  const table = card({}, cardHead("Day by day", toAll, el("label", { class: "statement-for" }, "Show", shown)),
    el("p", { class: "note", text: "Where the two differ the bank's is used until you pick otherwise. What the bank does not have, often cash or a wallet, stays unless you say so. The ? at the top says what every button does." }),
    el("div", { class: "match head" }, el("span", { text: "Date" }), el("span"), el("span", { text: "Budgy" }), el("span", { text: "Bank" }),
      el("span", { text: "Status" }), el("span")),
    lines, nothing);

  // To the first row still waiting for a word, below the bar.
  function nextOpen() {
    if (!["all", "pending"].includes(show)) {
      show = "pending";
      sessionStorage.setItem("budgy.statementShow", show);
      draw();
    }
    const row = lines.querySelector(".match.open");
    row?.scrollIntoView({ block: "center", behavior: "smooth" });
    row?.querySelector(".match-act :is(button, select)")?.focus({ preventScroll: true });
  }

  function draw(again = false) {
    const active = document.activeElement?.closest?.("[data-key]")?.dataset.key;
    const n = again ? Math.random() : 0;   // a refused choice: put its dropdown back
    const resolved = s.rows.length - s.unresolved;
    bar.replaceChildren(
      el("div", { class: "merge-head" },
        el("div", { class: "merge-title" }, el("h2", { text: `${s.account} · ${period(s)}` }),
          el("small", { text: [plural(s.rows.length, "payment"), s.seen && `${s.seen} more merged before`].filter(Boolean).join(", ") })),
        el("dl", { class: "merge-sums" }, [["Budgy now", s.now_paise], ["After merge", s.after_paise], ["Bank", s.closing_paise]].map(([k, v]) =>
          el("div", {}, el("dt", { text: k }), el("dd", { class: k === "After merge" && v === s.closing_paise ? "up" : "", text: money(v) })))),
        btn("Discard", discard),
        s.unresolved ? el("button", { type: "button", class: "btn", title: "Go to the next one", onclick: nextOpen }, `${s.unresolved} to resolve`)
          : el("button", { type: "button", class: "btn primary", onclick: mergeSheet }, "Merge"),
        el("button", { type: "button", class: "icon-btn", title: "What is what", "aria-label": "What every button does", onclick: helpSheet }, icon("help"))),
      el("div", { class: "merge-progress", role: "progressbar", "aria-label": "Resolved", "aria-valuemin": 0, "aria-valuemax": s.rows.length, "aria-valuenow": resolved },
        el("i", { style: `width:${(resolved / s.rows.length) * 100}%` })));

    // By date; on a day, the bank's rows in its own order, then what only Budgy has.
    const every = [...s.rows.map((r) => ({ key: `r${r.id}`, day: r.day, data: r, build: bankLine, tone: rowStatus(r).tone })),
      ...s.only.map((t) => ({ key: `t${t.id}`, day: t.day, data: t, build: onlyLine, tone: onlyStatus(t).tone, only: true }))]
      .sort((a, b) => a.day.localeCompare(b.day));
    if (!SHOW.some(([k]) => k === show)) show = "all";
    shown.replaceChildren(...SHOW.map(([value, label, test]) =>
      el("option", { value, selected: value === show, text: `${label} (${every.filter(test).length})` })));
    const all = every.filter(SHOW.find(([k]) => k === show)[2]);
    toAll.hidden = show !== "only" || !all.length;
    nothing.hidden = all.length > 0;
    nothing.textContent = show === "pending" ? "Nothing waits for you: Merge when ready." : "No lines of this kind.";
    patch(lines, all.map(({ key, day, data, build }, i) => {
      const first = day !== all[i - 1]?.day;
      return [key, JSON.stringify([data, first, n]), () => build(data, first)];
    }));
    if (active && !document.activeElement?.closest?.("[data-key]")) {
      document.querySelector(`[data-key="${active}"] .match-act :is(button, select)`)?.focus({ preventScroll: true });
    }
  }

  let armed = false;
  async function discard(e) {
    if (!armed) {
      armed = true;
      e.currentTarget.textContent = "Discard the review?";
      return;
    }
    try {
      await api("DELETE", `/api/statements/${s.id}`);
      await state.refresh();
      toast("Review and its PDF discarded; nothing in Spend changed");
    } catch (err) {
      toast(err.message);
    }
  }

  draw();
  return [bar, table];
}

// The Show filter: every line, or those of one standing (`rowStatus` / `onlyStatus`).
const SHOW = [["all", "Everything", () => true], ["pending", "Pending", (x) => x.tone === "pending"],
  ["same", "Cleared, the same", (x) => x.tone === "same"], ["changed", "Cleared with a difference", (x) => x.tone === "changed"],
  ["only", "Only in Budgy", (x) => x.only]];

// What is what on this page, from the ? in the bar.
function helpSheet() {
  const key = (label, cls = "") => el("span", { class: `btn small help-key ${cls}`, "aria-hidden": "true" }, label);
  const group = (title, rows) => [el("p", { class: "label help-head", text: title }),
    el("dl", { class: "help-list" }, rows.flatMap(([k, text]) => [el("dt", {}, k), el("dd", { text })]))];
  openInfo("Matching a statement: what is what",
    el("p", { class: "note", text: "Each line is one payment: your entry on the left (Budgy), the bank's row beside it, then where it stands and what you can do. Nothing in Spend changes until Merge." }),
    group("Reading a line", [
      [el("span", { class: "merge-tick open" }), "Pending: it waits for a word from you."],
      [el("span", { class: "merge-tick" }, icon("check")), "Cleared: settled, by Budgy or by you."],
      [el("span", { class: "differs", text: "₹150" }), "Where the two differ: amount, day or account."],
      [el("span", { class: "help-fade", text: "Faded side" }), "The side that will not be used."],
    ]),
    group("Status, and what Show picks", [
      [el("span", { class: "match-said pending", text: "Pending" }), "Say what it was before you can merge."],
      [el("span", { class: "match-said same", text: "Cleared, the same" }), "Both sides agree; nothing changes."],
      [el("span", { class: "match-said changed", text: "Cleared with a difference" }), "Settled, and Spend changes: the bank's taken, yours kept over it, an entry added, moved or deleted, a row left out."],
      [el("span", { class: "match-said only", text: "Only in Budgy" }), "Not at the bank (cash, a wallet); kept as it is unless you say."],
    ]),
    group("Both have it, but they differ", [
      [key("Use bank's"), "Same payment: take the bank's amount, date and account."],
      [key("Keep mine"), "Same payment: leave your entry as it is."],
      [key("Edit"), "Same payment: take the bank's amount and change the rest yourself."],
      [key("Keep both"), "Two different payments: keep yours and add the bank's too."],
      [key("Not the same"), "On a line that agrees (shows on hover): they are two payments after all."],
    ]),
    group("Only the bank has it", [
      [key("Category… ⌄"), "Add it as spending under that category."],
      [key("Add as …", "primary"), "Add it as Budgy guessed (a transfer, a pay-back, salary…)."],
      [key("More"), "The full form: kind, category, note, tags."],
      [key("Change"), "The same form, for a row whose kind Budgy guessed."],
      [key("Pair"), "It is one of your entries on another day: pick which."],
      [key("Same as 15th Dec"), "An entry of the same amount a day or two off; this pairs them."],
      [key("Add it"), "Not that one: add it as a new entry."],
      [key("Leave out"), "Do not add it at all."],
      [key("Undo"), "Back to what Budgy suggested."],
      [key("Money owed", "primary"), "On a pay-back that is more than is open with that person (hover the status for the figures): opens their entries to fix, e.g. a pay-back logged twice."],
    ]),
    group("Only Budgy has it", [
      [key("Keep as it is ⌄"), "Keep it, say it was on another account (It was Cash…), or delete it."],
      [key("Set all of them… ⌄"), "With Show on Only in Budgy: one choice for every one shown."],
    ]),
    group("The bar at the top", [
      [el("span", { class: "help-word", text: "Budgy now, After merge, Bank" }), "The account's balance today, after this merge, and the bank's closing one. Merge can set the account to the bank's."],
      [key("3 to resolve"), "Jumps to the next pending line."],
      [key("Merge", "primary"), "Writes it all into Spend, in one go."],
      [key("Discard"), "Throws the review and its PDF away; press it twice."],
    ]));
  wide();
}

// ---------- past merges ----------

const COUNTS = [["matched", "matched"], ["changed", "changed"], ["added", "added"], ["moved", "moved"], ["deleted", "deleted"], ["skipped", "left out"], ["kept", "only in Budgy"]];

function historyTable(history) {
  return el("div", { class: "table-scroll" },
    el("div", { class: "trend statements", role: "table", "aria-label": "Statements merged before" },
      el("div", { class: "trend-row head" }, ["Merged", "Statement", "What happened", "Balance", ""].map((t) => el("span", { text: t }))),
      history.flatMap((s) => {
        const { counts, others, fixed_paise: fixed, balance_paise: balance } = s.summary;
        const panel = el("div", { class: "history-log", hidden: true });
        const fill = () => panel.replaceChildren(
          el("div", { class: "merge-rows" }, s.rows.map((r) => el("div", { class: "merge-row" },
            el("span", { class: `chip ${r.outcome === "skipped" ? "" : "ok"}`, text: r.outcome === "skipped" ? "left out" : r.outcome }),
            el("div", { class: "merge-what" }, el("b", { title: r.text, text: r.payee }), el("small", { text: [dateShort(r.day), r.was && `was ${r.was}`].filter(Boolean).join(" · ") })),
            el("span", { class: `merge-amount ${r.amount_paise > 0 ? "up" : ""}`, text: money(Math.abs(r.amount_paise)) }),
            el("div", { class: "entry-links" }, r.outcome !== "skipped" && (r.entries.length ? r.entries : [null]).map(entryLink)))),
            others.map((o) => el("div", { class: "merge-row" }, el("span", { class: "chip due", text: o.did.startsWith("Moved") ? "moved" : "deleted" }),
              el("div", { class: "merge-what" }, el("b", { text: o.what }), el("small", { text: o.did }))))));
        const toggle = btn("Details", () => {
          if (!panel.firstChild) fill();
          panel.hidden = !panel.hidden;
          toggle.setAttribute("aria-expanded", String(!panel.hidden));
          toggle.textContent = panel.hidden ? "Details" : "Hide";
        });
        toggle.setAttribute("aria-expanded", "false");
        return [
          el("div", { class: "trend-row" },
            el("span", { class: "muted", text: `${dateShort(s.merged_at.slice(0, 10))}, ${s.merged_at.slice(11, 16)}` }),
            el("span", {}, s.account, el("small", { class: "muted", style: "display:block", text: period(s) }),
              s.document_id && el("a", { class: "link", href: `/api/documents/${s.document_id}/file`, title: "Download the statement as you dropped it" }, "PDF")),
            el("span", { class: "said", text: COUNTS.filter(([k]) => counts[k]).map(([k, label]) => `${counts[k]} ${label}`).join(", ") }),
            el("span", { title: fixed ? `Starting balance moved by ${money(fixed)}` : null }, money(balance),
              el("small", { class: "muted", style: "display:block", text: balance === s.closing_paise ? "same as the bank" : `bank ${money(s.closing_paise)}` })),
            toggle),
          panel,
        ];
      })));
}
