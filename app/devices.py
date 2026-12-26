"""Devices: computers (a laptop, a desktop) that run queued tasks with the Nightshift agent.

The agent (``app/agent.py``, served as a single ``nightshift-agent.pyz``) connects to the server with a token,
asks for work over HTTPS (long polling: only outgoing connections from the device, nothing to open there) and
sends back the CLI's stream-json events, which the scheduler handles as if the process ran on the server.

Everything a device needs comes from the server, so another computer works with the same token-and-folder
setup and nothing else: the project's git URL (cloned on first use), its .env (kept on the server), the
material from claude.ai, the files attached to messages, and the Claude sessions (uploaded after every run,
so a task can go on on another device or on the server).
"""
from __future__ import annotations

import asyncio
import hashlib
import io
import json
import re
import secrets
import tarfile
import time
import zipfile
from pathlib import Path
from typing import Any

from . import __version__
from .db import Database, utcnow
from .i18n import tr

TOKEN_PREFIX = "nsd_"
ONLINE_SECONDS = 75.0        # a device that hasn't asked for work for this long is offline
LOST_SECONDS = 150.0         # a run whose device has been silent this long is given up (and goes on later)
POLL_SECONDS = 25.0          # how long a poll waits for work before answering “nothing”
SESSION_LIMIT = 200 * 1024 * 1024
BUNDLE_LIMIT = 300 * 1024 * 1024
NAME_RE = re.compile(r"^[^\x00-\x1f]{1,60}$")

# Placeholders in a job's prompt and folders; the agent puts its own paths in their place.
CONTEXT_MARK = "{{NIGHTSHIFT_CONTEXT}}"
UPLOADS_MARK = "{{NIGHTSHIFT_UPLOADS}}"

# What goes into nightshift-agent.pyz: the agent and the stdlib-only modules it shares with the server.
AGENT_MODULES = ("__init__.py", "i18n.py", "i18n_ru.py", "claude_cli.py", "gitops.py", "sessions.py", "agent.py")


def hash_token(token: str) -> str:
    return hashlib.sha256(token.strip().encode("utf-8")).hexdigest()


def folder_slug(name: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", name.strip()).strip("-.")
    return slug[:80] or "project"


def build_agent_zip() -> bytes:
    """nightshift-agent.pyz: a zip Python runs directly (python3 nightshift-agent.pyz)."""
    source = Path(__file__).resolve().parent
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("__main__.py", "from app.agent import main\nmain()\n")
        for name in AGENT_MODULES:
            archive.write(source / name, f"app/{name}")
    return buffer.getvalue()


def tar_folder(folder: Path) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for path in sorted(folder.rglob("*")):
            if path.is_file() and not path.is_symlink():
                archive.add(str(path), arcname=str(path.relative_to(folder)), recursive=False)
    return buffer.getvalue()


class DeviceHub:
    """Devices, their tokens and the work waiting for them; the scheduler decides what runs where."""

    def __init__(self, db: Database):
        self.db = db
        self.seen: dict[int, float] = {}            # device id -> last request (monotonic wall time)
        self.running: dict[int, set[int]] = {}      # device id -> run ids the agent says it runs
        self._jobs: dict[int, list[dict]] = {}      # device id -> jobs not delivered yet
        self._stops: dict[int, dict[int, str]] = {} # device id -> run id -> interrupt | terminate | kill
        self._wakers: dict[int, asyncio.Event] = {}
        self.on_change: Any = None                  # set by the app: a device came online / went away

    # ------------------------------------------------------------------ devices and tokens
    def create(self, name: str) -> tuple[int, str]:
        name = (name or "").strip()
        if not NAME_RE.match(name):
            raise ValueError(tr("Give the device a name (up to 60 characters)"))
        token = TOKEN_PREFIX + secrets.token_urlsafe(32)
        device_id = self.db.insert("devices", name=name, token_hash=hash_token(token), created_at=utcnow())
        return device_id, token

    def new_token(self, device_id: int) -> str:
        token = TOKEN_PREFIX + secrets.token_urlsafe(32)
        self.db.update("devices", device_id, token_hash=hash_token(token))
        return token

    def rename(self, device_id: int, name: str) -> None:
        name = (name or "").strip()
        if not NAME_RE.match(name):
            raise ValueError(tr("Give the device a name (up to 60 characters)"))
        self.db.update("devices", device_id, name=name)

    def delete(self, device_id: int) -> None:
        self.db.run("DELETE FROM devices WHERE id = ?", (device_id,))
        for store in (self.seen, self.running, self._jobs, self._stops):
            store.pop(device_id, None)
        waker = self._wakers.pop(device_id, None)
        if waker is not None:
            waker.set()

    def authenticate(self, header: str | None) -> dict | None:
        if not header or not header.lower().startswith("bearer "):
            return None
        token = header[7:].strip()
        if not token.startswith(TOKEN_PREFIX) or len(token) > 200:
            return None
        return self.db.one("SELECT * FROM devices WHERE token_hash = ?", (hash_token(token),))

    def get(self, device_id: int | None) -> dict | None:
        if not device_id:
            return None
        return self.db.one("SELECT * FROM devices WHERE id = ?", (int(device_id),))

    def name(self, device_id: int | None) -> str:
        device = self.get(device_id)
        return device["name"] if device else tr("a removed device")

    # ------------------------------------------------------------------ presence
    def online(self, device_id: int | None) -> bool:
        return bool(device_id) and time.time() - self.seen.get(int(device_id), 0.0) < ONLINE_SECONDS

    def touch(self, device: dict, info: dict | None = None) -> None:
        was_online = self.online(device["id"])
        self.seen[device["id"]] = time.time()
        fields: dict[str, Any] = {"last_seen": utcnow()}
        if info:
            for key in ("platform", "root", "agent_version", "claude_version"):
                if isinstance(info.get(key), str):
                    fields[key] = info[key][:500]
            extra = {k: info[k] for k in ("hostname", "python", "git", "claude_auth") if k in info}
            fields["info"] = json.dumps(extra, ensure_ascii=False)[:4000]
        self.db.update("devices", device["id"], **fields)
        if not was_online and self.on_change is not None:
            self.on_change(device["id"])

    def public(self, device: dict, busy: dict[int, dict] | None = None) -> dict:
        try:
            info = json.loads(device.get("info") or "{}")
        except ValueError:
            info = {}
        return {
            "id": device["id"], "name": device["name"], "platform": device["platform"], "root": device["root"],
            "agent_version": device["agent_version"], "claude_version": device["claude_version"],
            "created_at": device["created_at"], "last_seen": device["last_seen"],
            "online": self.online(device["id"]), "info": info,
            "outdated": bool(device["agent_version"]) and device["agent_version"] != __version__,
            "running": (busy or {}).get(device["id"]),
        }

    def list(self) -> list[dict]:
        return self.db.all("SELECT * FROM devices ORDER BY name COLLATE NOCASE, id")

    # ------------------------------------------------------------------ work for the agent
    def _waker(self, device_id: int) -> asyncio.Event:
        if device_id not in self._wakers:
            self._wakers[device_id] = asyncio.Event()
        return self._wakers[device_id]

    def _wake(self, device_id: int) -> None:
        waker = self._wakers.get(device_id)
        if waker is not None:
            waker.set()

    def send_job(self, device_id: int, job: dict) -> None:
        self._jobs.setdefault(device_id, []).append(job)
        self._wake(device_id)

    def drop_job(self, device_id: int, run_id: int) -> bool:
        """Takes back a job the agent hasn't picked up yet; True when it was still waiting."""
        jobs = self._jobs.get(device_id) or []
        kept = [j for j in jobs if j["run_id"] != run_id]
        self._jobs[device_id] = kept
        return len(kept) != len(jobs)

    def send_stop(self, device_id: int, run_id: int, how: str) -> None:
        self._stops.setdefault(device_id, {})[run_id] = how
        self._wake(device_id)

    def take_stops(self, device_id: int) -> dict[str, str]:
        return {str(k): v for k, v in (self._stops.pop(device_id, None) or {}).items()}

    def clear_stop(self, device_id: int, run_id: int) -> None:
        (self._stops.get(device_id) or {}).pop(run_id, None)

    async def poll(self, device: dict, running: list[int], timeout: float = POLL_SECONDS) -> dict:
        """The agent's long poll: returns at once when there is a job or a stop, otherwise after timeout."""
        device_id = device["id"]
        self.running[device_id] = set(running)
        deadline = time.time() + max(0.0, timeout)
        while True:
            self.seen[device_id] = time.time()
            jobs = self._jobs.pop(device_id, None) or []
            stops = self.take_stops(device_id)
            if jobs or stops or time.time() >= deadline:
                return {"jobs": jobs, "stops": stops, "version": __version__}
            waker = self._waker(device_id)
            waker.clear()
            try:
                await asyncio.wait_for(waker.wait(), timeout=min(5.0, max(0.1, deadline - time.time())))
            except asyncio.TimeoutError:
                pass
            if self.get(device_id) is None:  # removed while waiting
                return {"jobs": [], "stops": {}, "version": __version__}
