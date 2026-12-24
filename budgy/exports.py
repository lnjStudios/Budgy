"""Export and import (Prefs > General > Import / export): one person, or the whole household, as a
zip locked with a password the owner types. Budgy never keeps that password, so only whoever
remembers it can open the file again.

An export of everyone is a backup (backup._zip) under that password. A person's export is the
database with everyone else carved out of a copy (`_carve`: db.purge_person for each of the
others; money moved between their accounts and someone else's folds into the starting balance,
as deleting an account does), vacuumed so nothing of the others stays in free pages, with only
their documents.

Importing reads any Budgy zip: an export, or a backup (with no password typed, this Budgy's
recovery key is tried). One of its people joins this Budgy as a new person with everything of
theirs (`_merge`: their rows copied in under new ids), or a file of the whole household replaces
everything here, as a restore does (backup.restore).
"""

import re
import sqlite3
import tempfile
import uuid
from datetime import datetime
from pathlib import Path

from . import backup, db, documents
from .db import ValidationError

MIN_PASSWORD = 8
MAX_BYTES = 500 * 1024 * 1024          # an import's upload

PERSON_README = """Budgy export of {who}, made {made}.

Everything except this README is encrypted (AES-256) with the password typed when it was
made. Budgy does not keep that password and nobody can reset it: without it nothing in here
can be opened, by anyone.

What is inside:
  budgy.db     {who}'s accounts with their entries, income, commitments, holdings, bonds,
               goals, usual day, reminders, categories and places; nobody else's
  documents/   {who}'s bills, statements and tax documents
  manifest.json

To bring {who} back: in Budgy, Prefs > General > People > Add (From an export file), or
Prefs > General > Import / export > Import. They join as a person of their own.
"""


def _password(data):
    password = data.get("password")
    if not isinstance(password, str) or len(password) < MIN_PASSWORD:
        raise ValidationError(f"Choose a password of at least {MIN_PASSWORD} characters, one you will remember: "
                              "a pet's name with a date works well.")
    if len(password) > 200:
        raise ValidationError("Keep the password under 200 characters.")
    return password


def _connect(path):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _slug(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "person"


def _counts(conn, person_id):
    one = lambda sql: conn.execute(sql, (person_id,)).fetchone()[0]
    return {"entries": one("SELECT COUNT(*) FROM transactions WHERE account_id IN (SELECT id FROM accounts WHERE person_id = ?)"),
            "accounts": one("SELECT COUNT(*) FROM accounts WHERE person_id = ?"),
            "holdings": one("SELECT COUNT(*) FROM holdings WHERE person_id = ?"),
            "documents": one("SELECT COUNT(*) FROM documents WHERE person_id = ?")}


def _carve(conn, keep):
    """Leave only `keep` and what is theirs in this database (a copy)."""
    with conn:
        for (other,) in conn.execute("SELECT id FROM people WHERE id != ?", (keep,)).fetchall():
            db.purge_person(conn, other)
        # Household things: Everyone's reminders and documents, the chat, an open statement review.
        conn.execute("DELETE FROM reminders WHERE person_id IS NULL")
        conn.execute("DELETE FROM documents WHERE person_id IS NULL")
        conn.execute("DELETE FROM inbox")
        conn.execute("DELETE FROM statements WHERE merged_at IS NULL")
        conn.execute("DELETE FROM tags WHERE id NOT IN (SELECT tag_id FROM transaction_tags)")
        conn.execute("DELETE FROM meta WHERE key LIKE 'phone.%'")
    if conn.execute("PRAGMA foreign_key_check").fetchone():
        raise ValidationError("Their things could not be taken apart from the rest cleanly, so nothing was done.")


def export(conn, data, now=None):
    """(file name, zip bytes): everyone (`who` empty) or one person, locked with `password`."""
    data = db.as_object(data)
    password = _password(data)
    now = now or datetime.now()
    stem = db.db_path().stem
    if data.get("who") in (None, ""):
        people = [p["name"] for p in db.people(conn)]
        return f"{stem}-everyone-{now:%Y-%m-%d}.zip", backup._zip(conn, now, password, scope="household", people=people)
    person = db.clean_ref(conn, "people", data["who"], "Choose whose things to export.")
    name = conn.execute("SELECT name FROM people WHERE id = ?", (person,)).fetchone()[0]
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / backup.DATABASE
        path.write_bytes(backup._snapshot(conn))
        copy = _connect(path)
        try:
            _carve(copy, person)
            counts = _counts(copy, person)
            stored = [r[0] for r in copy.execute("SELECT stored FROM documents")]
            copy.execute("VACUUM")
        finally:
            copy.close()
        database = path.read_bytes()
    files = {"documents": [f for f in (documents.folder() / s for s in stored) if f.is_file()]}
    readme = PERSON_README.replace("{who}", name)
    return (f"{stem}-{_slug(name)}-{now:%Y-%m-%d}.zip",
            backup.pack(now, database, files, password, readme, scope="person", people=[name], counts=counts))


# ---------- importing ----------

def _file(data):
    """The upload's bytes and password, from the body the server decoded."""
    raw = data.get("raw")
    if not raw:
        raise ValidationError("Choose the export's .zip file.")
    password = data.get("password")
    return raw, password.strip() if isinstance(password, str) and password.strip() else None


class _Opened:
    """The file's database in a temporary folder, upgraded to this Budgy's schema."""

    def __init__(self, data):
        raw, password = _file(data)
        database, self.files, self.manifest = backup.unlock(raw, password)
        self.raw, self.password = raw, password
        self._tmp = tempfile.TemporaryDirectory()
        try:
            backup._open(database, self._tmp.name).close()   # written there; a whole Budgy database, or refused
            path = Path(self._tmp.name) / backup.DATABASE
            db.init(seed=False, path=path)
            self.conn = _connect(path)
        except BaseException:
            self._tmp.cleanup()
            raise

    def close(self):
        self.conn.close()
        self._tmp.cleanup()

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()


def peek(conn, data):
    """What a file holds, before importing it: everyone or one person, when, and its people with
    what each has (and whether the name is taken here)."""
    with _Opened(db.as_object(data)) as f:
        here = {p["name"].casefold() for p in db.people(conn)}
        people = [{"id": p["id"], "name": p["name"], "taken": p["name"].casefold() in here, **_counts(f.conn, p["id"])}
                  for p in db.people(f.conn)]
        return {"scope": f.manifest.get("scope") or "household", "backup": "scope" not in f.manifest,
                "made": f.manifest.get("made"), "people": people}


def bring_in(conn, data):
    """Add one of the file's people (`person`, their id in it; the only one by default) as a new
    person here, called `name` (theirs by default), with everything of theirs."""
    data = db.as_object(data)
    with _Opened(data) as f:
        people = db.people(f.conn)
        if data.get("person") in (None, "") and len(people) == 1:
            source = people[0]
        else:
            source = next((p for p in people if str(p["id"]) == str(data.get("person"))), None)
            if not source:
                raise ValidationError("Choose who in the file to bring in.")
        name = db.clean_name(data.get("name") or source["name"], "person")
        if conn.execute("SELECT 1 FROM people WHERE name = ?", (name,)).fetchone():
            raise ValidationError(f'"{name}" is already here: give them another name.')
        _carve(f.conn, source["id"])
        person = _merge(conn, f.conn, source["id"], name, f.files.get("documents", {}))
        return {"id": person, "name": name, **_counts(conn, person)}


def replace(conn, data):
    """Make everything here what a file of the whole household holds (a restore)."""
    data = db.as_object(data)
    raw, password = _file(data)
    _database, _files, manifest = backup.unlock(raw, password)
    if manifest.get("scope") == "person":
        raise ValidationError("That file holds one person: add them as a person instead.")
    return backup.restore(conn, raw, password)


# The tables a person's things are in, in an order where each row's references are copied before
# it. Everything else is the household's (or the chat's) and stays here as it is.
TABLES = ("accounts", "categories", "places", "transactions", "transaction_tags", "incomes", "income_actuals",
          "commitments", "holdings", "snapshots", "commitment_payments", "sync_reports", "holding_items",
          "bonds", "bond_payouts", "goals", "goal_moves", "usual_items", "reminders", "documents",
          "statements", "statement_rows", "statement_links")
NOT_COPIED = ("people", "tags", "holding_types", "inbox", "meta")   # matched by name or key, or not a person's


def _columns(conn, table):
    return [r["name"] for r in conn.execute(f"PRAGMA table_info({table})")]


def _types(conn, src):
    """{key in the file: key here} for the holding types its holdings use: the same key, else a type
    of that name on the same side, else added (an asset type with a free chart colour)."""
    out = {}
    for t in src.execute("SELECT * FROM holding_types WHERE key IN (SELECT asset_class FROM holdings)"):
        if conn.execute("SELECT 1 FROM holding_types WHERE key = ?", (t["key"],)).fetchone():
            out[t["key"]] = t["key"]
            continue
        named = conn.execute("SELECT key, liability FROM holding_types WHERE name = ?", (t["name"],)).fetchone()
        if named and named["liability"] == t["liability"]:
            out[t["key"]] = named["key"]
            continue
        color = None
        if not t["liability"]:
            used = {r[0] for r in conn.execute("SELECT color FROM holding_types WHERE color IS NOT NULL")}
            color = t["color"] if t["color"] and t["color"] not in used else next((c for c in range(1, 9) if c not in used), None)
            if color is None:
                raise ValidationError(f'Their holdings include "{t["name"]}", and this Budgy has eight asset types already. '
                                      "Remove one in Prefs > Categories > Wealth, then import again.")
        key = t["key"]
        while conn.execute("SELECT 1 FROM holding_types WHERE key = ?", (key,)).fetchone():
            key += "_"
        name = t["name"] if not named else f'{t["name"]} (imported)'
        sort = conn.execute("SELECT COALESCE(MAX(sort), 0) + 1 FROM holding_types").fetchone()[0]
        conn.execute("INSERT INTO holding_types (key, name, liability, color, sort) VALUES (?, ?, ?, ?, ?)",
                     (key, name, t["liability"], color, sort))
        out[t["key"]] = key
    return out


def _free_name(conn, name, person):
    """An account name not used here (they are unique across the household)."""
    if not conn.execute("SELECT 1 FROM accounts WHERE name = ?", (name,)).fetchone():
        return name
    for n in range(1, 100):
        tried = f"{name} ({person}{f' {n + 1}' if n > 1 else ''})"[:40]
        if not conn.execute("SELECT 1 FROM accounts WHERE name = ?", (tried,)).fetchone():
            return tried
    raise ValidationError(f'There are too many accounts called "{name}" already.')


def _source_ref(ref, maps):
    """An entry's source_ref with the ids in it moved to the new ones (None if it points nowhere)."""
    kind, _, rest = ref.partition(":")
    try:
        if kind == "holding":
            holding, entry = rest.split(":", 1)
            return f"holding:{maps['holdings'][int(holding)]}:{maps['transactions'][int(entry)] if entry.isdigit() else entry}"
        if kind == "bond":
            payout, part = rest.split(":", 1)
            return f"bond:{maps['bond_payouts'][int(payout)]}:{part}"
        if kind == "bond-sale":
            return f"bond-sale:{maps['bonds'][int(rest)]}"
        if kind in ("commitment", "statement"):
            first, tail = rest.split(":", 1)
            return f"{kind}:{maps['commitments' if kind == 'commitment' else 'accounts'][int(first)]}:{tail}"
    except (KeyError, ValueError):
        return None
    return ref   # telegram:<message>:<n> and the like name nothing of Budgy's


def _merge(conn, src, person, name, files):
    """Copy `person` and everything of theirs from `src` (a carved copy) in, under new ids, in one
    transaction; their documents' files from `files` ({name: bytes}). Returns their new id."""
    written = []
    try:
        with conn:
            p = src.execute("SELECT * FROM people WHERE id = ?", (person,)).fetchone()
            telegram = p["telegram"] if p["telegram"] and not conn.execute(
                "SELECT 1 FROM people WHERE telegram = ?", (p["telegram"],)).fetchone() else None
            new = conn.execute("INSERT INTO people (name, telegram) VALUES (?, ?)", (name, telegram)).lastrowid
            maps = {"people": {person: new}, "tags": {}}
            for t in src.execute("SELECT id, name FROM tags"):
                conn.execute("INSERT OR IGNORE INTO tags (name) VALUES (?)", (t["name"],))
                maps["tags"][t["id"]] = conn.execute("SELECT id FROM tags WHERE name = ?", (t["name"],)).fetchone()[0]
            types, refs = _types(conn, src), []
            for table in TABLES:
                cols = [c for c in _columns(src, table) if c in set(_columns(conn, table))]
                links = {r["from"]: r["table"] for r in conn.execute(f"PRAGMA foreign_key_list({table})")}
                maps[table] = {}
                for r in src.execute(f"SELECT {', '.join(cols)} FROM {table} ORDER BY rowid").fetchall():
                    row = dict(r)
                    old = row.pop("id", None)
                    if table == "accounts":
                        row["name"] = _free_name(conn, row["name"], name)
                    elif table == "transactions":
                        row["settles_id"] = None
                        ref = row.pop("source_ref", None)
                    elif table == "holdings":
                        row["asset_class"] = types[row["asset_class"]]
                    elif table == "documents":
                        suffix = Path(row["stored"]).suffix.lower()
                        content = files.get(row["stored"])
                        row["stored"] = uuid.uuid4().hex + (suffix if suffix in documents.TYPES else "")
                        if content is not None:
                            written.append(documents.folder() / row["stored"])
                            written[-1].parent.mkdir(parents=True, exist_ok=True)
                            written[-1].write_bytes(content)
                    for col, target in links.items():
                        if row.get(col) is not None:
                            row[col] = maps[target].get(row[col])
                    cur = conn.execute(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                                       tuple(row.values()))
                    if old is not None:
                        maps[table][old] = cur.lastrowid
                    if table == "transactions" and ref:
                        refs.append((cur.lastrowid, ref))
            if p["default_account_id"] in maps["accounts"]:
                conn.execute("UPDATE people SET default_account_id = ? WHERE id = ?", (maps["accounts"][p["default_account_id"]], new))
            for entry, ref in refs:
                try:
                    conn.execute("UPDATE transactions SET source_ref = ? WHERE id = ?", (_source_ref(ref, maps), entry))
                except sqlite3.IntegrityError:
                    pass   # already here (a voice note's entry that was never deleted): it stays unmarked
            db._ensure_fixed(conn, new)
    except sqlite3.IntegrityError as exc:
        for f in written:
            f.unlink(missing_ok=True)
        raise ValidationError(f"That file's data does not fit together ({exc}), so nothing was imported.") from None
    except BaseException:
        for f in written:
            f.unlink(missing_ok=True)
        raise
    return new
