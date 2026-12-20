"""Interface language: English by default, Russian if the owner switches to it (setting "ui_language").

What the owner reads goes through tr(): API errors, the activity feed, notifications, Telegram messages, and the
instructions Nightshift adds to Claude's prompts (so that Claude also answers in that language). The English text
is the key; app/i18n_ru.py holds the Russian translations. Logs and the command line are English only.
"""
from __future__ import annotations

from typing import Any

from .i18n_ru import RU, RU_PLURALS

LANGUAGES = ("en", "ru")
_current = "en"


def set_language(lang: str | None) -> None:
    global _current
    _current = lang if lang in LANGUAGES else "en"


def language() -> str:
    return _current


def translate(text: str, lang: str, /, **params: Any) -> str:
    template = RU.get(text, text) if lang == "ru" else text
    return template.format(**params) if params else template


def tr(text: str, /, **params: Any) -> str:
    """The text in the interface language; {name} placeholders are filled from params."""
    return translate(text, _current, **params)


def plural(n: int, one: str, many: str) -> str:
    """"1 task", "5 tasks"; in Russian one of the three forms from RU_PLURALS (for 1, for 2-4, for 5 and more)."""
    forms = RU_PLURALS.get(one) if _current == "ru" else None
    if forms:
        n10, n100 = abs(n) % 10, abs(n) % 100
        word = forms[0] if n10 == 1 and n100 != 11 else forms[1] if 2 <= n10 <= 4 and not 12 <= n100 <= 14 else forms[2]
    else:
        word = one if abs(n) == 1 else many
    return f"{n} {word}"
