"""Keys for outside services, shared by the whole household.

They are kept in a file beside the database (data/budgy.secrets.json, readable only
by you), not in the database, so copying budgy.db as a backup never carries keys.
A secret can be saved or replaced through the app but is never sent back to it:
the app only learns whether one is set.
"""

import json
import os

from . import db
from .db import ValidationError

# What each connection needs. `secret` fields are write-only; `one_of`: at least one of these must be set.
# `group` places it in Prefs: under General > Automation the chat, the models that read notes and the phone
# form's bot; investments under Wealth.
CONNECTIONS = {
    "gemini": {
        "name": "Gemini",
        "group": "ai",
        "used_for": "Google's models: hear voice notes and read bills in one go. The free tier is enough. Also reads bond files.",
        "fields": [
            {"name": "api_key", "label": "API key", "secret": True},
        ],
        "help": {
            "steps": [
                "Open Google AI Studio and sign in with your Google account.",
                "Choose Create API key. If it asks for a project, let it create one.",
                "Copy the key and paste it here. The free tier is enough for voice notes.",
                "Pick Gemini and a model under Who reads notes, then press Verify.",
            ],
            "links": [
                {"label": "Google AI Studio: API keys", "url": "https://aistudio.google.com/apikey"},
                {"label": "Gemini API quickstart", "url": "https://ai.google.dev/gemini-api/docs/quickstart"},
            ],
        },
    },
    "groq": {
        "name": "Groq",
        "group": "ai",
        "used_for": "Very fast and free to start: Whisper writes the voice note down, then a Llama or Qwen model reads it. No PDFs.",
        "fields": [
            {"name": "api_key", "label": "API key", "secret": True},
        ],
        "help": {
            "steps": [
                "Open the Groq console and sign in (Google or email).",
                "Open API Keys and choose Create API Key. Copy it and paste it here.",
                "Pick Groq and a model under Who reads notes, best as the fallback. For bill photos pick a model that sees images (Llama 4 Scout or Maverick).",
                "Voice notes are written down by whisper-large-v3-turbo first, so any chat model can read them.",
            ],
            "links": [
                {"label": "Groq console: API keys", "url": "https://console.groq.com/keys"},
                {"label": "Groq models and limits", "url": "https://console.groq.com/docs/models"},
            ],
        },
    },
    "openrouter": {
        "name": "OpenRouter",
        "group": "ai",
        "used_for": "One key for many providers' models. Only models that take audio are offered, since notes are sent as sound.",
        "fields": [
            {"name": "api_key", "label": "API key", "secret": True},
        ],
        "help": {
            "steps": [
                "Open OpenRouter and sign in.",
                "Open Keys and choose Create Key. Copy it and paste it here.",
                "Most models that hear audio are paid; add a few dollars of credit, or pick one marked free.",
                "Pick OpenRouter and a model under Who reads notes.",
            ],
            "links": [
                {"label": "OpenRouter: keys", "url": "https://openrouter.ai/keys"},
                {"label": "Models that take audio", "url": "https://openrouter.ai/models?input_modalities=audio"},
            ],
        },
    },
    "local": {
        "name": "Local server",
        "group": "ai",
        "used_for": "A model on this computer behind an OpenAI-style server (llama.cpp's llama-server). Nothing leaves the laptop.",
        "fields": [
            {"name": "url", "label": "Address", "secret": False, "hint": "Like http://127.0.0.1:8080"},
            {"name": "api_key", "label": "API key", "secret": True, "optional": True, "hint": "Only if the server was started with --api-key"},
        ],
        "help": {
            "steps": [
                "Start llama-server with a model that hears audio, with its --mmproj file (Voxtral or Qwen2.5-Omni, say), for example on port 8080.",
                "Save its address here, like http://127.0.0.1:8080.",
                "Pick Local server and the model under Who reads notes. Voice notes are sent as MP3, which needs ffmpeg.",
                "Bills as PDF cannot be read locally; photos can, with a model that sees images.",
            ],
            "links": [
                {"label": "llama.cpp server", "url": "https://github.com/ggml-org/llama.cpp/tree/master/tools/server"},
                {"label": "llama.cpp multimodal models", "url": "https://github.com/ggml-org/llama.cpp/blob/master/docs/multimodal.md"},
            ],
        },
    },
    "kite": {
        "name": "Zerodha Kite",
        "group": "investments",
        "used_for": "Reads your stock and mutual fund holdings into Wealth.",
        "fields": [
            {"name": "api_key", "label": "API key", "secret": False},
            {"name": "api_secret", "label": "API secret", "secret": True},
        ],
        "help": {
            "steps": [
                "Open the Kite Connect developer console and sign up with your Zerodha details.",
                "Create an app of the Personal type; it is free and reads your own account.",
                "Set its redirect URL to http://127.0.0.1:8765/kite/callback (use 8766 to try it in the demo).",
                "Copy the API key and API secret from the app's page and save them here.",
                "Press Verify beside Kite to log in and check the connection, then use Sync from Kite in Wealth.",
                "Kite asks you to log in once a day; its login lapses around 6 AM. Budgy only reads holdings, never orders.",
            ],
            "links": [
                {"label": "Kite Connect developer console", "url": "https://developers.kite.trade/"},
                {"label": "Kite Connect documentation", "url": "https://kite.trade/docs/connect/v3/"},
            ],
        },
    },
    "groww": {
        "name": "Groww",
        "group": "investments",
        "used_for": "Reads your stock holdings into Wealth (not mutual funds: Groww's API does not offer them).",
        "fields": [
            {"name": "api_key", "label": "API key", "secret": True},
            {"name": "totp_secret", "label": "TOTP secret", "secret": True, "optional": True,
             "hint": "The text under the QR code when you make a TOTP key. Budgy then logs in by itself"},
            {"name": "api_secret", "label": "API secret", "secret": True, "optional": True,
             "hint": "Instead of TOTP: Groww then wants the key approved on its API keys page each day"},
        ],
        "one_of": ["totp_secret", "api_secret"],
        "help": {
            "steps": [
                "Groww's Trade API needs a Trading API subscription (paid, about ₹499 a month). Buy it from the Groww API page.",
                "On groww.in open Profile > Settings > Trading APIs (the API keys page).",
                "Best: make a TOTP key. Copy the API key, and the TOTP secret (the text under its QR code), and save both here.",
                "Or make a key with a secret and save the API key and API secret. Groww then wants that key approved on the same page each day.",
                "Press Verify beside Groww to check it, then use Sync from Groww in Wealth.",
                "Only stocks are read: Groww's API does not cover mutual funds, so type those in Wealth. Budgy only reads, never orders.",
                "Built from Groww's documentation and not yet tried against a live account; if Verify fails, the message says what Groww answered.",
            ],
            "links": [
                {"label": "Groww Trade API documentation", "url": "https://groww.in/trade-api/docs/curl"},
                {"label": "Groww: API trading", "url": "https://groww.in/trade-api"},
            ],
        },
    },
    "bot": {
        "name": "Telegram bot",
        "group": "phone",
        "used_for": "The bot the phone forms post through.",
        "fields": [
            {"name": "token", "label": "Bot token", "secret": True, "hint": "From BotFather, like 1234567890:AAH…"},
        ],
        "help": {
            "steps": [
                "In Telegram open @BotFather, send /newbot and give it a name and a username ending in bot.",
                "BotFather answers with the token (digits, a colon, then a long string). Copy it and paste it here.",
                "Add the bot to the group Budgy reads. It needs no admin rights.",
                "Sync each phone (Sync to phone below); the token travels inside the form.",
                "Anyone with the token can post as the bot. If it leaks, send /revoke to BotFather, save the new one here and sync the phones again.",
            ],
            "links": [
                {"label": "BotFather", "url": "https://t.me/BotFather"},
                {"label": "Telegram: bots", "url": "https://core.telegram.org/bots/features#botfather"},
            ],
        },
    },
    "telegram": {
        "name": "Telegram",
        "group": "chat",
        "used_for": "The chat where you drop voice notes, read with your own account. Budgy is locked to that one chat: it reads it and posts replies there, nothing else.",
        "fields": [
            {"name": "api_id", "label": "API ID", "secret": False, "hint": "From my.telegram.org, under API development tools"},
            {"name": "api_hash", "label": "API hash", "secret": True},
        ],
        "help": {
            "steps": [
                "Open my.telegram.org and log in with your phone number. The code arrives in the Telegram app, not by SMS.",
                "Choose API development tools and fill the short form. Any app title and short name will do.",
                "Copy the api_id (a number) and the api_hash (a long string) from the page it shows, and save them here.",
                "Press Log in beside Telegram and add your phone number; then type the code Telegram sends (and your two-step password, if you have one).",
                "Pick the chat: Saved Messages, or a group (just you, or with your partner so they can ask for reports). For a group, make it in Telegram first and paste its invite link (the group's name > Invite link). Budgy looks up only that group, never your chats or contacts.",
                "To switch chats later, press Change beside Telegram.",
                "While Budgy runs it checks the chat every few minutes; Spend > Review has a Sync button.",
                "The login shows in Telegram under Settings > Devices, where you can end it any time.",
            ],
            "links": [
                {"label": "my.telegram.org", "url": "https://my.telegram.org"},
                {"label": "Telegram: getting an api_id", "url": "https://core.telegram.org/api/obtaining_api_id"},
            ],
        },
    },
}


def path():
    return db.sibling_path(".secrets.json")


def _load():
    try:
        return json.loads(path().read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _store(data):
    target = path()
    target.parent.mkdir(parents=True, exist_ok=True)
    # Create with owner-only permissions from the start, never world-readable in between.
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=2)
    os.chmod(target, 0o600)


def get(key, field):
    """For the pipelines that use a connection. Never route this to the browser."""
    return _load().get(key, {}).get(field)


def put(key, **values):
    """Store values a pipeline needs to remember (a day's access token, say). Never sent to the browser."""
    saved = _load()
    saved[key] = {**saved.get(key, {}), **values}
    _store(saved)


def status(_conn=None):
    saved = _load()
    out = []
    for key, spec in CONNECTIONS.items():
        mine = saved.get(key, {})
        fields = []
        for f in spec["fields"]:
            value = mine.get(f["name"])
            fields.append({**f, "set": bool(value), "value": None if f["secret"] else (value or "")})
        out.append({"key": key, "name": spec["name"], "group": spec["group"], "used_for": spec["used_for"], "fields": fields,
                    "help": spec["help"],
                    # A broker syncs into one person's holdings (None: the first person).
                    **({"person_id": mine.get("person_id")} if spec["group"] == "investments" else {}),
                    # Telegram: logged in, and the chat picked then.
                    **({"chat_title": mine.get("chat_title") if _telegram_ready() else None} if key == "telegram" else {}),
                    "ready": all(f["set"] for f in fields if not f.get("optional"))
                    and (not spec.get("one_of") or any(mine.get(name) for name in spec["one_of"]))})
    return out


def _telegram_ready():
    from . import telegram
    return telegram.logged_in()


def save(_conn, key, data):
    """Set the fields that were filled in. An empty secret keeps what is already saved."""
    spec = CONNECTIONS.get(key)
    if not spec:
        return None
    data = db.as_object(data)
    saved = _load()
    mine = dict(saved.get(key, {}))
    for f in spec["fields"]:
        value = str(data.get(f["name"]) or "").strip()
        if len(value) > 300:
            raise ValidationError(f"That {f['label']} is too long.")
        if value:
            mine[f["name"]] = value
        elif not f["secret"]:
            mine.pop(f["name"], None)
    saved[key] = mine
    _store(saved)
    return {"key": key, "saved": True}


def clear(_conn, key):
    saved = _load()
    if key not in CONNECTIONS:
        return False
    saved.pop(key, None)
    _store(saved)
    if key == "telegram":
        # Removing the details logs Budgy out too.
        from . import telegram
        telegram.session_path().unlink(missing_ok=True)
        telegram._login.clear()
    return True
