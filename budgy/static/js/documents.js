// Spend > Review > Documents: every paper Budgy keeps, by type. Bills arrive with their entry (the
// entry sheet, or a photo sent in Telegram) and bank statements when one is matched; anything else
// is dropped here and filed by what it is (documents.guess). Filed by financial year for tax time.

import { el, icon, api, upload, state, money, dateShort, dateFull, longMonth, plural, sizeText, defaultPerson, peopleOptions, multiPerson } from "./core.js";
import { card, cardHead, openSheet, toast } from "./ui.js";
import { openEntry } from "./entry.js";
import { thumb, TYPES, MAX_BYTES } from "./receipts.js";

// Kept while you move between tabs.
const ui = { fy: "", kind: "", q: "" };
const kindOf = (key) => state.meta.document_kinds.find((k) => k.key === key);
const ext = (name) => name.slice(name.lastIndexOf(".")).toLowerCase();

// Dropped files are stored one by one; the type, title and date are filled in and can be changed after.
async function store(files) {
  const done = [], failed = [];
  for (const file of files) {
    if (!TYPES.includes(ext(file.name))) failed.push(`${file.name} is not a PDF, photo, CSV or Excel file`);
    else if (file.size > MAX_BYTES) failed.push(`${file.name} is larger than 20 MB`);
    else {
      try {
        done.push(await upload("/api/documents", { person_id: defaultPerson() }, file));
      } catch (err) {
        failed.push(`${file.name}: ${err.message}`);
      }
    }
  }
  if (done.length) Object.assign(ui, { fy: done[0].fy, kind: "", q: "" });
  await state.refresh();
  const said = done.length === 1 ? `Filed under ${kindOf(done[0].kind).group}` : done.length ? `${plural(done.length, "file")} filed` : "";
  toast([said, ...failed].filter(Boolean).join(". "));
}

function documentSheet(d) {
  openSheet({
    title: d.title,
    values: { title: d.title, kind: d.kind, day: d.day, amount: d.own_paise == null ? "" : d.own_paise / 100, person_id: d.person_id ?? "", note: d.note },
    intro: el("div", { class: "sheet-extra inline", style: "margin:0 0 16px" },
      d.missing ? el("p", { class: "note wait", text: `Its file (${d.filename}) is no longer in the documents folder.` })
        : el("a", { class: "btn small", href: `/api/documents/${d.id}/file`, title: d.filename }, icon("download"), `Download (${sizeText(d.size)})`),
      d.transaction_id && el("button", { type: "button", class: "btn small", onclick: async () => {
        try {
          await openEntry(await api("GET", `/api/transactions/${d.transaction_id}`));
        } catch (err) {
          toast(err.message);
        }
      } }, "Open its entry")),
    fields: [
      { name: "title", label: "What is it", maxlength: 80 },
      { name: "kind", label: "Type", type: "select", half: true, options: state.meta.document_kinds.map((k) => ({ value: k.key, label: k.label })) },
      { name: "day", label: "Dated", type: "date", half: true, tip: "Decides the financial year it is filed under" },
      { name: "amount", label: "Amount (₹)", type: "number", min: 0, half: true,
        placeholder: d.transaction_id && d.amount_paise != null ? `${d.amount_paise / 100}, from its entry` : "Optional" },
      { name: "person_id", label: "Whose", type: "select", half: true, options: [{ value: "", label: "Everyone" }, ...peopleOptions()] },
      { name: "note", label: "Note", maxlength: 300, placeholder: "Section, policy number, anything useful at filing time" },
    ],
    async onSubmit(v) {
      await api("PUT", `/api/documents/${d.id}`, v);
      await state.refresh();
      toast("Document saved");
    },
    async onDelete() {
      await api("DELETE", `/api/documents/${d.id}`);
      await state.refresh();
      toast("Document deleted");
    },
    deleteLabel: "Delete document and file",
  });
}

function docRow(d) {
  const from = d.transaction_id ? `with ${d.entry ?? "an entry"}${d.entry_account ? ` on ${d.entry_account}` : ""}`
    : d.matched ? (d.merged_at ? `merged ${dateShort(d.merged_at.slice(0, 10))}` : "being matched") : null;
  return el("div", { class: "doc-row" },
    thumb(d.missing ? "" : `/api/documents/${d.id}/file`, d.missing ? "" : d.mime, d.missing ? "" : d.filename),
    el("button", { type: "button", class: "doc-open", onclick: () => documentSheet(d), "aria-label": `Open ${d.title}` },
      el("b", { text: d.title }),
      el("small", {}, [dateFull(d.day), from, multiPerson() && d.person, d.note].filter(Boolean).join(" · "),
        /^telegram-/.test(d.filename) && el("span", { class: "chip", text: "Telegram" }),
        d.missing && el("span", { class: "chip due", title: `${d.filename} is no longer in the documents folder`, text: "file missing" }))),
    el("span", { class: "merge-amount", text: d.amount_paise == null ? "" : money(d.amount_paise) }),
    d.missing ? el("span") : el("a", { class: "icon-btn small", href: `/api/documents/${d.id}/file`, title: `Download ${d.filename}`, "aria-label": `Download ${d.title}` }, icon("download")));
}

// One type: bills, which come in numbers, under their months; the rest as they are.
function group(kind, docs) {
  const total = docs.reduce((sum, d) => sum + (d.amount_paise ?? 0), 0);
  const months = kind.key === "receipt" ? [...new Set(docs.map((d) => d.day.slice(0, 7)))] : [null];
  return card({},
    cardHead(kind.group, el("span", { class: "note", text: [plural(docs.length, "file"), total && money(total)].filter(Boolean).join(" · ") })),
    months.map((m) => [m && el("div", { class: "day-head" }, el("span", { text: longMonth(m) })),
      el("div", { class: "doc-rows" }, docs.filter((d) => !m || d.day.startsWith(m)).map(docRow))]));
}

export function documentsView() {
  const host = el("div", {}, el("p", { class: "empty", text: "Loading…" }));
  const query = new URLSearchParams({ ...(ui.fy && { fy: ui.fy }), ...(state.who && { who: state.who }) });
  api("GET", `/api/documents?${query}`).then((data) => host.replaceChildren(drawer(data)))
    .catch((err) => host.replaceChildren(el("p", { class: "card empty", role: "alert", text: err.message })));

  function drawer(data) {
    const chooser = el("input", { type: "file", multiple: true, accept: TYPES.join(","), hidden: true,
      onchange: () => { const files = [...chooser.files]; chooser.value = ""; store(files); } });
    const drop = el("button", { type: "button", class: "bill-drop statement-drop", onclick: () => chooser.click() },
      el("b", { text: "Drop anything worth keeping" }),
      el("span", { text: "Tax proofs, payslips, reports, warranties. Each is filed by what it is; click one to change that." }));
    const year = el("select", { class: "input select small", "aria-label": "Financial year", onchange: () => { ui.fy = year.value; state.refresh(); } },
      data.years.map((y) => el("option", { value: y, text: `FY ${y}`, selected: y === data.fy })),
      el("option", { value: "all", text: "All years", selected: data.fy === "all" }));
    const pills = el("div", { class: "seg small scroll", role: "group", "aria-label": "Type" });
    const search = el("input", { class: "input", type: "search", placeholder: "Search", "aria-label": "Search documents", value: ui.q,
      oninput: () => { ui.q = search.value; draw(); } });
    const list = el("div", { class: "grid" });
    if (ui.kind && !data.totals.some((t) => t.key === ui.kind)) ui.kind = "";

    function draw() {
      const q = ui.q.trim().toLowerCase();
      pills.replaceChildren(...[["", "All", data.documents.length], ...data.totals.map((t) => [t.key, t.label, t.count])].map(([key, label, n]) =>
        el("button", { type: "button", "aria-pressed": String(ui.kind === key), onclick: () => { ui.kind = key; draw(); } }, `${label} (${n})`)));
      const shown = data.documents.filter((d) => (!ui.kind || d.kind === ui.kind)
        && (!q || [d.title, d.note, d.filename, d.entry, d.person].some((t) => t?.toLowerCase().includes(q))));
      const groups = state.meta.document_kinds.map((k) => [k, shown.filter((d) => d.kind === k.key)]).filter(([, docs]) => docs.length);
      list.replaceChildren(...(groups.length ? groups.map(([k, docs]) => group(k, docs))
        : [card({}, el("p", { class: "empty", text: q ? "Nothing matches." : data.fy === "all" ? "Nothing kept yet." : `Nothing kept for FY ${data.fy} yet.` }))]));
    }
    draw();

    const node = el("div", {},
      card({ class: "doc-top" }, drop, chooser, el("div", { class: "doc-bar" }, pills, search, year)),
      list);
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
      store([...e.dataTransfer.files]);
    });
    return node;
  }
  return host;
}
