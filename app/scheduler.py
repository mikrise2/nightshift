"""The queue: picks the next task, checks plan limits, runs `claude -p` and reacts to its events."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import subprocess
import threading
import time
import uuid
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import asking, cgroups, claude_cli, devices as devices_mod, gitops, memguard, proposals, questions, taskcheck
from .config import Config
from .db import Database, Settings, iso_from_ts, ts_from_iso, utcnow
from .events import Activity, Broker
from .notify import Notifier
from .projects import load_config as load_project_config
from .i18n import translate, tr
from .schedule import active_now
from .claude_import import materialize_context
from .sessions import SessionIndex
from .usage import Decision, UsageTracker, check_forced, check_running, check_start, norm_ts

log = logging.getLogger("nightshift.scheduler")


# Stored on paused tasks in the interface language at that moment (tr()); _variants() recognises both languages.
RESTART_REASON = "Paused: Nightshift was restarting (a deploy); the task goes on by itself in the same session"
MEMORY_REASON = "Paused: the server ran short of memory"
STOPPED_BY_HAND = "Stopped by hand"
# Added to the system prompt of a run on a device whose screen Claude may use.
SCREEN_NOTE = ("This task runs on the owner's computer, and you can see and control its screen with the tools "
               "mcp__nightshift-screen__* (screenshot, click, move_mouse, drag, scroll, type_text, key, wait). Use "
               "them when the task needs the graphical interface: to run and check an app or a game you build, to "
               "look at how something is drawn, to use a program that has no command line. Take a screenshot "
               "first and after each action; coordinates are the pixels of the latest screenshot. The owner may be "
               "using the computer at the same time: don't close their windows or programs, don't type into "
               "windows you didn't open, and leave the screen as you found it when done.")


def _variants(text: str) -> tuple[str, str]:
    """A reason kept in the database may be in either interface language (or from before a switch)."""
    return text, translate(text, "ru")


def _starts_with(value: str | None, text: str) -> bool:
    return any((value or "").startswith(v) for v in _variants(text))


def _add_months(dt: datetime, months: int) -> datetime:
    month = dt.month - 1 + months
    year = dt.year + month // 12
    return dt.replace(year=year, month=month % 12 + 1)


def _fmt_until(ts: float | None) -> str:
    if not ts:
        return ""
    return datetime.fromtimestamp(ts).astimezone().strftime("%d.%m %H:%M")


class RemoteProc:
    """Stands in for subprocess.Popen when the CLI runs on a device: the agent's events come through a queue,
    signals go to the agent with its next request."""

    pid = 0

    def __init__(self, hub: "devices_mod.DeviceHub", device_id: int, run_id: int):
        self.hub, self.device_id, self.run_id = hub, device_id, run_id
        self.returncode: int | None = None
        self.queue: asyncio.Queue = asyncio.Queue()
        self.last_contact = time.time()
        self.taken = False                 # the agent picked the job up
        self.taken_at = 0.0
        self.stop: str | None = None       # the strongest signal asked for so far
        self.finish: dict | None = None    # what the agent reported at the end (or why it was given up)
        self.next_seq: int | None = None

    def poll(self) -> int | None:
        return self.returncode

    def signal(self, how: str) -> None:
        if self.returncode is not None:
            return
        order = ("interrupt", "terminate", "kill")
        if self.stop is None or order.index(how) > order.index(self.stop):
            self.stop = how
        if not self.taken and self.hub.drop_job(self.device_id, self.run_id):
            self.queue.put_nowait(("exit", {"exit_code": None, "not_started": True}))
            return
        self.hub.send_stop(self.device_id, self.run_id, self.stop)


@dataclass
class RunHandle:
    task_id: int
    project_id: int
    run_id: int
    kind: str
    prompt: str
    proc: subprocess.Popen
    billing: str
    model: str
    title: str
    project_name: str
    path: str
    snapshot: dict
    auto_commit: bool
    started: float
    session_id: str
    prior_session_cost: float
    stdin_text: str | None = None
    result: dict | None = None
    reported_model: str | None = None
    saw_init: bool = False
    last_event: float = 0.0
    last_limits: float = 0.0
    stop_mode: str | None = None          # pause | user | shutdown | memory | machine
    stop_at: float | None = None          # when we asked it to stop
    oom_kills: int = 0                    # processes of the run the kernel killed for lack of memory
    result_at: float | None = None        # when the CLI reported the end of the turn
    stop_reason: str | None = None
    pause_until: float | None = None
    rejected_until: float | None = None
    stderr: deque = field(default_factory=lambda: deque(maxlen=80))
    done: asyncio.Event = field(default_factory=asyncio.Event)
    interactive: bool = False
    forced: bool = False                  # started (or told to go on) over the thresholds from the settings
    device_id: int | None = None          # runs on a device through the agent (proc is a RemoteProc)
    device_name: str = ""
    shares_project: bool = False          # a read-only question: doesn't keep the project's other tasks waiting


class Scheduler:
    RESTART_PAUSE = 20.0  # a task paused by a restart goes on this many seconds after the new start
    GRACE_SIGINT = 45.0   # let claude finish the current turn after SIGINT
    GRACE_SIGTERM = 15.0
    TICK_MAX = 300.0

    AUTH_RECHECK = 300.0  # seconds between login checks while the CLI cannot sign in

    def __init__(self, cfg: Config, db: Database, settings: Settings, usage: UsageTracker,
                 broker: Broker, activity: Activity, notifier: Notifier, sessions: SessionIndex | None = None):
        self.cfg = cfg
        self.db = db
        self.settings = settings
        self.usage = usage
        self.broker = broker
        self.activity = activity
        self.notifier = notifier
        self.handles: dict[int, RunHandle] = {}
        self.starting: int | None = None  # the task whose process is being started right now
        self.sessions = sessions or SessionIndex()
        self.claude_store: Any = None  # set by the app: material imported from claude.ai
        # Set by the app: turns the answer of a “settings by description” run into a proposal; returns an
        # error text when the answer holds no usable settings.
        self.autoconfig_hook: Any = None
        self.uploads: Any = None  # set by the app: files attached to session messages
        self.devices: devices_mod.DeviceHub | None = None  # set by the app: computers that run tasks with the agent
        self.project_env: Any = None  # set by the app: project id -> (file name, text) of its .env kept for devices
        # Set by the app: projects whose deploy is running now (a container of ids) — no task starts there.
        self.deploying: Any = ()
        # Set when the CLI cannot sign in (broken token, expired login): nothing starts until it works.
        self.auth_problem: dict[str, Any] | None = None
        self.state: dict[str, Any] = {"state": "starting", "reason": tr("Starting…"), "until": None, "since": time.time()}
        self.memory: memguard.MemState | None = None   # last reading, see _memory_check
        self.cgroups = cgroups.RunCgroups()            # set up at start when the service owns its cgroup
        self.tool_env = cgroups.tool_env_script(cfg.data_dir) if os.name != "nt" else None
        self._mem_strikes = 0
        self._mem_last_strike = 0.0
        self._mem_calm_until = 0.0
        self.cli: dict[str, Any] = {"binary": cfg.claude_bin, "version": None, "auth": None, "checked_at": None, "error": None}
        self.cli_version: tuple[int, ...] | None = None
        self.last_probe: dict[str, Any] = {"ts": None, "ok": None, "error": None, "reason": None}
        self._wake: asyncio.Event | None = None
        self._probe_lock: asyncio.Lock | None = None
        self._loop_task: asyncio.Task | None = None
        self._stopping = False
        self._wait_key: tuple | None = None
        self._last_cli_check = 0.0

    # ------------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        self._wake = asyncio.Event()
        self._probe_lock = asyncio.Lock()
        self.cfg.logs_dir.mkdir(parents=True, exist_ok=True)
        self.recover()
        self._loop_task = asyncio.create_task(self._run(), name="nightshift-scheduler")

    async def shutdown(self) -> None:
        """A stop or a restart (a deploy): running tasks are paused, not lost, and go on by themselves after
        the start, in the same session."""
        self._stopping = True
        # Runs on devices go on there; after the start the agent finds them again (see recover).
        handles = [h for h in self.handles.values() if h.device_id is None]
        for handle in handles:
            self.request_stop(handle, "shutdown", tr("Nightshift is restarting (a deploy or the service stopping)"))
        if handles:
            await asyncio.wait([asyncio.create_task(h.done.wait()) for h in handles],
                               timeout=self.GRACE_SIGINT + self.GRACE_SIGTERM + 5)
        if self._loop_task:
            self._loop_task.cancel()

    def wake(self) -> None:
        if self._wake is not None:
            self._wake.set()

    async def _run(self) -> None:
        await self.refresh_cli()
        while not self._stopping:
            try:
                delay = await self.tick()
            except Exception:  # noqa: BLE001 - the loop must survive anything
                log.exception("scheduler tick failed")
                delay = 30.0
            if time.time() - self._last_cli_check > 1800:
                asyncio.create_task(self.refresh_cli())
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=max(0.2, min(delay, self.TICK_MAX)))
            except asyncio.TimeoutError:
                pass
            self._wake.clear()

    async def refresh_cli(self) -> dict:
        self._last_cli_check = time.time()
        env = claude_cli.child_env(dict(os.environ), "subscription", None)
        version, error = await asyncio.to_thread(claude_cli.cli_version, self.cfg.claude_bin, env)
        auth = await asyncio.to_thread(claude_cli.auth_status, self.cfg.claude_bin, env) if version else None
        self.cli.update({"version": version, "auth": auth, "error": error, "checked_at": time.time()})
        self.cli_version = claude_cli.parse_version(version)
        self.broker.publish("status", self.status_payload())
        return self.cli

    def recover(self) -> None:
        """After a crash or restart: nothing can still be 'running'."""
        continue_prompt = self.settings.get("continue_prompt")
        reattached: set[int] = set()
        for run in self.db.all("SELECT * FROM runs WHERE status = 'running'"):
            if run.get("device_id") and self._reattach_remote(run):
                reattached.add(run["task_id"])
                continue
            self._kill_stale(run.get("pid"))
            self.db.update("runs", run["id"], status="interrupted", finished_at=utcnow(),
                           error=tr("The service was restarted while it ran"))
        for task in self.db.all("SELECT * FROM tasks WHERE status = 'running'"):
            if task["id"] in reattached:
                continue
            last = self.db.one("SELECT * FROM runs WHERE task_id = ? ORDER BY id DESC LIMIT 1", (task["id"],))
            started = bool(last and self._log_has_init(last.get("log_path")))
            fields: dict[str, Any] = {"status": "paused", "updated_at": utcnow(), "resume_after": utcnow(),
                                      "wait_reason": tr(RESTART_REASON)}
            if started:
                fields.update(next_prompt=continue_prompt, next_kind="resume")
            elif last and last["kind"] != "start":
                fields.update(next_prompt=last["prompt"], next_kind=last["kind"])
            else:
                fields.update(session_id=None, next_prompt=None, next_kind=None)
            self.db.update("tasks", task["id"], **fields)
            self.activity.add(tr("Task “{title}” was paused by a restart: going on", title=task['title']), "warn",
                              task["project_id"], task["id"])

    def _reattach_remote(self, run: dict) -> bool:
        """A run on a device goes on while Nightshift restarts: wait for its agent to report again."""
        if self.devices is None:
            return False
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return False
        row = self.db.one("SELECT t.*, p.name AS project_name FROM tasks t JOIN projects p ON p.id = t.project_id "
                          "WHERE t.id = ? AND t.status = 'running'", (run["task_id"],))
        device = self.devices.get(run["device_id"])
        if row is None or device is None:
            return False
        prior = 0.0
        if run["kind"] in ("resume", "followup") and run["session_id"]:
            prior = float(self.db.scalar(
                "SELECT session_cost FROM runs WHERE session_id = ? AND session_cost IS NOT NULL AND id < ? "
                "ORDER BY id DESC LIMIT 1", (run["session_id"], run["id"])) or 0.0)
        proc = RemoteProc(self.devices, device["id"], run["id"])
        proc.taken, proc.taken_at = True, time.time()
        handle = RunHandle(
            task_id=row["id"], project_id=row["project_id"], run_id=run["id"], kind=run["kind"],
            prompt=run["prompt"] or "", proc=proc, billing=run["billing"], model=run["model"] or "", title=row["title"],
            project_name=row["project_name"], path="", snapshot={}, auto_commit=False,
            started=ts_from_iso(run["started_at"]) or time.time(), session_id=run["session_id"] or "",
            prior_session_cost=prior, last_event=time.time(), interactive=bool(row["interactive"]),
            forced=bool(row["forced"]), device_id=device["id"], device_name=device["name"],
        )
        handle.saw_init = self._log_has_init(run.get("log_path"))
        self.handles[row["id"]] = handle
        loop.create_task(self._watch_remote(handle))
        log.info("run %s on device %s: waiting for the agent after the restart", run["id"], device["id"])
        return True

    @staticmethod
    def _log_has_init(path: str | None) -> bool:
        if not path:
            return False
        try:
            with open(path, "rb") as fh:
                return b'"init"' in fh.read(200_000)
        except OSError:
            return False

    @staticmethod
    def _kill_stale(pid: int | None) -> None:
        if not pid or os.name == "nt":
            return
        try:
            cmdline = Path(f"/proc/{pid}/cmdline").read_bytes()
        except OSError:
            return
        if b"claude" not in cmdline:
            return
        try:
            os.killpg(pid, signal.SIGTERM)
        except OSError:
            pass

    # ------------------------------------------------------------------ status
    def _set_state(self, state: str, reason: str, until: float | None, delay: float) -> float:
        changed = (self.state.get("state"), self.state.get("reason"), self.state.get("until")) != (state, reason, until)
        if changed:
            self.state = {"state": state, "reason": reason, "until": until, "since": time.time()}
            self.broker.publish("status", self.status_payload())
        if state == "waiting":
            key = (reason.split(":")[0], int(until // 600) if until else None)
            if key != self._wait_key:
                self._wait_key = key
                tail = tr(" Going on at about {time}.", time=_fmt_until(until)) if until else ""
                self.activity.add(tr("The queue is waiting: {reason}.", reason=reason) + tail, "info")
                asyncio.create_task(self.notifier.send("waiting", "⏳ " + tr("The queue is waiting: {reason}.", reason=reason) + tail))
        elif state in ("running", "idle"):
            self._wait_key = None
        return delay

    @staticmethod
    def _sleep_until(until: float | None) -> float:
        if not until:
            return 60.0
        return max(1.0, min(until - time.time() + 1.0, 300.0))

    def usage_payload(self) -> dict:
        s = self.settings.all()
        return {
            "windows": self.usage.snapshot(),
            "overage": self.usage.overage_active,
            "last_update": self.usage.last_update,
            "probe": self.last_probe,
            "caps": {
                "weekly": s["weekly_cap"], "reserve": s["start_reserve"], "session": s["session_cap"],
                "pacing": s["pacing"],
            },
        }

    def billing_payload(self) -> dict:
        s = self.settings.all()
        data: dict[str, Any] = {"mode": s["billing_mode"], "api_key": bool(self.cfg.api_key)}
        if self.cfg.api_key:
            spent, start, end = self.api_spent(s, time.time())
            data.update(spent=round(spent, 4), budget=s["api_monthly_budget"], cap_pct=s["api_cap_pct"],
                        cycle_start=start, cycle_end=end)
        return data

    def status_payload(self) -> dict:
        counts = {r["status"]: r["n"] for r in self.db.all("SELECT status, COUNT(*) AS n FROM tasks GROUP BY status")}
        running = [{
            "task_id": h.task_id, "run_id": h.run_id, "project_id": h.project_id, "title": h.title,
            "project_name": h.project_name, "started": h.started, "billing": h.billing,
            "model": h.reported_model or h.model, "stopping": h.stop_mode, "session_id": h.session_id,
            "interactive": h.interactive, "forced": h.forced, "device_id": h.device_id, "device_name": h.device_name,
        } for h in self.handles.values()]
        return {
            "scheduler": self.state, "running": running, "counts": counts, "usage": self.usage_payload(),
            "cli": self.cli, "billing": self.billing_payload(), "auth_problem": self.auth_problem,
            "memory": {**self.memory.payload(), "fence": self.cgroups.note} if self.memory else None,
            "server_paused": bool(self.settings.get("server_paused")),
        }

    def _publish_task(self, task_id: int, project_id: int) -> None:
        self.broker.publish("task", {"id": task_id, "project_id": project_id})

    # ------------------------------------------------------------------ the loop
    async def tick(self) -> float:
        delay = await self._tick()
        timer = self._next_timer()
        if timer is not None:
            delay = min(delay, max(0.5, timer - time.time() + 0.5))
        return delay

    def _next_timer(self) -> float | None:
        """Earliest moment a paused task resumes or a delayed task becomes ready."""
        now_iso = iso_from_ts(time.time())
        candidates = [
            self.db.scalar("SELECT MIN(resume_after) FROM tasks WHERE status = 'paused'"),
            self.db.scalar("SELECT MIN(run_after) FROM tasks WHERE status = 'queued' AND run_after > ?", (now_iso,)),
        ]
        stamps = [ts for ts in (ts_from_iso(c) for c in candidates if c) if ts is not None]
        return min(stamps) if stamps else None

    async def _tick(self) -> float:
        now = time.time()
        s = self.settings.all()
        self._release_paused(now)
        self._watch_devices(now)
        self._stop_on_paused_machines(s)
        self._memory_check(s, now)
        if self.handles:
            await self._probe_during_runs(s, now)
        if self.auth_problem is not None:
            if now - float(self.auth_problem.get("ts") or 0) < self.AUTH_RECHECK:
                return self._set_state("auth", self.auth_problem["reason"], None,
                                       self.AUTH_RECHECK - (now - float(self.auth_problem["ts"])))
            if not self._has_ready(now):
                return self._set_state("auth", self.auth_problem["reason"], None, 60)
            self._set_state("checking", tr("Checking the sign-in to Claude"), None, 1)
            await self.probe(reason=tr("sign-in check"), force=True)
            if self.auth_problem is not None:
                return self._set_state("auth", self.auth_problem["reason"], None, self.AUTH_RECHECK)

        # Runs on devices use neither the server's slots nor its memory.
        local = self._local_handles()
        interactive_running = sum(1 for h in local if h.interactive)
        queue_running = len(local) - interactive_running
        slots = int(s.get("session_slots", 1))
        if slots > 0:
            queue_free = queue_running < s["max_parallel"]
            session_free = interactive_running < slots
        else:
            queue_free = session_free = len(local) < s["max_parallel"]
        inside, next_start = active_now(s["active_hours"], s["timezone"], now)
        queue_open = inside and not s["scheduler_paused"]
        allow_queue = queue_free and queue_open
        # Forced work goes first and ignores the queue's pause and hours, but still needs a free slot.
        picked = (self._next_ready(now, allow_queue=queue_free, allow_sessions=session_free, forced_only=True)
                  or self._next_ready(now, allow_queue=allow_queue, allow_sessions=session_free, queue_open=queue_open))
        if picked is None:
            if s["scheduler_paused"]:
                return self._set_state("paused", tr("The queue is paused"), None, 30)
            if s["server_paused"] and not self.handles:
                return self._set_state("server_paused", tr("The server is paused"), None, 30)
            if not queue_free:
                return self._set_state("running", tr("Tasks running: {n}", n=len(self.handles)), None,
                                       15 if len(self.handles) > 1 else 30)
            if not inside:
                return self._set_state("off_hours", tr("Outside the allowed hours ({hours})", hours=s['active_hours']), next_start,
                                       self._sleep_until(next_start))
            if self.handles:
                return self._set_state("running", tr("Tasks running: {n}", n=len(self.handles)), None,
                                       15 if len(self.handles) > 1 else 30)
            return self._set_state("idle", tr("The queue is empty"), None, 60)
        on_device = bool(picked.get("device_id"))
        memory_wait = None if on_device else self._memory_block(s, now)
        if memory_wait:
            return self._set_state("running", memory_wait, None, 15)
        # A device runs Claude with its own sign-in: the server's API key never leaves the server.
        billing, block = ("subscription", None) if on_device else self._choose_billing(s, now)
        if block is not None:
            return self._set_state("waiting", block.reason, block.until, self._sleep_until(block.until))
        model = self._model_for(picked, s)
        if billing == "subscription":
            forced = bool(picked["forced"])
            decision = self._check_limits(s, model, now, False, forced)
            if decision.need_probe:
                if s["probe_enabled"] and self._probe_due(now):
                    self._set_state("checking", tr("Checking the subscription limits"), None, 1)
                    await self.probe(reason=tr("before starting a task"))
                    if self.auth_problem is not None:
                        return self._set_state("auth", self.auth_problem["reason"], None, self.AUTH_RECHECK)
                decision = self._check_limits(s, model, time.time(), True, forced)
            if not decision.ok:
                return self._set_state("waiting", decision.reason, decision.until, self._sleep_until(decision.until))
        # Checking the limits takes seconds: the owner may have changed, answered or removed the task meanwhile.
        fresh = self.db.one("SELECT * FROM tasks WHERE id = ?", (picked["id"],))
        if fresh is None or fresh["status"] != "queued":
            return 0.2
        picked.update(fresh)
        self.starting = picked["id"]
        try:
            await self._start(picked, billing, model, s)
        finally:
            self.starting = None
        return 0.5

    # ------------------------------------------------------------------ memory
    MEM_STRIKES = 3          # readings in a row at the limit before a run is paused (ticks of ~15 s)
    MEM_PAUSE = 600.0        # a run paused for memory waits at least this long
    MEM_CALM = 120.0         # nothing new starts this long after such a pause
    MEM_WARMUP = 90.0        # a second run starts no sooner than this after the previous start
    MEM_STARVE_PSI = 40.0    # % of time everything waits for memory: the service is thrashing
    MEM_STARVE_STRIKES = 5   # readings in a row (~1 min) before a single such run is stopped
    MEM_STARVE_PSI_FENCED = 60.0     # the same inside the runs cgroup, where only the run itself suffers
    MEM_STARVE_STRIKES_FENCED = 12   # readings in a row (several minutes)

    def _memory_check(self, s: dict, now: float) -> None:
        """Runs that hit the unit's memory limit stall for hours (and slow the whole server down): with several
        runs the newest is paused; a single run that alone keeps everything stalled is stopped."""
        self.memory = self.cgroups.reading() or memguard.read()
        mem = self.memory
        active = [h for h in self._local_handles() if not h.stop_mode]
        if mem is None or not active:
            self._mem_strikes = 0
            return
        several = len(active) >= 2
        hot = several and (mem.pct >= s["mem_pause_pct"] or mem.pressure >= 30)
        # Fenced in their own cgroup, runs can't stall Nightshift or the server: a single one is stopped only
        # when it has been crawling for minutes (the kernel kills its biggest process when memory really ends).
        fenced = self.cgroups.active
        starving = mem.pressure >= (self.MEM_STARVE_PSI_FENCED if fenced else self.MEM_STARVE_PSI)
        if not (hot or starving):
            self._mem_strikes = 0
            return
        if now - self._mem_last_strike < 10:  # a burst of wake-ups is one reading
            return
        self._mem_last_strike = now
        self._mem_strikes += 1
        need = self.MEM_STRIKES if several else (self.MEM_STARVE_STRIKES_FENCED if fenced else self.MEM_STARVE_STRIKES)
        if self._mem_strikes < need:
            return
        self._mem_strikes = 0
        self._mem_calm_until = now + self.MEM_CALM
        victim = max(active, key=lambda h: (not h.interactive, h.started))
        if several:
            self.request_stop(victim, "pause", tr(MEMORY_REASON) + f" ({mem.text()})" + tr(" — going on when memory frees up"),
                              now + self.MEM_PAUSE)
        else:
            text = (tr("the task is short of the tasks' memory limit ({memory}), it has hardly moved for a few minutes. ",
                       memory=mem.text()) if fenced else
                    tr("the task is short of the service's memory ({memory}), the server began to hang. ", memory=mem.text()))
            self.request_stop(victim, "memory", text + tr("You can go on with the “Continue” button when there is more "
                                                          "memory (or ask Claude to do the same more frugally)"))

    def _memory_block(self, s: dict, now: float) -> str | None:
        """Why another run must not start next to the running ones right now."""
        local = self._local_handles()
        if not local:
            return None
        if now < self._mem_calm_until:
            return tr("Tasks running: {n} · the next one waits: memory ran short recently", n=len(local))
        newest = max(h.started for h in local)
        if now - newest < self.MEM_WARMUP:  # a run that just started has not grown to its real size yet
            return tr("Tasks running: {n} · the next one starts once it is clear how much memory the first one needs", n=len(local))
        mem = self.memory
        if mem is not None and mem.pct >= s["mem_start_pct"]:
            return tr("Tasks running: {n} · the next one waits for memory ({memory})", n=len(local), memory=mem.text())
        return None

    def _local_handles(self) -> list[RunHandle]:
        return [h for h in self.handles.values() if h.device_id is None]

    def _has_ready(self, now: float) -> bool:
        return self._next_ready(now, allow_queue=True, allow_sessions=True) is not None

    def _check_limits(self, s: dict, model: str, now: float, allow_stale: bool, forced: bool) -> Decision:
        if forced:
            return check_forced(s, self.usage, now, allow_stale)
        return check_start(s, self.usage, model, now, allow_stale)

    async def usage_gate(self, model: str = "", forced: bool = False) -> Decision:
        """The same limit check a queued task passes, for work that starts outside the queue
        (cloud sessions, Remote Control)."""
        s = self.settings.all()
        if self.auth_problem is not None:
            return Decision(False, self.auth_problem["reason"])
        if s["billing_mode"] == "api":
            return Decision(False, tr("API credits mode is on: cloud sessions work only with the subscription"))
        now = time.time()
        decision = self._check_limits(s, model, now, False, forced)
        if decision.need_probe:
            if s["probe_enabled"] and self._probe_due(now):
                await self.probe(reason=tr("before work outside the queue"))
                if self.auth_problem is not None:
                    return Decision(False, self.auth_problem["reason"])
            decision = self._check_limits(s, model, time.time(), True, forced)
        return decision

    def note_auth_problem(self, error: str) -> None:
        first = self.auth_problem is None
        reason = tr("Claude on the server can't sign in to the account: a sign-in is needed (claude auth login)")
        self.auth_problem = {"ts": time.time(), "error": (error or "")[:500], "reason": reason}
        if first:
            self.activity.add(tr("{reason}. The CLI answered: {answer}", reason=reason, answer=(error or '')[:300]), "error")
            asyncio.get_running_loop().create_task(self.notifier.send("failed", f"🔑 {reason}"))
        self.broker.publish("status", self.status_payload())

    def clear_auth_problem(self) -> None:
        if self.auth_problem is not None:
            self.auth_problem = None
            self.activity.add(tr("The sign-in to Claude on the server works again"), "success")
            self.broker.publish("status", self.status_payload())

    def _release_paused(self, now: float) -> None:
        rows = self.db.all(
            "SELECT id, project_id, wait_reason FROM tasks WHERE status = 'paused' "
            "AND (resume_after IS NULL OR resume_after <= ? OR (? AND (wait_reason LIKE ? OR wait_reason LIKE ?)))",
            (iso_from_ts(now), not self._local_handles(), *(v + "%" for v in _variants(MEMORY_REASON))),
        )
        for row in rows:
            reason = (tr("Nightshift works again: going on") if row["wait_reason"] in _variants(RESTART_REASON)
                      else tr("Memory freed up: back in the queue") if _starts_with(row["wait_reason"], MEMORY_REASON)
                      else tr("The limit renewed: back in the queue"))
            self.db.update("tasks", row["id"], status="queued", resume_after=None, updated_at=utcnow(),
                           wait_reason=reason)
            self._publish_task(row["id"], row["project_id"])

    def queue_rows(self) -> list[dict]:
        return self.db.all(
            "SELECT t.*, p.name AS project_name, p.path AS project_path, p.config AS project_config, "
            "(SELECT d.name FROM devices d WHERE d.id = t.device_id) AS device_name "
            "FROM tasks t JOIN projects p ON p.id = t.project_id "
            "WHERE t.status IN ('queued', 'running', 'paused') AND t.kind = 'claude' AND p.archived = 0 "
            "ORDER BY CASE t.status WHEN 'running' THEN 0 WHEN 'queued' THEN 1 ELSE 2 END, "
            # work that was interrupted halfway (a restart, a limit) goes on before anything new starts in
            # the same folder — the earliest interrupted first
            "t.forced DESC, t.interactive DESC, CASE WHEN t.next_kind = 'resume' THEN 0 ELSE 1 END, "
            "CASE WHEN t.next_kind = 'resume' THEN (SELECT MAX(r.started_at) FROM runs r WHERE r.task_id = t.id) END ASC, "
            "t.priority DESC, t.position ASC, t.id ASC"
        )

    def blocked_reason(self, row: dict, now: float, busy: set[int]) -> str | None:
        if row["status"] != "queued":
            return None
        if row["project_id"] in busy and not asking.is_question(row.get("origin")):
            return tr("a task is already running in this project")
        if row["project_id"] in self.deploying:
            return tr("the project is being deployed")
        device_id = row.get("device_id")
        if not device_id and self.settings.get("server_paused"):
            return tr("the server is paused: the task starts when it is resumed")
        if device_id:
            device = self.devices.get(device_id) if self.devices is not None else None
            if device is None:
                return tr("the device was removed: choose where to run the task")
            if device.get("paused"):
                return tr("the device “{name}” is paused: the task starts when it is resumed", name=device["name"])
            if not self.devices.online(device_id):
                return tr("waits for the device “{name}” to come online", name=device["name"])
            if any(h.device_id == device_id for h in self.handles.values()):
                return tr("the device “{name}” is busy with another task", name=device["name"])
        if row["run_after"] and not row["forced"] and row["run_after"] > iso_from_ts(now):
            return tr("not before {time}", time=_fmt_until(ts_from_iso(row['run_after'])))
        if row["depends_on"]:
            dep = self.db.one("SELECT status, title FROM tasks WHERE id = ?", (row["depends_on"],))
            if dep and dep["status"] != "done":
                return tr("waits for task #{id} “{title}”", id=row['depends_on'], title=dep['title'])
        if not row["interactive"] and row.get("next_kind") != "resume" and not row.get("cwd") and not device_id \
                and Path(row["project_path"]).is_dir() and gitops.merge_in_progress(row["project_path"]):
            return tr("a merge (git merge) is not finished in the project folder: the interrupted task finishes it first")
        return None

    def busy_projects(self) -> set[int]:
        """Projects whose files a running task may change: no other task starts there (a question still may)."""
        return {h.project_id for h in self.handles.values() if not h.shares_project}

    def _next_ready(self, now: float, allow_queue: bool = True, allow_sessions: bool = True,
                    forced_only: bool = False, queue_open: bool = True) -> dict | None:
        busy = self.busy_projects()
        for row in self.queue_rows():
            if row["status"] != "queued" or (forced_only and not row["forced"]):
                continue
            if row.get("device_id"):
                # A device has its own slot; the queue's pause and allowed hours still apply.
                if not (row.get("interactive") or row["forced"] or queue_open):
                    continue
            elif not (allow_sessions if row.get("interactive") else allow_queue):
                continue
            if self.blocked_reason(row, now, busy) is None:
                return row
        return None

    def _model_for(self, row: dict, s: dict) -> str:
        pcfg = load_project_config(row.get("project_config"))
        return row.get("model") or pcfg["model"] or s["default_model"] or ""

    # ------------------------------------------------------------------ billing
    def api_spent(self, s: dict, now: float) -> tuple[float, float, float]:
        current = datetime.fromtimestamp(now, timezone.utc)
        day = int(s["api_cycle_day"])
        start = current.replace(day=day, hour=0, minute=0, second=0, microsecond=0)
        if current.day < day:
            start = _add_months(start, -1)
        end = _add_months(start, 1)
        spent = self.db.scalar(
            "SELECT COALESCE(SUM(cost_usd), 0) FROM runs WHERE billing = 'api' AND started_at >= ?",
            (start.isoformat(timespec="seconds"),),
        ) or 0.0
        return float(spent), start.timestamp(), end.timestamp()

    def _choose_billing(self, s: dict, now: float) -> tuple[str, Decision | None]:
        mode = s["billing_mode"]
        if mode == "subscription" or not self.cfg.api_key:
            return "subscription", None
        spent, _start, end = self.api_spent(s, now)
        limit = float(s["api_monthly_budget"]) * float(s["api_cap_pct"]) / 100.0
        if spent < limit:
            return "api", None
        if mode == "api_then_subscription":
            return "subscription", None
        return "api", Decision(False, tr("API credits: ${spent} of ${limit} spent", spent=f"{spent:.2f}", limit=f"{limit:.2f}"), end)

    # ------------------------------------------------------------------ probe
    def _probe_due(self, now: float) -> bool:
        last = self.last_probe.get("ts")
        if not last:
            return True
        interval = 600.0 if self.last_probe.get("ok") is False else 180.0
        return now - last >= interval

    async def probe(self, reason: str = "", force: bool = False) -> dict:
        async with self._probe_lock:
            if not force and self.last_probe.get("ts") and time.time() - self.last_probe["ts"] < 30:
                return self.last_probe
            env = claude_cli.child_env(dict(os.environ), "subscription", None)
            model = self.settings.get("probe_model")
            result = await asyncio.to_thread(claude_cli.run_probe, self.cfg.claude_bin, model, env)
            for info in result["infos"]:
                self.usage.apply(info, "probe")
            self.last_probe = {"ts": time.time(), "ok": bool(result["infos"]), "error": result["error"], "reason": reason}
            if result["infos"]:
                self.clear_auth_problem()
            elif claude_cli.looks_like_auth_error(result["error"]):
                self.note_auth_problem(result["error"] or "")
            elif result["error"]:
                self.activity.add(tr("The limits check failed: {error}", error=result['error']), "warn")
            self.broker.publish("usage", self.usage_payload())
            return self.last_probe

    async def _probe_during_runs(self, s: dict, now: float) -> None:
        minutes = int(s["probe_during_run_min"])
        if not minutes or not s["probe_enabled"]:
            return
        handles = [h for h in self.handles.values() if h.billing == "subscription" and not h.stop_mode]
        if not handles:
            return
        newest = max([self.usage.last_update or 0.0] + [h.last_limits for h in handles])
        if now - newest < minutes * 60 or not self._probe_due(now):
            return
        await self.probe(reason=tr("during a long task"))
        for handle in handles:
            decision = check_running(s, self.usage, {}, handle.reported_model or handle.model, time.time(),
                                     handle.forced)
            if not decision.ok:
                self.request_stop(handle, "pause", decision.reason, decision.until)

    # ------------------------------------------------------------------ running a task
    def _fail_start(self, row: dict, message: str, short: str) -> None:
        task_id, project_id = row["id"], row["project_id"]
        self.db.update("tasks", task_id, status="failed", updated_at=utcnow(), last_error=message)
        self.activity.add(tr("Task “{title}” not started: {reason}", title=row['title'], reason=short), "error",
                          project_id, task_id)
        self._publish_task(task_id, project_id)
        self.notifier.send_soon("failed", "❌ " + tr("{project}: “{title}” not started — {reason}", project=row['project_name'],
                                                      title=row['title'], reason=short),
                                task_id=task_id, link=f"/#/t/{task_id}")

    async def _plan(self, row: dict, billing: str, model: str, s: dict, remote: bool) -> dict[str, Any]:
        """What to run: the kind, the prompt, the session and the CLI options. For a device, the server's own
        folders (attachments, claude.ai material) are replaced by marks the agent fills with its paths."""
        task_id, project_id = row["id"], row["project_id"]
        pcfg = load_project_config(row["project_config"])
        interactive = bool(row.get("interactive"))
        resume_id = row["session_id"] if row["session_id"] and row["next_prompt"] else None
        if resume_id:
            kind, prompt, session_id = row["next_kind"] or "resume", row["next_prompt"], resume_id
        else:
            # A session created from the Sessions page already has its id, so the page can follow it.
            planned = row["session_id"] if row["session_id"] and not self.sessions.exists(row["session_id"]) else None
            kind, prompt, session_id = "start", (row["prompt"] or row["title"]).strip(), planned or str(uuid.uuid4())

        # Nobody watches a queued task, so it gets the "work on your own" instructions; a session
        # the user is talking to does not.
        unattended = "" if interactive else s["unattended_prompt"].strip()
        # The project's extra folders are paths on the server: a device doesn't have them.
        extra_dirs = [] if remote else claude_cli.split_rules(pcfg["add_dirs"])
        uploads = False
        if self.uploads is not None and self.uploads.task_dir(task_id).is_dir():
            uploads = True
            if remote:
                prompt = prompt.replace(str(self.uploads.task_dir(task_id)), devices_mod.UPLOADS_MARK)
                extra_dirs.append(devices_mod.UPLOADS_MARK)
            else:
                extra_dirs.append(str(self.uploads.task_dir(task_id)))  # photos and documents sent with messages
        context_note = ""
        context: Path | None = None
        if self.claude_store is not None:
            try:
                context = await asyncio.to_thread(materialize_context, self.claude_store, project_id,
                                                  self.cfg.data_dir / "claude-context")
            except (OSError, ValueError) as exc:
                log.warning("claude context for project %s failed: %s", project_id, exc)
                context = None
            if context is not None:
                folder = devices_mod.CONTEXT_MARK if remote else str(context)
                extra_dirs.append(folder)
                context_note = tr("Material of this project from claude.ai (past chats, documents, notes, designs) "
                                  "is in {folder}, with a table of contents in README.md. These are read-only copies: "
                                  "look there when the task concerns them.", folder=folder)
        autoconfig = row.get("origin") == "autoconfig"
        checking = row.get("origin") == taskcheck.ORIGIN
        question = asking.is_question(row.get("origin"))
        readonly = autoconfig or checking or question
        if question:  # a question about the project or a session: only reads and answers
            if row.get("origin") == asking.PROJECT:
                note, dirs = await asyncio.to_thread(self._project_question, row, remote)
                extra_dirs.extend(dirs)
            else:
                note = asking.session_note()
            append = "\n\n".join(x for x in (note, context_note) if x)
        elif readonly:  # only looks around and answers: never the owner's prompt, tools or permissions
            append = context_note
        else:
            ask = s["question_prompt"].strip() if self.notifier.telegram_ready and s["notify_questions"] else ""
            append = "\n\n".join(x for x in (unattended, pcfg["append_prompt"].strip(), context_note, ask,
                                              s["propose_prompt"].strip()) if x)
        max_budget = float(pcfg["max_budget_usd"] or 0)
        if billing == "api":
            spent, _, _ = self.api_spent(s, time.time())
            remaining = max(0.5, float(s["api_monthly_budget"]) * float(s["api_cap_pct"]) / 100.0 - spent)
            max_budget = min(max_budget, remaining) if max_budget else remaining
        spec = claude_cli.RunSpec(
            prompt=prompt,
            session_id=None if resume_id else session_id,
            resume=resume_id,
            fork=kind == "fork",
            model=model,
            effort=row["effort"] or pcfg["effort"] or s["default_effort"],
            permission_mode="dontAsk" if readonly else (pcfg["permission_mode"] or s["default_permission_mode"]),
            permission_prompts_none=bool(s["permission_prompts_none"]),
            allowed_tools=(list(claude_cli.READ_ONLY_TOOLS) + (list(taskcheck.CHECK_TOOLS) if checking else [])
                           + (list(asking.TOOLS) if question else [])) if readonly
            else claude_cli.split_rules(pcfg["allowed_tools"]),
            disallowed_tools=list(claude_cli.WRITE_TOOLS) if readonly else claude_cli.split_rules(pcfg["disallowed_tools"]),
            append_prompt=append,
            max_turns=40 if autoconfig else 80 if checking or question else int(pcfg["max_turns"] or s["max_turns"] or 0),
            max_budget_usd=max_budget,
            add_dirs=extra_dirs,
        )
        return {"pcfg": pcfg, "kind": kind, "prompt": prompt, "session_id": session_id, "resume_id": resume_id,
                "spec": spec, "readonly": readonly, "question": question, "interactive": interactive,
                "context": context, "uploads": uploads}

    def _project_question(self, row: dict, remote: bool) -> tuple[str, list[str]]:
        """The system prompt of a question about the project, and the folders of its session transcripts
        (on the server only: a device doesn't have them)."""
        project = {"id": row["project_id"], "name": row["project_name"], "path": row["project_path"]}
        try:
            sessions = asking.project_sessions(self.db, self.sessions, project)
        except OSError as exc:
            log.warning("sessions of project %s for a question: %s", row["project_id"], exc)
            sessions = []
        dirs = [] if remote else asking.session_dirs(sessions)
        return asking.project_note(project, asking.project_tasks(self.db, row["project_id"]), sessions, dirs), dirs

    def _prior_cost(self, resume_id: str | None, kind: str) -> float:
        if not resume_id or kind == "fork":
            return 0.0
        return float(self.db.scalar(
            "SELECT session_cost FROM runs WHERE session_id = ? AND session_cost IS NOT NULL ORDER BY id DESC LIMIT 1",
            (resume_id,),
        ) or 0.0)

    def _own_changes(self, task_id: int) -> set[str]:
        previous = self.db.one(
            "SELECT changes FROM runs WHERE task_id = ? AND status != 'running' ORDER BY id DESC LIMIT 1", (task_id,)
        )
        return {c["path"] for c in json.loads(previous["changes"] or "[]")} if previous else set()

    def _mark_started(self, handle: RunHandle, row: dict, billing: str) -> None:
        self.db.run(
            "UPDATE tasks SET status = 'running', session_id = ?, next_prompt = NULL, next_kind = NULL, "
            "wait_reason = NULL, resume_after = NULL, question = NULL, attempts = attempts + 1, updated_at = ? WHERE id = ?",
            (handle.session_id, utcnow(), handle.task_id),
        )
        self.handles[handle.task_id] = handle
        started = {"resume": "Task “{title}” resumed", "followup": "Follow-up for task “{title}”",
                   "fork": "Branch-off from task “{title}”"}.get(handle.kind, "Task “{title}” started")
        note = tr(" (API credits)") if billing == "api" else ""
        if handle.device_id:
            note += tr(" on the device “{name}”", name=handle.device_name)
        if handle.forced:
            note += tr(" (beyond the thresholds, by the “Run now” button)")
        self.activity.add(tr(started, title=row['title']) + note, "info", handle.project_id, handle.task_id)
        self._publish_task(handle.task_id, handle.project_id)
        self.broker.publish("status", self.status_payload())

    async def _start(self, row: dict, billing: str, model: str, s: dict) -> None:
        if row.get("device_id"):
            await self._start_remote(row, model, s)
            return
        task_id, project_id = row["id"], row["project_id"]
        path = row["project_path"]
        if row.get("cwd") and Path(row["cwd"]).is_dir():
            path = row["cwd"]
        if not Path(path).is_dir():
            self._fail_start(row, tr("Project folder not found: {path}", path=path), tr("no folder {path}", path=path))
            return
        plan = await self._plan(row, billing, model, s, remote=False)
        pcfg, kind, prompt, session_id, resume_id, spec = (plan["pcfg"], plan["kind"], plan["prompt"],
                                                           plan["session_id"], plan["resume_id"], plan["spec"])
        readonly, interactive = plan["readonly"], plan["interactive"]

        # A question changes nothing and may run next to the project's task: that task's changes are not its own.
        snap = {} if plan["question"] else await asyncio.to_thread(gitops.snapshot, path)
        if kind == "resume" and snap.get("git") and not snap.get("clean"):
            # Leftovers of this task's own interrupted run don't block the final auto-commit.
            if set(snap.get("dirty") or {}) <= self._own_changes(task_id):
                snap["clean"] = True
                snap["inherited"] = sorted(snap.get("dirty") or {})
        prior_cost = self._prior_cost(resume_id, kind)

        run_id = self.db.insert(
            "runs", task_id=task_id, project_id=project_id, kind=kind, status="running", billing=billing,
            model=model or None, session_id=session_id, prompt=prompt, started_at=utcnow(),
            usage_start=json.dumps(self.usage.compact()), git_before=snap.get("head"),
        )
        log_path = self.cfg.logs_dir / f"run-{run_id}.ndjson"
        args, stdin_text = claude_cli.build_command(self.cfg.claude_bin, spec, self.cli_version)
        env = claude_cli.child_env(dict(os.environ), billing, self.cfg.api_key)
        env[memguard.RUN_MARK] = str(run_id)  # finds what the run leaves running (see memguard.kill_leftovers)
        if self.tool_env is not None and "BASH_ENV" not in env:
            env["BASH_ENV"] = str(self.tool_env)  # its shell commands go first if memory runs out
        if self.cgroups.active:
            self.cgroups.prune()
            args = self.cgroups.wrap(run_id, args)  # inside runs/run-<id>, under the memory limit for runs
        popen: dict[str, Any] = {
            "cwd": path, "env": env, "stdout": subprocess.PIPE, "stderr": subprocess.PIPE,
            "stdin": subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
        }
        if os.name == "nt":
            popen["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
        else:
            popen["start_new_session"] = True
        try:
            proc = subprocess.Popen(args, **popen)
        except OSError as exc:
            message = tr("Could not start Claude Code ({path}): {error}", path=self.cfg.claude_bin, error=exc)
            self.db.update("runs", run_id, status="error", finished_at=utcnow(), error=message, log_path=str(log_path))
            self.db.update("tasks", task_id, status="failed", last_error=message, updated_at=utcnow())
            self.activity.add(message, "error", project_id, task_id)
            self._publish_task(task_id, project_id)
            self.notifier.send_soon("failed", f"❌ {row['project_name']}: “{row['title']}” — {message}",
                                    task_id=task_id, link=f"/#/t/{task_id}")
            return

        self.db.update("runs", run_id, pid=proc.pid, log_path=str(log_path))
        handle = RunHandle(
            task_id=task_id, project_id=project_id, run_id=run_id, kind=kind, prompt=prompt, proc=proc,
            billing=billing, model=model, title=row["title"], project_name=row["project_name"], path=path,
            snapshot=snap, auto_commit=bool(pcfg["auto_commit"]) and not readonly, started=time.time(), session_id=session_id,
            shares_project=plan["question"],
            prior_session_cost=prior_cost, stdin_text=stdin_text, last_event=time.time(), interactive=interactive,
            forced=bool(row["forced"]),
        )
        self._mark_started(handle, row, billing)
        asyncio.create_task(self._watch(handle))

    async def _start_remote(self, row: dict, model: str, s: dict) -> None:
        """Hands the run to the device's agent; its events come back through remote_events/remote_finish."""
        task_id, project_id = row["id"], row["project_id"]
        device = self.devices.get(row["device_id"]) if self.devices is not None else None
        if device is None:
            self._fail_start(row, tr("The device chosen for the task was removed: choose where to run it"),
                             tr("the device was removed"))
            return
        plan = await self._plan(row, "subscription", model, s, remote=True)
        pcfg, kind, prompt, session_id, resume_id = (plan["pcfg"], plan["kind"], plan["prompt"], plan["session_id"],
                                                     plan["resume_id"])
        env_name, env_text = self.project_env(project_id) if self.project_env is not None else (".env", "")
        git_url = pcfg["device_git_url"].strip()
        if not git_url and Path(row["project_path"]).is_dir():
            out = await asyncio.to_thread(gitops.git, row["project_path"], "remote", "get-url", "origin", timeout=10)
            git_url = out.stdout.strip() if out.returncode == 0 else ""
            if git_url:
                git_url = await asyncio.to_thread(gitops.device_url, git_url)
        folder = devices_mod.device_folder(pcfg, row["project_name"])
        run_id = self.db.insert(
            "runs", task_id=task_id, project_id=project_id, kind=kind, status="running", billing="subscription",
            model=model or None, session_id=session_id, prompt=prompt, started_at=utcnow(),
            usage_start=json.dumps(self.usage.compact()), device_id=device["id"],
        )
        log_path = self.cfg.logs_dir / f"run-{run_id}.ndjson"
        self.db.update("runs", run_id, log_path=str(log_path))
        readonly = plan["readonly"]
        # Claude may see and control the device's screen (the owner allowed it); never in a read-only run.
        screen = bool(device.get("screen")) and not readonly
        if screen:
            note = tr(SCREEN_NOTE)
            plan["spec"].append_prompt = "\n\n".join(x for x in (plan["spec"].append_prompt, note) if x)
        job = {
            "run_id": run_id, "task_id": task_id, "kind": kind, "title": row["title"],
            "project": {"id": project_id, "name": row["project_name"], "folder": folder, "git_url": git_url,
                        "env_name": env_name, "env": env_text,
                        "env_hash": devices_mod.hash_token(env_text) if env_text else ""},
            "spec": asdict(plan["spec"]),
            "auto_commit": bool(pcfg["auto_commit"]) and not readonly,
            "push": bool(pcfg["device_push"]) and not readonly,
            "commit_body": f"Nightshift task #{task_id} · run #{run_id}\n\nCo-Authored-By: Claude <noreply@anthropic.com>",
            "own_changes": sorted(self._own_changes(task_id)) if kind == "resume" else [],
            "context": bool(plan["context"]), "uploads": bool(plan["uploads"]),
            "language": s["ui_language"], "screen": screen,
        }
        proc = RemoteProc(self.devices, device["id"], run_id)
        handle = RunHandle(
            task_id=task_id, project_id=project_id, run_id=run_id, kind=kind, prompt=prompt, proc=proc,
            billing="subscription", model=model, title=row["title"], project_name=row["project_name"], path=folder,
            snapshot={}, auto_commit=job["auto_commit"], started=time.time(), session_id=session_id,
            prior_session_cost=self._prior_cost(resume_id, kind), last_event=time.time(),
            interactive=plan["interactive"], forced=bool(row["forced"]), device_id=device["id"], device_name=device["name"],
            shares_project=plan["question"],
        )
        self._mark_started(handle, row, "subscription")
        self.devices.send_job(device["id"], job)
        asyncio.create_task(self._watch_remote(handle))

    # ------------------------------------------------------------------ runs on devices
    def _remote_handle(self, device_id: int, run_id: int) -> RunHandle | None:
        for h in self.handles.values():
            if h.run_id == run_id and h.device_id == device_id and isinstance(h.proc, RemoteProc):
                return h
        return None

    def remote_taken(self, device_id: int, jobs: list[dict]) -> None:
        for job in jobs:
            h = self._remote_handle(device_id, int(job["run_id"]))
            if h is not None:
                h.proc.taken, h.proc.taken_at = True, time.time()
                h.proc.last_contact = time.time()

    def remote_seen(self, device_id: int, running: list[int]) -> dict[str, str]:
        """The agent's poll: its running runs are alive; runs it doesn't know (any more) are stopped there."""
        now = time.time()
        stops: dict[str, str] = {}
        known = set()
        for h in list(self.handles.values()):
            if h.device_id != device_id or not isinstance(h.proc, RemoteProc):
                continue
            known.add(h.run_id)
            if h.run_id in running:
                h.proc.last_contact = now
            elif h.proc.taken and now - h.proc.taken_at > 20 and h.proc.finish is None:
                # The agent took the job but runs it no more (it was restarted): the run is lost there.
                h.proc.finish = {"lost": tr("the agent on the device was restarted")}
                h.proc.queue.put_nowait(("lost", None))
        for run_id in running:
            if run_id not in known:
                stops[str(run_id)] = "kill"
        return stops

    def remote_events(self, device_id: int, run_id: int, lines: list[str], stderr: list[str],
                      seq: int | None = None) -> dict:
        h = self._remote_handle(device_id, run_id)
        if h is None or h.proc.finish is not None:
            return {"known": False, "stop": "kill"}
        proc: RemoteProc = h.proc
        proc.last_contact = time.time()
        proc.taken = True
        if seq is not None and proc.next_seq is not None and seq < proc.next_seq:
            lines = lines[proc.next_seq - seq:]  # a retry of a batch that partly arrived already
        if seq is not None:
            proc.next_seq = max(proc.next_seq or 0, seq + len(lines))
        for line in lines:
            proc.queue.put_nowait(("line", line.encode("utf-8", "replace")))
        for line in stderr:
            proc.queue.put_nowait(("stderr", line))
        return {"known": True, "stop": proc.stop}

    def remote_finish(self, device_id: int, run_id: int, payload: dict) -> dict:
        h = self._remote_handle(device_id, run_id)
        if h is None or h.proc.finish is not None:
            return {"known": False}
        h.proc.last_contact = time.time()
        h.proc.finish = payload
        h.proc.queue.put_nowait(("exit", payload))
        return {"known": True}

    async def _sync_server_copy(self, project_id: int) -> None:
        """A device pushed its commit: the server's copy of the project (if it has one and it is clean) is
        brought up to it with a fast-forward, so the Artifacts tab and the next run on the server see it.
        A folder the server doesn't have is not cloned (big assets stay on the devices)."""
        if any(x.project_id == project_id and not x.device_id for x in self.handles.values()):
            return  # a run on the server works in that folder now
        row = self.db.one("SELECT path FROM projects WHERE id = ?", (project_id,))
        if row is None:
            return
        try:
            outcome = await asyncio.to_thread(gitops.fast_forward, row["path"])
        except Exception:  # noqa: BLE001
            log.exception("syncing the server copy of project %s failed", project_id)
            return
        log.info("project %s: the server copy after a device's push: %s", project_id, outcome)
        if outcome == "updated":
            self.broker.publish("project", {"id": project_id})

    def _watch_devices(self, now: float) -> None:
        """A run whose device has been silent for minutes is given up; it goes on when the device is back."""
        for h in list(self.handles.values()):
            if not isinstance(h.proc, RemoteProc) or h.proc.finish is not None:
                continue
            silent = now - h.proc.last_contact
            if silent > devices_mod.LOST_SECONDS:
                h.proc.finish = {"lost": tr("the device stopped answering")}
                self.devices.drop_job(h.device_id, h.run_id)
                h.proc.queue.put_nowait(("lost", None))

    # ------------------------------------------------------------------ pausing a machine
    def machine_paused(self, device_id: int | None, s: dict | None = None) -> bool:
        """A device (or the server, for None) the owner paused: nothing runs there until it is resumed."""
        if device_id:
            return self.devices is not None and self.devices.paused(device_id)
        return bool((s if s is not None else self.settings.all())["server_paused"])

    def pause_machine(self, device_id: int | None, paused: bool) -> int:
        """Pauses or resumes a machine (a device, or the server for None). While it is paused nothing starts
        there, not even “run now” or a session message; what runs there now is stopped softly and goes on in
        the same session once the machine is resumed. Returns how many runs were stopped."""
        if device_id:
            self.devices.set_paused(device_id, paused)
        else:
            self.settings.update({"server_paused": paused})
        stopped = self._stop_on_paused_machines() if paused else 0
        self.broker.publish("status", self.status_payload())
        self.broker.publish("task", {"id": 0, "project_id": 0})
        self.wake()
        return stopped

    def _stop_on_paused_machines(self, s: dict | None = None) -> int:
        s = s if s is not None else self.settings.all()
        stopped = 0
        for h in list(self.handles.values()):
            if h.stop_mode or not self.machine_paused(h.device_id, s):
                continue
            reason = (tr("the device “{name}” is paused", name=h.device_name) if h.device_id
                      else tr("the server is paused"))
            self.request_stop(h, "machine", reason)
            stopped += 1
        return stopped

    def _publish_log(self, handle: RunHandle, entries: list[dict]) -> None:
        self.broker.publish("log", {"run_id": handle.run_id, "task_id": handle.task_id, "entries": entries})

    async def _watch(self, h: RunHandle) -> None:
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue = asyncio.Queue()
        proc = h.proc

        def pump_stdout() -> None:
            try:
                for raw in iter(proc.stdout.readline, b""):
                    loop.call_soon_threadsafe(queue.put_nowait, raw)
            except (OSError, ValueError):
                pass
            finally:
                loop.call_soon_threadsafe(queue.put_nowait, None)

        def pump_stderr() -> None:
            try:
                for raw in iter(proc.stderr.readline, b""):
                    h.stderr.append(raw.decode("utf-8", "replace").rstrip()[:2000])
            except (OSError, ValueError):
                pass

        def feed_stdin() -> None:
            try:
                proc.stdin.write((h.stdin_text or "").encode("utf-8"))
                proc.stdin.close()
            except OSError:
                pass

        threads = [threading.Thread(target=pump_stdout, daemon=True), threading.Thread(target=pump_stderr, daemon=True)]
        if h.stdin_text is not None and proc.stdin:
            threads.append(threading.Thread(target=feed_stdin, daemon=True))
        for thread in threads:
            thread.start()

        exit_code: int | None = None
        try:
            log_path = self.cfg.logs_dir / f"run-{h.run_id}.ndjson"
            with open(log_path, "ab") as log_file:
                while True:
                    raw = await queue.get()
                    if raw is None:
                        break
                    self._take_line(h, raw, log_file)
            exit_code = await asyncio.to_thread(proc.wait)
            await asyncio.to_thread(threads[1].join, 3)
            h.oom_kills = self.cgroups.oom_kills(h.run_id)
            if not h.interactive and h.stop_mode != "shutdown":
                # Test databases, dev servers, build helpers a queued task left behind only hold memory.
                left = await asyncio.to_thread(memguard.kill_leftovers, h.run_id, proc.pid)
                left += self.cgroups.kill_all(h.run_id)
                if left:
                    log.info("run %s: stopped %d leftover processes", h.run_id, left)
                await asyncio.sleep(0.3)
                self.cgroups.remove(h.run_id)
            await self._finish(h, exit_code)
        except Exception as exc:  # noqa: BLE001
            log.exception("run %s failed in the watcher", h.run_id)
            if proc.poll() is None:
                self._signal(proc, "kill")
            self.db.update("runs", h.run_id, status="error", finished_at=utcnow(), error=tr("Internal error: {error}", error=exc))
            self.db.update("tasks", h.task_id, status="failed", last_error=tr("Internal Nightshift error: {error}", error=exc),
                           updated_at=utcnow())
            self.notifier.send_soon("failed", "❌ " + tr("{project}: “{title}” — internal Nightshift error: {error}",
                                                          project=h.project_name, title=h.title, error=exc),
                                    task_id=h.task_id, link=f"/#/t/{h.task_id}")
        finally:
            self.handles.pop(h.task_id, None)
            h.done.set()
            self._publish_task(h.task_id, h.project_id)
            self.broker.publish("status", self.status_payload())
            self.wake()

    def _take_line(self, h: RunHandle, raw: bytes, log_file) -> None:
        log_file.write(raw if raw.endswith(b"\n") else raw + b"\n")
        log_file.flush()
        text = raw.decode("utf-8", "replace").strip()
        if not text:
            return
        try:
            event = json.loads(text)
        except ValueError:
            self._publish_log(h, [{"k": "raw", "text": text[:2000]}])
            return
        if isinstance(event, dict):
            self._on_event(h, event)

    async def _watch_remote(self, h: RunHandle) -> None:
        proc: RemoteProc = h.proc
        exit_code: int | None = None
        try:
            log_path = self.cfg.logs_dir / f"run-{h.run_id}.ndjson"
            with open(log_path, "ab") as log_file:
                while True:
                    kind, value = await proc.queue.get()
                    if kind == "line":
                        self._take_line(h, value, log_file)
                    elif kind == "stderr":
                        h.stderr.append(str(value)[:2000])
                    elif kind == "exit":
                        exit_code = value.get("exit_code") if isinstance(value, dict) else None
                        break
                    elif kind == "lost":
                        break
            proc.returncode = exit_code if isinstance(exit_code, int) else -1
            await self._finish(h, exit_code if isinstance(exit_code, int) else None)
        except Exception as exc:  # noqa: BLE001
            log.exception("run %s failed in the device watcher", h.run_id)
            proc.returncode = -1
            if proc.finish is None:
                proc.finish = {"lost": str(exc)}
            self.db.update("runs", h.run_id, status="error", finished_at=utcnow(), error=tr("Internal error: {error}", error=exc))
            self.db.update("tasks", h.task_id, status="failed", last_error=tr("Internal Nightshift error: {error}", error=exc),
                           updated_at=utcnow())
        finally:
            if proc.returncode is not None or not self._stopping:
                self.handles.pop(h.task_id, None)
            h.done.set()
            self._publish_task(h.task_id, h.project_id)
            self.broker.publish("status", self.status_payload())
            self.wake()

    def _on_event(self, h: RunHandle, event: dict) -> None:
        now = time.time()
        h.last_event = now
        kind = event.get("type")
        if kind == "system" and event.get("subtype") == "init":
            h.saw_init = True
            h.reported_model = event.get("model") or h.reported_model
            reported = event.get("session_id")
            if isinstance(reported, str) and reported and reported != h.session_id:
                # --fork-session (or a CLI that picked its own id): follow the new session.
                h.session_id = reported
                self.db.update("runs", h.run_id, session_id=reported)
                self.db.run("UPDATE tasks SET session_id = ? WHERE id = ?", (reported, h.task_id))
        elif kind == "rate_limit_event" and h.billing == "subscription":
            info = event.get("rate_limit_info") or {}
            h.last_limits = now
            self.usage.apply(info, "run", now)
            self.broker.publish("usage", self.usage_payload())
            if info.get("status") == "rejected" and not info.get("isUsingOverage"):
                h.rejected_until = norm_ts(info.get("resetsAt")) or h.rejected_until
            if not h.stop_mode:
                decision = check_running(self.settings.all(), self.usage, info, h.reported_model or h.model, now,
                                         h.forced)
                if not decision.ok:
                    self.request_stop(h, "pause", decision.reason, decision.until)
        elif kind == "result":
            h.result = event
            h.result_at = time.time()
        entries = claude_cli.summarize(event)
        if entries:
            self._publish_log(h, entries)

    # ------------------------------------------------------------------ stopping
    def _signal(self, proc: subprocess.Popen | RemoteProc, how: str) -> None:
        if proc.poll() is not None:
            return
        if isinstance(proc, RemoteProc):
            proc.signal(how)
            return
        try:
            if how == "interrupt":
                if os.name == "nt":
                    proc.send_signal(signal.CTRL_BREAK_EVENT)  # type: ignore[attr-defined]
                else:
                    proc.send_signal(signal.SIGINT)
            elif how == "terminate":
                proc.terminate()
            elif os.name == "nt":
                proc.kill()
            else:
                os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            pass

    def request_stop(self, h: RunHandle, mode: str, reason: str, until: float | None = None) -> None:
        if h.stop_mode:
            return
        h.stop_mode, h.stop_reason, h.pause_until = mode, reason, until
        h.stop_at = time.time()
        self.activity.add(tr("Stopping “{title}”: {reason}", title=h.title, reason=reason), "warn", h.project_id, h.task_id)
        if h.device_id is None and (mode == "memory" or _starts_with(reason, MEMORY_REASON)):
            # free the memory now: a stalled CLI may take minutes to react to SIGINT while its tests hold it
            killed = memguard.kill_run_tools(h.run_id, h.proc.pid)
            for pid in self.cgroups.processes(h.run_id):
                if pid != h.proc.pid:
                    try:
                        os.kill(pid, signal.SIGKILL)
                        killed += 1
                    except OSError:
                        pass
            if killed:
                log.info("run %s: killed %d tool processes to free memory", h.run_id, killed)
        self._signal(h.proc, "interrupt")
        asyncio.get_running_loop().create_task(self._escalate(h))
        self.broker.publish("status", self.status_payload())

    async def _escalate(self, h: RunHandle) -> None:
        await asyncio.sleep(self.GRACE_SIGINT)
        if h.proc.poll() is None:
            self._signal(h.proc, "terminate")
            await asyncio.sleep(self.GRACE_SIGTERM)
            if h.proc.poll() is None:
                self._signal(h.proc, "kill")

    def _reset_guess(self, now: float) -> float:
        candidates = [w.resets_at for w in self.usage.windows.values()
                      if w.resets_at and w.resets_at > now and (w.pct or 0) >= 99]
        return min(candidates) if candidates else now + 1800

    # ------------------------------------------------------------------ finishing
    async def _finish(self, h: RunHandle, exit_code: int | None) -> None:
        s = self.settings.all()
        now = time.time()
        res = h.result or {}
        is_error = bool(res.get("is_error")) if res else True
        result_text = str(res.get("result") or "")
        api_error = " ".join(str(res.get(k)) for k in ("api_error", "api_error_code") if res.get(k))
        stderr_text = "\n".join(h.stderr)[-3000:]
        session_cost = res.get("total_cost_usd") if isinstance(res.get("total_cost_usd"), (int, float)) else None
        run_cost = max(0.0, float(session_cost) - h.prior_session_cost) if session_cost is not None else None
        # A turn cut by our SIGINT reports terminal_reason "aborted_*"; a turn that had already
        # finished before a stop request still counts as a success.
        aborted = str(res.get("terminal_reason") or "").startswith("aborted")
        # The CLI may answer our SIGINT with a "success" result of the cut turn: only a turn that had
        # ended before we asked it to stop is a real success.
        cut_by_us = h.stop_mode is not None and (h.result_at is None or h.stop_at is None or h.result_at >= h.stop_at)
        success = bool(res) and not is_error and not aborted and not cut_by_us

        changes: list[dict] = []
        git_after: str | None = None
        remote: dict | None = (h.proc.finish or {}) if isinstance(h.proc, RemoteProc) else None
        device_lost = bool(remote and remote.get("lost"))
        if device_lost:
            success = False
        if remote is not None:
            # The agent detected the changes and made the auto-commit (and the push) on the device.
            changes = [c for c in remote.get("changes") or [] if isinstance(c, dict)][:2000]
            git_after = remote.get("git_after") if isinstance(remote.get("git_after"), str) else None
            for key, text in (("commit_error", "Auto-commit failed: {error}"), ("push_error", "Push after the task failed: {error}"),
                              ("prepare_error", "The device could not prepare the project: {error}")):
                if remote.get(key):
                    self.activity.add(tr(text, error=str(remote[key])[:500]), "warn", h.project_id, h.task_id)
            if isinstance(remote.get("stderr"), list):
                h.stderr.extend(str(x)[:2000] for x in remote["stderr"][-80:])
                stderr_text = "\n".join(h.stderr)[-3000:]
            if remote.get("git_before"):
                self.db.update("runs", h.run_id, git_before=str(remote["git_before"])[:64])
            if remote.get("pushed") and git_after:
                asyncio.create_task(self._sync_server_copy(h.project_id))
        else:
            try:
                changes, git_after = await asyncio.to_thread(gitops.changes_since, h.path, h.snapshot)
            except Exception:  # noqa: BLE001
                log.exception("change detection failed for run %s", h.run_id)
        if (remote is None and success and h.auto_commit and h.snapshot.get("git") and h.snapshot.get("clean")
                and (changes or h.snapshot.get("inherited"))):
            body = f"Nightshift task #{h.task_id} · run #{h.run_id}\n\nCo-Authored-By: Claude <noreply@anthropic.com>"
            new_head, error = await asyncio.to_thread(gitops.commit_all, h.path, h.title, body)
            if new_head and not error:
                git_after = new_head
                changes = await asyncio.to_thread(gitops.diff_commits, Path(h.path), h.snapshot.get("head"), new_head)
            elif error:
                self.activity.add(tr("Auto-commit failed: {error}", error=error), "warn", h.project_id, h.task_id)

        task = self.db.one("SELECT * FROM tasks WHERE id = ?", (h.task_id,))
        continue_prompt = s["continue_prompt"]
        can_resume = h.saw_init
        fields: dict[str, Any] = {"updated_at": utcnow()}
        error_text: str | None = None
        notify: tuple[str, str] | None = None
        question: dict | None = None

        def requeue_fields() -> dict[str, Any]:
            if can_resume:
                return {"next_prompt": continue_prompt, "next_kind": "resume"}
            if h.kind != "start":  # keep the user's follow-up text for the next attempt
                return {"next_prompt": h.prompt, "next_kind": h.kind}
            return {"session_id": None, "next_prompt": None, "next_kind": None}

        auth_failed = (not success and h.stop_mode is None and not device_lost
                       and claude_cli.looks_like_auth_error(result_text, api_error, stderr_text))
        limit_hit = (not success and h.stop_mode is None and not auth_failed and not device_lost and (
            h.rejected_until is not None or res.get("api_error_status") == 429
            or (is_error and claude_cli.looks_like_limit(result_text, api_error))))

        proposal_error = None
        service = task is not None and task.get("origin") in ("autoconfig", taskcheck.ORIGIN, *asking.ORIGINS)
        check_summary = ""
        if success and task is not None and task.get("origin") == taskcheck.ORIGIN:
            proposal_error, check_summary = self._apply_check(task, result_text)
        if success and task is not None and task.get("origin") == "autoconfig" and self.autoconfig_hook is not None:
            try:
                proposal_error = self.autoconfig_hook(task, result_text)
            except Exception as exc:  # noqa: BLE001 - a bad answer must not break the queue
                log.exception("autoconfig hook failed")
                proposal_error = tr("Could not read the answer: {error}", error=exc)
        if success and proposal_error:
            run_status = "error"
            error_text = proposal_error
            fields.update(status="failed", last_error=proposal_error, wait_reason=None)
        elif success:
            run_status = "success"
            fields.update(status="done", done_at=utcnow(), last_error=None, wait_reason=None)
            extra = f" · ${run_cost:.2f}" if run_cost else ""
            if check_summary:
                extra += f" · {check_summary}"
            if task is not None and not service and s["propose_prompt"].strip():
                proposed = self._add_proposals(task, result_text)
                if proposed:
                    extra += tr(" · tasks proposed: {n}", n=len(proposed))
            if task is not None and not service:
                question = questions.parse(result_text)
            if question:
                question["run_id"] = h.run_id
                fields["question"] = json.dumps(question, ensure_ascii=False)
                if not h.interactive:
                    # Not finished: tasks that depend on this one keep waiting. Queued again without an answer,
                    # it goes on in the same session and decides by itself.
                    fields.update(status="todo", done_at=None, wait_reason=tr(questions.WAIT_REASON),
                                  next_prompt=tr(questions.NO_ANSWER_PROMPT), next_kind="followup")
                notify = ("question", "❓ " + tr("{project}: “{title}” — your answer is needed", project=h.project_name, title=h.title) + extra)
            else:
                notify = ("done", "✅ " + tr("{project}: “{title}” is done", project=h.project_name, title=h.title) + extra)
        elif device_lost and h.stop_mode != "user":
            run_status = "interrupted"
            error_text = tr("The device “{name}” went offline: {reason}", name=h.device_name, reason=remote.get("lost"))
            fields.update(status="queued", wait_reason=tr("The device “{name}” went offline: the task goes on when it is back",
                                                          name=h.device_name), **requeue_fields())
            notify = ("paused", "📴 " + tr("{project}: “{title}” — the device “{name}” went offline; the task goes on when it is back",
                                          project=h.project_name, title=h.title, name=h.device_name))
        elif remote is not None and remote.get("prepare_error") and not res:
            run_status = "error"
            error_text = tr("The device “{name}” could not prepare the project: {error}", name=h.device_name,
                            error=str(remote["prepare_error"])[:1500])
            fields.update(status="failed", last_error=error_text, wait_reason=None, **requeue_fields())
            notify = ("failed", "❌ " + tr("{project}: “{title}” — error: {error}", project=h.project_name, title=h.title,
                                          error=error_text[:300]))
        elif auth_failed and h.device_id:
            run_status = "error"
            error_text = tr("Claude on the device “{name}” can't sign in to the account: run claude auth login there",
                            name=h.device_name) + "\n" + (result_text or api_error or stderr_text)[:1500]
            fields.update(status="failed", last_error=error_text, wait_reason=None, **requeue_fields())
            notify = ("failed", "🔑 " + tr("{project}: “{title}” — {error}", project=h.project_name, title=h.title,
                                          error=error_text.splitlines()[0]))
        elif auth_failed:
            run_status = "error"
            error_text = (result_text or api_error or stderr_text)[:2000]
            fields.update(status="queued", last_error=error_text,
                          wait_reason=tr("Waiting for a sign-in to Claude on the server"), **requeue_fields())
            self.note_auth_problem(error_text)
        elif h.stop_mode == "memory":
            run_status = "stopped"
            error_text = tr("Stopped: {reason}", reason=h.stop_reason)
            fields.update(status="todo", last_error=error_text, wait_reason=tr("Stopped: memory ran short"),
                          **requeue_fields())
            notify = ("failed", "🧠 " + tr("{project}: “{title}” is stopped — {reason}", project=h.project_name, title=h.title, reason=h.stop_reason))
        elif h.stop_mode == "pause" or limit_hit:
            until = h.pause_until or h.rejected_until or self._reset_guess(now)
            reason = h.stop_reason or tr("The subscription limit is used up")
            run_status = "paused"
            fields.update(status="paused", resume_after=iso_from_ts(until), wait_reason=reason, **requeue_fields())
            notify = ("paused", "⏸ " + tr("{project}: “{title}” is paused — {reason}. Going on at ~{time}", project=h.project_name,
                                             title=h.title, reason=reason, time=_fmt_until(until)))
        elif h.stop_mode == "machine":
            # Back in the queue at once: blocked_reason keeps it waiting until the machine is resumed.
            run_status = "paused"
            reason = (tr("Paused: the device “{name}” is paused; the task goes on in the same session when it is resumed",
                         name=h.device_name) if h.device_id
                      else tr("Paused: the server is paused; the task goes on in the same session when it is resumed"))
            fields.update(status="queued", wait_reason=reason, **requeue_fields())
            notify = ("paused", "⏸ " + tr("{project}: “{title}” is paused — {reason}", project=h.project_name,
                                             title=h.title, reason=h.stop_reason))
        elif h.stop_mode == "user":
            run_status = "stopped"
            fields.update(status="todo", wait_reason=tr(STOPPED_BY_HAND), **requeue_fields())
        elif h.stop_mode == "shutdown":
            run_status = "interrupted"
            fields.update(status="paused", resume_after=iso_from_ts(now + self.RESTART_PAUSE),
                          wait_reason=tr(RESTART_REASON), **requeue_fields())
        else:
            run_status = "error"
            error_text = (result_text or api_error or stderr_text or tr("The process exited with code {code}", code=exit_code))[:5000]
            attempts = int(task["attempts"]) if task else 1
            if task and attempts <= int(s["auto_retry"]):
                fields.update(status="queued", last_error=error_text,
                              wait_reason=tr("Retry after an error ({n}/{max})", n=attempts, max=s['auto_retry']), **requeue_fields())
            else:
                fields.update(status="failed", last_error=error_text, wait_reason=None, **requeue_fields())
                notify = ("failed", "❌ " + tr("{project}: “{title}” — error: {error}", project=h.project_name, title=h.title, error=error_text[:300]))

        self.db.update(
            "runs", h.run_id, status=run_status, finished_at=utcnow(), exit_code=exit_code,
            cost_usd=run_cost, session_cost=session_cost, num_turns=res.get("num_turns"),
            duration_ms=res.get("duration_ms"), result_text=result_text or None, error=error_text,
            stop_reason=h.stop_reason, usage_end=json.dumps(self.usage.compact()), git_after=git_after,
            changes=json.dumps(changes, ensure_ascii=False),
        )
        if fields["status"] not in ("queued", "paused"):
            fields["forced"] = 0  # one press covers this piece of work, with its pauses and retries, not the next one
        if task is not None:
            self.db.update("tasks", h.task_id, **fields)
            if run_cost:
                self.db.run("UPDATE tasks SET cost_usd = cost_usd + ? WHERE id = ?", (run_cost, h.task_id))
        level = {"success": "success", "error": "error", "paused": "warn"}.get(run_status, "info")
        ended = {"success": "Task “{title}” is waiting for your answer" if question else "Task “{title}” is done",
                 "error": "Task “{title}” ended with an error", "paused": "Task “{title}” is paused",
                 "stopped": "Task “{title}” is stopped",
                 "interrupted": "Task “{title}” is paused until Nightshift restarts" if h.stop_mode == "shutdown"
                 else "Task “{title}” was interrupted"}[run_status]
        self.activity.add(tr(ended, title=h.title), level, h.project_id, h.task_id)
        if h.oom_kills and h.device_id is None:
            limit = tr(" (the tasks' memory limit is {n} MB)", n=self.cgroups.limit // cgroups.MB) if self.cgroups.limit else ""
            self.activity.add(tr("“{title}”: the kernel stopped processes because memory ran short: {n}{limit}. "
                                 "The server and Nightshift went on working.", title=h.title, n=h.oom_kills, limit=limit),
                              "warn", h.project_id, h.task_id)
            if notify:
                notify = (notify[0], notify[1] + tr(" · ⚠ processes killed for memory: {n}", n=h.oom_kills))
        if notify:
            detail = result_text if run_status == "success" else (error_text or "")[300:] if notify[0] == "failed" \
                and h.stop_mode is None else ""
            await self.notifier.send(notify[0], notify[1], task_id=h.task_id, detail=detail, question=question,
                                     link=f"/#/t/{h.task_id}")

    def _add_proposals(self, task: dict, answer: str) -> list[int]:
        """New tasks Claude listed at the end of its answer → the project, as 'proposed' until the owner decides."""
        items = proposals.parse(answer)
        if not items:
            return []
        existing = [r["title"] for r in self.db.all(
            "SELECT title FROM tasks WHERE project_id = ? AND origin = 'task' "
            "AND status IN ('proposed', 'todo', 'queued', 'running', 'paused', 'failed')", (task["project_id"],))]
        now = utcnow()
        ids: list[int] = []
        for item in items:
            if proposals.is_duplicate(item["title"], existing):
                continue
            existing.append(item["title"])
            ids.append(self.db.insert(
                "tasks", project_id=task["project_id"], title=item["title"], prompt=item["prompt"], kind=item["kind"],
                status="proposed", priority=item["priority"], position=self._next_position(), origin="task",
                proposed_by=task["id"], created_at=now, updated_at=now,
            ))
        for task_id in ids:
            self._publish_task(task_id, task["project_id"])
        if ids:
            self.activity.add(tr("Claude proposed tasks: {n}, waiting for approval", n=len(ids)), "info", task["project_id"], task["id"])
        return ids

    def _apply_check(self, task: dict, answer: str) -> tuple[str | None, str]:
        """A finished “check what is done” run: tasks Claude found done are ticked off, every verdict is kept
        on its task. Returns (error, short summary)."""
        verdicts = taskcheck.parse(answer)
        if not verdicts:
            return tr("Claude did not return a nightshift-done block with the results of the check"), ""
        now = utcnow()
        counts = dict.fromkeys(taskcheck.VERDICTS, 0)
        marks = ",".join("?" * len(taskcheck.OPEN_STATUSES))
        for v in verdicts:
            row = self.db.one(f"SELECT id FROM tasks WHERE id = ? AND project_id = ? AND origin = 'task' "
                              f"AND status IN ({marks})", (v["id"], task["project_id"], *taskcheck.OPEN_STATUSES))
            if row is None or v["id"] in self.handles:
                continue  # not from this project, already done or running: leave it alone
            note = json.dumps({"verdict": v["verdict"], "evidence": v["evidence"], "at": now, "check_id": task["id"]},
                              ensure_ascii=False)
            fields: dict[str, Any] = {"check_note": note, "updated_at": now}
            if v["verdict"] == "done":
                fields.update(status="done", done_at=now, wait_reason=None, resume_after=None, forced=0, question=None)
            self.db.update("tasks", v["id"], **fields)
            counts[v["verdict"]] += 1
            self._publish_task(v["id"], task["project_id"])
        parts = [f"{tr(label)}: {counts[key]}" for key, label in taskcheck.VERDICT_LABELS.items() if counts[key]]
        summary = ", ".join(parts) or tr("no matching tasks in the answer")
        self.activity.add(tr("Task check: {summary}", summary=summary), "success" if counts["done"] else "info",
                          task["project_id"], task["id"])
        return None, summary

    # ------------------------------------------------------------------ actions used by the API
    class ActionError(Exception):
        pass

    def _task(self, task_id: int) -> dict:
        task = self.db.one("SELECT * FROM tasks WHERE id = ?", (task_id,))
        if task is None:
            raise Scheduler.ActionError(tr("Task not found"))
        return task

    def _next_position(self) -> float:
        return float(self.db.scalar("SELECT COALESCE(MAX(position), 0) + 1 FROM tasks") or 1)

    def queue_task(self, task_id: int, mode: str = "auto") -> None:
        task = self._task(task_id)
        if task["status"] == "running":
            raise Scheduler.ActionError(tr("The task is already running"))
        if task["kind"] != "claude":
            raise Scheduler.ActionError(tr("This is a manual task: it can't be sent to Claude"))
        fields: dict[str, Any] = {
            "status": "queued", "queued_at": utcnow(), "updated_at": utcnow(), "wait_reason": None,
            "resume_after": None, "attempts": 0, "forced": 0, "question": None, "check_note": None,
        }
        if task["status"] not in ("queued", "paused"):
            fields["position"] = self._next_position()
        if mode == "fresh" or (mode == "auto" and task["status"] == "done"):
            fields.update(session_id=None, next_prompt=None, next_kind=None, done_at=None)
        elif mode == "resume":
            if not task["session_id"]:
                raise Scheduler.ActionError(tr("The task has no session to continue yet"))
            if not task["next_prompt"]:
                fields.update(next_prompt=self.settings.get("continue_prompt"), next_kind="resume")
        self.db.update("tasks", task_id, **fields)
        self._publish_task(task_id, task["project_id"])
        self.wake()

    def force_task(self, task_id: int) -> None:
        """“Run now”: the thresholds, the pacing, the allowed hours and the queue's pause don't apply to this task
        until it ends. Anthropic's own limits, paid overage, the API budget, memory and free slots still do."""
        task = self._task(task_id)
        if task["status"] == "proposed":
            raise Scheduler.ActionError(tr("Accept the task first"))
        handle = self.handles.get(task_id)
        if handle is not None:
            if handle.stop_mode:
                raise Scheduler.ActionError(tr("The task is just stopping: press again in a minute"))
            handle.forced = True
            self.db.update("tasks", task_id, forced=1, updated_at=utcnow())
            self.activity.add(tr("Task “{title}” won't stop at the weekly threshold", title=task['title']), "info",
                              task["project_id"], task_id)
            self._publish_task(task_id, task["project_id"])
            self.broker.publish("status", self.status_payload())
            return
        self.queue_task(task_id)
        self.db.update("tasks", task_id, forced=1)

    def unqueue_task(self, task_id: int) -> None:
        task = self._task(task_id)
        if task["status"] not in ("queued", "paused"):
            raise Scheduler.ActionError(tr("The task is not in the queue"))
        self.db.update("tasks", task_id, status="todo", resume_after=None, wait_reason=None, forced=0,
                       updated_at=utcnow())
        self._publish_task(task_id, task["project_id"])

    def stop_task(self, task_id: int) -> None:
        handle = self.handles.get(task_id)
        if handle is None:
            raise Scheduler.ActionError(tr("The task is not running now"))
        self.request_stop(handle, "user", tr(STOPPED_BY_HAND))

    def set_done(self, task_id: int, done: bool) -> None:
        task = self._task(task_id)
        if task["status"] == "running":
            raise Scheduler.ActionError(tr("Stop the task first"))
        if done:
            self.db.update("tasks", task_id, status="done", done_at=utcnow(), wait_reason=None,
                           resume_after=None, forced=0, question=None, updated_at=utcnow())
        else:
            self.db.update("tasks", task_id, status="todo", done_at=None, updated_at=utcnow())
        self._publish_task(task_id, task["project_id"])

    def _not_starting(self, task_id: int) -> None:
        """The text of a task being started is already on its way to the CLI; a change would be lost."""
        if self.starting == task_id:
            raise Scheduler.ActionError(tr("The task is just starting: try again in a few seconds"))

    def check_extend(self, task_id: int) -> dict:
        task = self._task(task_id)
        self._not_starting(task_id)
        if task["status"] == "running":
            raise Scheduler.ActionError(tr("The task is already running"))
        return task

    def extend_prompt(self, task_id: int, text: str) -> None:
        """Add to the request of a task that has not run yet."""
        task = self.check_extend(task_id)
        self.db.update("tasks", task_id, prompt=f"{task['prompt'] or task['title']}\n\n{text.strip()}",
                       updated_at=utcnow())
        self._publish_task(task_id, task["project_id"])

    def check_followup(self, task_id: int) -> dict:
        """Refuses when the task can't take a message now; called before its files are moved to the task."""
        task = self._task(task_id)
        self._not_starting(task_id)
        if task["status"] == "running":
            raise Scheduler.ActionError(tr("Wait for the current run to end"))
        if task["kind"] != "claude":
            raise Scheduler.ActionError(tr("This is a manual task"))
        if not task["session_id"]:
            raise Scheduler.ActionError(tr("The task has had no runs yet: edit the task text"))
        return task

    def followup(self, task_id: int, prompt: str, kind: str = "followup") -> None:
        task = self.check_followup(task_id)
        if not prompt.strip():
            raise Scheduler.ActionError(tr("Empty text"))
        fields: dict[str, Any] = {
            "status": "queued", "next_prompt": prompt.strip(), "next_kind": kind, "queued_at": utcnow(),
            "updated_at": utcnow(), "wait_reason": None, "resume_after": None, "attempts": 0, "done_at": None,
            "forced": 0, "question": None,
        }
        if task["status"] not in ("queued", "paused"):
            fields["position"] = self._next_position()
        self.db.update("tasks", task_id, **fields)
        self._publish_task(task_id, task["project_id"])
        self.wake()

    def move_task(self, task_id: int, direction: str) -> None:
        task = self._task(task_id)
        rows = [r for r in self.queue_rows() if r["status"] in ("queued", "paused")]
        ids = [r["id"] for r in rows]
        if task_id not in ids:
            raise Scheduler.ActionError(tr("The task is not in the queue"))
        index = ids.index(task_id)
        if direction == "top":
            ids.insert(0, ids.pop(index))
            top_priority = max(r["priority"] for r in rows)
            if task["priority"] < top_priority:
                self.db.update("tasks", task_id, priority=top_priority)
        else:
            target = index - 1 if direction == "up" else index + 1
            if not 0 <= target < len(ids):
                return
            neighbour = rows[target]
            if neighbour["priority"] != task["priority"]:
                self.db.update("tasks", task_id, priority=neighbour["priority"])
            ids[index], ids[target] = ids[target], ids[index]
        with self.db.tx():
            for position, row_id in enumerate(ids, start=1):
                self.db.run("UPDATE tasks SET position = ? WHERE id = ?", (float(position), row_id))
        self._publish_task(task_id, task["project_id"])
        self.wake()
