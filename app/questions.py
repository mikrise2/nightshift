"""Questions Claude asks the owner at the end of a run.

A run has nobody to ask while it works (``claude -p``), so when it can't go on without a decision it finishes the
turn with a fenced ```nightshift-question block. The question is kept with the task and sent to Telegram; the answer
goes back to the same session as the next message.
"""
from __future__ import annotations

import json
import re
from typing import Any

DEFAULT_QUESTION_PROMPT = (
    'The owner gets your clarifying questions in Telegram and answers into this same session, so you may and should '
    'ask (even if it says above not to ask questions). Ask if: the task can be understood in different ways '
    'and the result clearly depends on the choice; a decision is hard or costly to undo (deleting data, migrations, '
    'a deploy, external services, money); data is missing that only the owner knows (access, preferences, '
    "texts); you can't move on without an action by hand from him. First do everything that doesn't depend on the "
    'answer, finish the work and add this block as the very last thing in your answer\n'
    '```nightshift-question\n'
    '{"question": "a question that is clear without the rest of the text", "options": ["option 1", "option 2"]}\n'
    '```\n'
    'If there are obvious options, list them in options (you may leave it out). If you ask for an action by hand, '
    'put a step-by-step guide into question: where to run it, the exact commands, how to check the result. '
    "Don't ask about small things (names, wording, the order of steps): decide yourself and describe the choice in "
    'the report.'
)

# Sent when the owner puts the task back to the queue without answering (in the interface language: tr()).
NO_ANSWER_PROMPT = (
    "The owner has not answered your question and asks you to go on. Make a reasonable decision yourself, "
    "don't ask this question again and describe the choice in the report."
)

WAIT_REASON = "Claude is waiting for your answer"  # shown in the interface language: tr()
BLOCK_RE = re.compile(r"```nightshift-question[ \t]*\r?\n(.*?)```", re.S)
MAX_OPTIONS = 6


def parse(text: str) -> dict[str, Any] | None:
    """{"question", "options"} from the last block of an answer; plain text instead of JSON counts as a question."""
    blocks = BLOCK_RE.findall(text or "")
    if not blocks:
        return None
    raw = blocks[-1].strip()
    try:
        data = json.loads(raw)
    except ValueError:
        data = raw
    if isinstance(data, str):
        data = {"question": data}
    if not isinstance(data, dict):
        return None
    question = str(data.get("question") or "").strip()[:3000]
    if not question:
        return None
    options = data.get("options")
    clean: list[str] = []
    for option in options if isinstance(options, list) else []:
        value = " ".join(str(option).split())[:300] if isinstance(option, (str, int, float)) else ""
        if value and value not in clean:
            clean.append(value)
    return {"question": question, "options": clean[:MAX_OPTIONS]}


def strip(text: str) -> str:
    return BLOCK_RE.sub("", text or "").strip()
