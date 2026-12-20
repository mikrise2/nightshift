"""Tasks Claude proposes at the end of a run.

Every run (queued task or session message) is asked to finish with a fenced ```nightshift-tasks block when the
work produced new tasks it did not do itself. They are added to the project with status "proposed" and wait
until the owner approves (→ todo or the queue) or rejects (→ deleted) them.
"""
from __future__ import annotations

import difflib
import json
import re
from typing import Any

DEFAULT_PROPOSE_PROMPT = (
    'At the end of the work, consider whether new tasks have come up that you did not do in this run: follow-up '
    'work, bugs you found, things the user asked to do later. If so, add this block as the very last thing in your '
    'answer\n'
    '```nightshift-tasks\n'
    '[{"title": "short: what to do", "prompt": "in detail: what, why and where (files, context)", "kind": "claude"}]\n'
    '```\n'
    'kind is "claude" if you can do the task yourself, or "manual" if a person is needed; for "manual" '
    'write a detailed step-by-step guide for the person in prompt: where to run it, the exact commands in full, '
    'what should come out and how to check it. No more than 5 tasks, '
    "only really new ones; if there are no new tasks, don't add the block. The owner decides whether to take them."
)

BLOCK_RE = re.compile(r"```nightshift-tasks[ \t]*\r?\n(.*?)```", re.S)
MAX_PROPOSALS = 5


def parse(text: str) -> list[dict[str, Any]]:
    """Tasks from the last ```nightshift-tasks block of an answer; anything malformed is skipped."""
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
    for item in data:
        if isinstance(item, str):
            item = {"title": item}
        if not isinstance(item, dict):
            continue
        title = " ".join(str(item.get("title") or "").split())[:200]
        if not title:
            continue
        prompt = str(item.get("prompt") or item.get("description") or "").strip()[:20000]
        kind = item.get("kind") if item.get("kind") in ("claude", "manual") else "claude"
        try:
            priority = max(-1, min(1, int(item.get("priority") or 0)))
        except (TypeError, ValueError):
            priority = 0
        out.append({"title": title, "prompt": prompt, "kind": kind, "priority": priority})
        if len(out) >= MAX_PROPOSALS:
            break
    return out


def _norm(text: str) -> str:
    return re.sub(r"[\W_]+", " ", text.lower()).strip()


def is_duplicate(title: str, existing: list[str]) -> bool:
    """Same task as one already open in the project (equal or nearly equal title)."""
    norm = _norm(title)
    for other in existing:
        o = _norm(other)
        if norm == o or (norm and o and difflib.SequenceMatcher(None, norm, o).ratio() >= 0.88):
            return True
    return False
