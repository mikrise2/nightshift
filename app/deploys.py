"""The project's “Deploy” button: runs the project's deploy command in its folder, in the background.

One deploy per project at a time. The output goes to a log file, the outcome is kept in the database
(internal settings) so it survives a restart. While a deploy runs, the queue starts no task in the project,
and the button refuses while a task works there: both use the same working copy.

A deploy of Nightshift itself restarts the service (deploy/self-update.sh → `python -m app reload`). The
restart kills the deploy command with the rest of the service, so such a deploy is marked “restarted”
before the service goes down — that is how it is supposed to end.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import claude_cli, gitops
from .db import Database, Settings, utcnow
from .events import Activity, Broker
from .i18n import tr

if TYPE_CHECKING:
    from .notify import Notifier

log = logging.getLogger("nightshift.deploys")

KEEP_LOGS = 10           # per project
LOG_TAIL = 64 * 1024     # what the API returns at most
DEFAULT_TIMEOUT_MIN = 30


class DeployError(Exception):
    """The deploy can't start (no command, already running, …)."""


def state_key(project_id: int) -> str:
    return f"deploy:{project_id}"


class Deploys:
    def __init__(self, logs_dir: Path, db: Database, settings: Settings, broker: Broker, activity: Activity,
                 notifier: Notifier | None = None):
        self.logs_dir = logs_dir
        self.db = db
        self.settings = settings
        self.broker = broker
        self.activity = activity
        self.notifier = notifier
        self.running: dict[int, asyncio.subprocess.Process | None] = {}
        self._tasks: set[asyncio.Task] = set()
        self.on_finish: Any = None  # set by the app: called with the project id when a deploy ends
        self.cgroups: Any = None    # set by the app (cgroups.RunCgroups): the command runs in the service's deploy/

    # ------------------------------------------------------------------ state
    def state(self, project_id: int) -> dict[str, Any] | None:
        raw = self.settings.internal(state_key(project_id))
        if not raw:
            return None
        try:
            data = json.loads(raw)
        except ValueError:
            return None
        return data if isinstance(data, dict) else None

    def _save(self, project_id: int, data: dict[str, Any]) -> None:
        self.settings.set_internal(state_key(project_id), json.dumps(data, ensure_ascii=False))
        self.broker.publish("project", {"id": project_id})

    def public(self, project_id: int) -> dict[str, Any] | None:
        data = self.state(project_id)
        if data is None:
            return None
        out = {k: v for k, v in data.items() if k != "log_file"}
        out["running"] = project_id in self.running
        return out

    def log_tail(self, project_id: int) -> str:
        data = self.state(project_id) or {}
        name = data.get("log_file")
        if not name:
            return ""
        path = self.logs_dir / Path(str(name)).name
        try:
            with path.open("rb") as fh:
                size = fh.seek(0, os.SEEK_END)
                fh.seek(max(0, size - LOG_TAIL))
                text = fh.read().decode("utf-8", errors="replace")
        except OSError:
            return ""
        return text if size <= LOG_TAIL else "…\n" + text.split("\n", 1)[-1]

    def recover(self) -> None:
        """At start: a deploy that was “running” when the service went down did not finish here."""
        for row in self.db.all("SELECT key, value FROM settings WHERE key LIKE '\\_deploy:%' ESCAPE '\\'"):
            try:
                data = json.loads(row["value"])
                project_id = int(str(row["key"]).split(":", 1)[1])
            except (ValueError, IndexError):
                continue
            if isinstance(data, dict) and data.get("status") == "running":
                data.update(status="interrupted", finished_at=utcnow(),
                            error=tr("Nightshift stopped while the deploy was running: check the log and run it again if needed"))
                self.settings.set_internal(state_key(project_id), json.dumps(data, ensure_ascii=False))

    def mark_restart(self) -> list[int]:
        """The service restarts on request (`python -m app reload`): deploys running now are what asked for it."""
        marked = []
        for project_id in list(self.running):
            data = self.state(project_id) or {}
            if data.get("status") == "running":
                data.update(status="restarted", finished_at=utcnow(), error=None)
                self.settings.set_internal(state_key(project_id), json.dumps(data, ensure_ascii=False))
                marked.append(project_id)
        return marked

    # ------------------------------------------------------------------ run
    def check(self, project: dict, config: dict, require_clean: bool = True) -> str | None:
        """What must hold before a deploy (blocking git calls: run it in a thread). Returns the commit."""
        if not str(config.get("deploy_cmd") or "").strip():
            raise DeployError(tr("No deploy command: set it in the project settings"))
        if project["id"] in self.running:
            raise DeployError(tr("This project is already being deployed"))
        path = project["path"]
        if not Path(path).is_dir():
            raise DeployError(tr("Project folder not found: {path}", path=path))
        if not gitops.is_repo(path):
            return None
        if require_clean and gitops.porcelain(path):
            raise DeployError(tr("The project has uncommitted changes: commit them first "
                                 "(or turn the check off in the project settings)"))
        return gitops.head(path)

    def start(self, project: dict, config: dict, rev: str | None = None) -> dict[str, Any]:
        project_id = project["id"]
        command = str(config.get("deploy_cmd") or "").strip()
        if not command:
            raise DeployError(tr("No deploy command: set it in the project settings"))
        if project_id in self.running:
            raise DeployError(tr("This project is already being deployed"))
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        log_name = f"deploy-{project_id}-{time.strftime('%Y%m%d-%H%M%S')}-{int(time.time() * 1000) % 1000:03d}.log"
        timeout_min = int(config.get("deploy_timeout_min") or DEFAULT_TIMEOUT_MIN)
        data = {"status": "running", "started_at": utcnow(), "finished_at": None, "command": command,
                "rev": rev[:12] if rev else None, "exit_code": None, "error": None, "log_file": log_name,
                "timeout_min": timeout_min}
        self.running[project_id] = None
        self._save(project_id, data)
        self.activity.add(tr("“{name}”: deploy started", name=project['name']) + (f" ({data['rev'][:7]})" if rev else ""),
                          "info", project_id)
        task = asyncio.get_running_loop().create_task(self._run(project, command, log_name, timeout_min, data))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return self.public(project_id) or {}

    async def _run(self, project: dict, command: str, log_name: str, timeout_min: int, data: dict) -> None:
        project_id = project["id"]
        log_path = self.logs_dir / log_name
        env = claude_cli.child_env(dict(os.environ), "subscription", None)  # no service password or tokens
        env.pop("CLAUDECODE", None)
        code: int | None = None
        error: str | None = None
        try:
            with log_path.open("wb") as out:
                out.write(f"$ {command}\n".encode())
                out.flush()
                popen: dict[str, Any] = {"cwd": project["path"], "stdin": asyncio.subprocess.DEVNULL, "stdout": out,
                                         "stderr": asyncio.subprocess.STDOUT, "env": env, "start_new_session": True}
                if os.name == "nt":
                    proc = await asyncio.create_subprocess_shell(command, **popen)
                else:
                    args = ["/bin/sh", "-c", command]
                    if self.cgroups is not None and self.cgroups.active:
                        args = self.cgroups.wrap_deploy(args)  # only deploy/ may start the server's deploy units
                    proc = await asyncio.create_subprocess_exec(*args, **popen)
                self.running[project_id] = proc
                try:
                    code = await asyncio.wait_for(proc.wait(), timeout=timeout_min * 60)
                except asyncio.TimeoutError:
                    self._kill(proc)
                    await proc.wait()
                    error = tr("Timed out ({min} min): the command was stopped", min=timeout_min)
                except asyncio.CancelledError:
                    self._kill(proc)
                    raise
        except OSError as exc:
            error = tr("Could not start the command: {error}", error=exc)
        finally:
            self.running.pop(project_id, None)
            if self.on_finish:
                self.on_finish(project_id)
        current = self.state(project_id) or {}
        if current.get("status") != "running" or current.get("log_file") != log_name:
            return  # already marked (a restart asked by this deploy)
        ok = error is None and code == 0
        if error is None and code != 0:
            error = tr("The command exited with code {code}", code=code)
        data.update(status="success" if ok else "failed", finished_at=utcnow(), exit_code=code, error=error)
        self._save(project_id, data)
        self._prune(project_id)
        if ok:
            self.activity.add(tr("“{name}”: deploy succeeded", name=project['name']), "success", project_id)
            if self.notifier:
                await self.notifier.send("done", "🚀 " + tr("{name}: deploy succeeded", name=project['name']))
        else:
            self.activity.add(tr("“{name}”: deploy failed — {error}", name=project['name'], error=error), "error", project_id)
            if self.notifier:
                await self.notifier.send("failed", "🔴 " + tr("{name}: deploy failed — {error}", name=project['name'], error=error),
                                         detail=self.log_tail(project_id)[-3000:])

    @staticmethod
    def _kill(proc: asyncio.subprocess.Process) -> None:
        if not hasattr(os, "killpg"):  # Windows: no process groups
            try:
                proc.kill()
            except (ProcessLookupError, OSError):
                pass
            return
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            return
        # a second, harder signal if the group is still there a bit later
        loop = asyncio.get_running_loop()
        loop.call_later(5, lambda: _killpg_quiet(proc.pid, signal.SIGKILL))

    def _prune(self, project_id: int) -> None:
        logs = sorted(self.logs_dir.glob(f"deploy-{project_id}-*.log"))
        for old in logs[:-KEEP_LOGS]:
            try:
                old.unlink()
            except OSError:
                continue

    async def shutdown(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)


def _killpg_quiet(pid: int, sig: int) -> None:
    try:
        os.killpg(pid, sig)
    except (ProcessLookupError, PermissionError, OSError):
        pass
