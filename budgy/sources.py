"""Where holdings' values come from: the one sync button on each type's card in Wealth
(stocks, mutual funds, bonds).

A holding synced before keeps its source (the mark in its note). Otherwise its place decides:
a place named like Zerodha, Kite or Coin reads from Kite; one named like Groww from Groww
(stocks only: Groww's API has no mutual funds); anything else needs a file: a CAS PDF
(`cas.py`), or for bonds kept with their terms, the platform's report (Wint Wealth's Master
Report, `wint.py`; a CAS only checks those).

sync_type() runs every broker the type's holdings use, once each (Kite brings stocks and Coin
funds together), and says whether a file is wanted too. read_statement() takes that file.
Each leaves its report of what changed on the holdings it touched (`wealth.reports`).
"""

import base64
from datetime import datetime

from . import cas, connections, db, groww, kite, snapshots, wealth, wint
from .db import ValidationError

TYPES = ("stocks", "mf", "bonds")
BROKERS = {   # key: (name, place pattern, types its API reads, mark)
    "kite": ("Kite", kite.PLACES, ("stocks", "mf"), kite.MARK),
    "groww": ("Groww", groww.PLACES, ("stocks",), groww.MARK),
}
MARKS = {kite.MARK: "kite", groww.MARK: "groww", cas.MARK: "cas"}
WORDS = {"stocks": "stocks", "mf": "mutual funds", "bonds": "bonds"}


def _via(h):
    """kite, groww or cas (a file) for a holding that syncs, else None. Bonds kept with their
    terms are "file" too (the platform's report)."""
    if h["note"] in MARKS:
        return MARKS[h["note"]]
    if h["asset_class"] not in TYPES or h["note"] == wealth.MERGED:
        return None
    for key, (_, pattern, types, _) in BROKERS.items():
        if pattern.search(h["place"] or "") and h["asset_class"] in types:
            return key
    return "cas"


def _ready(conn, key, person_id):
    """None when the broker can sync into this person's holdings, else why not."""
    name = BROKERS[key][0]
    if not {"kite": kite.state, "groww": groww.state}[key]()["configured"]:
        return f"{name} is not set up. Add its API details in Prefs > Categories > Brokers, then sync again."
    owner = connections.get(key, "person_id")
    if owner is not None and int(owner) != person_id:
        who = conn.execute("SELECT name FROM people WHERE id = ?", (owner,)).fetchone()
        return (f"{name} syncs into {who['name'] if who else 'someone else'}'s holdings; a broker reads one "
                "person's account. Theirs can come from a CAS instead.")
    return None


def source(conn, h):
    """For /api/wealth: {via, name, ready, why} for a holding that syncs, else None."""
    via = "file" if dict(h).get("bonds") else _via(h)
    if not via:
        return None
    why = _ready(conn, via, h["person_id"]) if via in BROKERS else None
    name = BROKERS[via][0] if via in BROKERS else "Wint report or CAS" if via == "file" else "CAS"
    return {"via": via, "name": name, "ready": why is None, "why": why}


def _holdings(conn, asset_class, who=None):
    own, args = (" AND h.person_id = ?", [who]) if who is not None else ("", [])
    return [dict(r) for r in conn.execute(
        f"""SELECT h.*, p.name AS place, EXISTS (SELECT 1 FROM bonds WHERE holding_id = h.id) AS bonds
            FROM holdings h JOIN places p ON p.id = h.place_id
            WHERE h.asset_class = ? AND h.note != ?{own} ORDER BY h.id""", (asset_class, wealth.MERGED, *args))]


def _since(conn, since):
    """The reports written since a moment, newest first."""
    return sorted((r for r in wealth.reports(conn).values() if r["at"] >= since), key=lambda r: r["at"], reverse=True)


def sync_type(conn, asset_class, who=None, today=None, fetch=None):
    """Sync one type's holdings: each broker once; {messages, warnings, login (Kite needs today's
    login), file (people whose holdings of the type need a file), reports}."""
    if asset_class not in TYPES:
        raise ValidationError("Only stocks, mutual funds and bonds sync.")
    since = datetime.now().isoformat(timespec="microseconds")
    brokers, file_people = {}, set()
    for h in _holdings(conn, asset_class, who):
        via = "file" if h["bonds"] else _via(h)
        if via in ("cas", "file"):
            file_people.add(h["person_id"])
        elif via:
            brokers.setdefault(via, h)
    net = {"fetch": fetch} if fetch else {}   # tests pass a fake broker
    messages, warnings, login = [], [], None
    for via, h in brokers.items():
        why = _ready(conn, via, h["person_id"])
        if why:
            warnings.append(why)
        elif via == "groww":
            messages.append(groww.message(groww.sync(conn, h["person_id"], **net)))
        elif kite.state(today)["linked"]:
            connections.put("kite", person_id=h["person_id"])
            messages.append(kite.message(kite.sync(conn, today=today, **net)))
        else:
            login = kite.begin(h["person_id"])   # the callback syncs once logged in
    if not brokers and not file_people:
        raise ValidationError(f"None of these {WORDS[asset_class]} sync from a broker or a file.")
    return {"messages": messages, "warnings": warnings, "login": login,
            "file": sorted(file_people) or None, "reports": _since(conn, since)}


def read_statement(conn, body, today=None, parse=None):
    """A dropped file for one type and person: Wint's Master Report (.xlsx, bonds) or a CAS (.pdf).
    {reports: what changed, check: bonds against the CAS, when there are bonds with terms}."""
    body = db.as_object(body)
    asset_class = body.get("asset_class")
    if asset_class not in TYPES:
        raise ValidationError("Only stocks, mutual funds and bonds sync.")
    person_id = db.clean_ref(conn, "people", body.get("person_id"), "Choose whose statement this is.")
    try:
        raw = base64.b64decode(str(body.get("file") or ""), validate=True)
    except ValueError:
        raise ValidationError("The file could not be read; choose it again.")
    name = str(body.get("name") or "").lower()
    if name.endswith((".xlsx", ".xlsm")):
        if asset_class != "bonds":
            raise ValidationError("An Excel report is read for bonds (Wint Wealth's Master Report). "
                                  f"For {WORDS[asset_class]}, use a CAS PDF.")
        snap = snapshots.take(conn, "wint", body.get("name") or "Master Report", done=True)
        try:
            done = wint.sync(conn, person_id, raw, today)
        except Exception:
            snapshots.drop(snap["id"])
            raise
        if done["unchanged"]:
            snapshots.drop(snap["id"])
        report = None if done["unchanged"] else wealth.reports(conn).get(done["holding_id"])
        return {"reports": [report] if report else [], "check": None}
    if not name.endswith(".pdf"):
        raise ValidationError("Drop Wint's Master Report (.xlsx) or a CAS (.pdf).")
    data = cas.read(raw, body.get("password"), **({"parse": parse} if parse else {}))
    rows = _holdings(conn, asset_class, person_id)
    out = {"reports": [], "check": None}
    terms = [h for h in rows if h["bonds"]]
    if terms:
        out["check"] = cas.check_bonds(conn, terms[0]["id"], data, today)
    typed = [h for h in rows if not h["bonds"] and _via(h) == "cas"]
    if typed:
        target = next((h for h in typed if h["note"] == cas.MARK), typed[0])
        since = datetime.now().isoformat(timespec="microseconds")
        snap = snapshots.take(conn, "cas", body.get("name") or "CAS", done=True)
        try:
            cas.sync(conn, target["id"], data, today, take_in=[h["id"] for h in typed if h["id"] != target["id"]])
        except Exception:
            snapshots.drop(snap["id"])
            raise
        out["reports"] = _since(conn, since)   # none when the statement changed nothing
        if not out["reports"]:
            snapshots.drop(snap["id"])
    if not terms and not typed:
        raise ValidationError(f"None of this person's {WORDS[asset_class]} is read from a CAS; they sync from a broker.")
    return out
