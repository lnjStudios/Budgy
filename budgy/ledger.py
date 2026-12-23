"""Day-to-day money: spending accounts, categories, entries and the month summary."""

import calendar
import sqlite3
from datetime import date, datetime, timedelta

from . import db
from .db import ValidationError

# Money between you and someone outside the household, by name (`person`):
#   'lent'      you gave them money they will pay back     'repaid'    they paid you back
#   'borrowed'  they gave you money you will pay back      'returned'  you paid them back
# None of these is spending or income; all move an account's balance.
# Money between an account and Wealth, made only by bonds.py (source 'bond'), by putting money
# into or taking it out of a holding (wealth.move, source 'holding'), by paying an investment
# commitment, a SIP (income.pay, source 'commitment'), or from a bank statement, is neither too:
#   'to_wealth'  paid into an investment or fund  'from_wealth'  money back from one
KINDS = ("expense", "income", "transfer", "lent", "repaid", "borrowed", "returned", "to_wealth", "from_wealth")
DEBT_KINDS = ("lent", "repaid", "borrowed", "returned")
WEALTH_KINDS = ("to_wealth", "from_wealth")
# Money owed is kept per person, not per entry: everything lent to one name (any case) from one
# household member's accounts is one pool, and paying back comes off the pool, never beyond it.
# Which lent entries a pay-back covers is worked out oldest first, only to show what is open.
BACK = {"repaid": "lent", "returned": "borrowed"}
WAY = {"lent": "lent", "repaid": "lent", "borrowed": "borrowed", "returned": "borrowed"}
MONEY_IN = ("income", "repaid", "borrowed", "from_wealth")
RECONCILE = {"opening": None, "missing": "Missing cash", "rounding": "Rounding", "untracked": "Untracked spending"}
SOURCES = ("manual", "voice", "statement", "estimate", "bond", "holding", "commitment")
BOND_MADE = "Made by a bond payout: undo it in Wealth > Platforms rather than changing it here."
HOLDING_MADE = "Money moved with a holding in Wealth: delete this entry to take the move back, then do it again there."
STATUSES = ("confirmed", "pending")
ACCOUNT_KINDS = ("bank", "cash", "wallet", "card")


def owner_filter(who, column="account_id"):
    """SQL fragment and parameters limiting entries to one person's accounts."""
    if who is None:
        return "", []
    return f" AND {column} IN (SELECT id FROM accounts WHERE person_id = ?)", [who]


# ---------- lookups ----------

def accounts(conn, hidden=False):
    """Accounts in use (or the hidden ones), each with the balance its entries add up to
    and how many entries touch it."""
    moved = {}
    for r in conn.execute(
        """SELECT account_id, to_account_id, kind, SUM(amount_paise) AS paise
           FROM transactions WHERE status = 'confirmed' GROUP BY account_id, to_account_id, kind"""):
        sign = 1 if r["kind"] in MONEY_IN else -1
        moved[r["account_id"]] = moved.get(r["account_id"], 0) + sign * r["paise"]
        if r["kind"] == "transfer":
            moved[r["to_account_id"]] = moved.get(r["to_account_id"], 0) + r["paise"]
    out = []
    for r in conn.execute(
        """SELECT a.id, a.name, a.kind, a.person_id, p.name AS person, a.opening_paise,
                  (SELECT COUNT(*) FROM transactions t WHERE a.id IN (t.account_id, t.to_account_id)) AS entries
           FROM accounts a LEFT JOIN people p ON p.id = a.person_id
           WHERE a.archived = ? ORDER BY a.id""", (1 if hidden else 0,)):
        a = dict(r)
        a["balance_paise"] = a.pop("opening_paise") + moved.get(a["id"], 0)
        out.append(a)
    return out


def delete_account(conn, account_id, data):
    """Delete an account for good. Its entries (and usual-day items) either move to another
    account (`entries` = "move", `into`) or are deleted with it ("delete")."""
    if not conn.execute("SELECT 1 FROM accounts WHERE id = ?", (account_id,)).fetchone():
        return None
    data = db.as_object(data)
    how = db.clean_choice(data.get("entries") or "delete", ("move", "delete"),
                          "Choose whether its entries move or go with it.")
    into = None
    if how == "move":
        into = db.clean_ref(conn, "accounts", data.get("into"), "Choose the account its entries move to.")
        if into == account_id:
            raise ValidationError("Choose a different account for its entries.")
    with conn:
        if how == "move":
            # A move between the two would now be a move to itself, which means nothing.
            conn.execute(
                """DELETE FROM transactions WHERE kind = 'transfer' AND
                   ((account_id = ? AND to_account_id = ?) OR (account_id = ? AND to_account_id = ?))""",
                (account_id, into, into, account_id))
            conn.execute("UPDATE transactions SET account_id = ? WHERE account_id = ?", (into, account_id))
            conn.execute("UPDATE transactions SET to_account_id = ? WHERE to_account_id = ?", (into, account_id))
            conn.execute("UPDATE usual_items SET account_id = ? WHERE account_id = ?", (into, account_id))
            db.realign_categories(conn)   # moved to someone else's account: filed under their categories
        else:
            # Money moved to or from another account really moved: keep that account's
            # balance where it is by folding the deleted move into its starting balance.
            for r in conn.execute(
                """SELECT account_id, to_account_id, amount_paise FROM transactions
                   WHERE kind = 'transfer' AND status = 'confirmed' AND ? IN (account_id, to_account_id)""",
                (account_id,)).fetchall():
                other, change = ((r["to_account_id"], r["amount_paise"]) if r["account_id"] == account_id
                                 else (r["account_id"], -r["amount_paise"]))
                conn.execute("UPDATE accounts SET opening_paise = opening_paise + ? WHERE id = ?", (change, other))
            conn.execute("DELETE FROM transactions WHERE ? IN (account_id, to_account_id)", (account_id,))
            conn.execute("DELETE FROM usual_items WHERE account_id = ?", (account_id,))
            conn.execute("DELETE FROM tags WHERE id NOT IN (SELECT tag_id FROM transaction_tags)")
        conn.execute("UPDATE people SET default_account_id = NULL WHERE default_account_id = ?", (account_id,))
        conn.execute("UPDATE incomes SET account_id = NULL WHERE account_id = ?", (account_id,))
        conn.execute("UPDATE commitments SET account_id = NULL WHERE account_id = ?", (account_id,))
        conn.execute("DELETE FROM accounts WHERE id = ?", (account_id,))
        try:
            check_pools(conn)
        except ValidationError as err:
            raise ValidationError(f"{err} Pay-backs in another account count against what was lent or borrowed"
                                  " from this one: move its entries instead, or delete those pay-backs first.") from None
    return {"deleted": True, "moved_to": into}


def set_balance(conn, account_id, data, today=None):
    """Make an account's balance match what is really there.

    reason 'opening' corrects the starting balance and records nothing. Any other
    reason records the difference as an entry: spending under that name if money
    is missing, "Other income" if there is more than expected.
    """
    account = next((a for a in accounts(conn) if a["id"] == account_id), None)
    if not account:
        return None
    data = db.as_object(data)
    actual = db.to_paise(data.get("actual"), "actual balance", allow_zero=True)
    reason = db.clean_choice(data.get("reason", "opening"), RECONCILE, "Choose what the difference is.")
    diff = actual - account["balance_paise"]
    if diff and reason == "opening":
        with conn:
            conn.execute("UPDATE accounts SET opening_paise = opening_paise + ? WHERE id = ?", (diff, account_id))
    elif diff:
        kind, name = ("expense", RECONCILE[reason]) if diff < 0 else ("income", "Other income")
        row = conn.execute("SELECT id FROM categories WHERE person_id = ? AND name = ? AND kind = ?",
                           (account["person_id"], name, kind)).fetchone()
        category_id = row["id"] if row else add_category(
            conn, {"name": name, "kind": kind, "person_id": account["person_id"]})["id"]
        create_transaction(conn, {
            "amount": abs(diff) / 100, "day": (today or db.today()).isoformat(), "kind": kind,
            "account_id": account_id, "category_id": category_id, "note": "Balance check"})
    return {"id": account_id, "balance_paise": actual, "difference_paise": diff}


def _inr(paise):
    return f"₹{paise / 100:,.2f}".replace(".00", "")


def _pools(rows):
    """What is still open on each lent or borrowed entry: per pool (name, way, owner), what was
    paid back covers the entries oldest first. Rows need id, kind, person, owner_id, day, amount_paise."""
    back, open_ = {}, {}
    for r in rows:
        key = (r["person"].casefold(), WAY[r["kind"]], r["owner_id"])
        if r["kind"] in BACK:
            back[key] = back.get(key, 0) + r["amount_paise"]
        else:
            open_.setdefault(key, []).append(r)
    left = {}
    for key, debts_ in open_.items():
        paid = back.get(key, 0)
        for r in sorted(debts_, key=lambda r: (r["day"], r["id"])):
            covered = min(paid, r["amount_paise"])
            paid -= covered
            left[r["id"]] = r["amount_paise"] - covered
    return left


def check_pools(conn):
    """Raise ValidationError if anyone has paid back more than was lent or borrowed. Run inside
    the write's transaction, so the write is undone."""
    row = conn.execute(
        f"""SELECT MIN(t.person) AS person, a.person_id AS owner_id, p.name AS owner,
                   CASE WHEN t.kind IN ('lent', 'repaid') THEN 'lent' ELSE 'borrowed' END AS way,
                   SUM(CASE WHEN t.kind IN ('lent', 'borrowed') THEN t.amount_paise ELSE 0 END) AS owed,
                   SUM(CASE WHEN t.kind IN ('repaid', 'returned') THEN t.amount_paise ELSE 0 END) AS back
            FROM transactions t JOIN accounts a ON a.id = t.account_id LEFT JOIN people p ON p.id = a.person_id
            WHERE t.kind IN {DEBT_KINDS} AND t.status = 'confirmed'
            GROUP BY t.person COLLATE NOCASE, way, a.person_id HAVING back > owed LIMIT 1""").fetchone()
    if not row:
        return
    name, back, owed = row["person"], _inr(row["back"]), _inr(row["owed"])
    if row["way"] == "lent":
        msg = (f"{name} would have paid back {back}, more than the {owed} lent to them." if row["owed"]
               else f"{name} would have paid back {back}, but nothing is lent to them.")
    else:
        msg = (f"You would have paid {name} back {back}, more than the {owed} borrowed from them." if row["owed"]
               else f"You would have paid {name} back {back}, but nothing is borrowed from them.")
    # Lent from someone else's accounts: the pay-back went into the wrong person's account.
    if conn.execute("""SELECT 1 FROM transactions t JOIN accounts a ON a.id = t.account_id
                       WHERE t.kind = ? AND t.person = ? COLLATE NOCASE AND a.person_id IS NOT ? LIMIT 1""",
                    (row["way"], row["person"], row["owner_id"])).fetchone():
        msg += f" That counts for {row['owner']}: use an account of whoever {row['way']} it."
    raise ValidationError(msg)


def debts(conn, who=None, editing=None):
    """Lent and borrowed entries not yet paid back in full, oldest first, each with what is
    still `left_paise` and its account's owner (`owner_id`). `editing`, a pay-back being
    edited, is left out, so the open amounts are what it could pay back."""
    own, args = owner_filter(who, "t.account_id")
    rows = conn.execute(
        f"""SELECT t.id, t.kind, t.person, t.day, t.note, t.account_id, a.name AS account,
                   a.person_id AS owner_id, t.amount_paise
            FROM transactions t JOIN accounts a ON a.id = t.account_id
            WHERE t.kind IN {DEBT_KINDS} AND t.status = 'confirmed' AND t.id IS NOT ?{own}
            ORDER BY t.day, t.id""", (editing, *args)).fetchall()
    left = _pools(rows)
    return [{**dict(r), "left_paise": left[r["id"]]} for r in rows if r["kind"] not in BACK and left[r["id"]] > 0]


def balances(conn, day, who=None):
    """Accounts in use with what they hold at the end of `day` (their starting balance plus
    the entries by then), for Wealth. `started` says whether any entry is that old."""
    own, args = (" AND a.person_id = ?", [who]) if who is not None else ("", [])
    return [dict(r) for r in conn.execute(
        f"""SELECT a.id, a.name, a.kind, a.person_id, p.name AS person, COUNT(t.id) > 0 AS started,
                   a.opening_paise + COALESCE(SUM(CASE WHEN t.to_account_id = a.id THEN t.amount_paise
                                                       WHEN t.kind IN {MONEY_IN} THEN t.amount_paise
                                                       ELSE -t.amount_paise END), 0) AS balance_paise
            FROM accounts a LEFT JOIN people p ON p.id = a.person_id
            LEFT JOIN transactions t ON a.id IN (t.account_id, t.to_account_id) AND t.day <= ? AND t.status = 'confirmed'
            WHERE a.archived = 0{own}
            GROUP BY a.id ORDER BY a.id""", (day, *args)).fetchall()]


def debts_on(conn, day, who=None):
    """What each person still owed, or was owed, at the end of `day`, per household member:
    [{kind, person, left_paise, person_id, owner}], for Wealth."""
    own, args = owner_filter(who, "t.account_id")
    rows = conn.execute(
        f"""SELECT CASE WHEN t.kind IN ('lent', 'repaid') THEN 'lent' ELSE 'borrowed' END AS kind,
                   MIN(t.person) AS person, a.person_id, p.name AS owner,
                   SUM(CASE WHEN t.kind IN ('lent', 'borrowed') THEN t.amount_paise ELSE -t.amount_paise END) AS left_paise
            FROM transactions t JOIN accounts a ON a.id = t.account_id LEFT JOIN people p ON p.id = a.person_id
            WHERE t.kind IN {DEBT_KINDS} AND t.status = 'confirmed' AND t.day <= ?{own}
            GROUP BY 1, t.person COLLATE NOCASE, a.person_id ORDER BY MIN(t.day)""", (day, *args)).fetchall()
    return [dict(r) for r in rows if r["left_paise"] > 0]


def debt_people(conn):
    """Every name money has been lent to or borrowed from, as first written."""
    return [r["person"] for r in conn.execute(
        f"""SELECT MIN(person) AS person FROM transactions WHERE kind IN {DEBT_KINDS}
            GROUP BY person COLLATE NOCASE ORDER BY MAX(day) DESC""")]


def debt_history(conn, person=None, who=None):
    """Every lent, borrowed and paid-back entry, with one person (any spelling of the name) or
    with anyone, newest first; lent and borrowed ones carry what is still `left_paise`."""
    own, args = owner_filter(who, "t.account_id")
    named, name = (" AND t.person = ? COLLATE NOCASE", [person]) if person else ("", [])
    rows = _with_tags(conn, conn.execute(
        _SELECT + f" WHERE t.kind IN {DEBT_KINDS} AND t.status = 'confirmed'{named}{own}"
        " ORDER BY t.day DESC, t.id DESC", (*name, *args)).fetchall())
    left = _pools(rows)
    for r in rows:
        if r["kind"] not in BACK:
            r["left_paise"] = left[r["id"]]
    return rows


def _known_name(conn, name, txn_id=None):
    """A name already used for money owed, as first written, when this one matches it but for
    case ("deva" -> "Deva"), so one person never splits in two. The entry being edited does
    not count, so it can fix its own spelling."""
    row = conn.execute(f"""SELECT person FROM transactions WHERE kind IN {DEBT_KINDS} AND person = ? COLLATE NOCASE
                           AND id IS NOT ? ORDER BY id LIMIT 1""", (name, txn_id)).fetchone()
    return row["person"] if row else name


def categories(conn, who=None):
    """Categories in the order forms offer them, each with its owner (`person_id`, `person`)
    and whether it is their fixed-costs one. With `who`, only that person's."""
    own, args = (" WHERE c.person_id = ?", [who]) if who is not None else ("", [])
    return [dict(r) for r in conn.execute(
        f"""SELECT c.id, c.person_id, p.name AS person, c.name, c.kind, c.color, c.fixed
            FROM categories c JOIN people p ON p.id = c.person_id{own} ORDER BY c.sort, c.id""", args)]


def _tagged(who):
    """SQL fragment and parameters limiting transaction_tags rows to one person's entries."""
    own, args = owner_filter(who)
    return (f" AND transaction_id IN (SELECT id FROM transactions WHERE 1 = 1{own})", args) if own else ("", [])


def tags(conn, who=None):
    """Tag names in use; with `who`, only those on that person's entries."""
    own, args = _tagged(who)
    return [r["name"] for r in conn.execute(
        f"""SELECT name FROM tags WHERE id IN (SELECT tag_id FROM transaction_tags WHERE 1 = 1{own})
            ORDER BY name""", args)]


def add_category(conn, data):
    """A new category for one person (`person_id`, else the first)."""
    data = db.as_object(data)
    name = db.clean_name(data.get("name"), "category")
    kind = db.clean_choice(data.get("kind", "expense"), ("expense", "income"),
                           "A category is for either spending or income.")
    color = db.clean_color(data.get("color"))
    person_id = db.clean_ref(conn, "people", data.get("person_id"), "Choose whose category this is.", required=False)
    if person_id is None:
        person_id = conn.execute("SELECT MIN(id) FROM people").fetchone()[0]
    try:
        with conn:
            sort = conn.execute("SELECT COALESCE(MAX(sort), 0) + 1 FROM categories").fetchone()[0]
            cur = conn.execute("INSERT INTO categories (person_id, name, kind, sort, color) VALUES (?, ?, ?, ?, ?)",
                               (person_id, name, kind, sort, color))
    except sqlite3.IntegrityError:
        raise ValidationError(f'A category called "{name}" already exists.')
    return {"id": cur.lastrowid, "person_id": person_id, "name": name, "kind": kind, "color": color, "fixed": 0}


# Where a category id is used. Entries, commitments and usual-day items all point at one.
_CATEGORY_USERS = ("transactions", "commitments", "usual_items")


def _category_use(conn, category_id):
    return {t: conn.execute(f"SELECT COUNT(*) FROM {t} WHERE category_id = ?", (category_id,)).fetchone()[0]
            for t in _CATEGORY_USERS}


def lists(conn, who=None):
    """Categories, tags and people with how much each is used, for the editor in Prefs.
    With `who`, only that person's categories, and the tags on their entries counted there."""
    cats = []
    for c in categories(conn, who):
        use = _category_use(conn, c["id"])
        cats.append({**c, "entries": use["transactions"], "other_uses": use["commitments"] + use["usual_items"]})
    own, args = _tagged(who)
    tag_rows = [dict(r) for r in conn.execute(
        f"""SELECT g.id, g.name, COUNT(*) AS entries FROM tags g
            JOIN transaction_tags tt ON tt.tag_id = g.id WHERE 1 = 1{own} GROUP BY g.id ORDER BY g.name""", args)]
    people = [{**person, "owns": db.person_things(conn, person["id"])} for person in db.people(conn)]
    return {"categories": cats, "tags": tag_rows, "people": people}


def reorder_categories(conn, data):
    """Save the order categories are offered in: `ids` from first to last."""
    ids = db.as_object(data).get("ids")
    if not isinstance(ids, list) or not ids:
        raise ValidationError("Send the categories in their new order.")
    try:
        ids = [int(i) for i in ids]
    except (TypeError, ValueError):
        raise ValidationError("That order could not be read.")
    with conn:
        conn.executemany("UPDATE categories SET sort = ? WHERE id = ?", list(enumerate(ids)))
    return categories(conn)


def update_category(conn, category_id, data):
    """Rename a category or give it a chart colour (`color` 1..8, empty = by rank; left out = kept).
    Its kind can change only while nothing uses it."""
    row = conn.execute("SELECT kind, color, fixed FROM categories WHERE id = ?", (category_id,)).fetchone()
    if not row:
        return None
    data = db.as_object(data)
    name = db.clean_name(data.get("name"), "category")
    kind = db.clean_choice(data.get("kind", row["kind"]), ("expense", "income"),
                           "A category is for either spending or income.")
    if kind != row["kind"] and row["fixed"]:
        raise ValidationError("Commitments are filed under this category, so it stays a spending category.")
    if kind != row["kind"] and any(_category_use(conn, category_id).values()):
        raise ValidationError("This category is in use, so it cannot switch between spending and income.")
    color = db.clean_color(data["color"]) if "color" in data else row["color"]
    try:
        with conn:
            conn.execute("UPDATE categories SET name = ?, kind = ?, color = ? WHERE id = ?",
                         (name, kind, color, category_id))
    except sqlite3.IntegrityError:
        raise ValidationError(f'A category called "{name}" already exists. Merge into it instead.')
    return {"id": category_id, "name": name, "kind": kind, "color": color}


def _is_fixed(conn, category_id):
    return category_id in db.fixed_categories(conn)


def delete_category(conn, category_id):
    if _is_fixed(conn, category_id):
        raise ValidationError("Commitments are filed under this category, so it cannot go. Rename it if you like.")
    use = _category_use(conn, category_id)
    if use["transactions"]:
        n = use["transactions"]
        raise ValidationError(f"{n} {'entry uses' if n == 1 else 'entries use'} this category. Merge it into another instead.")
    if use["commitments"] or use["usual_items"]:
        raise ValidationError("A commitment or usual-day item uses this category. Merge it into another instead.")
    with conn:
        return conn.execute("DELETE FROM categories WHERE id = ?", (category_id,)).rowcount > 0


def merge_category(conn, category_id, data):
    """Move everything filed under one category to another of the same kind and owner, then drop it."""
    row = conn.execute("SELECT person_id, name, kind FROM categories WHERE id = ?", (category_id,)).fetchone()
    if not row:
        return None
    into = db.clean_ref(conn, "categories", db.as_object(data).get("into"), "Choose the category to merge into.")
    target = conn.execute("SELECT person_id, name, kind FROM categories WHERE id = ?", (into,)).fetchone()
    if into == category_id:
        raise ValidationError("Choose a different category to merge into.")
    if target["person_id"] != row["person_id"]:
        raise ValidationError("A category can only merge into another of the same person's.")
    if _is_fixed(conn, category_id):
        raise ValidationError("Commitments are filed under this category, so it cannot merge away. Merge others into it instead.")
    if target["kind"] != row["kind"]:
        raise ValidationError("A spending category can only merge into another spending category, and income into income.")
    moved = _category_use(conn, category_id)["transactions"]
    with conn:
        for table in _CATEGORY_USERS:
            conn.execute(f"UPDATE {table} SET category_id = ? WHERE category_id = ?", (into, category_id))
        conn.execute("DELETE FROM categories WHERE id = ?", (category_id,))
    return {"id": into, "name": target["name"], "moved": moved}


def _tag_uses(conn, tag_id, who=None):
    own, args = _tagged(who)
    return conn.execute(f"SELECT COUNT(*) FROM transaction_tags WHERE tag_id = ?{own}", (tag_id, *args)).fetchone()[0]


def rename_tag(conn, tag_id, data, who=None):
    """Rename a tag; with `who`, only on that person's entries (others keep the old name).
    Renaming it to one that exists merges the two."""
    if not conn.execute("SELECT 1 FROM tags WHERE id = ?", (tag_id,)).fetchone():
        return None
    mine = _tag_uses(conn, tag_id, who)
    if who is not None and not mine:
        return None
    names = _clean_tags([db.as_object(data).get("name") or ""])
    if not names:
        raise ValidationError("Give the tag a name.")
    name = names[0]
    other = conn.execute("SELECT id FROM tags WHERE name = ? AND id != ?", (name, tag_id)).fetchone()
    with conn:
        if not other and mine == _tag_uses(conn, tag_id):
            conn.execute("UPDATE tags SET name = ? WHERE id = ?", (name, tag_id))
            return {"id": tag_id, "name": name, "merged": False}
        into = other["id"] if other else conn.execute("INSERT INTO tags (name) VALUES (?)", (name,)).lastrowid
        own, args = _tagged(who)
        conn.execute(f"""INSERT OR IGNORE INTO transaction_tags (transaction_id, tag_id)
                         SELECT transaction_id, ? FROM transaction_tags WHERE tag_id = ?{own}""", (into, tag_id, *args))
        conn.execute(f"DELETE FROM transaction_tags WHERE tag_id = ?{own}", (tag_id, *args))
        conn.execute("DELETE FROM tags WHERE id NOT IN (SELECT tag_id FROM transaction_tags)")
    return {"id": into, "name": name, "merged": bool(other)}


def delete_tag(conn, tag_id, who=None):
    """Take a tag off every entry (with `who`, off that person's). The entries themselves stay."""
    own, args = _tagged(who)
    with conn:
        gone = conn.execute(f"DELETE FROM transaction_tags WHERE tag_id = ?{own}", (tag_id, *args)).rowcount
        conn.execute("DELETE FROM tags WHERE id NOT IN (SELECT tag_id FROM transaction_tags)")
    return gone > 0


def add_account(conn, data):
    data = db.as_object(data)
    name = db.clean_name(data.get("name"), "account")
    kind = db.clean_choice(data.get("kind", "bank"), ACCOUNT_KINDS,
                           "Account type must be bank, cash, wallet or card.")
    person_id = db.clean_ref(conn, "people", data.get("person_id"),
                             "Choose whose account this is.", required=False)
    if person_id is None:
        person_id = conn.execute("SELECT MIN(id) FROM people").fetchone()[0]
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO accounts (name, kind, person_id) VALUES (?, ?, ?)",
                (name, kind, person_id))
    except sqlite3.IntegrityError:
        raise ValidationError(f'An account called "{name}" already exists.')
    return {"id": cur.lastrowid, "name": name, "kind": kind, "person_id": person_id}


def update_account(conn, account_id, data):
    """Rename, retype, hand over or archive a spending account. Entries stay attached."""
    if not conn.execute("SELECT 1 FROM accounts WHERE id = ?", (account_id,)).fetchone():
        return None
    data = db.as_object(data)
    name = db.clean_name(data.get("name"), "account")
    kind = db.clean_choice(data.get("kind", "bank"), ACCOUNT_KINDS,
                           "Account type must be bank, cash, wallet or card.")
    person_id = db.clean_ref(conn, "people", data.get("person_id"), "Choose whose account this is.")
    archived = 1 if data.get("archived") else 0
    try:
        with conn:
            conn.execute(
                "UPDATE accounts SET name = ?, kind = ?, person_id = ?, archived = ? WHERE id = ?",
                (name, kind, person_id, archived, account_id))
            # Handed to someone else: it is no longer the old owner's default, and its entries
            # are filed under the new owner's categories.
            conn.execute("UPDATE people SET default_account_id = NULL WHERE default_account_id = ? AND id != ?",
                         (account_id, person_id))
            conn.execute("UPDATE incomes SET account_id = NULL WHERE account_id = ? AND person_id != ?",
                         (account_id, person_id))
            conn.execute("UPDATE commitments SET account_id = NULL WHERE account_id = ? AND person_id != ?",
                         (account_id, person_id))
            db.realign_categories(conn)
            check_pools(conn)   # pay-backs into it now count for its new owner
    except sqlite3.IntegrityError:
        raise ValidationError(f'An account called "{name}" already exists.')
    return {"id": account_id, "name": name, "kind": kind, "person_id": person_id, "archived": archived}


# ---------- entries ----------

def _clean_tags(raw):
    if raw is None:
        return []
    if isinstance(raw, str):
        raw = raw.split(",")  # commas separate tags, so one tag can be a few words ("office trip")
    if not isinstance(raw, list):
        raise ValidationError("Tags should be a list of words.")
    seen, out = set(), []
    for t in raw:
        t = " ".join(str(t).split()).lstrip("#").lower()
        if not t:
            continue
        if len(t) > 30:
            raise ValidationError("Keep each tag under 30 characters.")
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out


MAX_LINKS = 10


def _clean_links(raw):
    """Links or references to find an entry again: a web address, an order number, a UPI
    ref, whatever helps. One per line (or a list); blank lines and repeats dropped."""
    if raw is None:
        return []
    if isinstance(raw, str):
        raw = raw.splitlines()
    if not isinstance(raw, list):
        raise ValidationError("Links should be a list, one per line.")
    out = list(dict.fromkeys(" ".join(str(x).split()) for x in raw if str(x).strip()))
    if len(out) > MAX_LINKS:
        raise ValidationError(f"Keep it to {MAX_LINKS} links or references.")
    if any(len(x) > 500 for x in out):
        raise ValidationError("Keep each link or reference under 500 characters.")
    return out


def _clean_transaction(conn, data, txn_id=None):
    """The entry as it would be saved; txn_id is the entry being edited, if any."""
    data = db.as_object(data)
    paise = db.to_paise(data.get("amount"))
    if paise > 10_000_000_00:
        raise ValidationError("That amount is too large to be a single entry.")
    day = db.clean_day(data.get("day"))
    kind = db.clean_choice(data.get("kind", "expense"), KINDS,
                           "An entry is spent, received, moved, lent, borrowed or paid back.")

    account_id = db.clean_ref(conn, "accounts", data.get("account_id"),
                              "Choose which account the money came from.")
    to_account_id = None
    category_id = None
    person = None
    if kind in DEBT_KINDS:
        # Never paid back beyond what is open with them: checked by check_pools() once written.
        person = _known_name(conn, db.clean_name(data.get("person"), "person", 40), txn_id)
    elif kind in WEALTH_KINDS:
        if data.get("source") not in ("bond", "holding", "statement", "commitment"):
            raise ValidationError("Money to or from investments is logged in Wealth (by a bond, or the emergency fund's put in or take out) or from a bank statement.")
    elif kind == "transfer":
        to_account_id = db.clean_ref(conn, "accounts", data.get("to_account_id"),
                                     "Choose which account the money moved to.")
        if to_account_id == account_id:
            raise ValidationError("Money has to move between two different accounts.")
    else:
        category_id = db.clean_ref(conn, "categories", data.get("category_id"), "Choose a category.")
        row = conn.execute("SELECT name, kind FROM categories WHERE id = ?", (category_id,)).fetchone()
        if row["kind"] != kind:
            raise ValidationError("That category does not match the kind of entry.")
        # Filed under the account owner's own category: one of someone else's maps to theirs by name.
        owner = conn.execute("SELECT a.person_id, p.name FROM accounts a JOIN people p ON p.id = a.person_id"
                             " WHERE a.id = ?", (account_id,)).fetchone()
        category_id = db.category_for(conn, category_id, owner["person_id"])
        if category_id is None:
            raise ValidationError(f'{owner["name"]} has no category called "{row["name"]}". Add it in Prefs > Categories or pick one of theirs.')

    note = str(data.get("note") or "").strip()
    if len(note) > 300:
        raise ValidationError("Keep the note under 300 characters.")

    return {
        "day": day, "amount_paise": paise, "kind": kind, "account_id": account_id,
        "to_account_id": to_account_id, "category_id": category_id, "note": note,
        "source": db.clean_choice(data.get("source", "manual"), SOURCES, "Unknown entry source."),
        "status": db.clean_choice(data.get("status", "confirmed"), STATUSES, "Unknown entry status."),
        "source_ref": data.get("source_ref"), "raw_text": data.get("raw_text"),
        "tags": _clean_tags(data.get("tags")), "person": person,
        "links": _clean_links(data.get("links")),
    }


def _set_tags(conn, txn_id, names):
    conn.execute("DELETE FROM transaction_tags WHERE transaction_id = ?", (txn_id,))
    for name in names:
        conn.execute("INSERT OR IGNORE INTO tags (name) VALUES (?)", (name,))
        tag_id = conn.execute("SELECT id FROM tags WHERE name = ?", (name,)).fetchone()[0]
        conn.execute("INSERT OR IGNORE INTO transaction_tags VALUES (?, ?)", (txn_id, tag_id))
    conn.execute("DELETE FROM tags WHERE id NOT IN (SELECT tag_id FROM transaction_tags)")


def check_transaction(conn, data):
    """Raise ValidationError if this entry could not be saved; saves nothing."""
    _clean_transaction(conn, data)


def insert_transaction(conn, t):
    """Write a cleaned entry without committing; returns its id."""
    cur = conn.execute(
        """INSERT INTO transactions
           (day, amount_paise, kind, account_id, to_account_id, category_id, note,
            source, status, source_ref, raw_text, created_at, person, links)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (t["day"], t["amount_paise"], t["kind"], t["account_id"], t["to_account_id"],
         t["category_id"], t["note"], t["source"], t["status"], t["source_ref"],
         t["raw_text"], datetime.now().isoformat(timespec="seconds"), t["person"],
         "\n".join(t.get("links", []))),
    )
    _set_tags(conn, cur.lastrowid, t["tags"])
    return cur.lastrowid


def create_transaction(conn, data):
    t = _clean_transaction(conn, data)
    with conn:
        txn_id = insert_transaction(conn, t)
        check_pools(conn)
    return get_transaction(conn, txn_id)


def _write(conn, txn_id, t):
    conn.execute(
        """UPDATE transactions SET day = ?, amount_paise = ?, kind = ?, account_id = ?,
           to_account_id = ?, category_id = ?, note = ?, status = ?, person = ?, links = ?
           WHERE id = ?""",
        (t["day"], t["amount_paise"], t["kind"], t["account_id"], t["to_account_id"],
         t["category_id"], t["note"], t["status"], t["person"], "\n".join(t["links"]), txn_id),
    )
    _set_tags(conn, txn_id, t["tags"])


def update_transaction(conn, txn_id, data):
    row = conn.execute("SELECT source FROM transactions WHERE id = ?", (txn_id,)).fetchone()
    if not row:
        return None
    if row["source"] in ("bond", "holding"):
        raise ValidationError(BOND_MADE if row["source"] == "bond" else HOLDING_MADE)
    t = _clean_transaction(conn, data, txn_id)
    with conn:
        _write(conn, txn_id, t)
        check_pools(conn)
    return get_transaction(conn, txn_id)


# ---------- bulk edit ----------
#
# changes = {field: {"op": ..., "value": ..., "find": ...}}, the same for every entry picked:
#   note           set | append | prepend | replace (find -> value) | clear
#   tags           add | remove | set | clear
#   day            set (a date) | shift (a number of days, may be negative)
#   amount         set (rupees)
#   category_id, account_id, to_account_id, person    set
# Each changed entry goes through the same checks as a single edit; all are saved, or none.

_BULK_OPS = {
    "note": ("set", "append", "prepend", "replace", "clear"),
    "tags": ("add", "remove", "set", "clear"),
    "day": ("set", "shift"),
    "amount": ("set",), "category_id": ("set",), "account_id": ("set",),
    "to_account_id": ("set",), "person": ("set",),
}


def _bulk_apply(t, field, change):
    op, value = change["op"], change.get("value")
    if field == "note":
        note = t["note"]
        if op == "set":
            t["note"] = str(value or "").strip()
        elif op == "clear":
            t["note"] = ""
        elif op == "replace":
            find = str(change.get("find") or "")
            if not find:
                raise ValidationError("Type the words to find in the note.")
            t["note"] = note.replace(find, str(value or "")).strip()
        else:
            add = str(value or "").strip()
            if not add:
                raise ValidationError("Type the words to add to the note.")
            t["note"] = " ".join(filter(None, (note, add) if op == "append" else (add, note)))
    elif field == "tags":
        names = _clean_tags(value)
        if op in ("add", "remove") and not names:
            raise ValidationError(f"Type the tags to {op}.")
        if op == "add":
            t["tags"] = t["tags"] + [n for n in names if n not in t["tags"]]
        elif op == "remove":
            t["tags"] = [n for n in t["tags"] if n not in names]
        else:
            t["tags"] = names if op == "set" else []
    elif field == "day" and op == "shift":
        try:
            days = int(value)
        except (TypeError, ValueError):
            raise ValidationError("Move the date by a whole number of days, like 1 or -2.")
        if not -3660 <= days <= 3660:
            raise ValidationError("That moves the dates too far.")
        t["day"] = (date.fromisoformat(t["day"]) + timedelta(days=days)).isoformat()
    else:
        t[field] = value


def bulk_update(conn, data):
    data = db.as_object(data)
    ids = data.get("ids")
    if not isinstance(ids, list) or not ids:
        raise ValidationError("Pick at least one entry to change.")
    try:
        ids = list(dict.fromkeys(int(i) for i in ids))
    except (TypeError, ValueError):
        raise ValidationError("Those entries could not be read.")
    changes = data.get("changes")
    if not isinstance(changes, dict) or not changes:
        raise ValidationError("Choose something to change.")
    for field, change in changes.items():
        if field not in _BULK_OPS or not isinstance(change, dict) or change.get("op") not in _BULK_OPS[field]:
            raise ValidationError("That change is not one Budgy knows how to make.")

    cleaned = []
    for txn_id in ids:
        row = get_transaction(conn, txn_id)
        if not row:
            raise ValidationError("Some of these entries no longer exist. Reload and try again.")
        if row["source"] in ("bond", "holding"):
            raise ValidationError(f"{row['note'] or 'A bond entry'} on {db.show_day(row['day'])}: "
                                  f"{BOND_MADE if row['source'] == 'bond' else HOLDING_MADE}")
        t = {"day": row["day"], "amount": row["amount_paise"] / 100, "kind": row["kind"],
             "account_id": row["account_id"], "to_account_id": row["to_account_id"],
             "category_id": row["category_id"], "note": row["note"], "status": row["status"],
             "person": row["person"], "tags": row["tags"], "links": row["links"]}
        try:
            for field, change in changes.items():
                _bulk_apply(t, field, change)
            cleaned.append((txn_id, _clean_transaction(conn, t, txn_id)))
        except ValidationError as err:
            if len(ids) == 1:
                raise
            what = row["category"] or row["person"] or "Moved"
            raise ValidationError(f"{what} on {db.show_day(row['day'])} (₹{row['amount_paise'] / 100:,.0f}): {err}") from None
    with conn:
        for txn_id, t in cleaned:
            _write(conn, txn_id, t)
        check_pools(conn)
    return {"updated": len(cleaned)}


def delete_transaction(conn, txn_id):
    row = conn.execute("SELECT * FROM transactions WHERE id = ?", (txn_id,)).fetchone()
    if row and row["source"] == "bond":
        from . import bonds   # bonds builds on this module
        if bonds.entry_deleted(conn, txn_id):   # a payout's entry: the whole payout is taken back
            return True
    with conn:
        if row and row["source"] == "holding":   # money put into or taken out of a holding
            from . import wealth   # wealth builds on this module
            wealth.take_back(conn, row)
        gone = remove_entry(conn, txn_id)
        check_pools(conn)
    return gone


def set_entry_account(conn, txn_id, data):
    """Which account money put into or taken out of Wealth went through, for an entry made by a
    holding's move (the emergency fund) or by paying a SIP: another of the owner's accounts, or
    none (`account_id` empty: the entry goes; the holding keeps its value, the SIP stays paid).
    One a merged bank statement settled stays: the bank had it there."""
    row = conn.execute("""SELECT t.*, a.person_id FROM transactions t JOIN accounts a ON a.id = t.account_id
                          WHERE t.id = ?""", (txn_id,)).fetchone()
    if not row:
        return None
    if row["source"] not in ("holding", "commitment"):
        raise ValidationError("Only money moved with a holding or paid for a SIP changes account here; edit the entry instead.")
    if conn.execute("SELECT 1 FROM statement_links WHERE transaction_id = ?", (txn_id,)).fetchone():
        raise ValidationError("A bank statement has this one on that account, so it stays there.")
    data = db.as_object(data)
    account_id = db.clean_ref(conn, "accounts", data.get("account_id"), "That account no longer exists.", required=False)
    if account_id and conn.execute("SELECT person_id FROM accounts WHERE id = ?", (account_id,)).fetchone()[0] != row["person_id"]:
        raise ValidationError("Pick one of the same person's accounts.")
    with conn:
        if account_id:
            conn.execute("UPDATE transactions SET account_id = ? WHERE id = ?", (account_id, txn_id))
        else:
            conn.execute("UPDATE commitment_payments SET transaction_id = NULL WHERE transaction_id = ?", (txn_id,))
            remove_entry(conn, txn_id)
    return {"id": txn_id, "account_id": account_id}


def remove_entry(conn, txn_id):
    """Delete an entry without committing, and without touching a holding it moved money to."""
    # An EMI payment's entry: un-paying it also takes back the lower loan value it wrote.
    conn.execute("""DELETE FROM snapshots WHERE id IN (SELECT snapshot_id FROM commitment_payments
                                                       WHERE transaction_id = ?)""", (txn_id,))
    cur = conn.execute("DELETE FROM transactions WHERE id = ?", (txn_id,))
    conn.execute("DELETE FROM tags WHERE id NOT IN (SELECT tag_id FROM transaction_tags)")
    return cur.rowcount > 0


_SELECT = """
SELECT t.id, t.day, t.amount_paise, t.kind, t.account_id, a.name AS account,
       t.to_account_id, a2.name AS to_account, t.category_id, c.name AS category,
       COALESCE(c.fixed, 0) AS fixed, t.note, t.source, t.status, t.person, a.person_id AS owner_id, t.links,
       (SELECT COUNT(*) FROM documents d WHERE d.transaction_id = t.id) AS receipts
FROM transactions t
JOIN accounts a ON a.id = t.account_id
LEFT JOIN accounts a2 ON a2.id = t.to_account_id
LEFT JOIN categories c ON c.id = t.category_id
"""


def _with_tags(conn, rows):
    out = [dict(r) for r in rows]
    if not out:
        return out
    ids = [r["id"] for r in out]
    marks = ",".join("?" * len(ids))
    found = {}
    for r in conn.execute(
        f"""SELECT tt.transaction_id, g.name FROM transaction_tags tt
            JOIN tags g ON g.id = tt.tag_id
            WHERE tt.transaction_id IN ({marks}) ORDER BY g.name""", ids):
        found.setdefault(r["transaction_id"], []).append(r["name"])
    for r in out:
        r["tags"] = found.get(r["id"], [])
        if "links" in r:
            r["links"] = r["links"].splitlines() if r["links"] else []
    return out


def get_transaction(conn, txn_id):
    rows = conn.execute(_SELECT + " WHERE t.id = ?", (txn_id,)).fetchall()
    found = _with_tags(conn, rows)
    return found[0] if found else None


# ---------- month summary ----------

def entries_between(conn, start, end, who=None):
    """Confirmed entries from start to end (both included), oldest first, with their tags.
    The Charts view groups and compares these in the browser."""
    start, end = db.clean_day(start), db.clean_day(end)
    if start > end:
        raise ValidationError("The start date is after the end date.")
    own, own_args = owner_filter(who, "t.account_id")
    rows = conn.execute(
        _SELECT + f" WHERE t.status = 'confirmed' AND t.day BETWEEN ? AND ?{own} ORDER BY t.day, t.id",
        (start, end, *own_args)).fetchall()
    return _with_tags(conn, rows)


def month_bounds(year, month):
    days = calendar.monthrange(year, month)[1]
    return f"{year:04d}-{month:02d}-01", f"{year:04d}-{month:02d}-{days:02d}", days


def days_elapsed(year, month, today):
    """How many days of this month have happened so far."""
    if (year, month) == (today.year, today.month):
        return today.day
    if (year, month) < (today.year, today.month):
        return calendar.monthrange(year, month)[1]
    return 0


def prev_month(year, month):
    return (year - 1, 12) if month == 1 else (year, month - 1)


def month_summary(conn, year, month, today=None, who=None):
    today = today or db.today()
    first, last, days_in_month = month_bounds(year, month)
    elapsed = days_elapsed(year, month, today)

    own, own_args = owner_filter(who)
    own_t, _ = owner_filter(who, "t.account_id")
    spent = "kind = 'expense' AND status = 'confirmed'" + own
    spent_t = "t.kind = 'expense' AND t.status = 'confirmed'" + own_t

    # Fixed costs (rent, EMIs, SIPs) are their own tier: totals include them, `fixed_paise` says how much.
    def total_between(start, end, fixed_only=False):
        only = " AND category_id IN (SELECT id FROM categories WHERE fixed = 1)" if fixed_only else ""
        return conn.execute(
            f"SELECT COALESCE(SUM(amount_paise), 0) FROM transactions WHERE {spent}{only} AND day BETWEEN ? AND ?",
            (*own_args, start, end)).fetchone()[0]

    total = total_between(first, last)
    fixed = total_between(first, last, True)
    income = conn.execute(
        f"""SELECT COALESCE(SUM(amount_paise), 0) FROM transactions
            WHERE kind = 'income' AND status = 'confirmed'{own} AND day BETWEEN ? AND ?""",
        (*own_args, first, last)).fetchone()[0]

    per_day = {r["day"]: r["paise"] for r in conn.execute(
        f"""SELECT day, SUM(amount_paise) AS paise FROM transactions
            WHERE {spent} AND day BETWEEN ? AND ? GROUP BY day""", (*own_args, first, last))}
    by_day = []
    for d in range(1, days_in_month + 1):
        iso = f"{year:04d}-{month:02d}-{d:02d}"
        by_day.append({"day": iso, "paise": per_day.get(iso, 0), "logged": iso in per_day})

    days_logged = sum(1 for i, d in enumerate(by_day) if d["logged"] and i < elapsed)

    # By name, so for everyone each person's "Lunch" adds up as one.
    by_category = [dict(r) for r in conn.execute(
        f"""SELECT MIN(c.id) AS id, MIN(c.name) AS name, c.fixed, SUM(t.amount_paise) AS paise, COUNT(*) AS count
            FROM transactions t JOIN categories c ON c.id = t.category_id
            WHERE {spent_t} AND t.day BETWEEN ? AND ?
            GROUP BY c.name COLLATE NOCASE, c.fixed ORDER BY paise DESC""", (*own_args, first, last))]

    # Compare like with like: the previous month up to the same day of the month.
    py, pm = prev_month(year, month)
    prev_days = calendar.monthrange(py, pm)[1]
    compare_day = min(elapsed, prev_days) if elapsed else 0
    prev_total = prev_fixed = 0
    if compare_day:
        prev_total = total_between(f"{py:04d}-{pm:02d}-01", f"{py:04d}-{pm:02d}-{compare_day:02d}")
        prev_fixed = total_between(f"{py:04d}-{pm:02d}-01", f"{py:04d}-{pm:02d}-{compare_day:02d}", True)

    rows = conn.execute(
        _SELECT + f" WHERE t.day BETWEEN ? AND ?{own_t} ORDER BY t.day DESC, t.id DESC",
        (first, last, *own_args)).fetchall()

    return {
        "month": f"{year:04d}-{month:02d}",
        "days_in_month": days_in_month,
        "days_elapsed": elapsed,
        "days_logged": days_logged,
        "total_paise": total,
        "fixed_paise": fixed,
        "income_paise": income,
        "prev_month": f"{py:04d}-{pm:02d}",
        "prev_total_paise": prev_total,
        "prev_fixed_paise": prev_fixed,
        "prev_through_day": compare_day,
        "by_day": by_day,
        "by_category": by_category,
        "transactions": _with_tags(conn, rows),
    }
