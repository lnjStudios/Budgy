// Boot, navigation, the person picker and the theme switch.

import { $, el, icon, api, state, whoQuery } from "./core.js";
import { openSheet, hideTip, toast, installTips } from "./ui.js";
import { installPicker } from "./picker.js";
import { openEntry } from "./entry.js";
import * as home from "./home.js";
import * as spend from "./spend.js";
import * as wealth from "./wealth.js";
import * as plan from "./plan.js";
import * as prefs from "./prefs.js";

const SCREENS = [
  ["home", "Home", home],
  ["spend", "Spend", spend],
  ["wealth", "Wealth", wealth],
  ["plan", "Plan", plan],
];
// Preferences is reached from the button at the top right, not from the tabs.
const PREFS = ["prefs", "Prefs", prefs];
const ADD_PERSON = "__add";

const current = () => [...SCREENS, PREFS].find(([key]) => "#" + key === location.hash) || SCREENS[0];

async function draw() {
  hideTip();
  const [key, , screen] = current();
  $("prefs-btn").toggleAttribute("aria-current", key === "prefs");
  for (const a of $("nav").children) {
    if (a.dataset.key === key) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  }
  try {
    await screen.render($("view"));
  } catch (err) {
    $("view").replaceChildren(el("p", { class: "card empty", role: "alert", text: err.message }));
  }
}

function fillWho() {
  const select = $("who");
  select.replaceChildren(
    el("option", { value: "", text: "Everyone" }),
    ...state.meta.people.map((p) => el("option", { value: p.id, text: p.name })),
    el("option", { value: ADD_PERSON, text: "Add a person…" }));
  select.value = state.who;
}

async function refresh() {
  state.meta = await api("GET", `/api/meta${whoQuery()}`);   // tags: only the selected person's
  if (state.who && !state.meta.people.some((p) => String(p.id) === state.who)) {
    state.who = "";
    state.meta = await api("GET", "/api/meta");
  }
  fillWho();
  await draw();
}

function addPerson() {
  openSheet({
    title: "Add a person",
    fields: [{ name: "name", label: "Name", placeholder: "A family member", maxlength: 40, autofocus: true,
      hint: "They get their own income, commitments, accounts and holdings" }],
    async onSubmit(v) {
      const person = await api("POST", "/api/people", v);
      state.who = String(person.id);
      await refresh();
      toast(`${person.name} added`);
    },
  });
}

async function start() {
  state.refresh = refresh;
  installPicker();
  installTips();
  $("nav").replaceChildren(...SCREENS.map(([key, label]) =>
    el("a", { href: "#" + key, "data-key": key }, icon(key), label)));
  $("add-btn").prepend(icon("plus"));
  $("add-btn").addEventListener("click", () => openEntry());
  $("prefs-btn").append(icon("prefs"));

  $("who").addEventListener("change", (e) => {
    if (e.target.value === ADD_PERSON) {
      e.target.value = state.who;
      return addPerson();
    }
    state.who = e.target.value;
    refresh().catch((err) => toast(err.message));
  });
  window.addEventListener("hashchange", () => { draw(); window.scrollTo(0, 0); });

  try {
    // Open on the person chosen in Preferences, if there is one.
    state.meta = await api("GET", "/api/meta");
    state.who = state.meta.prefs.start_who || "";
    await refresh();
  } catch (err) {
    $("view").replaceChildren(el("p", { class: "card empty", role: "alert", text: err.message }));
    return;
  }
  $("demo-badge").hidden = !state.meta.demo;

  // A message handed back by a redirect (the Kite login returns this way).
  const note = new URLSearchParams(location.search).get("note");
  if (note) {
    toast(note);
    history.replaceState(null, "", location.pathname + location.hash);
  }
}

start();
