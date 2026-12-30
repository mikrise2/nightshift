"""HTTP API and static web UI."""
from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import os
import re
import signal
import time
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__, asking, claude_cli, files, gallery, gitops, health, selfdeploy, taskcheck
from .auth import COOKIE_NAME, CSRF_HEADER, SESSION_TTL, Auth
from .claude_import import ClaudeStore, materialize_context
from .cloud import CloudSessions, token_key
from .config import BASE_DIR, RESTART_REQUEST, Config, load_config
from .deploys import DeployError, Deploys
from .devices import (
    BUNDLE_LIMIT, POLL_SECONDS, SESSION_LIMIT, AskError, DeviceHub, build_agent_zip, device_folder, tar_folder,
)
from .db import SETTINGS_SPEC, Database, Settings, SettingsError, iso_from_ts, ts_from_iso, utcnow
from .events import Activity, Broker
from .i18n import set_language, tr, translate
from .notify import Notifier
from .projects import (
    AUTOCONFIG_KEYS, PROJECT_DEFAULTS, autoconfig_prompt, clean_config, config_changes_from_answer,
    load_config as load_project_config, parse_links,
)
from .remote import RemoteControl
from .scheduler import Scheduler
from .sessions import SessionIndex, owner_project, project_folder_name, valid_session_id
from .telegram import TelegramBot
from .uploads import MAX_FILES, UPLOAD_LIMIT, UploadError, Uploads
from .usage import UsageTracker

log = logging.getLogger("nightshift")
STATIC_DIR = BASE_DIR / "static"

APP_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
    "frame-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)
# Previews of project files run in an opaque origin: their scripts cannot reach the API.
FILE_CSP = "sandbox allow-scripts allow-popups; frame-ancestors 'self'"


# ----------------------------------------------------------------------------- models

class LoginIn(BaseModel):
    password: str = Field(max_length=500)


class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    path: str = Field(default="", max_length=1000)
    description: str = Field(default="", max_length=5000)
    create: bool = True
    git_init: bool = True
    clone_url: str = Field(default="", max_length=1000)
    config: dict[str, Any] = Field(default_factory=dict)


class DeployKeyIn(BaseModel):
    url: str = Field(min_length=1, max_length=1000)


class ProjectPatch(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    path: str | None = Field(default=None, max_length=1000)
    archived: bool | None = None
    config: dict[str, Any] | None = None


class TaskIn(BaseModel):
    title: str = Field(default="", max_length=300)
    prompt: str = Field(default="", max_length=400_000)
    kind: str = Field(default="claude", pattern="^(claude|manual)$")
    priority: int = Field(default=0, ge=-1, le=1)
    model: str = Field(default="", max_length=100)
    effort: str = Field(default="", max_length=20)
    run_after: str | None = None
    depends_on: int | None = None
    queue: bool = False
    device_id: int | None = None   # None: the project's default; 0: the server


class TaskPatch(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    prompt: str | None = Field(default=None, max_length=400_000)
    kind: str | None = Field(default=None, pattern="^(claude|manual)$")
    priority: int | None = Field(default=None, ge=-1, le=1)
    model: str | None = Field(default=None, max_length=100)
    effort: str | None = Field(default=None, max_length=20)
    run_after: str | None = None
    depends_on: int | None = None
    clear_run_after: bool = False
    clear_depends_on: bool = False
    device_id: int | None = None   # 0: the server


class BranchIn(BaseModel):
    ref: str = Field(min_length=12, max_length=260)


class ApproveIn(BaseModel):
    queue: bool = False


class QueueIn(BaseModel):
    mode: str = Field(default="auto", pattern="^(auto|fresh|resume)$")


class DoneIn(BaseModel):
    done: bool


class FollowupIn(BaseModel):
    prompt: str = Field(min_length=1, max_length=400_000)
    attachments: list[str] = Field(default_factory=list, max_length=MAX_FILES)


class MoveIn(BaseModel):
    direction: str = Field(pattern="^(up|down|top)$")


class SessionIn(BaseModel):
    project_id: int
    prompt: str = Field(min_length=1, max_length=400_000)
    title: str = Field(default="", max_length=300)
    model: str = Field(default="", max_length=100)
    effort: str = Field(default="", max_length=20)
    where: str = Field(default="server", pattern="^(server|cloud)$")
    attachments: list[str] = Field(default_factory=list, max_length=MAX_FILES)
    device_id: int | None = None   # with where=server: None the project's default, 0 the server itself
    ask: bool = False              # a question about the project: Claude only reads and answers (see asking.py)


class SessionMessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=400_000)
    fork: bool = False
    ask: bool = False              # a question about this session: a read-only branch-off (see asking.py)
    attachments: list[str] = Field(default_factory=list, max_length=MAX_FILES)


class CloudAddIn(BaseModel):
    ref: str = Field(min_length=3, max_length=500)
    project_id: int | None = None
    title: str = Field(default="", max_length=300)


class CloudSetupIn(BaseModel):
    fire_url: str = Field(min_length=10, max_length=300)
    token: str = Field(default="", max_length=500)


class TelegramIn(BaseModel):
    token: str = Field(min_length=10, max_length=200)


class CloudMessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=100_000)


class ClaudeItemPatch(BaseModel):
    project_id: int | None = None


class AutoconfigIn(BaseModel):
    description: str = Field(min_length=3, max_length=8000)


class DiscoverAddIn(BaseModel):
    path: str = Field(min_length=1, max_length=1000)
    name: str = Field(default="", max_length=200)


class DeviceIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)


class DevicePatchIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=60)
    screen: bool | None = None                   # its screen may be seen and controlled
    paused: bool | None = None                   # nothing runs there until it is resumed


class ScreenActionIn(BaseModel):
    """A click, a key or typed text on a device's screen; x and y are fractions of the screen (0…1)."""
    action: str = Field(max_length=20)
    x: float | None = Field(default=None, ge=0, le=1)
    y: float | None = Field(default=None, ge=0, le=1)
    x2: float | None = Field(default=None, ge=0, le=1)
    y2: float | None = Field(default=None, ge=0, le=1)
    button: str | None = Field(default=None, max_length=10)
    dx: int = Field(default=0, ge=-50, le=50)
    dy: int = Field(default=0, ge=-50, le=50)
    text: str | None = Field(default=None, max_length=5000)
    keys: list[str] | str | None = None


class EnvIn(BaseModel):
    text: str = Field(default="", max_length=200_000)


class AgentHelloIn(BaseModel):
    info: dict[str, Any] = Field(default_factory=dict)


class AgentPollIn(BaseModel):
    running: list[int] = Field(default_factory=list, max_length=50)
    wait: bool = True


class AgentEventsIn(BaseModel):
    seq: int | None = None
    lines: list[str] = Field(default_factory=list, max_length=5000)
    stderr: list[str] = Field(default_factory=list, max_length=500)


class AgentFinishIn(BaseModel):
    exit_code: int | None = None
    changes: list[dict[str, Any]] = Field(default_factory=list, max_length=5000)
    git_before: str | None = None
    git_after: str | None = None
    commit_error: str | None = None
    push_error: str | None = None
    pushed: bool = False
    prepare_error: str | None = None
    stderr: list[str] = Field(default_factory=list, max_length=200)


class ReleaseIn(BaseModel):
    version: str = Field(min_length=1, max_length=100)
    notes: str = Field(default="", max_length=50_000)
    push: bool = False


# ----------------------------------------------------------------------------- helpers

def _json(row: dict | None, *keys: str) -> dict | None:
    if row is None:
        return None
    for key in keys:
        if key in row and isinstance(row[key], str):
            try:
                row[key] = json.loads(row[key])
            except ValueError:
                row[key] = None
    return row


def _norm_iso(value: str | None) -> str | None:
    if not value:
        return None
    ts = ts_from_iso(value)
    if ts is None:
        raise HTTPException(400, tr("Invalid date format"))
    return iso_from_ts(ts)


def _slug(name: str) -> str:
    slug = re.sub(r"[^\w.-]+", "-", name.strip(), flags=re.UNICODE).strip("-.").lower()
    return slug or "project"


def _week_delta(run: dict) -> float | None:
    try:
        start = json.loads(run.get("usage_start") or "{}").get("seven_day")
        end = json.loads(run.get("usage_end") or "{}").get("seven_day")
    except ValueError:
        return None
    if isinstance(start, (int, float)) and isinstance(end, (int, float)) and end >= start:
        return round(end - start, 2)
    return None


def _ip(value: str | None):
    try:
        return ipaddress.ip_address((value or "").strip().strip("[]"))
    except ValueError:
        return None


def peer_allowed(cfg: Config, host: str | None) -> bool:
    """With NIGHTSHIFT_PROXY_ONLY=1 and NIGHTSHIFT_TRUSTED_PROXIES set, only localhost and those
    proxies may connect: nobody can bypass the HTTPS proxy and send the password over plain HTTP."""
    if not cfg.trusted_proxies or not cfg.proxy_only:
        return True
    ip = _ip(host)
    if ip is None:
        return False
    if ip.is_loopback or (ip.version == 6 and ip.ipv4_mapped and ip.ipv4_mapped.is_loopback):
        return True
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return any(ip in net for net in cfg.trusted_proxies)


def is_trusted_proxy(cfg: Config, host: str | None) -> bool:
    ip = _ip(host)
    if ip is None or not cfg.trusted_proxies:
        return False
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return any(ip in net for net in cfg.trusted_proxies)


def client_id(cfg: Config, request: Request) -> str:
    """The visitor's address for login throttling; proxy headers count only from trusted proxies."""
    peer = request.client.host if request.client else "?"
    if is_trusted_proxy(cfg, peer):
        for header in ("cf-connecting-ip", "x-real-ip", "x-forwarded-for"):
            value = request.headers.get(header)
            if value:
                return value.split(",")[0].strip()[:64]
    return peer


def create_app(cfg: Config | None = None) -> FastAPI:
    cfg = cfg or load_config()
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    cfg.logs_dir.mkdir(parents=True, exist_ok=True)

    db = Database(cfg.db_path)
    settings = Settings(db)
    set_language(settings.get("ui_language"))
    auth = Auth(cfg, settings)
    broker = Broker()
    activity = Activity(db, broker)
    usage = UsageTracker(db)
    notifier = Notifier(cfg, settings)
    session_index = SessionIndex()
    scheduler = Scheduler(cfg, db, settings, usage, broker, activity, notifier, sessions=session_index)
    telegram = TelegramBot(cfg, db, settings, broker, activity)
    telegram.scheduler = scheduler
    notifier.telegram = telegram
    remote = RemoteControl(cfg, db, settings, scheduler, broker, activity)
    cloud = CloudSessions(cfg, db, scheduler, broker, activity)
    claude_store = ClaudeStore(db, cfg.data_dir)
    scheduler.claude_store = claude_store
    uploads = Uploads(cfg.data_dir)
    scheduler.uploads = uploads
    deploys = Deploys(cfg.logs_dir, db, settings, broker, activity, notifier)
    deploys.cgroups = scheduler.cgroups
    scheduler.deploying = deploys.running
    deploys.on_finish = lambda _project_id: scheduler.wake()
    devices = DeviceHub(db)
    scheduler.devices = devices

    def env_key(project_id: int) -> str:
        return f"project_env_{int(project_id)}"

    def project_env(project_id: int) -> tuple[str, str]:
        row = db.one("SELECT config FROM projects WHERE id = ?", (project_id,))
        name = load_project_config(row["config"] if row else None)["env_file"]
        return name, settings.internal(env_key(project_id)) or ""

    scheduler.project_env = project_env

    def device_came(_device_id: int) -> None:
        broker.publish("devices", {})
        scheduler.wake()

    devices.on_change = device_came

    def with_attachments(task_id: int, text: str, tokens: list[str]) -> str:
        """Move the message's uploads next to the task and list them for Claude at the end of the text."""
        if not tokens:
            return text
        try:
            attached = uploads.attach(task_id, tokens)
        except UploadError as exc:
            raise HTTPException(400, str(exc)) from exc
        block = uploads.block(attached)
        return f"{text.rstrip()}\n\n{block}" if block else text

    # ------------------------------------------------------------------ settings by description (Claude)
    def proposal_key(project_id: int) -> str:
        return f"config_proposal:{project_id}"

    def load_proposal(project_id: int) -> dict | None:
        raw = settings.internal(proposal_key(project_id))
        try:
            return json.loads(raw) if raw else None
        except ValueError:
            return None

    def drop_proposal(project_id: int) -> None:
        db.run("DELETE FROM settings WHERE key = ?", ("_" + proposal_key(project_id),))

    def store_proposal(project: dict, task_id: int | None, changes: dict[str, Any], note: str) -> dict:
        current = load_project_config(project["config"])
        before = {k: (project["description"] if k == "description" else current.get(k)) for k in changes}
        proposal = {"task_id": task_id, "created_at": utcnow(), "changes": changes, "before": before, "note": note[:2000]}
        settings.set_internal(proposal_key(project["id"]), json.dumps(proposal, ensure_ascii=False))
        broker.publish("project", {"id": project["id"]})
        return proposal

    def autoconfig_hook(task: dict, answer: str) -> str | None:
        """A finished “settings by description” run: its JSON answer becomes a proposal the owner applies."""
        project = db.one("SELECT * FROM projects WHERE id = ?", (task["project_id"],))
        if project is None:
            return tr("The project was deleted")
        try:
            changes, note = config_changes_from_answer(answer, project)
        except SettingsError as exc:
            return str(exc)
        if not changes:
            drop_proposal(project["id"])
            activity.add(tr("Project “{name}”: Claude found nothing to change in the settings", name=project['name']), "info",
                         project["id"], task["id"])
            return None
        store_proposal(project, task["id"], changes, note)
        activity.add(tr("Project “{name}”: Claude proposes to change the settings ({keys})", name=project['name'], keys=", ".join(changes)),
                     "success", project["id"], task["id"])
        return None

    scheduler.autoconfig_hook = autoconfig_hook
    anthropic_status = health.AnthropicStatus()
    background: list[asyncio.Task] = []

    if auth.generated_password:
        log.warning("=" * 70)
        log.warning("No password set (NIGHTSHIFT_PASSWORD). A temporary password was generated: %s", auth.generated_password)
        log.warning("It is also saved in %s", cfg.data_dir / "initial-password.txt")
        log.warning("=" * 70)

    # ------------------------------------------------------------------ background jobs
    def project_row(project_id: int) -> dict:
        row = db.one("SELECT * FROM projects WHERE id = ?", (project_id,))
        if row is None:
            raise HTTPException(404, tr("Project not found"))
        return row

    async def run_health(project: dict) -> dict | None:
        pcfg = load_project_config(project["config"])
        result = await asyncio.to_thread(health.check_project, project, pcfg)
        if result is None:
            return None
        previous = db.one("SELECT ok FROM health WHERE project_id = ?", (project["id"],))
        db.run(
            "INSERT INTO health(project_id, ok, checked_at, detail) VALUES(?,?,?,?) "
            "ON CONFLICT(project_id) DO UPDATE SET ok=excluded.ok, checked_at=excluded.checked_at, detail=excluded.detail",
            (project["id"], 1 if result["ok"] else 0, utcnow(), json.dumps(result, ensure_ascii=False)),
        )
        if result.get("configured") and previous is not None and bool(previous["ok"]) != bool(result["ok"]):
            if result["ok"]:
                activity.add(tr("Project “{name}”: the checks pass again", name=project['name']), "success", project["id"])
            else:
                failed = ", ".join(c["target"] for c in result["checks"] if not c["ok"]) or tr("project folder")
                activity.add(tr("Project “{name}”: a check failed ({failed})", name=project['name'], failed=failed), "error", project["id"])
                await notifier.send("failed", "🔴 " + tr("{name}: a status check failed ({failed})", name=project['name'], failed=failed))
        broker.publish("health", {"project_id": project["id"], "ok": result["ok"]})
        return result

    def remove_logs(sql: str, params: tuple) -> None:
        for row in db.all(sql, params):
            if row["log_path"]:
                Path(row["log_path"]).unlink(missing_ok=True)

    def prune_logs() -> None:
        """Run logs older than NIGHTSHIFT_LOG_DAYS (default 120) are deleted; the summary stays in the DB."""
        days = int(os.environ.get("NIGHTSHIFT_LOG_DAYS", "120") or 120)
        cutoff = time.time() - days * 86400
        for path in cfg.logs_dir.glob("run-*.ndjson"):
            try:
                if path.stat().st_mtime < cutoff:
                    path.unlink()
            except OSError:
                continue

    git_fetch_state: dict[int, dict[str, Any]] = {}

    async def run_fetch(project: dict) -> dict[str, Any]:
        """git fetch origin for one project; the outcome is kept for the Status tab."""
        path = project["path"]
        if not Path(path).is_dir() or not await asyncio.to_thread(gitops.is_repo, path):
            return {"at": utcnow(), "error": tr("the project folder is not a git repository")}
        if gitops.git(path, "remote", "get-url", "origin", timeout=10).returncode != 0:
            state = {"at": utcnow(), "error": None, "skipped": True}
        else:
            error = await asyncio.to_thread(gitops.fetch, path)
            state = {"at": utcnow(), "error": error}
            previous = git_fetch_state.get(project["id"]) or {}
            if error and not previous.get("error"):
                activity.add(tr("Project “{name}”: git fetch failed — {error}", name=project['name'], error=error), "warn", project["id"])
        git_fetch_state[project["id"]] = state
        return state

    branch_state: dict[int, dict[str, Any]] = {}
    git_locks: dict[int, asyncio.Lock] = {}

    def git_lock(project_id: int) -> asyncio.Lock:
        """One git action (fetch, push, merge) per project at a time: several merges clicked in a row would
        otherwise run in one working copy at once and race each other's pushes."""
        return git_locks.setdefault(project_id, asyncio.Lock())

    async def run_branches(project: dict) -> dict[str, Any]:
        """Branches with commits that are not on GitHub or not in main; kept for the dashboard."""
        report = await asyncio.to_thread(gitops.branch_report, project["path"])
        branch_state[project["id"]] = report
        return report

    def branch_summary(project_id: int) -> dict[str, int] | None:
        report = branch_state.get(project_id)
        if not report or not report.get("is_repo"):
            return None
        items = report["branches"]
        return {"unpushed": sum(1 for b in items if b["unpushed"]), "unmerged": sum(1 for b in items if b["unmerged"]),
                "conflicts": sum(1 for b in items if b["conflict"])}

    def project_busy(project_id: int) -> bool:
        return any(h.project_id == project_id for h in scheduler.handles.values()) or project_id in deploys.running

    async def health_loop() -> None:
        last_prune = 0.0
        while True:
            if time.time() - last_prune > 86400:
                last_prune = time.time()
                await asyncio.to_thread(prune_logs)
                await asyncio.to_thread(uploads.prune)
            try:
                interval = settings.get("health_interval_min") * 60
                fetch_every = settings.get("git_fetch_min") * 60
                now = time.time()
                for project in db.all("SELECT * FROM projects WHERE archived = 0"):
                    last = db.one("SELECT checked_at FROM health WHERE project_id = ?", (project["id"],))
                    last_ts = ts_from_iso(last["checked_at"]) if last else None
                    if last_ts is None or now - last_ts >= interval:
                        await run_health(project)
                    fetched = git_fetch_state.get(project["id"])
                    fetched_ts = ts_from_iso(fetched["at"]) if fetched else None
                    if project_busy(project["id"]) or git_lock(project["id"]).locked():
                        continue
                    if fetch_every and (fetched_ts is None or now - fetched_ts >= fetch_every):
                        async with git_lock(project["id"]):
                            await run_fetch(project)
                            await run_branches(project)
                    checked = (branch_state.get(project["id"]) or {}).get("checked_at")
                    if checked is None or now - checked >= interval:
                        async with git_lock(project["id"]):
                            await run_branches(project)
                await asyncio.to_thread(anthropic_status.refresh)
            except Exception:  # noqa: BLE001
                log.exception("health loop failed")
            await asyncio.sleep(60)

    restart_file = cfg.data_dir / RESTART_REQUEST

    async def restart_watch() -> None:
        """`python -m app reload` (a deploy) asks for a restart: tasks pause, the service exits and comes back."""
        while True:
            await asyncio.sleep(2)
            try:
                if not restart_file.exists():
                    continue
                reason = restart_file.read_text(encoding="utf-8", errors="replace").strip()[:300]
                restart_file.unlink(missing_ok=True)
            except OSError:
                continue
            running = len(scheduler.handles)
            deploys.mark_restart()  # a deploy running now is what asked for the restart (Nightshift itself)
            activity.add(tr("Restarting Nightshift ({reason})", reason=reason or "deploy")
                         + (tr(": tasks paused until the restart — {n}", n=running) if running else ""), "warn")
            os.kill(os.getpid(), signal.SIGTERM)  # the server's own graceful stop; systemd starts it again
            return

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        restart_file.unlink(missing_ok=True)  # a request left from before this start is already done
        deploys.recover()
        if cfg.cgroups:
            scheduler.cgroups.setup(settings.get("runs_memory_mb"))
            log.info("memory: %s", scheduler.cgroups.note)
        await scheduler.start()
        await remote.start()
        await cloud.start()
        await telegram.start()
        background.append(asyncio.create_task(health_loop()))
        background.append(asyncio.create_task(restart_watch()))
        rollback = selfdeploy.take_rollback_note(cfg.data_dir)
        if rollback:
            text = tr("Automatic rollback: Nightshift {new} did not start after the deploy, so {old} is back. "
                      "See journalctl -u nightshift, fix it and deploy again", new=rollback.get('from', '?'), old=rollback.get('to', '?'))
            activity.add(text, "error")
            background.append(asyncio.create_task(notifier.send("failed", f"↩️ {text}")))
        background.append(asyncio.create_task(selfdeploy.confirm_later(activity)))
        yield
        for task in background:
            task.cancel()
        await deploys.shutdown()
        await cloud.shutdown()
        await remote.shutdown()
        await scheduler.shutdown()
        await telegram.shutdown()
        db.close()

    app = FastAPI(title="Nightshift", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.cfg = cfg
    app.state.db = db
    app.state.scheduler = scheduler
    app.state.auth = auth
    app.state.remote = remote
    app.state.cloud = cloud
    app.state.telegram = telegram
    app.state.sessions = session_index
    app.state.deploys = deploys
    app.state.settings = settings
    app.state.devices = devices

    # A personal service: search engines must not index its address, not even the sign-in page.
    robots_tag = {"X-Robots-Tag": "noindex, nofollow, noarchive"}

    @app.middleware("http")
    async def security(request: Request, call_next):
        path = request.url.path
        if not peer_allowed(cfg, request.client.host if request.client else None):
            return JSONResponse({"detail": tr("Access only through the Nightshift address")}, status_code=403,
                                headers=robots_tag)
        if path.startswith("/api/"):
            if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get(CSRF_HEADER) != "1":
                return JSONResponse({"detail": tr("Request refused (no X-Nightshift header)")}, status_code=403,
                                    headers=robots_tag)
            # The agent's own requests carry a device token instead of the sign-in cookie (checked in each one).
            if path not in ("/api/login", "/api/me") and not path.startswith("/api/agent/") \
                    and not auth.check_session(request.cookies.get(COOKIE_NAME)):
                return JSONResponse({"detail": tr("Please sign in")}, status_code=401, headers=robots_tag)
        response = await call_next(request)
        if path.startswith("/static/"):
            # Versioned URLs (?v=hash) never change; anything else must be revalidated.
            response.headers["Cache-Control"] = ("public, max-age=31536000, immutable" if request.query_params.get("v")
                                                 else "no-cache")
        elif path.startswith(("/files/", "/dfiles/", "/claude-files/", "/api/")):
            response.headers.setdefault("Cache-Control", "private, no-store")
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        for name, value in robots_tag.items():
            response.headers.setdefault(name, value)
        if not path.startswith(("/files/", "/dfiles/", "/claude-files/")):
            response.headers.setdefault("Content-Security-Policy", APP_CSP)
            response.headers.setdefault("X-Frame-Options", "DENY")
        return response

    def action(fn, *args):
        try:
            fn(*args)
        except Scheduler.ActionError as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"ok": True}

    # ------------------------------------------------------------------ auth
    @app.get("/api/me")
    async def me(request: Request):
        return {
            "auth_enabled": auth.enabled,
            "authenticated": auth.check_session(request.cookies.get(COOKIE_NAME)),
            "version": __version__,
            "language": settings.get("ui_language"),
        }

    @app.post("/api/login")
    async def login(body: LoginIn, request: Request):
        if not auth.enabled:
            return {"ok": True}
        client = client_id(cfg, request)
        delay, retry_after = auth.login_gate(client)
        if retry_after:
            minutes = max(1, round(retry_after / 60))
            raise HTTPException(429, tr("Too many wrong attempts. Try again in {min} min.", min=minutes),
                                headers={"Retry-After": str(retry_after)})
        if delay:
            await asyncio.sleep(delay)
        if not auth.try_login(client, body.password):
            log.warning("Wrong password at sign-in (%s)", client)
            raise HTTPException(401, tr("Wrong password"))
        response = JSONResponse({"ok": True})
        response.set_cookie(COOKIE_NAME, auth.make_session(), max_age=SESSION_TTL, httponly=True,
                            samesite="strict", secure=cfg.cookie_secure, path="/")
        return response

    @app.post("/api/logout")
    async def logout():
        response = JSONResponse({"ok": True})
        response.delete_cookie(COOKIE_NAME, path="/")
        return response

    # ------------------------------------------------------------------ status, events, settings
    @app.get("/api/status")
    async def status():
        payload = scheduler.status_payload()
        payload["version"] = __version__
        payload["remote"] = remote.payload()
        payload["cloud"] = cloud.payload()
        return payload

    @app.get("/api/server")
    async def server_info():
        paths = [cfg.data_dir] + ([cfg.projects_root] if cfg.projects_root else [])
        paths += [Path(p["path"]) for p in db.all("SELECT path FROM projects WHERE archived = 0")]
        metrics = await asyncio.to_thread(health.host_metrics, paths)
        anthropic = await asyncio.to_thread(anthropic_status.refresh)
        return {"host": metrics, "anthropic": anthropic, "cli": scheduler.cli, "version": __version__,
                "notify_channels": notifier.channels}

    @app.post("/api/server/cli-refresh")
    async def cli_refresh():
        return await scheduler.refresh_cli()

    @app.get("/api/events")
    async def events(request: Request):
        async def gen():
            yield f"event: status\ndata: {json.dumps(scheduler.status_payload(), ensure_ascii=False, default=str)}\n\n"
            async for chunk in broker.stream(request.is_disconnected):
                yield chunk

        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.get("/api/usage/history")
    async def usage_history(days: int = 7):
        since = time.time() - max(1, min(days, 14)) * 86400
        return {"samples": usage.samples(since)}

    @app.post("/api/usage/probe")
    async def usage_probe():
        result = await scheduler.probe(reason=tr("by hand"), force=True)
        scheduler.wake()
        return {"probe": result, "usage": scheduler.usage_payload()}

    @app.post("/api/scheduler/{state}")
    async def scheduler_toggle(state: str):
        if state not in ("pause", "resume"):
            raise HTTPException(404)
        settings.update({"scheduler_paused": state == "pause"})
        activity.add(tr("The queue was paused") if state == "pause" else tr("The queue works again"))
        scheduler.wake()
        return {"ok": True}

    @app.post("/api/server/{state}")
    async def server_toggle(state: str):
        """Pauses the server as a machine: no task or session runs here (devices go on), running ones pause."""
        if state not in ("pause", "resume"):
            raise HTTPException(404)
        paused = state == "pause"
        stopped = 0
        if paused != bool(settings.get("server_paused")):
            stopped = scheduler.pause_machine(None, paused)
            activity.add(tr("The server is paused: nothing runs here until it is resumed")
                         + (tr(" (tasks paused: {n})", n=stopped) if stopped else "") if paused
                         else tr("The server works again"), "warn" if paused else "info")
        broker.publish("devices", {})
        return {"ok": True, "stopped": stopped}

    @app.get("/api/settings")
    async def get_settings():
        spec = {k: {"type": t, "default": settings.default(k), "extra": e} for k, (t, _d, e) in SETTINGS_SPEC.items()}
        return {
            "settings": settings.all(), "spec": spec, "notify_channels": notifier.channels,
            "api_key_set": bool(cfg.api_key), "claude_bin": cfg.claude_bin, "data_dir": str(cfg.data_dir),
            "projects_root": str(cfg.projects_root) if cfg.projects_root else None,
            "project_defaults": PROJECT_DEFAULTS,
        }

    @app.patch("/api/settings")
    async def patch_settings(body: dict[str, Any]):
        if "server_paused" in body:  # pausing the server stops what runs there: only through /api/server/…
            await server_toggle("pause" if body.pop("server_paused") else "resume")
        try:
            result = settings.update(body)
        except SettingsError as exc:
            raise HTTPException(400, str(exc)) from exc
        set_language(result["ui_language"])
        if "runs_memory_mb" in body and scheduler.cgroups.active:
            scheduler.cgroups.setup(result["runs_memory_mb"])
        scheduler.wake()
        broker.publish("status", scheduler.status_payload())
        return {"settings": result}

    @app.get("/api/telegram")
    async def telegram_status():
        return telegram.payload()

    @app.put("/api/telegram")
    async def telegram_connect(body: TelegramIn):
        try:
            await telegram.connect(body.token)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return telegram.payload()

    @app.delete("/api/telegram")
    async def telegram_disconnect():
        if telegram.payload()["chat_from_env"]:
            raise HTTPException(409, tr("The chat is set in .env (NIGHTSHIFT_TELEGRAM_CHAT_ID): remove it there"))
        telegram.disconnect()
        activity.add(tr("Telegram disconnected"))
        return telegram.payload()

    @app.post("/api/telegram/test")
    async def telegram_test():
        if not telegram.ready:
            raise HTTPException(409, tr("Connect the chat first"))
        telegram.notify("test", "👋 " + tr("Test: Nightshift is in touch."))
        return {"ok": True}

    @app.get("/api/activity")
    async def get_activity(project_id: int | None = None, limit: int = 50):
        return {"items": activity.recent(max(1, min(limit, 500)), project_id)}

    # ------------------------------------------------------------------ projects
    def project_counts(project_id: int) -> dict[str, int]:
        rows = db.all("SELECT status, COUNT(*) AS n FROM tasks WHERE project_id = ? GROUP BY status", (project_id,))
        return {r["status"]: r["n"] for r in rows}

    def health_of(project_id: int) -> dict | None:
        row = db.one("SELECT * FROM health WHERE project_id = ?", (project_id,))
        if not row:
            return None
        detail = json.loads(row["detail"] or "{}")
        return {"ok": bool(row["ok"]), "checked_at": row["checked_at"], **detail}

    def git_brief(path: str) -> dict:
        if not Path(path).is_dir():
            return {"exists": False}
        if not gitops.is_repo(path):
            return {"exists": True, "is_repo": False}
        tag_list = gitops.tags(path, limit=1)
        branch = gitops.git(path, "rev-parse", "--abbrev-ref", "HEAD", timeout=10).stdout.strip()
        return {"exists": True, "is_repo": True, "branch": branch, "latest_tag": tag_list[0] if tag_list else None}

    @app.get("/api/projects")
    async def list_projects(archived: bool = False):
        rows = db.all("SELECT * FROM projects WHERE archived = ? ORDER BY name COLLATE NOCASE", (1 if archived else 0,))
        result = []
        for row in rows:
            brief = await asyncio.to_thread(git_brief, row["path"])
            stats = db.one(
                "SELECT MAX(updated_at) AS last_activity, COALESCE(SUM(cost_usd), 0) AS cost FROM tasks WHERE project_id = ?",
                (row["id"],),
            )
            pcfg = load_project_config(row["config"])
            server = remote.servers.get(row["id"])
            result.append({
                "id": row["id"], "name": row["name"], "path": row["path"], "description": row["description"],
                "archived": bool(row["archived"]), "counts": project_counts(row["id"]), "health": health_of(row["id"]),
                "git": brief, "last_activity": stats["last_activity"], "cost": stats["cost"],
                "cloud_ready": bool(pcfg["cloud_fire_url"]) and bool(settings.internal(token_key(row["id"]))),
                "remote_control": bool(pcfg["remote_control"]), "remote_state": server.state if server else None,
                "branches": branch_summary(row["id"]),
            })
        return {"projects": result, "projects_root": str(cfg.projects_root) if cfg.projects_root else None}

    def resolve_project_path(name: str, raw: str) -> Path:
        raw = raw.strip()
        if not raw:
            if not cfg.projects_root:
                raise HTTPException(400, tr("Give the path to the project folder (or set NIGHTSHIFT_PROJECTS_ROOT)"))
            return cfg.projects_root / _slug(name)
        path = Path(raw).expanduser()
        if not path.is_absolute():
            if not cfg.projects_root:
                raise HTTPException(400, tr("An absolute path is needed (or set NIGHTSHIFT_PROJECTS_ROOT)"))
            path = cfg.projects_root / path
        return path.resolve()

    @app.post("/api/projects")
    async def create_project(body: ProjectIn):
        path = resolve_project_path(body.name, body.path)
        if db.one("SELECT id FROM projects WHERE path = ?", (str(path),)):
            raise HTTPException(409, tr("A project with this folder already exists"))
        try:
            config = clean_config(body.config)
        except SettingsError as exc:
            raise HTTPException(400, str(exc)) from exc
        if body.clone_url.strip():
            if path.exists() and any(path.iterdir()):
                raise HTTPException(400, tr("To clone, the folder must be empty or not exist"))
            error = await asyncio.to_thread(gitops.clone, body.clone_url.strip(), path)
            if error:
                raise HTTPException(400, f"git clone: {error}")
        elif not path.exists():
            if not body.create:
                raise HTTPException(400, tr("Folder not found: {path}", path=path))
            path.mkdir(parents=True, exist_ok=True)
        elif not path.is_dir():
            raise HTTPException(400, tr("The path given is not a folder"))
        if body.git_init and not await asyncio.to_thread(gitops.is_repo, path):
            error = await asyncio.to_thread(gitops.init_repo, path)
            if error:
                raise HTTPException(400, f"git init: {error}")
        now = utcnow()
        project_id = db.insert("projects", name=body.name.strip(), path=str(path), description=body.description,
                               config=json.dumps(config, ensure_ascii=False), created_at=now, updated_at=now)
        activity.add(tr("Project “{name}” added", name=body.name.strip()), "info", project_id)
        broker.publish("project", {"id": project_id})
        asyncio.create_task(run_health(project_row(project_id)))
        return {"id": project_id}

    @app.post("/api/projects/deploy-key")
    async def project_deploy_key(body: DeployKeyIn):
        """A deploy key of its own for a GitHub repository and a Host alias for it in ~/.ssh/config."""
        try:
            result = await asyncio.to_thread(gitops.make_deploy_key, body.url)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(500, tr("Can't write to ~/.ssh: {error}", error=exc)) from exc
        if result["created"]:
            activity.add(tr("Deploy key {alias} created for {repo}", alias=result["alias"], repo=result["repo"]), "info")
        return result

    @app.get("/api/projects/discover")
    async def discover_projects():
        """Folders that have Claude Code sessions or git repositories but no Nightshift project yet."""
        infos = await asyncio.to_thread(session_index.scan)
        projects = db.all("SELECT id, name, path FROM projects")
        folders: dict[str, dict] = {}
        home = str(Path.home())
        links = session_links()
        for info in infos:
            if not info.cwd or info.cwd == home or session_project(info, projects, links.get(info.id)):
                continue
            entry = folders.setdefault(info.cwd, {"path": info.cwd, "sessions": 0, "last": "", "kind": "sessions"})
            entry["sessions"] += 1
            entry["last"] = max(entry["last"], info.updated_at or "")
        result = [f for f in folders.values() if Path(f["path"]).is_dir()]
        if cfg.projects_root and cfg.projects_root.is_dir():
            for child in sorted(cfg.projects_root.iterdir()):
                if child.is_dir() and (child / ".git").exists() and str(child) not in folders \
                        and not owner_project(str(child), projects):
                    result.append({"path": str(child), "sessions": 0, "last": "", "kind": "repo"})
        result.sort(key=lambda f: f["last"] or "", reverse=True)
        return {"folders": result}

    @app.post("/api/projects/discover")
    async def discover_add(body: DiscoverAddIn):
        folder = Path(body.path).expanduser()
        if not folder.is_absolute() or not folder.is_dir():
            raise HTTPException(400, tr("Folder not found"))
        if db.one("SELECT id FROM projects WHERE path = ?", (str(folder),)):
            raise HTTPException(409, tr("A project with this folder already exists"))
        now = utcnow()
        name = body.name.strip() or folder.name
        project_id = db.insert("projects", name=name, path=str(folder), description="",
                               config=json.dumps(clean_config({}), ensure_ascii=False), created_at=now, updated_at=now)
        activity.add(tr("Project “{name}” added", name=name), "info", project_id)
        broker.publish("project", {"id": project_id})
        return {"id": project_id}

    @app.get("/api/projects/{project_id}")
    async def get_project(project_id: int):
        row = project_row(project_id)
        stats = db.one(
            "SELECT COUNT(*) AS runs, SUM(CASE WHEN status = 'success' THEN 1 ELSE 0 END) AS ok, "
            "COALESCE(SUM(cost_usd), 0) AS cost FROM runs WHERE project_id = ?", (project_id,),
        )
        recent = db.all("SELECT usage_start, usage_end FROM runs WHERE project_id = ? AND status = 'success' "
                        "ORDER BY id DESC LIMIT 20", (project_id,))
        deltas = [d for d in (_week_delta(r) for r in recent) if d is not None]
        git_status = await asyncio.to_thread(gitops.status_info, row["path"]) if Path(row["path"]).is_dir() else {"is_repo": False}
        if git_status.get("is_repo"):
            git_status["fetch"] = git_fetch_state.get(project_id)
        return {
            "id": row["id"], "name": row["name"], "path": row["path"], "description": row["description"],
            "archived": bool(row["archived"]), "config": load_project_config(row["config"]),
            "links": parse_links(load_project_config(row["config"])["links"]),
            "config_proposal": load_proposal(project_id),
            "autoconfig_task": db.one("SELECT id, status, last_error FROM tasks WHERE project_id = ? AND origin = 'autoconfig' "
                                      "ORDER BY id DESC LIMIT 1", (project_id,)),
            "counts": project_counts(project_id), "health": health_of(project_id), "git": git_status,
            "deploy": deploys.public(project_id),
            "path_exists": Path(row["path"]).is_dir(),
            "remote": remote.servers[project_id].public() if project_id in remote.servers else None,
            "cloud": {"fire_url": load_project_config(row["config"])["cloud_fire_url"],
                      "token_set": bool(settings.internal(token_key(project_id)))},
            "env_lines": len([x for x in (settings.internal(env_key(project_id)) or "").splitlines() if x.strip()]),
            "stats": {**(stats or {}), "avg_week_pct": round(sum(deltas) / len(deltas), 2) if deltas else None},
        }

    @app.patch("/api/projects/{project_id}")
    async def patch_project(project_id: int, body: ProjectPatch):
        row = project_row(project_id)
        fields: dict[str, Any] = {"updated_at": utcnow()}
        if body.name is not None and body.name.strip():
            fields["name"] = body.name.strip()
        if body.description is not None:
            fields["description"] = body.description
        if body.archived is not None:
            fields["archived"] = 1 if body.archived else 0
        if body.path is not None and body.path.strip():
            path = resolve_project_path(row["name"], body.path)
            if not path.is_dir():
                raise HTTPException(400, tr("Folder not found: {path}", path=path))
            fields["path"] = str(path)
        if body.config is not None:
            try:
                fields["config"] = json.dumps(clean_config(body.config, load_project_config(row["config"])),
                                              ensure_ascii=False)
            except SettingsError as exc:
                raise HTTPException(400, str(exc)) from exc
            device_id = json.loads(fields["config"]).get("device_id")
            if device_id and devices.get(device_id) is None:
                raise HTTPException(400, tr("Device not found"))
        db.update("projects", project_id, **fields)
        broker.publish("project", {"id": project_id})
        scheduler.wake()
        remote.wake()
        return {"ok": True}

    @app.put("/api/projects/{project_id}/cloud")
    async def cloud_setup(project_id: int, body: CloudSetupIn):
        row = project_row(project_id)
        token = body.token.strip()
        if not token and not settings.internal(token_key(project_id)):
            raise HTTPException(400, tr("Paste the API trigger token"))
        if token and (len(token) < 20 or any(ch.isspace() for ch in token)):
            raise HTTPException(400, tr("The token looks incomplete: copy it whole from the “Token generated” window"))
        try:
            config = clean_config({"cloud_fire_url": body.fire_url}, load_project_config(row["config"]))
        except SettingsError as exc:
            raise HTTPException(400, str(exc)) from exc
        db.update("projects", project_id, config=json.dumps(config, ensure_ascii=False), updated_at=utcnow())
        if token:
            settings.set_internal(token_key(project_id), token)
        activity.add(tr("Project “{name}”: cloud sessions are set up", name=row['name']), "info", project_id)
        broker.publish("project", {"id": project_id})
        return {"ok": True}

    @app.delete("/api/projects/{project_id}/cloud")
    async def cloud_unset(project_id: int):
        row = project_row(project_id)
        config = clean_config({"cloud_fire_url": ""}, load_project_config(row["config"]))
        db.update("projects", project_id, config=json.dumps(config, ensure_ascii=False), updated_at=utcnow())
        db.run("DELETE FROM settings WHERE key = ?", ("_" + token_key(project_id),))
        broker.publish("project", {"id": project_id})
        return {"ok": True}

    @app.post("/api/projects/{project_id}/remote/restart")
    async def remote_restart(project_id: int):
        project_row(project_id)
        await remote.restart(project_id)
        return {"ok": True}

    @app.get("/api/remote")
    async def remote_state():
        return remote.payload()

    @app.delete("/api/projects/{project_id}")
    async def delete_project(project_id: int):
        row = project_row(project_id)
        if any(h.project_id == project_id for h in scheduler.handles.values()):
            raise HTTPException(409, tr("A task is running in the project: stop it first"))
        remove_logs("SELECT log_path FROM runs WHERE project_id = ?", (project_id,))
        db.run("DELETE FROM projects WHERE id = ?", (project_id,))
        db.run("DELETE FROM settings WHERE key = ?", ("_" + token_key(project_id),))
        db.run("DELETE FROM settings WHERE key = ?", ("_" + env_key(project_id),))
        activity.add(tr("Project “{name}” removed from Nightshift (the files are untouched)", name=row['name']), "info")
        broker.publish("project", {"id": project_id})
        remote.wake()
        return {"ok": True}

    @app.post("/api/projects/{project_id}/health/check")
    async def check_health(project_id: int):
        return {"health": await run_health(project_row(project_id))}

    @app.post("/api/projects/{project_id}/autoconfig")
    async def autoconfig(project_id: int, body: AutoconfigIn):
        row = project_row(project_id)
        busy = db.one("SELECT id FROM tasks WHERE project_id = ? AND origin = 'autoconfig' "
                      "AND status IN ('queued', 'running', 'paused')", (project_id,))
        if busy:
            raise HTTPException(409, tr("Claude is already working on the settings of this project"))
        prompt = autoconfig_prompt(row, body.description.strip())
        now = utcnow()
        position = float(db.scalar("SELECT COALESCE(MAX(position), 0) + 1 FROM tasks") or 1)
        first = body.description.strip().splitlines()[0]
        task_id = db.insert(
            "tasks", project_id=project_id, title=tr("Settings from a description: {text}", text=first[:80]), prompt=prompt, kind="claude",
            status="queued", priority=1, position=position, interactive=1, origin="autoconfig",
            created_at=now, updated_at=now, queued_at=now,
        )
        activity.add(tr("Project “{name}”: Claude is looking at how to update the settings", name=row['name']), "info", project_id, task_id)
        broker.publish("task", {"id": task_id, "project_id": project_id})
        scheduler.wake()
        return {"task_id": task_id}

    @app.post("/api/projects/{project_id}/check-done")
    async def check_done(project_id: int):
        """“Check what is already done”: Claude looks through the project and ticks off what is in fact done."""
        row = project_row(project_id)
        busy = db.one("SELECT id FROM tasks WHERE project_id = ? AND origin = ? "
                      "AND status IN ('queued', 'running', 'paused')", (project_id, taskcheck.ORIGIN))
        if busy:
            raise HTTPException(409, tr("Claude is already checking the tasks of this project"))
        tasks = taskcheck.open_tasks(db, project_id)
        if not tasks:
            raise HTTPException(400, tr("No unfinished tasks: nothing to check"))
        now = utcnow()
        position = float(db.scalar("SELECT COALESCE(MAX(position), 0) + 1 FROM tasks") or 1)
        task_id = db.insert(
            "tasks", project_id=project_id, title=tr("Check: which tasks are already done ({n})", n=len(tasks)),
            prompt=taskcheck.build_prompt(row, tasks), kind="claude", status="queued", priority=1, position=position,
            interactive=1, origin=taskcheck.ORIGIN, created_at=now, updated_at=now, queued_at=now,
        )
        activity.add(tr("Project “{name}”: Claude is checking which tasks are already done ({n})", name=row['name'], n=len(tasks)), "info",
                      project_id, task_id)
        broker.publish("task", {"id": task_id, "project_id": project_id})
        scheduler.wake()
        return {"task_id": task_id, "count": len(tasks)}

    @app.post("/api/projects/{project_id}/config-proposal/apply")
    async def apply_proposal(project_id: int):
        row = project_row(project_id)
        proposal = load_proposal(project_id)
        if not proposal:
            raise HTTPException(404, tr("There is no proposal"))
        changes = dict(proposal.get("changes") or {})
        fields: dict[str, Any] = {"updated_at": utcnow()}
        if "description" in changes:
            fields["description"] = str(changes.pop("description") or "")[:5000]
        try:
            fields["config"] = json.dumps(clean_config({k: v for k, v in changes.items() if k in AUTOCONFIG_KEYS},
                                                       load_project_config(row["config"])), ensure_ascii=False)
        except SettingsError as exc:
            raise HTTPException(400, str(exc)) from exc
        db.update("projects", project_id, **fields)
        drop_proposal(project_id)
        activity.add(tr("Project “{name}”: the settings Claude proposed are applied", name=row['name']), "success", project_id)
        broker.publish("project", {"id": project_id})
        asyncio.create_task(run_health(project_row(project_id)))
        return {"ok": True}

    @app.delete("/api/projects/{project_id}/config-proposal")
    async def discard_proposal(project_id: int):
        project_row(project_id)
        drop_proposal(project_id)
        broker.publish("project", {"id": project_id})
        return {"ok": True}

    @app.post("/api/projects/{project_id}/git/fetch")
    async def git_fetch(project_id: int):
        row = project_row(project_id)
        async with git_lock(project_id):
            state = await run_fetch(row)
            status = await asyncio.to_thread(gitops.status_info, row["path"]) if Path(row["path"]).is_dir() else {"is_repo": False}
            if status.get("is_repo"):
                status["fetch"] = state
            await run_branches(row)
        broker.publish("project", {"id": project_id})
        return {"git": status}

    RESOLVE_TITLE = "Merge {branch} into {main} (conflict)"

    def resolve_title(name: str, main: str) -> str:
        return tr("Merge {branch} into {main} (conflict)", branch=name, main=main)

    def resolve_titles(name: str, main: str) -> tuple[str, str]:
        """Such a task may have been created in either interface language."""
        return tuple(translate(RESOLVE_TITLE, lang, branch=name, main=main) for lang in ("en", "ru"))

    def with_context(project_id: int, report: dict[str, Any]) -> dict[str, Any]:
        """The report plus what is going on in the project: a running task blocks the buttons, a task that
        already merges a branch replaces its “Give it to Claude”."""
        busy = next((h for h in scheduler.handles.values() if h.project_id == project_id), None)
        out = {**report, "busy": {"task_id": busy.task_id, "title": busy.title} if busy else None,
               "git_busy": git_lock(project_id).locked()}
        if report.get("branches"):
            open_tasks = db.all(
                "SELECT id, title, status FROM tasks WHERE project_id = ? AND (title LIKE ? OR title LIKE ?) "
                "AND status IN ('proposed', 'todo', 'queued', 'running', 'paused') ORDER BY id",
                (project_id, *(translate(RESOLVE_TITLE, lang).split("{", 1)[0] + "%" for lang in ("en", "ru"))))
            out["branches"] = []
            for b in report["branches"]:
                titles = resolve_titles(b["name"], report.get("main") or "main")
                task = next((t for t in open_tasks if t["title"] in titles), None)
                out["branches"].append({**b, "task": {"id": task["id"], "status": task["status"]} if task else None})
        return out

    @app.get("/api/projects/{project_id}/branches")
    async def get_branches(project_id: int, refresh: bool = False):
        row = project_row(project_id)
        report = branch_state.get(project_id)
        if (refresh or not report or time.time() - float(report.get("checked_at") or 0) > 60) \
                and not git_lock(project_id).locked():
            async with git_lock(project_id):
                report = await run_branches(row)
        return with_context(project_id, report or {"is_repo": False})

    @app.post("/api/projects/{project_id}/branches/resolve")
    async def resolve_branch(project_id: int, body: BranchIn):
        """A task for Claude to merge a branch with a conflict — one per branch, however often it is asked."""
        row = project_row(project_id)
        report = branch_state.get(project_id) or await run_branches(row)
        branch = next((b for b in report.get("branches") or [] if b["ref"] == body.ref), None)
        if branch is None:
            raise HTTPException(404, tr("The branch is already merged or doesn't exist"))
        main = report.get("main") or "main"
        title = resolve_title(branch["name"], main)
        existing = db.one("SELECT id, status FROM tasks WHERE project_id = ? AND title IN (?, ?) "
                          "AND status IN ('proposed', 'todo', 'queued', 'running', 'paused')",
                          (project_id, *resolve_titles(branch["name"], main)))
        if existing:
            return {"task_id": existing["id"], "created": False, "status": existing["status"]}
        files = ", ".join(branch.get("conflict_files") or [])
        source = f"origin/{branch['name']}" if branch["remote"] else branch["name"]
        prompt = tr("Merge the branch {source} into {main}. The merge has a conflict{files}. Resolve the conflict keeping "
                    "the meaning of both sides, run the tests and commit the merge into {main}. Don't push if the tests fail.",
                    source=source, main=main, files=tr(" in the files: {files}", files=files) if files else "")
        now = utcnow()
        task_id = db.insert("tasks", project_id=project_id, title=title, prompt=prompt, kind="claude", status="todo",
                            priority=0, position=float(db.scalar("SELECT COALESCE(MAX(position), 0) + 1 FROM tasks") or 1),
                            origin="task", created_at=now, updated_at=now)
        action(scheduler.queue_task, task_id, "fresh")
        activity.add(tr("“{name}”: Claude was asked to merge {branch} into {main}, resolving the conflict", name=row['name'], branch=branch['name'], main=main),
                     "info", project_id, task_id)
        broker.publish("task", {"id": task_id, "project_id": project_id})
        return {"task_id": task_id, "created": True, "status": "queued"}

    def branch_name(ref: str) -> str:
        return ref.split("/", 2)[2] if ref.startswith("refs/heads/") else ref[len("refs/remotes/"):]

    @app.post("/api/projects/{project_id}/branches/push")
    async def push_project_branch(project_id: int, body: BranchIn):
        row = project_row(project_id)
        async with git_lock(project_id):  # pushes and merges clicked in a row go one after another
            if project_busy(project_id):
                raise HTTPException(409, tr("A task is working in the project now: wait for it to finish"))
            error = await asyncio.to_thread(gitops.push_branch, row["path"], body.ref)
            if error:
                raise HTTPException(400, error)
            activity.add(tr("“{name}”: the branch {branch} was pushed to origin", name=row['name'], branch=branch_name(body.ref)), "success", project_id)
            report = await run_branches(row)
        broker.publish("project", {"id": project_id})
        return with_context(project_id, report)

    @app.post("/api/projects/{project_id}/branches/merge")
    async def merge_project_branch(project_id: int, body: BranchIn):
        row = project_row(project_id)
        async with git_lock(project_id):  # merges clicked in a row go one after another
            if project_busy(project_id):
                raise HTTPException(409, tr("A task is working in the project now: wait for it to finish"))
            result = await asyncio.to_thread(gitops.merge_branch, row["path"], body.ref)
            if not result.get("ok"):
                await run_branches(row)
                raise HTTPException(409 if result.get("conflict") else 400, result.get("error") or tr("That didn't work"))
            where = result["main"]
            note = "" if result.get("pushed") else (tr(" (the push failed: {error})", error=result['push_error'][:200]) if result.get("push_error") else "")
            activity.add(tr("“{name}”: {branch} merged into {main}", name=row['name'], branch=branch_name(body.ref), main=where) + note,
                         "warn" if result.get("push_error") else "success", project_id)
            report = await run_branches(row)
        broker.publish("project", {"id": project_id})
        return {**with_context(project_id, report), "result": result}

    # ------------------------------------------------------------------ deploy
    @app.post("/api/projects/{project_id}/deploy")
    async def start_deploy(project_id: int):
        row = project_row(project_id)
        config = load_project_config(row["config"])
        if any(h.project_id == project_id for h in scheduler.handles.values()):
            raise HTTPException(409, tr("A task is working in the project now: wait for it to finish"))
        if git_lock(project_id).locked():
            raise HTTPException(409, tr("A git action (fetch, push or merge) is going on in the project: try again in a minute"))
        try:
            async with git_lock(project_id):  # the check and the start, not the whole deploy
                rev = await asyncio.to_thread(deploys.check, row, config, bool(config.get("deploy_require_clean", True)))
                state = deploys.start(row, config, rev)
        except DeployError as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"deploy": state}

    @app.get("/api/projects/{project_id}/deploy")
    async def get_deploy(project_id: int):
        project_row(project_id)
        return {"deploy": deploys.public(project_id), "log": deploys.log_tail(project_id)}

    # ------------------------------------------------------------------ tasks
    TASK_LIST_SQL = (
        "SELECT t.*, (SELECT r.status FROM runs r WHERE r.task_id = t.id ORDER BY r.id DESC LIMIT 1) AS last_run_status, "
        "(SELECT COUNT(*) FROM runs r WHERE r.task_id = t.id) AS run_count, "
        "(SELECT p.title FROM tasks p WHERE p.id = t.proposed_by) AS proposed_by_title, "
        "(SELECT d.name FROM devices d WHERE d.id = t.device_id) AS device_name FROM tasks t "
    )

    def pick_device(project: dict, chosen: int | None) -> int | None:
        """Where a new task runs: the device chosen for it, or else the project's default (None = the server)."""
        if chosen is None:
            default = int(load_project_config(project["config"])["device_id"] or 0)
            return default if default and devices.get(default) else None
        if chosen == 0:
            return None
        if devices.get(chosen) is None:
            raise HTTPException(400, tr("Device not found"))
        return chosen

    @app.get("/api/projects/{project_id}/tasks")
    async def list_tasks(project_id: int):
        project_row(project_id)
        rows = db.all(TASK_LIST_SQL + "WHERE t.project_id = ? ORDER BY "
                      "CASE t.status WHEN 'running' THEN 0 WHEN 'queued' THEN 1 WHEN 'paused' THEN 2 "
                      "WHEN 'failed' THEN 3 WHEN 'todo' THEN 4 ELSE 5 END, "
                      # “In progress” in the queue order; the other sections: new tasks on top
                      "CASE WHEN t.status IN ('running', 'queued', 'paused') THEN t.priority ELSE 0 END DESC, "
                      "CASE WHEN t.status IN ('running', 'queued', 'paused') THEN t.position ELSE 0 END ASC, "
                      "CASE WHEN t.status IN ('running', 'queued', 'paused') THEN t.id ELSE -t.id END ASC",
                      (project_id,))
        return {"tasks": rows}

    @app.post("/api/projects/{project_id}/tasks")
    async def create_task(project_id: int, body: TaskIn):
        project_row(project_id)
        title = body.title.strip() or (body.prompt.strip().splitlines()[0][:120] if body.prompt.strip() else "")
        if not title:
            raise HTTPException(400, tr("A title or a task text is needed"))
        if body.depends_on and not db.one("SELECT id FROM tasks WHERE id = ? AND project_id = ?",
                                          (body.depends_on, project_id)):
            raise HTTPException(400, tr("The task it depends on was not found in this project"))
        device_id = pick_device(project_row(project_id), body.device_id)
        now = utcnow()
        position = float(db.scalar("SELECT COALESCE(MAX(position), 0) + 1 FROM tasks") or 1)
        task_id = db.insert(
            "tasks", project_id=project_id, title=title, prompt=body.prompt, kind=body.kind, status="todo",
            priority=body.priority, position=position, model=body.model.strip(), effort=body.effort.strip(),
            run_after=_norm_iso(body.run_after), depends_on=body.depends_on or None, created_at=now, updated_at=now,
            device_id=device_id,
        )
        if body.queue and body.kind == "claude":
            scheduler.queue_task(task_id)
        broker.publish("task", {"id": task_id, "project_id": project_id})
        return {"id": task_id}

    @app.post("/api/projects/{project_id}/queue-all")
    async def queue_all(project_id: int):
        project_row(project_id)
        rows = db.all("SELECT id FROM tasks WHERE project_id = ? AND kind = 'claude' AND status = 'todo' "
                      "AND question IS NULL ORDER BY priority DESC, position ASC", (project_id,))
        for row in rows:
            scheduler.queue_task(row["id"])
        return {"queued": len(rows)}

    @app.get("/api/queue")
    async def get_queue():
        now = time.time()
        busy = scheduler.busy_projects()
        items = []
        for row in scheduler.queue_rows():
            row.pop("project_config", None)
            row["blocked"] = scheduler.blocked_reason(row, now, busy)
            items.append(row)
        return {"items": items, "scheduler": scheduler.state, "running": scheduler.status_payload()["running"]}

    @app.get("/api/tasks/{task_id}")
    async def get_task(task_id: int):
        task = db.one(TASK_LIST_SQL + "WHERE t.id = ?", (task_id,))
        if task is None:
            raise HTTPException(404, tr("Task not found"))
        project = project_row(task["project_id"])
        runs = db.all("SELECT r.*, d.name AS device_name FROM runs r LEFT JOIN devices d ON d.id = r.device_id "
                      "WHERE r.task_id = ? ORDER BY r.id DESC", (task_id,))
        for run in runs:
            run["week_delta"] = _week_delta(run)
            _json(run, "changes", "usage_start", "usage_end")
            run.pop("log_path", None)
        dependency = db.one("SELECT id, title, status FROM tasks WHERE id = ?", (task["depends_on"],)) if task["depends_on"] else None
        handle = scheduler.handles.get(task_id)
        proposed = db.all("SELECT id, title, status FROM tasks WHERE proposed_by = ? ORDER BY id", (task_id,))
        return {
            "task": task, "runs": runs, "dependency": dependency, "proposed": proposed,
            "project": {"id": project["id"], "name": project["name"], "path": project["path"]},
            "running_run_id": handle.run_id if handle else None,
            "stopping": handle.stop_mode if handle else None,
            "device": devices.public(devices.get(task["device_id"])) if devices.get(task["device_id"]) else None,
        }

    @app.patch("/api/tasks/{task_id}")
    async def patch_task(task_id: int, body: TaskPatch):
        task = db.one("SELECT * FROM tasks WHERE id = ?", (task_id,))
        if task is None:
            raise HTTPException(404, tr("Task not found"))
        fields: dict[str, Any] = {"updated_at": utcnow()}
        for key in ("title", "prompt", "kind", "priority", "model", "effort"):
            value = getattr(body, key)
            if value is not None:
                fields[key] = value.strip() if isinstance(value, str) and key != "prompt" else value
        if "title" in fields and not fields["title"]:
            raise HTTPException(400, tr("The title can't be empty"))
        if body.clear_run_after:
            fields["run_after"] = None
        elif body.run_after is not None:
            fields["run_after"] = _norm_iso(body.run_after)
        if body.clear_depends_on:
            fields["depends_on"] = None
        elif body.depends_on is not None:
            if body.depends_on == task_id:
                raise HTTPException(400, tr("A task can't depend on itself"))
            if not db.one("SELECT id FROM tasks WHERE id = ? AND project_id = ?", (body.depends_on, task["project_id"])):
                raise HTTPException(400, tr("The task it depends on was not found in this project"))
            fields["depends_on"] = body.depends_on
        if body.device_id is not None:
            if task["status"] == "running" or scheduler.starting == task_id:
                raise HTTPException(409, tr("The task is running: where it runs can be changed after it stops"))
            if body.device_id and devices.get(body.device_id) is None:
                raise HTTPException(400, tr("Device not found"))
            fields["device_id"] = body.device_id or None
        if task["status"] == "running" and ("prompt" in fields or "kind" in fields):
            raise HTTPException(409, tr("The text of a running task can't be changed"))
        if fields.get("kind") == "manual" and task["status"] in ("queued", "paused"):
            fields["status"] = "todo"
        db.update("tasks", task_id, **fields)
        broker.publish("task", {"id": task_id, "project_id": task["project_id"]})
        scheduler.wake()
        return {"ok": True}

    @app.delete("/api/tasks/{task_id}")
    async def delete_task(task_id: int):
        task = db.one("SELECT * FROM tasks WHERE id = ?", (task_id,))
        if task is None:
            raise HTTPException(404, tr("Task not found"))
        if task["status"] == "running":
            raise HTTPException(409, tr("Stop the task first"))
        remove_logs("SELECT log_path FROM runs WHERE task_id = ?", (task_id,))
        db.run("DELETE FROM tasks WHERE id = ?", (task_id,))
        broker.publish("task", {"id": task_id, "project_id": task["project_id"]})
        return {"ok": True}

    @app.post("/api/tasks/{task_id}/approve")
    async def approve_task(task_id: int, body: ApproveIn):
        """A task Claude proposed becomes a normal one (and goes to the queue when asked)."""
        task = db.one("SELECT * FROM tasks WHERE id = ?", (task_id,))
        if task is None:
            raise HTTPException(404, tr("Task not found"))
        if task["status"] != "proposed":
            raise HTTPException(400, tr("The task no longer waits for approval"))
        db.update("tasks", task_id, status="todo", updated_at=utcnow())
        if body.queue and task["kind"] == "claude":
            action(scheduler.queue_task, task_id, "fresh")
        broker.publish("task", {"id": task_id, "project_id": task["project_id"]})
        return {"ok": True}

    @app.post("/api/tasks/{task_id}/reject")
    async def reject_task(task_id: int):
        task = db.one("SELECT * FROM tasks WHERE id = ?", (task_id,))
        if task is None:
            raise HTTPException(404, tr("Task not found"))
        if task["status"] != "proposed":
            raise HTTPException(400, tr("The task no longer waits for approval"))
        db.run("DELETE FROM tasks WHERE id = ?", (task_id,))
        broker.publish("task", {"id": task_id, "project_id": task["project_id"]})
        return {"ok": True}

    @app.post("/api/tasks/{task_id}/queue")
    async def queue_task(task_id: int, body: QueueIn):
        return action(scheduler.queue_task, task_id, body.mode)

    @app.post("/api/tasks/{task_id}/force")
    async def force_task(task_id: int):
        return action(scheduler.force_task, task_id)

    @app.post("/api/tasks/{task_id}/unqueue")
    async def unqueue_task(task_id: int):
        return action(scheduler.unqueue_task, task_id)

    @app.post("/api/tasks/{task_id}/stop")
    async def stop_task(task_id: int):
        return action(scheduler.stop_task, task_id)

    @app.post("/api/tasks/{task_id}/done")
    async def done_task(task_id: int, body: DoneIn):
        return action(scheduler.set_done, task_id, body.done)

    @app.post("/api/tasks/{task_id}/followup")
    async def followup_task(task_id: int, body: FollowupIn):
        action(scheduler.check_followup, task_id)      # a refusal must leave the files for another try
        return action(scheduler.followup, task_id, with_attachments(task_id, body.prompt, body.attachments))

    @app.post("/api/tasks/{task_id}/move")
    async def move_task(task_id: int, body: MoveIn):
        return action(scheduler.move_task, task_id, body.direction)

    # ------------------------------------------------------------------ Claude Code sessions on this server
    # A branch-off (or a question about a session) waiting for its start still holds the id of the session it
    # comes from; that session is not its own until the run reports the new id.
    NOT_FORKING = "NOT (t.next_kind = 'fork' AND t.next_prompt IS NOT NULL)"

    def session_links() -> dict[str, dict]:
        """Nightshift tasks that own a session, newest first per session. A session a run continued under another
        task's id (a fork) is linked through the run, so it still has its project and device."""
        links: dict[str, dict] = {}
        for row in db.all("SELECT t.id, t.project_id, t.session_id, t.status, t.title, t.interactive, t.origin, t.wait_reason, "
                          "t.forced, t.question, t.device_id, d.name AS device_name FROM tasks t "
                          "LEFT JOIN devices d ON d.id = t.device_id WHERE t.session_id IS NOT NULL AND " + NOT_FORKING
                          + " ORDER BY t.id DESC"):
            links.setdefault(row["session_id"], row)
        for row in db.all("SELECT r.session_id, r.project_id, r.device_id, d.name AS device_name FROM runs r "
                          "LEFT JOIN devices d ON d.id = r.device_id WHERE r.session_id IS NOT NULL ORDER BY r.id DESC"):
            link = links.get(row["session_id"])
            if link is None:
                links[row["session_id"]] = {"run_only": True, **row}
            elif not link.get("device_id") and row["device_id"] and "run_device" not in link:
                link["run_device"] = row  # the newest run of the session went on a device
        return links

    def session_project(info, projects: list[dict], link: dict | None) -> dict | None:
        """The project of a session: by its folder on the server, else by the task or run that made it (a session
        from a device has the device's path inside), else by the folder under ~/.claude/projects it lies in."""
        project = owner_project(info.cwd, projects)
        if project is None and link:
            project = next((p for p in projects if p["id"] == link["project_id"]), None)
        if project is None and info.folder:
            project = next((p for p in projects if project_folder_name(str(p["path"])) == info.folder), None)
        return project

    def session_entry(info, projects: list[dict], links: dict[str, dict], running: dict[str, int]) -> dict:
        data = info.public()
        link = links.get(info.id)
        project = session_project(info, projects, link)
        task = link if link and not link.get("run_only") else None
        device = link if link and link.get("device_id") else (link or {}).get("run_device")
        data.update(
            project_id=project["id"] if project else None, project_name=project["name"] if project else None,
            device_id=device["device_id"] if device else None, device_name=device["device_name"] if device else None,
            task_id=task["id"] if task else None, task_status=task["status"] if task else None,
            wait_reason=task["wait_reason"] if task else None, forced=bool(task and task["forced"]), running=info.id in running,
            question=json.loads(task["question"]) if task and task["question"] else None,
            cwd_exists=bool(info.cwd) and Path(info.cwd).is_dir(), ask=bool(task and asking.is_question(task["origin"])),
        )
        return data

    def pending_sessions(projects: list[dict], known: set[str], project_id: int | None) -> list[dict]:
        """Sessions created in Nightshift that have not started yet (no transcript so far)."""
        rows = db.all("SELECT t.*, p.name AS project_name, d.name AS device_name FROM tasks t "
                      "JOIN projects p ON p.id = t.project_id LEFT JOIN devices d ON d.id = t.device_id "
                      "WHERE t.origin IN ('session', ?) AND t.session_id IS NOT NULL AND " + NOT_FORKING
                      + " ORDER BY t.id DESC LIMIT 200", (asking.PROJECT,))
        result = []
        for row in rows:
            if row["session_id"] in known or (project_id and row["project_id"] != project_id):
                continue
            result.append({
                "id": row["session_id"], "title": row["title"], "first_prompt": row["prompt"][:300],
                "last_prompt": row["prompt"][:300], "cwd": row["cwd"] or "", "created_at": row["created_at"],
                "updated_at": row["updated_at"], "prompts": 0, "replies": 0, "model": row["model"], "source": "Nightshift",
                "project_id": row["project_id"], "project_name": row["project_name"], "task_id": row["id"],
                "task_status": row["status"], "wait_reason": row["wait_reason"], "forced": bool(row["forced"]), "running": row["status"] == "running",
                "pending": True, "cost_usd": None, "last_error": row["last_error"] or "", "git_branch": "",
                "cwd_exists": True, "device_id": row["device_id"], "device_name": row["device_name"],
                "ask": asking.is_question(row["origin"]),
            })
        return result

    def running_sessions() -> dict[str, int]:
        return {h.session_id: h.task_id for h in scheduler.handles.values()}

    @app.get("/api/sessions")
    async def list_sessions(project_id: int | None = None, q: str = "", limit: int = 300):
        infos = await asyncio.to_thread(session_index.scan)
        projects = db.all("SELECT id, name, path FROM projects WHERE archived = 0")
        links, running = session_links(), running_sessions()
        items = [session_entry(i, projects, links, running) for i in infos]
        if project_id:
            items = [i for i in items if i["project_id"] == project_id]
        items = pending_sessions(projects, {i.id for i in infos}, project_id) + items
        if q.strip():
            needle = q.strip().lower()
            items = [i for i in items if needle in " ".join(str(i.get(k) or "") for k in (
                "title", "first_prompt", "last_prompt", "cwd", "project_name", "id")).lower()]
        return {"sessions": items[: max(1, min(limit, 2000))], "total": len(items),
                "claude_home": str(session_index.home)}

    def session_or_404(session_id: str):
        if not valid_session_id(session_id):
            raise HTTPException(404, tr("Session not found"))
        return session_index.find(session_id)

    @app.get("/api/sessions/{session_id}")
    async def get_session(session_id: str):
        info = await asyncio.to_thread(session_or_404, session_id)
        projects = db.all("SELECT id, name, path FROM projects WHERE archived = 0")
        links, running = session_links(), running_sessions()
        if info is None:
            pending = [p for p in pending_sessions(projects, set(), None) if p["id"] == session_id]
            if not pending:
                raise HTTPException(404, tr("Session not found"))
            data = pending[0]
        else:
            data = session_entry(info, projects, links, running)
        task_id = data.get("task_id")
        handle = scheduler.handles.get(task_id) if task_id else None
        data["running_run_id"] = handle.run_id if handle else None
        data["stopping"] = handle.stop_mode if handle else None
        return {"session": data}

    @app.get("/api/sessions/{session_id}/transcript")
    async def session_transcript(session_id: str, limit: int = 300, end: int | None = None):
        if not valid_session_id(session_id):
            raise HTTPException(404, tr("Session not found"))
        items = await asyncio.to_thread(session_index.transcript, session_id)
        if items is None:
            return {"items": [], "start": 0, "total": 0}
        total = len(items)
        stop = total if end is None else max(0, min(end, total))
        start = max(0, stop - max(1, min(limit, 2000)))
        return {"items": items[start:stop], "start": start, "total": total}

    def new_session_task(project: dict, title: str, prompt: str, model: str, effort: str,
                         session_id: str | None, cwd: str | None, status: str, device_id: int | None = None,
                         origin: str = "session") -> int:
        now = utcnow()
        position = float(db.scalar("SELECT COALESCE(MAX(position), 0) + 1 FROM tasks") or 1)
        return db.insert(
            "tasks", project_id=project["id"], title=title[:300], prompt=prompt, kind="claude", status=status,
            priority=0, position=position, model=model, effort=effort, session_id=session_id, cwd=cwd,
            interactive=1, origin=origin, created_at=now, updated_at=now,
            queued_at=now if status == "queued" else None, device_id=device_id,
        )

    @app.post("/api/sessions")
    async def create_session(body: SessionIn):
        project = project_row(body.project_id)
        title = body.title.strip() or body.prompt.strip().splitlines()[0][:120]
        if body.ask:
            if body.where == "cloud":
                raise HTTPException(400, tr("A question about the project is answered on the server or a device, not in the cloud"))
            title = asking.title(body.title or body.prompt)
        if body.where == "cloud":
            if body.attachments:
                raise HTTPException(400, tr("Files can't go to a cloud session: start a session on the server"))
            message_id = cloud.enqueue_create(project["id"], title, body.prompt)
            activity.add(tr("Cloud session “{title}” is waiting to be sent", title=title), "info", project["id"])
            return {"cloud_message_id": message_id}
        import uuid as _uuid

        session_id = str(_uuid.uuid4())
        task_id = new_session_task(project, title, body.prompt, body.model.strip(), body.effort.strip(),
                                   session_id, None, "todo" if body.attachments else "queued",
                                   pick_device(project, body.device_id), asking.PROJECT if body.ask else "session")
        if body.attachments:
            try:
                prompt = with_attachments(task_id, body.prompt, body.attachments)
            except HTTPException:
                db.run("DELETE FROM tasks WHERE id = ?", (task_id,))
                raise
            db.update("tasks", task_id, prompt=prompt, status="queued", queued_at=utcnow(), updated_at=utcnow())
        broker.publish("task", {"id": task_id, "project_id": project["id"]})
        scheduler.wake()
        return {"task_id": task_id, "session_id": session_id}

    def task_for_session(session_id: str) -> dict | None:
        return db.one("SELECT * FROM tasks t WHERE session_id = ? AND " + NOT_FORKING + " ORDER BY id DESC LIMIT 1",
                      (session_id,))

    def project_for_folder(cwd: str) -> dict:
        projects = db.all("SELECT * FROM projects WHERE archived = 0")
        project = owner_project(cwd, projects)
        if project is not None:
            return project
        folder = Path(cwd)
        if not folder.is_dir():
            raise HTTPException(409, tr("This session's folder is not on the server: {path}", path=cwd))
        existing = db.one("SELECT * FROM projects WHERE path = ?", (str(folder),))
        if existing:  # archived project with this folder: bring it back
            db.update("projects", existing["id"], archived=0, updated_at=utcnow())
            return existing
        now = utcnow()
        project_id = db.insert("projects", name=folder.name or str(folder), path=str(folder), description="",
                               config=json.dumps(clean_config({}), ensure_ascii=False), created_at=now, updated_at=now)
        activity.add(tr("Project “{name}” added (from a Claude Code session)", name=folder.name), "info", project_id)
        broker.publish("project", {"id": project_id})
        return project_row(project_id)

    @app.post("/api/sessions/{session_id}/message")
    async def session_message(session_id: str, body: SessionMessageIn):
        info = await asyncio.to_thread(session_or_404, session_id)
        task = task_for_session(session_id)
        if info is None:
            if task and task["status"] in ("queued", "running", "paused"):
                raise HTTPException(409, tr("The session hasn't started yet: wait for the first answer"))
            raise HTTPException(404, tr("Session not found"))
        if task and task["status"] == "running":
            raise HTTPException(409, tr("Claude is still answering: wait for the end of the answer or stop it"))
        branch = body.fork or body.ask
        if branch or task is None:
            link = session_links().get(session_id)
            device_id = task.get("device_id") if task else None
            if task:
                project = project_row(task["project_id"])
            else:
                found = session_project(info, db.all("SELECT * FROM projects WHERE archived = 0"), link)
                project = found or project_for_folder(info.cwd)
                device_id = (link or {}).get("device_id")
            cwd = info.cwd if info.cwd and info.cwd.rstrip("/") != project["path"].rstrip("/") else None
            if device_id or (cwd and not Path(cwd).is_dir()):
                cwd = None  # the folder of a device session is on the device
            if body.ask:
                title, first, origin = asking.title(body.text), body.text, asking.SESSION
            else:
                title, first, origin = (f"↳ {info.title}" if body.fork else info.title), info.first_prompt, "session"
            task_id = new_session_task(project, title, first, "", "", session_id, cwd, "done", device_id, origin)
        else:
            task_id = task["id"]
            db.update("tasks", task_id, interactive=1)
        action(scheduler.check_followup, task_id)      # a refusal must leave the files for another try
        text = with_attachments(task_id, body.text, body.attachments)
        try:
            scheduler.followup(task_id, text, "fork" if branch else "followup")
        except Scheduler.ActionError as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"task_id": task_id}

    @app.post("/api/sessions/{session_id}/stop")
    async def session_stop(session_id: str):
        task = task_for_session(session_id)
        if task is None:
            raise HTTPException(404, tr("The session wasn't started from Nightshift"))
        if task["status"] in ("queued", "paused"):
            return action(scheduler.unqueue_task, task["id"])
        return action(scheduler.stop_task, task["id"])

    # ------------------------------------------------------------------ the same actions for the Telegram bot
    async def telegram_sessions() -> list[dict]:
        return (await list_sessions(limit=10))["sessions"]

    async def telegram_session(session_id: str) -> dict:
        return (await get_session(session_id))["session"]

    async def telegram_last_answer(session_id: str) -> str:
        items = await asyncio.to_thread(session_index.transcript, session_id) or []
        return next((i["text"] for i in reversed(items) if i["k"] == "assistant"), "")

    async def telegram_task_action(name: str, task_id: int) -> None:
        if name in ("approve", "approveq"):
            await approve_task(task_id, ApproveIn(queue=name == "approveq"))
        elif name == "reject":
            await reject_task(task_id)
        else:
            call = {"stop": scheduler.stop_task, "unqueue": scheduler.unqueue_task, "queue": scheduler.queue_task,
                    "force": scheduler.force_task, "done": lambda i: scheduler.set_done(i, True)}[name]
            action(call, task_id)

    async def telegram_create_task(project_id: int, text: str, files: list[str]) -> dict:
        if not files:
            return await create_task(project_id, TaskIn(prompt=text, queue=True))
        task_id = (await create_task(project_id, TaskIn(prompt=text)))["id"]
        try:
            prompt = with_attachments(task_id, text, files)
        except HTTPException:
            await delete_task(task_id)
            raise
        db.update("tasks", task_id, prompt=prompt, updated_at=utcnow())
        action(scheduler.queue_task, task_id)
        return {"id": task_id}

    async def telegram_extend_task(task_id: int, text: str, files: list[str]) -> None:
        action(scheduler.check_extend, task_id)
        action(scheduler.extend_prompt, task_id, with_attachments(task_id, text, files))

    async def telegram_pause_machine(device_id: int | None, paused: bool) -> dict:
        if device_id:
            return await change_device(device_id, DevicePatchIn(paused=paused))
        return await server_toggle("pause" if paused else "resume")

    telegram.uploads = uploads
    telegram.actions = SimpleNamespace(
        scheduler_toggle=scheduler_toggle, list_sessions=telegram_sessions, get_session=telegram_session,
        last_answer=telegram_last_answer, task_action=telegram_task_action,
        session_message=lambda session_id, text, files, ask=False: session_message(
            session_id, SessionMessageIn(text=text, attachments=files, ask=ask)),
        followup=lambda task_id, text, files: followup_task(task_id, FollowupIn(prompt=text, attachments=files)),
        create_session=lambda project_id, text, files, ask=False: create_session(
            SessionIn(project_id=project_id, prompt=text, attachments=files, ask=ask)),
        create_task=telegram_create_task, extend_task=telegram_extend_task, pause_machine=telegram_pause_machine,
    )

    # ------------------------------------------------------------------ attachments
    @app.post("/api/uploads")
    async def upload(request: Request, name: str = ""):
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > UPLOAD_LIMIT:
            raise HTTPException(413, tr("The file is bigger than {n} MB", n=UPLOAD_LIMIT // 1024 // 1024))
        try:
            return await uploads.save(name or "file", request.stream())
        except UploadError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.delete("/api/uploads/{token}")
    async def upload_discard(token: str):
        uploads.discard(token)
        return {"ok": True}

    @app.get("/api/uploads/file/{rel:path}")
    async def upload_file(rel: str):
        target = uploads.resolve(rel)
        if target is None:
            raise HTTPException(404, tr("File not found"))
        media = files.guess_type(target)
        inline = media.startswith("image/") and not media.endswith("svg+xml") or media == "application/pdf" \
            or media.startswith("text/plain")
        return FileResponse(target, media_type=media if inline or not media.startswith("text/") else "text/plain",
                            headers={"Content-Disposition": "inline" if inline else "attachment",
                                     "Content-Security-Policy": "default-src 'none'; img-src 'self'; "
                                                                "style-src 'unsafe-inline'; frame-ancestors 'self'",
                                     "X-Frame-Options": "SAMEORIGIN"})

    # ------------------------------------------------------------------ Claude cloud sessions
    @app.get("/api/cloud")
    async def cloud_list(project_id: int | None = None):
        return {"sessions": cloud.sessions(project_id), "pending": cloud.pending(project_id), **cloud.payload()}

    @app.post("/api/cloud/sessions")
    async def cloud_add(body: CloudAddIn):
        if body.project_id:
            project_row(body.project_id)
        try:
            session_id = cloud.add_existing(body.ref, body.project_id, body.title)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"id": session_id}

    @app.post("/api/cloud/sessions/{cloud_id}/message")
    async def cloud_message(cloud_id: str, body: CloudMessageIn):
        try:
            message_id = cloud.enqueue_message(cloud_id, body.text)
        except KeyError as exc:
            raise HTTPException(404, tr("Cloud session not found")) from exc
        return {"id": message_id}

    @app.delete("/api/cloud/sessions/{cloud_id}")
    async def cloud_forget(cloud_id: str):
        db.run("DELETE FROM cloud_messages WHERE cloud_session_id = ? AND status IN ('pending', 'error')", (cloud_id,))
        db.run("DELETE FROM cloud_sessions WHERE id = ?", (cloud_id,))
        broker.publish("cloud", cloud.payload())
        return {"ok": True}

    @app.delete("/api/cloud/messages/{message_id}")
    async def cloud_cancel(message_id: int):
        if not cloud.cancel(message_id):
            raise HTTPException(409, tr("This message has already been sent"))
        return {"ok": True}

    @app.post("/api/cloud/messages/{message_id}/retry")
    async def cloud_retry(message_id: int):
        if not cloud.retry(message_id):
            raise HTTPException(409, tr("Only a message with an error can be retried"))
        return {"ok": True}

    @app.post("/api/cloud/messages/{message_id}/force")
    async def cloud_force(message_id: int):
        if not cloud.force(message_id):
            raise HTTPException(409, tr("This message has already been sent"))
        return {"ok": True}

    # ------------------------------------------------------------------ material from claude.ai
    @app.get("/api/claude")
    async def claude_list(project_id: int | None = None, unassigned: bool = False, kind: str | None = None):
        items = claude_store.listing(project_id=project_id, unassigned=unassigned, kind=kind)
        counts = {row["k"]: row["n"] for row in db.all(
            "SELECT COALESCE(CAST(project_id AS TEXT), 'none') AS k, COUNT(*) AS n FROM claude_items GROUP BY project_id")}
        return {"items": items, "counts": counts, "total": len(items)}

    def claude_item(item_id: int) -> dict:
        item = claude_store.get(item_id)
        if item is None:
            raise HTTPException(404, tr("Not found"))
        return item

    @app.get("/api/claude/{item_id}")
    async def claude_get(item_id: int):
        item = claude_item(item_id)
        item["files"] = claude_store.files(item_id)
        token = auth.claude_token(item_id)
        item["raw_base"] = f"/claude-files/{token}/{item_id}/"
        if item["kind"] == "chat":
            raw = claude_store.read_text(item_id, "chat.json") or "{}"
            item["messages"] = json.loads(raw).get("messages", [])
        elif item["kind"] == "design":
            item["canvas"] = json.loads(claude_store.read_text(item_id, "canvas.json") or "{}")
        else:
            main = item["meta"].get("file") or next((f["path"] for f in item["files"]), None)
            item["main_file"] = main
            if main and Path(main).suffix.lower() in (".md", ".txt", ".json", ".jsx", ".js", ".ts", ".tsx", ".py",
                                                      ".css", ".mmd", ".csv", ".yaml", ".yml", ".sh", ".dart", ".sql"):
                item["text"] = claude_store.read_text(item_id, main)
        return item

    @app.get("/api/claude/{item_id}/file")
    async def claude_file_text(item_id: int, path: str):
        claude_item(item_id)
        text = claude_store.read_text(item_id, path)
        if text is None:
            raise HTTPException(404, tr("File not found"))
        return {"path": path, "text": text}

    @app.patch("/api/claude/{item_id}")
    async def claude_patch(item_id: int, body: ClaudeItemPatch):
        claude_item(item_id)
        if body.project_id is not None:
            project_row(body.project_id)
        db.update("claude_items", item_id, project_id=body.project_id)
        return {"ok": True}

    @app.delete("/api/claude/{item_id}")
    async def claude_delete(item_id: int):
        claude_item(item_id)
        claude_store.delete(item_id)
        return {"ok": True}

    @app.get("/claude-files/{token}/{item_id}/{file_path:path}")
    async def claude_raw(token: str, item_id: int, file_path: str):
        if not auth.check_claude_token(token, item_id):
            raise HTTPException(404)
        target = claude_store.resolve(item_id, file_path)
        if target is None:
            raise HTTPException(404)
        return FileResponse(target, media_type=files.guess_type(target),
                            headers={"Content-Security-Policy": FILE_CSP, "Cache-Control": "private, no-store"})

    # ------------------------------------------------------------------ runs & logs
    @app.get("/api/runs/{run_id}/log")
    async def run_log(run_id: int, after: int = 0):
        run = db.one("SELECT log_path FROM runs WHERE id = ?", (run_id,))
        if run is None:
            raise HTTPException(404, tr("Run not found"))
        entries: list[dict] = []
        total = 0
        path = Path(run["log_path"] or "")
        if path.is_file():
            def read() -> tuple[list[dict], int]:
                collected: list[dict] = []
                count = 0
                with path.open("rb") as fh:
                    for raw in fh:
                        text = raw.decode("utf-8", "replace").strip()
                        if not text:
                            continue
                        try:
                            event = json.loads(text)
                            items = claude_cli.summarize(event) if isinstance(event, dict) else []
                        except ValueError:
                            items = [{"k": "raw", "text": text[:2000]}]
                        for item in items:
                            if count >= after:
                                collected.append(item)
                            count += 1
                return collected, count

            entries, total = await asyncio.to_thread(read)
        truncated = len(entries) > 1500
        return {"entries": entries[-1500:], "total": total, "truncated": truncated}

    # ------------------------------------------------------------------ devices (the owner's side)
    def device_or_404(device_id: int) -> dict:
        device = devices.get(device_id)
        if device is None:
            raise HTTPException(404, tr("Device not found"))
        return device

    def busy_devices() -> dict[int, dict]:
        return {h.device_id: {"task_id": h.task_id, "title": h.title, "project_name": h.project_name}
                for h in scheduler.handles.values() if h.device_id}

    @app.get("/api/devices")
    async def list_devices():
        busy = busy_devices()
        return {"devices": [devices.public(d, busy) for d in devices.list()], "version": __version__}

    @app.post("/api/devices")
    async def create_device(body: DeviceIn):
        try:
            device_id, token = devices.create(body.name)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        activity.add(tr("Device “{name}” added", name=body.name.strip()), "info")
        broker.publish("devices", {})
        return {"id": device_id, "token": token}

    @app.patch("/api/devices/{device_id}")
    async def change_device(device_id: int, body: DevicePatchIn):
        device = device_or_404(device_id)
        if body.name is not None:
            try:
                devices.rename(device_id, body.name)
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
        if body.screen is not None and body.screen != bool(device.get("screen")):
            devices.set_screen(device_id, body.screen)
            activity.add(tr("Device “{name}”: its screen may be seen and controlled (here and by Claude in its tasks)",
                            name=device["name"]) if body.screen
                         else tr("Device “{name}”: screen control is off", name=device["name"]), "warn" if body.screen else "info")
        stopped = 0
        if body.paused is not None and body.paused != bool(device.get("paused")):
            stopped = scheduler.pause_machine(device_id, body.paused)
            activity.add(tr("Device “{name}” is paused: nothing runs there until it is resumed", name=device["name"])
                         + (tr(" (tasks paused: {n})", n=stopped) if stopped else "") if body.paused
                         else tr("Device “{name}” works again", name=device["name"]), "warn" if body.paused else "info")
        broker.publish("devices", {})
        return {"ok": True, "stopped": stopped}

    def screen_device(device_id: int) -> dict:
        device = device_or_404(device_id)
        if not device.get("screen"):
            raise HTTPException(403, tr("Screen control is off for this device: turn it on in Settings → Devices"))
        return device

    @app.get("/api/devices/{device_id}/screen")
    async def device_screen(device_id: int, max_side: int = 1600):
        """A screenshot of the device's main screen (the agent takes it when asked)."""
        screen_device(device_id)
        try:
            answer = await devices.ask(device_id, "screen", max_side=max(320, min(2560, max_side)))
        except AskError as exc:
            raise HTTPException(exc.status, str(exc)) from exc
        if not isinstance(answer, tuple):
            raise HTTPException(502, tr("Bad answer"))
        data, mime = answer
        return Response(data, media_type=mime if mime.startswith("image/") else "application/octet-stream",
                        headers={"Cache-Control": "no-store"})

    @app.post("/api/devices/{device_id}/input")
    async def device_input(device_id: int, body: ScreenActionIn):
        """A click, a scroll, a key or text on the device's screen."""
        screen_device(device_id)
        action = {k: v for k, v in body.model_dump().items() if v is not None}
        try:
            await devices.ask(device_id, "input", action=action)
        except AskError as exc:
            raise HTTPException(exc.status, str(exc)) from exc
        return {"ok": True}

    @app.post("/api/devices/{device_id}/token")
    async def device_token(device_id: int):
        device = device_or_404(device_id)
        token = devices.new_token(device_id)
        activity.add(tr("Device “{name}”: a new token; the old one no longer works", name=device["name"]), "warn")
        return {"token": token}

    @app.delete("/api/devices/{device_id}")
    async def delete_device(device_id: int):
        device = device_or_404(device_id)
        if any(h.device_id == device_id for h in scheduler.handles.values()):
            raise HTTPException(409, tr("A task is running on the device: stop it first"))
        # Its tasks must not quietly move to the server: they leave the queue and wait for a decision.
        db.run("UPDATE tasks SET status = 'todo', wait_reason = ?, resume_after = NULL, forced = 0, updated_at = ? "
               "WHERE device_id = ? AND status IN ('queued', 'paused')",
               (tr("The device was removed: choose where to run the task"), utcnow(), device_id))
        db.run("UPDATE tasks SET device_id = NULL WHERE device_id = ?", (device_id,))
        db.run("UPDATE projects SET config = json_set(config, '$.device_id', 0) "
               "WHERE json_extract(config, '$.device_id') = ?", (device_id,))
        devices.delete(device_id)
        activity.add(tr("Device “{name}” removed", name=device["name"]), "info")
        broker.publish("devices", {})
        broker.publish("task", {"id": 0, "project_id": 0})
        return {"ok": True}

    @app.get("/api/projects/{project_id}/env")
    async def get_project_env(project_id: int):
        project_row(project_id)
        name, text = project_env(project_id)
        return {"file": name, "text": text}

    @app.put("/api/projects/{project_id}/env")
    async def put_project_env(project_id: int, body: EnvIn):
        row = project_row(project_id)
        if "\x00" in body.text:
            raise HTTPException(400, tr("The text has a zero byte"))
        if body.text.strip():
            settings.set_internal(env_key(project_id), body.text)
        else:
            db.run("DELETE FROM settings WHERE key = ?", ("_" + env_key(project_id),))
        activity.add(tr("Project “{name}”: the environment for devices was changed", name=row["name"]), "info", project_id)
        broker.publish("project", {"id": project_id})
        return {"ok": True}

    # ------------------------------------------------------------------ the agent's side (a device token)
    def agent_device(request: Request) -> dict:
        device = devices.authenticate(request.headers.get("authorization"))
        if device is None:
            raise HTTPException(401, tr("Unknown device token: add the device again in Nightshift (Settings → Devices)"))
        return device

    def agent_run(device: dict, run_id: int) -> dict:
        run = db.one("SELECT * FROM runs WHERE id = ? AND device_id = ?", (run_id, device["id"]))
        if run is None:
            raise HTTPException(404, tr("Run not found"))
        return run

    @app.get("/api/agent/download")
    async def agent_download(request: Request):
        """nightshift-agent.pyz for a device: with its token, or from the signed-in web interface."""
        if not auth.check_session(request.cookies.get(COOKIE_NAME)):
            agent_device(request)
        data = await asyncio.to_thread(build_agent_zip)
        return Response(data, media_type="application/zip",
                        headers={"Content-Disposition": 'attachment; filename="nightshift-agent.pyz"'})

    @app.post("/api/agent/hello")
    async def agent_hello(body: AgentHelloIn, request: Request):
        device = agent_device(request)
        devices.touch(device, body.info)
        broker.publish("devices", {})
        return {"device": {"id": device["id"], "name": device["name"]}, "version": __version__,
                "poll": POLL_SECONDS, "language": settings.get("ui_language")}

    @app.post("/api/agent/poll")
    async def agent_poll(body: AgentPollIn, request: Request):
        device = agent_device(request)
        devices.touch(device)
        stops = scheduler.remote_seen(device["id"], body.running)
        answer = await devices.poll(device, body.running, timeout=0 if stops or not body.wait else POLL_SECONDS)
        answer["stops"] = {**answer["stops"], **stops}
        scheduler.remote_taken(device["id"], answer["jobs"])
        return answer

    @app.post("/api/agent/asks/{ask_id}")
    async def agent_answer(ask_id: str, request: Request, mime: str = ""):
        """The agent's answer to a question about its files: JSON, or a file's bytes (application/octet-stream)."""
        device = agent_device(request)
        devices.seen[device["id"]] = time.time()
        chunks, size = [], 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > files.RAW_LIMIT + 1024 * 1024:
                raise HTTPException(413, tr("Too big"))
            chunks.append(chunk)
        data = b"".join(chunks)
        if request.headers.get("content-type", "").startswith("application/octet-stream"):
            answer: Any = (data, mime[:200] or "application/octet-stream")
        else:
            try:
                answer = json.loads(data.decode("utf-8") or "{}")
            except ValueError as exc:
                raise HTTPException(400, tr("Bad answer")) from exc
        return {"known": devices.answer(device["id"], ask_id, answer)}

    @app.post("/api/agent/runs/{run_id}/events")
    async def agent_events(run_id: int, body: AgentEventsIn, request: Request):
        device = agent_device(request)
        devices.seen[device["id"]] = time.time()
        return scheduler.remote_events(device["id"], run_id, body.lines, body.stderr, body.seq)

    @app.post("/api/agent/runs/{run_id}/finish")
    async def agent_finish(run_id: int, body: AgentFinishIn, request: Request):
        device = agent_device(request)
        devices.seen[device["id"]] = time.time()
        return scheduler.remote_finish(device["id"], run_id, body.model_dump())

    @app.get("/api/agent/runs/{run_id}/bundle/{name}")
    async def agent_bundle(run_id: int, name: str, request: Request):
        """The run's read-only material as tar.gz: the claude.ai context or the files attached to messages."""
        device = agent_device(request)
        run = agent_run(device, run_id)
        if name == "context":
            folder = await asyncio.to_thread(materialize_context, claude_store, run["project_id"],
                                             cfg.data_dir / "claude-context")
        elif name == "uploads":
            folder = uploads.task_dir(run["task_id"])
        else:
            raise HTTPException(404, tr("Not found"))
        if folder is None or not folder.is_dir():
            raise HTTPException(404, tr("Not found"))
        data = await asyncio.to_thread(tar_folder, folder)
        if len(data) > BUNDLE_LIMIT:
            raise HTTPException(413, tr("Too big"))
        return Response(data, media_type="application/gzip")

    def session_allowed(session_id: str) -> bool:
        """A device may read only sessions of Nightshift's own runs, not every session on the server."""
        return valid_session_id(session_id) and bool(
            db.scalar("SELECT 1 FROM runs WHERE session_id = ? UNION SELECT 1 FROM tasks WHERE session_id = ?",
                      (session_id, session_id)))

    def session_file(session_id: str) -> Path | None:
        found = sorted(session_index.root.glob(f"*/{session_id}.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True) \
            if session_index.root.is_dir() else []
        return found[0] if found else None

    @app.get("/api/agent/sessions/{session_id}")
    async def agent_session_get(session_id: str, request: Request):
        agent_device(request)
        path = session_file(session_id) if session_allowed(session_id) else None
        if path is None:
            raise HTTPException(404, tr("Session not found"))
        return FileResponse(path, media_type="application/x-ndjson")

    @app.put("/api/agent/sessions/{session_id}")
    async def agent_session_put(session_id: str, run_id: int, request: Request):
        """The agent keeps the session on the server after every run (gzip): another device, or the server
        itself, can go on with it, and the Sessions page shows it."""
        device = agent_device(request)
        run = agent_run(device, run_id)
        task = db.one("SELECT session_id FROM tasks WHERE id = ?", (run["task_id"],))
        if not valid_session_id(session_id) or session_id not in (run["session_id"], (task or {}).get("session_id")):
            raise HTTPException(400, tr("The session doesn't belong to this run"))
        project = project_row(run["project_id"])
        target = session_file(session_id) or session_index.root / project_folder_name(project["path"]) / f"{session_id}.jsonl"

        def store(chunks_path: Path) -> None:
            import gzip
            import shutil as _shutil

            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(target.name + ".nightshift-tmp")
            with gzip.open(chunks_path, "rb") as src, open(tmp, "wb") as dst:
                copied = 0
                while True:
                    block = src.read(1024 * 1024)
                    if not block:
                        break
                    copied += len(block)
                    if copied > SESSION_LIMIT:
                        raise ValueError("too big")
                    dst.write(block)
            os.replace(tmp, target)
            _shutil.rmtree(chunks_path.parent, ignore_errors=True)

        incoming = cfg.data_dir / "incoming" / f"{run_id}-{os.getpid()}-{time.time_ns()}"
        incoming.mkdir(parents=True, exist_ok=True)
        raw = incoming / "session.gz"
        size = 0
        try:
            with raw.open("wb") as fh:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > SESSION_LIMIT:
                        raise HTTPException(413, tr("Too big"))
                    fh.write(chunk)
            await asyncio.to_thread(store, raw)
        except (OSError, ValueError, EOFError) as exc:
            raise HTTPException(400, tr("Could not store the session: {error}", error=exc)) from exc
        finally:
            import shutil as _shutil
            _shutil.rmtree(incoming, ignore_errors=True)
        return {"ok": True}

    # ------------------------------------------------------------------ artifacts & files
    # Where the Artifacts tab reads a project's files: the server's folder, or the copy on a device (a project
    # that lives on a laptop: a game with big assets is not copied to the server; the agent answers instead).
    def server_has_files(path: str) -> bool:
        folder = Path(path)
        try:
            return folder.is_dir() and any(child.name != ".git" for child in folder.iterdir())
        except OSError:
            return False

    def files_source(project: dict, source: str = "auto") -> dict[str, Any]:
        """{"kind": "server" | "device", "device_id", "device_name", "online", "folder", "server_files"}"""
        pcfg = load_project_config(project["config"])
        device_id = int(pcfg["device_id"] or 0) or db.scalar(
            "SELECT device_id FROM runs WHERE project_id = ? AND device_id IS NOT NULL ORDER BY id DESC LIMIT 1",
            (project["id"],))
        device = devices.get(device_id) if device_id else None
        on_server = server_has_files(project["path"])
        info: dict[str, Any] = {"kind": "server", "server_files": on_server, "device_id": None}
        if device is not None:
            info.update(device_id=device["id"], device_name=device["name"], online=devices.online(device["id"]),
                        folder=device_folder(pcfg, project["name"]))
        if source == "device" and device is None:
            raise HTTPException(400, tr("The project has no device"))
        if device is not None and (source == "device" or (source != "server" and not on_server)):
            info["kind"] = "device"
        return info

    async def ask_device(src: dict, op: str, **args: Any) -> Any:
        try:
            return await devices.ask(src["device_id"], op, folder=src["folder"], **args)
        except AskError as exc:
            raise HTTPException(exc.status, str(exc)) from exc

    raw_cache: dict[tuple, tuple[float, bytes, str]] = {}
    RAW_CACHE_BYTES, RAW_CACHE_SECONDS = 32 * 1024 * 1024, 60.0

    async def device_raw(src: dict, path: str) -> tuple[bytes, str]:
        """A file's bytes from the device; kept a minute in memory (a gallery or an HTML page asks again)."""
        key = (src["device_id"], src["folder"], path)
        now = time.time()
        hit = raw_cache.get(key)
        if hit and now - hit[0] < RAW_CACHE_SECONDS:
            return hit[1], hit[2]
        data, mime = await ask_device(src, "raw", path=path)
        for old in [k for k, v in raw_cache.items() if now - v[0] >= RAW_CACHE_SECONDS]:
            raw_cache.pop(old, None)
        while raw_cache and sum(len(v[1]) for v in raw_cache.values()) + len(data) > RAW_CACHE_BYTES:
            raw_cache.pop(min(raw_cache, key=lambda k: raw_cache[k][0]))
        if len(data) <= RAW_CACHE_BYTES // 4:
            raw_cache[key] = (now, data, mime)
        return data, mime

    def file_base(project_id: int, src: dict) -> str:
        prefix = "dfiles" if src["kind"] == "device" else "files"
        return f"/{prefix}/{auth.file_token(project_id)}/{project_id}/"

    @app.get("/api/projects/{project_id}/artifacts")
    async def artifacts(project_id: int, source: str = "auto"):
        project = project_row(project_id)
        src = files_source(project, source)
        rows = db.all(
            "SELECT r.id, r.task_id, r.status, r.started_at, r.finished_at, r.changes, r.git_after, r.git_before, "
            "t.title FROM runs r JOIN tasks t ON t.id = r.task_id WHERE r.project_id = ? AND r.changes IS NOT NULL "
            "AND r.changes != '[]' ORDER BY r.id DESC LIMIT 150", (project_id,),
        )
        latest: dict[str, dict] = {}
        for row in rows:
            _json(row, "changes")
            for change in row["changes"] or []:
                latest.setdefault(change["path"], {**change, "run_id": row["id"], "task_id": row["task_id"],
                                                   "title": row["title"], "at": row["finished_at"]})
        pcfg = load_project_config(project["config"])
        error = None
        if src["kind"] == "device":
            try:
                found = set((await ask_device(src, "exists", paths=list(latest)[:5000])).get("exists") or [])
            except HTTPException as exc:
                error, found = exc.detail, {p for p, c in latest.items() if c.get("change") != "deleted"}
        else:
            root = Path(project["path"])
            found = {p for p in latest if (root / p).is_file()}
        for path, item in latest.items():
            item["exists"] = path in found
        return {"runs": rows, "files": list(latest.values()), "artifacts_dir": pcfg["artifacts_dir"],
                "source": src, "error": error}

    @app.get("/api/projects/{project_id}/gallery")
    async def project_gallery(project_id: int, source: str = "auto"):
        """Pictures of the project (schemes, screenshots, illustrations), not code."""
        project = project_row(project_id)
        src = files_source(project, source)
        rows = db.all(
            "SELECT r.id, r.task_id, r.finished_at, r.changes, t.title FROM runs r JOIN tasks t ON t.id = r.task_id "
            "WHERE r.project_id = ? AND r.changes IS NOT NULL AND r.changes != '[]' ORDER BY r.id DESC LIMIT 300",
            (project_id,),
        )
        from_tasks: dict[str, dict] = {}
        for row in rows:
            for change in json.loads(row["changes"] or "[]"):
                if change.get("change") != "deleted":
                    from_tasks.setdefault(change["path"], {"task_id": row["task_id"], "title": row["title"],
                                                           "at": row["finished_at"]})
        pcfg = load_project_config(project["config"])
        error = None
        if src["kind"] == "device":
            try:
                images = (await ask_device(src, "images")).get("images") or []
            except HTTPException as exc:
                error, images = exc.detail, []
            data = gallery.group([i for i in images if isinstance(i, list) and len(i) == 2], pcfg["artifacts_dir"],
                                 from_tasks)
        else:
            data = await asyncio.to_thread(gallery.scan, project["path"], pcfg["artifacts_dir"], from_tasks)
        data["base_url"] = file_base(project_id, src)
        data["source"], data["error"] = src, error
        # designs (snapshots of the canvas) and picture artifacts imported from claude.ai
        visuals = []
        for item in claude_store.listing(project_id=project_id):
            if item["kind"] not in ("design", "artifact"):
                continue
            meta = item.get("meta") or {}
            base = f"/claude-files/{auth.claude_token(item['id'])}/{item['id']}/"
            pictures = [p["file"] for p in meta.get("previews") or [] if p.get("file")]
            main_file = str(meta.get("file") or "")
            if item["kind"] == "artifact":
                if Path(main_file).suffix.lower() not in gallery.IMAGE_EXT:
                    continue  # code and text stay out of the pictures
                pictures = [main_file]
            visuals.append({"id": item["id"], "kind": item["kind"], "title": item["title"],
                            "updated_at": item.get("updated_at"), "pictures": [base + p for p in pictures]})
        data["claude"] = visuals
        return data

    @app.get("/api/projects/{project_id}/tree")
    async def tree(project_id: int, path: str = "", source: str = "auto"):
        project = project_row(project_id)
        src = files_source(project, source)
        if src["kind"] == "device":
            listing = await ask_device(src, "list", path=path)
        else:
            try:
                listing = await asyncio.to_thread(files.list_dir, project["path"], path)
            except (files.PathError, OSError) as exc:
                raise HTTPException(400, str(exc)) from exc
        return {**listing, "source": src}

    @app.get("/api/projects/{project_id}/file")
    async def file_preview(project_id: int, path: str, source: str = "auto"):
        project = project_row(project_id)
        src = files_source(project, source)
        if src["kind"] == "device":
            info = await ask_device(src, "preview", path=path)
        else:
            try:
                info = await asyncio.to_thread(files.preview, project["path"], path)
            except (files.PathError, OSError) as exc:
                raise HTTPException(400, str(exc)) from exc
        base = file_base(project_id, src)
        info["raw_url"] = base + str(info["path"])
        info["base_url"] = base
        info["source"] = src
        return info

    @app.get("/api/projects/{project_id}/diff")
    async def diff(project_id: int, path: str, sha: str | None = None, source: str = "auto"):
        project = project_row(project_id)
        src = files_source(project, source)
        if src["kind"] == "device":
            answer = await ask_device(src, "diff", path=path, sha=sha)
            return {"diff": str(answer.get("diff") or "")}
        try:
            files.resolve_inside(project["path"], path)
        except files.PathError as exc:
            raise HTTPException(400, str(exc)) from exc
        text = await asyncio.to_thread(gitops.file_diff, project["path"], sha, path)
        return {"diff": text}

    @app.get("/files/{token}/{project_id}/{file_path:path}")
    async def raw_file(token: str, project_id: int, file_path: str):
        if not auth.check_file_token(token, project_id):
            raise HTTPException(404)
        project = db.one("SELECT path FROM projects WHERE id = ?", (project_id,))
        if project is None:
            raise HTTPException(404)
        try:
            target = files.resolve_inside(project["path"], file_path)
        except files.PathError as exc:
            raise HTTPException(404) from exc
        if not target.is_file():
            raise HTTPException(404)
        return FileResponse(
            target, media_type=files.guess_type(target),
            headers={"Content-Security-Policy": FILE_CSP, "Cache-Control": "private, max-age=60",
                     "Content-Disposition": "inline"},
        )

    @app.get("/dfiles/{token}/{project_id}/{file_path:path}")
    async def raw_device_file(token: str, project_id: int, file_path: str):
        """A file of the project's copy on its device (relative links of an HTML page or Markdown work too)."""
        if not auth.check_file_token(token, project_id):
            raise HTTPException(404)
        project = db.one("SELECT * FROM projects WHERE id = ?", (project_id,))
        if project is None:
            raise HTTPException(404)
        src = files_source(project, "device")
        try:
            data, mime = await device_raw(src, file_path)
        except HTTPException as exc:
            return PlainTextResponse(str(exc.detail), status_code=exc.status_code if exc.status_code != 400 else 404,
                                     headers={"Content-Security-Policy": FILE_CSP})
        return Response(data, media_type=mime, headers={"Content-Security-Policy": FILE_CSP,
                                                        "Cache-Control": "private, max-age=60",
                                                        "Content-Disposition": "inline"})

    # ------------------------------------------------------------------ versions
    @app.get("/api/projects/{project_id}/versions")
    async def versions(project_id: int):
        project = project_row(project_id)
        path = project["path"]
        if not Path(path).is_dir() or not await asyncio.to_thread(gitops.is_repo, path):
            return {"is_repo": False}

        def collect() -> dict:
            tag_list = gitops.tags(path)
            latest = tag_list[0] if tag_list else None
            unreleased = gitops.log(path, f"{latest['name']}..HEAD" if latest else None, limit=300)
            return {
                "tags": tag_list, "latest": latest, "unreleased": unreleased,
                "history": gitops.log(path, limit=80), "suggest": gitops.suggest_versions(tag_list),
                "remote_url": gitops.remote_web_url(path), "has_commits": gitops.head(path) is not None,
            }

        data = await asyncio.to_thread(collect)
        since = data["latest"]["date"] if data["latest"] else None
        since_iso = iso_from_ts(ts_from_iso(since)) if since else None
        # A task is unreleased if its commit is after the last tag, or it was finished after the tag.
        unreleased_shas = {c["sha"] for c in data["unreleased"]}
        candidates = db.all(
            "SELECT t.id, t.title, t.done_at, "
            "(SELECT GROUP_CONCAT(r.git_after) FROM runs r WHERE r.task_id = t.id AND r.git_after IS NOT NULL) AS shas "
            "FROM tasks t WHERE t.project_id = ? AND t.status = 'done' ORDER BY t.done_at", (project_id,),
        )
        done = []
        for task in candidates:
            shas = set((task.pop("shas") or "").split(","))
            if not since_iso or (shas & unreleased_shas) or (task["done_at"] or "") > since_iso:
                done.append(task)
        lines = []
        if done:
            lines.append("## " + tr("What was done"))
            lines += [f"- {t['title']}" for t in done]
        manual_commits = [c for c in data["unreleased"] if not c["by_claude"]]
        if manual_commits:
            lines.append("")
            lines.append("## " + tr("Other changes"))
            lines += [f"- {c['subject']} ({c['short']})" for c in manual_commits[:50]]
        data["done_tasks"] = done
        data["notes_draft"] = "\n".join(lines).strip()
        data["is_repo"] = True
        data["push_tags"] = load_project_config(project["config"])["push_tags"]
        return data

    @app.post("/api/projects/{project_id}/release")
    async def release(project_id: int, body: ReleaseIn):
        project = project_row(project_id)
        path = project["path"]
        if not await asyncio.to_thread(gitops.is_repo, path):
            raise HTTPException(400, tr("The project is not a git repository"))
        error = await asyncio.to_thread(gitops.create_tag, path, body.version.strip(), body.notes.strip())
        if error:
            raise HTTPException(400, error)
        pushed, push_error = False, None
        if body.push:
            push_error = await asyncio.to_thread(gitops.push_tag, path, body.version.strip())
            pushed = push_error is None
        activity.add(tr("Version {version} released", version=body.version.strip()) + (tr(" and pushed to origin") if pushed else ""),
                     "success", project_id)
        await notifier.send("done", "🏷 " + tr("{name}: version {version} released", name=project['name'], version=body.version.strip()))
        return {"ok": True, "pushed": pushed, "push_error": push_error}

    # ------------------------------------------------------------------ web UI
    # Asset URLs carry a content hash: a CDN in front (Cloudflare, for example) caches /static/*
    # for hours, and without it a browser would keep the previous version of the UI.
    import hashlib

    def asset_version() -> str:
        digest = hashlib.sha256()
        for name in ("app.js", "style.css", "ru.js"):
            digest.update((STATIC_DIR / name).read_bytes())
        return digest.hexdigest()[:12]

    index_template = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    version = asset_version()
    index_template = index_template.replace('"/static/app.js"', f'"/static/app.js?v={version}"') \
        .replace('"/static/style.css"', f'"/static/style.css?v={version}"')
    app_script = f'<script src="/static/app.js?v={version}"></script>'
    index_by_language = {
        "en": index_template,
        # Russian: the language mark that app.js reads, and the translations loaded before it.
        "ru": index_template.replace('<html lang="en">', '<html lang="ru">')
        .replace("Nightshift needs JavaScript.", translate("Nightshift needs JavaScript.", "ru"))
        .replace(app_script, f'<script src="/static/ru.js?v={version}"></script>\n  {app_script}'),
    }

    @app.get("/")
    async def index():
        html = index_by_language.get(settings.get("ui_language"), index_template)
        return HTMLResponse(html, headers={"Cache-Control": "no-cache"})

    @app.get("/favicon.svg")
    async def favicon():
        return FileResponse(STATIC_DIR / "favicon.svg", media_type="image/svg+xml")

    @app.get("/robots.txt")
    async def robots():
        return PlainTextResponse("User-agent: *\nDisallow: /\n")

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.exception_handler(SettingsError)
    async def settings_error(_request: Request, exc: SettingsError):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    return app


def dual_stack_socket(port: int):
    """One socket for IPv6 and IPv4 (asyncio would make '::' IPv6-only)."""
    import socket

    sock = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
    sock.bind(("::", port))
    sock.set_inheritable(True)
    return sock


def run() -> None:
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = load_config()
    app = create_app(cfg)
    log.info("Nightshift %s on http://%s:%s (data: %s, claude: %s)", __version__, cfg.host, cfg.port,
             cfg.data_dir, cfg.claude_bin)
    if cfg.trusted_proxies:
        nets = ", ".join(str(n) for n in cfg.trusted_proxies)
        if cfg.proxy_only:
            log.info("Connections only from localhost and %s", nets)
        else:
            log.info("The visitor address is taken from the proxy headers of %s", nets)
    def server_for(host: str):
        return uvicorn.Server(uvicorn.Config(app, host=host, port=cfg.port, log_level="info",
                                             proxy_headers=False, timeout_graceful_shutdown=5))

    sockets = None
    if cfg.host.strip("[]") == "::":
        try:
            sockets = [dual_stack_socket(cfg.port)]
            server = server_for("::")
        except OSError as exc:
            log.warning("IPv6 is not available (%s): listening on IPv4 0.0.0.0", exc)
            server = server_for("0.0.0.0")
    else:
        server = server_for(cfg.host)
    server.run(sockets=sockets)
    if not server.started:
        # The start failed (an error while starting up, the port taken). uvicorn.Server.run() returns quietly then;
        # systemd must see a failure: that is what starts the automatic rollback after a deploy.
        log.error("Nightshift did not start")
        raise SystemExit(3)


if __name__ == "__main__":
    run()
