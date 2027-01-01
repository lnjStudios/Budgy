"""Puts Budgy's Android app on a phone from here, for when Android or Play Protect stops the downloaded one.

adb does it, over the phone's Wireless debugging (Android 11+), once the person has paired it: by scanning a
QR made for this one install, or, where the phone cannot be heard (another network, Tailscale), by typing the
code it shows. Budgy runs an adb server of its own on a free port, for as long as the install takes: it sees no
USB phone and no emulator, and leaves any adb already running alone. Nothing else is ever done to the phone than
`install`, opening the app, and turning Wireless debugging off again.
"""

import atexit
import hashlib
import io
import json
import os
import platform
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zipfile
from pathlib import Path
from urllib.parse import quote

from . import db, phone
from .db import ValidationError

PACKAGE = "com.lnjstudios.budgy"
SYSTEMS = {"linux": "linux", "darwin": "darwin", "win32": "windows"}
GOOGLE = "https://dl.google.com/android/repository/platform-tools-latest-%s.zip"
SCAN_FOR = 600          # seconds to find the phone's Developer options and scan
QUIET_FOR = 10
CONNECT_FOR = 120
EXE = "adb.exe" if sys.platform == "win32" else "adb"

# What `adb install` says when the phone refuses, and what to do about it.
REFUSED = [
    ("UPDATE_INCOMPATIBLE", "The phone has a Budgy from somewhere else. Uninstall that one, then try again."),
    ("VERSION_DOWNGRADE", "The phone already has a newer Budgy."),
    ("USER_RESTRICTED", "The phone refused it. In Developer options turn on Install via USB (Xiaomi and some others have it), then try again."),
    ("VERIFICATION_FAILURE", "Play Protect refused it. In Developer options turn off Verify apps over USB, then try again."),
    ("OLDER_SDK", "This phone's Android is too old for Budgy's app."),
    ("INSUFFICIENT_STORAGE", "The phone has no room left."),
]


class Stopped(Exception):
    """The sheet was closed."""


class Job:
    """One install, from the button to the tick. `state`: ready, scan, pairing, installing, done, failed or stopped."""

    def __init__(self):
        self.id = secrets.token_hex(4)
        self.state, self.say, self.svg, self._stop = "ready", "Getting ready…", "", threading.Event()

    def now(self, state, say, svg=""):
        if self._stop.is_set():
            raise Stopped
        self.state, self.say, self.svg = state, say, svg

    def status(self):
        return {"id": self.id, "state": self.state, "say": self.say, "svg": self.svg}

    def stop(self):
        self._stop.set()

    def until(self, look, seconds, late=None):
        """What `look()` finds, asked every second; None, or an error saying `late`, when it never does."""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if found := look():
                return found
            if self._stop.wait(1):
                raise Stopped
        if late:
            raise ValidationError(late)


_job = None
_lock = threading.Lock()


def start(body=None):
    """Start an install in the background, in place of one still waiting; read it with `status()`. With an
    `address`, `pair_port`, `code` and `port` typed off the phone it pairs by those, else by a QR."""
    global _job
    typed = _typed(body) if body else None
    with _lock:
        if _job and _job.state == "installing":
            raise ValidationError("Budgy is still installing on a phone. Wait a moment.")
        if _job:
            _job.stop()
        _job = Job()
        threading.Thread(target=_run, args=(_job, typed), daemon=True).start()
        return _job.status()


def status(which):
    """How that install is doing; `stopped` once another one took its place."""
    job = _job
    return job.status() if job and job.id == which else {"id": which, "state": "stopped", "say": "", "svg": ""}


def stop(which):
    if (job := _job) and job.id == which:
        job.stop()
    return {"ok": True}


def _typed(body):
    host = str(body.get("address") or "").strip()
    host, _, tail = host.partition(":")         # the phone shows 192.168.1.5:37123
    pair, port, code = (re.sub(r"\s", "", str(body.get(k) or "")) for k in ("pair_port", "port", "code"))
    pair = pair or tail
    if not host:
        raise ValidationError("Type the phone's address.")
    try:
        ip = next((a[4][0] for a in socket.getaddrinfo(host, None, socket.AF_INET) if phone._home(a[4][0])), None)
    except (OSError, UnicodeError):
        ip = None
    if not ip:
        raise ValidationError("That is not an address on your Wi-Fi or Tailscale.")
    if not re.fullmatch(r"\d{6}", code):
        raise ValidationError("The pairing code is 6 digits.")
    for p in (pair, port):
        if not (p.isdecimal() and 0 < int(p) < 65536):
            raise ValidationError("The ports are the numbers after the colon, like 37123.")
    if pair == port:
        raise ValidationError("The two ports differ: one is in the pairing box, the other on the Wireless debugging page behind it.")
    return f"{ip}:{pair}", code, f"{ip}:{port}"


def _run(job, typed=None, tool=None, apk=None):
    try:
        with tempfile.TemporaryDirectory(prefix="budgy-apk-") as folder:
            file = (apk or _apk)(Path(folder))
            with (tool or _find)(job) as adb:
                _install(job, adb, file, typed)
        job.now("done", "Installed")
    except Stopped:
        job.state = "stopped"
    except ValidationError as err:
        job.state, job.say, job.svg = "failed", str(err), ""
    except Exception as err:        # a thread's error shows nowhere else
        job.state, job.say, job.svg = "failed", f"Something went wrong: {err}", ""


def _install(job, adb, file, typed):
    if typed:
        where, code, target = typed
        job.now("pairing", "Pairing with the phone…")
        adb.pair(where, code)
    else:
        name, code = f"budgy-{secrets.token_hex(4)}", secrets.token_hex(6)
        job.now("scan", "Waiting for the phone to scan it", phone._qr(f"WIFI:T:ADB;S:{name};P:{code};;"))
        where = job.until(lambda: adb.heard("_adb-tls-pairing", name), SCAN_FOR,
                          "No phone scanned the code. Is it on the same Wi-Fi as this computer? If it is, type the code instead.")
        job.now("pairing", "Pairing with the phone…")
        phone_name = adb.pair(where, code)
        there = lambda: adb.heard("_adb-tls-connect", phone_name)     # noqa: E731
        target = job.until(there, QUIET_FOR)
        if not target:                  # it announced itself before this began to listen: turning it on again says it anew
            job.now("pairing", "Paired. Now turn Wireless debugging off and on again on the phone.")
            target = job.until(there, CONNECT_FOR, "The phone paired, then went quiet. Type a code instead.")
    adb.connect(target)
    job.now("installing", "Installing Budgy on the phone…")
    adb.install(target, file)
    adb.finish(target)


class Adb:
    """One adb server of Budgy's own and what is asked of it."""

    def __init__(self, exe):
        self.exe = str(exe)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]

    def __enter__(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ADB_", "ANDROID_ADB", "ANDROID_SERIAL"))}
        # Only the phone paired here: nothing on USB, no emulators, no phone this computer paired with before.
        self.env = env | {"ADB_USB": "0", "ADB_EMU": "0", "ADB_MDNS_AUTO_CONNECT": "0"}
        self.server = subprocess.Popen([self.exe, "-P", str(self.port), "nodaemon", "server"], env=self.env,
                                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **_quiet())
        atexit.register(self.server.terminate)      # Budgy closed halfway
        for _ in range(50):
            try:
                socket.create_connection(("127.0.0.1", self.port), 1).close()
                return self
            except OSError:
                if self.server.poll() is not None:
                    break
                time.sleep(0.1)
        self.__exit__()
        raise ValidationError("adb did not start on this computer.")

    def __exit__(self, *_):
        atexit.unregister(self.server.terminate)
        self.server.terminate()
        try:
            self.server.wait(5)
        except subprocess.TimeoutExpired:
            self.server.kill()
            self.server.wait()

    def _ask(self, *args, timeout=20):
        try:
            done = subprocess.run([self.exe, "-P", str(self.port), *args], env=self.env, stdin=subprocess.DEVNULL,
                                  capture_output=True, text=True, errors="replace", timeout=timeout, **_quiet())
        except subprocess.TimeoutExpired:
            return ""
        return done.stdout + done.stderr

    def hears(self):
        """Whether this adb can find phones on the Wi-Fi: some Linux distributions build theirs without."""
        return "version" in self._ask("mdns", "check")

    def heard(self, kind, name):
        """address:port of the phone announcing that under this name, or None."""
        for row in reversed(self._ask("mdns", "services").splitlines()):
            said, _, rest = row.partition("\t")
            # A phone whose name is still around from before calls itself "name (2)".
            if re.fullmatch(re.escape(name) + r"( \(\d+\))?", said.strip()) and rest.startswith(kind):
                return rest.split()[-1]
        return None

    def pair(self, where, code):
        """The name the phone goes by from now on."""
        said = self._ask("pair", where, code)
        if "Successfully paired" not in said:
            raise ValidationError("The phone did not pair. Its code is new each time, and its pairing page must stay open until it is done. Try again.")
        name = re.search(r"guid=([^\]\s]+)", said)
        return name.group(1) if name else ""

    def connect(self, target):
        said = self._ask("connect", target)
        if "connected to" not in said or self._ask("-s", target, "wait-for-device", "get-state").strip() != "device":
            raise ValidationError("Paired, but the phone did not let this computer in. Check the port on its Wireless debugging page, then try again.")

    def install(self, target, file):
        said = self._ask("-s", target, "install", "-r", str(file), timeout=180)
        if "Success" in said:
            return
        for word, why in REFUSED:
            if word in said:
                raise ValidationError(why)
        why = re.search(r"INSTALL_\w+", said)
        raise ValidationError(f"The phone did not take it{f' ({why.group()})' if why else ''}. Look at its screen for a question, then try again.")

    def finish(self, target):
        """Open the app, and close the door this came in by."""
        self._ask("-s", target, "shell", "am", "start", "-n", f"{PACKAGE}/.MainActivity")
        self._ask("-s", target, "shell", "settings", "put", "global", "adb_wifi_enabled", "0", timeout=5)


def _quiet():
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}


# ---------- what it needs ----------

def _find(job):
    """An adb that can find phones: Budgy's copy, one already on this computer, else Google's, fetched once."""
    own = db.DATA_DIR / "platform-tools" / EXE
    sdks = [os.environ.get("ANDROID_HOME"), Path.home() / "Android/Sdk", Path.home() / "Library/Android/sdk",
            Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Android/Sdk"]
    for exe in [own, shutil.which("adb"), *(Path(s) / "platform-tools" / EXE for s in sdks if s)]:
        if exe and Path(exe).is_file() and _works(exe):
            return Adb(exe)
    job.now("ready", "Getting adb from Google (about 10 MB, only this once)…")
    _fetch_tools(own.parent)
    if not _works(own):
        raise ValidationError("adb does not run on this computer.")
    return Adb(own)


def _works(exe):
    try:
        with Adb(exe) as adb:
            return adb.hears()
    except (OSError, ValidationError):
        return False


def _fetch_tools(folder, fetch=None):
    if sys.platform not in SYSTEMS or (sys.platform == "linux" and platform.machine() != "x86_64"):
        raise ValidationError("Google has no adb for this computer. Use Install instead.")
    try:
        data = (fetch or _read)(GOOGLE % SYSTEMS[sys.platform], 60_000_000)
        with zipfile.ZipFile(io.BytesIO(data)) as z, tempfile.TemporaryDirectory(dir=_made(folder.parent)) as aside:
            z.extractall(aside)         # zipfile keeps every name inside the folder
            (Path(aside) / "platform-tools" / EXE).chmod(0o755)
            shutil.rmtree(folder, ignore_errors=True)
            (Path(aside) / "platform-tools").rename(folder)
    except (OSError, zipfile.BadZipFile):
        raise ValidationError("adb could not be fetched from Google. Check the internet and try again.")


def _made(folder):
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _apk(folder, fetch=None):
    """The newest app, as `run.sh release` put it on GitHub."""
    fetch = fetch or _read
    try:
        latest = json.loads(fetch(phone.APP + "latest.json", 10_000))
        data = fetch(phone.APP + quote(latest["file"]), 60_000_000)
        if hashlib.sha256(data).hexdigest() != latest["sha256"]:
            raise ValueError("not the file that was released")
    except (OSError, ValueError, KeyError):
        raise ValidationError("The app could not be fetched from GitHub. Check the internet and try again.")
    file = folder / "Budgy.apk"
    file.write_bytes(data)
    return file


def _read(url, most):
    with urllib.request.urlopen(url, timeout=30) as answer:   # noqa: S310 (GOOGLE and phone.APP only)
        return answer.read(most)
