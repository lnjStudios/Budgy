"""Backups: everything typed into Budgy as one zip, and putting one back.

The zip holds the database (a consistent copy taken through SQLite's backup, safe while
Budgy runs), the documents and the voice notes, with a manifest and a README saying how to
put it back. Everything but the README is encrypted with the recovery key (AES-256, WinZip's
format: 7-Zip opens it). Keys and the Telegram login stay out: secrets never leave through
the app, and both are set up again in Prefs after a restore.

Restoring (one of the zips in the folder, picked in Prefs) first saves what is here now as a
zip beside the database, then makes the database, documents and voice notes match the backup,
and upgrades the database in place.

Automatic backups: every few days (checked while Budgy runs) the same zip goes into a folder
(by default ~/.local/share/budgy/backups; any mounted folder works: a pen drive, an SMB or SFTP
share mounted by the Files app, fstab or rclone), keeping the last few. They are locked with a
recovery key Budgy makes and keeps with the secrets, so nothing has to be typed; Prefs shows the
key on request, since without a copy of it elsewhere the backups die with this laptop.
"""

import io
import json
import os
import re
import secrets
import shutil
import sqlite3
import tempfile
import threading
from datetime import datetime, timedelta
from pathlib import Path

import pyzipper

from . import connections, db, documents, voice
from .db import ValidationError

FORMAT = 1
DATABASE = "budgy.db"                                  # its name inside the zip, whatever the file is called
FOLDERS = {"documents": documents.folder, "voice": voice.folder}
TABLES = ("people", "accounts", "transactions")        # a Budgy database has these

README = """Budgy backup, made {made}.

Everything except this README is encrypted (AES-256) with Budgy's recovery key, shown in
Prefs > General > Backup (Show key). Without it nothing in here can be opened, by anyone.

What is inside:
  budgy.db     the database: entries, accounts, plan, wealth, bonds, goals, reminders, settings
  documents/   receipts and tax documents
  voice/       voice notes and bill photos from Telegram not cleared yet
  manifest.json

Not inside: API keys and the Telegram login. Add them again in Prefs after restoring.

To put it back: put this zip in Budgy's backup folder (or point the folder at where it
is) in Prefs > General > Backup, pick it under Restore and give the recovery key if this
Budgy did not make it. What is there now is saved first as a zip next to the database.

By hand: open the zip with 7-Zip and the recovery key (on Linux: 7z x <this file>, from
the 7zip or p7zip-full package; the plain unzip command cannot open it). Then, with
Budgy stopped, put them in Budgy's data folder (it prints "Database: ..." as it starts;
on Linux ~/.local/share/budgy): budgy.db as it is, documents/ as budgy-documents/ and
voice/ as budgy-voice/. Then start Budgy; it upgrades an older database by itself.
"""


def last(conn):
    """The day the last backup was made, or None."""
    row = conn.execute("SELECT value FROM meta WHERE key = 'last_backup'").fetchone()
    return row["value"] if row else None


def _snapshot(conn):
    """The database as bytes, copied through SQLite's backup so a write in progress is never half
    in it, and in plain (not WAL) mode so the copy is one file that opens anywhere."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / DATABASE
        copy = sqlite3.connect(path)
        try:
            conn.backup(copy)
            copy.execute("PRAGMA journal_mode = DELETE")
        finally:
            copy.close()
        return path.read_bytes()


def _counts(conn):
    one = lambda sql: conn.execute(sql).fetchone()[0]
    return {"entries": one("SELECT COUNT(*) FROM transactions"), "accounts": one("SELECT COUNT(*) FROM accounts"),
            "holdings": one("SELECT COUNT(*) FROM holdings"), "documents": one("SELECT COUNT(*) FROM documents")}


def _zip(conn, now, password=None, **manifest):
    """The zip; with a password everything after the README is encrypted. (Without one only for
    the copy kept beside the database before a restore, which is no less private than data/.)"""
    files = {name: sorted(f for f in folder().iterdir() if f.is_file()) if folder().is_dir() else []
             for name, folder in FOLDERS.items()}
    return pack(now, _snapshot(conn), files, password, README, counts=_counts(conn), **manifest)


def pack(now, database, files, password, readme, **manifest):
    """A Budgy zip: the README in plain text, then the database bytes, the files ({folder: [paths]})
    and the manifest, encrypted with `password` when given. Exports (exports.py) are made the same way."""
    out = io.BytesIO()
    with pyzipper.AESZipFile(out, "w", compression=pyzipper.ZIP_DEFLATED, compresslevel=6) as z:
        z.writestr("README.txt", readme.format(made=db.show_day(now.date().isoformat())))
        if password:
            z.setencryption(pyzipper.WZ_AES, nbits=256)
            z.setpassword(password.encode())
        z.writestr(DATABASE, database)
        count = 0
        for name, paths in files.items():
            for f in paths:
                z.write(f, f"{name}/{f.name}")
                count += 1
        made = now.isoformat(timespec="seconds")
        z.writestr("manifest.json", json.dumps({"app": "Budgy", "format": FORMAT, "made": made,
                                                "database": DATABASE, "files": count, **manifest}, indent=2))
    return out.getvalue()


def _note(conn, now):
    """Note the day, so Prefs can say how old the last backup is; it goes in first, so a restored
    backup knows when it was made."""
    with conn:
        conn.execute("INSERT INTO meta (key, value) VALUES ('last_backup', ?) "
                     "ON CONFLICT (key) DO UPDATE SET value = excluded.value", (now.date().isoformat(),))


# ---------- automatic backups ----------

AUTO = "backup"                       # their settings and key, in the secrets file (this laptop's, not the data's)
EVERY_DAYS = 7
KEEP = 8
KEY_LETTERS = "abcdefghjkmnpqrstuvwxyz23456789"   # no 0/o, 1/l/i to misread when copying it down
_auto_lock = threading.Lock()


def default_folder():
    return db.data_folder() / "backups"


def _settings():
    saved = connections._load().get(AUTO, {})
    return {"folder": saved.get("folder") or "", "every_days": saved.get("every_days") or EVERY_DAYS,
            "keep": saved.get("keep") or KEEP, "on": saved.get("on", True), **{k: saved.get(k) for k in (
            "recovery", "key_saved", "last_at", "last_file", "error")}}


def _folder(s):
    return Path(s["folder"]).expanduser() if s["folder"] else default_folder()


def _pattern():
    return f"{db.db_path().stem}-auto-*.zip"


def recovery_key():
    """The key automatic backups are locked with, made the first time it is needed."""
    key = _settings()["recovery"]
    if not key:
        key = "-".join("".join(secrets.choice(KEY_LETTERS) for _ in range(5)) for _ in range(6))
        connections.put(AUTO, recovery=key, key_saved=False)
    return key


def show_key(_conn=None, _body=None):
    """The recovery key, for Prefs to show when asked (to be copied into a password manager)."""
    return {"key": recovery_key()}


def _due(s, now):
    return s["on"] and (not s["last_at"] or datetime.fromisoformat(s["last_at"]) + timedelta(days=s["every_days"]) <= now)


def auto_status(_conn=None, now=None):
    """What Prefs shows: the settings (never the key), the last run and the backups in the folder."""
    s, now = _settings(), now or datetime.now()
    path = _folder(s)
    files = sorted(path.glob(_pattern()), reverse=True) if path.is_dir() else []
    nxt = None
    if s["on"]:
        nxt = now if not s["last_at"] else max(now, datetime.fromisoformat(s["last_at"]) + timedelta(days=s["every_days"]))
    return {"folder": s["folder"], "default_folder": str(default_folder()), "path": str(path),
            "every_days": s["every_days"], "keep": s["keep"], "on": bool(s["on"]),
            "key_made": bool(s["recovery"]), "key_saved": bool(s["key_saved"]),
            "last_at": s["last_at"], "last_file": s["last_file"], "error": s["error"],
            "next_at": nxt and nxt.isoformat(timespec="minutes"), "due": bool(_due(s, now)),
            "files": [{"name": f.name, "size": f.stat().st_size, "made": _made(f)} for f in files]}


def _made(path):
    """When a backup in the folder was made, from its name (its file time if renamed)."""
    m = re.search(r"-auto-(\d{4}-\d{2}-\d{2})-(\d{2})(\d{2})(\d{2})\.zip$", path.name)
    if m:
        return f"{m[1]}T{m[2]}:{m[3]}:{m[4]}"
    return datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="seconds")


def set_auto(conn, data):
    """Change the folder (empty: the default), how often, how many are kept, on or off, or that
    the key was saved somewhere."""
    data, values = db.as_object(data), {}
    if "folder" in data:
        folder = str(data.get("folder") or "").strip()
        if folder:
            path = Path(folder).expanduser()
            if not path.is_absolute():
                raise ValidationError("Give the folder's full path, starting with / or ~.")
            if not path.is_dir():
                raise ValidationError(f"There is no folder {path}. A share has to be mounted first (the Files app, fstab or rclone mount).")
            if not os.access(path, os.W_OK):
                raise ValidationError(f"Budgy cannot write to {path}.")
            folder = str(path) if path != default_folder() else ""
        values["folder"] = folder
    for name, low, high, what in (("every_days", 1, 366, "Back up every 1 to 366 days."),
                                  ("keep", 1, 100, "Keep 1 to 100 backups.")):
        if name in data:
            try:
                n = int(data[name])
            except (TypeError, ValueError):
                raise ValidationError(what)
            if not low <= n <= high:
                raise ValidationError(what)
            values[name] = n
    for name in ("on", "key_saved"):
        if name in data:
            values[name] = bool(data[name])
    connections.put(AUTO, **values)
    return auto_status()


def run(conn, force=False, now=None):
    """Make an automatic backup when one is due (or `force`: Back up now): the status after it,
    None when not due, {failed} when it could not be written (tried again next time)."""
    if db.is_demo(conn):
        if force:
            raise ValidationError("The demo's made-up data is not backed up.")
        return None
    now = now or datetime.now()
    if not _auto_lock.acquire(blocking=force, timeout=60 if force else -1):
        return None
    try:
        s = _settings()
        if not force and not _due(s, now):
            return None
        path = _folder(s)
        try:
            if not s["folder"]:
                path.mkdir(parents=True, exist_ok=True)
            if not path.is_dir():
                raise ValidationError(f"The backup folder {path} is not there (a share not mounted?).")
            content = _zip(conn, now, recovery_key())
            name = f"{db.db_path().stem}-auto-{now:%Y-%m-%d-%H%M%S}.zip"
            # Written aside and renamed, so a half-copied zip never sits in the folder as a backup.
            tmp = path / f".{name}.part"
            tmp.write_bytes(content)
            tmp.replace(path / name)
            for old in sorted(path.glob(_pattern()), reverse=True)[s["keep"]:]:
                old.unlink(missing_ok=True)
        except (OSError, ValidationError) as exc:
            said = str(exc) if isinstance(exc, ValidationError) else f"Writing to {path} failed: {exc.strerror or exc}."
            connections.put(AUTO, error=said)
            if force:
                raise ValidationError(said) from None
            return {"failed": said}
        _note(conn, now)
        connections.put(AUTO, last_at=now.isoformat(timespec="seconds"), last_file=name, error=None)
        return auto_status(now=now)
    finally:
        _auto_lock.release()


# ---------- putting one back ----------

def _read(raw, password):
    """The backup's database bytes, files ({folder: {name: bytes}}) and manifest, checked."""
    try:
        z = pyzipper.AESZipFile(io.BytesIO(raw))
        if password:
            z.setpassword(password.encode())
        names = set(z.namelist())
        manifest = json.loads(z.read("manifest.json")) if "manifest.json" in names else {}
    except RuntimeError as exc:   # how pyzipper says a password is missing or wrong
        if "password" not in str(exc).lower():
            raise
        raise ValidationError("That password does not open this backup." if password
                              else "This backup is locked with another Budgy's recovery key: type that key.")
    except (pyzipper.BadZipFile, json.JSONDecodeError, KeyError):
        raise ValidationError("That is not a Budgy backup.")
    if manifest.get("app") != "Budgy" or DATABASE not in names:
        raise ValidationError("That is not a Budgy backup.")
    if manifest.get("format", 0) > FORMAT:
        raise ValidationError("That backup was made by a newer Budgy. Update Budgy, then restore it.")
    files = {name: {} for name in FOLDERS}
    for info in z.infolist():
        folder, _, name = info.filename.partition("/")
        # Only plain files straight inside a known folder: nothing can land anywhere else.
        if info.is_dir() or folder not in files:
            continue
        if not name or "/" in name or "\\" in name or name.startswith("."):
            raise ValidationError(f"That backup holds an odd file name ({info.filename}), so nothing was restored.")
        files[folder][name] = z.read(info)
    return z.read(DATABASE), files, manifest


def _open(data, tmp):
    """The backup's database, after checking it is a whole Budgy database."""
    path = Path(tmp) / DATABASE
    path.write_bytes(data)
    source = sqlite3.connect(path)
    try:
        if source.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValidationError("The database in that backup is damaged, so nothing was restored.")
        have = {r[0] for r in source.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if not set(TABLES) <= have:
            raise ValidationError("That backup's database is not Budgy's, so nothing was restored.")
    except sqlite3.DatabaseError:
        source.close()
        raise ValidationError("The database in that backup cannot be read, so nothing was restored.")
    except ValidationError:
        source.close()
        raise
    return source


def restore_auto(conn, data, now=None):
    """Restore one of the backups in the folder, by `data["name"]` as auto_status lists it; `key`
    only for a zip another Budgy made (this one's own key is tried first)."""
    data = db.as_object(data)
    path = _folder(_settings())
    files = {f.name: f for f in path.glob(_pattern())} if path.is_dir() else {}
    if data.get("name") not in files:   # only a name listed: nothing outside the folder is read
        raise ValidationError("That backup is no longer in the folder.")
    key = data.get("key")
    return restore(conn, files[data["name"]].read_bytes(), key.strip() if isinstance(key, str) and key.strip() else None, now=now)


def unlock(raw, password=None):
    """(database bytes, files, manifest) of a Budgy zip: a backup or an export. With no password,
    this Budgy's recovery key is tried, so its own automatic backups open as they are."""
    key = not password and _settings()["recovery"]
    if key:
        try:
            return _read(raw, key)
        except ValidationError:
            pass
    return _read(raw, password)


def restore(conn, raw, password=None, now=None):
    """Make this Budgy match the backup `raw` (zip bytes), opened with `password`. Returns what was
    restored and where what was here before is kept."""
    if not raw:
        raise ValidationError("Choose a backup file.")
    data, files, _manifest = unlock(raw, password)
    now = now or datetime.now()
    with tempfile.TemporaryDirectory() as tmp:
        source = _open(data, tmp)
        # Notes being read write to the database and the voice folder; wait for that round to end.
        if not voice._lock.acquire(timeout=20):
            source.close()
            raise ValidationError("Voice notes are being read right now. Try again in a minute.")
        try:
            kept = db.sibling_path(f".before-restore-{now:%Y-%m-%d-%H%M%S}.zip")
            kept.write_bytes(_zip(conn, now))
            source.backup(conn)
            for name, folder in FOLDERS.items():
                path = folder()
                shutil.rmtree(path, ignore_errors=True)
                if files[name]:
                    path.mkdir(parents=True, exist_ok=True)
                    for fname, content in files[name].items():
                        (path / fname).write_bytes(content)
        finally:
            source.close()
            voice._lock.release()
    db.init(seed=False)
    return {"restored": True, "counts": _counts(conn), "files": sum(len(f) for f in files.values()),
            "made": last(conn), "kept": kept.name}
