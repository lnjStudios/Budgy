"""Telegram, read as your own account with Telethon, locked to one chat.

A user login can do anything the account can, and Telegram has no per-chat permission,
so the lock is in code. Every request Telethon makes passes through `Guarded._call`,
and `check()` refuses anything that is not on the list. At run time that is: read the
one chat's history, download the media (voice notes, bill photos and PDFs) of messages read from it, and send it a text
message that starts with REPLY_MARK. Logging in (from Prefs, `send_code` / `sign_in` /
`pick_chat`) also allows the sign-in requests and looking up one group by its invite link.
Budgy never lists your chats or contacts, and the session file keeps no one it saw
(`_forget_people`): Telethon would otherwise store every user in a response, phone numbers too.

Telethon is imported only when Telegram is used, so starting Budgy stays quick.
"""

import asyncio
import os
import threading

from . import connections, db
from .db import ValidationError

REPLY_MARK = "🤖 "          # Budgy's replies start with this, and are never read back as notes
MAX_PER_CHECK = 200
BILL_TYPES = ("image/jpeg", "image/png", "image/webp", "application/pdf")   # photos and PDFs of bills
MAX_MEDIA = 20 * 1024 * 1024
LOGIN_HINT = "Log in to Telegram in Prefs > Automation."

# Request names (Telethon TL classes) Budgy may send.
RUNTIME = {
    "GetConfigRequest",            # Telegram's server list, to reach the data centre an account or file lives on
    "GetStateRequest",             # "am I logged in?"
    "GetUsersRequest",             # only yourself (get_me)
    "GetHistoryRequest",           # only the chat
    "GetChatsRequest", "GetChannelsRequest",   # only the chat, to look it up
    "GetFileRequest",              # only media of messages read from the chat
    "ExportAuthorizationRequest",  # only while downloading such media from another data centre
    "SendMessageRequest",          # only to the chat, only text starting with REPLY_MARK
}
LOGIN = RUNTIME | {"SendCodeRequest", "ResendCodeRequest", "SignInRequest", "GetPasswordRequest",
                   "CheckPasswordRequest", "CheckChatInviteRequest"}   # the last: one group, by its link


def peer_key(peer):
    """Telegram's marked id for a peer ("me" for yourself), or None if it is not a peer."""
    name = type(peer).__name__
    if name in ("InputPeerSelf", "InputUserSelf"):
        return "me"
    if name in ("InputPeerUser", "PeerUser", "InputUser"):
        return peer.user_id
    if name in ("InputPeerChat", "PeerChat"):
        return -peer.chat_id
    if name in ("InputPeerChannel", "PeerChannel", "InputChannel"):
        return int(f"-100{peer.channel_id}")
    return None


def check(request, chat, self_id, docs, login=False):
    """Why `request` is refused, or None when it may be sent."""
    name = type(request).__name__
    if name not in (LOGIN if login else RUNTIME):
        return f"{name} is not something Budgy does with Telegram"

    def is_chat(key):
        return chat is not None and key is not None and (key == chat or (chat == "me" and key in ("me", self_id)))

    if name == "GetUsersRequest" and not all(peer_key(u) in ("me", self_id) for u in request.id):
        return "Budgy only looks up your own account"
    if name in ("GetHistoryRequest", "SendMessageRequest") and not is_chat(peer_key(request.peer)):
        return "that is not the chat chosen for Budgy"
    if name == "SendMessageRequest" and not str(request.message or "").startswith(REPLY_MARK):
        return "Budgy only sends its own marked replies"
    if name == "GetChannelsRequest" and not all(is_chat(peer_key(c)) for c in request.id):
        return "that is not the chat chosen for Budgy"
    if name == "GetChatsRequest" and not all(is_chat(-int(i)) for i in request.id):
        return "that is not the chat chosen for Budgy"
    if name == "GetFileRequest" and getattr(request.location, "id", None) not in docs:
        return "that file is not from the chat chosen for Budgy"
    if name == "ExportAuthorizationRequest" and not docs:
        return "nothing is being downloaded"
    return None


# ---------- settings ----------

def session_path():
    """The Telethon session: a full login, kept in data/, never committed. Telethon takes
    the name as is when it already ends in .session."""
    return db.sibling_path(".telegram.session")


def _settings():
    get = lambda field: connections.get("telegram", field)
    return {f: get(f) for f in ("api_id", "api_hash", "chat_id", "chat_hash", "chat_title", "self_id")}


def problem():
    """Why Telegram cannot be read right now, in words for the user; None when it can."""
    s = _settings()
    if not (s["api_id"] and s["api_hash"]):
        return "Add the Telegram API ID and hash in Prefs > Automation."
    if not session_path().exists() or s["chat_id"] is None:
        return LOGIN_HINT
    return None


def _api_id(s):
    try:
        return int(s["api_id"])
    except (TypeError, ValueError):
        raise ValidationError("The Telegram API ID should be a number.")


def _forget_people():
    """Drop every user, group and channel Telethon cached in the session file (a login made before
    0.9 listed all chats and kept 100+ people with their phone numbers). Budgy needs none of them:
    the chat's own address is kept with the settings (`_peer`)."""
    import sqlite3
    if not session_path().exists():
        return
    conn = sqlite3.connect(session_path())
    try:
        with conn:
            conn.execute("DELETE FROM entities")
    except sqlite3.OperationalError:   # a session Telethon has not set up yet
        pass
    finally:
        conn.close()


def _client(s, login=False):
    from telethon import TelegramClient, utils

    class Guarded(TelegramClient):
        async def _on_login(self, user):
            # Telethon would now fetch "everything new" across all chats (GetDifference) to
            # start tracking updates. Budgy never takes updates, so it skips that step.
            self._mb_entity_cache.set_self_user(user.id, user.bot, user.access_hash)
            self._authorized = True
            return user

        async def _call(self, sender, request, ordered=False, flood_sleep_threshold=None):
            for r in request if isinstance(request, list) else [request]:
                await r.resolve(self, utils)
                why = check(r, self.budgy_chat, self.budgy_self, self.budgy_docs, login)
                if why:
                    raise ValidationError(f"Refused to send to Telegram: {why}.")
            result = await super()._call(sender, request, ordered=ordered, flood_sleep_threshold=flood_sleep_threshold)
            # Media in the chat's messages becomes downloadable; nothing else does.
            if type(request).__name__ == "GetHistoryRequest":
                for m in getattr(result, "messages", []):
                    media = getattr(m, "media", None)
                    for item in (getattr(media, "document", None), getattr(media, "photo", None)):
                        if item is not None:
                            self.budgy_docs.add(item.id)
            return result

    _forget_people()
    client = Guarded(str(session_path()), _api_id(s), s["api_hash"], receive_updates=False)
    client.session.save_entities = False   # and nothing new is kept
    client.budgy_chat = s["chat_id"]
    client.budgy_self = s["self_id"]
    client.budgy_docs = set()
    return client


# ---------- one exchange with the chat ----------

def exchange(min_id, answer):
    """Read the chat's messages after `min_id`, oldest first, then send the replies that
    `answer(messages)` returns. Returns (messages, ids of the replies sent).

    Each message: message_id, sent_at (local time), sender (a name to show), sender_key ("me" for
    your own messages, else the sender's Telegram user id, which a person can be linked to), bot, text
    (a caption, for media), media (bytes of a voice note, or of a bill's photo or PDF; else None), mime.
    """
    why = problem()
    if why:
        raise ValidationError(why)
    return _run(_exchange(_settings(), min_id, answer), wait=120)


def _peer(s):
    """The chat as Telegram addresses it, from the settings alone: Saved Messages, a basic group
    (its id is enough) or a supergroup (id and the access hash saved when it was picked)."""
    from telethon import types, utils
    if s["chat_id"] == "me":
        return types.InputPeerSelf()
    real, kind = utils.resolve_id(int(s["chat_id"]))
    if kind is types.PeerChannel:
        if not s["chat_hash"]:
            raise ValidationError(f"Pick the chat again (paste the group's invite link). {LOGIN_HINT}")
        return types.InputPeerChannel(real, int(s["chat_hash"]))
    return types.InputPeerChat(real)


def media_mime(m):
    """The type of the media attached to message `m` worth keeping (a voice note, audio, or a bill's
    photo or PDF), else None. Judged on `m.media` itself: Telethon's `m.photo` also answers for a
    group's new photo (a service message) and a link's preview, which are not attached media and
    which the guard rightly refuses to download."""
    from telethon import types
    media = getattr(m, "media", None)
    if isinstance(media, types.MessageMediaPhoto) and isinstance(media.photo, types.Photo):
        return "image/jpeg"
    if isinstance(media, types.MessageMediaDocument) and isinstance(media.document, types.Document):
        if m.voice or m.audio or media.document.mime_type in BILL_TYPES:
            return media.document.mime_type
    return None


async def _exchange(s, min_id, answer):
    from telethon import types

    client = _client(s)
    await client.connect()
    try:
        if not await client.is_user_authorized():
            raise ValidationError(f"Telegram is not logged in. {LOGIN_HINT}")
        peer = _peer(s)
        messages = []
        async for m in client.iter_messages(peer, min_id=min_id, reverse=True, limit=MAX_PER_CHECK):
            text = m.message or ""
            if text.startswith(REPLY_MARK):
                continue
            mime = media_mime(m)
            wanted = mime and (m.file.size or 0) <= MAX_MEDIA
            media = await client.download_media(m, file=bytes) if wanted else None
            messages.append({
                "message_id": m.id,
                "sent_at": m.date.astimezone().replace(tzinfo=None).isoformat(timespec="seconds"),
                "sender": "You" if m.out else (getattr(m.sender, "first_name", None) or "Someone"),
                "sender_key": "me" if m.out else (str(m.sender_id) if m.sender_id else None),
                "bot": bool(getattr(m.sender, "bot", False)),   # the household's bot, posting for a phone
                "text": text, "media": media, "mime": mime if media is not None else None,
            })
        sent = []
        for reply in answer(messages):
            sent.append((await client.send_message(peer, REPLY_MARK + reply)).id)
        return messages, sent
    finally:
        await client.disconnect()


# ---------- logging in, from Prefs ----------

def phone_number(typed):
    """Telegram wants the country code; a bare 10-digit number is taken as Indian."""
    digits = "".join(ch for ch in typed if ch.isdigit())
    if typed.strip().startswith("+"):
        return "+" + digits
    if len(digits) == 10:
        return "+91" + digits
    if len(digits) == 12 and digits.startswith("91"):
        return "+" + digits
    return "+" + digits.lstrip("0")


# Where Telegram says it sent the code, in words.
CODE_SENT_TO = {"SentCodeTypeApp": "in the Telegram app, as a message from \"Telegram\"",
                "SentCodeTypeSms": "by SMS", "SentCodeTypeCall": "by a phone call",
                "SentCodeTypeFlashCall": "by a missed call", "SentCodeTypeEmailCode": "by email",
                "SentCodeTypeFragmentSms": "by SMS through Fragment"}


# One login at a time, from Prefs: phone, then the code Telegram sends (and the two-step password
# if the account has one), then the chat. Each step is its own request; what Telegram needs to
# link them (the phone and its code hash) is kept here, the login itself in the session file.
_login = {}
_session = threading.Lock()   # one Telethon client on the session file at a time


def _run(coro, wait=30):
    if not _session.acquire(timeout=wait):
        coro.close()
        raise ValidationError("Budgy is reading the Telegram chat right now. Try again in a moment.")
    try:
        return asyncio.run(coro)
    finally:
        _session.release()


def _keys():
    s = _settings()
    if not (s["api_id"] and s["api_hash"]):
        raise ValidationError("Save the Telegram API ID and hash first.")
    return s


def logged_in():
    """Logged in and a chat picked, so the chat can be read."""
    return session_path().exists() and _settings()["chat_id"] is not None


async def _connected(s, step):
    client = _client({**s, "chat_id": None}, login=True)
    await client.connect()
    try:
        return await step(client)
    except ValidationError:
        raise
    except Exception as exc:   # Telegram's own errors read well enough; a traceback does not
        raise ValidationError(f"Telegram said: {exc}")
    finally:
        await client.disconnect()
        if session_path().exists():
            os.chmod(session_path(), 0o600)


async def _signed_in(client):
    me = await client.get_me()
    connections.put("telegram", self_id=me.id)
    _login.clear()
    return {"step": "chat", "name": me.first_name}


def send_code(data):
    """Step 1: send the login code to `phone` (again, with `again`). Already logged in: straight to the chat."""
    from telethon import errors
    s = _keys()
    data = db.as_object(data)
    again = bool(data.get("again")) and _login.get("phone")
    phone = _login["phone"] if again else phone_number(str(data.get("phone") or ""))
    if len(phone) < 9:
        raise ValidationError("Type your phone number, like 98765 43210.")

    async def step(client):
        if await client.is_user_authorized():
            return await _signed_in(client)
        if again:
            client._phone_code_hash[phone] = _login["hash"]   # Telethon then asks Telegram to resend it
        try:
            sent = await client.send_code_request(phone)
        except errors.PhoneNumberInvalidError:
            raise ValidationError("Telegram does not know that number. Check it, with the country code if not Indian.")
        except errors.FloodWaitError as exc:
            raise ValidationError(f"Telegram wants a break: try again in {exc.seconds // 60 + 1} minutes.")
        _login.clear()
        _login.update(phone=phone, hash=sent.phone_code_hash)
        return {"step": "code", "phone": phone, "sent_to": CODE_SENT_TO.get(type(sent.type).__name__, "to your Telegram")}

    return _run(_connected(s, step))


def sign_in(data):
    """Step 2: the code, or (when Telegram asks for it) the two-step password."""
    from telethon import errors
    s = _keys()
    data = db.as_object(data)
    code, password = str(data.get("code") or "").strip(), str(data.get("password") or "")
    if not _login.get("phone"):
        raise ValidationError("Start again: Budgy restarted since the code was sent.")
    if not (code or password):
        raise ValidationError("Type the code Telegram sent." if "code" in data else "Type your two-step password.")

    async def step(client):
        try:
            if password:
                await client.sign_in(password=password)
            else:
                await client.sign_in(_login["phone"], code.replace(" ", ""), phone_code_hash=_login["hash"])
        except errors.SessionPasswordNeededError:
            return {"step": "password"}
        except errors.PhoneCodeInvalidError:
            raise ValidationError("That code is not right. Check it, or send a new one.")
        except errors.PhoneCodeExpiredError:
            raise ValidationError("That code has expired. Send a new one.")
        except errors.PasswordHashInvalidError:
            raise ValidationError("That password is not right.")
        return await _signed_in(client)

    return _run(_connected(s, step))


def invite_hash(link):
    """The hash in a group's invite link (t.me/+…, t.me/joinchat/…), or a ValidationError."""
    from telethon import utils
    found, is_invite = utils.parse_username(str(link or "").strip())
    if not (found and is_invite):
        raise ValidationError("Paste the group's invite link, like https://t.me/+AbCd… "
                              "(in Telegram: the group's name > Invite link).")
    return found


def pick_chat(data):
    """Step 3: fix the one chat Budgy may read and reply in: Saved Messages (`chat` "me"), or a group
    you are in, looked up by its invite link alone, so no list of your chats is ever asked for."""
    s = _keys()
    data = db.as_object(data)
    if not session_path().exists() or s["self_id"] is None:
        raise ValidationError("Log in to Telegram first.")
    if data.get("chat") == "me":
        connections.put("telegram", chat_id="me", chat_hash=None, chat_title="Saved Messages")
        return {"chat_title": "Saved Messages", "message": "Budgy reads and replies in your Saved Messages and nothing else."}
    link = invite_hash(data.get("link"))

    async def step(client):
        from telethon import functions, types, utils
        if not await client.is_user_authorized():
            raise ValidationError("Telegram is not logged in any more. Log in again.")
        found = await client(functions.messages.CheckChatInviteRequest(link))
        if not isinstance(found, types.ChatInviteAlready):
            raise ValidationError("You are not in that group yet. Join it in Telegram first, or check the link.")
        chat = found.chat
        if isinstance(chat, types.Channel) and not chat.megagroup:
            raise ValidationError("That link is to a channel. Budgy needs a group (or Saved Messages).")
        return utils.get_peer_id(chat), getattr(chat, "access_hash", None), chat.title

    chat_id, chat_hash, title = _run(_connected(s, step))
    connections.put("telegram", chat_id=chat_id, chat_hash=str(chat_hash) if chat_hash else None, chat_title=title)
    return {"chat_title": title, "message": f"Budgy reads and replies in \"{title}\" and nothing else."}
