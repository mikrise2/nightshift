"""Memory Nightshift's own processes use, against the limit they live under.

On the server Nightshift runs in a systemd unit with MemoryHigh/MemoryMax: when two heavy runs (a build and
a test suite with a database) meet that limit, every process of the unit stalls in memory reclaim and nothing
moves for hours. The scheduler reads this before starting another run next to a running one, and pauses
the newest run when the unit stays at its limit.
"""
from __future__ import annotations

import os
import signal
import time
from dataclasses import dataclass
from pathlib import Path

from .i18n import tr

MB = 1024 * 1024


@dataclass
class MemState:
    used: int        # bytes the unit (or the machine) really uses: memory.current minus inactive page cache
    limit: int       # bytes it may use: MemoryHigh/MemoryMax of the unit, else the machine's RAM
    pressure: float  # PSI "full avg10": % of the last 10 s every task stalled waiting for memory; -1 unknown
    source: str      # "cgroup" | "system"

    @property
    def pct(self) -> float:
        return 100.0 * self.used / self.limit if self.limit else 0.0

    def text(self) -> str:
        return tr("{used} of {limit} MB used", used=self.used // MB, limit=self.limit // MB)

    def payload(self) -> dict:
        return {"used_mb": self.used // MB, "limit_mb": self.limit // MB, "pct": round(self.pct, 1),
                "pressure": self.pressure, "source": self.source}


def _read(path: Path) -> str | None:
    try:
        return path.read_text().strip()
    except OSError:
        return None


def _num(text: str | None) -> int | None:
    try:
        return int(text) if text is not None else None
    except ValueError:
        return None  # "max": no limit


def _pressure(path: Path) -> float:
    for line in (_read(path) or "").splitlines():
        if line.startswith("full "):
            for part in line.split():
                if part.startswith("avg10="):
                    try:
                        return float(part[len("avg10="):])
                    except ValueError:
                        return -1.0
    return -1.0


def cgroup_dir() -> Path | None:
    for line in (_read(Path("/proc/self/cgroup")) or "").splitlines():
        if line.startswith("0::"):
            folder = Path("/sys/fs/cgroup") / line[3:].lstrip("/")
            return folder if (folder / "memory.current").exists() else None
    return None


def read() -> MemState | None:
    folder = cgroup_dir()
    if folder is not None:
        current = _num(_read(folder / "memory.current"))
        limits = [n for n in (_num(_read(folder / "memory.high")), _num(_read(folder / "memory.max"))) if n]
        if current is not None and limits:
            stat: dict[str, int] = {}
            for line in (_read(folder / "memory.stat") or "").splitlines():
                key, _, value = line.partition(" ")
                if value.isdigit():
                    stat[key] = int(value)
            used = max(0, current - stat.get("inactive_file", 0))  # cache the kernel drops first doesn't count
            return MemState(used, min(limits), _pressure(folder / "memory.pressure"), "cgroup")
    info: dict[str, int] = {}
    for line in (_read(Path("/proc/meminfo")) or "").splitlines():
        key, _, rest = line.partition(":")
        parts = rest.split()
        if parts and parts[0].isdigit():
            info[key] = int(parts[0]) * 1024
    total = info.get("MemTotal")
    if not total:
        return None
    return MemState(total - info.get("MemAvailable", 0), total, _pressure(Path("/proc/pressure/memory")), "system")


# ------------------------------------------------------------------ leftovers of a finished run
RUN_MARK = "NIGHTSHIFT_RUN_ID"


def run_processes(run_id: int) -> list[int]:
    """Our processes that a run started and that are still alive (found by the environment mark every child
    inherits — daemons such as a test database included)."""
    mark = f"{RUN_MARK}={run_id}".encode()
    found: list[int] = []
    me = os.getpid()
    try:
        entries = os.listdir("/proc")
    except OSError:
        return found
    for entry in entries:
        if not entry.isdigit() or int(entry) == me:
            continue
        try:
            with open(f"/proc/{entry}/environ", "rb") as handle:
                if mark in handle.read().split(b"\0"):
                    found.append(int(entry))
        except OSError:
            continue
    return found


def kill_run_tools(run_id: int, keep: int) -> int:
    """SIGKILL what a run started (tests, databases, builds) but not Claude itself (`keep`): the fastest way to
    give memory back when the service is stalling; Claude then gets a failed tool call and can stop cleanly."""
    killed = 0
    for pid in run_processes(run_id):
        if pid == keep:
            continue
        try:
            os.kill(pid, signal.SIGKILL)
            killed += 1
        except (ProcessLookupError, PermissionError, OSError):
            pass
    return killed


def kill_leftovers(run_id: int, pgid: int | None = None, grace: float = 8.0) -> int:
    """SIGTERM what a finished run left running (its process group and anything carrying its mark), SIGKILL
    whatever is still there after `grace` seconds. Returns how many processes were found."""
    if os.name == "nt":
        return 0
    targets = set(run_processes(run_id))
    if pgid:
        try:
            os.killpg(pgid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            pass
    for pid in targets:
        try:
            os.kill(pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            pass
    if not targets and not pgid:
        return 0
    deadline = time.time() + grace
    while time.time() < deadline:
        alive = [pid for pid in targets if _alive(pid)]
        if not alive and not (pgid and _group_alive(pgid)):
            break
        time.sleep(0.5)
    for pid in targets:
        if _alive(pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                pass
    if pgid and _group_alive(pgid):
        try:
            os.killpg(pgid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            pass
    return len(targets)


def _alive(pid: int) -> bool:
    try:
        with open(f"/proc/{pid}/stat", "rb") as handle:
            return handle.read().split(b") ", 1)[-1][:1] != b"Z"
    except OSError:
        return False


def _group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
        return True
    except (ProcessLookupError, PermissionError, OSError):
        return False
