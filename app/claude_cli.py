"""Everything that talks to the official Claude Code CLI.

Nightshift never touches Claude credentials. It only starts the unmodified `claude` binary,
which uses its own login (`claude auth login` on the server, or CLAUDE_CODE_OAUTH_TOKEN from
`claude setup-token`). Plan utilization is read from the `rate_limit_event` messages the
CLI itself prints in stream-json mode. Cloud sessions (`claude --cloud`) and Remote Control
(`claude remote-control`) also go through the CLI and need the full `claude auth login`.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass, field
from typing import Any

from .i18n import tr

# Long prompts go through stdin instead of argv (argv limits: ~128 KB per arg on Linux, 32 KB on Windows).
ARG_PROMPT_LIMIT = 6_000 if os.name == "nt" else 60_000
STDIN_PROMPT_STUB = "Do the task whose full text is given in the input (stdin)."  # tr() on use

# Variables that make the CLI bill an API key instead of the subscription login.
API_ENV_VARS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")

# The service's own secrets: `claude` and every command it runs inherit the environment, so none of these
# may get there. The API key is handed over as ANTHROPIC_API_KEY, and only to runs billed to it.
SERVICE_SECRET_VARS = ("NIGHTSHIFT_PASSWORD", "NIGHTSHIFT_API_KEY", "NIGHTSHIFT_TELEGRAM_TOKEN",
                       "NIGHTSHIFT_WEBHOOK_URL", "NIGHTSHIFT_AGENT_TOKEN")

MIN_PERMISSION_PROMPTS = (2, 1, 259)


def parse_version(text: str | None) -> tuple[int, ...] | None:
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", text or "")
    return tuple(int(x) for x in m.groups()) if m else None


def version_at_least(version: tuple[int, ...] | None, minimum: tuple[int, ...]) -> bool:
    # Unknown version: assume a current CLI (it auto-updates).
    return True if version is None else version >= minimum


def _arg(value: str) -> str:
    """Values that start with '-' would be parsed as flags; a leading newline is harmless."""
    return "\n" + value if value.startswith("-") else value


def login_env(base: dict[str, str]) -> dict[str, str]:
    """Environment for features that only work with the full `claude auth login` (cloud sessions,
    Remote Control): a setup-token in the environment would shadow the stored login."""
    env = child_env(base, "subscription", None)
    env.pop("CLAUDE_CODE_OAUTH_TOKEN", None)
    return env


def safe_env(base: dict[str, str] | None = None) -> dict[str, str]:
    """A copy of the environment (the service's own by default) without the service's secrets: for every
    process whose code a task can change — git and its hooks, project checks, deploy commands."""
    env = dict(os.environ if base is None else base)
    for name in SERVICE_SECRET_VARS:
        env.pop(name, None)
    return env


def child_env(base: dict[str, str], billing: str, api_key: str | None) -> dict[str, str]:
    env = safe_env(base)
    for name in API_ENV_VARS:
        env.pop(name, None)
    if billing == "api" and api_key:
        env["ANTHROPIC_API_KEY"] = api_key
    env["NO_COLOR"] = "1"
    env["NIGHTSHIFT"] = "1"
    return env


@dataclass
class RunSpec:
    prompt: str
    session_id: str | None = None        # new session id (fresh run)
    resume: str | None = None            # session id to resume
    model: str = ""
    effort: str = ""
    permission_mode: str = ""
    permission_prompts_none: bool = True
    allowed_tools: list[str] = field(default_factory=list)
    disallowed_tools: list[str] = field(default_factory=list)
    append_prompt: str = ""
    max_turns: int = 0
    max_budget_usd: float = 0.0
    add_dirs: list[str] = field(default_factory=list)
    fork: bool = False                   # with resume: continue in a new session (--fork-session)
    mcp_configs: list[str] = field(default_factory=list)  # extra MCP servers (files or JSON), e.g. a device's screen


def build_command(binary: str, spec: RunSpec, cli_version: tuple[int, ...] | None) -> tuple[list[str], str | None]:
    """Return (argv, stdin_text). The prompt is placed right after -p so that variadic
    flags such as --allowedTools can never swallow it."""
    prompt, stdin_text = spec.prompt, None
    if len(prompt) > ARG_PROMPT_LIMIT:
        stdin_text, prompt = prompt, tr(STDIN_PROMPT_STUB)
    args = [binary, "-p", _arg(prompt), "--output-format", "stream-json", "--verbose"]
    if spec.resume:
        args += ["--resume", spec.resume]
        if spec.fork:
            args.append("--fork-session")
    elif spec.session_id:
        args += ["--session-id", spec.session_id]
    if spec.model:
        args += ["--model", spec.model]
    if spec.effort:
        args += ["--effort", spec.effort]
    if spec.permission_mode:
        args += ["--permission-mode", spec.permission_mode]
    if spec.permission_prompts_none and version_at_least(cli_version, MIN_PERMISSION_PROMPTS):
        args += ["--permission-prompts", "none"]
    if spec.max_turns > 0:
        args += ["--max-turns", str(spec.max_turns)]
    if spec.max_budget_usd > 0:
        args += ["--max-budget-usd", f"{spec.max_budget_usd:.2f}"]
    if spec.append_prompt.strip():
        args += ["--append-system-prompt", _arg(spec.append_prompt.strip())]
    for directory in spec.add_dirs:
        args += ["--add-dir", _arg(directory)]
    for config in spec.mcp_configs:
        args += ["--mcp-config", _arg(config)]
    if spec.allowed_tools:
        args += ["--allowedTools", *(_arg(t) for t in spec.allowed_tools)]
    if spec.disallowed_tools:
        args += ["--disallowedTools", *(_arg(t) for t in spec.disallowed_tools)]
    return args, stdin_text


# “Settings by description”: Claude may only look around (files, git, systemd), never change anything,
# and has no network tool to send what it reads anywhere.
READ_ONLY_TOOLS = (
    "Read", "Grep", "Glob",
    "Bash(git remote)", "Bash(git remote *)", "Bash(git status)", "Bash(git status *)", "Bash(git log *)",
    "Bash(git branch)", "Bash(git branch *)", "Bash(git describe *)", "Bash(git tag)", "Bash(git tag -l *)",
    "Bash(systemctl status *)", "Bash(systemctl show *)", "Bash(systemctl is-active *)",
    "Bash(systemctl list-units *)", "Bash(systemctl cat *)", "Bash(ls)", "Bash(ls *)", "Bash(ss -ltn)",
    "Bash(ss -ltnp)", "Bash(pwd)",
)
WRITE_TOOLS = ("Edit", "Write", "NotebookEdit", "MultiEdit", "WebFetch", "WebSearch")


def split_rules(text: str) -> list[str]:
    """Permission rules, one per line (commas are allowed inside rules like Bash(a, b))."""
    return [line.strip() for line in (text or "").splitlines() if line.strip()]


# ------------------------------------------------------------------ small CLI calls

def run_quick(args: list[str], env: dict[str, str], timeout: int = 30, cwd: str | None = None) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            args, env=env, cwd=cwd, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout, stdin=subprocess.DEVNULL,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError:
        return 127, "", tr("Executable not found: {path}", path=args[0])
    except subprocess.TimeoutExpired:
        return 124, "", tr("Timed out")
    except OSError as exc:
        return 126, "", str(exc)


def cli_version(binary: str, env: dict[str, str]) -> tuple[str | None, str | None]:
    code, out, err = run_quick([binary, "-v"], env, timeout=30)
    if code != 0:
        return None, (err or out).strip()[:500] or f"exit {code}"
    return out.strip().splitlines()[0] if out.strip() else None, None


_SECRET_KEYS = re.compile(r"token|key|secret|password|credential", re.I)


def auth_status(binary: str, env: dict[str, str]) -> dict[str, Any]:
    code, out, err = run_quick([binary, "auth", "status"], env, timeout=30)
    try:
        data = json.loads(out) if out.strip() else {}
    except ValueError:
        data = {"text": out.strip()[:500]}
    if not isinstance(data, dict):
        data = {"value": data}
    # Defensive: never pass anything secret-looking to the browser.
    clean = {k: v for k, v in data.items() if not _SECRET_KEYS.search(str(k)) or k in ("authMethod",)}
    clean["loggedIn"] = code == 0
    if code not in (0, 1) and err.strip():
        clean["error"] = err.strip()[:500]
    return clean


def probe_command(binary: str, model: str) -> list[str]:
    """Smallest possible request: replaced system prompt, no tools, no MCP, no session file."""
    return [
        binary, "-p", "Reply with the single word ok.",
        "--output-format", "stream-json", "--verbose",
        "--model", model or "haiku",
        "--max-turns", "1",
        "--tools", "",
        "--strict-mcp-config",
        "--disable-slash-commands",
        "--no-session-persistence",
        "--permission-mode", "dontAsk",
        "--system-prompt", "You are a connectivity probe. Reply with: ok",
    ]


def run_probe(binary: str, model: str, env: dict[str, str], timeout: int = 120) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="nightshift-probe-") as tmp:
        code, out, err = run_quick(probe_command(binary, model), env, timeout=timeout, cwd=tmp)
    infos: list[dict] = []
    result: dict | None = None
    for line in out.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("type") == "rate_limit_event" and isinstance(event.get("rate_limit_info"), dict):
            infos.append(event["rate_limit_info"])
        elif event.get("type") == "result":
            result = event
    error = None
    if not infos:
        if result and result.get("is_error"):
            error = str(result.get("result") or result.get("api_error") or tr("CLI error"))[:500]
        elif code != 0:
            error = (err or out).strip()[-500:] or f"exit {code}"
        else:
            error = tr("The CLI did not report the limits (a subscription and a recent Claude Code are needed)")
    return {"infos": infos, "result": result, "exit_code": code, "error": error}


# ------------------------------------------------------------------ stream summaries

LIMIT_PATTERNS = re.compile(
    r"usage limit|rate[ _-]limit|limit will reset|weekly limit|5-hour limit|session limit|"
    r"out of (usage|credits)|switch to another model|usage-credits|credits_required",
    re.I,
)


def looks_like_limit(*texts: str | None) -> bool:
    return any(t and LIMIT_PATTERNS.search(t) for t in texts)


AUTH_PATTERNS = re.compile(
    r"failed to authenticate|oauth (access )?token (is )?(invalid|expired|revoked)|invalid api key|"
    r"not logged in|please run /login|authentication_error|token has expired|\b401\b.*(auth|token)|"
    r"invalid bearer token|credentials? (are|is) (invalid|missing)",
    re.I,
)


def looks_like_auth_error(*texts: str | None) -> bool:
    """The CLI could not use its login: a broken token or an expired/missing sign-in."""
    return any(t and AUTH_PATTERNS.search(t) for t in texts)


# ------------------------------------------------------------------ cloud sessions & Remote Control

CLOUD_ID_RE = re.compile(r"\b((?:session|cse)_[A-Za-z0-9]{6,})\b")
CLOUD_URL_RE = re.compile(r"https://claude\.ai/code/((?:session|cse)_[A-Za-z0-9]{6,})")
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\r")


def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text or "")


def parse_cloud_ref(text: str) -> str | None:
    """A cloud session id from a bare id or a claude.ai/code link."""
    text = (text or "").strip()
    match = CLOUD_URL_RE.search(text) or CLOUD_ID_RE.search(text)
    return match.group(1) if match else None


def cloud_url(session_id: str) -> str:
    return f"https://claude.ai/code/{session_id}"


def send_cloud_message(binary: str, session_id: str, text: str, env: dict[str, str], timeout: int = 120) -> dict[str, Any]:
    """`claude -p --cloud <id>`: queue one message into a running cloud session and exit."""
    try:
        proc = subprocess.run(
            [binary, "-p", "--cloud", session_id, "--output-format", "json"], env=env, input=text,
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
        )
    except FileNotFoundError:
        return {"ok": False, "error": tr("Executable not found: {path}", path=binary)}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": tr("Timed out")}
    except OSError as exc:
        return {"ok": False, "error": str(exc)}
    for line in reversed(proc.stdout.strip().splitlines()):
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict) and "ok" in data:
            if data.get("ok"):
                return {"ok": True, "session_id": data.get("session_id") or session_id,
                        "url": data.get("url") or cloud_url(session_id)}
            return {"ok": False, "error": str(data.get("error") or tr("Could not send"))[:1500]}
    message = strip_ansi(proc.stderr or proc.stdout).strip()
    return {"ok": proc.returncode == 0, "error": None if proc.returncode == 0 else (message[-1500:] or f"exit {proc.returncode}")}


def remote_control_command(binary: str, name: str, spawn: str, capacity: int, permission_mode: str) -> list[str]:
    args = [binary, "remote-control", "--name", _arg(name), "--spawn", spawn]
    if spawn != "session":
        args += ["--capacity", str(max(1, min(32, int(capacity or 1))))]
    if permission_mode:
        args += ["--permission-mode", permission_mode]
    return args


def _truncate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + tr("… (+{n} chars)", n=len(text) - limit)


def _flatten(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict):
                if block.get("type") == "text":
                    parts.append(str(block.get("text", "")))
                elif block.get("type") in ("image", "document"):
                    parts.append(f"[{block.get('type')}]")
            else:
                parts.append(str(block))
        return "\n".join(parts)
    return "" if content is None else str(content)


def tool_brief(name: str | None, data: Any) -> str:
    data = data if isinstance(data, dict) else {}
    for key in ("command", "file_path", "path", "pattern", "url", "query", "description", "prompt"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return _truncate(value.strip(), 300)
    if name in ("TodoWrite", "TaskCreate", "TaskUpdate"):
        return tr("updates the task plan")
    text = json.dumps(data, ensure_ascii=False)
    return _truncate(text, 200) if text != "{}" else ""


WINDOW_TITLES = {  # tr() on use
    "five_hour": "5 hours",
    "seven_day": "week",
    "seven_day_opus": "Opus week",
    "seven_day_sonnet": "Sonnet week",
    "seven_day_overage_included": "week with extra usage",
    "overage": "extra usage",
}


def describe_limits(info: dict) -> str:
    parts = []
    windows = info.get("unifiedWindows")
    if isinstance(windows, dict):
        for name, w in windows.items():
            if isinstance(w, dict) and isinstance(w.get("utilization"), (int, float)):
                parts.append(f"{tr(WINDOW_TITLES.get(name, name))} {w['utilization'] * 100:.0f}%")
    if not parts and isinstance(info.get("utilization"), (int, float)):
        name = info.get("rateLimitType") or "?"
        parts.append(f"{tr(WINDOW_TITLES.get(name, name))} {info['utilization'] * 100:.0f}%")
    status = info.get("status") or "?"
    label = {"allowed": tr("ok"), "allowed_warning": tr("warning"), "rejected": tr("limit used up")}.get(status, status)
    text = tr("Limits: {parts} ({label})", parts=", ".join(parts) if parts else tr("no percentages"), label=label)
    if info.get("isUsingOverage"):
        text += tr(" — paid extra usage is on!")
    return text


def summarize(event: dict) -> list[dict]:
    """Compact, UI-friendly entries for one stream-json event."""
    kind = event.get("type")
    if kind == "system":
        sub = event.get("subtype")
        if sub == "init":
            return [{
                "k": "init",
                "text": tr("Session {id} · model {model} · mode {mode}", id=str(event.get('session_id', ''))[:8],
                           model=event.get('model', '?'), mode=event.get('permissionMode', '?')),
            }]
        if sub == "api_retry":
            return [{
                "k": "retry",
                "text": tr("Retrying the request: {error} (attempt {attempt}/{max}, in {sec} s)", error=event.get('error', '?'),
                           attempt=event.get('attempt', '?'), max=event.get('max_retries', '?'),
                           sec=round((event.get('retry_delay_ms') or 0) / 1000)),
            }]
        if sub == "permission_denied":
            tool = event.get("tool_name") or event.get("tool") or tr("tool")
            return [{"k": "denied", "text": tr("Permission denied: {tool}", tool=tool)}]
        if sub == "compact_boundary":
            return [{"k": "info", "text": tr("Context compacted")}]
        return []
    if kind == "assistant":
        message = event.get("message") or {}
        nested = bool(event.get("parent_tool_use_id"))
        entries = []
        for block in message.get("content") or []:
            if not isinstance(block, dict):
                continue
            btype = block.get("type")
            if btype == "text" and str(block.get("text", "")).strip():
                entries.append({"k": "text", "text": _truncate(block["text"], 20_000), "sub": nested})
            elif btype in ("tool_use", "server_tool_use"):
                entries.append({
                    "k": "tool", "tool": block.get("name") or "?",
                    "text": tool_brief(block.get("name"), block.get("input")), "sub": nested,
                })
        return entries
    if kind == "user":
        content = (event.get("message") or {}).get("content")
        entries = []
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    entries.append({
                        "k": "tool_result",
                        "text": _truncate(_flatten(block.get("content")), 1500),
                        "error": bool(block.get("is_error")),
                    })
        return entries
    if kind == "rate_limit_event":
        return [{"k": "limits", "text": describe_limits(event.get("rate_limit_info") or {})}]
    if kind == "result":
        return [{
            "k": "result",
            "text": _truncate(str(event.get("result") or ""), 20_000),
            "error": bool(event.get("is_error")),
            "cost": event.get("total_cost_usd"),
            "turns": event.get("num_turns"),
            "duration_ms": event.get("duration_ms"),
        }]
    return []
