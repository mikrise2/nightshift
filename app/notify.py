"""Optional notifications: the Telegram bot (see telegram.py) and/or a generic JSON webhook."""
from __future__ import annotations

import asyncio
import http.client
import json
import logging
import ssl
import urllib.error
import urllib.request
from typing import TYPE_CHECKING, Any

from .config import Config
from .db import Settings

if TYPE_CHECKING:
    from .telegram import TelegramBot

log = logging.getLogger("nightshift.notify")


class Notifier:
    def __init__(self, cfg: Config, settings: Settings):
        self.cfg = cfg
        self.settings = settings
        self.telegram: TelegramBot | None = None  # set by the app
        self._pending: set[asyncio.Task] = set()

    @property
    def telegram_ready(self) -> bool:
        return self.telegram is not None and self.telegram.ready

    @property
    def channels(self) -> list[str]:
        result = []
        if self.telegram_ready:
            result.append("telegram")
        if self.cfg.webhook_url:
            result.append("webhook")
        return result

    def _post(self, url: str, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode()
        request = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=15, context=ssl.create_default_context()) as resp:
                resp.read(1024)
        except (urllib.error.URLError, http.client.HTTPException, OSError) as exc:
            log.warning("notification failed: %s", exc)

    def _wanted(self, event: str) -> bool:
        if event == "question":
            return bool(self.settings.get("notify_questions"))
        return event in (self.settings.get("notify_events") or [])

    async def send(self, event: str, text: str, *, task_id: int | None = None, detail: str = "",
                   question: dict[str, Any] | None = None, **extra: Any) -> None:
        """`detail` is Claude's own text (an answer, a full error): it goes to Telegram only, never to the webhook."""
        wanted = self._wanted(event)
        # A conversation led from Telegram gets its answers there whatever events are switched on.
        if self.telegram_ready and (wanted or self.telegram.watching(task_id)):
            self.telegram.notify(event, text, task_id=task_id, detail=detail, question=question, link=extra.get("link"))
        if self.cfg.webhook_url and wanted:
            payload = {"event": event, "text": text, **extra}
            if question:
                payload["question"] = question
            await asyncio.to_thread(self._post, self.cfg.webhook_url, payload)

    def send_soon(self, event: str, text: str, **kwargs: Any) -> None:
        """For callers that can't wait; needs a running event loop."""
        task = asyncio.get_running_loop().create_task(self.send(event, text, **kwargs))
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)
