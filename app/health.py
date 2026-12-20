"""Project health checks, server metrics and the public Anthropic status page."""
from __future__ import annotations

import json
import os
import shutil
import ssl
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .claude_cli import safe_env
from .i18n import tr

try:  # optional, gives CPU/RAM numbers on every OS
    import psutil  # type: ignore
except ImportError:  # pragma: no cover
    psutil = None

USER_AGENT = "Nightshift/1.0 (+self-hosted)"
STATUS_URLS = (
    "https://status.claude.com/api/v2/summary.json",
    "https://status.anthropic.com/api/v2/summary.json",
)


def _snippet(content_type: str, body: bytes) -> str:
    """A short answer of a JSON or plain-text endpoint (a health or version endpoint), one line."""
    kind = (content_type or "").split(";")[0].strip().lower()
    if not (kind.endswith("json") or kind == "text/plain") or not body:
        return ""
    text = " ".join(body[:400].decode("utf-8", "replace").split())
    return text[:160] + ("…" if len(text) > 160 else "")


def check_url(url: str, timeout: float = 8.0) -> dict[str, Any]:
    started = time.monotonic()
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT}, method="GET")
    snippet = ""
    try:
        with urllib.request.urlopen(request, timeout=timeout, context=ssl.create_default_context()) as resp:
            code = resp.status
            snippet = _snippet(resp.headers.get("Content-Type", ""), resp.read(2048))
    except urllib.error.HTTPError as exc:
        code = exc.code
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return {"type": "url", "target": url, "ok": False, "detail": str(getattr(exc, "reason", exc))[:300],
                "ms": round((time.monotonic() - started) * 1000)}
    ok = 200 <= code < 400
    return {"type": "url", "target": url, "ok": ok, "detail": f"HTTP {code}" + (f" · {snippet}" if snippet else ""),
            "ms": round((time.monotonic() - started) * 1000)}


def _fmt_mem(value: str) -> str:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return ""
    if n <= 0 or n >= 2 ** 63 - 1:
        return ""
    return tr("{n} MB", n=f"{n / 1024 / 1024:.0f}")


def check_service(unit: str, timeout: float = 15.0) -> dict[str, Any]:
    """A systemd unit: active or not, since when, how much memory. No shell: the unit name is an argument."""
    started = time.monotonic()
    props = ("LoadState", "ActiveState", "SubState", "ActiveEnterTimestamp", "MemoryCurrent", "Description")
    try:
        proc = subprocess.run(["systemctl", "show", "--no-pager", *[f"-p{p}" for p in props], "--", unit],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                              stdin=subprocess.DEVNULL, env=safe_env())
    except FileNotFoundError:
        return {"type": "service", "target": unit, "ok": False, "detail": tr("systemctl not found: service checks work on Linux with systemd"), "ms": 0}
    except subprocess.TimeoutExpired:
        return {"type": "service", "target": unit, "ok": False, "detail": tr("systemctl did not answer in time"),
                "ms": round((time.monotonic() - started) * 1000)}
    values = dict(line.split("=", 1) for line in proc.stdout.splitlines() if "=" in line)
    ms = round((time.monotonic() - started) * 1000)
    if proc.returncode != 0 or values.get("LoadState") == "not-found":
        detail = tr("service not found") if values.get("LoadState") == "not-found" else (proc.stderr.strip() or tr("systemctl error"))[:300]
        return {"type": "service", "target": unit, "ok": False, "detail": detail, "ms": ms}
    state, sub = values.get("ActiveState", "?"), values.get("SubState", "")
    parts = [f"{state} ({sub})" if sub else state]
    if state == "active" and values.get("ActiveEnterTimestamp"):
        parts.append(tr("since {time}", time=values['ActiveEnterTimestamp']))
    memory = _fmt_mem(values.get("MemoryCurrent", ""))
    if memory:
        parts.append(memory)
    if values.get("Description"):
        parts.append(values["Description"][:120])
    return {"type": "service", "target": unit, "ok": state == "active", "detail": " · ".join(parts), "ms": ms}


def check_command(command: str, cwd: str, timeout: float = 30.0) -> dict[str, Any]:
    started = time.monotonic()
    try:
        proc = subprocess.run(
            command, shell=True, cwd=cwd if Path(cwd).is_dir() else None, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout, stdin=subprocess.DEVNULL,
            env=safe_env(),  # the command is the project's own script: a task may have changed it
        )
        output = (proc.stdout + ("\n" + proc.stderr if proc.stderr.strip() else "")).strip()
        return {"type": "cmd", "target": command, "ok": proc.returncode == 0,
                "detail": (tr("exit code {code}", code=proc.returncode) + "\n" + output[-1500:]).strip(),
                "ms": round((time.monotonic() - started) * 1000)}
    except subprocess.TimeoutExpired:
        return {"type": "cmd", "target": command, "ok": False, "detail": tr("timed out"),
                "ms": round((time.monotonic() - started) * 1000)}
    except OSError as exc:
        return {"type": "cmd", "target": command, "ok": False, "detail": str(exc)[:300], "ms": 0}


def check_project(project: dict, config: dict) -> dict[str, Any] | None:
    checks = []
    for unit in [u.strip() for u in str(config.get("services") or "").splitlines() if u.strip()]:
        checks.append(check_service(unit))
    for url in [u.strip() for u in str(config.get("health_url") or "").splitlines() if u.strip()]:
        checks.append(check_url(url))
    command = str(config.get("health_cmd") or "").strip()
    if command:
        checks.append(check_command(command, project["path"]))
    path_ok = Path(project["path"]).is_dir()
    if not checks:
        return {"ok": path_ok, "checks": [], "path_ok": path_ok, "configured": False}
    return {"ok": path_ok and all(c["ok"] for c in checks), "checks": checks, "path_ok": path_ok, "configured": True}


def _meminfo() -> dict[str, int]:
    values: dict[str, int] = {}
    try:
        with open("/proc/meminfo", encoding="ascii") as fh:
            for line in fh:
                key, _, rest = line.partition(":")
                values[key] = int(rest.strip().split()[0]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return values


def host_metrics(paths: list[Path]) -> dict[str, Any]:
    data: dict[str, Any] = {"platform": os.name}
    try:
        data["load"] = [round(x, 2) for x in os.getloadavg()]
    except (AttributeError, OSError):
        data["load"] = None
    data["cpus"] = os.cpu_count()
    if psutil is not None:
        try:
            data["cpu_pct"] = psutil.cpu_percent(interval=None)
            vm = psutil.virtual_memory()
            data["mem"] = {"total": vm.total, "used": vm.total - vm.available, "pct": vm.percent}
            data["uptime_s"] = round(time.time() - psutil.boot_time())
        except Exception:  # noqa: BLE001 - metrics are best effort
            pass
    if "mem" not in data:
        info = _meminfo()
        if info.get("MemTotal"):
            used = info["MemTotal"] - info.get("MemAvailable", 0)
            data["mem"] = {"total": info["MemTotal"], "used": used, "pct": round(used * 100 / info["MemTotal"], 1)}
    disks = []
    seen: set[int] = set()
    for path in paths:
        try:
            if not path.exists():
                continue
            dev = path.stat().st_dev
            if dev in seen:
                continue
            seen.add(dev)
            usage = shutil.disk_usage(path)
            disks.append({"path": str(path), "total": usage.total, "used": usage.used,
                          "pct": round(usage.used * 100 / usage.total, 1) if usage.total else None})
        except OSError:
            continue
    data["disks"] = disks
    return data


class AnthropicStatus:
    """Cached summary of the public Statuspage of Anthropic."""

    def __init__(self, ttl: float = 300.0):
        self.ttl = ttl
        self.data: dict[str, Any] = {"indicator": "unknown", "description": "", "incidents": [], "components": []}
        self.fetched_at = 0.0

    def refresh(self) -> dict[str, Any]:
        if time.time() - self.fetched_at < self.ttl:
            return self.data
        for url in STATUS_URLS:
            try:
                request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
                with urllib.request.urlopen(request, timeout=10, context=ssl.create_default_context()) as resp:
                    payload = json.loads(resp.read(2_000_000))
            except (urllib.error.URLError, OSError, ValueError):
                continue
            status = payload.get("status") or {}
            incidents = [
                {
                    "name": i.get("name"), "status": i.get("status"), "impact": i.get("impact"),
                    "updated_at": i.get("updated_at"), "url": i.get("shortlink"),
                }
                for i in payload.get("incidents") or []
            ][:10]
            components = [
                {"name": c.get("name"), "status": c.get("status")}
                for c in payload.get("components") or []
                if c.get("status") and c.get("status") != "operational" and not c.get("group")
            ][:20]
            self.data = {
                "indicator": status.get("indicator", "unknown"),
                "description": status.get("description", ""),
                "incidents": incidents,
                "components": components,
                "page": url.split("/api/")[0],
            }
            self.fetched_at = time.time()
            return self.data
        self.fetched_at = time.time() - self.ttl + 60  # retry in a minute
        return self.data
