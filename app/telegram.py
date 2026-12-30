"""The Telegram bot: forwards errors, questions and answers of the runs, and controls tasks and sessions.

Long polling (getUpdates), so the server needs no public address. The bot obeys exactly one person: the chat whose
id is in .env or that was linked with a one-time code from Settings, and only in a private chat with the bot.
Outgoing notifications wait in the database until Telegram accepts them, so a deploy or a network failure
doesn't lose a question.
"""
from __future__ import annotations

import asyncio
import contextlib
import hmac
import http.client
import json
import logging
import re
import secrets
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from .config import Config
from .db import Database, Settings, iso_from_ts, utcnow
from .events import Activity, Broker
from .i18n import translate, tr
from .proposals import BLOCK_RE as PROPOSALS_RE
from .questions import strip as strip_question
from .schedule import inside_now
from .uploads import MAX_FILES, UploadError

log = logging.getLogger("nightshift.telegram")

TOKEN_RE = re.compile(r"^\d{5,20}:[A-Za-z0-9_-]{30,100}$")
TEXT_LIMIT = 3900          # Telegram's own limit is 4096 UTF-16 units
MAX_PARTS = 3              # messages one long answer may take
SPLIT_LENGTH = 3500        # a message this long is probably one part of a longer text the app has cut
PAIR_TTL = 3600
OUTBOX_TTL = 2 * 86400
DRAFTS = 20
FILE_LIMIT = 20 * 1024 * 1024       # the Bot API doesn't give bots larger files
ALBUM_WAIT = 1.0                    # an album arrives as separate messages, one right after another
# The bot speaks the interface language (tr() on use); the command menu is registered in both languages.
VOICE_REFUSAL = ("I don't transcribe voice messages yet: a good speech recognition model wouldn't fit in the server's "
                 "memory. Dictate the text with the microphone of your phone keyboard: it arrives as a normal message.")

COMMANDS = [
    ("new", "New session with Claude"), ("task", "New task for the queue"),
    ("ask", "A question about a project: Claude only reads and answers"), ("tasks", "Tasks: running, waiting, failed"),
    ("sessions", "Recent sessions"), ("status", "Queue and limits"), ("pause", "Pause the queue"),
    ("resume", "Resume the queue"), ("pausedevice", "Pause a machine: the server or a device"),
    ("resumedevice", "Resume a paused machine"), ("cancel", "Cancel the input you started"), ("help", "What the bot can do"),
]
HELP = (
    "I forward errors, questions and answers of Claude from Nightshift and pass your messages to it.\n\n"
    "• Reply to any of my messages about a task: the text goes to the same session.\n"
    "• Write a normal message: I'll ask where to send it.\n"
    "• Photos and documents (up to 20 MB) go along with the caption, an album as one message.\n\n"
)
STATUS = {
    "proposed": "✦ proposed by Claude", "todo": "☐ not done", "queued": "🕒 in the queue", "running": "▶️ running",
    "paused": "⏸ paused", "done": "✅ done", "failed": "❌ failed",
}


def help_text() -> str:
    return tr(HELP) + "\n".join(f"/{name} — {tr(text)}" for name, text in COMMANDS)
WHAT = {"s": "session", "t": "task", "q": "question"}


class TelegramError(Exception):
    def __init__(self, code: int, description: str, retry_after: int = 0):
        super().__init__(description)
        self.code = code                # 0 = Telegram did not answer
        self.retry_after = retry_after


class Refused(Exception):
    """What the owner asked for can't be done; the text goes to the chat."""


def units(text: str) -> int:
    return len(text.encode("utf-16-le", "replace")) // 2


def cut(text: str, limit: int) -> int:
    """How many characters of the text fit into `limit` UTF-16 units."""
    end = min(len(text), limit)
    while units(text[:end]) > limit:
        end -= max(1, (units(text[:end]) - limit) // 2)
    return end


def clip(text: str, limit: int) -> str:
    return text if units(text) <= limit else text[:cut(text, limit - 1)].rstrip() + "…"


def split(text: str, limit: int = TEXT_LIMIT, parts: int = MAX_PARTS) -> list[str]:
    result: list[str] = []
    text = text.strip()
    while text:
        if units(text) <= limit:
            result.append(text)
            break
        if len(result) == parts - 1:
            result.append(clip(text, limit - 60) + "\n\n" + tr("(the rest is in Nightshift)"))
            break
        end = cut(text, limit)
        newline = text.rfind("\n", end // 2, end)
        end = newline if newline > 0 else end
        result.append(text[:end].rstrip())
        text = text[end:].strip()
    return result


def keyboard(rows: list[list[tuple[str, str]]]) -> dict[str, Any]:
    return {"inline_keyboard": [[{"text": clip(label, 60), "callback_data": data} for label, data in row]
                                for row in rows if row]}


class TelegramBot:
    API = "https://api.telegram.org"
    POLL_SECONDS = 25

    def __init__(self, cfg: Config, db: Database, settings: Settings, broker: Broker, activity: Activity):
        self.cfg = cfg
        self.db = db
        self.settings = settings
        self.broker = broker
        self.activity = activity
        self.scheduler: Any = None
        self.uploads: Any = None
        self.actions: Any = None       # the API's own handlers: the bot follows the same rules as the web UI
        self.name: str | None = None
        self.error: str | None = None
        self.connected = False
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop = threading.Event()
        self._sender: asyncio.Task | None = None
        self._wake = asyncio.Event()

    # ------------------------------------------------------------------ settings
    @property
    def token(self) -> str | None:
        return self.cfg.telegram_token or self.settings.internal("telegram_token") or None

    @property
    def chat_id(self) -> str | None:
        return self.cfg.telegram_chat_id or self.settings.internal("telegram_chat") or None

    @property
    def ready(self) -> bool:
        return bool(self.token and self.chat_id)

    def _forget(self, *keys: str) -> None:
        for key in keys:
            self.db.run("DELETE FROM settings WHERE key = ?", ("_" + key,))

    def pair_code(self) -> str:
        raw = json.loads(self.settings.internal("telegram_pair") or "{}")
        if not raw or raw["expires"] < time.time() + 300:
            raw = {"code": secrets.token_urlsafe(12), "expires": time.time() + PAIR_TTL}
            self.settings.set_internal("telegram_pair", json.dumps(raw))
        return raw["code"]

    def payload(self) -> dict[str, Any]:
        token = self.token
        data: dict[str, Any] = {
            "token_set": bool(token), "token_from_env": bool(self.cfg.telegram_token), "bot": self.name,
            "connected": self.connected, "error": self.error, "chat_linked": bool(self.chat_id),
            "chat_from_env": bool(self.cfg.telegram_chat_id), "pair_code": None, "pair_url": None,
        }
        if token and not self.chat_id:
            data["pair_code"] = self.pair_code()
            if self.name:
                data["pair_url"] = f"https://t.me/{self.name}?start={data['pair_code']}"
        return data

    async def connect(self, token: str) -> None:
        """A token typed in Settings: checked with Telegram first, then saved. Another bot means a new link."""
        if self.cfg.telegram_token:
            raise ValueError(tr("The token is set in .env (NIGHTSHIFT_TELEGRAM_TOKEN): change it there"))
        token = token.strip()
        if not TOKEN_RE.match(token):
            raise ValueError(tr("This doesn't look like a bot token: @BotFather sends it as 123456789:ABC…"))
        try:
            me = await asyncio.to_thread(self._call, token, "getMe", {})
        except TelegramError as exc:
            raise ValueError(tr("Telegram did not accept the token") if exc.code in (401, 404)
                             else tr("Telegram did not answer: {error}", error=exc)) from exc
        if token != self.token:
            self._halt()
            self._forget("telegram_chat", "telegram_pair", "telegram_offset", "telegram_state")
            self.db.run("DELETE FROM telegram_messages")
            self.db.run("DELETE FROM telegram_outbox")
            self.settings.set_internal("telegram_token", token)
        if not self.connected:
            self._launch()
        self.name = me.get("username")

    def disconnect(self) -> None:
        self._halt()
        self._forget("telegram_token", "telegram_chat", "telegram_pair", "telegram_state")
        self.db.run("DELETE FROM telegram_messages")
        self.db.run("DELETE FROM telegram_outbox")
        if self.token:      # the token is in .env: keep listening, so another chat can be linked
            self._launch()
        else:
            self._forget("telegram_offset")

    # ------------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        if self.token:
            self._launch()

    def _launch(self) -> None:
        self._halt()
        self._stop = threading.Event()
        self.error = None
        # A daemon thread, not the executor: a long poll must not hold up the service's exit.
        threading.Thread(target=self._poll, args=(self.token, self._stop), daemon=True, name="telegram-poll").start()
        self._sender = asyncio.create_task(self._send_loop(), name="telegram-outbox")

    def _halt(self) -> None:
        self._stop.set()
        self.connected, self.name = False, None
        if self._sender:
            self._sender.cancel()
            self._sender = None

    async def shutdown(self) -> None:
        self._halt()

    # ------------------------------------------------------------------ Bot API
    def _call(self, token: str, method: str, payload: dict[str, Any], timeout: float = 15) -> Any:
        request = urllib.request.Request(f"{self.API}/bot{token}/{method}", method="POST",
                                         data=json.dumps(payload).encode(),
                                         headers={"Content-Type": "application/json"})
        context = ssl.create_default_context() if self.API.startswith("https") else None
        try:
            with urllib.request.urlopen(request, timeout=timeout, context=context) as resp:
                data = json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            try:
                data = json.loads(exc.read())
            except (ValueError, OSError, http.client.HTTPException):
                data = {"error_code": exc.code, "description": f"HTTP {exc.code}"}
        except (OSError, ValueError, http.client.HTTPException) as exc:
            # The address holds the token, so only the kind of the error is shown.
            reason = getattr(exc, "reason", None)
            raise TelegramError(0, tr("no connection to Telegram ({kind})", kind=type(reason or exc).__name__)) from None
        if not isinstance(data, dict) or not data.get("ok"):
            data = data if isinstance(data, dict) else {}
            raise TelegramError(int(data.get("error_code") or 500), str(data.get("description") or tr("Telegram error")),
                                int((data.get("parameters") or {}).get("retry_after") or 0))
        return data.get("result")

    def quiet(self) -> bool:
        """Inside the owner's quiet hours: messages still arrive, only without sound."""
        return inside_now(self.settings.get("telegram_quiet_hours"), self.settings.get("timezone"), time.time())

    async def call(self, method: str, **payload: Any) -> Any:
        token = self.token
        if not token:
            raise TelegramError(0, tr("the bot is disconnected"))
        return await asyncio.to_thread(self._call, token, method, payload)

    def _open_file(self, token: str, path: str) -> Any:
        url = f"{self.API}/file/bot{token}/{urllib.parse.quote(path)}"
        context = ssl.create_default_context() if self.API.startswith("https") else None
        return urllib.request.urlopen(url, timeout=30, context=context)

    async def _download(self, file: dict[str, Any]) -> str:
        """A file of the message goes to uploads/pending; returns its id there."""
        token = self.token or ""

        async def chunks():
            with contextlib.closing(await asyncio.to_thread(self._open_file, token, info["file_path"])) as resp:
                left = resp.length
                while chunk := await asyncio.to_thread(resp.read, 256 * 1024):
                    left = None if left is None else left - len(chunk)
                    yield chunk
                if left:                # read(n) doesn't complain about a connection that broke half-way
                    raise http.client.IncompleteRead(b"", left)

        try:
            info = await self.call("getFile", file_id=file["id"])
            name = file["name"] or info["file_path"].rsplit("/", 1)[-1]
            return (await self.uploads.save(name, chunks()))["id"]
        except UploadError as exc:
            raise Refused(tr("“{name}”: {error}. The message was not sent.", name=file['name'] or tr("file"), error=exc)) from exc
        except TelegramError as exc:
            reason = str(exc)
        except (OSError, KeyError, http.client.HTTPException) as exc:
            # The address holds the token, so only the kind of the error is shown.
            reason = f"HTTP {exc.code}" if isinstance(exc, urllib.error.HTTPError) else type(exc).__name__
        raise Refused(tr("Could not download “{name}” from Telegram ({reason}). The message was not sent: send it again.",
                         name=file['name'] or tr("file"), reason=reason))

    async def _fetch(self, files: list[dict[str, Any]]) -> list[str]:
        ids: list[str] = []
        try:
            for file in files:
                ids.append(await self._download(file))
        except BaseException:
            self._discard(ids)
            raise
        return ids

    def _discard(self, ids: list[str]) -> None:
        for token in ids:
            self.uploads.discard(token)

    # ------------------------------------------------------------------ receiving (its own thread)
    def _poll(self, token: str, stop: threading.Event) -> None:
        pause = 2.0
        greeted = False
        while not stop.is_set():
            try:
                if not greeted:
                    me = self._call(token, "getMe", {})
                    self._call(token, "setMyCommands",
                               {"commands": [{"command": c, "description": d} for c, d in COMMANDS]})
                    self._call(token, "setMyCommands", {"language_code": "ru", "commands": [
                        {"command": c, "description": translate(d, "ru")} for c, d in COMMANDS]})
                    greeted = True
                    self._loop.call_soon_threadsafe(self._on_state, stop, me.get("username"), None)
                offset = int(self.settings.internal("telegram_offset") or 0)
                updates = self._get_updates(token, offset, self.POLL_SECONDS)
                if updates and len((updates[-1].get("message") or {}).get("text") or "") >= SPLIT_LENGTH:
                    updates += self._get_updates(token, updates[-1]["update_id"] + 1, 1)
                updates = self._whole_album(token, updates, stop)
                if not self.connected:
                    self._loop.call_soon_threadsafe(self._on_state, stop, self.name, None)
                pause = 2.0
                if updates and not stop.is_set():
                    asyncio.run_coroutine_threadsafe(self._on_updates(updates, stop), self._loop).result()
            except TelegramError as exc:
                if stop.is_set():
                    return
                fatal = exc.code in (401, 404)
                text = (tr("Telegram doesn't accept the token: get a new one from @BotFather") if fatal else
                        tr("another program already receives this bot's messages: Nightshift needs a bot of its own")
                        if exc.code == 409 else str(exc))
                pause = 300.0 if fatal else max(exc.retry_after, min(pause * 2, 60.0))
                try:
                    self._loop.call_soon_threadsafe(self._on_state, stop, self.name, text)
                except RuntimeError:
                    return
                stop.wait(pause)
            except RuntimeError:            # the event loop is closed: the service is going down
                return
            except Exception:  # noqa: BLE001 - the bot must survive anything
                if stop.is_set():
                    return
                log.exception("telegram polling failed")
                stop.wait(30)

    def _whole_album(self, token: str, updates: list[dict], stop: threading.Event) -> list[dict]:
        """If the batch ends inside an album, wait for the rest of it."""
        for _ in range(MAX_FILES):
            if not updates or not (updates[-1].get("message") or {}).get("media_group_id") or stop.wait(ALBUM_WAIT):
                break
            # From the same place: a higher offset would confirm the first files, and a failure here would lose them.
            known = {u["update_id"]: u for u in updates}
            known.update((u["update_id"], u) for u in self._get_updates(token, updates[0]["update_id"], 0))
            if len(known) == len(updates):
                break
            updates = [known[i] for i in sorted(known)]
        return updates

    def _get_updates(self, token: str, offset: int, wait: int) -> list[dict]:
        return self._call(token, "getUpdates", {"offset": offset, "timeout": wait,
                                                "allowed_updates": ["message", "callback_query"]}, wait + 15)

    def _on_state(self, stop: threading.Event, name: str | None, error: str | None) -> None:
        if stop is not self._stop or stop.is_set():
            return
        if error and error != self.error:
            self.activity.add(f"Telegram: {error}", "warn")
        self.name, self.error, self.connected = name, error, error is None
        if self.connected:
            self._wake.set()

    @staticmethod
    def _join_parts(updates: list[dict]) -> list[dict]:
        """The app cuts a long text into several messages, and an album is a message per file; put them together again.

        The other messages of an album end up in "album" of its first one."""
        result: list[dict] = []
        tail = 0
        for update in updates:
            message, text = update.get("message") or {}, (update.get("message") or {}).get("text")
            last = (result[-1].get("message") or {}) if result else {}
            group = message.get("media_group_id")
            if (group and group == last.get("media_group_id")
                    and (last.get("from") or {}).get("id") == (message.get("from") or {}).get("id")
                    and (last.get("chat") or {}).get("id") == (message.get("chat") or {}).get("id")):
                last.setdefault("album", []).append(message)
                result[-1]["update_id"] = update["update_id"]
            elif (text and tail >= SPLIT_LENGTH and not text.startswith("/") and not message.get("reply_to_message")
                    and (last.get("from") or {}).get("id") == (message.get("from") or {}).get("id")
                    and abs(message.get("date", 0) - last.get("date", 0)) <= 3):
                last["text"] += "\n" + text
                result[-1]["update_id"] = update["update_id"]
            else:
                result.append(update)
            tail = len(text or "")
        return result

    async def _on_updates(self, updates: list[dict], stop: threading.Event) -> None:
        for update in self._join_parts(updates):
            if stop.is_set():
                return
            # Marked as read first: a crash must not start the same session twice.
            self.settings.set_internal("telegram_offset", str(int(update["update_id"]) + 1))
            try:
                await self._on_update(update)
            except TelegramError as exc:
                log.warning("telegram: %s", exc)
            except Exception:  # noqa: BLE001
                log.exception("telegram update failed")
                try:
                    await self.say(tr("That didn't work: an internal Nightshift error, details are in the service log."))
                except TelegramError:
                    pass

    def _is_owner(self, sender: dict, chat: dict) -> bool:
        owner = self.chat_id
        # In a private chat the chat id is the person's id, so a group can never give orders.
        return bool(owner) and str(sender.get("id")) == owner and str(chat.get("id")) == owner

    async def _on_update(self, update: dict) -> None:
        callback = update.get("callback_query")
        message = (callback or {}).get("message") or update.get("message") or {}
        sender = (callback or message).get("from") or {}
        chat = message.get("chat") or {}
        if not self._is_owner(sender, chat):
            if not callback and not self.chat_id and chat.get("type") == "private":
                await self._pair(chat, str(message.get("text") or ""))
            return
        try:
            if callback:
                await self._on_button(callback, message)
            else:
                await self._on_message(message)
        except Refused as exc:
            await self.say(f"⚠️ {exc}")

    async def _pair(self, chat: dict, text: str) -> None:
        raw = json.loads(self.settings.internal("telegram_pair") or "{}")
        code = text.removeprefix("/start").strip()
        if raw and code and raw["expires"] > time.time() and hmac.compare_digest(code.encode(), raw["code"].encode()):
            self.settings.set_internal("telegram_chat", str(chat["id"]))
            self._forget("telegram_pair")
            self.activity.add(tr("Telegram connected: the bot forwards errors and questions, and sessions can be run through it"),
                              "success")
            self.broker.publish("telegram", {})
            await self.say("✅ " + tr("Nightshift is connected to this chat.") + "\n\n" + help_text())
        else:
            await self.call("sendMessage", chat_id=chat["id"], text=tr("This is a personal bot. To connect a chat, open "
                            "Nightshift → Settings → Telegram and follow the link from there."))

    # ------------------------------------------------------------------ sending
    def _remember(self, message_id: int, ref: str | None, card: bool = False) -> None:
        if ref:
            self.db.run("INSERT OR REPLACE INTO telegram_messages(message_id, ref, card) VALUES (?, ?, ?)",
                        (message_id, ref, int(card)))
            self.db.run("DELETE FROM telegram_messages WHERE message_id <= ?", (message_id - 20000,))

    async def say(self, text: str, rows: list | None = None, ref: str | None = None, card: bool = False) -> None:
        """A reply in the conversation. `ref` is what an answer to this message goes to (see _deliver)."""
        payload: dict[str, Any] = {"chat_id": self.chat_id, "text": clip(text, TEXT_LIMIT),
                                   "link_preview_options": {"is_disabled": True}}
        if rows:
            payload["reply_markup"] = keyboard(rows)
        sent = await self.call("sendMessage", **payload)
        self._remember(sent["message_id"], ref, card)

    def watching(self, task_id: int | None) -> bool:
        return task_id is not None and task_id in self._state().get("watch", [])

    def _watch(self, task_id: int, on: bool) -> None:
        state = self._state()
        watch = [i for i in state.get("watch", []) if i != task_id]
        state["watch"] = (watch + [task_id])[-100:] if on else watch
        self._save(state)

    def notify(self, event: str, text: str, task_id: int | None = None, detail: str = "",
               question: dict | None = None, link: str | None = None) -> None:
        """Queue a notification; _send_loop delivers it as soon as Telegram answers."""
        if event in ("done", "failed", "question") and task_id is not None:
            self._watch(task_id, False)
        detail = strip_question(PROPOSALS_RE.sub("", detail or ""))
        if not self.settings.get("telegram_answers"):
            detail = ""
        body = text
        if detail:
            body += f"\n\n{detail}"
        parts = split(body)
        if question:                    # at the very end: a long report must not cut it off
            ask = f"❓ {question['question']}"
            if question["options"]:
                ask += "\n\n" + "\n".join(f"{i}. {o}" for i, o in enumerate(question["options"], 1))
            ask = clip(ask, TEXT_LIMIT - 100) + "\n\n" + (tr("Reply to this message or pick an option.") if question["options"]
                                                           else tr("Reply to this message."))
            if units(parts[-1]) + units(ask) + 2 <= TEXT_LIMIT:
                parts[-1] += f"\n\n{ask}"
            else:
                parts.append(ask)
        if link and self.cfg.public_url:
            address = self.cfg.public_url.rstrip("/") + link
            if units(parts[-1]) + units(address) + 1 <= 4090:
                parts[-1] += f"\n{address}"
        rows = self._notice_buttons(event, task_id, question)
        for i, part in enumerate(parts):
            last = i == len(parts) - 1
            self.db.insert("telegram_outbox", ref=f"t:{task_id}" if task_id is not None else None, text=part,
                           markup=json.dumps(keyboard(rows), ensure_ascii=False) if last and rows else None,
                           created_at=utcnow())
        self._wake.set()

    @staticmethod
    def _notice_buttons(event: str, task_id: int | None, question: dict | None) -> list[list[tuple[str, str]]]:
        if task_id is None:
            return []
        rows: list[list[tuple[str, str]]] = []
        if question:
            rows += [[(f"{i}. {option}", f"a:{task_id}:{question.get('run_id', 0)}:{i - 1}")]
                     for i, option in enumerate(question["options"], 1)]
        last = [("💬 " + tr("Reply"), f"x:msg:{task_id}"), ("ℹ️ " + tr("Task"), f"t:{task_id}")]
        if event == "failed":
            last.insert(1, ("🔁 " + tr("Continue"), f"x:queue:{task_id}"))
        elif event == "paused":
            last = [("⚡ " + tr("Run now"), f"x:force:{task_id}"), ("ℹ️ " + tr("Task"), f"t:{task_id}")]
        return rows + [last]

    async def _send_loop(self) -> None:
        pause = 2.0
        while True:
            self._wake.clear()
            row = self.db.one("SELECT * FROM telegram_outbox ORDER BY id LIMIT 1") if self.chat_id else None
            if row is None:
                await self._wake.wait()
                continue
            payload: dict[str, Any] = {"chat_id": self.chat_id, "text": row["text"],
                                       "link_preview_options": {"is_disabled": True}}
            if row["markup"]:
                payload["reply_markup"] = json.loads(row["markup"])
            if self.quiet():
                payload["disable_notification"] = True
            try:
                if row["created_at"] >= iso_from_ts(time.time() - OUTBOX_TTL):
                    sent = await self.call("sendMessage", **payload)
                    self._remember(sent["message_id"], row["ref"])
                    if self.connected:
                        self.error = None
                self.db.run("DELETE FROM telegram_outbox WHERE id = ?", (row["id"],))
                pause = 2.0
            except TelegramError as exc:
                if exc.code in (400, 403):     # the bot is blocked or the text is bad: waiting won't help
                    log.warning("telegram refused a notification: %s", exc)
                    self.error = tr("a notification was not delivered: {error}", error=exc)
                    self.db.run("DELETE FROM telegram_outbox WHERE id = ?", (row["id"],))
                    continue
                pause = max(exc.retry_after, min(pause * 2, 60.0))
                await asyncio.sleep(pause)
            except Exception:  # noqa: BLE001
                log.exception("telegram outbox failed")
                await asyncio.sleep(30)

    # ------------------------------------------------------------------ what the conversation remembers
    def _state(self) -> dict[str, Any]:
        try:
            return json.loads(self.settings.internal("telegram_state") or "{}")
        except ValueError:
            return {}

    def _save(self, state: dict[str, Any]) -> None:
        self.settings.set_internal("telegram_state", json.dumps(state, ensure_ascii=False))

    def _expect(self, ref: str | None) -> None:
        """The next plain message goes to `ref`."""
        state = self._state()
        state["expect"] = ref
        self._save(state)

    def _add_draft(self, text: str, files: list[str]) -> int:
        state = self._state()
        state["last_draft"] = number = int(state.get("last_draft", 0)) + 1
        drafts = list({**state.get("drafts", {}), str(number): {"text": text, "files": files}}.items())
        for _, old in drafts[:-DRAFTS]:
            self._discard(self._parts_of(old)[1])
        state["drafts"] = dict(drafts[-DRAFTS:])
        self._save(state)
        return number

    @staticmethod
    def _parts_of(draft: Any) -> tuple[str, list[str]]:
        """Drafts saved before 1.7.0 are plain strings."""
        return (draft, []) if isinstance(draft, str) else (draft["text"], draft["files"])

    def _draft(self, number: str, take: bool) -> tuple[str, list[str]]:
        state = self._state()
        draft = state.get("drafts", {}).get(number)
        if draft is None:
            raise Refused(tr("This message has already been sent or cancelled."))
        if take:
            del state["drafts"][number]
            self._save(state)
        return self._parts_of(draft)

    # ------------------------------------------------------------------ messages
    @staticmethod
    def _files_of(messages: list[dict]) -> list[dict[str, Any]]:
        files = []
        for message in messages:
            if message.get("photo"):                     # the same picture in several sizes
                best = max(message["photo"], key=lambda p: p.get("width", 0) * p.get("height", 0))
                files.append({"id": best["file_id"], "name": "photo.jpg", "size": best.get("file_size") or 0})
            elif message.get("document"):
                doc = message["document"]
                files.append({"id": doc["file_id"], "name": doc.get("file_name") or "", "size": doc.get("file_size") or 0})
            elif message.get("voice") or message.get("video_note"):
                raise Refused(tr(VOICE_REFUSAL))
            elif message.get("video") or message.get("audio"):
                raise Refused(tr("I take video and audio only as a file: attach it via “File” (up to 20 MB). "
                                 "The message was not sent."))
            elif not message.get("text"):
                raise Refused(tr("I understand text, photos and documents, but not this kind of message."))
        if len(files) > MAX_FILES:
            raise Refused(tr("No more than {n} files in one message.", n=MAX_FILES))
        for file in files:
            if file["size"] > FILE_LIMIT:
                raise Refused(tr("“{name}” is bigger than 20 MB: Telegram doesn't give bots such files. "
                                 "Attach it in the web interface. The message was not sent.", name=file['name'] or tr("file")))
        return files

    async def _on_message(self, message: dict) -> None:
        messages = [message, *message.get("album", [])]
        files = self._files_of(messages)
        text = "\n".join(filter(None, (str(m.get("text") or m.get("caption") or "").strip() for m in messages)))
        names = ", ".join(f["name"] or tr("file") for f in files)
        unsigned = tr("Attachments: {names}" if len(files) > 1 else "Attachment: {names}", names=names)
        if text.startswith("/"):
            head, _, rest = text.partition(" ")
            if "\n" in head:
                head, _, more = head.partition("\n")
                rest = f"{more} {rest}"
            name, rest = head[1:].split("@")[0].lower(), rest.strip()
            if files and name not in ("new", "task"):
                raise Refused(tr("Only the /new and /task commands work with files. The message was not sent."))
            await self._on_command(name, rest or (unsigned if files else ""), await self._fetch(files))
            return
        text = text or unsigned
        attached = await self._fetch(files)
        replied = (message.get("reply_to_message") or {}).get("message_id")
        row = self.db.one("SELECT ref FROM telegram_messages WHERE message_id = ?", (replied,)) if replied else None
        ref = row["ref"] if row else self._state().get("expect")
        if ref:
            self._expect(None)
            try:
                await self._deliver(ref, text, attached)
            except Refused as exc:
                number = self._add_draft(text, attached)
                await self.say(f"⚠️ {exc}\n\n" + tr("The message was not sent."),
                               [[("🔁 " + tr("Send again"), f"r:{number}:{ref}")], self._draft_row(number)])
            return
        number = self._add_draft(text, attached)
        rows = []
        recent = self.db.one("SELECT id, title FROM tasks WHERE origin = 'session' AND session_id IS NOT NULL "
                             "ORDER BY updated_at DESC, id DESC LIMIT 1")
        if recent:
            rows.append([("💬 " + tr("To the session “{title}”", title=recent['title']), f"r:{number}:t:{recent['id']}")])
        await self.say(tr("Where should this message go?"), rows + [self._draft_row(number), [("✖️ " + tr("Cancel"), f"c:{number}")]])

    @staticmethod
    def _draft_row(number: int) -> list[tuple[str, str]]:
        return [("🆕 " + tr("New session"), f"d:{number}:s"), ("📋 " + tr("Task for the queue"), f"d:{number}:t"),
                ("❓ " + tr("Question"), f"d:{number}:q")]

    async def _on_command(self, name: str, rest: str, files: list[str] | None = None) -> None:
        self._expect(None)
        if name in ("new", "task", "ask"):
            what = {"new": "s", "task": "t", "ask": "q"}[name]
            await self._pick_project(what, self._add_draft(rest, files or []) if rest else None)
        elif name == "tasks":
            await self._show_tasks()
        elif name == "sessions":
            await self._show_sessions()
        elif name == "status":
            await self._show_status()
        elif name in ("pause", "resume"):
            await self._act(self.actions.scheduler_toggle(name))
            await self.say("⏸ " + tr("The queue is paused: new tasks won't start, the running one will finish.") if name == "pause"
                           else "▶️ " + tr("The queue works again."))
        elif name in ("pausedevice", "resumedevice"):
            await self._pick_machine(name == "pausedevice")
        elif name == "cancel":
            await self.say(tr("Cancelled."))
        elif name in ("start", "help"):
            await self.say(help_text())
        else:
            raise Refused(tr("I don't know this command. The list: /help"))

    @staticmethod
    async def _act(call: Any) -> Any:
        """Run one of the API's handlers; its refusal becomes a message."""
        from fastapi import HTTPException

        try:
            return await call
        except HTTPException as exc:
            raise Refused(str(exc.detail)) from exc

    # ------------------------------------------------------------------ talking to Claude
    async def _deliver(self, ref: str, text: str, files: list[str]) -> None:
        kind, _, value = ref.partition(":")
        if kind == "n":                                  # n:<s|t>:<project>: the text starts something new
            what, _, project_id = value.partition(":")
            await self._create(what, int(project_id), text, files)
            return
        if kind in ("s", "k"):                          # k: a question about the session
            result = await self._act(self.actions.session_message(value, text, files, kind == "k"))
            task_id = result["task_id"]
        else:
            task_id = int(value)
            task = self._task(task_id)
            if task["kind"] != "claude":
                raise Refused(tr("This is a manual task: you do it, not Claude."))
            if task["status"] == "running":
                raise Refused(tr("“{title}” is still running: wait for the answer or stop it (ℹ️ /tasks).", title=task['title']))
            fresh = task["status"] != "done" and not task["next_prompt"] and not task["session_id"]
            waiting = task["status"] == "queued" and not task["next_prompt"] and task["session_id"] \
                and not self.scheduler.sessions.exists(task["session_id"])
            if fresh or waiting:                         # not started yet: the text completes the request
                await self._act(self.actions.extend_task(task_id, text, files))
                await self.say("✍️ " + tr("Added to the text of the task “{title}”.", title=task['title']), self._buttons(self._task(task_id)),
                               ref=f"t:{task_id}")
                return
            if task["status"] == "queued" and task["next_kind"] == "followup" and task["next_prompt"]:
                text = f"{task['next_prompt']}\n\n{text}"   # the previous message has not been read yet
            if task["origin"] == "session" and self.scheduler.sessions.exists(task["session_id"] or ""):
                await self._act(self.actions.session_message(task["session_id"], text, files))
            else:
                await self._act(self.actions.followup(task_id, text, files))
        self._watch(task_id, True)
        await self.say("📨 " + tr("Sent: “{title}”. I'll send the answer here.", title=self._task(task_id)['title']) + self._wait_note(),
                       [[("ℹ️ " + tr("State"), f"t:{task_id}")]], ref=f"t:{task_id}")

    def _wait_note(self) -> str:
        state = self.scheduler.state
        if state.get("state") in ("waiting", "auth", "paused", "server_paused", "off_hours"):
            return "\n" + tr("The queue is waiting now: {reason}.", reason=state.get('reason'))
        return ""

    async def _create(self, what: str, project_id: int, text: str, files: list[str]) -> None:
        project = self.db.one("SELECT name FROM projects WHERE id = ? AND archived = 0", (project_id,))
        if project is None:
            raise Refused(tr("Project not found."))
        if WHAT[what] in ("session", "question"):
            ask = WHAT[what] == "question"
            task_id = (await self._act(self.actions.create_session(project_id, text, files, ask)))["task_id"]
            note = ("❓ " + tr("{project}: Claude looks into the project and answers here.", project=project['name']) if ask
                    else "🆕 " + tr("{project}: the session is created. I'll send the answer here.", project=project['name']))
        else:
            task_id = (await self._act(self.actions.create_task(project_id, text, files)))["id"]
            note = "📋 " + tr("{project}: task #{id} is in the queue. I'll send the result here.", project=project['name'], id=task_id)
        self._watch(task_id, True)
        await self.say(note + self._wait_note(), [[("ℹ️ " + tr("State"), f"t:{task_id}")]], ref=f"t:{task_id}")

    async def _pick_project(self, what: str, draft: int | None) -> None:
        projects = self.db.all(
            "SELECT p.id, p.name FROM projects p WHERE p.archived = 0 ORDER BY "
            "(SELECT MAX(t.updated_at) FROM tasks t WHERE t.project_id = p.id) DESC, p.name LIMIT 40")
        if not projects:
            raise Refused(tr("There are no projects yet: add the first one in the web interface."))
        if len(projects) == 1:
            await self._project_picked(what, draft, projects[0]["id"])
            return
        buttons = [(p["name"], f"p:{what}:{draft or 0}:{p['id']}") for p in projects]
        await self.say({"s": tr("Which project should the session start in?"), "q": tr("Which project is the question about?")}.get(
                           what, tr("Which project should the task go to?")),
                       [buttons[i:i + 2] for i in range(0, len(buttons), 2)])

    async def _project_picked(self, what: str, draft: int | None, project_id: int) -> None:
        if draft:
            await self._create(what, project_id, *self._draft(str(draft), take=True))
            return
        project = self.db.one("SELECT name FROM projects WHERE id = ?", (project_id,))
        ref = f"n:{what}:{project_id}"
        self._expect(ref)
        await self.say(f"📁 {project['name'] if project else ''}\n"
                       + {"s": tr("Write the first message for Claude."),
                          "q": tr("Write your question: Claude reads the project, its tasks and sessions and changes nothing.")}.get(
                           what, tr("Write what to do."))
                       + " " + tr("Changed your mind? /cancel"), ref=ref)

    # ------------------------------------------------------------------ pausing a machine
    def _machines(self) -> list[tuple[int, str, bool]]:
        """(device id or 0 for the server, name, paused) of every machine tasks can run on."""
        machines = [(0, tr("Server"), bool(self.settings.get("server_paused")))]
        devices = getattr(self.scheduler, "devices", None)
        if devices is not None:
            machines += [(d["id"], d["name"], bool(d.get("paused"))) for d in devices.list()]
        return machines

    async def _pick_machine(self, pause: bool) -> None:
        choice = [m for m in self._machines() if m[2] != pause]
        if not choice:
            await self.say(tr("Every machine is already paused. To resume one: /resumedevice") if pause
                           else tr("No machine is paused."))
            return
        verb = "pause" if pause else "resume"
        buttons = [(("🖥 " if not i else "💻 ") + name, f"m:{verb}:{i}") for i, name, _ in choice]
        await self.say(tr("Which machine should be paused? Nothing starts there until it is resumed; "
                          "a running task stops softly and goes on in the same session after the resume.") if pause
                       else tr("Which machine should be resumed?"),
                       [buttons[i:i + 2] for i in range(0, len(buttons), 2)])

    async def _machine_picked(self, verb: str, device_id: int) -> str:
        pause = verb == "pause"
        name = next((n for i, n, _ in self._machines() if i == device_id), None)
        if name is None:
            raise Refused(tr("This device no longer exists."))
        stopped = (await self._act(self.actions.pause_machine(device_id or None, pause))).get("stopped", 0)
        if pause:
            await self.say("⏸ " + tr("“{name}” is paused: nothing starts there until it is resumed.", name=name)
                           + (" " + tr("Tasks paused: {n}.", n=stopped) if stopped else ""),
                           [[("▶️ " + tr("Resume"), f"m:resume:{device_id}")]])
        else:
            await self.say("▶️ " + tr("“{name}” works again.", name=name))
        return tr("Paused") if pause else tr("Resumed")

    # ------------------------------------------------------------------ lists and cards
    def _task(self, task_id: int) -> dict:
        task = self.db.one("SELECT t.*, p.name AS project_name FROM tasks t JOIN projects p ON p.id = t.project_id "
                           "WHERE t.id = ?", (task_id,))
        if task is None:
            raise Refused(tr("This task no longer exists."))
        return task

    async def _show_tasks(self) -> None:
        groups = (
            ("❓ " + tr("Waiting for an answer"), "t.question IS NOT NULL AND t.status NOT IN ('queued', 'running')", 10),
            (tr("In progress"), "t.status IN ('running', 'queued', 'paused')", 15),
            (tr("Failed"), "t.status = 'failed'", 5),
            ("✦ " + tr("Proposed by Claude"), "t.status = 'proposed'", 8),
        )
        lines: list[str] = []
        buttons: list[tuple[str, str]] = []
        for title, where, limit in groups:
            rows = self.db.all(f"SELECT t.id, t.title, t.status, p.name AS project FROM tasks t "
                               f"JOIN projects p ON p.id = t.project_id WHERE p.archived = 0 AND {where} "
                               "ORDER BY CASE t.status WHEN 'running' THEN 0 WHEN 'queued' THEN 1 ELSE 2 END, "
                               "t.updated_at DESC LIMIT ?", (limit,))
            if rows:
                lines.append(f"\n{title}:")
            for row in rows:
                if any(data == f"t:{row['id']}" for _, data in buttons):
                    continue
                lines.append(f"{STATUS[row['status']].split()[0]} #{row['id']} {row['project']}: {clip(row['title'], 80)}")  # the mark only
                buttons.append((f"#{row['id']}", f"t:{row['id']}"))
        if not buttons:
            await self.say(tr("No open tasks. A new one: /task, a new session: /new"))
            return
        await self.say("\n".join(lines).strip(), [buttons[i:i + 5] for i in range(0, len(buttons), 5)])

    async def _show_sessions(self) -> None:
        sessions = (await self._act(self.actions.list_sessions()))[:10]
        if not sessions:
            await self.say(tr("No sessions yet. To start one: /new"))
            return
        lines = []
        for i, s in enumerate(sessions, 1):
            mark = "▶️ " if s["running"] else "🕒 " if s["task_status"] in ("queued", "paused") else ""
            lines.append(f"{i}. {mark}{clip(s['title'] or tr('untitled'), 90)}\n    {s['project_name'] or s['cwd']}")
        buttons = [(str(i), f"s:{s['id']}") for i, s in enumerate(sessions, 1)]
        await self.say(tr("Recent sessions:") + "\n\n" + "\n".join(lines), [buttons[i:i + 5] for i in range(0, len(buttons), 5)])

    async def _show_status(self) -> None:
        data = self.scheduler.status_payload()
        lines = [tr("Queue: {reason}", reason=data['scheduler'].get('reason'))]
        if data["auth_problem"]:
            lines.append("🔑 " + tr("Claude on the server can't sign in to the account"))
        for run in data["running"]:
            minutes = max(0, int((time.time() - run["started"]) // 60))
            lines.append("▶️ " + tr("{project}: “{title}” — {min} min", project=run['project_name'], title=clip(run['title'], 80), min=minutes))
        paused_machines = [name for _, name, paused in self._machines() if paused]
        if paused_machines:
            lines.append("⏸ " + tr("Machines on pause: {names}", names=", ".join(paused_machines)))
        counts = data["counts"]
        lines.append(tr("In the queue: {queued} · paused: {paused} · failed: {failed}", queued=counts.get('queued', 0),
                        paused=counts.get('paused', 0), failed=counts.get('failed', 0)))
        for name, label in (("five_hour", "5 hours"), ("seven_day", "Week")):
            window = data["usage"]["windows"].get(name)
            if window and window["effective"] is not None:
                lines.append(f"{tr(label)}: {window['effective']:.0f}%")
        paused = self.settings.get("scheduler_paused")
        await self.say("\n".join(lines), [[("▶️ " + tr("Unpause"), "q:resume") if paused else ("⏸ " + tr("Pause"), "q:pause"),
                                           ("📋 " + tr("Tasks"), "q:tasks"), ("💬 " + tr("Sessions"), "q:sessions")]])

    def _card(self, task: dict) -> str:
        lines = [f"{task['project_name']} · #{task['id']}", clip(task["title"], 300), "", tr(STATUS[task["status"]])]
        if task["wait_reason"] and task["status"] not in ("done", "failed"):
            lines.append(task["wait_reason"])
        if task["status"] == "failed" and task["last_error"]:
            lines.append(clip(task["last_error"], 1000))
        if task["status"] == "proposed" and task["prompt"]:
            lines.append("\n" + clip(task["prompt"], 2000))
        question = json.loads(task["question"]) if task["question"] else None
        if question:
            lines.append(f"\n❓ {clip(question['question'], 1200)}")
        elif task["status"] not in ("failed", "proposed") and self.settings.get("telegram_answers"):
            answer = self.db.scalar("SELECT result_text FROM runs WHERE task_id = ? AND result_text IS NOT NULL "
                                    "ORDER BY id DESC LIMIT 1", (task["id"],))
            if answer:
                lines.append("\n" + tr("Last answer:") + "\n" + clip(strip_question(PROPOSALS_RE.sub("", answer)), 2000))
        return "\n".join(lines)

    def _buttons(self, task: dict) -> list[list[tuple[str, str]]]:
        i, status = task["id"], task["status"]
        rows: list[list[tuple[str, str]]] = []
        if status == "proposed":
            first = [("▶️ " + tr("To the queue"), f"x:approveq:{i}")] if task["kind"] == "claude" else []
            return [first + [("✓ " + tr("Accept"), f"x:approve:{i}"), ("✖️ " + tr("Reject"), f"x:reject:{i}")]]
        if task["question"] and status not in ("queued", "running"):
            question = json.loads(task["question"])
            rows += [[(f"{n}. {option}", f"a:{i}:{question.get('run_id', 0)}:{n - 1}")]
                     for n, option in enumerate(question["options"], 1)]
        if task["kind"] == "claude":
            if status == "running":
                rows.append([("⏹ " + tr("Stop"), f"x:stop:{i}")])
            elif status in ("queued", "paused"):
                rows.append([("⚡ " + tr("Run now"), f"x:force:{i}"), ("↩️ " + tr("Don't run"), f"x:unqueue:{i}")])
                rows.append([("💬 " + tr("Add to it"), f"x:msg:{i}")])
            else:
                row = [("💬 " + tr("Write"), f"x:msg:{i}")] if task["session_id"] or status != "done" else []
                if status in ("todo", "failed"):
                    row.append(("▶️ " + (tr("Continue") if task["next_prompt"] else tr("To the queue")), f"x:queue:{i}"))
                rows.append(row)
        if status in ("todo", "failed"):
            rows.append([("✅ " + tr("Mark as done"), f"x:done:{i}")])
        rows.append([("🔄 " + tr("Refresh"), f"t:{i}")])
        return rows

    async def _show_card(self, task_id: int, message: dict | None = None) -> None:
        """A new card, or a fresh state in the card the button belongs to. Notifications are never overwritten."""
        task = self._task(task_id)
        text, rows = self._card(task), self._buttons(task)
        row = self.db.one("SELECT ref, card FROM telegram_messages WHERE message_id = ?",
                          (message.get("message_id"),)) if message else None
        if row and row["card"] and row["ref"] == f"t:{task_id}":
            try:
                await self.call("editMessageText", chat_id=self.chat_id, message_id=message["message_id"],
                                text=clip(text, TEXT_LIMIT), reply_markup=keyboard(rows),
                                link_preview_options={"is_disabled": True})
                return
            except TelegramError as exc:
                if "not modified" in str(exc):
                    return
                if exc.code != 400:
                    raise
        await self.say(text, rows, ref=f"t:{task_id}", card=True)

    async def _show_session(self, session_id: str) -> None:
        session = await self._act(self.actions.get_session(session_id))
        if session["task_id"]:
            await self._show_card(session["task_id"])
            return
        lines = [session["project_name"] or session["cwd"], session["title"] or tr("untitled")]
        answer = await self.actions.last_answer(session_id) if self.settings.get("telegram_answers") else ""
        if answer:
            lines.append("\n" + tr("Last answer:") + "\n" + clip(answer, 2500))
        await self.say("\n".join(lines), [[("💬 " + tr("Write"), f"w:{session_id}"), ("❓ " + tr("Ask about it"), f"k:{session_id}")]],
                       ref=f"s:{session_id}")

    # ------------------------------------------------------------------ buttons
    async def _on_button(self, callback: dict, message: dict) -> None:
        note = ""
        try:
            note = await self._press(str(callback.get("data") or ""), message) or ""
        finally:
            try:
                await self.call("answerCallbackQuery", callback_query_id=callback["id"], text=note[:190])
            except TelegramError:
                pass                                     # pressed long ago: Telegram no longer waits for the answer

    async def _press(self, data: str, message: dict) -> str | None:
        kind, _, rest = data.partition(":")
        args = rest.split(":")
        if kind == "t":
            await self._show_card(int(rest), message)
        elif kind == "s":
            await self._show_session(rest)
        elif kind == "w":
            await self._ask_text(f"s:{rest}", tr("Write a message for this session."))
        elif kind == "k":
            await self._ask_text(f"k:{rest}", tr("Write your question about this session: Claude answers in a branch-off "
                                                  "and changes nothing."))
        elif kind == "q":
            await self._on_command(rest, "")
        elif kind == "a":
            await self._answer(*(int(a) for a in args))
        elif kind == "p":
            await self._project_picked(args[0], int(args[1]) or None, int(args[2]))
        elif kind == "d":
            self._draft(args[0], take=False)
            await self._pick_project(args[1], int(args[0]))
        elif kind == "r":
            number, _, ref = rest.partition(":")
            await self._deliver(ref, *self._draft(number, take=False))
            self._draft(number, take=True)
        elif kind == "c":
            self._discard(self._draft(args[0], take=True)[1])
            return tr("Cancelled")
        elif kind == "m":
            return await self._machine_picked(args[0], int(args[1]))
        elif kind == "x":
            return await self._task_action(args[0], int(args[1]), message)
        return None

    async def _ask_text(self, ref: str, prompt: str) -> None:
        self._expect(ref)
        await self.say(f"{prompt} " + tr("Changed your mind? /cancel"), ref=ref)

    async def _answer(self, task_id: int, run_id: int, index: int) -> None:
        task = self._task(task_id)
        question = json.loads(task["question"]) if task["question"] else None
        if not question or question.get("run_id", 0) != run_id or index >= len(question["options"]):
            raise Refused(tr("This question already has an answer, or the task has moved on."))
        await self._deliver(f"t:{task_id}", question["options"][index], [])

    async def _task_action(self, name: str, task_id: int, message: dict) -> str | None:
        task = self._task(task_id)
        if name == "msg":
            if task["status"] == "running":
                raise Refused(tr("“{title}” is running now: write when it finishes.", title=task['title']))
            await self._ask_text(f"t:{task_id}", tr("Write a message for “{title}”.", title=clip(task['title'], 100)))
            return None
        if name not in ("stop", "unqueue", "queue", "force", "done", "approve", "approveq", "reject"):
            return None
        await self._act(self.actions.task_action(name, task_id))
        if name in ("queue", "force", "approveq"):
            self._watch(task_id, True)
        if name == "reject":
            await self.say(tr("Rejected: “{title}”", title=task['title']))
            return None
        await self._show_card(task_id, message)
        return tr({"stop": "Stopping…", "unqueue": "Taken out of the queue", "done": "Done",
                   "approve": "Accepted"}.get(name, "In the queue"))
