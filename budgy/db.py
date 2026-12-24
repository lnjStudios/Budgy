"""SQLite storage shared by every Budgy module: connection, schema, input cleaning.

Amounts are stored as integer paise, so sums never pick up float errors.
Dates are ISO strings (YYYY-MM-DD) in local time; months are YYYY-MM.
"""

import math
import os
import shutil
import sqlite3
import sys
from datetime import date, datetime
from pathlib import Path


def data_folder():
    """Where this system keeps a program's data for one user, away from the code."""
    home = Path.home()
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = home / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or home / ".local" / "share")
    return base / "budgy"


DATA_DIR = data_folder()
OLD_DATA_DIR = Path(__file__).resolve().parent.parent / "data"   # up to 0.2: beside the code
DEFAULT_DB = DATA_DIR / "budgy.db"
DEMO_DB = DATA_DIR / "demo.db"

CATEGORIES = """-- Each person has their own categories; an entry uses one of its account owner's.
CREATE TABLE IF NOT EXISTS categories (
    id INTEGER PRIMARY KEY,
    person_id INTEGER NOT NULL REFERENCES people(id),
    name TEXT NOT NULL COLLATE NOCASE,
    kind TEXT NOT NULL DEFAULT 'expense',
    sort INTEGER NOT NULL DEFAULT 0,
    color INTEGER,                   -- chart colour 1..8 (--s1..--s8) picked in Prefs; NULL = by rank
    fixed INTEGER NOT NULL DEFAULT 0, -- their commitments are filed here (one per person)
    UNIQUE (person_id, name, kind)
);"""

PLACES = """-- Where holdings sit (a broker, a bank, a scheme). Each person has their own, like categories;
-- a holding is always at one of its owner's places.
CREATE TABLE IF NOT EXISTS places (
    id INTEGER PRIMARY KEY,
    person_id INTEGER NOT NULL REFERENCES people(id),
    name TEXT NOT NULL COLLATE NOCASE,
    kind TEXT NOT NULL DEFAULT 'other',
    UNIQUE (person_id, name)
);"""

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS people (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    telegram TEXT UNIQUE,            -- their sender key in the voice chat (see inbox.sender_key)
    default_account_id INTEGER REFERENCES accounts(id)  -- one of theirs: picked first in forms, used for notes naming none
);

-- Spending accounts: where day-to-day money moves through.
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    kind TEXT NOT NULL DEFAULT 'bank',
    opening_paise INTEGER NOT NULL DEFAULT 0,
    archived INTEGER NOT NULL DEFAULT 0,
    person_id INTEGER REFERENCES people(id)
);

{CATEGORIES}

CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY,
    day TEXT NOT NULL,
    amount_paise INTEGER NOT NULL CHECK (amount_paise > 0),
    kind TEXT NOT NULL DEFAULT 'expense',
    account_id INTEGER NOT NULL REFERENCES accounts(id),
    to_account_id INTEGER REFERENCES accounts(id),
    category_id INTEGER REFERENCES categories(id),
    note TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'manual',
    status TEXT NOT NULL DEFAULT 'confirmed',
    source_ref TEXT,
    raw_text TEXT,
    created_at TEXT NOT NULL,
    -- For kinds 'lent' / 'repaid' / 'borrowed' / 'returned': who the money is owed with.
    person TEXT,
    -- For 'repaid' / 'returned': the 'lent' / 'borrowed' entry this pays back (all or part of).
    settles_id INTEGER REFERENCES transactions(id),
    -- Links or references to find it again (order page, UPI ref), one per line.
    links TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_transactions_day ON transactions(day);
CREATE UNIQUE INDEX IF NOT EXISTS idx_transactions_source_ref
    ON transactions(source, source_ref) WHERE source_ref IS NOT NULL;

CREATE TABLE IF NOT EXISTS tags (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE
);

CREATE TABLE IF NOT EXISTS transaction_tags (
    transaction_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
    tag_id INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    PRIMARY KEY (transaction_id, tag_id)
);

-- The fixed monthly income a salaried person plans around. A raise is a new row
-- with a later effective_from, so older months keep the figure they had.
CREATE TABLE IF NOT EXISTS incomes (
    id INTEGER PRIMARY KEY,
    person_id INTEGER NOT NULL REFERENCES people(id),
    label TEXT NOT NULL COLLATE NOCASE,
    monthly_paise INTEGER NOT NULL CHECK (monthly_paise > 0),
    payday INTEGER NOT NULL DEFAULT 1,
    effective_from TEXT NOT NULL,
    account_id INTEGER REFERENCES accounts(id),  -- one of theirs, where it is credited; NULL = not tracked
    UNIQUE (person_id, label, effective_from)
);

-- What an income line really brought in a month (salary with incentives and deductions);
-- the plan uses it in place of the baseline for that month. It belongs to the line (same
-- person and label), held on whichever of its rows was in force. When entering it logged an
-- income entry, the entry's amount is the figure, and deleting the entry clears it.
CREATE TABLE IF NOT EXISTS income_actuals (
    income_id INTEGER NOT NULL REFERENCES incomes(id) ON DELETE CASCADE,
    month TEXT NOT NULL,
    day TEXT NOT NULL,
    amount_paise INTEGER NOT NULL CHECK (amount_paise >= 0),
    transaction_id INTEGER REFERENCES transactions(id) ON DELETE CASCADE,
    PRIMARY KEY (income_id, month)
);

-- Money that leaves regularly whatever happens: 'need' (rent, EMI, bills),
-- 'want' (subscriptions: Netflix, YouTube Premium) or 'invest' (SIP, RD, PPF). Spending
-- logged under category_id counts as this commitment, not as everyday spending.
-- It goes out on day_of_month (or any day), or, with every_days, every so many days
-- (a 28-day recharge): due_from is a due date it is counted from, until a payment since
-- moves it on. remind: shown in Reminders before it is due, until paid.
CREATE TABLE IF NOT EXISTS commitments (
    id INTEGER PRIMARY KEY,
    person_id INTEGER NOT NULL REFERENCES people(id),
    name TEXT NOT NULL,
    amount_paise INTEGER NOT NULL CHECK (amount_paise > 0),
    kind TEXT NOT NULL DEFAULT 'need',
    day_of_month INTEGER,
    category_id INTEGER REFERENCES categories(id),
    every_days INTEGER,
    due_from TEXT,
    remind INTEGER NOT NULL DEFAULT 1,
    account_id INTEGER REFERENCES accounts(id)   -- usually paid from; Pay offers it first
);

-- A commitment marked paid. month is what it paid for: the month (YYYY-MM), or for one
-- every few days the due date (YYYY-MM-DD). When paying it logged an entry, deleting
-- that entry un-pays it; un-paying deletes the entry it logged.
CREATE TABLE IF NOT EXISTS commitment_payments (
    commitment_id INTEGER NOT NULL REFERENCES commitments(id) ON DELETE CASCADE,
    month TEXT NOT NULL,
    day TEXT NOT NULL,
    amount_paise INTEGER NOT NULL,
    transaction_id INTEGER REFERENCES transactions(id) ON DELETE CASCADE,
    -- The lower balance it wrote on the loan it pays off; un-paying deletes it.
    snapshot_id INTEGER REFERENCES snapshots(id) ON DELETE SET NULL,
    PRIMARY KEY (commitment_id, month)
);

-- Wealth: a place is where money sits (a broker, a bank, EPFO); a holding is one
-- thing held there; a snapshot is what that holding was worth on a day.
{PLACES}

-- What kind of thing a holding is (stocks, gold, a loan). Seeded once from SEED_HOLDING_TYPES;
-- added, renamed and deleted in Prefs > Categories. An asset type keeps its chart colour (--s1..--s8)
-- for life (changed only by picking another in Prefs, which swaps the two), so there are at most
-- eight asset types; owed types (liability = 1) are grey.
CREATE TABLE IF NOT EXISTS holding_types (
    key TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    liability INTEGER NOT NULL DEFAULT 0,
    color INTEGER UNIQUE,            -- 1..8 for assets, NULL for owed
    sort INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS holdings (
    id INTEGER PRIMARY KEY,
    place_id INTEGER NOT NULL REFERENCES places(id),
    person_id INTEGER NOT NULL REFERENCES people(id),
    name TEXT NOT NULL,
    asset_class TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    -- Owed types only: yearly interest (%) and the commitment (EMI) that pays it off.
    rate REAL,
    commitment_id INTEGER REFERENCES commitments(id) ON DELETE SET NULL
    -- Databases before 0.6 also have `reserved` (cash kept aside as an emergency fund);
    -- init() moves those holdings to the emergency type and nothing reads it any more.
);

CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY,
    holding_id INTEGER NOT NULL REFERENCES holdings(id) ON DELETE CASCADE,
    day TEXT NOT NULL,
    value_paise INTEGER NOT NULL CHECK (value_paise >= 0),
    invested_paise INTEGER,
    UNIQUE (holding_id, day)
);

-- The last sync of a holding (Kite, Groww, a CAS, a platform's report): what changed, as
-- JSON for the before / after table Wealth shows. One per holding, replaced each time.
CREATE TABLE IF NOT EXISTS sync_reports (
    holding_id INTEGER PRIMARY KEY REFERENCES holdings(id) ON DELETE CASCADE,
    at TEXT NOT NULL,
    report TEXT NOT NULL
);

-- What a synced holding is made of (each stock or fund), as of its latest sync.
-- Replaced on every sync; the totals and their history stay in snapshots.
CREATE TABLE IF NOT EXISTS holding_items (
    id INTEGER PRIMARY KEY,
    holding_id INTEGER NOT NULL REFERENCES holdings(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    code TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '',
    quantity REAL NOT NULL,
    value_paise INTEGER NOT NULL,
    invested_paise INTEGER NOT NULL
);

-- Bonds held under a holding of the bonds type (one per platform and person): the terms
-- their payout schedule is worked out from (bonds.schedule). Its snapshots are written from
-- these, never by hand. Money per unit is the face value at purchase.
CREATE TABLE IF NOT EXISTS bonds (
    id INTEGER PRIMARY KEY,
    holding_id INTEGER NOT NULL REFERENCES holdings(id),
    name TEXT NOT NULL,
    isin TEXT NOT NULL DEFAULT '',
    units INTEGER NOT NULL,
    face_paise INTEGER NOT NULL,      -- per unit
    invested_paise INTEGER NOT NULL,  -- all of what was paid for them
    bought TEXT NOT NULL,
    coupon REAL NOT NULL,             -- interest, % a year on what is still out
    months INTEGER NOT NULL,          -- between interest payouts: 1, 3, 6, 9 or 12
    first_payout TEXT NOT NULL,       -- the first interest payout that is yours
    period_start TEXT NOT NULL,       -- where that first payout's interest is counted from
    parts TEXT NOT NULL,              -- principal back, JSON [[day, % of face], ...]; the last day is maturity
    tds REAL NOT NULL DEFAULT 10,     -- % of each interest payout held back as TDS
    yield REAL,                       -- % a year as the platform states it; shown only
    account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,   -- where payouts land
    paid_from INTEGER REFERENCES accounts(id) ON DELETE SET NULL,    -- bought with money logged in Spend
    purchase_entry_id INTEGER REFERENCES transactions(id) ON DELETE SET NULL,
    in_bank_from TEXT NOT NULL,       -- payouts due before this day are already in the bank, never logged
    note TEXT NOT NULL DEFAULT ''
);

-- Payouts marked as landed ("Got it"): what really came, and the entries it made.
CREATE TABLE IF NOT EXISTS bond_payouts (
    id INTEGER PRIMARY KEY,
    bond_id INTEGER NOT NULL REFERENCES bonds(id) ON DELETE CASCADE,
    due TEXT NOT NULL,                -- the scheduled day it belongs to
    day TEXT NOT NULL,                -- the day it landed
    interest_paise INTEGER NOT NULL,  -- before TDS
    tds_paise INTEGER NOT NULL,
    principal_paise INTEGER NOT NULL,
    interest_entry_id INTEGER REFERENCES transactions(id) ON DELETE SET NULL,
    principal_entry_id INTEGER REFERENCES transactions(id) ON DELETE SET NULL,
    UNIQUE (bond_id, due)
);

-- Things being saved for. monthly_paise is the planned set-aside; goal_moves is
-- what was actually put in (positive) or taken back out (negative).
CREATE TABLE IF NOT EXISTS goals (
    id INTEGER PRIMARY KEY,
    person_id INTEGER NOT NULL REFERENCES people(id),
    name TEXT NOT NULL,
    target_paise INTEGER NOT NULL CHECK (target_paise > 0),
    by_month TEXT,
    monthly_paise INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS goal_moves (
    id INTEGER PRIMARY KEY,
    goal_id INTEGER NOT NULL REFERENCES goals(id) ON DELETE CASCADE,
    day TEXT NOT NULL,
    amount_paise INTEGER NOT NULL
);

-- The usual day: spends that happen most days, with a default amount each.
-- days is 'all', 'weekdays' or 'weekends'.
CREATE TABLE IF NOT EXISTS usual_items (
    id INTEGER PRIMARY KEY,
    person_id INTEGER NOT NULL REFERENCES people(id),
    label TEXT NOT NULL,
    category_id INTEGER NOT NULL REFERENCES categories(id),
    account_id INTEGER NOT NULL REFERENCES accounts(id),
    amount_paise INTEGER NOT NULL CHECK (amount_paise > 0),
    days TEXT NOT NULL DEFAULT 'all',
    sort INTEGER NOT NULL DEFAULT 0
);

-- Nudges for jobs that cannot be automated, like dropping in a bank statement.
-- repeat: month (days = days of the month, "1,16"), week (days = weekdays, 0 = Monday, "6")
-- or days (every every_days days counted from due_from; days unused).
CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    person_id INTEGER REFERENCES people(id),
    days TEXT NOT NULL DEFAULT '1',
    last_done TEXT,
    repeat TEXT NOT NULL DEFAULT 'month',
    every_days INTEGER,
    due_from TEXT
);

-- Receipts, tax proofs and statements. The file itself sits in the documents
-- folder next to the database; this row describes it.
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'receipt',
    person_id INTEGER REFERENCES people(id),
    day TEXT NOT NULL,
    fy TEXT NOT NULL,
    amount_paise INTEGER,
    note TEXT NOT NULL DEFAULT '',
    filename TEXT NOT NULL,
    stored TEXT NOT NULL,
    mime TEXT NOT NULL,
    size INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    -- The entry this is the bill for; the document stays in the drawer if the entry goes.
    transaction_id INTEGER REFERENCES transactions(id) ON DELETE SET NULL
);

-- Messages read from the Telegram chat, and what became of each. A note's proposals
-- (JSON) wait here until approved; only then are entries made. After a message is dealt
-- with, its audio and Gemini log go after pref.voice_keep_days and the history (text,
-- transcript, proposals, reply) after pref.history_keep_days; the row stays so the
-- message is never read twice.
CREATE TABLE IF NOT EXISTS inbox (
    id INTEGER PRIMARY KEY,
    message_id INTEGER NOT NULL UNIQUE,
    sent_at TEXT NOT NULL,
    sender TEXT NOT NULL DEFAULT '',  -- the name shown
    sender_key TEXT,                 -- "me" for your own messages, else their Telegram user id
    kind TEXT NOT NULL,              -- note | command | reply (one Budgy sent)
    status TEXT NOT NULL,            -- new | review | failed | done | answered
    text TEXT,
    audio TEXT,                      -- file name in data/<db>-voice/
    mime TEXT,
    provider TEXT,
    request TEXT,
    response TEXT,
    transcript TEXT,
    proposals TEXT,
    reply TEXT,
    error TEXT,
    resolved_at TEXT,
    cleared_at TEXT,                 -- audio and Gemini log deleted (pref.voice_keep_days)
    forgotten_at TEXT                -- history deleted too (pref.history_keep_days)
);

-- Bank statements (statement.py). One not merged yet is the open review, its choices (JSON) kept
-- as they are made; merged ones are the history. Rows stay: a later statement that overlaps
-- skips them by `key`, and what each payee became fills in the next one. The PDF is a document.
CREATE TABLE IF NOT EXISTS statements (
    id INTEGER PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    bank TEXT NOT NULL,
    number TEXT NOT NULL DEFAULT '',  -- the last four digits of the bank's account number
    first TEXT NOT NULL,
    last TEXT NOT NULL,
    opening_paise INTEGER NOT NULL,
    closing_paise INTEGER NOT NULL,
    filename TEXT NOT NULL DEFAULT '',
    seen INTEGER NOT NULL DEFAULT 0,  -- rows left out because an earlier statement had them
    added_at TEXT NOT NULL,
    choices TEXT,
    merged_at TEXT,
    summary TEXT,                     -- JSON: counts, entries moved or deleted, the balance
    document_id INTEGER REFERENCES documents(id) ON DELETE SET NULL   -- the PDF, as dropped
);

CREATE TABLE IF NOT EXISTS statement_rows (
    id INTEGER PRIMARY KEY,
    statement_id INTEGER NOT NULL REFERENCES statements(id) ON DELETE CASCADE,
    key TEXT NOT NULL,
    day TEXT NOT NULL,
    amount_paise INTEGER NOT NULL,    -- below zero: money out
    balance_paise INTEGER NOT NULL,
    payee TEXT NOT NULL,
    handle TEXT NOT NULL DEFAULT '',  -- their UPI handle, as far as the bank prints it
    text TEXT NOT NULL,
    outcome TEXT,                     -- matched | changed | added | skipped, once merged
    was TEXT                          -- a changed entry as it was before
);

-- Which entries a bank row is: a split bill is several, and one entry can be several rows.
CREATE TABLE IF NOT EXISTS statement_links (
    row_id INTEGER NOT NULL REFERENCES statement_rows(id) ON DELETE CASCADE,
    transaction_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
    PRIMARY KEY (row_id, transaction_id)
);
CREATE INDEX IF NOT EXISTS idx_statement_links_entry ON statement_links(transaction_id);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

SEED_ACCOUNTS = [
    ("Bank (UPI)", "bank"),
    ("Cash", "cash"),
    ("UPI Lite", "wallet"),
    ("RailOne wallet", "wallet"),
]

SEED_CATEGORIES = [
    ("Commute", "expense"),
    ("Lunch", "expense"),
    ("Tiffin", "expense"),
    ("Dinner", "expense"),
    ("Grocery", "expense"),
    ("Shopping", "expense"),
    ("Fixed costs", "expense"),
    ("Other", "expense"),
    ("Salary", "income"),
    ("Other income", "income"),
]

# A starting usual day (label, category, rupees, days). Edit it in Plan.
SEED_USUAL = [
    ("Commute to office", "Commute", 15, "weekdays"),
    ("Lunch", "Lunch", 100, "weekdays"),
    ("Tiffin", "Tiffin", 40, "weekdays"),
    ("Commute back", "Commute", 15, "weekdays"),
    ("Dinner", "Dinner", 100, "all"),
]

# key, name, owed. Assets take colours 1..8 in this order.
SEED_HOLDING_TYPES = [
    ("stocks", "Stocks", False),
    ("mf", "Mutual funds", False),
    ("bonds", "Bonds", False),
    ("deposit", "Deposits", False),
    ("cash", "Bank & cash", False),
    ("emergency", "Emergency fund", False),
    ("retirement", "Retirement", False),
    ("gold", "Gold", False),
    ("loan", "Loans", True),
    ("card", "Credit cards", True),
    ("personal", "Friends & family", True),
]

# Built-in types no longer seeded, so a database that still has one can take its name back.
OLD_HOLDING_TYPES = {"other": "Other assets"}

SEED_PLACES = [
    ("Zerodha Kite", "broker"),
    ("Zerodha Coin", "broker"),
    ("smallcase", "broker"),
    ("Wint Wealth", "platform"),
]


class ValidationError(ValueError):
    """Raised when submitted data cannot be saved; the message is shown to the user."""


def db_path():
    return Path(os.environ.get("BUDGY_DB", DEFAULT_DB))


def bring_over(old=None, new=None):
    """Copy the data kept beside the code (up to 0.2) into the user's data folder, once: only while
    there is no database there yet. The old folder is left as it was. True when it copied.
    Nothing may be using the old database; `server.serve` takes the port first."""
    old, new = Path(old or OLD_DATA_DIR), Path(new or DATA_DIR)
    name = DEFAULT_DB.name
    if not (old / name).is_file() or (new / name).exists():
        return False
    aside = new / ".bringing"
    shutil.rmtree(aside, ignore_errors=True)
    aside.mkdir(parents=True)
    for item in old.glob(f"{DEFAULT_DB.stem}*"):
        if item.name in (name, f"{name}-wal", f"{name}-shm"):
            continue
        (shutil.copytree if item.is_dir() else shutil.copy2)(item, aside / item.name)
    source, copy = sqlite3.connect(old / name), sqlite3.connect(aside / name)
    try:
        source.backup(copy)   # with whatever its -wal still held
    finally:
        source.close()
        copy.close()
    # The database goes last: until it is there, a copy cut short starts again.
    for item in sorted(aside.iterdir(), key=lambda p: p.name == name):
        if not (new / item.name).exists():
            item.rename(new / item.name)
    shutil.rmtree(aside)
    return True


def connect(path=None):
    """Budgy's database, or with `path` another one (a file being imported)."""
    path = Path(path) if path else db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def _columns(conn, table):
    return {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}


def init(seed=True, path=None):
    """Create or upgrade the tables. With seed, a brand-new database also gets
    starter people, accounts, categories and places. `path`: another database (an import)."""
    conn = connect(path)
    with conn:
        conn.executescript(SCHEMA)
        # Databases made by Budgy 0.1 have an accounts table without an owner.
        if "person_id" not in _columns(conn, "accounts"):
            conn.execute("ALTER TABLE accounts ADD COLUMN person_id INTEGER REFERENCES people(id)")
        if "person" not in _columns(conn, "transactions"):
            conn.execute("ALTER TABLE transactions ADD COLUMN person TEXT")
        # Paying back was tied to one entry from 0.5 until it came off a pool per person;
        # the column stays (schema changes are additive) but is no longer read or written.
        if "settles_id" not in _columns(conn, "transactions"):
            conn.execute("ALTER TABLE transactions ADD COLUMN settles_id INTEGER REFERENCES transactions(id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_transactions_settles ON transactions(settles_id)")
        conn.execute("UPDATE transactions SET settles_id = NULL WHERE settles_id IS NOT NULL")
        # Categories gained a chart colour of their own.
        if "color" not in _columns(conn, "categories"):
            conn.execute("ALTER TABLE categories ADD COLUMN color INTEGER")
        # The inbox gained a second clearing date (history kept longer than the log).
        if "forgotten_at" not in _columns(conn, "inbox"):
            conn.execute("ALTER TABLE inbox ADD COLUMN forgotten_at TEXT")
        # Senders became linkable to people (whose accounts a note is read against).
        if "sender_key" not in _columns(conn, "inbox"):
            conn.execute("ALTER TABLE inbox ADD COLUMN sender_key TEXT")
            conn.execute("UPDATE inbox SET sender_key = 'me' WHERE sender = 'You'")
        if "telegram" not in _columns(conn, "people"):
            conn.execute("ALTER TABLE people ADD COLUMN telegram TEXT")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS people_telegram ON people (telegram)")
        # Each person gained a default account.
        if "default_account_id" not in _columns(conn, "people"):
            conn.execute("ALTER TABLE people ADD COLUMN default_account_id INTEGER REFERENCES accounts(id)")
        # Loans gained an interest rate and the EMI paying them off (0.8).
        if "rate" not in _columns(conn, "holdings"):
            conn.execute("ALTER TABLE holdings ADD COLUMN rate REAL")
            conn.execute("ALTER TABLE holdings ADD COLUMN commitment_id INTEGER REFERENCES commitments(id) ON DELETE SET NULL")
        # Commitments gained a schedule every few days, and reminders.
        if "every_days" not in _columns(conn, "commitments"):
            conn.execute("ALTER TABLE commitments ADD COLUMN every_days INTEGER")
            conn.execute("ALTER TABLE commitments ADD COLUMN due_from TEXT")
            conn.execute("ALTER TABLE commitments ADD COLUMN remind INTEGER NOT NULL DEFAULT 1")
        # Reminders gained weekdays and a schedule every few days.
        if "repeat" not in _columns(conn, "reminders"):
            conn.execute("ALTER TABLE reminders ADD COLUMN repeat TEXT NOT NULL DEFAULT 'month'")
            conn.execute("ALTER TABLE reminders ADD COLUMN every_days INTEGER")
            conn.execute("ALTER TABLE reminders ADD COLUMN due_from TEXT")
        # Entries gained links, and documents the entry they are the bill for.
        if "links" not in _columns(conn, "transactions"):
            conn.execute("ALTER TABLE transactions ADD COLUMN links TEXT NOT NULL DEFAULT ''")
        if "transaction_id" not in _columns(conn, "documents"):
            conn.execute("ALTER TABLE documents ADD COLUMN transaction_id INTEGER REFERENCES transactions(id) ON DELETE SET NULL")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_documents_transaction ON documents(transaction_id)")
        # "Statement" became "Bank statement", with investment reports a type of their own: sorted once.
        if not conn.execute("SELECT 1 FROM meta WHERE key = 'documents.sorted'").fetchone():
            conn.execute("INSERT INTO meta (key, value) VALUES ('documents.sorted', '1')")
            for word in ("wint", "zerodha", "kite", "groww", "bond", "mutual", "demat", "holding", "folio", "consolidated"):
                conn.execute("UPDATE documents SET kind = 'investment' WHERE kind = 'statement' AND title || ' ' || filename LIKE ?", (f"%{word}%",))
        # A statement's PDF became a document of its own.
        if "document_id" not in _columns(conn, "statements"):
            conn.execute("ALTER TABLE statements ADD COLUMN document_id INTEGER REFERENCES documents(id) ON DELETE SET NULL")
        # Incomes gained the account they are credited to (and actuals, a table of their own).
        if "account_id" not in _columns(conn, "incomes"):
            conn.execute("ALTER TABLE incomes ADD COLUMN account_id INTEGER REFERENCES accounts(id)")
        # A bond can be sold before it matures: payouts after the sale are not yours (but for any
        # still owed up to `sold_paid_until`), and what it fetched comes back.
        if "sold_on" not in _columns(conn, "bonds"):
            conn.execute("ALTER TABLE bonds ADD COLUMN sold_on TEXT")
            conn.execute("ALTER TABLE bonds ADD COLUMN sold_paise INTEGER")
            conn.execute("ALTER TABLE bonds ADD COLUMN sold_paid_until TEXT")
            conn.execute("ALTER TABLE bonds ADD COLUMN sale_entry_id INTEGER REFERENCES transactions(id) ON DELETE SET NULL")
        if "snapshot_id" not in _columns(conn, "commitment_payments"):
            conn.execute("ALTER TABLE commitment_payments ADD COLUMN snapshot_id INTEGER REFERENCES snapshots(id) ON DELETE SET NULL")
        # Commitments gained the account they are usually paid from.
        if "account_id" not in _columns(conn, "commitments"):
            conn.execute("ALTER TABLE commitments ADD COLUMN account_id INTEGER REFERENCES accounts(id)")
        # Paying an investment (a SIP) is money into Wealth, not spending: its entries were fixed-costs
        # expenses before. Any still so (a commitment made an investment later too) become to_wealth.
        conn.execute("""UPDATE transactions SET kind = 'to_wealth', category_id = NULL, source = 'commitment'
                        WHERE kind = 'expense' AND id IN (SELECT p.transaction_id FROM commitment_payments p
                            JOIN commitments c ON c.id = p.commitment_id WHERE c.kind = 'invest')""")
        _seed_holding_types(conn)
        _emergency_type(conn)
        _spend_types(conn)
        shared = "person_id" not in _columns(conn, "categories")
        shared_places = "person_id" not in _columns(conn, "places")
        if shared:
            _fixed_category(conn)
        if seed:
            _seed(conn)
    if shared:
        _own_categories(conn)
    if shared_places:
        _own_places(conn)
    with conn:
        if seed and not conn.execute("SELECT 1 FROM places").fetchone():
            starter_places(conn, conn.execute("SELECT MIN(id) FROM people").fetchone()[0])
        for (person,) in conn.execute("SELECT id FROM people").fetchall():
            if not conn.execute("SELECT 1 FROM categories WHERE person_id = ?", (person,)).fetchone():
                starter_categories(conn, person)
            _ensure_fixed(conn, person)
        if seed:
            _seed_usual(conn)
    conn.close()


def _seed_holding_types(conn):
    """Holding types are data from 0.5 on. The first time, the fixed set is written with any
    names given to it before (kept in meta as class.<key>)."""
    if conn.execute("SELECT 1 FROM holding_types").fetchone():
        return
    names = {r["key"][6:]: r["value"] for r in conn.execute("SELECT key, value FROM meta WHERE key LIKE 'class.%'")}
    color = 0
    for sort, (key, name, owed) in enumerate(SEED_HOLDING_TYPES):
        color += 0 if owed else 1
        conn.execute("INSERT INTO holding_types (key, name, liability, color, sort) VALUES (?, ?, ?, ?, ?)",
                     (key, names.get(key, name), int(owed), None if owed else color, sort))
    conn.execute("DELETE FROM meta WHERE key LIKE 'class.%'")


def _emergency_type(conn):
    """From 0.6 the emergency fund is its own holding type (`emergency`), not cash marked "kept
    aside". An older database adopts a type already named for it (holdings keep their place),
    or gets a new one with a free chart colour (none if all eight are taken; pick one in Prefs).
    Holdings marked kept aside then move to it."""
    if not conn.execute("SELECT 1 FROM holding_types WHERE key = 'emergency'").fetchone():
        named = conn.execute("""SELECT key FROM holding_types WHERE liability = 0 AND name LIKE '%emergenc%'
                                ORDER BY sort, rowid""").fetchone()
        if named:
            conn.execute("UPDATE holding_types SET key = 'emergency' WHERE key = ?", (named["key"],))
            conn.execute("UPDATE holdings SET asset_class = 'emergency' WHERE asset_class = ?", (named["key"],))
        else:
            used = {r[0] for r in conn.execute("SELECT color FROM holding_types WHERE color IS NOT NULL")}
            color = next((c for c in range(1, 9) if c not in used), None)
            sort = conn.execute("SELECT COALESCE(MAX(sort), 0) + 1 FROM holding_types WHERE liability = 0").fetchone()[0]
            conn.execute("UPDATE holding_types SET sort = sort + 1 WHERE sort >= ?", (sort,))
            conn.execute("INSERT INTO holding_types (key, name, liability, color, sort) VALUES ('emergency', ?, 0, ?, ?)",
                         ("Emergency fund" if not conn.execute("SELECT 1 FROM holding_types WHERE name = 'Emergency fund'").fetchone()
                          else "Emergency fund (built-in)", color, sort))
    if "reserved" in _columns(conn, "holdings"):
        conn.execute("UPDATE holdings SET asset_class = 'emergency', reserved = 0 WHERE reserved = 1")


def _spend_types(conn):
    """From 0.8 Wealth counts what Spend knows: a card account below zero under `card`, money
    borrowed from people under `personal`. Both owed types are added if missing."""
    for key, name, _owed in SEED_HOLDING_TYPES:
        if key not in ("card", "personal") or conn.execute("SELECT 1 FROM holding_types WHERE key = ?", (key,)).fetchone():
            continue
        if conn.execute("SELECT 1 FROM holding_types WHERE name = ?", (name,)).fetchone():
            name = f"{name} (Spend)"
        conn.execute("INSERT INTO holding_types (key, name, liability, color, sort) VALUES (?, ?, 1, NULL, ?)",
                     (key, name, conn.execute("SELECT COALESCE(MAX(sort), 0) + 1 FROM holding_types").fetchone()[0]))


FIXED_NAME = "Fixed costs"
# Merged into the fixed-costs category when it first appears: what commitments were filed under before.
_FIXED_OLD = ("Rent", "Bills")


def _fixed_category(conn):
    """Before 0.7 (one set of categories for the household): every commitment is filed under one
    spending category (`meta.fixed_category`). The first time, it is made (or an existing "Fixed
    costs" adopted), and the categories commitments used, plus Rent and Bills, are merged into it:
    their entries, usual items and commitments move over. `_own_categories` runs next."""
    if conn.execute("SELECT 1 FROM meta WHERE key = 'fixed_category'").fetchone():
        return
    conn.execute("""INSERT OR IGNORE INTO categories (name, kind, sort)
                    SELECT ?, 'expense', COALESCE(MAX(sort), 0) + 1 FROM categories""", (FIXED_NAME,))
    fixed = conn.execute("SELECT id FROM categories WHERE name = ? AND kind = 'expense'", (FIXED_NAME,)).fetchone()[0]
    old = {r[0] for r in conn.execute(
        f"""SELECT id FROM categories WHERE kind = 'expense' AND id != ?
            AND (name IN ({",".join("?" * len(_FIXED_OLD))})
                 OR id IN (SELECT category_id FROM commitments WHERE category_id IS NOT NULL))""",
        (fixed, *_FIXED_OLD))}
    for cid in old:
        for table in ("transactions", "commitments", "usual_items"):
            conn.execute(f"UPDATE {table} SET category_id = ? WHERE category_id = ?", (fixed, cid))
        conn.execute("DELETE FROM categories WHERE id = ?", (cid,))
    conn.execute("UPDATE commitments SET category_id = ?", (fixed,))
    conn.execute("INSERT INTO meta (key, value) VALUES ('fixed_category', ?)", (str(fixed),))


def _own_categories(conn):
    """From 0.7 each person has their own categories. The household's set goes to the first
    person, every other person gets a copy of it (so each keeps the list they had), and entries,
    commitments and usual-day items move to their owner's copy. Rebuilt because the name is
    unique per person now; ids stay, so nothing pointing at them changes."""
    if not conn.execute("SELECT 1 FROM people").fetchone():
        conn.execute("INSERT INTO people (name) VALUES ('Me')")
    me = conn.execute("SELECT MIN(id) FROM people").fetchone()[0]
    row = conn.execute("SELECT value FROM meta WHERE key = 'fixed_category'").fetchone()
    fixed = int(row[0]) if row else None
    table = CATEGORIES.replace("IF NOT EXISTS categories", "categories_owned")
    conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF")   # the table is swapped under the rows pointing at it
    try:
        conn.execute("BEGIN")
        with conn:
            conn.execute(table)
            conn.execute("""INSERT INTO categories_owned (id, person_id, name, kind, sort, color, fixed)
                            SELECT id, ?, name, kind, sort, color, id IS ? FROM categories""", (me, fixed))
            conn.execute("DROP TABLE categories")
            conn.execute("ALTER TABLE categories_owned RENAME TO categories")
            conn.execute("DELETE FROM meta WHERE key = 'fixed_category'")
            for (person,) in conn.execute("SELECT id FROM people WHERE id != ?", (me,)).fetchall():
                conn.execute("""INSERT INTO categories (person_id, name, kind, sort, color, fixed)
                                SELECT ?, name, kind, sort, color, fixed FROM categories WHERE person_id = ?""",
                             (person, me))
            realign_categories(conn)
    finally:
        conn.execute("PRAGMA foreign_keys = ON")


def _own_places(conn):
    """Places were the household's until each person had their own (like categories in 0.7).
    A place goes to whoever holds things there; held by several, each gets their own copy and
    their holdings move to it. An empty place goes to everyone, since it is not known whose
    it was. Rebuilt because the name is unique per person now; ids stay."""
    people = [r[0] for r in conn.execute("SELECT id FROM people ORDER BY id")]
    if not people:
        conn.execute("INSERT INTO people (name) VALUES ('Me')")
        people = [conn.execute("SELECT MIN(id) FROM people").fetchone()[0]]
    holders = {}
    for place, person in conn.execute("SELECT DISTINCT place_id, person_id FROM holdings ORDER BY person_id"):
        holders.setdefault(place, []).append(person)
    table = PLACES.replace("IF NOT EXISTS places", "places_owned")
    conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF")   # the table is swapped under the holdings pointing at it
    try:
        conn.execute("BEGIN")
        with conn:
            conn.execute(table)
            old = conn.execute("SELECT id, name, kind FROM places ORDER BY id").fetchall()
            for p in old:
                owners = holders.get(p["id"]) or people
                conn.execute("INSERT INTO places_owned (id, person_id, name, kind) VALUES (?, ?, ?, ?)",
                             (p["id"], owners[0], p["name"], p["kind"]))
            for p in old:
                for person in (holders.get(p["id"]) or people)[1:]:
                    copy = conn.execute("INSERT INTO places_owned (person_id, name, kind) VALUES (?, ?, ?)",
                                        (person, p["name"], p["kind"])).lastrowid
                    conn.execute("UPDATE holdings SET place_id = ? WHERE place_id = ? AND person_id = ?",
                                 (copy, p["id"], person))
            conn.execute("DROP TABLE places")
            conn.execute("ALTER TABLE places_owned RENAME TO places")
    finally:
        conn.execute("PRAGMA foreign_keys = ON")


def starter_places(conn, person_id):
    conn.executemany("INSERT OR IGNORE INTO places (person_id, name, kind) VALUES (?, ?, ?)",
                     [(person_id, n, k) for n, k in SEED_PLACES])


def place_for(conn, place_id, person_id):
    """This person's version of a place: itself when it is theirs, else theirs of the same
    name, made if they have none. None for a place that does not exist."""
    p = conn.execute("SELECT * FROM places WHERE id = ?", (place_id,)).fetchone()
    if not p or p["person_id"] == person_id:
        return p and p["id"]
    row = conn.execute("SELECT id FROM places WHERE person_id = ? AND name = ?", (person_id, p["name"])).fetchone()
    return row["id"] if row else conn.execute("INSERT INTO places (person_id, name, kind) VALUES (?, ?, ?)",
                                              (person_id, p["name"], p["kind"])).lastrowid


def realign_places(conn):
    """After holdings or people change hands: each holding moves to its owner's place of the same name."""
    for r in conn.execute("""SELECT h.id, h.place_id, h.person_id FROM holdings h JOIN places p ON p.id = h.place_id
                             WHERE p.person_id != h.person_id""").fetchall():
        conn.execute("UPDATE holdings SET place_id = ? WHERE id = ?", (place_for(conn, r["place_id"], r["person_id"]), r["id"]))


def starter_categories(conn, person_id):
    """A new person's own categories: the starter list, with fixed costs marked."""
    conn.executemany(
        "INSERT OR IGNORE INTO categories (person_id, name, kind, sort, fixed) VALUES (?, ?, ?, ?, ?)",
        [(person_id, n, k, i, int(n == FIXED_NAME)) for i, (n, k) in enumerate(SEED_CATEGORIES)])


def _ensure_fixed(conn, person_id):
    """Everyone has one fixed-costs category: their own "Fixed costs" is adopted, else one is made."""
    if conn.execute("SELECT 1 FROM categories WHERE person_id = ? AND fixed = 1", (person_id,)).fetchone():
        return
    conn.execute("""INSERT OR IGNORE INTO categories (person_id, name, kind, sort)
                    SELECT ?, ?, 'expense', COALESCE(MAX(sort), 0) + 1 FROM categories""", (person_id, FIXED_NAME))
    conn.execute("UPDATE categories SET fixed = 1 WHERE person_id = ? AND name = ? AND kind = 'expense'",
                 (person_id, FIXED_NAME))


def fixed_category(conn, person_id):
    """The id of the category this person's commitments are filed under (made in `init`)."""
    row = conn.execute("SELECT id FROM categories WHERE person_id = ? AND fixed = 1", (person_id,)).fetchone()
    return row[0] if row else None


def fixed_categories(conn):
    """Everyone's fixed-costs categories: spending there pays a commitment, not everyday."""
    return [r[0] for r in conn.execute("SELECT id FROM categories WHERE fixed = 1 ORDER BY id")]


def category_for(conn, category_id, person_id, create=False):
    """This person's version of a category: itself when it is theirs, else theirs with the same
    name and kind (their fixed-costs one for fixed costs). With `create`, one is made when they
    have none; otherwise None."""
    c = conn.execute("SELECT * FROM categories WHERE id = ?", (category_id,)).fetchone()
    if not c or c["person_id"] == person_id:
        return c and c["id"]
    if c["fixed"]:
        if create:
            _ensure_fixed(conn, person_id)
        return fixed_category(conn, person_id)
    row = conn.execute("SELECT id FROM categories WHERE person_id = ? AND name = ? AND kind = ?",
                       (person_id, c["name"], c["kind"])).fetchone()
    if row or not create:
        return row and row["id"]
    return conn.execute("INSERT INTO categories (person_id, name, kind, sort, color) VALUES (?, ?, ?, ?, ?)",
                        (person_id, c["name"], c["kind"], c["sort"], c["color"])).lastrowid


# Rows filed under a category, and whose category it has to be.
_CATEGORY_OWNERS = (
    ("transactions", "(SELECT person_id FROM accounts WHERE id = x.account_id)"),
    ("commitments", "x.person_id"),
    ("usual_items", "x.person_id"),
)


def realign_categories(conn):
    """After accounts or people change hands: move every entry, commitment and usual-day item
    filed under someone else's category to its owner's one of the same name (made if missing)."""
    for table, owner in _CATEGORY_OWNERS:
        for r in conn.execute(
            f"""SELECT x.id, x.category_id, {owner} AS owner FROM {table} x
                JOIN categories c ON c.id = x.category_id WHERE c.person_id != {owner}""").fetchall():
            conn.execute(f"UPDATE {table} SET category_id = ? WHERE id = ?",
                         (category_for(conn, r["category_id"], r["owner"], create=True), r["id"]))


def clean_color(value, required=False):
    """A chart colour, 1..8 (--s1..--s8). Empty means none (automatic) unless one is required."""
    if value in (None, "") and not required:
        return None
    try:
        color = int(value)
    except (TypeError, ValueError):
        color = 0
    if not 1 <= color <= 8:
        raise ValidationError("Pick one of the eight chart colours.")
    return color


def _seed(conn):
    def empty(table):
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0

    if empty("people"):
        conn.execute("INSERT INTO people (name) VALUES ('Me')")
    me = conn.execute("SELECT MIN(id) FROM people").fetchone()[0]
    if empty("accounts"):
        conn.executemany("INSERT INTO accounts (name, kind) VALUES (?, ?)", SEED_ACCOUNTS)
    conn.execute("UPDATE accounts SET person_id = ? WHERE person_id IS NULL", (me,))


def _seed_usual(conn):
    """A starting usual day for the first person. Offered once; if you delete every item it does not come back."""
    if (conn.execute("SELECT 1 FROM usual_items").fetchone()
            or conn.execute("SELECT 1 FROM meta WHERE key = 'usual_seeded'").fetchone()):
        return
    me = conn.execute("SELECT MIN(id) FROM people").fetchone()[0]
    account = conn.execute("SELECT MIN(id) FROM accounts WHERE archived = 0 AND person_id = ?", (me,)).fetchone()[0]
    for sort, (label, category, rupees, days) in enumerate(SEED_USUAL):
        cat = conn.execute("SELECT id FROM categories WHERE person_id = ? AND name = ? AND kind = 'expense'",
                           (me, category)).fetchone()
        if cat and account:
            conn.execute(
                """INSERT INTO usual_items (person_id, label, category_id, account_id, amount_paise, days, sort)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""", (me, label, cat[0], account, rupees * 100, days, sort))
    conn.execute("INSERT INTO meta (key, value) VALUES ('usual_seeded', '1')")


def is_demo(conn):
    return conn.execute("SELECT 1 FROM meta WHERE key = 'demo'").fetchone() is not None


# ---------- cleaning what the browser sends ----------

def as_object(data):
    if not isinstance(data, dict):
        raise ValidationError("Send the entry as a JSON object.")
    return data


def to_paise(value, what="amount", allow_zero=False):
    try:
        amount = float(value)
    except (TypeError, ValueError):
        raise ValidationError(f"Enter the {what} as a number, like 120 or 45.50.")
    if not math.isfinite(amount):
        raise ValidationError(f"Enter the {what} as a number, like 120 or 45.50.")
    paise = round(amount * 100)
    if paise < 0 or (paise == 0 and not allow_zero):
        raise ValidationError(f"The {what} has to be more than zero.")
    if paise > 100_000_000_000_00:
        raise ValidationError(f"That {what} is too large.")
    return paise


def clean_name(value, what, limit=40):
    name = str(value or "").strip()
    if not name:
        raise ValidationError(f"Give the {what} a name.")
    if len(name) > limit:
        raise ValidationError(f"Keep the {what} name under {limit} characters.")
    return name


def clean_day(value):
    day = str(value or "").strip()
    try:
        datetime.strptime(day, "%Y-%m-%d")
    except ValueError:
        raise ValidationError("Pick a valid date.")
    return day


def show_day(iso, year=True):
    """A date as people read it here, day first: 15th Nov'26 (or 15th Nov without the year)."""
    d = date.fromisoformat(iso)
    suffix = "th" if 11 <= d.day % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(d.day % 10, "th")
    return f"{d.day}{suffix} {d:%b}" + (f"'{d:%y}" if year else "")


def clean_month(value):
    month = str(value or "").strip()
    try:
        datetime.strptime(month, "%Y-%m")
    except ValueError:
        raise ValidationError("Pick a valid month.")
    return month


def clean_day_of_month(value, required=False):
    if value in (None, ""):
        if required:
            raise ValidationError("Enter the day of the month, from 1 to 31.")
        return None
    try:
        day = int(value)
    except (TypeError, ValueError):
        raise ValidationError("Enter the day of the month, from 1 to 31.")
    if not 1 <= day <= 31:
        raise ValidationError("Enter the day of the month, from 1 to 31.")
    return day


def remind_ahead(conn):
    """How many days before its date a reminder shows (Prefs, `pref.remind_ahead`)."""
    row = conn.execute("SELECT value FROM meta WHERE key = 'pref.remind_ahead'").fetchone()
    return int(row[0]) if row else 3


def clean_choice(value, choices, message):
    if value not in choices:
        raise ValidationError(message)
    return value


def clean_ref(conn, table, value, message, required=True):
    """An id that must exist in `table` (a fixed table name, never user input)."""
    if value in (None, "") and not required:
        return None
    try:
        ref = int(value)
    except (TypeError, ValueError):
        raise ValidationError(message)
    if not conn.execute(f"SELECT 1 FROM {table} WHERE id = ?", (ref,)).fetchone():
        raise ValidationError(message)
    return ref


def sibling_path(suffix):
    """A file or folder kept beside the database, named after it: budgy.db -> budgy<suffix>."""
    path = db_path()
    return path.with_name(path.stem + suffix)


def people(conn):
    return [dict(r) for r in conn.execute("SELECT id, name, telegram, default_account_id FROM people ORDER BY id")]


def _link_telegram(conn, person_id, data):
    """When `telegram` is sent, link the person to that sender in the voice chat (empty
    unlinks). A sender belongs to one person, so linking takes it from anyone else."""
    if "telegram" in data:
        key = str(data.get("telegram") or "").strip()[:40] or None
        conn.execute("UPDATE people SET telegram = NULL WHERE telegram = ? AND id != ?", (key, person_id))
        conn.execute("UPDATE people SET telegram = ? WHERE id = ?", (key, person_id))


def add_person(conn, data):
    data = as_object(data)
    name = clean_name(data.get("name"), "person")
    try:
        with conn:
            cur = conn.execute("INSERT INTO people (name) VALUES (?)", (name,))
            _link_telegram(conn, cur.lastrowid, data)
            starter_categories(conn, cur.lastrowid)
    except sqlite3.IntegrityError:
        raise ValidationError(f'"{name}" is already here.')
    return {"id": cur.lastrowid, "name": name}


def update_person(conn, person_id, data):
    """Rename a person; `telegram` links them to a chat sender and `default_account_id` sets
    their default account (one of their own; empty clears it). Either left out stays as is."""
    if not conn.execute("SELECT 1 FROM people WHERE id = ?", (person_id,)).fetchone():
        return None
    data = as_object(data)
    name = clean_name(data.get("name"), "person")
    account = None
    if data.get("default_account_id") not in (None, ""):
        account = clean_ref(conn, "accounts", data["default_account_id"], "Choose one of their accounts.")
        if conn.execute("SELECT person_id FROM accounts WHERE id = ?", (account,)).fetchone()[0] != person_id:
            raise ValidationError("The default account has to be one of their own.")
    try:
        with conn:
            conn.execute("UPDATE people SET name = ? WHERE id = ?", (name, person_id))
            _link_telegram(conn, person_id, data)
            if "default_account_id" in data:
                conn.execute("UPDATE people SET default_account_id = ? WHERE id = ?", (account, person_id))
    except sqlite3.IntegrityError:
        raise ValidationError(f'"{name}" is already here.')
    return {"id": person_id, "name": name}


# Everything a person can own. Spending follows the account, so entries move with accounts.
PERSON_TABLES = ("accounts", "incomes", "commitments", "holdings", "goals", "usual_items", "reminders", "documents")


def person_things(conn, person_id):
    """{table: rows owned} for one person, leaving out tables where they own nothing."""
    counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t} WHERE person_id = ?", (person_id,)).fetchone()[0]
              for t in PERSON_TABLES}
    return {t: n for t, n in counts.items() if n}


def _forget_person(conn, person_id):
    """What is kept about a person outside the tables they own: ids are reused, so a new person
    must not inherit their start-up pick or their phone's address and state."""
    conn.execute("UPDATE meta SET value = '' WHERE key = 'pref.start_who' AND value = ?", (str(person_id),))
    conn.execute("DELETE FROM meta WHERE key IN (?, ?, ?, ?)",
                 tuple(f"phone.{k}.{person_id}" for k in ("seen", "address", "has", "pushed")))


def purge_person(conn, person_id):
    """Delete a person and everything they own, inside the caller's transaction: their accounts with
    every entry in them, income, commitments, holdings (bonds too), goals, usual day, reminders,
    documents, categories and places. Money moved between their accounts and someone else's really
    moved, so it is folded into the other account's starting balance (as deleting an account does).
    Returns the stored names of their documents' files, for the caller to delete."""
    accounts = [r[0] for r in conn.execute("SELECT id FROM accounts WHERE person_id = ?", (person_id,))]
    mine = set(accounts)
    marks = ",".join("?" * len(accounts)) or "NULL"
    for r in conn.execute(
            f"""SELECT account_id, to_account_id, amount_paise FROM transactions
                WHERE kind = 'transfer' AND status = 'confirmed'
                AND (account_id IN ({marks})) != (to_account_id IN ({marks}))""", accounts * 2).fetchall():
        other, change = ((r["to_account_id"], r["amount_paise"]) if r["account_id"] in mine
                         else (r["account_id"], -r["amount_paise"]))
        conn.execute("UPDATE accounts SET opening_paise = opening_paise + ? WHERE id = ?", (change, other))
    for table in ("people", "incomes", "commitments"):
        column = "default_account_id" if table == "people" else "account_id"
        conn.execute(f"UPDATE {table} SET {column} = NULL WHERE {column} IN ({marks})", accounts)
    conn.execute("UPDATE transactions SET settles_id = NULL WHERE settles_id IS NOT NULL")   # unused since 0.6
    conn.execute(f"DELETE FROM transactions WHERE account_id IN ({marks}) OR to_account_id IN ({marks})", accounts * 2)
    conn.execute(f"DELETE FROM usual_items WHERE person_id = ? OR account_id IN ({marks})", (person_id, *accounts))
    conn.execute("DELETE FROM bonds WHERE holding_id IN (SELECT id FROM holdings WHERE person_id = ?)", (person_id,))
    for table in ("holdings", "commitments", "incomes", "goals", "reminders"):
        conn.execute(f"DELETE FROM {table} WHERE person_id = ?", (person_id,))
    files = [r[0] for r in conn.execute("SELECT stored FROM documents WHERE person_id = ?", (person_id,))]
    conn.execute("DELETE FROM documents WHERE person_id = ?", (person_id,))
    conn.execute("DELETE FROM accounts WHERE person_id = ?", (person_id,))
    realign_categories(conn)   # nothing of anyone else's stays filed under theirs
    conn.execute("DELETE FROM categories WHERE person_id = ?", (person_id,))
    realign_places(conn)
    conn.execute("DELETE FROM places WHERE person_id = ?", (person_id,))
    conn.execute("DELETE FROM tags WHERE id NOT IN (SELECT tag_id FROM transaction_tags)")
    _forget_person(conn, person_id)
    # What their phone sent, still waiting in Review, names nobody now (voice.BOT).
    conn.execute("UPDATE inbox SET sender_key = 'bot' WHERE sender_key = ?", (f"person:{person_id}",))
    conn.execute("DELETE FROM people WHERE id = ?", (person_id,))
    return files


def remove_person(conn, person_id, data):
    """Remove a person. `things` = "hand" (the default) hands everything they own (accounts and so
    their entries, income, commitments, holdings, goals, usual day, reminders, documents,
    categories, places) to `into`, deleting nothing; categories with a name `into` already has join
    theirs. "delete" deletes it all with them (purge_person); Prefs offers an export first."""
    row = conn.execute("SELECT name FROM people WHERE id = ?", (person_id,)).fetchone()
    if not row:
        return None
    if conn.execute("SELECT COUNT(*) FROM people").fetchone()[0] == 1:
        raise ValidationError("Budgy needs at least one person.")
    data = as_object(data)
    how = clean_choice(data.get("things") or "hand", ("hand", "delete"), "Choose whether their things change hands or go with them.")
    into = None
    if how == "delete":
        with conn:
            files = purge_person(conn, person_id)
        from . import documents  # imports db, so not at the top
        for name in files:
            (documents.folder() / name).unlink(missing_ok=True)
    else:
        into = clean_ref(conn, "people", data.get("into"), "Choose who takes over their things.")
        if into == person_id:
            raise ValidationError("Choose someone else to take over their things.")
        _hand_over(conn, person_id, row["name"], into)
    from . import connections  # imports db, so not at the top
    for key in ("kite", "groww"):
        if str(connections.get(key, "person_id") or "") == str(person_id):
            connections.put(key, person_id=into)   # None: the first person, as before one was picked
    links = connections.get("phone_links", "keys") or {}
    if str(person_id) in links:
        connections.put("phone_links", keys={k: v for k, v in links.items() if k != str(person_id)})
    return {"removed": True, "into": into}


def _hand_over(conn, person_id, name, into):
    with conn:
        # Two incomes with the same label from the same month cannot share an owner; keep both apart.
        conn.execute(
            """UPDATE incomes SET label = substr(label || ' (' || ? || ')', 1, 40)
               WHERE person_id = ? AND EXISTS (
                   SELECT 1 FROM incomes o WHERE o.person_id = ? AND o.label = incomes.label
                   AND o.effective_from = incomes.effective_from)""", (name, person_id, into))
        for table in PERSON_TABLES:
            conn.execute(f"UPDATE {table} SET person_id = ? WHERE person_id = ?", (into, person_id))
        # Their categories: ones the other person lacks move over; the rest join theirs of the same name.
        conn.execute("""UPDATE categories SET person_id = ? WHERE person_id = ? AND fixed = 0 AND NOT EXISTS (
                            SELECT 1 FROM categories o WHERE o.person_id = ? AND o.name = categories.name
                            AND o.kind = categories.kind)""", (into, person_id, into))
        realign_categories(conn)
        conn.execute("DELETE FROM categories WHERE person_id = ?", (person_id,))
        # Their places the same way: ones the other lacks move over, the rest join theirs.
        conn.execute("""UPDATE places SET person_id = ? WHERE person_id = ? AND NOT EXISTS (
                            SELECT 1 FROM places o WHERE o.person_id = ? AND o.name = places.name)""",
                     (into, person_id, into))
        realign_places(conn)
        conn.execute("DELETE FROM places WHERE person_id = ?", (person_id,))
        _forget_person(conn, person_id)
        # What their phone sent (voice.PHONE): ids are reused, so a new person must not inherit it.
        conn.execute("UPDATE inbox SET sender_key = ? WHERE sender_key = ?", (f"person:{into}", f"person:{person_id}"))
        conn.execute("DELETE FROM people WHERE id = ?", (person_id,))


def today():
    return date.today()
