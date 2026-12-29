"""Questions: ask Claude about one session or about a whole project, without letting it change anything.

A question is a session task of its own (origin "ask" for a project, "ask-session" for a session). It runs
read-only, like the "check what is done" task: it may read files and look at git, never edit, run, install or
reach the network. It doesn't wait for the project's running task (it changes nothing there), makes no commit
and proposes no tasks. The answer is an ordinary session, so a follow-up question goes on in the same context
and stays read-only.

- About a session: the question branches off that session (--resume --fork-session), so Claude answers with the
  whole conversation in its context, and the session itself stays as it was.
- About a project: a new session in the project folder. Its system prompt lists the project's Nightshift tasks
  and Claude Code sessions (the transcripts' folder is readable), next to the claude.ai material.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .i18n import tr

PROJECT = "ask"
SESSION = "ask-session"
ORIGINS = (PROJECT, SESSION)
TITLE_MARK = "❓ "
MAX_TASKS = 80
MAX_SESSIONS = 40
LINE_CHARS = 160

# What a question may run besides reading files: the git history and a look at the folder.
TOOLS = (
    "Bash(git show *)", "Bash(git diff *)", "Bash(git ls-files *)", "Bash(git log)", "Bash(git rev-parse *)",
    "Bash(git blame *)", "Bash(git shortlog *)", "Bash(head *)", "Bash(tail *)", "Bash(wc *)", "Bash(stat *)",
)


def is_question(origin: str | None) -> bool:
    return origin in ORIGINS


def title(text: str) -> str:
    first = next((line.strip() for line in (text or "").splitlines() if line.strip()), "")
    return TITLE_MARK + (first[:120] or "?")


def _short(text: str | None, limit: int = LINE_CHARS) -> str:
    one = " ".join((text or "").split())
    return one if len(one) <= limit else one[: limit - 1] + "…"


def session_note() -> str:
    return tr(
        "The owner asks a question about this conversation. Only answer it: don't go on with the work and don't "
        "change anything (files, git, services): you can only read. If the conversation alone doesn't answer it, "
        "look at the files and the git history. If you can't find out, say so; don't guess."
    )


def project_tasks(db, project_id: int) -> list[dict]:
    return db.all(
        "SELECT id, title, status, kind, origin, updated_at, done_at, last_error FROM tasks WHERE project_id = ? "
        "AND origin NOT IN (?, ?) ORDER BY id DESC LIMIT ?", (project_id, *ORIGINS, MAX_TASKS),
    )


def project_sessions(db, index, project: dict) -> list[Any]:
    """The project's Claude Code sessions, newest first: started in its folder or by its tasks."""
    path = str(project["path"]).rstrip("/")
    linked = {r["session_id"] for r in db.all(
        "SELECT session_id FROM tasks WHERE project_id = ? AND session_id IS NOT NULL "
        "UNION SELECT session_id FROM runs WHERE project_id = ? AND session_id IS NOT NULL",
        (project["id"], project["id"]))}
    found = []
    for info in index.scan():
        cwd = (info.cwd or "").rstrip("/")
        if info.id in linked or (cwd and (cwd == path or cwd.startswith(path + "/"))):
            found.append(info)
    found.sort(key=lambda i: i.updated_at or "", reverse=True)
    return found[:MAX_SESSIONS]


def session_dirs(sessions: list[Any]) -> list[str]:
    """The folders that hold these sessions' transcripts (given to Claude to read)."""
    return sorted({str(Path(s.file).parent) for s in sessions if s.file})


def project_note(project: dict, tasks: list[dict], sessions: list[Any], dirs: list[str]) -> str:
    task_lines = []
    for t in tasks:
        when = (t["done_at"] or t["updated_at"] or "")[:10]
        tags = [t["status"]] + ([tr("by hand")] if t["kind"] == "manual" else []) \
            + ([tr("session")] if t["origin"] == "session" else []) + ([when] if when else [])
        line = f"- #{t['id']} [{', '.join(tags)}] {_short(t['title'])}"
        if t["status"] == "failed" and t["last_error"]:
            line += " — " + _short(t["last_error"], 120)
        task_lines.append(line)
    session_lines = []
    for s in sessions:
        name = _short(s.custom_title or s.title or s.first_prompt, 120)
        last = _short(s.last_prompt, 120) if s.last_prompt and s.last_prompt != s.first_prompt else ""
        line = f"- {s.id} [{(s.updated_at or '')[:10]}, {s.prompts}] {name}"
        session_lines.append(line + (" — " + tr("last message: {text}", text=last) if last else ""))
    parts = [tr(
        "The owner asks a question about the project “{name}” (folder {path}). Only answer it: you can read the "
        "code and the files, look at the git history (git log, git show, git diff), but not change anything, run, "
        "install or restart. Answer from what you find and say where you found it (file, commit, task, session). "
        "If you can't find out, say so; don't guess.", name=project["name"], path=project["path"])]
    parts.append(tr("The project's tasks in Nightshift, the newest first (#id [status, date] title):") + "\n"
                 + ("\n".join(task_lines) or tr("(none)")))
    if session_lines:
        head = tr("The project's Claude Code sessions, the newest first (id [last activity, messages] title):")
        if dirs:
            head += " " + tr("their transcripts are the JSONL files <id>.jsonl in {folders}; they are big, so search "
                             "them with Grep instead of reading them whole.", folders=", ".join(dirs))
        parts.append(head + "\n" + "\n".join(session_lines))
    return "\n\n".join(parts)
