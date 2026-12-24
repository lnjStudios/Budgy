// Spend > Review > Bank statement: drop the PDF and merge it like a branch. The server pairs its
// rows with the account's entries (budgy/statement.py); here they make one table in date order: what
// Budgy will have after the merge, what the bank says, and what happens. Every line has one button at
// its end, Fix when it waits for you and Change when it is settled, opening one panel (`panel`): what
// the line is, then two tabs (pair it with something already there, or not), then the ways out.
// Two dates never share a line (unless you pair them). Where the two differ the bank's is taken.
// Every choice is sent as it is made (PUT /api/statements/:id) and the review drawn again from the
// answer, so leaving halfway loses nothing. Nothing in Spend changes until Merge. Below, past merges.

import { $, el, api, icon, state, base64, money, plural, dateShort, dateFull, dayLabel, dayFull, defaultPerson, ownedBy, mine, multiPerson } from "./core.js";
import { card, cardHead, openSheet, openPanel, toast, patch } from "./ui.js";
import { entryParts } from "./entry.js";
import { entryLink } from "./sync.js";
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
    password, el("button", { type: "submit", class: "btn small primary" }, "Unlock"));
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

  // ---------- the panel ----------

  const into = (t) => ["income", "repaid", "borrowed", "from_wealth"].includes(t.kind) || t.to_account_id === s.account_id;
  const signedEntry = (t) => signed(into(t) ? t.amount_paise : -t.amount_paise);
  // Exactly one entry for one payment, the same day and amount: nothing assumed.
  const exact = (r) => r.state === "matched" && ["mine", "bank"].includes(r.choice?.do) && r.entries.length === 1
    && s.rows.filter((o) => o.entries.some((t) => t.id === r.entries[0].id)).length === 1;
  const leave = (act) => () => { $("sheet").close(); act(); };
  const head = (text) => el("p", { class: "label choice-head", text });
  // A choice as a button: what it is, a line under it, and an amount at its end. Closes the panel, then acts.
  const tile = ({ label, detail, amount, act, on = false }) => el("button", { type: "button", class: "choice", "aria-pressed": String(on), onclick: leave(act) },
    el("span", {}, el("b", { text: label }), detail && el("small", { text: detail })), amount && el("b", { class: "choice-end", text: amount }), on && icon("check"));
  const pair2 = (...buttons) => el("div", { class: "side-by-side" }, buttons);

  // `tabs` are [label, (go) => content] with `go(n)` opening another; `foot` the buttons under them.
  function panel({ title, about, why, sides, tabs, start, foot, undo }) {
    const seg = el("div", { class: "seg panel-tabs", role: "group", "aria-label": "What to do" }), body = el("div", { class: "panel-body" });
    const go = (n) => {
      seg.replaceChildren(...tabs.map(([label], i) => el("button", { type: "button", "aria-pressed": String(i === n), onclick: () => go(i) }, label)));
      body.replaceChildren(...[tabs[n][1](go)].flat(Infinity).filter(Boolean));
    };
    go(start);
    openPanel(title, el("p", { class: "note", text: about }), el("div", { class: "pair-cards" }, sides), why && el("p", { class: "note wait", text: why }),
      seg, body, el("div", { class: "panel-foot" }, pair2(...foot), undo && btn("Undo my choice", leave(undo), "quiet-undo")));
  }

  // The first tab: what it most likely is; at the end of that, the other tab or a search through all of them.
  // `all` are {label, detail, amount, act, ...likely()}, closest day first.
  const BEST = 8;   // more than that is no recommendation; the rest are in the search
  function pairTab({ now, all, none, other, search }) {
    return (go) => {
      const best = all.filter((x) => x.best).sort(byRank).slice(0, BEST), list = el("div", { class: "choices choice-scroll" });
      const box = el("div", {});
      const ends_ = (...more) => pair2(btn(other, () => go(1)), ...more);
      const found = () => box.replaceChildren(head(best.length ? "Recommended" : "Nothing obvious"),
        (list.replaceChildren(...best.map(tile), !best.length ? el("p", { class: "note", text: none }) : "", ends_(btn(search, searching))), list));
      const searching = () => {
        const field = el("input", { class: "input", type: "search", placeholder: "Name, note, amount, account or date", "aria-label": search, oninput: () => fill() });
        const fill = () => {
          const words = field.value.toLowerCase().replaceAll(",", "").split(/\s+/).filter(Boolean);
          const hits = all.filter((x) => { const t = `${x.label} ${x.detail} ${x.amount}`.toLowerCase().replaceAll(",", ""); return words.every((w) => t.includes(w)); });
          list.replaceChildren(...hits.map(tile), !hits.length ? el("p", { class: "note", text: "None like that." }) : "", ends_(btn("Back to recommended", found)));
          list.scrollTop = 0;
        };
        fill();
        box.replaceChildren(head(`${all.length} not matched with the bank yet`), field, list);
        field.focus();
      };
      found();
      return [now, box];
    };
  }

  const days = (a, b) => Math.abs(new Date(a.day) - new Date(b.day)) / 86400000;
  const off = (t, r) => Math.abs(t.amount_paise - Math.abs(r.amount_paise));
  // About the same: within 5% of the bank's amount or ₹5, whichever is more (374 logged, 375.50 paid).
  const alike = (t, r) => off(t, r) <= Math.max(Math.abs(r.amount_paise) * 0.05, 500);
  // How likely an entry and a row are one payment, smaller first: pointed out by the server, then those
  // within 3 days, closest amount first, then the rest of the month the same way.
  const CLOSE_DAYS = 3;
  const rank = (t, r) => [t.id === r.near ? 0 : 1, days(t, r) <= CLOSE_DAYS ? 0 : 1, off(t, r), days(t, r)];
  const byRank = (a, b) => { const i = a.rank.findIndex((v, n) => v !== b.rank[n]); return i < 0 ? 0 : a.rank[i] - b.rank[i]; };
  // For the panel: `best` is recommended, `close` near enough in days to open on.
  const likely = (t, r) => ({ rank: rank(t, r), best: t.id === r.near || alike(t, r), close: t.id === r.near || (alike(t, r) && days(t, r) <= CLOSE_DAYS) });
  const differs = (t, r) => off(t, r) > 0 && alike(t, r) && `${money(off(t, r))} ${t.amount_paise > Math.abs(r.amount_paise) ? "more" : "less"} than the bank`;
  // The bank's figures go on the entry; one that cannot take them (a bond's) is paired as it is.
  const pairUp = (r, t) => send({ rows: { [r.id]: { do: "bank", entries: [t.id] } } })
    .catch((err) => send({ rows: { [r.id]: { do: "mine", entries: [t.id] } } }).then(() => toast(`Paired, keeping your figures. ${err.message}`)))
    .catch((err) => toast(err.message));

  // Every entry a row could be: those free, on any account and any day of its month, and those Budgy only assumed are
  // another row's.
  function entriesFor(r) {
    const own_ = new Set(r.entries.map((t) => t.id)), seen = new Map();
    for (const t of [...s.only, ...s.around]) seen.set(t.id, [t, null]);
    for (const o of s.rows) if (o.id !== r.id && !o.chosen && !exact(o)) for (const t of o.entries) if (!own_.has(t.id)) seen.set(t.id, [t, o]);
    return [...seen.values()].filter(([t]) => into(t) === r.amount_paise > 0 && (t.day.slice(0, 7) === r.day.slice(0, 7) || days(t, r) <= 7))
      .sort(([a], [b]) => days(a, r) - days(b, r))
      .map(([t, o]) => ({ label: entryLine(t), detail: [dateShort(t.day), t.account, differs(t, r), o && `now beside ${o.payee.trim()}`].filter(Boolean).join(" · "),
        amount: signedEntry(t), ...likely(t, r), act: () => pairUp(r, t) }));
  }
  // And every bank row an entry could be.
  const rowsFor = (t) => s.rows.filter((r) => !exact(r) && r.amount_paise > 0 === into(t)).sort((a, b) => days(a, t) - days(b, t))
    .map((r) => ({ label: r.payee, detail: [dateShort(r.day), r.entries.length ? `now beside ${r.entries.map(entryLine).join(" + ")}` : "not in Budgy"].join(" · "),
      amount: signed(r.amount_paise), ...likely(t, r), act: () => pairUp(r, t) }));

  function mergeSheet() {
    const did = (what) => s.rows.filter((r) => what.includes(r.choice.do)).length;
    const left = (what) => s.only.filter((t) => t.choice.do === what).length;
    const inWealth = s.rows.filter((r) => r.choice.do === "bank" && ["bond", "holding"].includes(r.entries[0].source)).length;
    const lines = [[did(["mine"]), "already right"], [did(["bank", "edit"]), `changed to match the bank${inWealth ? `, ${inWealth} of them in Wealth too` : ""}`], [did(["add", "bond"]), "added"],
      [s.rows.filter((r) => r.extra).length, "paid back too much; the rest noted as owed the other way"], [did(["skip"]), "left out"], [left("move"), "moved to another account"], [left("delete"), "deleted"], [left("keep"), "only in Budgy, kept as they are"]].filter(([n]) => n);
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

  const blank = (cls, text) => el("div", { class: `side ${cls} blank` }, el("span", { class: "side-what", text }));
  const side = (cls, name, title, amount, ...more) => el("div", { class: `side ${cls}` },
    el("span", { class: "side-what", title, text: name }), el("b", {}, amount), more.some(Boolean) && el("small", {}, more.filter(Boolean).map((m) => (m instanceof Node ? m : el("span", { text: m })))));
  // Money in is told by its plus.
  const signed = (paise) => `${paise > 0 ? "+" : ""}${money(Math.abs(paise))}`;
  const fresh = () => el("span", { class: "chip ok", text: "new" });

  const bankSide = (r, ...more) => side("bank", r.payee, r.text, signed(r.amount_paise), ...more);
  const entrySide = (t, ...more) => side("mine", entryLine(t), entryLine(t), signedEntry(t), ...more);

  // The end of a line, the same on every one: what happens to it (or why it waits), and Fix / Change.
  const ends = (name, now, why, onFix) => el("div", { class: "match-act" }, el("span", { class: now ? "" : "ask", text: now ?? why }),
    el("button", { type: "button", class: `btn small fix ${now ? "" : "ask"}`, "aria-label": `${now ? "Change" : "Fix"} ${name}`, onclick: onFix }, now ? "Change" : "Fix"));

  function line(cls, day, first, ...cells) {
    return el("div", { class: `match ${cls} ${first ? "first" : ""}` },
      el("span", { class: "match-day" }, el("span", { class: first ? "" : "visually-hidden", text: dayLabel(day) })), cells);
  }

  // An entry of yours that a row still waiting may be: shown beside it, not on a line of its own.
  const nearOf = (r) => !r.choice && !r.entries.length && [...s.only, ...s.around].find((t) => t.id === r.near);

  // A bank row, with what Budgy will have for it.
  function bankLine(r, first) {
    return line(r.choice?.do === "skip" ? "took-skip" : r.choice?.do === "mine" && r.state !== "matched" ? "took-mine" : "", r.day, first,
      yours(r), bankSide(r), rowEnds(r));
  }

  function yours(r) {
    const c = r.choice, ts = r.entries, near = nearOf(r);
    const x = r.extra, beyond = x && (x.kind === "borrowed" ? `${money(x.paise)} more than ${x.person} owed you, so you owe it back` : `${money(x.paise)} more than you owed ${x.person}, so they owe you that`);
    if (near) return side("mine maybe", entryLine(near), entryLine(near), signed(Math.sign(r.amount_paise) * near.amount_paise), `${dateShort(near.day)}. Is it this one?`);
    if (!ts.length) {
      if (!c) return blank("mine", "Not in Budgy");
      if (c.do === "skip") return blank("mine", "Left out");
      const what = c.do === "bond" ? `What ${r.fill.bond?.name ?? "the bond"} cost` : describe(c.entry, r);
      return side("mine", what, what, [fresh(), signed(r.amount_paise)], beyond);
    }
    const total = ts.reduce((sum, t) => sum + t.amount_paise, 0), old = signed(Math.sign(r.amount_paise) * total);
    const shared = s.rows.filter((o) => o.entries.some((t) => t.id === ts[0].id)).length;
    const what = c?.do === "edit" ? describe(c.entry, r) : ts.map(entryLine).join(" + ");
    const taken = c && c.do !== "mine";
    const off = shared < 2 && total !== Math.abs(r.amount_paise);
    const elsewhere = ts.some((t) => t.account_id !== s.account_id && t.to_account_id !== s.account_id);
    return side("mine", what, what, taken && off ? [el("s", { text: old }), " ", signed(r.amount_paise)] : old,
      ts[0].day !== r.day && `${taken ? "was on" : "on"} ${dateShort(ts[0].day)}`, elsewhere && `${taken ? "was " : ""}from ${ts[0].account}`,
      shared > 1 && `one entry for ${shared} payments`,
      taken && ts[0].source === "bond" && "corrects the bond too", taken && ts[0].source === "holding" && "corrects it in Wealth too", beyond);
  }

  const as = (entry, r) => (hasCategory(entry.kind) ? `Add as ${category(entry.category_id)?.name}` : describe({ ...entry, note: "" }, r));
  const bondCost = (r) => `What ${r.fill.bond?.name ?? "the bond"} cost`;
  // What happens to a bank row, in a few words; null while it waits.
  const nowOf = (r) => ({ mine: r.state === "matched" ? "Same payment" : "Keep mine", bank: r.state === "matched" ? "Same payment" : "Use the bank's",
    edit: "Changed by you", skip: "Left out", bond: bondCost(r), add: r.choice?.do === "add" ? as(r.choice.entry, r) : "" }[r.choice?.do] ?? null);

  function rowEnds(r) {
    const near = nearOf(r), why = r.stuck || (r.entries.length ? "Same payment?" : r.fill.why);
    return ends(r.payee, nowOf(r), near ? "Same payment?" : why, () => rowPanel(r));
  }

  // A bank row's panel.
  function rowPanel(r) {
    const near = nearOf(r), ts = r.entries, all = entriesFor(r);
    const said = `${money(Math.abs(r.amount_paise))} ${r.amount_paise > 0 ? "came into" : "left"} ${s.account} on ${dateShort(r.day)}. `;
    const about = said + (near ? `You have an entry close to it, on ${dateShort(near.day)}.` : !ts.length ? "Budgy has no entry for it."
      : r.state === "matched" ? `Your ${ts.length > 1 ? "entries say" : "entry says"} the same.`
        : `Your entry says ${[money(ts.reduce((sum, t) => sum + t.amount_paise, 0)), ts[0].day !== r.day && `on ${dateShort(ts[0].day)}`, ts[0].account_id !== s.account_id && ts[0].account && `from ${ts[0].account}`].filter(Boolean).join(" ")}.`);
    // Paired, but not saying the same: whose figures.
    const figures = (what, label, off = false) => el("button", { type: "button", class: "btn", "aria-pressed": String(r.choice?.do === what), disabled: off,
      onclick: leave(() => choose(r, { do: what, entries: ts.map((t) => t.id) })) }, label);
    const typed = ts.length === 1 && !["bond", "holding"].includes(ts[0].source) && ts[0];
    panel({ title: r.payee, about, why: r.stuck, sides: [yours(r), bankSide(r, r.text !== r.payee && r.text)],
      start: r.choice?.do === "add" || r.choice?.do === "bond" || (!ts.length && !all.some((x) => x.close)) ? 1 : 0,
      tabs: [["Pair with existing", pairTab({ all, other: "Add a new entry", search: "Search all this month",
        none: ts.length ? "No other entry is close to this amount." : "No entry you logged this month is close to this amount.",
        now: ts.length > 0 && r.state !== "matched" && [head("They differ. Which is right?"), pair2(figures("bank", "Use the bank's", r.blocked), figures("mine", "Keep mine"))] })],
      ["Add a new entry", () => addTab(r)]],
      foot: [btn(typed ? "Change it myself…" : "Add details", leave(() => rowSheet(r, typed || undefined))),
        el("button", { type: "button", class: "btn small away", "aria-pressed": String(r.choice?.do === "skip"), onclick: leave(() => choose(r, { do: "skip" })) }, "Leave it out")],
      undo: r.chosen && (() => choose(r, null)) });
  }

  // The second tab: what Budgy makes of it, when that is more than a category, then the categories.
  function addTab(r) {
    const c = r.choice, guess = r.fill.entry, kind = r.amount_paise < 0 ? "expense" : "income", e = c?.do === "add" ? c.entry : guess;
    const add = (entry) => () => choose(r, { do: "add", entry });
    const file = (id) => {
      if (String(guess.category_id) === String(id) && guess.kind === kind && e.kind !== kind) return add(guess);
      const base = e.kind === kind ? e : { ...guess, kind, account_id: s.account_id, to_account_id: null, person: "", note: guess.note || r.payee };
      return add({ ...base, category_id: id, ...(String(id) !== String(base.category_id) && { income_id: null }) });
    };
    const special = new Map();
    if (r.fill.bond) special.set(bondCost(r), () => choose(r, { do: "bond", bond_id: r.fill.bond.id }));
    else if (complete(guess) && !hasCategory(guess.kind)) special.set(as(guess, r), add(guess));
    if (c?.do === "add" && !hasCategory(c.entry.kind)) special.set(nowOf(r), add(c.entry));
    const picked = (id) => c?.do === "add" && c.entry.kind === kind && String(c.entry.category_id) === String(id);
    return [r.entries.length > 0 && el("p", { class: "note", text: "Two different payments: yours stays, and the bank's is added as a new entry." }),
      special.size > 0 && [head("Looks like"), el("div", { class: "choices" }, [...special].map(([label, act]) => tile({ label, act, on: label === nowOf(r) })))],
      head(kind === "expense" ? "Spending on" : "Income from"),
      el("div", { class: "choice-pills" }, own().filter((k) => k.kind === kind).map((k) => el("button", { type: "button", class: "btn small", "aria-pressed": String(picked(k.id)),
        onclick: leave(file(k.id)) }, k.name)))];
  }

  const moveTo = () => state.meta.accounts.filter((a) => a.person_id === s.person_id && a.id !== s.account_id);
  const movable = (t) => t.kind !== "transfer" && !["bond", "holding"].includes(t.source);
  const asChoice = (v) => (v.startsWith("move:") ? { do: "move", account_id: Number(v.slice(5)) } : { do: v });
  // An entry of yours the bank does not have.
  function onlyLine(t, first) {
    const c = t.choice, moved = (a) => `It was on ${a.name}`;
    const now = c.do === "move" ? moved(account(c.account_id) ?? { name: "another account" }) : c.do === "delete" ? "Delete it" : "Keep it";
    const mark = () => t.twin && el("span", { class: "chip due", title: "Same day, amount, category and note as another entry", text: "entered twice?" });
    return line(`took-${c.do}`, t.day, first, entrySide(t, mark()), blank("bank", "Not at the bank"), ends(entryLine(t), now, null, () => {
      const all = rowsFor(t), places = movable(t) ? moveTo() : [];
      const set = (label, choice, on) => el("button", { type: "button", class: `btn small ${choice.do === "delete" ? "away" : ""}`, "aria-pressed": String(on), onclick: leave(() => chooseEntry(t, choice)) }, label);
      panel({ title: entryLine(t), sides: [entrySide(t, mark())], start: all.some((x) => x.close) && c.do === "keep" ? 0 : 1,
        about: `You logged ${money(t.amount_paise)} on ${dateShort(t.day)}. The bank has no payment like it, often because it was cash or a wallet.`,
        tabs: [["Pair with the bank's", pairTab({ all, other: "Not at the bank", search: "Search all payments", none: "No unmatched payment at the bank is close to this amount." })],
          ["Not at the bank", () => (places.length ? [head("It was paid from"), el("div", { class: "choice-pills" },
            places.map((a) => set(a.name, { do: "move", account_id: a.id }, c.do === "move" && c.account_id === a.id)))] : el("p", { class: "note", text: "Keep it as it is, or delete it." }))]],
        foot: [set("Keep it", { do: "keep" }, c.do === "keep"), t.source !== "bond" && set(t.source === "holding" ? "Delete, keep Wealth's value" : "Delete it", { do: "delete" }, c.do === "delete")] });
    }));
  }

  // Where a line stands, for the Show filter.
  const rowTone = (r) => (!r.choice ? "pending" : r.state === "matched" && ["mine", "bank"].includes(r.choice.do) ? "same" : "changed");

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
    moveTo().map((a) => el("option", { value: `move:${a.id}`, text: `They were on ${a.name}` })));
  const lines = el("div", { class: "matches" });
  const nothing = el("p", { class: "empty", hidden: true });
  const table = card({}, cardHead("Day by day", toAll, el("label", { class: "statement-for" }, "Show", shown)),
    el("p", { class: "note", text: "Each line is one payment: first what Budgy will have after the merge, then what the bank says. Most lines are settled already. Only the orange ones need an answer from you. Fix or Change opens a line: pair it with an entry you logged, or add it as a new one." }),
    el("div", { class: "match head" }, ["Date", "Budgy", "Bank", "What happens"].map((text) => el("span", { text }))),
    lines, nothing);

  // To the first row still waiting for a word, below the bar.
  function nextOpen() {
    if (!["all", "pending"].includes(show)) {
      show = "pending";
      sessionStorage.setItem("budgy.statementShow", show);
      draw();
    }
    const row = lines.querySelector(".fix.ask")?.closest(".match");
    row?.scrollIntoView({ block: "center", behavior: "smooth" });
    row?.querySelector(".fix")?.focus({ preventScroll: true });
  }

  function draw(again = false) {
    const active = document.activeElement?.closest?.("[data-key]")?.dataset.key;
    const n = again ? Math.random() : 0;   // a refused choice: draw its line again
    const resolved = s.rows.length - s.unresolved;
    bar.replaceChildren(
      el("div", { class: "merge-head" },
        el("div", { class: "merge-title" }, el("h2", { text: `${s.account} · ${period(s)}` }),
          el("small", { text: [plural(s.rows.length, "payment"), s.seen && `${s.seen} more merged before`].filter(Boolean).join(", ") })),
        el("dl", { class: "merge-sums" }, [["Budgy now", s.now_paise], ["After merge", s.after_paise], ["Bank", s.closing_paise]].map(([k, v]) =>
          el("div", {}, el("dt", { text: k }), el("dd", { class: k === "After merge" && v === s.closing_paise ? "up" : "", text: money(v) })))),
        btn("Discard", discard),
        s.unresolved ? el("button", { type: "button", class: "btn", title: "Go to the next one", onclick: nextOpen }, `${s.unresolved} ${s.unresolved === 1 ? "needs" : "need"} an answer`)
          : el("button", { type: "button", class: "btn primary", onclick: mergeSheet }, "Merge")),
      el("div", { class: "merge-progress", role: "progressbar", "aria-label": "Resolved", "aria-valuemin": 0, "aria-valuemax": s.rows.length, "aria-valuenow": resolved },
        el("i", { style: `width:${(resolved / s.rows.length) * 100}%` })));

    // By date; on a day, the bank's rows in its own order, then what only Budgy has.
    const beside = new Set(s.rows.map((r) => nearOf(r)?.id));
    const every = [...s.rows.map((r) => ({ key: `r${r.id}`, day: r.day, data: r, build: bankLine, tone: rowTone(r) })),
      ...s.only.filter((t) => !beside.has(t.id)).map((t) => ({ key: `t${t.id}`, day: t.day, data: t, build: onlyLine, tone: t.choice.do === "keep" ? "only" : "changed", only: true }))]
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
      document.querySelector(`[data-key="${active}"] .fix`)?.focus({ preventScroll: true });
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

// The Show filter: every line, or those of one standing.
const SHOW = [["all", "Everything", () => true], ["pending", "Needs an answer", (x) => x.tone === "pending"],
  ["same", "Same in both", (x) => x.tone === "same"], ["changed", "Will change Budgy", (x) => x.tone === "changed"],
  ["only", "Only in Budgy", (x) => x.only]];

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
