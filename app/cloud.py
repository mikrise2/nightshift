"""Sessions in Claude's cloud (claude.ai/code), started and steered through official interfaces.

* A new cloud session is started through the project's scheduled task (routine) API trigger:
  POST to its Fire URL with the task's own bearer token (created by the user at
  claude.ai/code/routines). `claude --cloud "<task>"` can't be used here: without an interactive
  terminal the CLI only sends messages to existing sessions.
* A follow-up goes through the CLI: `claude -p --cloud <session id>` with the text on stdin.

Both first wait in an outbox and are sent once the plan limits allow it: the same 90% rule as the
queue. Claude then runs in Anthropic's cloud and the session appears in the Claude app.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import urllib.error
import urllib.request
from typing import Any

from . import claude_cli
from .config import Config
from .db import Database, utcnow
from .events import Activity, Broker
from .i18n import tr
from .projects import load_config as load_project_config

log = logging.getLogger("nightshift.cloud")

ROUTINE_BETA = "experimental-cc-routine-2026-04-01"
FIRE_TEXT_LIMIT = 60_000


def token_key(project_id: int) -> str:
    return f"routine_token:{project_id}"


def fire_routine(url: str, token: str, text: str, timeout: int = 60) -> dict[str, Any]:
    """Start a run of a scheduled task through its API trigger; returns the new cloud session."""
    body = json.dumps({"text": text[:FIRE_TEXT_LIMIT]}, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(url, data=body, method="POST", headers={
        "Authorization": f"Bearer {token}", "anthropic-beta": ROUTINE_BETA, "anthropic-version": "2023-06-01",
        "Content-Type": "application/json", "User-Agent": "nightshift",
    })
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - fixed https host
            data = json.loads(response.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:800]
        hint = {401: tr(" — the API trigger token is wrong or revoked"), 404: tr(" — Fire URL not found"),
                429: tr(" — too many runs, try again later")}.get(exc.code, "")
        return {"ok": False, "error": f"HTTP {exc.code}{hint}: {detail}"}
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return {"ok": False, "error": tr("No connection to api.anthropic.com: {error}", error=exc)}
    session_id = data.get("claude_code_session_id")
    if not session_id:
        return {"ok": False, "error": tr("Unexpected API answer: {answer}", answer=json.dumps(data, ensure_ascii=False)[:500])}
    return {"ok": True, "session_id": session_id,
            "url": data.get("claude_code_session_url") or claude_cli.cloud_url(session_id)}


class CloudSessions:
    LOOP_SECONDS = 30.0

    def __init__(self, cfg: Config, db: Database, scheduler: Any, broker: Broker, activity: Activity):
        self.cfg = cfg
        self.db = db
        self.settings = scheduler.settings
        self.scheduler = scheduler
        self.broker = broker
        self.activity = activity
        self.state: dict[str, Any] = {"waiting": None, "until": None}
        self._wake: asyncio.Event | None = None
        self._task: asyncio.Task | None = None
        self._stopping = False

    async def start(self) -> None:
        self._wake = asyncio.Event()
        # A send interrupted by a restart may or may not have reached Claude; don't send it twice.
        self.db.run("UPDATE cloud_messages SET status = 'error', error = ? WHERE status = 'sending'",
                    (tr("Interrupted by a service restart: check the session and send it again if needed"),))
        self._task = asyncio.create_task(self._loop(), name="nightshift-cloud")

    async def shutdown(self) -> None:
        self._stopping = True
        if self._task:
            self._task.cancel()

    def wake(self) -> None:
        if self._wake is not None:
            self._wake.set()

    async def _loop(self) -> None:
        while not self._stopping:
            try:
                await self.process()
            except Exception:  # noqa: BLE001
                log.exception("cloud outbox failed")
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=self.LOOP_SECONDS)
            except asyncio.TimeoutError:
                pass
            self._wake.clear()

    # ------------------------------------------------------------------ queries
    def sessions(self, project_id: int | None = None) -> list[dict]:
        where, params = ("WHERE c.project_id = ?", (project_id,)) if project_id else ("", ())
        rows = self.db.all(
            "SELECT c.*, p.name AS project_name FROM cloud_sessions c LEFT JOIN projects p ON p.id = c.project_id "
            f"{where} ORDER BY c.updated_at DESC", params)
        for row in rows:
            row["messages"] = self.db.all(
                "SELECT id, kind, text, status, forced, error, created_at, sent_at FROM cloud_messages "
                "WHERE cloud_session_id = ? ORDER BY id DESC LIMIT 30", (row["id"],))
        return rows

    def pending(self, project_id: int | None = None) -> list[dict]:
        where = "AND m.project_id = ?" if project_id else ""
        params: tuple = (project_id,) if project_id else ()
        return self.db.all(
            "SELECT m.*, p.name AS project_name FROM cloud_messages m LEFT JOIN projects p ON p.id = m.project_id "
            f"WHERE m.kind = 'create' AND m.status IN ('pending', 'sending', 'error') {where} ORDER BY m.id DESC",
            params)

    def payload(self) -> dict[str, Any]:
        return {"state": self.state,
                "pending_count": self.db.scalar("SELECT COUNT(*) FROM cloud_messages WHERE status = 'pending'") or 0}

    def _publish(self) -> None:
        self.broker.publish("cloud", self.payload())

    # ------------------------------------------------------------------ actions
    def enqueue_create(self, project_id: int, title: str, text: str) -> int:
        message_id = self.db.insert("cloud_messages", kind="create", project_id=project_id, title=title.strip()[:200],
                                    text=text, created_at=utcnow())
        self.wake()
        self._publish()
        return message_id

    def enqueue_message(self, session_id: str, text: str) -> int:
        row = self.db.one("SELECT * FROM cloud_sessions WHERE id = ?", (session_id,))
        if row is None:
            raise KeyError(session_id)
        message_id = self.db.insert("cloud_messages", kind="message", cloud_session_id=session_id,
                                    project_id=row["project_id"], text=text, created_at=utcnow())
        self.wake()
        self._publish()
        return message_id

    def add_existing(self, ref: str, project_id: int | None, title: str) -> str:
        session_id = claude_cli.parse_cloud_ref(ref)
        if not session_id:
            raise ValueError(tr("This doesn't look like a claude.ai/code link or a cloud session ID (session_… / cse_…)"))
        now = utcnow()
        self.db.run(
            "INSERT INTO cloud_sessions (id, project_id, title, url, source, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, 'added', ?, ?) ON CONFLICT(id) DO UPDATE SET "
            "title = CASE WHEN excluded.title != '' THEN excluded.title ELSE cloud_sessions.title END, "
            "project_id = COALESCE(excluded.project_id, cloud_sessions.project_id), updated_at = excluded.updated_at",
            (session_id, project_id, title.strip()[:200], claude_cli.cloud_url(session_id), now, now))
        self._publish()
        return session_id

    def cancel(self, message_id: int) -> bool:
        changed = self.db.one("SELECT id FROM cloud_messages WHERE id = ? AND status IN ('pending', 'error')", (message_id,))
        if changed:
            self.db.run("DELETE FROM cloud_messages WHERE id = ?", (message_id,))
            self._publish()
        return bool(changed)

    def retry(self, message_id: int) -> bool:
        row = self.db.one("SELECT id FROM cloud_messages WHERE id = ? AND status = 'error'", (message_id,))
        if row:
            self.db.run("UPDATE cloud_messages SET status = 'pending', error = NULL WHERE id = ?", (message_id,))
            self.wake()
        return bool(row)

    def force(self, message_id: int) -> bool:
        """Send now, over the thresholds from the settings (not over Anthropic's own limits)."""
        row = self.db.one("SELECT id FROM cloud_messages WHERE id = ? AND status IN ('pending', 'error')", (message_id,))
        if row:
            self.db.run("UPDATE cloud_messages SET status = 'pending', error = NULL, forced = 1 WHERE id = ?", (message_id,))
            self.wake()
            self._publish()
        return bool(row)

    # ------------------------------------------------------------------ sending
    async def process(self) -> None:
        message = self.db.one("SELECT * FROM cloud_messages WHERE status = 'pending' ORDER BY forced DESC, id LIMIT 1")
        if message is None:
            if self.state.get("waiting"):
                self.state = {"waiting": None, "until": None}
                self._publish()
            return
        decision = await self.scheduler.usage_gate(forced=bool(message["forced"]))
        if not decision.ok:
            if self.state.get("waiting") != decision.reason:
                self.state = {"waiting": decision.reason, "until": decision.until}
                self._publish()
            return
        self.state = {"waiting": None, "until": None}
        self.db.run("UPDATE cloud_messages SET status = 'sending' WHERE id = ?", (message["id"],))
        self._publish()
        if message["kind"] == "create":
            project = self.db.one("SELECT id, name, path, config FROM projects WHERE id = ?", (message["project_id"],))
            fire_url = load_project_config(project["config"])["cloud_fire_url"] if project else ""
            token = self.settings.internal(token_key(project["id"])) if project else None
            if not project or not fire_url or not token:
                self._fail(message, tr("Cloud runs are not set up for this project: a scheduled task with an API "
                                       "trigger is needed (see Project settings → Claude cloud)"))
                self._publish()
                return
            result = await asyncio.to_thread(fire_routine, fire_url, token, message["text"])
            if result["ok"]:
                now = utcnow()
                title = message["title"] or message["text"].strip().splitlines()[0][:120]
                self.db.run(
                    "INSERT INTO cloud_sessions (id, project_id, title, url, source, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, 'nightshift', ?, ?) ON CONFLICT(id) DO UPDATE SET updated_at = excluded.updated_at",
                    (result["session_id"], project["id"], title, result["url"], now, now))
                self.db.run("UPDATE cloud_messages SET status = 'sent', sent_at = ?, cloud_session_id = ?, error = NULL "
                            "WHERE id = ?", (now, result["session_id"], message["id"]))
                self.activity.add(tr("Cloud session “{title}” started in Claude", title=title), "success", project["id"])
            else:
                self._fail(message, result.get("error") or tr("Could not start the cloud session"))
        else:
            env = claude_cli.login_env(dict(os.environ))
            result = await asyncio.to_thread(claude_cli.send_cloud_message, self.cfg.claude_bin,
                                             message["cloud_session_id"], message["text"], env)
            if result["ok"]:
                now = utcnow()
                self.db.run("UPDATE cloud_messages SET status = 'sent', sent_at = ?, error = NULL WHERE id = ?",
                            (now, message["id"]))
                self.db.run("UPDATE cloud_sessions SET updated_at = ? WHERE id = ?", (now, message["cloud_session_id"]))
            else:
                self._fail(message, result.get("error") or tr("Could not send the message"))
        self._publish()
        self.wake()  # next message, if any

    def _fail(self, message: dict, error: str) -> None:
        if claude_cli.looks_like_auth_error(error) or "claude.ai sign-in" in error or "claude.ai login" in error \
                or "auth login" in error:
            error = tr("Cloud sessions need a full sign-in to Claude on the server (claude auth login). "
                       "The CLI answered: {answer}", answer=error[:600])
        self.db.run("UPDATE cloud_messages SET status = 'error', error = ? WHERE id = ?", (error[:2000], message["id"]))
        self.activity.add(tr("Claude cloud: {error}", error=error[:300]), "error", message.get("project_id"))
        self.scheduler.notifier.send_soon("failed", "☁️ " + tr("Cloud session: the message was not sent — {error}", error=error[:600]))
