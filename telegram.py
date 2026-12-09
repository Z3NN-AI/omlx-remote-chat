"""Telegram bot: talk to the app from the phone, with all its tools, while the app is open.

Python long-polls the Telegram Bot API and only takes messages from the allowed users (anyone else is told their
ID, so the owner can add it in Settings). Voice notes are transcribed here with Cohere Transcribe 2.0; photos and
documents are downloaded. Each message waits in an inbox until the window takes it (/local/telegram/inbox),
answers it like a chat message and sends the answer back (/local/telegram/send), with the charts and files made.
While a message is being answered, the chat shows "typing…".
"""
import base64
import mimetypes
import threading
import time
from pathlib import Path

import httpx

import asr

API = "https://api.telegram.org"
MAX_TEXT = 4000            # Telegram's limit is 4096 characters per message
MAX_FILE = 20 * 1024 * 1024   # bots can only download files up to 20 MB
DOC_TYPES = {".pdf", ".docx", ".pptx", ".txt", ".md", ".csv", ".json"}
MAX_SEND = 50 * 1024 * 1024   # and upload files up to 50 MB
VIDEO = {".mp4", ".mov", ".m4v"}                          # played in the chat
AUDIO = {".m4a", ".mp3", ".ogg", ".oga", ".wav", ".flac"}  # with Telegram's audio player
PAGES = {".html", ".htm"}   # sent as images: Telegram warns that opening an HTML file can reveal your IP address
_s = {"token": None, "users": set(), "groups": False, "gen": 0, "bot": None, "error": None, "told": set()}
_inbox = []
_typing = set()   # chats waiting for an answer
_lock = threading.Lock()


def configure(token, users, groups=False):
    """(Re)start the bot with this token and these allowed user IDs; no token stops it. In groups it answers only
    if `groups` (everyone in the group would see the answers and the files)."""
    with _lock:
        _s["gen"] += 1
        _s.update(token=token or None, users={int(u) for u in users or [] if str(u).strip().lstrip("-").isdigit()},
                  groups=bool(groups), bot=None, error=None)
        _inbox.clear()
        _typing.clear()
        gen = _s["gen"]
    if token:
        threading.Thread(target=_poll, args=(token, gen), daemon=True).start()
        threading.Thread(target=_keep_typing, args=(token, gen), daemon=True).start()


def status():
    return {"enabled": bool(_s["token"]), "bot": _s["bot"], "error": _s["error"], "users": sorted(_s["users"])}


def inbox():
    """The messages waiting for an answer (each is taken once)."""
    with _lock:
        out = list(_inbox)
        _inbox.clear()
    return out


def _call(client, token, method, **kw):
    r = client.post(f"{API}/bot{token}/{method}", **kw)
    d = r.json()
    if not d.get("ok"):
        raise RuntimeError(d.get("description") or f"Telegram: HTTP {r.status_code}")
    return d["result"]


def _poll(token, gen):
    offset = None
    with httpx.Client(timeout=httpx.Timeout(10.0, read=40.0)) as client:
        while _s["gen"] == gen:
            try:
                if not _s["bot"]:
                    _s["bot"] = _call(client, token, "getMe").get("username")
                updates = _call(client, token, "getUpdates", json={"timeout": 30, "offset": offset,
                                                                   "allowed_updates": ["message"]})
                _s["error"] = None
            except (httpx.HTTPError, RuntimeError, ValueError) as e:
                _s["error"] = str(e)
                time.sleep(5)
                continue
            for u in updates:
                offset = u["update_id"] + 1
                if _s["gen"] != gen:
                    return
                if u.get("message"):
                    try:
                        _take(client, token, u["message"])
                    except (httpx.HTTPError, RuntimeError, ValueError, OSError) as e:
                        try:
                            _send_text(client, token, u["message"]["chat"]["id"], f"⚠️ {e}")
                        except (httpx.HTTPError, RuntimeError, ValueError):
                            pass


def _take(client, token, msg):
    user, chat = (msg.get("from") or {}).get("id"), msg["chat"]["id"]
    private = msg["chat"].get("type") == "private"
    if user in _s["users"] and not private and not _s["groups"]:
        if ("group", chat) not in _s["told"]:   # once per group, and in private: not a word in the group
            _s["told"].add(("group", chat))
            try:
                _send_text(client, token, user, f"Me has escrito en «{msg['chat'].get('title') or 'un grupo'}», pero "
                                                 f"no contesto en grupos: allí todos verían las respuestas y tus "
                                                 f"archivos. Para permitirlo: en la app, Ajustes › Telegram › "
                                                 f"«Contestar también en grupos».")
            except RuntimeError:   # the user never opened a private chat with the bot
                pass
        return
    if user not in _s["users"]:
        if private and user not in _s["told"]:   # once, and never in a group: the owner needs their ID to allow it
            _s["told"].add(user)
            _send_text(client, token, chat, f"This bot is private. Your Telegram ID is {user}: add it in the app, "
                                             f"Settings › Telegram, to talk to it.\n\nEste bot es privado. Tu ID de "
                                             f"Telegram es {user}: añádelo en la app, en Ajustes › Telegram.")
        return
    text, files = (msg.get("text") or msg.get("caption") or "").strip(), []
    voice = msg.get("voice") or msg.get("audio")
    if voice:
        _call(client, token, "sendChatAction", json={"chat_id": chat, "action": "typing"})
        data, name = _download(client, token, voice, "voice.ogg")
        heard = _transcribe(data, Path(name).suffix or ".ogg")
        if not heard:
            return _send_text(client, token, chat, "🎙️ No se ha entendido nada en el audio.")
        _send_text(client, token, chat, f"🎙️ {heard}")
        text = f"{text}\n\n{heard}".strip()
    if msg.get("photo"):
        data, _ = _download(client, token, msg["photo"][-1], "photo.jpg")   # the largest size
        files.append(_file("photo.jpg", "image/jpeg", data))
    if msg.get("document"):
        doc = msg["document"]
        name = doc.get("file_name") or "file"
        kind = doc.get("mime_type") or mimetypes.guess_type(name)[0] or ""
        if not (kind.startswith("image/") or Path(name).suffix.lower() in DOC_TYPES):
            return _send_text(client, token, chat, f"⚠️ No sé leer «{name}»: mándame una foto, un PDF, un Word, "
                                                   f"un PowerPoint o un texto.")
        data, _ = _download(client, token, doc, name)
        files.append(_file(name, kind or "application/octet-stream", data))
    if not text and not files:
        return
    with _lock:
        _inbox.append({"chat": chat, "text": text, "files": files})
        _typing.add(chat)


def _file(name, kind, data):
    return {"name": name, "type": kind, "size": len(data),
            "data": f"data:{kind};base64,{base64.b64encode(data).decode()}"}


def _download(client, token, obj, name):
    if (obj.get("file_size") or 0) > MAX_FILE:
        raise RuntimeError(f"«{name}» pesa más de 20 MB, el máximo que un bot puede descargar.")
    path = _call(client, token, "getFile", json={"file_id": obj["file_id"]})["file_path"]
    r = client.get(f"{API}/file/bot{token}/{path}")
    r.raise_for_status()
    return r.content, Path(path).name or name


def _transcribe(data, suffix):
    import tempfile
    if not asr.available():
        raise RuntimeError("las notas de voz necesitan Transcribe 2.0 (Mac con Apple silicon)")
    with tempfile.TemporaryDirectory(prefix="omlx-tg-") as d:
        f = Path(d) / f"voice{suffix}"
        f.write_bytes(data)
        return asr.transcribe(f, None)["text"].strip()


def _keep_typing(token, gen):
    """Telegram shows "typing…" for 5 s: repeat it while a chat waits for its answer."""
    with httpx.Client(timeout=10.0) as client:
        while _s["gen"] == gen:
            for chat in list(_typing):
                try:
                    _call(client, token, "sendChatAction", json={"chat_id": chat, "action": "typing"})
                except (httpx.HTTPError, RuntimeError, ValueError):
                    pass
            time.sleep(4)


def _send_text(client, token, chat, text):
    text = text.strip() or "…"
    for i in range(0, len(text), MAX_TEXT):
        _call(client, token, "sendMessage", json={"chat_id": chat, "text": text[i:i + MAX_TEXT],
                                                  "link_preview_options": {"is_disabled": True}})


def send(chat, text, photos=(), docs=()):
    """Answer a chat: the text, then the images (as photos) and the files: web pages as images, videos and audio
    with Telegram's players, the rest as documents."""
    _typing.discard(chat)
    token = _s["token"]
    if not token:
        raise RuntimeError("the Telegram bot is not set up")
    photos, files = list(photos), []
    for p in map(Path, docs):
        if p.suffix.lower() in PAGES:
            try:
                import snapshot
                photos += snapshot.to_png(p)
                continue
            except Exception:   # noqa: BLE001 - it could not be drawn: the page itself, then
                pass
        files.append(p)
    with httpx.Client(timeout=httpx.Timeout(30.0, read=300.0, write=300.0)) as client:
        _send_text(client, token, chat, text)
        for p in photos:
            with open(p, "rb") as f:
                _call(client, token, "sendPhoto", data={"chat_id": chat}, files={"photo": (Path(p).name, f)})
        for p in files:
            ext = p.suffix.lower()
            if p.stat().st_size > MAX_SEND:
                _send_text(client, token, chat, f"⚠️ «{p.name}» pesa {p.stat().st_size / 1e6:.0f} MB: Telegram solo "
                                                f"deja a los bots enviar hasta 50 MB. Está en tu espacio de trabajo.")
                continue
            method, field = ("sendVideo", "video") if ext in VIDEO else ("sendAudio", "audio") if ext in AUDIO \
                else ("sendDocument", "document")
            with open(p, "rb") as f:
                _call(client, token, method, data={"chat_id": chat, **({"supports_streaming": "true"} if ext in VIDEO else {})},
                      files={field: (p.name, f)})


def notify(text):
    """A message to every allowed user (the results of scheduled tasks)."""
    for user in _s["users"]:
        send(user, text)
