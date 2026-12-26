"""Index of the Claude Code sessions stored by the CLI on this machine.

Claude Code keeps every session as a JSONL transcript under ``~/.claude/projects/<folder>/<id>.jsonl``
(or ``$CLAUDE_CONFIG_DIR/projects``). Nightshift reads those files to list all sessions on the
server — its own runs, sessions started by hand over SSH and Remote Control sessions — and to show
their conversation. The files are only read here; Claude Code stays their only writer.
"""
from __future__ import annotations

import json
import os
import re
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterator

from .i18n import tr

UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
# Bookkeeping lines that are large and never shown; skipped before JSON parsing.
SKIP_PREFIXES = ('"type":"api-request', '"type":"file-history-snapshot', '"type":"atis-latch')
TOOL_TEXT_LIMIT = 4000
TEXT_LIMIT = 60_000
COMMAND_TAG_RE = re.compile(r"<(command-name|command-message|command-args|local-command-stdout|local-command-stderr)>(.*?)</\1>", re.S)


def claude_home() -> Path:
    """Where the CLI keeps its state for the user Nightshift runs as."""
    raw = os.environ.get("CLAUDE_CONFIG_DIR", "").strip()
    return Path(raw).expanduser() if raw else Path.home() / ".claude"


def project_folder_name(cwd: str) -> str:
    """The folder under ~/.claude/projects where the CLI keeps the sessions started in cwd."""
    return re.sub(r"[^A-Za-z0-9]", "-", cwd)


def valid_session_id(value: str) -> bool:
    return bool(UUID_RE.match(value or ""))


@dataclass
class SessionInfo:
    id: str
    file: str
    cwd: str = ""
    title: str = ""
    custom_title: str = ""
    first_prompt: str = ""
    last_prompt: str = ""
    created_at: str = ""
    updated_at: str = ""
    prompts: int = 0
    replies: int = 0
    model: str = ""
    git_branch: str = ""
    version: str = ""
    entrypoint: str = ""
    cost_usd: float | None = None
    last_error: str = ""
    size: int = 0
    mtime: float = 0.0
    folder: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    def public(self) -> dict[str, Any]:
        data = asdict(self)
        data.pop("file", None)
        data.pop("extra", None)
        data["source"] = tr("terminal") if self.entrypoint == "cli" else SOURCE_LABEL.get(self.entrypoint, self.entrypoint or "")
        return data


SOURCE_LABEL = {  # names of the tools, the same in every language; "cli" is shown as tr("terminal")
    "sdk-cli": "claude -p",
    "sdk-ts": "Agent SDK",
    "sdk-py": "Agent SDK",
    "remote-control": "Remote Control",
    "claude-desktop": "Desktop",
    "claude-vscode": "VS Code",
}


def _iter_lines(path: Path) -> Iterator[str]:
    with path.open("r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            head = line[:48]
            if line.startswith("{") and any(prefix in head for prefix in SKIP_PREFIXES):
                continue
            yield line


def _parse(line: str) -> dict | None:
    try:
        data = json.loads(line)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def user_text(message: dict) -> str | None:
    """The human-typed text of a user message, or None for tool results and meta entries."""
    content = message.get("content")
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        parts = [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
        if not parts:
            return None
        text = "\n".join(parts)
    else:
        return None
    return text


def clean_prompt(text: str) -> str:
    """Slash-command wrappers become their command line; everything else stays as typed."""
    if "<command-" in text or "<local-command" in text:
        found = {m.group(1): m.group(2).strip() for m in COMMAND_TAG_RE.finditer(text)}
        if "command-name" in found:
            return (found["command-name"] + " " + found.get("command-args", "")).strip()
        if "local-command-stdout" in found or "local-command-stderr" in found:
            return ""
    return text.strip()


def _short(text: str, limit: int = 140) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def summarize_file(path: Path) -> SessionInfo:
    stat = path.stat()
    info = SessionInfo(id=path.stem, file=str(path), size=stat.st_size, mtime=stat.st_mtime, folder=path.parent.name)
    ai_title = ""
    for line in _iter_lines(path):
        entry = _parse(line)
        if entry is None:
            continue
        kind = entry.get("type")
        if kind == "custom-title" and entry.get("customTitle"):
            info.custom_title = str(entry["customTitle"])[:200]
            continue
        if kind in ("ai-title", "summary", "title"):
            value = entry.get("title") or entry.get("summary") or entry.get("aiTitle")
            if isinstance(value, str) and value.strip():
                ai_title = value.strip()[:200]
            continue
        if kind == "last-prompt" and isinstance(entry.get("lastPrompt"), str):
            info.last_prompt = _short(clean_prompt(entry["lastPrompt"]), 300)
            continue
        if kind == "cost-state" and isinstance(entry.get("totalCostUSD"), (int, float)):
            info.cost_usd = float(entry["totalCostUSD"])
            continue
        if kind not in ("user", "assistant", "system"):
            continue
        if entry.get("isSidechain"):
            continue
        ts = entry.get("timestamp")
        if isinstance(ts, str):
            if not info.created_at:
                info.created_at = ts
            info.updated_at = ts
        if not info.cwd and isinstance(entry.get("cwd"), str):
            info.cwd = entry["cwd"]
        if isinstance(entry.get("gitBranch"), str) and entry["gitBranch"]:
            info.git_branch = entry["gitBranch"]
        if isinstance(entry.get("version"), str):
            info.version = entry["version"]
        if not info.entrypoint and isinstance(entry.get("entrypoint"), str):
            info.entrypoint = entry["entrypoint"]
        message = entry.get("message") if isinstance(entry.get("message"), dict) else {}
        if kind == "user":
            if entry.get("isMeta") or entry.get("isCompactSummary"):
                continue
            text = user_text(message)
            if text is None:
                continue
            text = clean_prompt(text)
            if not text:
                continue
            info.prompts += 1
            if not info.first_prompt:
                info.first_prompt = _short(text, 300)
            info.last_prompt = _short(text, 300)
        elif kind == "assistant":
            if entry.get("isApiErrorMessage"):
                blocks = message.get("content") or []
                texts = [b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text"]
                info.last_error = _short(" ".join(texts) or tr("API error"), 300)
                continue
            if isinstance(message.get("model"), str) and message["model"] and message["model"] != "<synthetic>":
                info.model = message["model"]
            blocks = message.get("content") or []
            if any(isinstance(b, dict) and b.get("type") == "text" and b.get("text", "").strip() for b in blocks):
                info.replies += 1
                info.last_error = ""
    info.title = info.custom_title or ai_title or _short(info.first_prompt, 100) or tr("Session without text")
    if not info.updated_at:
        from datetime import datetime, timezone

        info.updated_at = datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(timespec="seconds")
    return info


def tool_brief(name: str, data: Any) -> str:
    if not isinstance(data, dict):
        return ""
    for key in ("command", "file_path", "path", "pattern", "url", "query", "description", "prompt", "skill", "notebook_path"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return _short(value, 300)
    try:
        return _short(json.dumps(data, ensure_ascii=False), 300)
    except (TypeError, ValueError):
        return ""


def _result_text(content: Any) -> str:
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict):
                if block.get("type") == "text":
                    parts.append(block.get("text", ""))
                elif block.get("type") == "image":
                    parts.append(tr("[image]"))
        text = "\n".join(parts)
    else:
        text = ""
    return text if len(text) <= TOOL_TEXT_LIMIT else text[:TOOL_TEXT_LIMIT] + "\n…"


def transcript_items(path: Path) -> list[dict[str, Any]]:
    """The conversation as a flat list of display items: prompts, replies, tool calls and results."""
    items: list[dict[str, Any]] = []
    tools: dict[str, dict[str, Any]] = {}
    for line in _iter_lines(path):
        entry = _parse(line)
        if entry is None:
            continue
        kind = entry.get("type")
        if kind not in ("user", "assistant", "system") or entry.get("isSidechain"):
            continue
        ts = entry.get("timestamp")
        message = entry.get("message") if isinstance(entry.get("message"), dict) else {}
        if kind == "system":
            subtype = entry.get("subtype")
            if subtype == "compact_boundary":
                items.append({"k": "info", "ts": ts, "text": tr("Context compacted: from here on Claude sees a summary")})
            continue
        if kind == "user":
            if entry.get("isCompactSummary"):
                items.append({"k": "info", "ts": ts, "text": tr("Summary of the earlier part of the conversation")})
                continue
            content = message.get("content")
            if isinstance(content, list):
                for block in content:
                    if not isinstance(block, dict) or block.get("type") != "tool_result":
                        continue
                    owner = tools.get(block.get("tool_use_id", ""))
                    text = _result_text(block.get("content"))
                    if owner is not None:
                        owner["result"] = text
                        owner["error"] = bool(block.get("is_error"))
            if entry.get("isMeta"):
                continue
            text = user_text(message)
            if text is None:
                continue
            text = clean_prompt(text)
            if text:
                items.append({"k": "user", "ts": ts, "text": text[:TEXT_LIMIT]})
            continue
        # assistant
        if entry.get("isApiErrorMessage"):
            blocks = message.get("content") or []
            texts = [b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text"]
            items.append({"k": "error", "ts": ts, "text": " ".join(texts) or tr("API error")})
            continue
        for block in message.get("content") or []:
            if not isinstance(block, dict):
                continue
            btype = block.get("type")
            if btype == "text" and block.get("text", "").strip():
                items.append({"k": "assistant", "ts": ts, "text": block["text"][:TEXT_LIMIT]})
            elif btype == "tool_use":
                item = {"k": "tool", "ts": ts, "name": str(block.get("name", "")), "text": tool_brief(block.get("name", ""), block.get("input")),
                        "result": None, "error": False}
                tools[str(block.get("id", ""))] = item
                items.append(item)
    return items


class SessionIndex:
    """Cached scan of the CLI's transcripts; a file is parsed again only when it changes."""

    def __init__(self, home: Path | None = None):
        self.home = home or claude_home()
        self._cache: dict[str, tuple[float, int, SessionInfo]] = {}
        self._lock = threading.Lock()

    @property
    def root(self) -> Path:
        return self.home / "projects"

    def _files(self) -> list[Path]:
        if not self.root.is_dir():
            return []
        found = []
        for folder in self.root.iterdir():
            if not folder.is_dir():
                continue
            for path in folder.glob("*.jsonl"):
                if valid_session_id(path.stem):
                    found.append(path)
        return found

    def scan(self) -> list[SessionInfo]:
        with self._lock:
            seen: set[str] = set()
            result: list[SessionInfo] = []
            for path in self._files():
                key = str(path)
                seen.add(key)
                try:
                    stat = path.stat()
                except OSError:
                    continue
                cached = self._cache.get(key)
                if cached and cached[0] == stat.st_mtime and cached[1] == stat.st_size:
                    result.append(cached[2])
                    continue
                try:
                    info = summarize_file(path)
                except OSError:
                    continue
                self._cache[key] = (stat.st_mtime, stat.st_size, info)
                result.append(info)
            for key in list(self._cache):
                if key not in seen:
                    del self._cache[key]
        # The same id can exist in two folders after a move; keep the newest.
        newest: dict[str, SessionInfo] = {}
        for info in result:
            if info.id not in newest or info.mtime > newest[info.id].mtime:
                newest[info.id] = info
        return sorted(newest.values(), key=lambda s: s.updated_at or "", reverse=True)

    def find(self, session_id: str) -> SessionInfo | None:
        if not valid_session_id(session_id):
            return None
        for info in self.scan():
            if info.id == session_id:
                return info
        return None

    def exists(self, session_id: str) -> bool:
        if not valid_session_id(session_id) or not self.root.is_dir():
            return False
        return any(self.root.glob(f"*/{session_id}.jsonl"))

    def transcript(self, session_id: str) -> list[dict[str, Any]] | None:
        info = self.find(session_id)
        if info is None:
            return None
        try:
            return transcript_items(Path(info.file))
        except OSError:
            return None


def owner_project(cwd: str, projects: list[dict]) -> dict | None:
    """The registered project whose folder contains cwd (the deepest one wins)."""
    if not cwd:
        return None
    best = None
    target = cwd.rstrip("/") + "/"
    for project in projects:
        root = str(project["path"]).rstrip("/") + "/"
        if target.startswith(root) and (best is None or len(root) > len(str(best["path"]).rstrip("/") + "/")):
            best = project
    return best


# ---------------------------------------------------------------------- workspace trust

def trust_folder(path: str, config_file: Path | None = None) -> bool:
    """Mark a folder as trusted the way the CLI's trust dialog does:
    ``projects["<path>"].hasTrustDialogAccepted = true`` in ``~/.claude.json``.
    Returns True when the flag was set (or already set)."""
    target = config_file or (Path(os.environ["CLAUDE_CONFIG_DIR"]) / ".claude.json"
                             if os.environ.get("CLAUDE_CONFIG_DIR") else Path.home() / ".claude.json")
    try:
        data = json.loads(target.read_text(encoding="utf-8")) if target.is_file() else {}
    except (OSError, ValueError):
        return False
    if not isinstance(data, dict):
        return False
    projects = data.setdefault("projects", {})
    if not isinstance(projects, dict):
        return False
    entry = projects.setdefault(path, {})
    if not isinstance(entry, dict):
        return False
    if entry.get("hasTrustDialogAccepted") is True:
        return True
    entry["hasTrustDialogAccepted"] = True
    tmp = target.with_name(target.name + ".nightshift-tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, target)
    except OSError:
        return False
    return True
