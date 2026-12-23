// Home: the glance. Today's allowance and where the money went, missed days with
// a quick entry for today and the last few entries, things to do, fixed costs (with Pay), goals. Each tile shows a few items only.

import { el, api, state, FIXED_COLOR, categoryColors, money, rupees, pct, monthOnly, dayLabel, dateShort, plural, thisMonth, whoQuery, multiPerson, mine } from "./core.js";
import { card, cardHead, row, openSheet, toast, fixedToggle, showFixed } from "./ui.js";
import { pie, meter } from "./charts.js";
import { entryRow } from "./spend.js";
import { reminderRow, show } from "./prefs.js";
import { fillDay } from "./usual.js";
import { openEntry, defaultAccount } from "./entry.js";
import { actualSaid } from "./plan.js";


function todayCard(p, attrs) {
  if (!p.baseline_paise) {
    return card(attrs,
      el("p", { class: "label", text: "Free to spend today" }),
      el("p", { class: "note", style: "margin:10px 0 16px", text: "Set a monthly income in Plan and Budgy works out what you can spend each day after rent, EMIs, investments and goals." }),
      el("a", { class: "btn primary", href: "#plan" }, "Set up the plan"));
  }
  const over = p.today_left_paise < 0;
  const month = p.left_paise < 0
    ? `${rupees(-p.left_paise)} over this month's ${rupees(p.free_paise)}`
    : `${rupees(p.left_paise)} of ${rupees(p.free_paise)} left this month · ${plural(p.days_left, "day")} to go`;
  return card(attrs,
    el("p", { class: "label", text: "Free to spend today" }),
    el("p", { class: `figure ${over ? "down" : ""}` }, rupees(Math.abs(p.today_left_paise)), over && el("small", { text: " over" })),
    meter(p.spent_today_paise, p.today_paise),
    el("div", { class: "meter-legend" },
      el("span", { text: `${rupees(p.spent_today_paise)} spent today` }),
      el("span", { text: `of ${rupees(p.today_paise)}` })),
    el("p", { class: "note", style: "margin-top:10px", text: month +
      (p.next_payday ? ` · payday ${p.next_payday.in_days ? `in ${plural(p.next_payday.in_days, "day")}` : "today"}` : "") }));
}

// Days still to fill, a one-tap entry for today, and the last few entries saved.
function logCard(m, attrs) {
  const today = state.meta.today;
  const missed = m.by_day.filter((d) => d.day < today && !d.logged).reverse();
  const todayLogged = m.by_day.find((d) => d.day === today)?.logged;
  const fail = (err) => toast(err.message);
  const recent = m.transactions.slice(0, 3);
  return card(attrs,
    cardHead(missed.length ? `${plural(missed.length, "day")} not logged` : "Every day logged",
      el("a", { class: "btn small", href: "#spend" }, "Days")),
    el("div", { class: "quick-chips" },
      el("button", { type: "button", class: "btn small primary",
        onclick: () => (todayLogged ? openEntry(null, { day: today }) : fillDay(today).catch(fail)) },
        todayLogged ? "Add to today" : "Log today"),
      missed.slice(0, 7).map((d) => el("button", { type: "button", class: "btn small missed",
        onclick: () => fillDay(d.day).catch(fail) }, dayLabel(d.day).replace(/ \w+$/, ""))),
      missed.length > 7 && el("span", { class: "note", text: `and ${missed.length - 7} more` })),
    el("p", { class: "label sub-label", text: "Last logged" }),
    recent.length
      ? el("div", { class: "rows" }, recent.map((t) => entryRow(t, true)))
      : el("p", { class: "empty", text: `Nothing logged in ${monthOnly(m.month)} yet.` }));
}

// Paying a commitment asks how much, when and from which account, and logs it under the
// fixed-costs category; "already logged" only marks it paid.
export function payCommitment(c, month) {
  const accounts = state.meta.accounts.filter((a) => a.person_id === c.person_id);
  const options = (accounts.length ? accounts : mine(state.meta.accounts)).map((a) => ({ value: String(a.id), label: a.name }));
  const usual = c.account_id ? String(c.account_id) : defaultAccount(c.person_id);
  openSheet({
    title: `Pay ${c.name}`,
    submitLabel: "Mark paid",
    values: { amount: c.amount_paise / 100, day: state.meta.today,
      account_id: options.some((o) => o.value === usual) ? usual : options[0]?.value ?? "" },
    fields: [
      { name: "amount", label: "Amount (₹)", type: "number", min: 0, half: true },
      { name: "day", label: "Paid on", type: "date", half: true },
      { name: "account_id", label: "Paid from", type: "select",
        options: [...options, { value: "", label: "Already logged, just mark it paid" }],
        hint: (v) => (!v.account_id ? "Nothing is logged" : c.kind === "invest" ? "Logged as money put into investments, not spending"
          : `Logged under ${c.category}, which is not counted as everyday spending`) },
    ],
    async onSubmit(v) {
      await api("POST", `/api/commitments/${c.id}/pay`, { ...v, month });
      await state.refresh();
      toast(`${c.name} marked paid`);
    },
  });
}

// What an income really brought this month (the same as typing it in Plan's income card).
function enterIncome(r) {
  const what = r.title.replace(/^Enter | credited$/g, "");
  openSheet({
    title: `${what} for ${monthOnly(r.month)}`,
    submitLabel: "Save",
    fields: [
      { name: "amount", label: "Credited (₹)", type: "number", min: 0, autofocus: true, placeholder: String(r.amount_paise / 100),
        hint: `The usual is ${money(r.amount_paise)}. Free to spend uses this from now on` },
    ],
    async onSubmit(v) {
      const saved = await api("PUT", `/api/incomes/${r.income_id}/actual`, { month: r.month, amount: v.amount });
      await state.refresh();
      toast(actualSaid(what, r.month, saved));
    },
  });
}

// Paid: the first press asks, the second undoes (and deletes the entry paying logged).
export function paidButton(c, month) {
  let armed = false;
  const btn = el("button", { type: "button", class: "btn small paid", "aria-label": `${c.name} is paid. Press twice to undo.` }, "Paid");
  btn.addEventListener("click", async () => {
    if (!armed) {
      armed = true;
      btn.textContent = "Undo?";
      setTimeout(() => { armed = false; btn.textContent = "Paid"; }, 3000);
      return;
    }
    try {
      await api("POST", `/api/commitments/${c.id}/unpay`, { month });
      await state.refresh();
      toast(`${c.name} is unpaid again`);
    } catch (err) {
      toast(err.message);
    }
  });
  return btn;
}

// This month's fixed costs: the unpaid ones first, soonest (or most overdue) at the top, each with Pay.
function fixedCard(p, attrs) {
  const order = (c) => (c.paid ? 2 : c.in_days == null ? 1 : 0);
  const list = [...p.commitments].sort((a, b) => order(a) - order(b) || (a.in_days ?? 99) - (b.in_days ?? 99));
  const unpaid = list.filter((c) => !c.paid).length;
  const shown = list.slice(0, Math.max(5, unpaid));
  const when = (c) => {
    if (c.paid) return `paid ${dateShort(c.paid.day)}`;
    if (c.in_days == null) return "any day";
    return c.in_days < 0 ? `${plural(-c.in_days, "day")} overdue` : c.in_days === 0 ? "due today" : `due in ${plural(c.in_days, "day")}`;
  };
  return card(attrs,
    cardHead(list.length ? `Fixed costs · ${rupees(p.paid_paise)} of ${rupees(p.needs_paise + p.wants_paise + p.invest_paise)} paid` : "Fixed costs",
      el("a", { class: "btn small", href: "#plan" }, "All")),
    shown.length
      ? el("div", { class: "rows" }, shown.map((c) => el("div", { class: "todo" },
          row({
            title: c.name,
            sub: [el("span", { class: !c.paid && c.in_days != null && c.in_days <= 3 ? "down" : "", text: when(c) }),
              c.loan && ` · ${rupees(c.loan.owed_paise)} left on ${c.loan.name}`],
            amount: money(c.paid ? c.paid.amount_paise : c.amount_paise),
          }),
          c.paid ? paidButton(c, p.month)
            : el("button", { type: "button", class: "btn small primary", onclick: () => payCommitment(c, p.month) }, "Pay"))))
      : el("p", { class: "empty", text: "Rent, EMIs, bills, subscriptions and SIPs added in Plan show here, with a Pay button for each month." }),
    list.length > shown.length && el("p", { class: "note", style: "margin-top:10px", text: `and ${list.length - shown.length} more paid` }));
}

// Where the money went: the top everyday categories. Fixed costs (rent, EMIs, SIPs) are never
// ranked among them; with the eye on they are one slice of their own, last, in FIXED_COLOR.
// The eye repaints this card alone.
function hogCard(m, attrs) {
  const cats = m.by_category.filter((c) => !c.fixed);
  const fixed = showFixed() ? m.by_category.filter((c) => c.fixed).reduce((s, c) => s + c.paise, 0) : 0;
  const top = cats.slice(0, 4);
  const rest = cats.slice(4).reduce((s, c) => s + c.paise, 0);
  const total = cats.reduce((s, c) => s + c.paise, 0) + fixed;
  const colors = categoryColors(top.map((c) => c.name));
  const parts = [...top.map((c, i) => ({ label: c.name, paise: c.paise, color: colors[i] })),
    ...(rest ? [{ label: "Other", paise: rest, color: "var(--s-owed)" }] : []),
    ...(fixed ? [{ label: "Fixed costs", paise: fixed, color: FIXED_COLOR }] : [])];
  const node = card(attrs,
    cardHead(`Where it went in ${monthOnly(m.month)}`, fixedToggle(() => node.replaceWith(hogCard(m, attrs)))),
    parts.length ? pie(parts, total, rupees(total)) : el("p", { class: "empty", text: "Nothing logged this month yet." }));
  return node;
}

function goalsCard(goals, attrs) {
  const open = goals.filter((g) => !g.done).slice(0, 3);
  return card(attrs,
    cardHead("Goals", el("a", { class: "btn small", href: "#plan" }, "All")),
    open.length
      ? el("div", { class: "goal-list" }, open.map((g) => el("div", { class: "goal" },
          el("div", { class: "goal-head" },
            el("span", { class: "row-title", text: g.name }),
            el("span", { class: "muted", text: `${pct(g.saved_paise, g.target_paise)}%` })),
          meter(g.saved_paise, g.target_paise),
          el("p", { class: "note", text: `${rupees(g.saved_paise)} of ${rupees(g.target_paise)}` }))))
      : el("p", { class: "empty", text: goals.length ? "Every goal reached." : "Saving for something? Add it in Plan." }));
}

export async function render(host) {
  const ym = thisMonth();
  const [month, plan, reminders, goals] = await Promise.all([
    api("GET", `/api/month?m=${ym}${whoQuery("&")}`),
    api("GET", `/api/plan?m=${ym}${whoQuery("&")}`),
    api("GET", `/api/reminders${whoQuery()}`),
    api("GET", `/api/goals${whoQuery()}`),
  ]);
  const todo = reminders.filter((r) => r.due);

  // Left column: today's allowance over the log tile; the spending pie stands tall beside them
  // (placed by CSS, so on a phone it comes after the log tile).
  host.replaceChildren(el("div", { class: "grid compact home" },
    state.meta.demo && el("p", { class: "note banner", text: "Demo with made-up data for a two-person household, Aarav and Meera. It resets every time the demo starts." }),

    todayCard(plan, { class: "span-7 fill" }),
    logCard(month, { class: "span-7 fill" }),
    hogCard(month, { class: "tall fill" }),

    todo.length ? card({ class: "attention" },
      cardHead(`Reminders (${todo.length})`, el("button", { type: "button", class: "btn small", onclick: () => show("reminders") }, "All")),
      el("div", { class: "rows" }, todo.map((r) => {
        if (r.income_id != null) return reminderRow(r, multiPerson(), () => enterIncome(r));
        const c = r.commitment_id != null && plan.commitments.find((x) => x.id === r.commitment_id);
        return reminderRow(r, multiPerson(), c && (() => payCommitment(c, r.month ?? plan.month)));
      }))) : null,

    fixedCard(plan, { class: "span-6 fill" }),
    goalsCard(goals, { class: "span-6 fill" })));
}
