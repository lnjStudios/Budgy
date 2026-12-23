"""A drawer for bills, statements and tax proofs, filed by type and financial year
(Spend > Review > Documents).

Bills come with their entry (the entry sheet, or a photo sent in Telegram), bank statements when
one is matched (statement.py), anything else is dropped on the tab. What a file is gets worked out
from its name and first page with plain rules on this computer (`guess`); it can be changed after.

The file is stored untouched in a folder beside the database (data/budgy-documents/);
the database row holds what it is, whose it is and, optionally, the amount, so the
proofs for a financial year can be listed and totalled when it is time to file.
"""

import re
import uuid
from datetime import date, datetime

from . import db
from .db import ValidationError

KINDS = {   # key: (one, the group's heading)
    "receipt": ("Bill or receipt", "Bills and receipts"),
    "statement": ("Bank statement", "Bank statements"),
    "investment": ("Investment report", "Investment reports"),
    "tax": ("Tax proof (80C, 80D, HRA)", "Tax proofs"),
    "salary": ("Payslip or Form 16", "Payslips and Form 16"),
    "other": ("Something else", "Everything else"),
}
# The first that fits wins. A bank statement names shops, brokers and insurers in its rows, so
# it is told apart (by its own heading) before anything that looks for those.
HINTS = [(kind, re.compile(words)) for kind, words in (
    ("salary", r"\bpay ?slip|\bsalary slip|\bform (no\.? ?)?16\b"),
    ("investment", r"\bconsolidated account statement|\bcas\b"),
    ("statement", r"\bstatement of account|\baccount ?statement|\bbank ?statement"),
    ("tax", r"\b80 ?(c|d|g|ccd)\b|\brent receipt|\bhra\b|\bpremium (paid|receipt|certificate)|\bform (no\.? ?)?26 ?as\b|"
            r"\bannual information statement|\btds certificate|\bform (no\.? ?)?16 ?a\b|\binterest certificate|\btax saver|\bitr\b|\bchallan\b"),
    ("investment", r"\bwint|\bzerodha|\bgroww|\bmutual funds?\b|\bdemat\b|\bnsdl\b|\bcdsl\b|\bcams\b|\bkfin|\bcontract note|\bfolio\b|"
                   r"\bholdings?\b|\bcapital gains?\b|\bbonds?\b|\bportfolio\b"),
    ("receipt", r"\binvoice|\breceipt|\bbill\b|\border (id|no|number|summary)|\bgstin\b|\bamount paid|\btelegram \d"),
)]
TYPES = {
    ".pdf": "application/pdf",
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp",
    ".heic": "image/heic",
    ".csv": "text/csv", ".txt": "text/plain",
    ".xls": "application/vnd.ms-excel",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
MAX_BYTES = 20 * 1024 * 1024


def folder():
    return db.sibling_path("-documents")


def financial_year(day):
    """India's financial year runs April to March: 2026-11-14 is in "2026-27"."""
    d = date.fromisoformat(day)
    start = d.year if d.month >= 4 else d.year - 1
    return f"{start}-{(start + 1) % 100:02d}"


def kinds():
    return [{"key": k, "label": one, "group": many} for k, (one, many) in KINDS.items()]


def _words(text):
    return re.sub(r"[\s_\-]+", " ", str(text)).casefold()


def guess(filename, content):
    """What kind of document a file is, from its name, else its first page; nothing leaves this computer."""
    name = _words(filename.rsplit(".", 1)[0])
    ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    page = ""
    if ext == ".pdf":
        from . import statement   # statement builds on this module
        try:
            page = _words(statement.pdf_text(content, pages=1))[:6000]
        except (statement.Locked, ValidationError):
            pass   # locked or damaged: the name has to do
    elif ext in (".csv", ".txt"):
        page = _words(content[:6000].decode("utf-8", "replace"))
    for text in (name, page):
        found = next((kind for kind, words in HINTS if words.search(text)), None)
        if found:
            return found
    return "receipt" if TYPES.get(ext, "").startswith("image/") else "other"


def _title(filename):
    """A file's name as a title: no extension, no dashes."""
    return re.sub(r"[\s_\-]+", " ", filename.rsplit(".", 1)[0]).strip()[:80] or "Document"


def _clean(conn, data):
    data = db.as_object(data)
    amount = data.get("amount")
    note = str(data.get("note") or "").strip()
    if len(note) > 300:
        raise ValidationError("Keep the note under 300 characters.")
    day = db.clean_day(data.get("day"))
    return {
        "title": db.clean_name(data.get("title"), "document", 80),
        "kind": db.clean_choice(data.get("kind", "receipt"), KINDS, "Choose what kind of document this is."),
        "person_id": db.clean_ref(conn, "people", data.get("person_id"),
                                  "Choose whose document this is.", required=False),
        "day": day,
        "fy": financial_year(day),
        "amount_paise": None if amount in (None, "") else db.to_paise(amount, "amount", allow_zero=True),
        "note": note,
    }


def _safe_filename(name):
    name = re.sub(r"[^\w.\- ]", "_", str(name or "").split("/")[-1].split("\\")[-1], flags=re.ASCII).strip(" .")
    return name[:120] or "document"


def add(conn, data, content):
    """Store an uploaded file. `data` carries the form fields plus the original filename, and
    `transaction_id` when it is the bill for an entry (added from the entry sheet or Review).
    What is left out is worked out: the type from the file, the title from its name, dated today."""
    data = db.as_object(data)
    txn_id = db.clean_ref(conn, "transactions", data.get("transaction_id"), "That entry no longer exists.", required=False)
    if txn_id:   # what the form leaves out is taken from the entry
        data = {**bill_fields(conn, txn_id), **{k: v for k, v in data.items() if v not in (None, "")}}
    filename = _safe_filename(data.get("filename"))
    ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in TYPES:
        raise ValidationError("That kind of file cannot be stored. Use a PDF, a photo, or a CSV or Excel file.")
    if not content:
        raise ValidationError("Choose a file to store.")
    if len(content) > MAX_BYTES:
        raise ValidationError("That file is larger than 20 MB.")
    d = {**_clean(conn, {**data, "kind": data.get("kind") or guess(filename, content), "title": data.get("title") or _title(filename),
                         "day": data.get("day") or db.today().isoformat()}), "transaction_id": txn_id}

    stored = uuid.uuid4().hex + ext
    folder().mkdir(parents=True, exist_ok=True)
    (folder() / stored).write_bytes(content)
    with conn:
        cur = conn.execute(
            """INSERT INTO documents (title, kind, person_id, day, fy, amount_paise, note,
                                      filename, stored, mime, size, created_at, transaction_id)
               VALUES (:title, :kind, :person_id, :day, :fy, :amount_paise, :note,
                       :filename, :stored, :mime, :size, :created_at, :transaction_id)""",
            {**d, "filename": filename, "stored": stored, "mime": TYPES[ext], "size": len(content),
             "created_at": datetime.now().isoformat(timespec="seconds")})
    return {**d, "id": cur.lastrowid, "filename": filename}


def bill_fields(conn, txn_id):
    """Form fields filing a bill under an entry: named after it, dated and owned like it."""
    t = conn.execute("""SELECT t.day, t.note, t.kind, t.person, c.name AS category, a.person_id
                        FROM transactions t JOIN accounts a ON a.id = t.account_id
                        LEFT JOIN categories c ON c.id = t.category_id WHERE t.id = ?""", (txn_id,)).fetchone()
    if not t:
        raise ValidationError("That entry no longer exists.")
    title = t["note"] or t["category"] or (t["person"] and f"{t['kind'].capitalize()}, {t['person']}") or "Bill"
    return {"title": title[:80], "kind": "receipt", "day": t["day"], "person_id": t["person_id"]}


def for_entry(conn, txn_id):
    """The bills stored for one entry, oldest first."""
    return [dict(r) for r in conn.execute(
        """SELECT id, title, filename, mime, size FROM documents WHERE transaction_id = ? ORDER BY id""", (txn_id,))]


def update(conn, doc_id, data):
    if not conn.execute("SELECT 1 FROM documents WHERE id = ?", (doc_id,)).fetchone():
        return None
    d = _clean(conn, data)
    with conn:
        conn.execute(
            """UPDATE documents SET title = :title, kind = :kind, person_id = :person_id, day = :day,
               fy = :fy, amount_paise = :amount_paise, note = :note WHERE id = :id""", {**d, "id": doc_id})
    return {**d, "id": doc_id}


def delete(conn, doc_id):
    row = conn.execute("SELECT stored FROM documents WHERE id = ?", (doc_id,)).fetchone()
    if not row:
        return False
    with conn:
        conn.execute("DELETE FROM documents WHERE id = ?", (doc_id,))
    (folder() / row["stored"]).unlink(missing_ok=True)
    return True


def read_file(conn, doc_id):
    """(filename, mime, bytes) for a stored document, or None."""
    row = conn.execute("SELECT filename, stored, mime FROM documents WHERE id = ?", (doc_id,)).fetchone()
    path = folder() / row["stored"] if row else None
    if not path or not path.is_file():
        return None
    return row["filename"], row["mime"], path.read_bytes()


def listing(conn, fy=None, who=None, today=None):
    """Documents for one financial year (the current one by default, or "all"), newest first, each
    with the entry it is the bill for, the statement merge it came with, and whether its file is gone."""
    current = financial_year((today or db.today()).isoformat())
    years = sorted({r["fy"] for r in conn.execute("SELECT DISTINCT fy FROM documents")} | {current},
                   reverse=True)
    fy = fy if fy in years or fy == "all" else current
    own, args = (" AND (d.person_id = ? OR d.person_id IS NULL)", [who]) if who is not None else ("", [])
    docs = [dict(r) for r in conn.execute(
        f"""SELECT d.id, d.title, d.kind, d.person_id, p.name AS person, d.day, d.fy,
                   COALESCE(d.amount_paise, t.amount_paise) AS amount_paise, d.amount_paise AS own_paise,
                   d.note, d.filename, d.stored, d.mime, d.size, d.transaction_id,
                   COALESCE(NULLIF(t.note, ''), c.name, t.person) AS entry, a.name AS entry_account,
                   s.merged_at, s.id IS NOT NULL AS matched
            FROM documents d LEFT JOIN people p ON p.id = d.person_id
            LEFT JOIN transactions t ON t.id = d.transaction_id LEFT JOIN accounts a ON a.id = t.account_id
            LEFT JOIN categories c ON c.id = t.category_id LEFT JOIN statements s ON s.document_id = d.id
            WHERE ? IN (d.fy, 'all'){own} ORDER BY d.day DESC, d.id DESC""", (fy, *args))]
    for d in docs:
        d["missing"] = not (folder() / d.pop("stored")).is_file()
    totals = []
    for key, (_, group) in KINDS.items():
        mine = [d for d in docs if d["kind"] == key]
        if mine:
            totals.append({"key": key, "label": group, "count": len(mine),
                           "paise": sum(d["amount_paise"] or 0 for d in mine)})
    return {"fy": fy, "years": years, "documents": docs, "totals": totals}
