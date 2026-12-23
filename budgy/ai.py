"""The language models that read voice notes, texts and bills, and the order they are asked in.

A route is a provider and one of its models. Notes are read by the main route; when it is busy,
over its limit, unreachable or does not answer within TIMEOUT seconds, or cannot take that kind
of note, the fallback is asked instead. Two kinds of client cover the providers:

    gemini   Google's own API: audio, photos and PDFs in one call, answers in a JSON schema.
    openai   anything speaking the OpenAI chat API (Groq, OpenRouter, a local llama-server).
             A voice note is transcribed first where the provider has speech-to-text (Groq's
             Whisper), else sent as audio to a model that takes it.

Keys live with the other secrets (connections.py); the routes are kept there too, under
"reading". Every network call takes `fetch=` so tests never touch the network.
"""

import base64
import json
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path

from . import connections, db
from .db import ValidationError

TIMEOUT = 60                      # seconds without an answer before the next route is asked
BUSY = (500, 502, 503, 504)       # overloaded or hiccuping: wait, do not fail the note
RETRY_WAITS = (3, 10)             # seconds between the extra tries, on the last route only
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
GEMINI_MODELS_URL = "https://generativelanguage.googleapis.com/v1beta/models?pageSize=1000"
DEFAULT_MODEL = "gemini-flash-latest"
# Gemini models that cannot take a voice note and answer in JSON.
NOT_FOR_NOTES = ("embedding", "tts", "image", "live", "native-audio", "aqa", "gemma", "robotics", "computer-use")
# Groq lists its speech, safety and voice models with the chat ones.
NOT_CHAT = ("whisper", "tts", "guard", "embed", "moderation", "playai", "orpheus", "distil", "prompt-guard")

# `reads`: what the provider can be given besides text. `stt`: its speech-to-text model.
PROVIDERS = {
    "gemini": {"name": "Gemini", "kind": "gemini", "reads": ("voice", "photo", "pdf"),
               "models_page": "https://ai.google.dev/gemini-api/docs/models"},
    "groq": {"name": "Groq", "kind": "openai", "base": "https://api.groq.com/openai/v1", "reads": ("voice", "photo"),
             "stt": "whisper-large-v3-turbo", "models_page": "https://console.groq.com/docs/models"},
    "openrouter": {"name": "OpenRouter", "kind": "openai", "base": "https://openrouter.ai/api/v1",
                   "reads": ("voice", "photo", "pdf"), "models_page": "https://openrouter.ai/models?input_modalities=audio"},
    "local": {"name": "Local server", "kind": "openai", "reads": ("voice", "photo"), "keyless": True,
              "models_page": "https://github.com/ggml-org/llama.cpp/tree/master/tools/server"},
}
WHAT = {"voice": "voice note", "photo": "photo", "pdf": "PDF"}


class ProviderError(Exception):
    """A note could not be read. `stop` means try again later (busy, rate limit, offline, no
    answer, no key) rather than marking the note failed."""

    def __init__(self, message, request=None, response=None, stop=False):
        super().__init__(message)
        self.request, self.response, self.stop = request, response, stop


# ---------- routes ----------

def _clean_route(r):
    r = r if isinstance(r, dict) else {}
    provider, model = str(r.get("provider") or "").strip(), str(r.get("model") or "").strip()
    if not provider:
        return None
    if provider not in PROVIDERS:
        raise ValidationError("That is not a provider Budgy knows.")
    if not model:
        raise ValidationError(f"Pick a {PROVIDERS[provider]['name']} model.")
    if len(model) > 120 or not model.replace("-", "").replace(".", "").replace("_", "").replace("/", "") \
            .replace(":", "").isalnum() or ".." in model:
        raise ValidationError("That is not a model name.")
    return {"provider": provider, "model": model}


def routes():
    """{primary, fallback}: each {provider, model} or None. Before routes there was one Gemini model."""
    saved = connections.get("reading", "primary")
    if saved is None:
        return {"primary": {"provider": "gemini", "model": connections.get("gemini", "model") or DEFAULT_MODEL},
                "fallback": None}
    return {"primary": saved or None, "fallback": connections.get("reading", "fallback") or None}


def set_routes(data):
    data = db.as_object(data)
    primary, fallback = _clean_route(data.get("primary")), _clean_route(data.get("fallback"))
    if not primary:
        raise ValidationError("Pick the provider that reads notes first.")
    if fallback == primary:
        fallback = None
    connections.put("reading", primary=primary, fallback=fallback)
    return routes()


def label(route):
    return f"{PROVIDERS[route['provider']]['name']} {route['model']}"


def gemini_model():
    """The Gemini model for jobs only Gemini does (reading bond files): the one picked for notes."""
    for r in routes().values():
        if r and r["provider"] == "gemini":
            return r["model"]
    return DEFAULT_MODEL


def ready(provider):
    """Whether a provider has what it needs: its key, or the address of a local server."""
    if provider == "local":
        return bool(connections.get("local", "url"))
    return bool(connections.get(provider, "api_key"))


def status():
    """For Prefs: the routes and every provider, with whether it is set up."""
    return {**routes(), "providers": [{"key": k, "name": p["name"], "ready": ready(k), "models_page": p["models_page"]}
                                      for k, p in PROVIDERS.items()]}


# ---------- reading ----------

def need(audio, mime):
    """What a note asks of a provider: text, voice, photo or pdf."""
    if audio is None:
        return "text"
    if mime == "application/pdf":
        return "pdf"
    return "voice" if (mime or "audio/").startswith("audio/") else "photo"


def read(prompt, audio, mime, schema, fetch=None, progress=None):
    """Ask each route in turn until one answers. Returns {provider, request, response, found}.
    `progress(route_label, tried)` is told before each route is asked, for the Review screen."""
    chain = [r for r in routes().values() if r]
    if not chain:
        raise ProviderError("Pick who reads notes in Prefs > Automation.", stop=True)
    kind = need(audio, mime)
    errors, tried = [], []
    for i, route in enumerate(chain):
        name = label(route)
        if kind != "text" and kind not in PROVIDERS[route["provider"]]["reads"]:
            tried.append(f"{name} cannot read a {WHAT[kind]}.")
            continue
        if progress:
            progress(name, list(tried))
        client = _gemini if PROVIDERS[route["provider"]]["kind"] == "gemini" else _openai
        try:
            got = client(route, prompt, audio, mime, schema, fetch, last=i == len(chain) - 1)
            return {**got, "provider": f"{route['provider']}:{route['model']}"}
        except ProviderError as e:
            errors.append(e)
            tried.append(str(e))
    if not errors:
        raise ProviderError(" ".join(tried) + " Pick one that can in Prefs > Automation.")
    raise ProviderError(" ".join(tried), errors[-1].request, errors[-1].response, stop=any(e.stop for e in errors))


def _judge(status, text, name, sent):
    """Turn a provider's refusal into the error the inbox understands."""
    if status == 429:
        raise ProviderError(f"{name} is at its limit for now.", sent, text, stop=True)
    if status in BUSY:
        raise ProviderError(f"{name} is busy ({status}: {why(text)}).", sent, text, stop=True)
    if status != 200:
        raise ProviderError(f"{name} said no ({status}): {why(text)}", sent, text, stop=status in (401, 403))


def why(text):
    try:
        found = json.loads(text)["error"]
        return found.get("message") or str(found) if isinstance(found, dict) else str(found)
    except (ValueError, KeyError, TypeError):
        return text[:200]


def _unreachable(name, e, timeout):
    reason = getattr(e, "reason", e)
    if isinstance(e, TimeoutError) or isinstance(reason, TimeoutError):
        return ProviderError(f"{name} did not answer within {timeout} s.", stop=True)
    return ProviderError(f"Could not reach {name} ({reason}). Try again when online.", stop=True)


def _to_mp3(audio):
    """Telegram voice notes are OGG/Opus; if a provider refuses them, ffmpeg converts."""
    if not shutil.which("ffmpeg"):
        raise ProviderError("This provider needs the voice note as MP3, which needs ffmpeg installed.")
    with tempfile.TemporaryDirectory() as tmp:
        src, out = Path(tmp) / "in.ogg", Path(tmp) / "out.mp3"
        src.write_bytes(audio)
        subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(src), str(out)], check=True, timeout=60)
        return out.read_bytes()


def _parse(text, name, sent, raw):
    """The JSON object in a model's answer, even wrapped in a code fence or a sentence."""
    start, end = text.find("{"), text.rfind("}")
    try:
        found = json.loads(text[start:end + 1])
        if isinstance(found, dict):
            return found
    except ValueError:
        pass
    raise ProviderError(f"{name}'s reply could not be read.", sent, raw)


def _sent(url, body, audio, mime):
    """What the log keeps of a request: everything but the file itself (and never the key)."""
    def strip(x):
        if isinstance(x, dict):
            return {k: (f"<{len(audio) // 1024 + 1} KB of {mime}>" if k in ("data", "file_data", "url") and isinstance(v, str)
                        and len(v) > 1000 else strip(v)) for k, v in x.items()}
        return [strip(v) for v in x] if isinstance(x, list) else x
    return json.dumps({"url": url, "body": strip(body)}, indent=2, ensure_ascii=False)


# ---------- Gemini ----------

def gemini_http(url, body, key, timeout=TIMEOUT):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "x-goog-api-key": key})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise _unreachable("Gemini", e, timeout)


def _thinking(model):
    """Reading a note needs little thought, and thinking is most of the wait. Gemini 2.5 Flash
    turns it off with a budget of 0, Gemini 3 takes a level; 2.0 and 2.5 Pro have no say."""
    if model.startswith("gemini-2.5"):
        return None if "pro" in model else {"thinkingBudget": 0}
    if model.startswith("gemini-2"):
        return None
    return {"thinkingLevel": "low"}


def _gemini(route, prompt, audio, mime, schema, fetch, last=True):
    key = connections.get("gemini", "api_key")
    if not key:
        raise ProviderError("Add the Gemini API key in Prefs > Automation to read notes.", stop=True)
    model, name = route["model"], label(route)
    url = GEMINI_URL.format(model=model)
    think = _thinking(model)

    def ask(audio, mime):
        parts = [{"text": prompt}]
        if audio is not None:
            parts.append({"inline_data": {"mime_type": mime, "data": base64.b64encode(audio).decode()}})
        config = {"responseMimeType": "application/json", "responseSchema": schema, "temperature": 0}
        if think:
            config["thinkingConfig"] = think
        body = {"contents": [{"role": "user", "parts": parts}], "generationConfig": config}
        sent = _sent(url, body, audio, mime)
        try:
            status, text = (fetch or gemini_http)(url, body, key)
        except ProviderError as e:
            e.request = sent          # no reply (offline, timed out), but the log still shows what was sent
            raise
        return status, text, sent

    status, text, sent = ask(audio, mime)
    if status == 400 and think and "think" in text.lower():
        think = None                  # a model that takes no thinking setting
        status, text, sent = ask(audio, mime)
    # "High demand" (503) passes in seconds; try a couple more times unless another route can be asked.
    for wait in RETRY_WAITS if last else ():
        if status not in BUSY:
            break
        time.sleep(wait)
        status, text, sent = ask(audio, mime)
    if status == 400 and need(audio, mime) == "voice" and "audio" in text.lower() and shutil.which("ffmpeg"):
        status, text, sent = ask(_to_mp3(audio), "audio/mp3")
    _judge(status, text, name, sent)
    try:
        answer = json.loads(text)["candidates"][0]["content"]["parts"][0]["text"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise ProviderError(f"{name}'s reply could not be read.", sent, text)
    return {"request": sent, "response": text, "found": _parse(answer, name, sent, text)}


# ---------- OpenAI-compatible: Groq, OpenRouter, a local server ----------

def _multipart(fields):
    boundary = uuid.uuid4().hex
    out = b""
    for k, v in fields.items():
        out += f"--{boundary}\r\n".encode()
        if isinstance(v, tuple):
            filename, content, mime = v
            out += (f'Content-Disposition: form-data; name="{k}"; filename="{filename}"\r\n'
                    f"Content-Type: {mime}\r\n\r\n").encode() + content + b"\r\n"
        else:
            out += f'Content-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
    return out + f"--{boundary}--\r\n".encode(), f"multipart/form-data; boundary={boundary}"


def openai_http(url, body, key, timeout=TIMEOUT, method="POST"):
    """JSON in and out; a body with a `file` (name, bytes, mime) goes as a form upload."""
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    data = None
    if method == "POST":
        if any(isinstance(v, tuple) for v in body.values()):
            data, headers["Content-Type"] = _multipart(body)
        else:
            data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    host = url.split("/")[2]
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise _unreachable(host, e, timeout)


def _base(provider):
    spec = PROVIDERS[provider]
    base = spec.get("base") or (connections.get(provider, "url") or "").strip().rstrip("/")
    if not base:
        raise ProviderError(f"Add the {spec['name']} address in Prefs > Automation.", stop=True)
    if not base.startswith(("http://", "https://")):
        base = "http://" + base
    return base if base.endswith("/v1") or spec.get("base") else base + "/v1"


def _key(provider):
    key = connections.get(provider, "api_key")
    if not key and not PROVIDERS[provider].get("keyless"):
        raise ProviderError(f"Add the {PROVIDERS[provider]['name']} API key in Prefs > Automation to read notes.", stop=True)
    return key


def _json_schema(schema):
    """Gemini writes types in capitals; JSON Schema in lower case."""
    if isinstance(schema, dict):
        return {k: (v.lower() if k == "type" and isinstance(v, str) else _json_schema(v)) for k, v in schema.items()}
    return [_json_schema(v) for v in schema] if isinstance(schema, list) else schema


def _openai(route, prompt, audio, mime, schema, fetch, last=True):
    provider, model, name = route["provider"], route["model"], label(route)
    spec, base, key = PROVIDERS[provider], _base(provider), _key(provider)
    send = fetch or openai_http
    kind = need(audio, mime)
    text = prompt + ("\n\nAnswer with one JSON object, nothing else, matching this JSON schema:\n"
                     + json.dumps(_json_schema(schema), separators=(",", ":")))
    content = [{"type": "text", "text": text}]
    if kind == "voice" and spec.get("stt"):
        url = f"{base}/audio/transcriptions"
        sent = json.dumps({"url": url, "model": spec["stt"], "file": f"<{len(audio) // 1024 + 1} KB of {mime}>"}, indent=2)
        try:
            status, said = send(url, {"model": spec["stt"], "response_format": "json",
                                      "file": ("note." + (mime or "audio/ogg").split("/")[-1], audio, mime or "audio/ogg")}, key)
        except ProviderError as e:
            e.request = sent
            raise
        _judge(status, said, f"{spec['name']} {spec['stt']}", sent)
        try:
            heard = json.loads(said)["text"]
        except (ValueError, KeyError, TypeError):
            raise ProviderError(f"{spec['name']}'s transcription could not be read.", sent, said)
        content[0]["text"] += f"\n\nThe voice note, transcribed (copy it as transcript): {heard!r}"
    elif kind == "voice":
        content.append({"type": "input_audio", "input_audio": {"data": base64.b64encode(_to_mp3(audio)).decode(), "format": "mp3"}})
    elif kind == "photo":
        content.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{base64.b64encode(audio).decode()}"}})
    elif kind == "pdf":
        content.append({"type": "file", "file": {"filename": "bill.pdf",
                                                 "file_data": f"data:application/pdf;base64,{base64.b64encode(audio).decode()}"}})
    url = f"{base}/chat/completions"
    body = {"model": model, "messages": [{"role": "user", "content": content}], "temperature": 0,
            "response_format": {"type": "json_object"}}

    def ask():
        sent = _sent(url, body, audio, mime)
        try:
            status, reply = send(url, body, key)
        except ProviderError as e:
            e.request = sent
            raise
        return status, reply, sent

    status, reply, sent = ask()
    if status == 400 and "response_format" in reply:
        body.pop("response_format")   # a model that cannot be held to JSON; the prompt asks for it anyway
        status, reply, sent = ask()
    for wait in RETRY_WAITS if last else ():
        if status not in BUSY:
            break
        time.sleep(wait)
        status, reply, sent = ask()
    _judge(status, reply, name, sent)
    try:
        answer = json.loads(reply)["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise ProviderError(f"{name}'s reply could not be read.", sent, reply)
    return {"request": sent, "response": reply, "found": _parse(answer or "", name, sent, reply)}


# ---------- Prefs: the models a provider offers, and Verify ----------

def _gemini_get(url, key):
    req = urllib.request.Request(url, headers={"x-goog-api-key": key})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise ValidationError(f"Could not reach Gemini ({getattr(e, 'reason', e)}).")


def models(provider, get=None):
    """The models a provider offers that can read notes, for the dropdown. Listing is free."""
    if provider not in PROVIDERS:
        raise ValidationError("That is not a provider Budgy knows.")
    spec = PROVIDERS[provider]
    if spec["kind"] == "gemini":
        key = connections.get("gemini", "api_key")
        if not key:
            raise ValidationError("Save the Gemini API key first.")
        status, text = (get or _gemini_get)(GEMINI_MODELS_URL, key)
        if status != 200:
            raise ValidationError(f"Gemini did not accept the key ({status}): {why(text)}")
        out = []
        for m in json.loads(text).get("models", []):
            name = m.get("name", "").removeprefix("models/")
            if ("generateContent" in m.get("supportedGenerationMethods", []) and name.startswith("gemini")
                    and not any(word in name for word in NOT_FOR_NOTES)):
                out.append({"id": name, "label": m.get("displayName") or name})
        out.sort(key=lambda m: (m["id"] != DEFAULT_MODEL, "latest" not in m["id"], m["id"]))
        return {"models": out}
    if not ready(provider):
        raise ValidationError(f"Save the {spec['name']} {'address' if provider == 'local' else 'API key'} first.")
    try:
        base, key = _base(provider), _key(provider)
        status, text = (get or (lambda url, key: openai_http(url, None, key, timeout=30, method="GET")))(f"{base}/models", key)
    except ProviderError as e:
        raise ValidationError(str(e))
    if status != 200:
        raise ValidationError(f"{spec['name']} did not list its models ({status}): {why(text)}")
    out = []
    for m in json.loads(text).get("data", []):
        mid = str(m.get("id") or "")
        if not mid or any(word in mid.lower() for word in NOT_CHAT):
            continue
        if provider == "openrouter":
            # A voice note has to go to OpenRouter as audio, so only models that hear are offered.
            inputs = (m.get("architecture") or {}).get("input_modalities") or []
            if "audio" not in inputs:
                continue
            free = str((m.get("pricing") or {}).get("prompt")) == "0"
            out.append({"id": mid, "label": f"{m.get('name') or mid}{' (free)' if free else ''}"})
        else:
            out.append({"id": mid, "label": mid})
    out.sort(key=lambda m: m["label"].casefold())
    return {"models": out}


CHECK_SCHEMA = {"type": "OBJECT", "properties": {"ok": {"type": "BOOLEAN"}}, "required": ["ok"]}


def check(fetch=None):
    """Verify: each route answers one tiny request (it counts like any other). Nothing is kept."""
    results = []
    for slot, route in routes().items():
        if not route:
            continue
        name = label(route)
        client = _gemini if PROVIDERS[route["provider"]]["kind"] == "gemini" else _openai
        started = datetime.now()
        try:
            client(route, 'Reply with {"ok": true}.', None, None, CHECK_SCHEMA, fetch, last=False)
            took = (datetime.now() - started).total_seconds()
            results.append({"slot": slot, "ok": True, "message": f"{name} answered in {took:.1f} s."})
        except ProviderError as e:
            results.append({"slot": slot, "ok": False, "message": str(e)})
    if not results:
        raise ValidationError("Pick who reads notes first.")
    return {"ok": all(r["ok"] for r in results), "results": results}
