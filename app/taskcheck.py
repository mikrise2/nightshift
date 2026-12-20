"""“Check what is already done”: Claude looks through the project (read-only) and tells which open tasks of its
checklist are in fact done — often by hand, outside Nightshift.

The button creates a task with origin "check". Its prompt lists the open tasks; the answer ends with a
```nightshift-done block. Tasks Claude found done are ticked off, and every verdict is kept on its task
(column check_note) so the owner sees why.
"""
from __future__ import annotations

import json
import re
from typing import Any

from .i18n import tr

ORIGIN = "check"
OPEN_STATUSES = ("proposed", "todo", "failed", "queued", "paused")
MAX_TASKS = 60
PROMPT_CHARS = 1500
VERDICTS = ("done", "partial", "not_done", "unknown")
VERDICT_LABELS = {"done": "done", "partial": "done in part", "not_done": "not done", "unknown": "unclear"}  # tr() on use

# What the check may run besides reading files: looking at git, services, cron and installed programs.
CHECK_TOOLS = (
    "Bash(git show *)", "Bash(git diff *)", "Bash(git ls-files *)", "Bash(git log)", "Bash(git rev-parse *)",
    "Bash(systemctl is-enabled *)", "Bash(systemctl --user status *)", "Bash(systemctl --user is-active *)",
    "Bash(systemctl --user list-units *)", "Bash(systemctl --user cat *)", "Bash(systemctl list-timers *)",
    "Bash(crontab -l)", "Bash(which *)", "Bash(command -v *)", "Bash(stat *)", "Bash(ps aux)", "Bash(ps -ef)",
    "Bash(df -h)", "Bash(id)", "Bash(whoami)", "Bash(hostname)", "Bash(uname -a)", "Bash(dpkg -l *)",
    "Bash(head *)", "Bash(tail *)", "Bash(wc *)",
)

BLOCK_RE = re.compile(r"```nightshift-done[ \t]*\r?\n(.*?)```", re.S)


def open_tasks(db, project_id: int) -> list[dict]:
    """The checklist items worth checking: not done, not being run right now, not service tasks."""
    marks = ",".join("?" * len(OPEN_STATUSES))
    return db.all(
        f"SELECT id, title, prompt, kind, status, proposed_by FROM tasks WHERE project_id = ? AND origin = 'task' "
        f"AND status IN ({marks}) ORDER BY CASE status WHEN 'proposed' THEN 0 ELSE 1 END, id DESC LIMIT ?",
        (project_id, *OPEN_STATUSES, MAX_TASKS),
    )


def build_prompt(project: dict, tasks: list[dict]) -> str:
    lines = []
    for t in tasks:
        tags = [tr("by hand") if t["kind"] == "manual" else tr("for Claude")]
        if t["status"] == "proposed":
            tags.append(tr("proposed by Claude, not accepted yet"))
        elif t["status"] == "failed":
            tags.append(tr("the last run failed"))
        elif t["status"] in ("queued", "paused"):
            tags.append(tr("in the queue"))
        body = (t["prompt"] or "").strip()
        if body == t["title"].strip():
            body = ""
        if len(body) > PROMPT_CHARS:
            body = body[:PROMPT_CHARS] + " …"
        lines.append(f"- #{t['id']} [{', '.join(tags)}] {t['title']}")
        if body:
            lines.append("  " + body.replace("\n", "\n  "))
    return tr(
        'Check which tasks of the project “{name}” (folder {path}) are already done. The owner '
        "often does things by hand — on the server, in git, in the settings — and doesn't tick them off in the task list.\n\n"
        'Tasks that are not marked done now:\n\n{tasks}\n\n'
        'For each task look for evidence in the project and on the server: code and files, the git history (git log, git show), '
        'systemd services, cron, installed programs, configs. Only look: you may not change files, run, '
        "install or restart anything. If you can't access what you need, say so (unknown), "
        "don't guess. Set “done” only when there is concrete evidence that everything the task asks for is done.\n\n"
        'At the end of your answer be sure to add a block with all the tasks from the list:\n'
        '```nightshift-done\n'
        '[{{"id": 12, "verdict": "done", "evidence": "short: what you found and where (file, commit, service)"}}]\n'
        '```\n'
        'verdict is "done" (done completely), "partial" (done in part: write what is missing), '
        '"not_done" (not done) or "unknown" (could not check: write why). '
        "Before the block, briefly list the outcome for the owner. Don't propose new tasks and don't ask questions.",
        name=project["name"], path=project["path"], tasks="\n".join(lines),
    )


def parse(text: str) -> list[dict[str, Any]]:
    """Verdicts from the last ```nightshift-done block; anything malformed is skipped."""
    blocks = BLOCK_RE.findall(text or "")
    if not blocks:
        return []
    try:
        data = json.loads(blocks[-1])
    except ValueError:
        return []
    if isinstance(data, dict):
        data = data.get("tasks") if isinstance(data.get("tasks"), list) else [data]
    if not isinstance(data, list):
        return []
    out: list[dict[str, Any]] = []
    seen: set[int] = set()
    for item in data:
        if not isinstance(item, dict):
            continue
        try:
            task_id = int(str(item.get("id")).lstrip("#"))
        except (TypeError, ValueError):
            continue
        verdict = str(item.get("verdict") or "").strip().lower().replace("-", "_").replace(" ", "_")
        if verdict not in VERDICTS or task_id in seen:
            continue
        seen.add(task_id)
        evidence = " ".join(str(item.get("evidence") or "").split())[:1000]
        out.append({"id": task_id, "verdict": verdict, "evidence": evidence})
    return out
