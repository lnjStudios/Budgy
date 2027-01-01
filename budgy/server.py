"""Tiny HTTP server for Budgy: a JSON API plus the app's static files.

Standard library only. Each route is a (method, path pattern, handler) row; a
handler gets the request and returns (status, payload).
"""

import base64
import contextlib
import json
import os
import re
import socket
import sys
import threading
import time
import webbrowser
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

from . import adb, ai, backup, bonds, cas, connections, db, documents, exports, goals, groww, health, income, kite, ledger, phone, reminders, snapshots, sources, statement, tasker, telegram, usual, voice, wealth

STATIC_DIR = (Path(__file__).resolve().parent / "static").resolve()
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".woff2": "font/woff2",
    ".svg": "image/svg+xml",
}
MAX_BODY = 64 * 1024
MONTH = re.compile(r"^(\d{4})-(\d{2})$")


class Download:
    """A handler returns this instead of a JSON payload to send a stored file."""

    def __init__(self, filename, mime, content):
        self.filename, self.mime, self.content = filename, mime, content


class Redirect:
    """A handler returns this to send the browser somewhere else."""

    def __init__(self, url):
        self.url = url


class Request:
    def __init__(self, conn, query, read, match):
        self.conn = conn
        self.query = query
        self._read = read
        self.arg = match.group(1) if match.groups() else None
        self.id = int(self.arg) if self.arg and self.arg.isdigit() else None

    @property
    def body(self):
        """The request body parsed as JSON."""
        raw = self._read(MAX_BODY)
        try:
            return json.loads(raw or b"{}")
        except json.JSONDecodeError:
            raise db.ValidationError("The request was not valid JSON.")

    def raw(self, limit):
        """The request body as bytes, for file uploads."""
        return self._read(limit)

    def param(self, name):
        return self.query.get(name, [""])[0]

    def params(self):
        return {k: v[0] for k, v in self.query.items()}

    @property
    def who(self):
        """The person filter: ?who=<person id>, or everyone when absent."""
        raw = self.query.get("who", [""])[0]
        return int(raw) if raw.isdigit() else None

    def month(self):
        m = MONTH.match(self.query.get("m", [""])[0])
        if not m or not 1 <= int(m.group(2)) <= 12 or int(m.group(1)) < 1:
            raise db.ValidationError("Ask for a month as YYYY-MM.")
        return int(m.group(1)), int(m.group(2))


def _meta(r):
    return 200, {
        "today": db.today().isoformat(),
        "demo": db.is_demo(r.conn),
        "people": db.people(r.conn),
        "accounts": ledger.accounts(r.conn),
        "hidden_accounts": ledger.accounts(r.conn, hidden=True),
        "categories": ledger.categories(r.conn),
        "fixed_category_ids": db.fixed_categories(r.conn),
        "tags": ledger.tags(r.conn, r.who),   # only the selected person's, for suggestions
        "debt_people": ledger.debt_people(r.conn),   # names money was lent to or borrowed from, latest first
        "places": wealth.places(r.conn),
        "asset_classes": wealth.classes(r.conn),
        "document_kinds": documents.kinds(),
        "usual": usual.listing(r.conn),
        "prefs": health.prefs(r.conn),
        "kite": kite.state(),
        "sync_waiting": voice.waiting(r.conn),
        "last_backup": backup.last(r.conn),
    }


def _upload(r):
    # The file is the request body; its form fields travel in the query string.
    return 201, documents.add(r.conn, r.params(), r.raw(documents.MAX_BYTES))


def _bond_files(r):
    # Files travel as base64 in JSON, so this body may be far larger than a form's.
    try:
        body = json.loads(r.raw(bonds.MAX_UPLOAD * 4 // 3 + 4096) or b"{}")
    except json.JSONDecodeError:
        raise db.ValidationError("The files could not be read; try again.")
    return 200, bonds.read_files(r.conn, db.as_object(body).get("files"))


def _wealth(r):
    # Each typed stocks, fund or bonds holding says where its values come from (sources.source).
    w = wealth.summary(r.conn, who=r.who)
    for p in w["places"]:
        for h in p["holdings"]:
            typed = h["source"] == "holding"
            h["sync"] = sources.source(r.conn, {**h, "place": p["name"]}) if typed else None
    return 200, w


def _statement(r):
    # The file travels as base64 in JSON beside its password (never in the address).
    try:
        body = json.loads(r.raw(cas.MAX_BYTES * 4 // 3 + 4096) or b"{}")
    except json.JSONDecodeError:
        raise db.ValidationError("The file could not be read; try again.")
    return 200, sources.read_statement(r.conn, body)


def _bank_statement(r):
    try:
        body = json.loads(r.raw(statement.MAX_BYTES * 4 // 3 + 4096) or b"{}")
    except json.JSONDecodeError:
        raise db.ValidationError("The file could not be read; try again.")
    return 201, statement.open_file(r.conn, body)


def _export(r):
    # POST, so the password travels in the body, never in the address.
    name, content = exports.export(r.conn, r.body)
    return 200, Download(name, "application/zip", content)


def _import_body(r):
    # The zip travels as base64 in JSON beside its password, as a CAS does.
    try:
        body = db.as_object(json.loads(r.raw(exports.MAX_BYTES * 4 // 3 + 4096) or b"{}"))
        body["raw"] = base64.b64decode(body.pop("file", None) or "", validate=True)
    except (json.JSONDecodeError, ValueError):
        raise db.ValidationError("The file could not be read; try again.")
    return body


def _download(r):
    found = documents.read_file(r.conn, r.id)
    return (200, Download(*found)) if found else (404, {"error": "That file is no longer stored."})


def _balance(r):
    result = ledger.set_balance(r.conn, r.id, r.body)
    return (200, result) if result else (404, {"error": "That account no longer exists."})


def _kite_callback(r):
    # Kite sends the browser back here after login. From Verify (then=check) only check and
    # return to Prefs; otherwise sync and return to Wealth. Either way with the outcome.
    checking = r.param("then") == "check"
    try:
        if r.param("status") != "success" or not r.param("request_token"):
            raise db.ValidationError("Kite login did not finish, so nothing was linked.")
        kite.finish(r.param("request_token"))
        message = kite.check()["message"] if checking else kite.message(kite.sync(r.conn))
    except db.ValidationError as exc:
        message = str(exc)
    return 302, Redirect(f"/?note={quote(message)}#{'prefs' if checking else 'wealth'}")


def _entry(r):
    found = ledger.get_transaction(r.conn, r.id)
    return (200, found) if found else (404, {"error": "That entry no longer exists."})


def _voice_audio(r):
    found = voice.audio_file(r.conn, r.id)
    return (200, Download(*found)) if found else (404, {"error": "That voice note is no longer stored."})


def _reminder_done(r):
    result = reminders.mark_done(r.conn, r.id)
    return (200, result) if result else (404, {"error": "That reminder no longer exists."})


def _connection_save(r):
    result = connections.save(r.conn, r.arg, r.body)
    return (200, result) if result else (404, {"error": "Unknown connection."})


def _connection_clear(r):
    return (200, {"deleted": True}) if connections.clear(r.conn, r.arg) else (404, {"error": "Unknown connection."})


def _int(value):
    return int(value) if value and value.isdigit() else None


def _created(fn):
    return lambda r: (201, fn(r.conn, r.body))


def _updated(fn, gone="That no longer exists."):
    def handler(r):
        result = fn(r.conn, r.id, r.body)
        return (200, result) if result else (404, {"error": gone})
    return handler


def _by_key(fn, gone="That no longer exists."):
    """Like _updated, for things named by a text key rather than a number."""
    def handler(r):
        result = fn(r.conn, r.arg, r.body)
        return (200, result) if result else (404, {"error": gone})
    return handler


def _deleted(fn, gone="That no longer exists."):
    def handler(r):
        return (200, {"deleted": True}) if fn(r.conn, r.id) else (404, {"error": gone})
    return handler


def _tag_renamed(r):
    result = ledger.rename_tag(r.conn, r.id, r.body, who=r.who)
    return (200, result) if result else (404, {"error": "That tag no longer exists."})


def _tag_deleted(r):
    return (200, {"deleted": True}) if ledger.delete_tag(r.conn, r.id, who=r.who) else (404, {"error": "That tag no longer exists."})


ROUTES = [(method, re.compile(f"^{pattern}$"), handler) for method, pattern, handler in [
    ("GET", "/api/meta", _meta),
    ("GET", "/api/month", lambda r: (200, ledger.month_summary(r.conn, *r.month(), who=r.who))),
    ("GET", "/api/entries", lambda r: (200, ledger.entries_between(r.conn, r.param("from"), r.param("to"), who=r.who))),
    ("GET", "/api/usual", lambda r: (200, usual.listing(r.conn, who=r.who, day=r.param("day") or None))),
    ("POST", "/api/usual", _created(usual.add)),
    ("PUT", r"/api/usual/(\d+)", _updated(usual.update)),
    ("DELETE", r"/api/usual/(\d+)", _deleted(usual.delete)),
    ("POST", "/api/usual/fill", _created(usual.fill)),
    ("GET", "/api/plan", lambda r: (200, income.plan(r.conn, *r.month(), who=r.who))),
    ("GET", "/api/wealth", _wealth),
    ("GET", "/api/health", lambda r: (200, health.summary(r.conn, who=r.who))),
    ("PUT", "/api/prefs", lambda r: (200, health.set_prefs(r.conn, r.body))),

    ("GET", "/api/goals", lambda r: (200, goals.listing(r.conn, who=r.who))),
    ("POST", "/api/goals", _created(goals.add)),
    ("PUT", r"/api/goals/(\d+)", _updated(goals.update)),
    ("DELETE", r"/api/goals/(\d+)", _deleted(goals.delete)),
    ("POST", "/api/goals/move", _created(goals.move)),

    ("POST", "/api/people", _created(db.add_person)),
    ("PUT", r"/api/people/(\d+)", _updated(db.update_person)),
    ("POST", r"/api/people/(\d+)/remove", _updated(db.remove_person)),
    ("POST", "/api/accounts", _created(ledger.add_account)),
    ("POST", r"/api/accounts/(\d+)/balance", _balance),
    ("GET", "/api/owed/history", lambda r: (200, ledger.debt_history(r.conn, r.param("name") or None, who=r.who))),
    ("GET", "/api/owed", lambda r: (200, ledger.debts(r.conn, who=r.who, editing=_int(r.param("editing"))))),

    ("GET", "/kite/login", lambda r: (302, Redirect(kite.begin(r.who, r.param("then"))))),
    ("GET", "/kite/callback", _kite_callback),
    ("POST", "/api/kite/sync", lambda r: (200, {"message": kite.message(kite.sync(r.conn))})),
    ("POST", "/api/kite/check", lambda r: (200, kite.check())),
    ("POST", "/api/groww/sync", lambda r: (200, {"message": groww.message(groww.sync(r.conn, r.who))})),
    ("POST", "/api/groww/check", lambda r: (200, groww.check())),
    ("PUT", r"/api/accounts/(\d+)", _updated(ledger.update_account)),
    ("POST", r"/api/accounts/(\d+)/delete", _updated(ledger.delete_account)),
    ("GET", "/api/lists", lambda r: (200, {**ledger.lists(r.conn, r.who), **wealth.lists(r.conn, r.who), "senders": voice.senders(r.conn)})),
    ("POST", "/api/classes", _created(wealth.add_class)),
    ("PUT", r"/api/classes/(\w+)", _by_key(wealth.update_class, "That holding type no longer exists.")),
    ("POST", r"/api/classes/(\w+)/delete", _by_key(wealth.delete_class, "That holding type no longer exists.")),
    ("POST", "/api/categories", _created(ledger.add_category)),
    ("PUT", "/api/categories/order", lambda r: (200, ledger.reorder_categories(r.conn, r.body))),
    ("PUT", r"/api/categories/(\d+)", _updated(ledger.update_category)),
    ("DELETE", r"/api/categories/(\d+)", _deleted(ledger.delete_category)),
    ("POST", r"/api/categories/(\d+)/merge", _updated(ledger.merge_category)),
    # With ?who=, only that person's entries are renamed or untagged.
    ("PUT", r"/api/tags/(\d+)", _tag_renamed),
    ("DELETE", r"/api/tags/(\d+)", _tag_deleted),

    ("POST", "/api/transactions", _created(ledger.create_transaction)),
    ("POST", "/api/transactions/bulk", lambda r: (200, ledger.bulk_update(r.conn, r.body))),
    ("GET", r"/api/transactions/(\d+)", _entry),
    ("GET", r"/api/transactions/(\d+)/documents", lambda r: (200, documents.for_entry(r.conn, r.id))),
    ("PUT", r"/api/transactions/(\d+)", _updated(ledger.update_transaction, "That entry no longer exists.")),
    ("DELETE", r"/api/transactions/(\d+)", _deleted(ledger.delete_transaction, "That entry no longer exists.")),

    ("POST", "/api/incomes", _created(income.set_income)),
    ("PUT", r"/api/incomes/(\d+)", _updated(income.update_income)),
    ("DELETE", r"/api/incomes/(\d+)", _deleted(income.delete_income)),
    ("PUT", r"/api/incomes/(\d+)/actual", _updated(income.set_actual)),
    ("PUT", r"/api/incomes/(\d+)/account", _updated(income.set_account)),
    ("PUT", r"/api/transactions/(\d+)/account", _updated(ledger.set_entry_account)),
    ("POST", "/api/commitments", _created(income.add_commitment)),
    ("PUT", r"/api/commitments/(\d+)", _updated(income.update_commitment)),
    ("DELETE", r"/api/commitments/(\d+)", _deleted(income.delete_commitment)),
    ("POST", r"/api/commitments/(\d+)/pay", _updated(income.pay)),
    ("POST", r"/api/commitments/(\d+)/unpay", _updated(income.unpay, "That was not marked paid.")),

    ("POST", "/api/places", _created(wealth.add_place)),
    ("PUT", r"/api/places/(\d+)", _updated(wealth.update_place)),
    ("DELETE", r"/api/places/(\d+)", _deleted(wealth.delete_place)),
    ("POST", "/api/holdings", _created(wealth.add_holding)),
    ("PUT", r"/api/holdings/(\d+)", _updated(wealth.update_holding)),
    ("DELETE", r"/api/holdings/(\d+)", _deleted(wealth.delete_holding)),
    ("POST", "/api/snapshots", _created(wealth.add_snapshot)),
    ("POST", "/api/holdings/move", _created(wealth.move)),
    ("POST", "/api/wealth/sync", lambda r: (200, sources.sync_type(r.conn, r.param("type"), r.who))),
    ("POST", "/api/wealth/statement", _statement),
    ("POST", "/api/bonds", _created(bonds.add)),
    ("POST", "/api/bonds/preview", lambda r: (200, bonds.preview(r.conn, r.body))),
    ("POST", "/api/bonds/read", _bond_files),
    ("PUT", r"/api/bonds/(\d+)", _updated(bonds.update, "That bond no longer exists.")),
    ("DELETE", r"/api/bonds/(\d+)", _deleted(bonds.delete, "That bond no longer exists.")),
    ("POST", r"/api/bonds/(\d+)/payouts", _updated(bonds.payout, "That bond no longer exists.")),
    ("DELETE", r"/api/bond-payouts/(\d+)", _deleted(bonds.undo, "That payout was not marked as landed.")),

    ("GET", "/api/reminders", lambda r: (200, reminders.listing(r.conn, who=r.who))),
    ("POST", "/api/reminders", _created(reminders.add)),
    ("PUT", r"/api/reminders/(\d+)", _updated(reminders.update)),
    ("DELETE", r"/api/reminders/(\d+)", _deleted(reminders.delete)),
    ("POST", r"/api/reminders/(\d+)/done", _reminder_done),

    ("GET", "/api/documents", lambda r: (200, documents.listing(r.conn, fy=r.param("fy"), who=r.who))),
    ("POST", "/api/documents", _upload),
    ("PUT", r"/api/documents/(\d+)", _updated(documents.update)),
    ("DELETE", r"/api/documents/(\d+)", _deleted(documents.delete)),
    ("GET", r"/api/documents/(\d+)/file", _download),

    ("GET", "/api/inbox", lambda r: (200, voice.listing(r.conn))),
    ("GET", "/api/inbox/bills", lambda r: (200, voice.bills(r.conn))),
    ("POST", r"/api/inbox/(\d+)/attach", _updated(voice.attach, "That bill is no longer here.")),
    ("POST", "/api/inbox/check", lambda r: (200, voice.check_soon())),
    ("POST", r"/api/inbox/(\d+)/read", _updated(lambda conn, i, _body: voice.read_again_soon(conn, i), "That note is no longer here.")),
    ("POST", r"/api/inbox/(\d+)/approve", _updated(voice.approve, "That note is not waiting for approval.")),
    ("POST", r"/api/inbox/(\d+)/reject", _updated(voice.reject, "That note is not waiting for approval.")),
    ("GET", r"/api/inbox/(\d+)/audio", _voice_audio),

    ("GET", "/api/statements", lambda r: (200, statement.listing(r.conn))),
    ("POST", "/api/statements", _bank_statement),
    ("PUT", r"/api/statements/(\d+)", _updated(statement.choose, "That statement is no longer open.")),
    ("POST", r"/api/statements/(\d+)/merge", _updated(statement.merge, "That statement is no longer open.")),
    ("DELETE", r"/api/statements/(\d+)", _deleted(statement.discard, "That statement is no longer open.")),

    ("GET", "/api/ai/routes", lambda r: (200, ai.status())),
    ("PUT", "/api/ai/routes", lambda r: (200, ai.set_routes(r.body))),
    ("GET", "/api/ai/models", lambda r: (200, ai.models(r.param("provider")))),
    ("POST", "/api/ai/check", lambda r: (200, ai.check())),
    ("GET", "/api/connections", lambda r: (200, connections.status(r.conn))),
    ("GET", "/api/phone-form", lambda r: (200, phone.form(r.conn, r.who, copy=r.param("copy") == "1"))),
    ("GET", "/api/phone-form/sync", lambda r: (200, phone.sync(r.conn, r.who))),
    ("GET", "/api/phone-form/app", lambda r: (200, phone.app_release())),
    ("GET", "/api/phone-form/install", lambda r: (200, adb.status(r.param("id")))),
    ("POST", "/api/phone-form/install", lambda r: (200, adb.start(r.body))),
    ("POST", "/api/phone-form/install/stop", lambda r: (200, adb.stop(r.body.get("id")))),
    ("GET", "/api/phone-form/mdr", lambda r: (200, Download(phone.MDR_NAME, "application/octet-stream", phone.mdr()))),
    ("GET", "/api/phone-form/tasker", lambda r: (200, Download(tasker.NAME, "application/octet-stream", tasker.project()))),
    ("GET", "/api/phone-form/setup", lambda r: (200, phone.setup_sync(r.param("file")))),
    ("GET", "/api/phone-form/phones", lambda r: (200, phone.phones(r.conn))),
    ("PUT", "/api/phone-form/address", lambda r: (200, phone.set_address(r.conn, r.who, r.body))),
    ("POST", "/api/phone-form/push", lambda r: (200, phone.push(r.conn, r.who, wait=phone.SCAN_WAIT, scan=True))),
    ("POST", "/api/telegram/code", lambda r: (200, telegram.send_code(r.body))),
    ("POST", "/api/telegram/sign-in", lambda r: (200, telegram.sign_in(r.body))),
    ("POST", "/api/telegram/chat", lambda r: (200, telegram.pick_chat(r.body))),

    ("GET", "/api/backup/auto", lambda r: (200, backup.auto_status())),
    ("PUT", "/api/backup/auto", lambda r: (200, backup.set_auto(r.conn, r.body))),
    ("POST", "/api/backup/auto/run", lambda r: (200, backup.run(r.conn, force=True))),
    ("POST", "/api/backup/auto/restore", lambda r: (200, backup.restore_auto(r.conn, r.body))),
    # The recovery key, on purpose (the owner's choice): a copy has to leave this laptop.
    ("POST", "/api/backup/key", lambda r: (200, backup.show_key())),
    ("POST", "/api/export", _export),
    ("POST", "/api/import/peek", lambda r: (200, exports.peek(r.conn, _import_body(r)))),
    ("POST", "/api/import/person", lambda r: (201, exports.bring_in(r.conn, _import_body(r)))),
    ("POST", "/api/import/replace", lambda r: (200, exports.replace(r.conn, _import_body(r)))),
    ("GET", "/api/snapshots", lambda r: (200, snapshots.listing())),
    ("POST", r"/api/snapshots/([\d-]+)/revert", _by_key(snapshots.revert, "That snapshot is no longer kept.")),
    ("PUT", r"/api/connections/(\w+)", _connection_save),
    ("DELETE", r"/api/connections/(\w+)", _connection_clear),
]]


class Handler(BaseHTTPRequestHandler):
    server_version = "Budgy/0.5"

    def _send(self, status, body, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status, payload):
        self._send(status, json.dumps(payload).encode(), "application/json; charset=utf-8")

    def _read_body(self, limit):
        length = int(self.headers.get("Content-Length") or 0)
        if length > limit:
            # Closing the connection is the only safe answer to a body we will not read.
            self.close_connection = True
            raise db.ValidationError("That is too large to accept.")
        return self.rfile.read(length) if length else b""

    def _download(self, d):
        self.send_response(200)
        self.send_header("Content-Type", d.mime)
        self.send_header("Content-Length", str(len(d.content)))
        # Always a download, never rendered in the app's own origin.
        self.send_header("Content-Disposition", f'attachment; filename="{d.filename}"')
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(d.content)

    def _static(self, path):
        target = (STATIC_DIR / (path.lstrip("/") or "index.html")).resolve()
        ctype = CONTENT_TYPES.get(target.suffix)
        if not ctype or not target.is_relative_to(STATIC_DIR) or not target.is_file():
            return self._json(404, {"error": "Not found."})
        self._send(200, target.read_bytes(), ctype)

    def _route(self, method):
        url = urlparse(self.path)
        if method == "GET" and not url.path.startswith(("/api/", "/kite/")):
            return self._static(url.path)
        for route_method, pattern, handler in ROUTES:
            match = pattern.match(url.path)
            if route_method != method or not match:
                continue
            conn = db.connect()
            try:
                status, payload = handler(Request(conn, parse_qs(url.query), self._read_body, match))
                if isinstance(payload, Download):
                    return self._download(payload)
                if isinstance(payload, Redirect):
                    self.send_response(status)
                    self.send_header("Location", payload.url)
                    self.send_header("Content-Length", "0")
                    return self.end_headers()
                return self._json(status, payload)
            except db.ValidationError as exc:
                return self._json(400, {"error": str(exc)})
            finally:
                conn.close()
        self._json(404, {"error": "Not found."})

    def do_GET(self):
        self._route("GET")

    def do_POST(self):
        self._route("POST")

    def do_PUT(self):
        self._route("PUT")

    def do_DELETE(self):
        self._route("DELETE")

    def log_message(self, fmt, *args):
        pass  # keep the terminal quiet


class PhoneHandler(BaseHTTPRequestHandler):
    """The Wi-Fi port: each person's phone form, their figures for Budgy's own app, and the setup
    files for MacroDroid and Tasker, each behind its secret link, and nothing else."""

    def do_GET(self):
        path = urlparse(self.path).path
        form = re.fullmatch(r"/phone/([\w-]{20,64})", path)
        today = re.fullmatch(r"/phone/([\w-]{20,64})/today", path)
        setup = re.fullmatch(r"/setup/([\w-]{20,64})/(Budgy\.[a-z.]+)", path)
        seen = self.client_address[0]
        conn = db.connect()
        try:
            status = 200
            if form:
                body = phone.pulled(conn, form[1], seen=seen)
            elif today:
                body = phone.glance(conn, today[1], seen=seen)
            else:
                body = phone.pulled_setup(setup[1], setup[2]) if setup else None
        except db.ValidationError as exc:
            status, body, setup = 400, str(exc), None
        finally:
            conn.close()
        if body is None:
            status, body, setup = 404, "Not found.", None
        body = json.dumps(body, ensure_ascii=False) if isinstance(body, dict) else body
        body = body if isinstance(body, bytes) else body.encode()
        self.send_response(status)
        if setup:   # a file to keep, never shown
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Disposition", f'attachment; filename="{setup[2]}"')
            self.send_header("X-Content-Type-Options", "nosniff")
        else:
            self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        try:
            self.end_headers()
            self.wfile.write(body)
            if form and status == 200 and self._arrived():
                with contextlib.closing(db.connect()) as conn:
                    phone.received(conn, form[1], body.decode())
        except OSError:
            pass        # the phone's network dropped: it asks again

    def _arrived(self):
        """Whether the phone got all of it: it then hangs up. Sent only means it left here."""
        self.connection.settimeout(15)
        self.connection.shutdown(socket.SHUT_WR)
        return self.connection.recv(1) == b""

    def log_message(self, fmt, *args):
        pass


def _phone_port():
    """The phones' update links, on every address while Budgy runs. Busy or refused: only those stop."""
    try:
        server = ThreadingHTTPServer(("0.0.0.0", phone.LINK_PORT), PhoneHandler)
    except OSError as exc:
        print(f"Phone update links are off: port {phone.LINK_PORT} is not free ({exc.strerror}).")
        return
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"Phone update links on port {phone.LINK_PORT} (the phone forms and the app's figures only)")


def _poll():
    """Check the Telegram chat as soon as Budgy starts, again shortly after (at login the network
    is often not up yet), then every few minutes, so notes are read and a /report asked in the chat
    is answered without opening Budgy. Quiet until Telegram is set up."""
    voice.polling = True
    wait = 30
    while True:
        if not telegram.problem():
            conn = db.connect()
            try:
                voice.check(conn)
            except Exception as exc:   # a bad round must not stop the next one
                voice._set_meta(conn, last_result=f"The automatic check failed: {exc}")
            finally:
                conn.close()
        time.sleep(wait)
        wait = voice.POLL_MINUTES * 60


def _push_phones():
    """Once Budgy is up: phones whose form changed since they last fetched it are asked to fetch it
    again, and Budgy's app on the others to take fresh figures (phone.push_changed). A phone that does not answer is tried once more a few minutes later."""
    for wait in (20, 300):
        time.sleep(wait)
        conn = db.connect()
        try:
            sent = phone.push_changed(conn)
            names = {p["id"]: p["name"] for p in db.people(conn)}
            for person_id, r in sent.items():
                print(f"Phone form for {names.get(person_id, person_id)}: {r['said']}")
            if not sent and not any(p["address"] or p["seen"] for p in phone.phones(conn).values()):
                print("Phone forms: no phone seen yet, so none sent. Scan Sync to phone on each once.")
            elif not sent:
                print("Phone forms: every phone already has the latest; Budgy's app was told to take fresh figures.")
            if all(r["ok"] for r in sent.values()):
                return
        except Exception as exc:   # never stops Budgy
            print(f"Sending the phone forms failed: {exc}")
        finally:
            conn.close()


def _auto_backup():
    """An automatic backup when one is due: a minute after Budgy starts, then every hour it runs."""
    time.sleep(60)
    while True:
        conn = db.connect()
        try:
            done = backup.run(conn)
            if done and done.get("failed"):
                print(f"Automatic backup failed: {done['failed']}")
            elif done:
                print(f"Backed up to {done['path']}/{done['last_file']}")
        except Exception as exc:   # never stops Budgy
            print(f"Automatic backup failed: {exc}")
        finally:
            conn.close()
        time.sleep(3600)


# On Windows this option lets two programs share a port, so a second Budgy would not be stopped.
ThreadingHTTPServer.allow_reuse_address = os.name != "nt"


def _running(host, port):
    """Whether a Budgy already answers there (anything else on the port does not count)."""
    conn = HTTPConnection(host, port, timeout=2)
    try:
        conn.request("GET", "/")
        return b"<title>Budgy</title>" in conn.getresponse().read(4096)
    except (OSError, HTTPException):
        return False
    finally:
        conn.close()


def _open_browser(url):
    """The page in the default browser; nothing on a Linux with no screen (over SSH, a server)."""
    if sys.platform == "linux" and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return
    threading.Thread(target=webbrowser.open, args=(url,)).start()   # some browsers hold the call


def _tell_systemd():
    """Under a Type=notify service (install.sh): Budgy is up, so `systemctl start` can return and
    the menu icon can open the page. Anywhere else, nothing."""
    where = os.environ.pop("NOTIFY_SOCKET", "")
    if where:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.sendto(b"READY=1", "\0" + where[1:] if where.startswith("@") else where)


def serve(host="127.0.0.1", port=8765, demo=False, browser=False):
    here = "127.0.0.1" if host == "0.0.0.0" else host   # where this machine itself reaches it
    # The port first: a second Budgy stops here, before it touches the data of the one running.
    if _running(here, port):
        print(f"Budgy is already running at http://{here}:{port}")
        if browser:
            _open_browser(f"http://{here}:{port}")
        return
    try:
        httpd = ThreadingHTTPServer((host, port), Handler)
    except OSError as exc:
        sys.exit(f"Budgy cannot use port {port} ({exc.strerror}). Try another: --port {port + 10}")
    if demo:
        from . import demo as demo_data
        demo_data.build()
        print("Demo mode: made-up data, rebuilt on every start. Your own data is untouched.")
    else:
        if "BUDGY_DB" not in os.environ and db.bring_over():
            print(f"Your data now lives in {db.DATA_DIR}. The old copy in {db.OLD_DATA_DIR} is no longer used.")
        db.init()
        threading.Thread(target=_poll, daemon=True).start()
        _phone_port()
        threading.Thread(target=_push_phones, daemon=True).start()
        threading.Thread(target=_auto_backup, daemon=True).start()
    print(f"Budgy is running at http://{host}:{port}  (Ctrl+C to stop)")
    print(f"Database: {db.db_path()}")
    _tell_systemd()
    if browser:
        _open_browser(f"http://{here}:{port}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        httpd.server_close()
