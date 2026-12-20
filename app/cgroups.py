"""A memory fence between Nightshift and the work it runs.

Under systemd with `Delegate=yes` the service owns its cgroup subtree. At start Nightshift moves itself into
`app/` and runs every Claude CLI in `runs/run-<id>/`, below `runs/` with a hard `memory.max`. A task that needs
more memory than that gets its biggest process (a test suite, a build) killed by the kernel right away — the
dashboard, the scheduler and the rest of the server keep working instead of all of them stalling in reclaim.
Each run's cgroup also gives a reliable way to stop everything the run left behind (cgroup.kill).

Without a delegated cgroup (Docker, a laptop, Windows) nothing changes: `active` stays False.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

from . import memguard
from .i18n import tr

log = logging.getLogger("nightshift.cgroups")

MB = 1024 * 1024
RESERVE = 160 * MB  # left to Nightshift itself (python, git, health checks) inside the service limit
MIN_RUNS = 256 * MB
TOOL_OOM_ADJ = 1000  # shell commands of a run go first when memory runs out, before the Claude CLI itself


def _write(path: Path, value: str) -> bool:
    try:
        path.write_text(value)
        return True
    except OSError as exc:
        log.info("cgroup: cannot write %s (%s)", path, exc)
        return False


def _read(path: Path) -> str:
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def _num(text: str) -> int | None:
    return int(text) if text.isdigit() else None


class RunCgroups:
    def __init__(self) -> None:
        self.root: Path | None = None      # the service's own cgroup
        self.runs: Path | None = None      # parent of every run, carries memory.max
        self.limit = 0                     # bytes runs may use together
        self._note: tuple[str, dict] = ("no delegated cgroup (systemd Delegate=yes): no memory limit for tasks", {})

    @property
    def active(self) -> bool:
        return self.runs is not None

    @property
    def note(self) -> str:
        """How tasks are fenced, in the interface language."""
        return tr(self._note[0], **self._note[1])

    # ------------------------------------------------------------------ setup
    def setup(self, limit_mb: int = 0, root: Path | None = None) -> None:
        """Move Nightshift into app/ and prepare runs/ with a memory limit. Safe to call again (new limit)."""
        if os.name == "nt":
            return
        if self.runs is not None:  # already set up: only the limit may change
            self._apply_limit(limit_mb)
            return
        if root is None:
            root = memguard.cgroup_dir()
            # Only the service's own cgroup (systemd puts the main process there at start). Anything below it —
            # a task's runs/run-<id>, the deploy button's deploy/ — is not ours to rearrange: the test suite run by a
            # task or by a deploy starts apps of its own there.
            if root is None or not root.name.endswith(".service"):
                return
        if not (os.access(root, os.W_OK) and os.access(root / "cgroup.procs", os.W_OK)
                and os.access(root / "cgroup.subtree_control", os.W_OK)):
            return
        if "memory" not in _read(root / "cgroup.controllers").split():
            return
        app = root / "app"
        try:
            app.mkdir(exist_ok=True)
        except OSError as exc:
            log.info("cgroup: cannot create %s (%s)", app, exc)
            return
        # every process of the service (normally just this one) goes to app/: a cgroup that hands controllers
        # to children may not keep processes itself
        for pid in _read(root / "cgroup.procs").split():
            _write(app / "cgroup.procs", pid)
        if "memory" not in _read(root / "cgroup.subtree_control").split():
            if not _write(root / "cgroup.subtree_control", "+memory"):
                return
        runs = root / "runs"
        try:
            runs.mkdir(exist_ok=True)
        except OSError:
            return
        self.root, self.runs = root, runs
        if (runs / "memory.swap.max").exists():
            _write(runs / "memory.swap.max", "0")
        if "memory" not in _read(runs / "cgroup.subtree_control").split():
            _write(runs / "cgroup.subtree_control", "+memory")  # per-run memory.current / memory.events
        self._apply_limit(limit_mb)
        self.prune()

    def _apply_limit(self, limit_mb: int) -> None:
        if self.root is None or self.runs is None:
            return
        service = [n for n in (_num(_read(self.root / "memory.high")), _num(_read(self.root / "memory.max"))) if n]
        ceiling = min(service) if service else self._ram()
        limit = limit_mb * MB if limit_mb > 0 else max(MIN_RUNS, ceiling - RESERVE)
        limit = min(limit, ceiling)
        if _write(self.runs / "memory.max", str(limit)):
            self.limit = limit
            self._note = ("tasks run in a cgroup of their own: together no more than {limit} MB (the service limit is "
                          "{ceiling} MB); when memory runs out, the kernel stops the heaviest process of a task",
                          {"limit": limit // MB, "ceiling": ceiling // MB})
            log.info("cgroup: runs limited to %d MB", limit // MB)

    @staticmethod
    def _ram() -> int:
        for line in _read(Path("/proc/meminfo")).splitlines():
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) * 1024
        return 2048 * MB

    # ------------------------------------------------------------------ runs
    def run_dir(self, run_id: int) -> Path | None:
        return self.runs / f"run-{run_id}" if self.runs is not None else None

    def wrap(self, run_id: int, cmd: list[str]) -> list[str]:
        """The command, started inside runs/run-<id> (a shell moves itself there, then execs the CLI)."""
        folder = self.run_dir(run_id)
        if folder is None:
            return cmd
        try:
            folder.mkdir(exist_ok=True)
        except OSError as exc:
            log.warning("cgroup: cannot create %s (%s) — the run is not fenced", folder, exc)
            return cmd
        return ["/bin/sh", "-c", 'echo $$ > "$0" 2>/dev/null; exec "$@"', str(folder / "cgroup.procs"), *cmd]

    def wrap_deploy(self, cmd: list[str]) -> list[str]:
        """The command of the “🚀 Deploy” button, started inside deploy/. Only processes of that cgroup (with the
        service's main process as their ancestor) may start the server's deploy units (deploy/server/caller-check):
        not a task (runs/), and nothing else Nightshift runs in app/ — health checks, git with the projects' hooks,
        remote-control sessions."""
        if self.root is None:
            return cmd
        folder = self.root / "deploy"
        try:
            folder.mkdir(exist_ok=True)
        except OSError as exc:
            log.warning("cgroup: cannot create %s (%s) — the deploy can't start server deploy units", folder, exc)
            return cmd
        return ["/bin/sh", "-c", 'echo $$ > "$0" 2>/dev/null; exec "$@"', str(folder / "cgroup.procs"), *cmd]

    def processes(self, run_id: int) -> list[int]:
        folder = self.run_dir(run_id)
        if folder is None:
            return []
        pids: list[int] = []
        for path in [folder, *sorted(p for p in folder.rglob("*") if p.is_dir())] if folder.exists() else []:
            pids += [int(p) for p in _read(path / "cgroup.procs").split() if p.isdigit()]
        return pids

    def oom_kills(self, run_id: int) -> int:
        folder = self.run_dir(run_id)
        if folder is None:
            return 0
        for line in _read(folder / "memory.events").splitlines():
            if line.startswith("oom_kill "):
                return int(line.split()[1])
        return 0

    def kill_all(self, run_id: int) -> int:
        """Kill everything still running in the run's cgroup (daemons that left its process group too)."""
        pids = self.processes(run_id)
        folder = self.run_dir(run_id)
        if not pids or folder is None:
            return 0
        if not ((folder / "cgroup.kill").exists() and _write(folder / "cgroup.kill", "1")):
            for pid in pids:
                try:
                    os.kill(pid, 9)
                except OSError:
                    pass
        return len(pids)

    def remove(self, run_id: int) -> None:
        folder = self.run_dir(run_id)
        if folder is not None and folder.exists() and not self.processes(run_id):
            try:
                folder.rmdir()
            except OSError:
                pass

    def prune(self) -> None:
        """Remove empty cgroups of runs that are over."""
        if self.runs is None:
            return
        for folder in self.runs.glob("run-*"):
            if not _read(folder / "cgroup.procs"):
                try:
                    folder.rmdir()
                except OSError:
                    pass

    def reading(self) -> memguard.MemState | None:
        """Memory the runs use together, against their limit."""
        if self.runs is None or not self.limit:
            return None
        current = _num(_read(self.runs / "memory.current"))
        if current is None:
            return None
        inactive = 0
        for line in _read(self.runs / "memory.stat").splitlines():
            if line.startswith("inactive_file "):
                inactive = int(line.split()[1])
        return memguard.MemState(max(0, current - inactive), self.limit,
                                 memguard._pressure(self.runs / "memory.pressure"), "runs")


def tool_env_script(data_dir: Path) -> Path:
    """A BASH_ENV file: every shell command a run starts raises its own OOM score, so under memory pressure the
    kernel kills a test suite or a build before the Claude CLI (raising it needs no privileges)."""
    path = data_dir / "tool-env.sh"
    content = f"echo {TOOL_OOM_ADJ} > /proc/self/oom_score_adj 2>/dev/null || :\n"
    if _read(path) != content.strip():
        path.write_text(content)
    return path
