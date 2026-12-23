// Spend > Review > Telegram (bank statements, the tab beside it, are in statement.js): notes from the chat. Each waits here, with what Budgy heard and
// the entries it proposes, until you approve or drop them. Below, the history: what was
// said and what it became, each entry a link to open it. A message's audio and Gemini log
// (what was sent, what came back) are deleted after pref.voice_keep_days, its history
// after pref.history_keep_days; the entries you approved stay.
//
// Reading happens in the background: Sync answers within 15 s, and while a round is still
// running each note waiting to be read shows as it came in, with a spinner in place of its
// buttons, and the screen polls until the round is over.

import { el, api, state, money, dateShort, dateFull, plural, defaultPerson, mine, multiPerson } from "./core.js";
import { card, cardHead, row, openSheet, toast, patch } from "./ui.js";
import { show as showPrefs } from "./prefs.js";
import { openEntry, kindFields, backFields, personField, amountShown, formKind, kindOf, entryFrom,
  payerField, accountField, payerChanged, ownerOf, categoryOptions } from "./entry.js";

const KIND_NAMES = { expense: "Spent", income: "Received", transfer: "Moved", lent: "Lent", repaid: "Got back", borrowed: "Borrowed", returned: "Paid back",
  to_wealth: "Invested", from_wealth: "Back from investments" };
const DEBT = ["lent", "repaid", "borrowed", "returned"];
const hasCategory = (kind) => kind === "expense" || kind === "income";
const accountName = (id) => state.meta.accounts.find((a) => a.id === id)?.name;
const categoryName = (id) => state.meta.categories.find((c) => c.id === id)?.name;
const when = (iso) => `${dateShort(iso.slice(0, 10))}, ${iso.slice(11, 16)}`;
// Who sent a message: the Budgy person they are linked to (Prefs > General > People), else their Telegram name.
const senderName = (n) => n.person || (n.sender_key === "me" ? "You" : n.sender || "Someone");
const warningsOf = (p) => p.warnings ?? [];   // proposals read before 0.7 have none
// What the message said: the transcript of a voice note, the words of a text, what a bill shows.
const saidLine = (n) => (n.bill ? [n.transcript && `Bill: ${n.transcript}`, n.text && `Wrote: "${n.text}"`].filter(Boolean).join(" · ")
  : n.voice ? n.transcript && `Heard: "${n.transcript}"` : n.text && `Wrote: "${n.text}"`);

// `button`, when given, shows it is working (colour and label) until the answer comes back.
async function act(path, body, message, button, working) {
  const label = button?.textContent;
  if (button) {
    button.classList.add("busy");
    button.disabled = true;
    button.setAttribute("aria-busy", "true");
    if (working) button.textContent = working;
  }
  try {
    const result = await api("POST", path, body);
    await state.refresh();
    toast(result.running ? result.message : message ?? result.message);   // still reading: say so
  } catch (err) {
    toast(err.message);
  } finally {
    if (button?.isConnected) {
      button.classList.remove("busy");
      button.disabled = false;
      button.removeAttribute("aria-busy");
      button.textContent = label;
    }
  }
}

// Change anything before approving; the entry is made with what is here.
async function proposalSheet(n, p, i) {
  const { meta } = state;
  let debts;
  try {
    debts = await api("GET", "/api/owed");
  } catch (err) {
    return toast(err.message);
  }
  const many = multiPerson();
  const accounts = meta.accounts.filter((a) => mine([a]).length || a.id === p.to_account_id)
    .map((a) => ({ value: String(a.id), label: many && a.person ? `${a.name} · ${a.person}` : a.name }));
  // Who paid: the account's owner, else whoever sent the note, else the usual first person.
  const payer = p.account_id ? ownerOf(p.account_id) : String(n.person_id ?? defaultPerson());
  const fellBack = warningsOf(p).length > 0;
  openSheet({
    title: "Check and approve",
    submitLabel: "Approve",
    values: { ...formKind(p.kind), back_all: "part", amount: p.amount ?? "", day: p.day, category_id: p.category_id ?? "",
      payer, account_id: p.account_id ?? "",
      to_account_id: p.to_account_id ?? "", person: p.person ?? "", note: p.note, tags: p.tags.join(", ") },
    intro: saidLine(n) && el("p", { class: "note", style: "margin-bottom:16px", text: saidLine(n) }),
    fields: [
      ...kindFields(),
      personField(debts),
      ...backFields(debts),
      { name: "amount", label: "Amount (₹)", type: "number", min: 0, half: true, autofocus: true, show: amountShown },
      { name: "day", label: "Date", type: "date", half: true },
      { name: "category_id", label: "Category", type: "select", show: (v) => hasCategory(v.kind),
        options: (v) => [{ value: "", label: "Choose…" }, ...categoryOptions(v)] },
      payerField(),
      accountField({ choose: true, hint: (v) => (fellBack && v.account_id === String(p.account_id)
        ? "The note named no account, so this is the default. Change it if it was paid from another one." : null) }),
      { name: "to_account_id", label: "Moved to", type: "select", show: (v) => v.kind === "transfer",
        options: (v) => [{ value: "", label: "Choose…" }, ...accounts.filter((a) => a.value !== v.account_id)] },
      { name: "note", label: "Note", maxlength: 300 },
      { name: "tags", label: "Tags", type: "tags", show: (v) => hasCategory(v.kind) },
    ],
    onChange: payerChanged,
    async onSubmit(form) {
      const v = entryFrom(form, debts);
      await api("POST", `/api/inbox/${n.id}/approve`, { index: i, ...v });
      await state.refresh();
      toast("Saved as an entry");
    },
  });
}

function proposalRow(n, p, i) {
  const what = p.kind === "transfer" ? `Moved to ${accountName(p.to_account_id) ?? "?"}`
    : DEBT.includes(p.kind) ? `${KIND_NAMES[p.kind]} · ${p.person || "?"}`
    : `${KIND_NAMES[p.kind]} · ${categoryName(p.category_id) ?? "?"}`;
  const done = p.state !== "open";
  return el("div", { class: "todo" },
    row({
      title: [what, p.state === "approved" && el("span", { class: "chip ok", text: "saved" }),
        p.state === "rejected" && el("span", { class: "chip", text: "dropped" })],
      sub: [accountName(p.account_id) ?? "account?", ` · ${dateShort(p.day)}`, p.note && ` · ${p.note}`,
        ...(done ? [] : [...p.problems.map((q) => el("span", { class: "chip due", text: q })),
          ...warningsOf(p).map((w) => el("span", { class: "chip fell", text: w }))])],
      amount: p.amount == null ? "₹?" : money(Math.round(p.amount * 100)),
      onclick: done ? null : () => proposalSheet(n, p, i), label: `Check ${what}`,
    }),
    // A filled-in default can be approved as it is, or fixed first.
    !done && !p.problems.length && warningsOf(p).length > 0 && el("button", { type: "button", class: "btn small", onclick: () => proposalSheet(n, p, i) }, "Fix"),
    !done && (p.problems.length
      ? el("button", { type: "button", class: "btn small primary", onclick: () => proposalSheet(n, p, i) }, "Fix")
      : el("button", { type: "button", class: "btn small primary", onclick: () => act(`/api/inbox/${n.id}/approve`, { index: i }, "Saved as an entry") }, "Approve")),
    !done && el("button", { type: "button", class: "btn small", "aria-label": "Drop this one",
      onclick: () => act(`/api/inbox/${n.id}/reject`, { index: i }, "Dropped") }, "Drop"));
}

// What came in, what we sent Gemini, what it sent back: shown in place, under the note
// (or under its history row), not in a separate sheet.
function logParts(n) {
  const pretty = (text) => {
    try { return JSON.stringify(JSON.parse(text), null, 2); } catch { return text; }
  };
  const part = (title, text) => text && [el("p", { class: "label sub-label", text: title }), el("pre", { class: "log-text", text })];
  return [
    part("Received", [`${when(n.sent_at)} from ${n.sender || "the chat"} (message ${n.message_id})`,
      n.audio ? `${n.bill ? "Bill" : "Voice note"}, ${n.mime || "audio"}` : null, n.text].filter(Boolean).join("\n")),
    n.cleared_at
      ? el("p", { class: "note", style: "margin-top:10px", text: `The ${n.bill ? "bill (a copy stays with its entry)" : "voice note"} and what went to and from the model were deleted on ${dateFull(n.cleared_at)}.` })
      : [part(`Sent to ${n.provider || "the model"}`, n.request && pretty(n.request)),
         part("Came back", n.response && pretty(n.response))],
    n.kind === "command" && part("Replied in the chat", n.reply),
    n.error && part("Problem", n.error),
  ];
}

const logDetails = (n) => el("details", { class: "log" }, el("summary", { text: "Log" }), logParts(n));

// While a round runs: a note being read says by which model and for how long, the rest wait their turn.
// 0: just asked, 1: taking a while, 2: not answering (the model is dropped at one minute).
const SLOW_AFTER = 15, STUCK_AFTER = 40;
function readingPhase(n) {
  if (!n.reading) return -1;
  const secs = (Date.now() - new Date(n.reading.since)) / 1000;
  return secs < SLOW_AFTER ? 0 : secs < STUCK_AFTER ? 1 : 2;
}

function readingLine(n, d) {
  const r = n.reading;
  if (!r) return "Waiting its turn to be read.";
  const next = d.fallback && d.fallback !== r.with ? `asks ${d.fallback} instead` : "tries again on the next check";
  const now = [`Reading with ${r.with}…`, `Still waiting for ${r.with}…`,
    `${r.with} is not responding. At one minute Budgy ${next}.`][readingPhase(n)];
  return [...r.tried, now].join(" ");
}

function noteCard(n, d) {
  const open = n.proposals.filter((p) => p.state === "open");
  const clear = open.filter((p) => !p.problems.length);
  // Being read, or in line to be read in this round: the buttons wait for the answer.
  const busy = Boolean(n.reading) || (d.running && n.status === "new");
  const status = busy ? [n.reading ? "reading" : "in line", "ok"]
    : n.status === "failed" ? ["could not read", "due"] : n.status === "new" ? ["not read yet", "due"] : ["to check", "ok"];
  const problem = busy
    ? el("p", { class: `note ${readingPhase(n) === 2 ? "wait" : ""}`, role: "status", text: readingLine(n, d) })
    : n.error && (n.status === "new"
      ? el("p", { class: "note wait", text: `${n.error} Budgy tries again on the next check.` })
      : el("p", { class: "form-error", text: n.error }));
  return card({},
    cardHead(`${when(n.sent_at)} · ${senderName(n)}`,
      el("span", { class: `chip ${status[1]}`, text: status[0] }),
      ...(busy ? [el("span", { class: "spinner", "aria-hidden": "true" })] : [
      clear.length > 1 && el("button", { type: "button", class: "btn small primary",
        onclick: () => act(`/api/inbox/${n.id}/approve`, { index: "clear" }, `${plural(clear.length, "entry", "entries")} saved`) }, `Approve ${clear.length}`),
      // Send it to be read again (say, after picking another model), until part of it is approved.
      !n.proposals.some((p) => p.state === "approved") && el("button", { type: "button", class: "btn small",
        onclick: (e) => act(`/api/inbox/${n.id}/read`, {}, "Reanalysed", e.currentTarget, "Reanalysing…") }, "Reanalyse"),
      el("button", { type: "button", class: "btn small", onclick: () => act(`/api/inbox/${n.id}/reject`, {}, "Dismissed") }, open.length ? "Drop the rest" : "Dismiss")])),
    n.audio && (n.bill
      ? el("a", { class: "bill-view", href: `/api/inbox/${n.id}/audio`, title: "Download the bill" },
          n.mime === "application/pdf" ? el("span", { class: "bill-thumb file", text: "PDF" }) : el("img", { class: "bill-photo", src: `/api/inbox/${n.id}/audio`, alt: "The bill" }))
      : el("audio", { controls: true, preload: "none", src: `/api/inbox/${n.id}/audio`, style: "width:100%;margin-bottom:8px" })),
    saidLine(n) && el("p", { class: "note", text: saidLine(n) }),
    problem,
    !n.person && n.bot && el("p", { class: "note wait", text:
      `A phone's message has to start with a person's name, as in "${state.meta.people[0].name} | 150 | SBI | Shop | Lunch". This one does not, so nobody was filled in.` }),
    !n.person && !n.bot && state.meta.people.length > 1 && el("p", { class: "note wait", text:
      `${senderName(n)} is not linked to anyone in Budgy, so every account was offered and none is filled in by default. Link them in Prefs > General > People.` }),
    n.status === "review" && (n.proposals.length
      ? el("div", { class: "rows", style: "margin-top:8px" }, n.proposals.map((p, i) => proposalRow(n, p, i)))
      : el("p", { class: "empty", text: "Nothing to log was found in this one." })),
    logDetails(n));
}

// One entry an approved proposal (or a bank row) became, as it is now; opens it.
export function entryLink(t) {
  if (!t) return el("span", { class: "muted", text: "entry deleted since" });
  const what = t.kind === "transfer" ? `Moved to ${t.to_account}` : t.person ? `${KIND_NAMES[t.kind]} · ${t.person}` : t.category ?? KIND_NAMES[t.kind];
  return el("button", { type: "button", class: "link entry-link", onclick: () => openEntry(t), "aria-label": `Open ${what}, ${money(t.amount_paise)}` },
    `${what} ${money(t.amount_paise)}`, el("span", { class: "muted", text: ` · ${t.account} · ${dateShort(t.day)}` }));
}

function historyTable(rows) {
  return el("div", { class: "table-scroll" },
    el("div", { class: "trend history", role: "table", "aria-label": "What was said and what it became" },
      el("div", { class: "trend-row head", role: "row" }, ["When", "Who", "Said or wrote", "Became", ""].map((t) => el("span", { text: t }))),
      rows.flatMap((n) => {
        const said = n.bill ? n.transcript || n.text || "Bill" : n.voice ? n.transcript || "Voice note" : n.text || n.transcript;
        const became = n.kind === "command"
          ? el("span", { class: "muted", text: `Replied: ${(n.reply || "").split("\n")[0]}` })
          : n.entries.length
            ? el("div", { class: "entry-links" }, n.entries.map(entryLink))
            : el("span", { class: "muted", text: "Nothing saved" });
        // Log opens the same panel as a waiting note's, across the full width under the row.
        const panel = el("div", { class: "log history-log", hidden: true }, logParts(n));
        const toggle = el("button", { type: "button", class: "btn small", "aria-expanded": "false", onclick: () => {
          panel.hidden = !panel.hidden;
          toggle.setAttribute("aria-expanded", String(!panel.hidden));
          toggle.textContent = panel.hidden ? "Log" : "Hide log";
        } }, "Log");
        return [
          el("div", { class: "trend-row", role: "row" },
            el("span", { class: "muted", text: when(n.sent_at) }),
            el("span", { class: n.person ? "" : "muted", title: n.person ? `Telegram: ${n.sender}` : "Not linked to a person" }, senderName(n)),
            el("span", { class: "said" }, el("span", { class: "chip", text: n.bill ? "bill" : n.voice ? "voice" : "text" }), ` ${said}`),
            became,
            toggle),
          panel,
        ];
      })));
}

const POLL_MS = 2000;

export function syncView() {
  const host = el("div", {}, el("p", { class: "empty", text: "Loading…" }));
  const grid = el("div", { class: "grid" });
  const setup = el("button", { type: "button", class: "btn small", onclick: () => showPrefs("automation") }, "Set up");

  const topCard = (d) => {
    const lines = [
      d.telegram_problem,
      !d.reader_ready && "Pick who reads notes, and add its key, in Prefs > Automation.",
      d.running ? "Reading notes now; each shows up below as soon as it is read."
        : d.last_check && `Last checked ${when(d.last_check)}: ${d.last_result}`,
      d.reader && `Read by ${d.reader}${d.fallback ? `, or ${d.fallback} when it is busy or slow` : ""}.`,
      !d.telegram_problem && d.polling && `Budgy checks the chat every ${d.poll_minutes} minutes while it is running, and answers /report and /today there.`,
      `After you deal with a note, its voice and model log are kept ${plural(d.voice_keep_days, "day")} and the history below ${plural(d.history_keep_days, "day")} (change both in Prefs > General). Approved entries always stay.`,
    ].filter(Boolean);
    const sync = el("button", { type: "button", class: "btn small primary", disabled: Boolean(d.telegram_problem),
      onclick: (e) => act("/api/inbox/check", {}, null, e.currentTarget, "Syncing…") }, "Sync");
    if (d.running) {
      sync.classList.add("busy");
      sync.disabled = true;
      sync.textContent = "Reading…";
    }
    return card({},
      cardHead("Sync with Telegram", (d.telegram_problem || !d.reader_ready) && setup, sync),
      lines.map((t) => el("p", { class: "note", text: t })));
  };

  const draw = (d) => patch(grid, [
    ["top", JSON.stringify([d.running, d.telegram_problem, d.reader_ready, d.reader, d.fallback, d.last_check, d.last_result]), () => topCard(d)],
    ...(d.waiting.length
      ? d.waiting.map((n) => [`n${n.id}`, JSON.stringify([n, readingPhase(n), d.running, d.fallback]), () => noteCard(n, d)])
      : [["none", "", () => card({}, el("p", { class: "empty", text: "Nothing waiting. Notes you send to the chat show up here to check." }))]]),
    ...(d.history.length ? [["history", JSON.stringify(d.history), () => card({}, cardHead("History"), historyTable(d.history))]] : []),
  ]);

  // While a round runs, look again every couple of seconds; once it is over, refresh the whole
  // screen (the Review button's colour, Home's figures) and say how it went.
  const poll = () => setTimeout(async () => {
    if (!host.isConnected) return;
    try {
      const d = await api("GET", "/api/inbox");
      if (!host.isConnected) return;
      if (!d.running) {
        if (d.last_result) toast(d.last_result);
        return state.refresh();
      }
      draw(d);
    } catch { /* a missed look; try again */ }
    poll();
  }, POLL_MS);

  api("GET", "/api/inbox").then((d) => {
    host.replaceChildren(grid);
    draw(d);
    if (d.running) poll();
  }).catch((err) => host.replaceChildren(el("p", { class: "card empty", role: "alert", text: err.message })));
  return host;
}
