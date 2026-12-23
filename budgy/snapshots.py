"""Snapshots: the database as it was just before a file was dropped into Budgy (a bank statement,
Wint's report, a CAS), to go back to if what the file did turns out wrong.

Plain copies in data/<db>-snapshots/, no more private than the database beside them, listed in
index.json there (not in the database, so going back never loses the list). One stays while its
file's work is open (a bank statement under review) and `KEEP_DAYS` after it is done.
Going back first snapshots what is here, so it can be undone the same way.
"""

import json
import sqlite3
import tempfile
import threading
from datetime import datetime, timedelta
from pathlib import Path

from . import db, documents, voice
from .db import ValidationError

KEEP_DAYS = 7
WHAT = {"statement": "a bank statement", "wint": "Wint's report", "cas": "a CAS", "revert": "going back"}
_lock = threading.Lock()


def folder():
    return db.sibling_path("-snapshots")


def _read():
    try:
        return json.loads((folder() / "index.json").read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def _write(items):
    path = folder()
    path.mkdir(parents=True, exist_ok=True)
    tmp = path / "index.json.tmp"
    tmp.write_text(json.dumps(items, indent=2))
    tmp.replace(path / "index.json")


def _stamp(now):
    return now.strftime("%Y-%m-%d-%H%M%S-%f")


def _prune(items, now):
    """Drop those done more than KEEP_DAYS ago, and entries whose file has gone."""
    keep = []
    for s in items:
        old = s["done_at"] and datetime.fromisoformat(s["done_at"]) < now - timedelta(days=KEEP_DAYS)
        path = folder() / s["file"]
        if old or not path.exists():
            path.unlink(missing_ok=True)
            continue
        keep.append(s)
    return keep


def take(conn, what, detail="", done=False, now=None):
    """Copy the database as it is now. `what` is a key of WHAT. One of the same kind still open
    goes: a new bank statement replaces the open review, which merged nothing."""
    now = now or datetime.now()
    sid = _stamp(now)
    path = folder()
    path.mkdir(parents=True, exist_ok=True)
    copy = sqlite3.connect(path / f"{sid}.db")
    try:
        conn.backup(copy)
        copy.execute("PRAGMA journal_mode = DELETE")
    finally:
        copy.close()
    item = {"id": sid, "file": f"{sid}.db", "what": what, "detail": str(detail)[:200],
            "taken_at": now.isoformat(timespec="seconds"), "done_at": now.isoformat(timespec="seconds") if done else None}
    drop_open(what)
    with _lock:
        _write(_prune(_read(), now) + [item])
    return item


def finish(what, now=None):
    """The work of the open snapshot(s) of this kind is done: kept KEEP_DAYS from now."""
    now = (now or datetime.now()).isoformat(timespec="seconds")
    with _lock:
        items = _read()
        for s in items:
            if s["what"] == what and not s["done_at"]:
                s["done_at"] = now
        _write(items)


def drop_open(what):
    """Forget the open one(s) of this kind: their work was dropped (a statement discarded)."""
    for s in _read():
        if s["what"] == what and not s["done_at"]:
            drop(s["id"])


def drop(sid):
    """Forget one that is not needed after all (its file changed nothing, or failed)."""
    with _lock:
        items = _read()
        for s in items:
            if s["id"] == sid:
                (folder() / s["file"]).unlink(missing_ok=True)
        _write([s for s in items if s["id"] != sid])


def listing(now=None):
    """Snapshots, latest first, each with `until` (the day it goes; None while its work is open)."""
    now = now or datetime.now()
    with _lock:
        items = _read()
        kept = _prune(items, now)
        if len(kept) != len(items):
            _write(kept)
    return [{**s, "label": WHAT.get(s["what"], s["what"]),
             "until": s["done_at"] and (datetime.fromisoformat(s["done_at"]) + timedelta(days=KEEP_DAYS)).date().isoformat()}
            for s in reversed(kept)]


def latest(what, now=None):
    """The latest of this kind whose work is done."""
    return next((s for s in listing(now) if s["what"] == what and s["done_at"]), None)


def revert(conn, sid, _body=None, now=None):
    """Make the database what it was in snapshot `sid`. What is here now is snapshotted first."""
    found = next((s for s in listing(now) if s["id"] == sid), None)
    if not found:
        return None
    with tempfile.TemporaryDirectory() as tmp:
        # Check the copy before anything is touched, through a copy of it: the snapshot stays as it was.
        work = Path(tmp) / "snapshot.db"
        work.write_bytes((folder() / found["file"]).read_bytes())
        source = sqlite3.connect(work)
        try:
            if source.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValidationError("That snapshot is damaged, so nothing was changed.")
        except sqlite3.DatabaseError:
            source.close()
            raise ValidationError("That snapshot cannot be read, so nothing was changed.")
        # Notes being read write to the database; wait for that round to end.
        if not voice._lock.acquire(timeout=20):
            source.close()
            raise ValidationError("Voice notes are being read right now. Try again in a minute.")
        try:
            before = take(conn, "revert", f"to before {found['label']} of {db.show_day(found['taken_at'][:10])}",
                          done=True, now=now)
            source.backup(conn)
        finally:
            source.close()
            voice._lock.release()
    db.init(seed=False)
    finish(found["what"], now)       # its review, if one was open, is gone with what came after it
    # Files of documents added since (a statement's PDF) lost their rows: they go too.
    known = {r[0] for r in conn.execute("SELECT stored FROM documents")}
    cut = datetime.fromisoformat(found["taken_at"]).timestamp()
    docs = documents.folder()
    for f in docs.iterdir() if docs.is_dir() else []:
        if f.is_file() and f.name not in known and f.stat().st_mtime >= cut:
            f.unlink()
    return {"reverted": found, "kept": before}
