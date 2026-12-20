"""Server-sent events broker and the activity log."""
from __future__ import annotations

import asyncio
import json
from typing import Any, AsyncIterator

from .db import Database, utcnow


class Broker:
    def __init__(self) -> None:
        self._clients: set[asyncio.Queue] = set()

    def publish(self, kind: str, data: Any) -> None:
        for queue in list(self._clients):
            try:
                queue.put_nowait((kind, data))
            except asyncio.QueueFull:
                pass  # slow client: it will resync on the next full refresh

    async def stream(self, is_disconnected) -> AsyncIterator[str]:
        queue: asyncio.Queue = asyncio.Queue(maxsize=5000)
        self._clients.add(queue)
        try:
            yield "retry: 3000\n\n"
            while True:
                try:
                    kind, data = await asyncio.wait_for(queue.get(), timeout=15)
                    yield f"event: {kind}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
                if await is_disconnected():
                    break
        finally:
            self._clients.discard(queue)


class Activity:
    def __init__(self, db: Database, broker: Broker):
        self.db = db
        self.broker = broker

    def add(self, message: str, level: str = "info", project_id: int | None = None, task_id: int | None = None) -> None:
        row_id = self.db.insert(
            "activity", ts=utcnow(), level=level, project_id=project_id, task_id=task_id, message=message
        )
        self.db.run("DELETE FROM activity WHERE id < ?", (row_id - 5000,))
        self.broker.publish("activity", {
            "id": row_id, "ts": utcnow(), "level": level, "project_id": project_id, "task_id": task_id, "message": message,
        })

    def recent(self, limit: int = 50, project_id: int | None = None) -> list[dict]:
        if project_id is None:
            return self.db.all("SELECT * FROM activity ORDER BY id DESC LIMIT ?", (limit,))
        return self.db.all(
            "SELECT * FROM activity WHERE project_id = ? ORDER BY id DESC LIMIT ?", (project_id, limit)
        )
