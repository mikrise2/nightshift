"""SQLite storage and the settings store.

The service is a single process, so one connection guarded by a re-entrant lock is enough.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .i18n import translate, tr
from .proposals import DEFAULT_PROPOSE_PROMPT
from .questions import DEFAULT_QUESTION_PROMPT

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS projects (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    path        TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL DEFAULT '',
    config      TEXT NOT NULL DEFAULT '{}',
    archived    INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id   INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    title        TEXT NOT NULL,
    prompt       TEXT NOT NULL DEFAULT '',
    kind         TEXT NOT NULL DEFAULT 'claude',      -- claude | manual
    status       TEXT NOT NULL DEFAULT 'todo',        -- proposed | todo | queued | running | paused | done | failed
    priority     INTEGER NOT NULL DEFAULT 0,          -- -1 low, 0 normal, 1 high
    position     REAL NOT NULL DEFAULT 0,
    model        TEXT NOT NULL DEFAULT '',
    effort       TEXT NOT NULL DEFAULT '',
    run_after    TEXT,
    depends_on   INTEGER REFERENCES tasks(id) ON DELETE SET NULL,
    session_id   TEXT,
    next_prompt  TEXT,
    next_kind    TEXT,                                -- resume | followup
    wait_reason  TEXT,
    resume_after TEXT,
    last_error   TEXT,
    attempts     INTEGER NOT NULL DEFAULT 0,
    cost_usd     REAL NOT NULL DEFAULT 0,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    queued_at    TEXT,
    done_at      TEXT
);
CREATE INDEX IF NOT EXISTS idx_tasks_project ON tasks(project_id, status);
CREATE INDEX IF NOT EXISTS idx_tasks_queue ON tasks(status, priority, position);

CREATE TABLE IF NOT EXISTS runs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id      INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    project_id   INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    kind         TEXT NOT NULL,                       -- start | resume | followup
    status       TEXT NOT NULL,                       -- running | success | error | paused | stopped | interrupted
    billing      TEXT NOT NULL DEFAULT 'subscription',
    model        TEXT,
    session_id   TEXT,
    prompt       TEXT,
    pid          INTEGER,
    started_at   TEXT NOT NULL,
    finished_at  TEXT,
    exit_code    INTEGER,
    cost_usd     REAL,
    session_cost REAL,
    num_turns    INTEGER,
    duration_ms  INTEGER,
    result_text  TEXT,
    error        TEXT,
    stop_reason  TEXT,
    usage_start  TEXT,
    usage_end    TEXT,
    git_before   TEXT,
    git_after    TEXT,
    changes      TEXT,
    log_path     TEXT
);
CREATE INDEX IF NOT EXISTS idx_runs_task ON runs(task_id, id);
CREATE INDEX IF NOT EXISTS idx_runs_project ON runs(project_id, id);

CREATE TABLE IF NOT EXISTS usage_windows (
    name        TEXT PRIMARY KEY,
    utilization REAL,
    resets_at   REAL,
    status      TEXT,
    updated_at  REAL NOT NULL,
    source      TEXT
);

CREATE TABLE IF NOT EXISTS usage_samples (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    ts        REAL NOT NULL,
    five_hour REAL,
    seven_day REAL
);

CREATE TABLE IF NOT EXISTS activity (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    ts         TEXT NOT NULL,
    level      TEXT NOT NULL,
    project_id INTEGER,
    task_id    INTEGER,
    message    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS health (
    project_id INTEGER PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
    ok         INTEGER,
    checked_at TEXT,
    detail     TEXT
);

-- Sessions in Claude's cloud (claude.ai/code) started or tracked by Nightshift.
CREATE TABLE IF NOT EXISTS cloud_sessions (
    id         TEXT PRIMARY KEY,                     -- session_... / cse_...
    project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL,
    title      TEXT NOT NULL DEFAULT '',
    url        TEXT,
    source     TEXT NOT NULL DEFAULT 'nightshift',   -- nightshift | added
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- Messages for the cloud: a new session (kind=create) or a follow-up (kind=message).
-- They wait here until the usage limits allow sending them.
CREATE TABLE IF NOT EXISTS cloud_messages (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    kind             TEXT NOT NULL,                  -- create | message
    cloud_session_id TEXT,
    project_id       INTEGER REFERENCES projects(id) ON DELETE CASCADE,
    title            TEXT NOT NULL DEFAULT '',
    text             TEXT NOT NULL,
    status           TEXT NOT NULL DEFAULT 'pending', -- pending | sending | sent | error
    error            TEXT,
    created_at       TEXT NOT NULL,
    sent_at          TEXT
);
CREATE INDEX IF NOT EXISTS idx_cloud_messages ON cloud_messages(status, id);

-- Material brought over from claude.ai (data export or Claude's own artifact tools).
CREATE TABLE IF NOT EXISTS claude_items (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    kind           TEXT NOT NULL,                -- chat | doc | notes | design | artifact | knowledge | instructions
    source_id      TEXT NOT NULL UNIQUE,         -- where it came from; re-import replaces the item
    title          TEXT NOT NULL,
    project_id     INTEGER REFERENCES projects(id) ON DELETE SET NULL,
    url            TEXT,                         -- the original on claude.ai
    claude_project TEXT,                         -- name of the claude.ai project it belonged to
    created_at     TEXT,
    updated_at     TEXT,
    imported_at    TEXT NOT NULL,
    meta           TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_claude_items_project ON claude_items(project_id, kind);

-- What the bot's messages are about: a reply to one goes to that task or session.
CREATE TABLE IF NOT EXISTS telegram_messages (
    message_id INTEGER PRIMARY KEY,
    ref        TEXT NOT NULL,                    -- t:<task> | s:<session> | n:<s|t>:<project>
    card       INTEGER NOT NULL DEFAULT 0        -- a task card: its buttons refresh it in place
);

-- Computers that run tasks with the Nightshift agent (a laptop, a desktop): they connect with a token.
CREATE TABLE IF NOT EXISTS devices (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL,
    token_hash    TEXT NOT NULL UNIQUE,              -- sha256 of the token; the token itself is shown once
    platform      TEXT NOT NULL DEFAULT '',
    root          TEXT NOT NULL DEFAULT '',          -- the folder on the device where projects live
    agent_version TEXT NOT NULL DEFAULT '',
    claude_version TEXT NOT NULL DEFAULT '',
    info          TEXT NOT NULL DEFAULT '{}',
    created_at    TEXT NOT NULL,
    last_seen     TEXT
);

-- Notifications wait here until Telegram accepts them.
CREATE TABLE IF NOT EXISTS telegram_outbox (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    ref        TEXT,
    text       TEXT NOT NULL,
    markup     TEXT,
    created_at TEXT NOT NULL
);
"""

# Columns added after the first release: (table, column, definition).
MIGRATIONS = (
    ("tasks", "interactive", "INTEGER NOT NULL DEFAULT 0"),   # a session the user is talking to right now
    ("tasks", "cwd", "TEXT"),                                  # run directory when it is not the project root
    ("tasks", "origin", "TEXT NOT NULL DEFAULT 'task'"),       # task | session
    ("tasks", "source_ref", "TEXT"),                            # imported from Claude (checklist item id)
    ("tasks", "proposed_by", "INTEGER REFERENCES tasks(id) ON DELETE SET NULL"),  # run that suggested this task
    ("tasks", "forced", "INTEGER NOT NULL DEFAULT 0"),        # the owner pressed “run now”: our own thresholds don't apply
    ("cloud_messages", "forced", "INTEGER NOT NULL DEFAULT 0"),
    ("tasks", "question", "TEXT"),                             # JSON: what Claude asked the owner, until it is answered
    ("tasks", "check_note", "TEXT"),                           # JSON: what “check what is done” found about this task
    ("tasks", "device_id", "INTEGER REFERENCES devices(id) ON DELETE SET NULL"),  # NULL: runs on the server
    ("runs", "device_id", "INTEGER REFERENCES devices(id) ON DELETE SET NULL"),
    ("devices", "screen", "INTEGER NOT NULL DEFAULT 0"),      # its screen may be seen and controlled (web, Claude)
    ("devices", "paused", "INTEGER NOT NULL DEFAULT 0"),      # nothing runs there until it is resumed
)


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def iso_from_ts(ts: float | None) -> str | None:
    if ts is None:
        return None
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")


def ts_from_iso(value: str | None) -> float | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


class Database:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._conn.executescript(SCHEMA)
            self._migrate()

    def _migrate(self) -> None:
        for table, column, definition in MIGRATIONS:
            existing = {row[1] for row in self._conn.execute(f"PRAGMA table_info({table})").fetchall()}
            if column not in existing:
                self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
        self._notify_errors_only()

    def _notify_errors_only(self) -> None:
        """1.10.0: notifications became errors and questions only; once, drop the other events saved before."""
        if self._conn.execute("SELECT 1 FROM settings WHERE key = '_notify_errors_only'").fetchone():
            return
        row = self._conn.execute("SELECT value FROM settings WHERE key = 'notify_events'").fetchone()
        if row:
            try:
                events = json.loads(row[0])
            except ValueError:
                events = []
            kept = [e for e in events if e == "failed"] if isinstance(events, list) else []
            self._conn.execute("UPDATE settings SET value = ? WHERE key = 'notify_events'", (json.dumps(kept),))
        self._conn.execute("INSERT INTO settings(key, value) VALUES('_notify_errors_only', '1')")

    def all(self, sql: str, params: tuple | dict = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, params).fetchall()]

    def one(self, sql: str, params: tuple | dict = ()) -> dict | None:
        with self._lock:
            row = self._conn.execute(sql, params).fetchone()
            return dict(row) if row else None

    def scalar(self, sql: str, params: tuple | dict = ()) -> Any:
        with self._lock:
            row = self._conn.execute(sql, params).fetchone()
            return row[0] if row else None

    def run(self, sql: str, params: tuple | dict = ()) -> int:
        with self._lock:
            return self._conn.execute(sql, params).lastrowid or 0

    def insert(self, table: str, **fields: Any) -> int:
        cols = ", ".join(fields)
        marks = ", ".join("?" for _ in fields)
        return self.run(f"INSERT INTO {table} ({cols}) VALUES ({marks})", tuple(fields.values()))

    def update(self, table: str, row_id: int, **fields: Any) -> None:
        if not fields:
            return
        assignments = ", ".join(f"{k} = ?" for k in fields)
        self.run(f"UPDATE {table} SET {assignments} WHERE id = ?", (*fields.values(), row_id))

    @contextmanager
    def tx(self) -> Iterator["Database"]:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            self._conn.execute("COMMIT")

    def close(self) -> None:
        with self._lock:
            self._conn.close()


# --------------------------------------------------------------------------- settings

DEFAULT_UNATTENDED_PROMPT = (
    "You are doing a task from a queue; nobody is watching and nobody will answer along the way. Make small "
    "decisions yourself and state them clearly in the final report. Work only inside the project folder. "
    "If something has to be done by a person (root rights, packages, access, settings of external services, a check "
    "by hand), write a detailed step-by-step guide for them: where to do it, the exact commands in full, "
    "what should come out and how to check it. At the end of your answer give a short report: "
    "what was done, which files were created or changed, what is left or needs checking."
)

DEFAULT_CONTINUE_PROMPT = (
    "The work on this task was interrupted (a usage limit or a service restart). "
    "Continue from where you stopped. If everything is already done, just give the final report."
)

# key -> (type, default, extra). extra: (min, max) for numbers, choices for "choice".
SETTINGS_SPEC: dict[str, tuple[str, Any, Any]] = {
    # Limits (percent of the plan windows reported by the CLI)
    "weekly_cap": ("float", 90.0, (1, 100)),
    "start_reserve": ("float", 2.0, (0, 50)),
    "session_cap": ("float", 95.0, (1, 100)),
    "stop_at_cap": ("bool", True, None),
    "block_overage": ("bool", True, None),
    "unknown_usage": ("choice", "wait", ("wait", "run")),
    "pacing": ("choice", "off", ("off", "even")),
    # Usage probe (a tiny Haiku call through the CLI that reports current utilization)
    "probe_enabled": ("bool", True, None),
    "probe_max_age_min": ("int", 20, (1, 1440)),
    "probe_during_run_min": ("int", 15, (0, 1440)),
    "probe_model": ("str", "haiku", None),
    # Schedule
    "scheduler_paused": ("bool", False, None),
    # The server as a machine is paused: no task or session runs on it (devices go on), running ones are paused.
    "server_paused": ("bool", False, None),
    "active_hours": ("str", "", None),
    "timezone": ("str", "", None),
    "max_parallel": ("int", 1, (1, 4)),
    # A second run starts only while the service uses less than this share of its memory limit; when several
    # runs keep it at mem_pause_pct, the newest is paused until memory frees up.
    # Memory all runs may use together when they are fenced in their own cgroup (MB, 0 = service limit − 160 MB).
    "runs_memory_mb": ("int", 0, (0, 65536)),
    "mem_start_pct": ("int", 60, (10, 100)),
    "mem_pause_pct": ("int", 92, (50, 100)),
    # Sessions you talk to from Nightshift run outside the queue order, active hours and pause
    # (never outside the limits); this many may run next to the queue (0 = share its slots).
    "session_slots": ("int", 1, (0, 3)),
    # Claude runs
    "default_model": ("str", "", None),
    "default_effort": ("choice", "", ("", "low", "medium", "high", "xhigh", "max", "ultracode")),
    "default_permission_mode": (
        "choice", "auto", ("auto", "acceptEdits", "dontAsk", "plan", "bypassPermissions", "default"),
    ),
    "permission_prompts_none": ("bool", True, None),
    "unattended_prompt": ("text", DEFAULT_UNATTENDED_PROMPT, None),
    "continue_prompt": ("text", DEFAULT_CONTINUE_PROMPT, None),
    # Asks every run to list new tasks it found; they wait for the owner's approval. Empty = off.
    "propose_prompt": ("text", DEFAULT_PROPOSE_PROMPT, None),
    # Lets runs ask the owner; added only while the Telegram bot is linked. Empty = off.
    "question_prompt": ("text", DEFAULT_QUESTION_PROMPT, None),
    "max_turns": ("int", 0, (0, 10000)),
    "auto_retry": ("int", 0, (0, 3)),
    # Billing
    "billing_mode": ("choice", "subscription", ("subscription", "api", "api_then_subscription")),
    "api_monthly_budget": ("float", 100.0, (0, 1_000_000)),
    "api_cap_pct": ("float", 95.0, (1, 100)),
    "api_cycle_day": ("int", 1, (1, 28)),
    # Misc
    "health_interval_min": ("int", 5, (1, 1440)),
    "git_fetch_min": ("int", 30, (0, 1440)),
    # Telegram and the webhook get only errors and questions unless the owner switches on more.
    "notify_events": ("list", ["failed"], None),
    "notify_questions": ("bool", True, None),
    "telegram_answers": ("bool", True, None),   # send the text of Claude's answers, not only that a task ended
    "telegram_quiet_hours": ("str", "", None),  # Telegram messages arrive without sound then ("23:00-08:00")
    # Interface language: the web UI, Telegram, the activity feed and the instructions added to Claude's prompts.
    "ui_language": ("choice", "en", ("en", "ru")),
}

# Prompt settings whose default follows the interface language (until the owner writes his own).
LOCALIZED_DEFAULTS = ("unattended_prompt", "continue_prompt", "propose_prompt", "question_prompt")


class SettingsError(ValueError):
    pass


def _coerce(key: str, value: Any) -> Any:
    kind, _default, extra = SETTINGS_SPEC[key]
    try:
        if kind == "bool":
            if isinstance(value, str):
                return value.strip().lower() in {"1", "true", "yes", "on"}
            return bool(value)
        if kind in ("int", "float"):
            number = int(value) if kind == "int" else float(value)
            lo, hi = extra
            if not lo <= number <= hi:
                raise SettingsError(tr("{key}: the value must be from {lo} to {hi}", key=key, lo=lo, hi=hi))
            return number
        if kind == "choice":
            if value not in extra:
                raise SettingsError(tr("{key}: allowed values are {values}", key=key, values=', '.join(map(repr, extra))))
            return value
        if kind in ("str", "text"):
            text = str(value)
            limit = 200 if kind == "str" else 20_000
            if len(text) > limit:
                raise SettingsError(tr("{key}: the value is too long", key=key))
            return text.strip() if kind == "str" else text
        if kind == "list":
            if not isinstance(value, list):
                raise SettingsError(tr("{key}: a list is expected", key=key))
            return [str(v) for v in value]
    except (TypeError, ValueError) as exc:
        if isinstance(exc, SettingsError):
            raise
        raise SettingsError(tr("{key}: invalid value", key=key)) from exc
    raise SettingsError(tr("{key}: unknown type", key=key))


class Settings:
    """User-editable settings plus a few hidden internal values (keys starting with '_')."""

    def __init__(self, db: Database):
        self.db = db

    def all(self) -> dict[str, Any]:
        stored = {r["key"]: r["value"] for r in self.db.all("SELECT key, value FROM settings")}
        result: dict[str, Any] = {}
        for key, (_kind, default, _extra) in SETTINGS_SPEC.items():
            if key in stored:
                try:
                    result[key] = json.loads(stored[key])
                    continue
                except ValueError:
                    pass
            result[key] = default
        for key in LOCALIZED_DEFAULTS:
            if key not in stored:
                result[key] = translate(SETTINGS_SPEC[key][1], result["ui_language"])
        return result

    def default(self, key: str) -> Any:
        """The default of a setting, in the current interface language for prompts."""
        default = SETTINGS_SPEC[key][1]
        return translate(default, self.get("ui_language")) if key in LOCALIZED_DEFAULTS else default

    def get(self, key: str) -> Any:
        return self.all()[key]

    def update(self, changes: dict[str, Any]) -> dict[str, Any]:
        clean: dict[str, Any] = {}
        for key, value in changes.items():
            if key not in SETTINGS_SPEC:
                raise SettingsError(tr("Unknown setting: {key}", key=key))
            clean[key] = _coerce(key, value)
        if "timezone" in clean and clean["timezone"]:
            from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

            try:
                ZoneInfo(clean["timezone"])
            except (ZoneInfoNotFoundError, ValueError) as exc:
                raise SettingsError(tr("timezone: unknown time zone")) from exc
        if "active_hours" in clean and clean["active_hours"]:
            from .schedule import parse_ranges

            parse_ranges(clean["active_hours"])  # raises SettingsError on bad input
        if "telegram_quiet_hours" in clean and clean["telegram_quiet_hours"]:
            from .schedule import parse_ranges

            parse_ranges(clean["telegram_quiet_hours"], "telegram_quiet_hours")
        with self.db.tx():
            for key, value in clean.items():
                self.db.run(
                    "INSERT INTO settings(key, value) VALUES(?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, json.dumps(value, ensure_ascii=False)),
                )
        return self.all()

    # Internal values (secrets, password hash) never leave the server.
    def internal(self, key: str) -> str | None:
        row = self.db.one("SELECT value FROM settings WHERE key = ?", ("_" + key,))
        return row["value"] if row else None

    def set_internal(self, key: str, value: str) -> None:
        self.db.run(
            "INSERT INTO settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            ("_" + key, value),
        )
