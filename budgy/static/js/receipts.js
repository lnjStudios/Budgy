// Bills on an entry: the "Bills and receipts" block of the entry sheet. Drop files on the sheet,
// paste a screenshot, choose files, or pick a bill sent to the Telegram chat. Nothing is stored
// until the entry is saved; then save(id) uploads each new file as a document filed with the entry
// (/api/documents?transaction_id=), attaches each Telegram bill (/api/inbox/:id/attach, which also
// drops what Review proposed from it) and deletes each one removed. Also opens the web addresses
// typed in the entry's "Links and references".

import { el, icon, api, upload, sizeText, dateShort } from "./core.js";
import { toast } from "./ui.js";

export const TYPES = [".pdf", ".jpg", ".jpeg", ".png", ".webp", ".heic", ".csv", ".txt", ".xls", ".xlsx"];
export const MAX_BYTES = 20 * 1024 * 1024;
const WEB = /^https?:\/\/[^\s]+$/i;

const ext = (name = "") => (name.includes(".") ? name.slice(name.lastIndexOf(".")).toLowerCase() : "");
const isImage = (mime, name) => /^image\/(jpeg|png|webp|gif)$/.test(mime || "") || [".jpg", ".jpeg", ".png", ".webp"].includes(ext(name));
const badge = (name, mime) => el("span", { class: "bill-thumb file", text: mime === "application/pdf" ? "PDF" : (ext(name).slice(1) || "file").toUpperCase() });

// A small picture of the bill, or a badge saying what kind of file it is.
export function thumb(src, mime, name) {
  if (!isImage(mime, name)) return badge(name, mime);
  const img = el("img", { class: "bill-thumb", src, alt: "" });
  img.addEventListener("error", () => img.replaceWith(badge(name, mime)));   // HEIC and the like
  return img;
}

// Dropping a file anywhere else in the app would make the browser open it in place of Budgy.
for (const type of ["dragover", "drop"]) {
  window.addEventListener(type, (e) => { if (e.dataTransfer?.types.includes("Files")) e.preventDefault(); });
}

// Web addresses among the entry's links, as links that open in a new tab.
export function linkList(text) {
  const urls = String(text || "").split("\n").map((l) => l.trim()).filter((l) => WEB.test(l));
  return urls.map((u) => {
    let shown = u;
    try {
      const url = new URL(u);
      shown = url.hostname.replace(/^www\./, "") + (url.pathname.length > 1 ? url.pathname : "");
    } catch { /* shown as typed */ }
    return el("a", { class: "link bill-link", href: u, target: "_blank", rel: "noopener noreferrer", title: u },
      shown.length > 40 ? `${shown.slice(0, 39)}…` : shown);
  });
}

// saved: the entry's stored bills (/api/transactions/:id/documents).
export function billBox(saved = []) {
  const items = saved.map((d) => ({ kind: "saved", ...d }));
  const removed = [];
  const list = el("div", { class: "bills" });
  const picker = el("div", { class: "bill-picker", hidden: true });
  const chooser = el("input", { type: "file", multiple: true, accept: TYPES.join(","), hidden: true,
    onchange: () => { add([...chooser.files]); chooser.value = ""; } });
  const drop = el("button", { type: "button", class: "bill-drop", onclick: () => chooser.click() },
    "Drop bills here, paste a screenshot (Ctrl+V), or click to choose files");
  const links = el("div", { class: "bill-links", hidden: true });

  function add(files) {
    const bad = [];
    files.forEach((f, i) => {
      if (!TYPES.includes(ext(f.name))) return bad.push(`${f.name} is not a PDF, photo, CSV or Excel file`);
      if (f.size > MAX_BYTES) return bad.push(`${f.name} is larger than 20 MB`);
      // A pasted screenshot is always "image.png"; give each its own name.
      const file = f.name === "image.png" ? new File([f], `pasted-${Date.now()}-${i + 1}.png`, { type: f.type }) : f;
      items.push({ kind: "file", file, url: isImage(file.type, file.name) ? URL.createObjectURL(file) : null });
    });
    if (bad.length) toast(bad.join(". ") + ".");
    render();
  }

  function remove(item) {
    items.splice(items.indexOf(item), 1);
    if (item.kind === "saved") removed.push(item);
    if (item.url) URL.revokeObjectURL(item.url);
    render();
  }

  function row(item) {
    const parts = {
      saved: () => [thumb(`/api/documents/${item.id}/file`, item.mime, item.filename),
        el("a", { class: "link", href: `/api/documents/${item.id}/file` }, item.filename), sizeText(item.size)],
      file: () => [item.url ? thumb(item.url, item.file.type, item.file.name) : badge(item.file.name, item.file.type),
        item.file.name, `${sizeText(item.file.size)}, stored when you save`],
      telegram: () => [thumb(`/api/inbox/${item.id}/audio`, item.mime, ""),
        `From Telegram, ${dateShort(item.sent_at.slice(0, 10))}`, item.text || item.transcript || "Attached when you save"],
    }[item.kind]();
    const [pic, name, sub] = parts;
    return el("div", { class: "bill" }, pic,
      el("span", { class: "bill-name" }, name, el("small", { text: sub })),
      el("button", { type: "button", class: "icon-btn small", title: "Remove", "aria-label": "Remove", onclick: () => remove(item) }, icon("close")));
  }

  function render() {
    list.replaceChildren(...items.map(row));
    list.hidden = !items.length;
  }

  async function openPicker() {
    if (!picker.hidden) {
      picker.hidden = true;
      return;
    }
    let bills;
    try {
      bills = await api("GET", "/api/inbox/bills");
    } catch (err) {
      return toast(err.message);
    }
    const taken = new Set(items.filter((i) => i.kind === "telegram").map((i) => i.id));
    bills = bills.filter((b) => !taken.has(b.id));
    picker.replaceChildren(bills.length
      ? el("div", { class: "bills" }, bills.map((b) => el("div", { class: "bill" },
          thumb(`/api/inbox/${b.id}/audio`, b.mime, ""),
          el("span", { class: "bill-name" }, `${dateShort(b.sent_at.slice(0, 10))}, ${b.sent_at.slice(11, 16)} · ${b.sender || "the chat"}`,
            el("small", { text: b.text || b.transcript || "No caption" })),
          el("button", { type: "button", class: "btn small", onclick: () => {
            items.push({ kind: "telegram", ...b });
            picker.hidden = true;
            render();
          } }, "Attach"))))
      : el("p", { class: "note", text: "No bills from Telegram are waiting. Send a photo or PDF of a bill to the chat, then Sync in Spend > Review." }));
    picker.hidden = false;
  }

  const node = el("div", { class: "bill-box" },
    links,
    el("div", { class: "bill-head" },
      el("span", { class: "bill-label", text: "Bills and receipts" }),
      el("button", { type: "button", class: "btn small", onclick: openPicker }, "From Telegram")),
    drop, chooser, list, picker);
  render();

  return {
    node,
    // Listen on the whole sheet: files dropped or pasted anywhere on it are taken.
    listen(form, linksOf) {
      form.addEventListener("paste", (e) => {
        const files = [...(e.clipboardData?.files || [])];
        if (!files.length) return;
        e.preventDefault();
        add(files);
      });
      form.addEventListener("dragover", (e) => {
        if (!e.dataTransfer?.types.includes("Files")) return;
        e.preventDefault();
        drop.classList.add("over");
      });
      form.addEventListener("dragleave", (e) => { if (!form.contains(e.relatedTarget)) drop.classList.remove("over"); });
      form.addEventListener("drop", (e) => {
        drop.classList.remove("over");
        if (!e.dataTransfer?.files.length) return;
        e.preventDefault();
        add([...e.dataTransfer.files]);
      });
      const showLinks = () => {
        const found = linkList(linksOf());
        links.replaceChildren(el("span", { class: "bill-label", text: "Open" }), ...found);
        links.hidden = !found.length;
      };
      form.addEventListener("input", showLinks);
      showLinks();
    },
    // Store what changed against the saved entry. Returns what could not be done, in words.
    async save(txnId) {
      const failed = [];
      const attempt = async (what, fn) => {
        try { await fn(); } catch (err) { failed.push(`${what}: ${err.message}`); }
      };
      for (const item of items) {
        if (item.kind === "file") await attempt(item.file.name, () => upload("/api/documents", { transaction_id: txnId }, item.file));
        if (item.kind === "telegram") await attempt("the bill from Telegram", () => api("POST", `/api/inbox/${item.id}/attach`, { transaction_id: txnId }));
      }
      for (const d of removed) await attempt(d.filename, () => api("DELETE", `/api/documents/${d.id}`));
      return failed;
    },
  };
}
