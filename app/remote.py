"""Remote Control servers (`claude remote-control`) supervised per project.

With Remote Control on, the project folder shows up as a computer in the Claude app
(claude.ai/code and the phone app): its sessions are visible on every device and new sessions can
be started there, while Claude itself runs on this server. Those sessions use the same plan limits,
so Nightshift stops the servers when the week reaches the cap and starts them again after the reset.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import signal
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import claude_cli
from .config import Config
from .db import Database, Settings
from .events import Activity, Broker
from .i18n import tr
from .projects import load_config as load_project_config
from .sessions import trust_folder
from .usage import weekly_level

log = logging.getLogger("nightshift.remote")

URL_RE = re.compile(r"https://claude\.ai/[^\s\"'<>)\]]+")
BACKOFF = (10, 30, 120, 300, 900)


@dataclass
class RemoteServer:
    project_id: int
    name: str
    path: str
    signature: tuple
    proc: subprocess.Popen | None = None
    state: str = "stopped"            # stopped | starting | running | stopping | paused | error
    reason: str = ""
    until: float | None = None
    url: str | None = None
    output: deque = field(default_factory=lambda: deque(maxlen=150))
    started_at: float | None = None
    failures: int = 0
    retry_at: float | None = None
    stopping: bool = False

    def public(self) -> dict[str, Any]:
        return {
            "project_id": self.project_id, "name": self.name, "path": self.path, "state": self.state,
            "reason": self.reason, "until": self.until, "url": self.url, "started_at": self.started_at,
            "retry_at": self.retry_at, "pid": self.proc.pid if self.proc and self.proc.poll() is None else None,
            "output": list(self.output)[-40:],
        }


class RemoteControl:
    LOOP_SECONDS = 20.0

    def __init__(self, cfg: Config, db: Database, settings: Settings, scheduler: Any, broker: Broker,
                 activity: Activity):
        self.cfg = cfg
        self.db = db
        self.settings = settings
        self.scheduler = scheduler
        self.broker = broker
        self.activity = activity
        self.servers: dict[int, RemoteServer] = {}
        self._wake: asyncio.Event | None = None
        self._task: asyncio.Task | None = None
        self._stopping = False
        self._lock: asyncio.Lock | None = None  # created in start(), inside the event loop

    # ------------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        self._wake = asyncio.Event()
        self._lock = asyncio.Lock()
        self._task = asyncio.create_task(self._loop(), name="nightshift-remote")

    async def shutdown(self) -> None:
        self._stopping = True
        if self._task:
            self._task.cancel()
        await asyncio.gather(*(self._stop(server, tr("The service is stopping"), "stopped") for server in list(self.servers.values())),
                             return_exceptions=True)

    def wake(self) -> None:
        if self._wake is not None:
            self._wake.set()

    async def _loop(self) -> None:
        while not self._stopping:
            try:
                await self.sync()
            except Exception:  # noqa: BLE001 - keep supervising whatever happens
                log.exception("remote control sync failed")
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=self.LOOP_SECONDS)
            except asyncio.TimeoutError:
                pass
            self._wake.clear()

    def payload(self) -> dict[str, Any]:
        return {"servers": [s.public() for s in self.servers.values()]}

    def _publish(self) -> None:
        self.broker.publish("remote", self.payload())

    # ------------------------------------------------------------------ desired state
    def _desired(self) -> dict[int, tuple[dict, dict]]:
        result = {}
        for row in self.db.all("SELECT id, name, path, config FROM projects WHERE archived = 0"):
            pcfg = load_project_config(row["config"])
            if pcfg["remote_control"]:
                result[row["id"]] = (row, pcfg)
        return result

    def _limit_state(self, running: bool) -> tuple[bool, str, float | None]:
        """(allowed, reason, until). Running servers stop at the weekly cap; stopped ones start
        again only below cap minus the start reserve, so they don't flap around the threshold."""
        s = self.settings.all()
        if self.scheduler.auth_problem is not None:
            return False, self.scheduler.auth_problem["reason"], None
        if s["billing_mode"] == "api":
            return False, tr("API credits mode is on, and Remote Control works only with the subscription"), None
        usage = self.scheduler.usage
        now = time.time()
        if s["block_overage"] and usage.overage_active:
            return False, tr("Paid extra usage switched on"), None
        week_pct, window = weekly_level(usage, None, now)
        if week_pct is None:
            if s["unknown_usage"] == "wait":
                return False, tr("No data on the weekly limit: waiting for the limits check"), None
            return True, "", None
        cap = float(s["weekly_cap"])
        threshold = cap if running else cap - float(s["start_reserve"])
        if week_pct >= threshold:
            until = window.resets_at if window else None
            return False, tr("Week: {week}% (threshold {cap}%): Remote Control is off until the reset", week=f"{week_pct:.0f}", cap=f"{cap:.0f}"), until
        return True, "", None

    def _recent_activity(self, since: float) -> bool:
        """Did any Remote Control project's session change since `since`?"""
        paths = [s.path.rstrip("/") + "/" for s in self.servers.values() if s.state == "running"]
        if not paths:
            return False
        for info in self.scheduler.sessions.scan():
            if info.mtime > since and (info.cwd.rstrip("/") + "/").startswith(tuple(paths)):
                return True
        return False

    async def _maybe_probe(self) -> None:
        """Keep the weekly number fresh while Remote Control sessions are actually being used."""
        s = self.settings.all()
        minutes = int(s["probe_during_run_min"]) or 15
        if not s["probe_enabled"]:
            return
        usage = self.scheduler.usage
        last = usage.last_update or 0.0
        now = time.time()
        if last == 0.0:
            await self.scheduler.probe(reason=tr("for Remote Control"))
            return
        if now - last >= minutes * 60 and self.scheduler._probe_due(now):
            if await asyncio.to_thread(self._recent_activity, last):
                await self.scheduler.probe(reason=tr("while Remote Control is working"))

    async def sync(self) -> None:
        async with self._lock:
            desired = self._desired()
            for project_id in list(self.servers):
                if project_id not in desired:
                    server = self.servers.pop(project_id)
                    await self._stop(server, tr("Switched off in the project settings"), "stopped")
            if not desired:
                self._publish()
                return
            await self._maybe_probe()
            now = time.time()
            s = self.settings.all()
            for project_id, (row, pcfg) in desired.items():
                mode = pcfg["rc_permission_mode"] or s["default_permission_mode"]
                signature = (row["path"], row["name"], pcfg["rc_spawn"], int(pcfg["rc_capacity"]), mode)
                server = self.servers.get(project_id)
                if server is None:
                    server = RemoteServer(project_id=project_id, name=row["name"], path=row["path"], signature=signature)
                    self.servers[project_id] = server
                elif server.signature != signature:
                    await self._stop(server, tr("The settings changed: restarting"), "stopped")
                    server.name, server.path, server.signature = row["name"], row["path"], signature
                    server.failures, server.retry_at = 0, None
                alive = server.proc is not None and server.proc.poll() is None
                allowed, reason, until = self._limit_state(running=alive)
                if not allowed:
                    if alive:
                        await self._stop(server, reason, "paused", until)
                        self.activity.add(tr("Remote Control “{name}” is off: {reason}", name=server.name, reason=reason), "warn", project_id)
                    elif server.state != "paused" or server.reason != reason:
                        server.state, server.reason, server.until = "paused", reason, until
                    continue
                if alive:
                    continue
                if server.retry_at and now < server.retry_at:
                    continue
                await self._spawn(server, pcfg, mode)
            self._publish()

    # ------------------------------------------------------------------ processes
    async def _spawn(self, server: RemoteServer, pcfg: dict, mode: str) -> None:
        path = Path(server.path)
        if not path.is_dir():
            server.state, server.reason = "error", tr("Project folder not found: {path}", path=server.path)
            server.retry_at = time.time() + 300
            return
        if not await asyncio.to_thread(trust_folder, str(path)):
            server.output.append(tr("Could not mark the folder as trusted in ~/.claude.json"))
        args = claude_cli.remote_control_command(self.cfg.claude_bin, f"{server.name} · Nightshift",
                                                 pcfg["rc_spawn"], int(pcfg["rc_capacity"]), mode)
        env = claude_cli.login_env(dict(os.environ))
        popen: dict[str, Any] = {"cwd": str(path), "env": env, "stdin": subprocess.DEVNULL,
                                 "stdout": subprocess.PIPE, "stderr": subprocess.STDOUT}
        if os.name == "nt":
            popen["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
        else:
            popen["start_new_session"] = True
        try:
            proc = subprocess.Popen(args, **popen)
        except OSError as exc:
            server.state, server.reason = "error", tr("Could not start Claude Code: {error}", error=exc)
            server.retry_at = time.time() + 300
            return
        server.proc, server.state, server.reason, server.url, server.until = proc, "starting", tr("Starting…"), None, None
        server.started_at, server.stopping = time.time(), False
        server.output.append(f'$ claude remote-control --name "{server.name} · Nightshift" --spawn {pcfg["rc_spawn"]}')
        threading.Thread(target=self._pump, args=(server, proc), daemon=True).start()
        asyncio.get_running_loop().create_task(self._watch(server, proc))
        self.activity.add(tr("Remote Control “{name}” is starting", name=server.name), "info", server.project_id)

    def _pump(self, server: RemoteServer, proc: subprocess.Popen) -> None:
        assert proc.stdout is not None
        for raw in iter(proc.stdout.readline, b""):
            line = claude_cli.strip_ansi(raw.decode("utf-8", "replace")).rstrip()
            if not line.strip():
                continue
            server.output.append(line[:500])
            match = URL_RE.search(line)
            if match:
                server.url = match.group(0).rstrip(".,")

    async def _watch(self, server: RemoteServer, proc: subprocess.Popen) -> None:
        while proc.poll() is None:
            if server.proc is proc and server.state == "starting" and (server.url or time.time() - (server.started_at or 0) > 8):
                server.state, server.reason = "running", ""
                server.retry_at = None
                self._publish()
            await asyncio.sleep(1.0)
        code = proc.returncode
        if server.proc is not proc:
            return
        server.proc = None
        if server.stopping:
            return
        ran = time.time() - (server.started_at or time.time())
        server.failures = 1 if ran > 600 else server.failures + 1
        tail = " ".join(list(server.output)[-4:])
        if claude_cli.looks_like_auth_error(tail) or "subscription auth" in tail or "setup-token" in tail or "auth login" in tail:
            reason = tr("Remote Control needs a full sign-in to Claude on the server (claude auth login)")
        elif "not trusted" in tail.lower():
            reason = tr("The folder is not marked as trusted for Claude Code")
        else:
            reason = tr("Remote Control exited (code {code})", code=code)
        delay = BACKOFF[min(server.failures - 1, len(BACKOFF) - 1)]
        server.state, server.reason, server.retry_at = "error", reason, time.time() + delay
        self.activity.add(tr("Remote Control “{name}”: {reason}. Retrying in {min} min.", name=server.name, reason=reason, min=delay // 60 or 1), "warn",
                          server.project_id)
        self._publish()

    async def _stop(self, server: RemoteServer, reason: str, state: str, until: float | None = None) -> None:
        proc = server.proc
        server.stopping = True
        if proc is not None and proc.poll() is None:
            server.state, server.reason = "stopping", reason
            self._publish()
            self._signal(proc, signal.SIGINT)
            for _ in range(40):
                if proc.poll() is not None:
                    break
                await asyncio.sleep(0.5)
            if proc.poll() is None:
                self._signal(proc, signal.SIGTERM)
                await asyncio.sleep(5)
            if proc.poll() is None:
                self._signal(proc, signal.SIGKILL)
        server.proc = None
        server.state, server.reason, server.until = state, reason, until
        if state != "paused":
            server.url = None
        self._publish()

    @staticmethod
    def _signal(proc: subprocess.Popen, sig: int) -> None:
        try:
            if os.name == "nt":
                proc.terminate()
            else:
                os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError, OSError):
            pass

    async def restart(self, project_id: int) -> None:
        server = self.servers.get(project_id)
        if server is not None:
            await self._stop(server, tr("Restart"), "stopped")
            server.failures, server.retry_at = 0, None
        self.wake()
