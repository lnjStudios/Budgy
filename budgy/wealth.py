"""Net worth across everything you own and owe.

Three levels, so any kind of account fits without special cases:

    place    where the money sits       Zerodha Kite, Coin, smallcase, Wint Wealth, a bank, EPFO
    holding  one thing held there       "Stocks", "Nifty 50 index fund", "Savings account", "Car loan"
    snapshot what it was worth on a day value, and optionally how much you put in

Values are entered by hand (or, later, by importers) as snapshots; net worth on any
day uses each holding's most recent snapshot on or before that day.

Spend's accounts and open lent / borrowed entries are counted too, worked out from the
entries rather than typed: an account's balance as cash (a card account below zero as owed
under `card`), money lent as cash coming back, money borrowed as owed under `personal`.
"""

import calendar
import json
import math
import sqlite3
from datetime import date

from . import bonds, db, ledger
from .db import ValidationError

# Holding types Budgy itself files things under: they can be renamed, never deleted.
KEPT = {
    "cash": "Spend's account balances are counted under it",
    "card": "Credit card accounts in Spend are counted under it",
    "personal": "Money borrowed from people in Spend is counted under it",
    "emergency": "The emergency fund on Wealth is counted from it",
    "stocks": "Kite sync files your stocks under it",
    "mf": "Kite sync files your funds under it",
}
COLORS = 8              # chart colours --s1..--s8, one per asset type
PLACE_KINDS = ("broker", "bank", "platform", "government", "other")
STALE_AFTER_DAYS = 45   # default; Preferences can change it


def _stale_after(conn):
    row = conn.execute("SELECT value FROM meta WHERE key = 'pref.stale_days'").fetchone()
    return int(row[0]) if row else STALE_AFTER_DAYS


def classes(conn):
    """The holding types, assets first. Each asset type has its own chart colour (`color`,
    1..8, kept unless you pick another); owed types have none. `default` is the name a built-in
    type goes back to, `kept` why it cannot be deleted."""
    defaults = _defaults()
    return [{"key": r["key"], "label": r["name"], "default": defaults.get(r["key"]), "liability": bool(r["liability"]),
             "color": r["color"], "kept": KEPT.get(r["key"])}
            for r in conn.execute("SELECT * FROM holding_types ORDER BY liability, sort, rowid")]


def _defaults():
    return {**db.OLD_HOLDING_TYPES, **{k: name for k, name, _owed in db.SEED_HOLDING_TYPES}}


def _owed_types(conn):
    return {r[0] for r in conn.execute("SELECT key FROM holding_types WHERE liability = 1")}


def _type_name(conn, raw, key=None):
    name = db.clean_name(raw, "holding type", 30)
    if conn.execute("SELECT 1 FROM holding_types WHERE name = ? AND key IS NOT ?", (name, key)).fetchone():
        raise ValidationError(f'Another holding type is already called "{name}".')
    return name


def add_class(conn, data):
    """A new holding type. An asset type takes a chart colour no other type has."""
    data = db.as_object(data)
    name = _type_name(conn, data.get("name"))
    owed = data.get("liability") in (1, "1", True, "true")
    color = None
    if not owed:
        used = {r[0] for r in conn.execute("SELECT color FROM holding_types WHERE color IS NOT NULL")}
        free = [c for c in range(1, COLORS + 1) if c not in used]
        if not free:
            raise ValidationError(f"There can be {COLORS} kinds of asset at most, one for each chart colour. "
                                  "Delete or merge one first.")
        color = free[0]
    n = conn.execute("SELECT COUNT(*) FROM holding_types").fetchone()[0]
    while conn.execute("SELECT 1 FROM holding_types WHERE key = ?", (key := f"type{n}",)).fetchone():
        n += 1
    with conn:
        conn.execute("INSERT INTO holding_types (key, name, liability, color, sort) VALUES (?, ?, ?, ?, ?)",
                     (key, name, int(owed), color,
                      conn.execute("SELECT COALESCE(MAX(sort), 0) + 1 FROM holding_types").fetchone()[0]))
    return next(c for c in classes(conn) if c["key"] == key)


def update_class(conn, key, data):
    """Give a holding type your own name (an empty name takes a built-in one back to its own)
    and, for an asset type, a chart colour (`color`, 1..8). A colour another type has is swapped
    with it, so every asset type still has its own."""
    row = conn.execute("SELECT liability, color FROM holding_types WHERE key = ?", (key,)).fetchone()
    if not row:
        return None
    data = db.as_object(data)
    raw = str(data.get("name") or "").strip()
    name = _type_name(conn, raw or _defaults().get(key), key)
    color = row["color"]
    if data.get("color") not in (None, "") and not row["liability"]:
        color = db.clean_color(data["color"], required=True)
    with conn:
        if color != row["color"]:   # colours are unique: free this one's, hand it to the other, then take the new
            conn.execute("UPDATE holding_types SET color = NULL WHERE key = ?", (key,))
            conn.execute("UPDATE holding_types SET color = ? WHERE color = ?", (row["color"], color))
        conn.execute("UPDATE holding_types SET name = ?, color = ? WHERE key = ?", (name, color, key))
    return next(c for c in classes(conn) if c["key"] == key)


def delete_class(conn, key, data):
    """Delete a holding type for good. Its holdings either move to another type on the same
    side (`holdings` = "move", `into`) or are deleted with their history ("delete")."""
    row = conn.execute("SELECT name, liability FROM holding_types WHERE key = ?", (key,)).fetchone()
    if not row:
        return None
    if key in KEPT:
        raise ValidationError(f"{row['name']} cannot be deleted: {KEPT[key].lower()}. You can rename it.")
    data = db.as_object(data)
    held = conn.execute("SELECT COUNT(*) FROM holdings WHERE asset_class = ?", (key,)).fetchone()[0]
    how = db.clean_choice(data.get("holdings") or "delete", ("move", "delete"),
                          "Choose whether its holdings move or go with it.") if held else "delete"
    into = None
    if how == "move":
        into = str(data.get("into") or "")
        target = conn.execute("SELECT liability FROM holding_types WHERE key = ?", (into,)).fetchone()
        if not target or into == key:
            raise ValidationError("Choose the holding type its holdings move to.")
        if target["liability"] != row["liability"]:
            raise ValidationError("Something owed can only move to another owed type, and an asset to another asset type.")
    with conn:
        if how == "move":
            conn.execute("UPDATE holdings SET asset_class = ? WHERE asset_class = ?", (into, key))
        else:
            conn.execute("DELETE FROM holdings WHERE asset_class = ?", (key,))   # snapshots and items go with them
        conn.execute("DELETE FROM holding_types WHERE key = ?", (key,))
    return {"deleted": True, "moved_to": into, "holdings": held}


def lists(conn, who=None):
    """Places and holding types with how many holdings each has, for Prefs > Categories. With a
    person (`who`), only their places and their counts (types are the household's)."""
    own, args = (" WHERE person_id = ?", [who]) if who is not None else ("", [])
    count = lambda column: dict(conn.execute(f"SELECT {column}, COUNT(*) FROM holdings{own} GROUP BY {column}", args).fetchall())
    by_place, by_class = count("place_id"), count("asset_class")
    return {"places": [{**p, "holdings": by_place.get(p["id"], 0)} for p in places(conn, who)],
            "classes": [{**c, "holdings": by_class.get(c["key"], 0)} for c in classes(conn)]}


def places(conn, who=None):
    """Each person's own places (all of them without `who`), with the owner's name."""
    where, args = ("WHERE pl.person_id = ?", [who]) if who is not None else ("", [])
    return [dict(r) for r in conn.execute(
        f"""SELECT pl.id, pl.name, pl.kind, pl.person_id, pe.name AS person FROM places pl
            JOIN people pe ON pe.id = pl.person_id {where} ORDER BY pl.person_id, pl.id""", args)]


# ---------- writing ----------

def add_place(conn, data):
    """A place of one person's own (`person_id`)."""
    data = db.as_object(data)
    name = db.clean_name(data.get("name"), "place")
    kind = db.clean_choice(data.get("kind", "other"), PLACE_KINDS, "Unknown kind of place.")
    person = db.clean_ref(conn, "people", data.get("person_id"), "Choose whose place this is.")
    try:
        with conn:
            cur = conn.execute("INSERT INTO places (person_id, name, kind) VALUES (?, ?, ?)", (person, name, kind))
    except sqlite3.IntegrityError:
        raise ValidationError(f'"{name}" is already in their list.')
    return {"id": cur.lastrowid, "name": name, "kind": kind, "person_id": person}


def update_place(conn, place_id, data):
    if not conn.execute("SELECT 1 FROM places WHERE id = ?", (place_id,)).fetchone():
        return None
    data = db.as_object(data)
    name = db.clean_name(data.get("name"), "place")
    kind = db.clean_choice(data.get("kind", "other"), PLACE_KINDS, "Unknown kind of place.")
    try:
        with conn:
            conn.execute("UPDATE places SET name = ?, kind = ? WHERE id = ?", (name, kind, place_id))
    except sqlite3.IntegrityError:
        raise ValidationError(f'"{name}" is already in their list.')
    return {"id": place_id, "name": name, "kind": kind}


def delete_place(conn, place_id):
    """Only an empty place can go; holdings carry history that should not vanish with it."""
    if conn.execute("SELECT 1 FROM holdings WHERE place_id = ?", (place_id,)).fetchone():
        raise ValidationError("Move or delete the holdings here first.")
    with conn:
        return conn.execute("DELETE FROM places WHERE id = ?", (place_id,)).rowcount > 0


def _clean_holding(conn, data, holding_id=None):
    data = db.as_object(data)
    note = str(data.get("note") or "").strip()
    if len(note) > 200:
        raise ValidationError("Keep the note under 200 characters.")
    h = {
        "place_id": db.clean_ref(conn, "places", data.get("place_id"), "Choose where this is held."),
        "person_id": db.clean_ref(conn, "people", data.get("person_id"), "Choose whose this is."),
        "name": db.clean_name(data.get("name"), "holding", 60),
        "asset_class": db.clean_choice(data.get("asset_class"), {c["key"] for c in classes(conn)},
                                       "Choose what kind of holding this is."),
        "note": note,
        "rate": None,
        "commitment_id": None,
    }
    # Always at one of the owner's places: someone else's becomes theirs of the same name.
    h["place_id"] = db.place_for(conn, h["place_id"], h["person_id"])
    # Something owed may carry its interest rate and the EMI paying it off.
    if h["asset_class"] in _owed_types(conn):
        rate = data.get("rate")
        if rate not in (None, ""):
            try:
                h["rate"] = float(rate)
            except (TypeError, ValueError):
                raise ValidationError("Enter the interest rate as a number, like 9.5.")
            if not 0 <= h["rate"] <= 60:
                raise ValidationError("Keep the interest rate between 0 and 60% a year.")
        if data.get("commitment_id") not in (None, ""):
            h["commitment_id"] = db.clean_ref(conn, "commitments", data.get("commitment_id"), "That EMI no longer exists.")
            other = conn.execute("SELECT name FROM holdings WHERE commitment_id = ? AND id IS NOT ?",
                                 (h["commitment_id"], holding_id)).fetchone()
            if other:
                raise ValidationError(f"That EMI already pays off {other['name']}.")
    return h


def _clean_snapshot(data):
    invested = data.get("invested")
    return {
        "day": db.clean_day(data.get("day")),
        "value_paise": db.to_paise(data.get("value"), "current value", allow_zero=True),
        "invested_paise": None if invested in (None, "")
        else db.to_paise(invested, "amount put in", allow_zero=True),
    }


def _put_snapshot(conn, holding_id, s):
    conn.execute(
        """INSERT INTO snapshots (holding_id, day, value_paise, invested_paise)
           VALUES (?, ?, ?, ?)
           ON CONFLICT (holding_id, day)
           DO UPDATE SET value_paise = excluded.value_paise, invested_paise = excluded.invested_paise""",
        (holding_id, s["day"], s["value_paise"], s["invested_paise"]))


def add_holding(conn, data):
    """Create a holding together with its first value."""
    h = _clean_holding(conn, data)
    s = _clean_snapshot(data)
    with conn:
        cur = conn.execute(
            """INSERT INTO holdings (place_id, person_id, name, asset_class, note, rate, commitment_id)
               VALUES (:place_id, :person_id, :name, :asset_class, :note, :rate, :commitment_id)""", h)
        _put_snapshot(conn, cur.lastrowid, s)
    return {**h, "id": cur.lastrowid}


def update_holding(conn, holding_id, data):
    if not conn.execute("SELECT 1 FROM holdings WHERE id = ?", (holding_id,)).fetchone():
        return None
    h = _clean_holding(conn, data, holding_id)
    with conn:
        conn.execute(
            """UPDATE holdings SET place_id = :place_id, person_id = :person_id, name = :name,
               asset_class = :asset_class, note = :note, rate = :rate, commitment_id = :commitment_id WHERE id = :id""",
            {**h, "id": holding_id})
    return {**h, "id": holding_id}


def delete_holding(conn, holding_id):
    with conn:
        return conn.execute("DELETE FROM holdings WHERE id = ?", (holding_id,)).rowcount > 0


def add_snapshot(conn, data):
    """Record what a holding is worth on a day; a second value for the same day replaces the first."""
    data = db.as_object(data)
    holding_id = db.clean_ref(conn, "holdings", data.get("holding_id"), "That holding no longer exists.")
    s = _clean_snapshot(data)
    with conn:
        _put_snapshot(conn, holding_id, s)
    return {"holding_id": holding_id, **s}


def move(conn, data):
    """Money put into or taken out of a holding (the emergency fund card): a new value on the
    day, and, when it came from or went to a Spend account, a `to_wealth` / `from_wealth` entry
    there (source 'holding', `source_ref` 'holding:<holding id>:<entry id>'), so the account's balance follows.
    Deleting that entry takes the move back (`take_back`)."""
    data = db.as_object(data)
    holding_id = db.clean_ref(conn, "holdings", data.get("holding_id"), "That holding no longer exists.")
    h = conn.execute("SELECT name, asset_class FROM holdings WHERE id = ?", (holding_id,)).fetchone()
    if h["asset_class"] in _owed_types(conn):
        raise ValidationError("Money is put into or taken out of something you own, not a loan.")
    if conn.execute("SELECT 1 FROM bonds WHERE holding_id = ?", (holding_id,)).fetchone():
        raise ValidationError("A bonds holding follows its bonds; add or change a bond instead.")
    way = db.clean_choice(data.get("way"), ("in", "out"), "Choose put in or taken out.")
    paise = db.to_paise(data.get("amount"))
    day = db.clean_day(data.get("day"))
    last = conn.execute("SELECT day, value_paise, invested_paise FROM snapshots WHERE holding_id = ?"
                        " ORDER BY day DESC LIMIT 1", (holding_id,)).fetchone()
    if last and day < last["day"]:
        raise ValidationError(f"Its last value is from {db.show_day(last['day'])}; pick that day or later.")
    value = (last["value_paise"] if last else 0) + (paise if way == "in" else -paise)
    if value < 0:
        raise ValidationError(f"Only ₹{(last['value_paise'] if last else 0) / 100:,.2f} is in {h['name']}.")
    invested = last and last["invested_paise"]
    if invested is not None:
        invested = max(0, invested + (paise if way == "in" else -paise))
    account_id = None
    if data.get("account_id") not in (None, ""):
        account_id = db.clean_ref(conn, "accounts", data.get("account_id"), "That account no longer exists.")
    with conn:
        _put_snapshot(conn, holding_id, {"day": day, "value_paise": value, "invested_paise": invested})
        entry = account_id and ledger.insert_transaction(conn, ledger._clean_transaction(conn, {
            "kind": "to_wealth" if way == "in" else "from_wealth", "amount": paise / 100, "day": day,
            "account_id": account_id, "note": h["name"], "source": "holding", "source_ref": f"holding:{holding_id}:new"}))
        if entry:
            conn.execute("UPDATE transactions SET source_ref = ? WHERE id = ?", (f"holding:{holding_id}:{entry}", entry))
    return {"holding_id": holding_id, "value_paise": value, "transaction_id": entry or None}


def take_back(conn, txn):
    """Deleting a move's entry: the holding's values from that day on lose (or get back) the
    amount, as if it never happened. Runs inside the caller's transaction."""
    holding_id = int(str(txn["source_ref"] or "").split(":")[1])
    shift = -txn["amount_paise"] if txn["kind"] == "to_wealth" else txn["amount_paise"]
    rows = conn.execute("SELECT id, value_paise, invested_paise FROM snapshots WHERE holding_id = ? AND day >= ?",
                        (holding_id, txn["day"])).fetchall()
    if any(r["value_paise"] + shift < 0 for r in rows):
        name = conn.execute("SELECT name FROM holdings WHERE id = ?", (holding_id,)).fetchone()["name"]
        raise ValidationError(f"{name} has less in it now than this put in; fix its value in Wealth first.")
    for r in rows:
        conn.execute("UPDATE snapshots SET value_paise = ?, invested_paise = ? WHERE id = ?",
                     (r["value_paise"] + shift,
                      None if r["invested_paise"] is None else max(0, r["invested_paise"] + shift), r["id"]))


def take_bank(conn, txn, paise, day, account_id, check=False):
    """Put a bank row's amount, day and account on a move and its entry: the holding's values
    follow, as if it had been moved that way. With `check` nothing is written. Runs inside the
    caller's transaction."""
    holding_id = int(conn.execute("SELECT source_ref FROM transactions WHERE id = ?", (txn["id"],)).fetchone()[0].split(":")[1])
    way = 1 if txn["kind"] == "to_wealth" else -1
    rows = [dict(r) for r in conn.execute("SELECT day, value_paise, invested_paise FROM snapshots WHERE holding_id = ? ORDER BY day", (holding_id,))]
    if all(r["day"] != day for r in rows):
        last = next((r for r in reversed(rows) if r["day"] < day), {"value_paise": 0, "invested_paise": None})
        rows.append({**last, "day": day})
    for r in rows:
        shift = way * ((paise if r["day"] >= day else 0) - (txn["amount_paise"] if r["day"] >= txn["day"] else 0))
        r["value_paise"] += shift
        if r["invested_paise"] is not None:
            r["invested_paise"] = max(0, r["invested_paise"] + shift)
    if any(r["value_paise"] < 0 for r in rows):
        raise ValidationError(f"{txn['note']} would go below nothing in Wealth with the bank's figure; fix its value there first.")
    if check:
        return
    for r in rows:
        _put_snapshot(conn, holding_id, r)
    conn.execute("UPDATE transactions SET amount_paise = ?, day = ?, account_id = ? WHERE id = ?", (paise, day, account_id, txn["id"]))


# The note of a hand-typed holding a broker sync took in: worth nothing from that day, its
# typed values kept as history, and left off Wealth's lists.
MERGED = "Now part of a broker sync"


def _typed_at(conn, person_id, asset_class, places_like):
    """Hand-typed holdings of this person and type at places whose name matches `places_like`."""
    rows = conn.execute(
        """SELECT h.id, h.name, p.name AS place FROM holdings h JOIN places p ON p.id = h.place_id
           WHERE h.person_id = ? AND h.asset_class = ? AND h.note NOT LIKE 'Synced from %' AND h.note != ?
             AND h.id NOT IN (SELECT holding_id FROM bonds) ORDER BY h.id""",
        (person_id, asset_class, MERGED)).fetchall()
    return [r for r in rows if places_like.search(r["place"])]


def save_synced(conn, place_name, name, asset_class, person_id, items, day, mark, invested=True, absorb=None, take_in=()):
    """For a sync (Kite, Groww, a CAS): record the day's total and replace the list of what it is made of.
    Returns the names of the hand-typed holdings it took in, and keeps a report of what changed.

    The holding is found by person, type and `mark` (its note), wherever it sits. A broker sync
    passes `absorb`, the pattern of its places' names: the hand-typed holdings of this type there
    are what the broker now reports. The only one becomes the synced holding (keeps its name and
    history); several (one per fund, typed by hand) are taken in: a value of nothing on the day,
    note MERGED. A CAS names the holdings it takes in (`take_in`, ids): it lists everything, so
    every other hand-typed one of that type is in it. One with a value newer than the sync is
    left alone. With no holding to write into, a new one is made at `place_name`. `invested`
    False: what was put in is not known, so the value carries none (no gain is shown)."""
    row = conn.execute("SELECT id FROM holdings WHERE person_id = ? AND asset_class = ? AND note = ? ORDER BY id LIMIT 1",
                       (person_id, asset_class, mark)).fetchone()
    typed = _typed_at(conn, person_id, asset_class, absorb) if absorb else []
    typed += [dict(r) for r in conn.execute(
        f"SELECT id, name FROM holdings WHERE id IN ({','.join('?' * len(take_in))})", tuple(take_in))] if take_in else []
    if not items and not row:
        return []                   # nothing held, and no earlier holding to bring down to zero
    if not row and len(typed) == 1 and not take_in:
        row = typed.pop()
        with conn:
            conn.execute("UPDATE holdings SET note = ? WHERE id = ?", (mark, row["id"]))
    typed = [t for t in typed if not row or t["id"] != row["id"]]
    newer = [t for t in typed if (_last_day(conn, t["id"]) or "") > day]
    typed = [t for t in typed if t not in newer]
    old_items = [dict(r) for r in conn.execute("SELECT * FROM holding_items WHERE holding_id = ?", (row["id"],))] if row else []
    old_value = _last_value(conn, row["id"]) if row else None
    snapshot = {"day": day, "value": sum(i["value_paise"] for i in items) / 100,
                "invested": sum(i["invested_paise"] for i in items) / 100 if invested else ""}
    if row:
        holding_id = row["id"]
        add_snapshot(conn, {"holding_id": holding_id, **snapshot})
    else:
        place = (next((p for p in places(conn, person_id) if p["name"].lower() == place_name.lower()), None)
                 or add_place(conn, {"name": place_name, "kind": "broker", "person_id": person_id}))
        holding_id = add_holding(conn, {"place_id": place["id"], "person_id": person_id, "name": name,
                                        "asset_class": asset_class, "note": mark, **snapshot})["id"]
    with conn:
        conn.execute("DELETE FROM holding_items WHERE holding_id = ?", (holding_id,))
        conn.executemany(
            """INSERT INTO holding_items (holding_id, name, code, detail, quantity, value_paise, invested_paise)
               VALUES (:holding_id, :name, :code, :detail, :quantity, :value_paise, :invested_paise)""",
            [{**i, "holding_id": holding_id} for i in items])
        for t in typed:
            _put_snapshot(conn, t["id"], {"day": day, "value_paise": 0, "invested_paise": None})
            conn.execute("UPDATE holdings SET note = ? WHERE id = ?", (MERGED, t["id"]))
    rows = item_rows(old_items, items)
    value = sum(i["value_paise"] for i in items)
    # A sync that changed nothing (same lines, same value, nothing taken in) keeps the last report.
    if typed or newer or old_value != value or any(r["status"] != "same" for r in rows):
        store_report(conn, holding_id, {
            "source": mark.replace("Synced from ", ""), "as_of": day, "before_paise": old_value, "after_paise": value,
            "rows": rows,
            "changes": [f"{t['name']} is now part of this sync (its typed values stay as history)" for t in typed],
            "warnings": [f"{t['name']} has a value newer than this sync, so it was left as it is; it may count twice"
                         for t in newer]})
    return [t["name"] for t in typed]


def _last_day(conn, holding_id):
    return conn.execute("SELECT MAX(day) FROM snapshots WHERE holding_id = ?", (holding_id,)).fetchone()[0]


def _last_value(conn, holding_id):
    row = conn.execute("SELECT value_paise FROM snapshots WHERE holding_id = ? ORDER BY day DESC LIMIT 1",
                       (holding_id,)).fetchone()
    return row and row[0]


def item_rows(before, after):
    """Each stock or fund before and after a sync, matched by code (and folio), biggest now first."""
    def key(i):
        folio = i["detail"].split(" · ")[0] if i["detail"].startswith("Folio ") else ""
        return (i["code"] or i["name"], folio)
    old, new = {key(i): i for i in before}, {key(i): i for i in after}
    rows = []
    for k in new.keys() | old.keys():
        a, b = new.get(k), old.get(k)
        x = a or b
        status = ("new" if not b else "gone" if not a
                  else "same" if (a["quantity"], a["value_paise"]) == (b["quantity"], b["value_paise"])
                  else "changed" if a["quantity"] != b["quantity"] else "price")
        rows.append({"name": x["name"], "detail": x["detail"], "status": status,
                     "before_qty": b and b["quantity"], "after_qty": a and a["quantity"],
                     "before_paise": b and b["value_paise"], "after_paise": a and a["value_paise"]})
    return sorted(rows, key=lambda r: -(r["after_paise"] or r["before_paise"] or 0))


def store_report(conn, holding_id, report):
    """Keep a sync's report as the holding's last (one per holding)."""
    from datetime import datetime
    with conn:
        conn.execute("INSERT OR REPLACE INTO sync_reports (holding_id, at, report) VALUES (?, ?, ?)",
                     (holding_id, datetime.now().isoformat(timespec="microseconds"), json.dumps(report)))


def reports(conn):
    """Every holding's last sync report, {holding_id: {at, ...report}}."""
    return {r["holding_id"]: {"at": r["at"], "holding": r["name"], "asset_class": r["asset_class"], **json.loads(r["report"])}
            for r in conn.execute("""SELECT s.holding_id, s.at, s.report, h.name, h.asset_class
                                     FROM sync_reports s JOIN holdings h ON h.id = s.holding_id""")}


def pay_down(conn, commitment_id, day, paise):
    """Paying an EMI lowers the loan it pays off: a new value on the day it was paid, less the
    month's interest when the rate is known. Nothing is written when the loan already has a
    value on or after that day (one typed by hand wins). Returns the new snapshot's id, for
    un-paying. Runs inside the caller's transaction."""
    h = conn.execute("SELECT id, rate FROM holdings WHERE commitment_id = ?", (commitment_id,)).fetchone()
    if not h:
        return None
    last = conn.execute("SELECT day, value_paise FROM snapshots WHERE holding_id = ? ORDER BY day DESC LIMIT 1",
                        (h["id"],)).fetchone()
    if not last or last["day"] >= day:
        return None
    interest = round(last["value_paise"] * (h["rate"] or 0) / 1200)
    owed = max(0, last["value_paise"] - max(0, paise - interest))
    return conn.execute("INSERT INTO snapshots (holding_id, day, value_paise) VALUES (?, ?, ?)",
                        (h["id"], day, owed)).lastrowid


def _months_to_clear(owed, emi, rate):
    """Whole months of EMIs left to pay off `owed`; None when the EMI does not cover the interest."""
    if owed <= 0:
        return 0
    r = (rate or 0) / 1200
    if not r:
        return math.ceil(owed / emi)
    if emi <= owed * r:
        return None
    return math.ceil(-math.log(1 - r * owed / emi) / math.log(1 + r))


def _add_months(today, n):
    y, m = divmod(today.year * 12 + today.month - 1 + n, 12)
    return f"{y:04d}-{m + 1:02d}"


# ---------- reading ----------

def loans(conn, today=None):
    """{commitment id: the loan it pays off} for EMIs linked to an owed holding: name, what is
    owed now and when this EMI clears it. Plan and Home show it beside the fixed cost."""
    today = today or db.today()
    owed_types = {c["key"] for c in classes(conn) if c["liability"]}
    out = {}
    for h in _values_on(conn, today.isoformat()):
        if h["commitment_id"] is None or h["asset_class"] not in owed_types:
            continue
        emi = conn.execute("SELECT amount_paise FROM commitments WHERE id = ?", (h["commitment_id"],)).fetchone()
        months = _months_to_clear(h["value_paise"], emi["amount_paise"], h["rate"])
        out[h["commitment_id"]] = {"holding_id": h["id"], "name": h["name"], "owed_paise": h["value_paise"],
                                   "months_left": months, "clear_by": None if months is None else _add_months(today, months)}
    return out


def _values_on(conn, day, who=None):
    """Each holding's latest snapshot on or before `day`."""
    own, args = (" AND h.person_id = ?", [who]) if who is not None else ("", [])
    return conn.execute(
        f"""SELECT h.id, h.name, h.asset_class, h.note, h.place_id, h.person_id, h.rate, h.commitment_id,
                   p.name AS person, s.day AS as_of, s.value_paise, s.invested_paise
            FROM holdings h
            JOIN people p ON p.id = h.person_id
            JOIN snapshots s ON s.holding_id = h.id
            WHERE s.day = (SELECT MAX(day) FROM snapshots
                           WHERE holding_id = h.id AND day <= ?){own}
            ORDER BY s.value_paise DESC""", (day, *args)).fetchall()


def _from_spend(conn, day, who, owed_types, unstarted=True):
    """Spend's accounts and open debts on `day`, shaped like holdings (`source` says which).
    A card account below zero is owed under `card` (an overdrawn other one too); money lent
    is counted as cash coming back, money borrowed as owed to `personal`. An account with no
    entry that old holds its starting balance; with `unstarted` False it is left out."""
    out = []
    for a in ledger.balances(conn, day, who):
        if a["balance_paise"] and (unstarted or a["started"]):
            owed = a["balance_paise"] < 0
            out.append({"source": "account", "account_id": a["id"], "name": a["name"], "kind": a["kind"],
                        "asset_class": ("card" if "card" in owed_types else next(iter(owed_types))) if owed else "cash",
                        "person_id": a["person_id"], "person": a["person"] or "", "value_paise": abs(a["balance_paise"])})
    for d in ledger.debts_on(conn, day, who):
        lent = d["kind"] == "lent"
        out.append({"source": "debt", "name": f"{'Lent to' if lent else 'Borrowed from'} {d['person']}", "debtor": d["person"],
                    "asset_class": "cash" if lent else "personal", "person_id": d["person_id"], "person": d["owner"] or "",
                    "value_paise": d["left_paise"]})
    return out


def _totals(rows, owed_types):
    owed = sum(r["value_paise"] for r in rows if r["asset_class"] in owed_types)
    return sum(r["value_paise"] for r in rows) - owed, owed


def _parts(held, spend, owed_types):
    """A timeline point split by place (`p:<id>`, Spend's side `p:spend`) and by type (`t:<key>`),
    owed as negative, for Wealth's chart of one place or type. Zeros are left out."""
    out = {}
    for h, place in [*((h, h["place_id"]) for h in held), *((h, "spend") for h in spend)]:
        v = -h["value_paise"] if h["asset_class"] in owed_types else h["value_paise"]
        for key in (f"p:{place}", f"t:{h['asset_class']}"):
            out[key] = out.get(key, 0) + v
    return {k: v for k, v in out.items() if v}


def _month_ends(today, count):
    """The last day of each of the `count` months before this one, oldest first."""
    out = []
    y, m = today.year, today.month
    for _ in range(count):
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
        out.append(date(y, m, calendar.monthrange(y, m)[1]))
    return out[::-1]


def summary(conn, who=None, today=None):
    today = today or db.today()
    owed_types = _owed_types(conn)
    spend = _from_spend(conn, today.isoformat(), who, owed_types)
    rows = [dict(r) for r in _values_on(conn, today.isoformat(), who)]
    assets, owed = _totals(rows + spend, owed_types)

    stale_after = _stale_after(conn)
    types = classes(conn)
    labels = {c["key"]: c["label"] for c in types}
    holdings = []
    for r in rows:
        h = dict(r)
        owed_kind = h["asset_class"] in owed_types
        h["liability"] = owed_kind
        h["class_label"] = labels[h["asset_class"]]
        h["gain_paise"] = None
        if h["invested_paise"] is not None and not owed_kind:
            h["gain_paise"] = h["value_paise"] - h["invested_paise"]
        h["age_days"] = (today - date.fromisoformat(h["as_of"])).days
        h["stale"] = h["age_days"] > stale_after
        h["source"] = "holding"
        holdings.append(h)
    for h in spend:   # worked out from entries: always up to date, nothing put in
        h.update(id=None, place_id=None, liability=h["asset_class"] in owed_types, class_label=labels[h["asset_class"]],
                 gain_paise=None, invested_paise=None, as_of=today.isoformat(), age_days=0, stale=False, note="",
                 emi=None, interest_paise=None, items=[], last_sync=None)

    # A loan paid off by an EMI: what it costs a month and when it is cleared.
    emis = {c["id"]: c for c in conn.execute("SELECT id, name, amount_paise, day_of_month FROM commitments")}
    for h in holdings:
        emi = emis.get(h.get("commitment_id"))
        h["emi"] = dict(emi) if emi and h["liability"] else None
        h["interest_paise"] = round(h["value_paise"] * h["rate"] / 1200) if h.get("rate") and h["liability"] else None
        if h["emi"]:
            months = _months_to_clear(h["value_paise"], emi["amount_paise"], h.get("rate"))
            h["emi"].update(months_left=months, clear_by=None if months is None else _add_months(today, months))

    # What synced holdings are made of (each stock or fund), biggest first.
    items = {}
    for i in conn.execute("""SELECT holding_id, name, code, detail, quantity, value_paise, invested_paise
                             FROM holding_items ORDER BY value_paise DESC, name"""):
        items.setdefault(i["holding_id"], []).append(dict(i))
    # A bonds holding's value comes from its bonds, so it is never out of date; its bonds
    # (not matured) and the next payout across them come along. All matured: it drops off.
    held_bonds = bonds.by_holding(conn, today)
    last = reports(conn)
    for h in holdings:
        h["items"] = items.get(h["id"], []) if h["id"] else []
        h["last_sync"] = last.get(h["id"])
        b = held_bonds.get(h["id"])
        h.update(bonds=b["bonds"] if b else [], ended_bonds=b["ended"] if b else [], next_payout=b and b["next"],
                 payouts_due=b["due"] if b else 0, bond_totals=b and b["totals"])
        if b:
            h.update(stale=False, age_days=0, as_of=today.isoformat())
    # All its bonds ended and nothing more to come: a bonds holding drops off (history stays).
    holdings = [h for h in holdings if h["value_paise"] or (h["id"] in held_bonds and held_bonds[h["id"]]["next"])
                or (h["id"] not in held_bonds and h["note"] != MERGED)]
    for h in spend:
        h.update(bonds=[], ended_bonds=[], next_payout=None, payouts_due=0, bond_totals=None)
    holdings += spend

    by_class = []
    for c in types:
        paise = sum(h["value_paise"] for h in holdings if h["asset_class"] == c["key"])
        if paise:
            by_class.append({"key": c["key"], "label": c["label"], "liability": c["liability"], "color": c["color"], "paise": paise})

    place_list = []
    for p in places(conn):
        held = [h for h in holdings if h["place_id"] == p["id"]]
        if who is not None and not held:
            continue
        net = sum(-h["value_paise"] if h["liability"] else h["value_paise"] for h in held)
        place_list.append({**p, "net_paise": net, "holdings": held})
    if spend:   # Spend's accounts and debts sit together, as a place of their own
        place_list.append({"id": None, "name": "Spend", "kind": "bank", "holdings": spend,
                           "net_paise": sum(-h["value_paise"] if h["liability"] else h["value_paise"] for h in spend)})
    place_list.sort(key=lambda p: (not p["holdings"], -p["net_paise"]))

    # Every month-end since the first value or entry; months with nothing in them are skipped.
    first = conn.execute("""SELECT MIN(day) FROM (SELECT MIN(day) AS day FROM snapshots
                            UNION ALL SELECT MIN(day) FROM transactions)""").fetchone()[0]
    first = date.fromisoformat(first) if first else today
    timeline = []
    for end in _month_ends(today, max(0, (today.year - first.year) * 12 + today.month - first.month)):
        # Before Budgy was used an account holds its starting balance, counted only once
        # holdings give the month a value anyway: otherwise balances would show up as growth.
        held = _values_on(conn, end.isoformat(), who)
        side = _from_spend(conn, end.isoformat(), who, owed_types, unstarted=bool(held or timeline))
        a, o = _totals([*held, *side], owed_types)
        if a or o or timeline:
            timeline.append({"day": end.isoformat(), "assets_paise": a, "owed_paise": o, "net_paise": a - o,
                             "parts": _parts(held, side, owed_types)})
    timeline.append({"day": today.isoformat(), "assets_paise": assets, "owed_paise": owed,
                     "net_paise": assets - owed, "parts": _parts(rows, spend, owed_types)})

    # The day everything held today had a value: before it, history is missing some of it.
    began = dict(conn.execute("SELECT holding_id, MIN(day) FROM snapshots GROUP BY holding_id").fetchall())
    complete_from = max((began[h["id"]] for h in holdings if h["id"]), default=None)

    tracked = [h for h in holdings if h["gain_paise"] is not None]
    by_person = {}
    for h in holdings:
        by_person[h["person"]] = by_person.get(h["person"], 0) + (
            -h["value_paise"] if h["liability"] else h["value_paise"])

    return {
        "today": today.isoformat(),
        "net_paise": assets - owed,
        "assets_paise": assets,
        "owed_paise": owed,
        "invested_paise": sum(h["invested_paise"] for h in tracked),
        "gain_paise": sum(h["gain_paise"] for h in tracked),
        "month_change_paise": (assets - owed) - timeline[-2]["net_paise"] if len(timeline) > 1 else None,
        "stale_count": sum(1 for h in holdings if h["stale"]),
        "stale_days": stale_after,
        "by_class": by_class,
        "by_person": [{"name": n, "paise": v} for n, v in by_person.items()],
        "places": place_list,
        "timeline": timeline,
        "complete_from": complete_from,
        # Commitments a loan can be paid off by (its EMI), for the loan form.
        "emis": [dict(r) for r in conn.execute(
            f"""SELECT c.id, c.name, c.person_id, c.amount_paise, c.day_of_month, h.id AS holding_id
                FROM commitments c LEFT JOIN holdings h ON h.commitment_id = c.id
                WHERE c.kind = 'need' AND c.every_days IS NULL{" AND c.person_id = ?" if who is not None else ""}
                ORDER BY c.name""",
            [who] if who is not None else [])],
    }
