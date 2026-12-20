"""A check of the web interface's scripts (static/*.js) before they go out.

With Node.js installed, `node --check` checks the whole syntax. The server has no Node, so without it this module
reads the script itself — comments, strings, template literals with ${…}, regular expressions — and checks that
brackets pair up. That catches what most often breaks the interface after an edit: a lost or an extra bracket
(the browser then runs none of the script, and the page stays empty).

    python -m app.jscheck static/app.js
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

PAIRS = {")": "(", "]": "[", "}": "{"}
# after these words a “/” starts a regular expression, not a division
REGEX_AFTER = {"return", "typeof", "case", "do", "else", "in", "of", "new", "delete", "void", "throw", "instanceof",
               "yield", "await"}


class JSError(ValueError):
    """The script would not parse."""


def _word_char(c: str) -> bool:
    return c.isalnum() or c in "_$" or ord(c) > 127


def _string(text: str, i: int, line: int, quote: str) -> int:
    n = len(text)
    j = i + 1
    while j < n:
        c = text[j]
        if c == "\\":
            j += 2
            continue
        if c == quote:
            return j + 1
        if c == "\n":
            break
        j += 1
    raise JSError(f"line {line}: unclosed string {quote}…{quote}")


def _template(text: str, i: int, line: int) -> tuple[int, int, bool]:
    """From inside a template literal: to its end (False) or to the start of a ${…} (True)."""
    n = len(text)
    start = line
    while i < n:
        c = text[i]
        if c == "\\":
            line += text[i + 1:i + 2] == "\n"
            i += 2
            continue
        if c == "`":
            return i + 1, line, False
        if c == "$" and text.startswith("${", i):
            return i + 2, line, True
        line += c == "\n"
        i += 1
    raise JSError(f"line {start}: unclosed template literal `…`")


def _regex(text: str, i: int) -> int | None:
    """The end of a regular expression literal starting at “/”, or None if it is not one (no end on this line)."""
    n = len(text)
    j = i + 1
    in_class = False
    while j < n:
        c = text[j]
        if c == "\n":
            return None
        if c == "\\":
            j += 2
            continue
        if c == "[":
            in_class = True
        elif c == "]":
            in_class = False
        elif c == "/" and not in_class:
            j += 1
            while j < n and _word_char(text[j]):
                j += 1  # flags
            return j
        j += 1
    return None


def check_brackets(text: str) -> None:
    """Raise JSError if brackets, strings, templates or comments don't close properly."""
    stack: list[tuple[str, int]] = []  # (opening, line); "${" — a substitution inside a template literal
    n = len(text)
    i, line = 0, 1
    prev = ""  # the last token: "word" (a value ends here: “/” divides), "/" (a value may start: “/” is a regex)
    while i < n:
        c = text[i]
        if c == "\n":
            line += 1
            i += 1
        elif c.isspace() or c == "\ufeff":
            i += 1
        elif text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            if j < 0:
                raise JSError(f"line {line}: unclosed comment /* … */")
            line += text.count("\n", i, j)
            i = j + 2
        elif c in "'\"":
            i = _string(text, i, line, c)
            prev = "word"
        elif c == "`" or (c == "}" and stack and stack[-1][0] == "${"):
            if c == "}":
                stack.pop()
            start = line
            i, line, opened = _template(text, i + 1, line)
            if opened:
                stack.append(("${", start))
                prev = "/"
            else:
                prev = "word"
        elif c == "/":
            end = None if prev == "word" else _regex(text, i)
            if end is None:
                i += 1
                prev = "/"
            else:
                i = end
                prev = "word"
        elif c in "([{":
            stack.append((c, line))
            i += 1
            prev = "/"
        elif c in ")]}":
            if not stack:
                raise JSError(f'line {line}: extra "{c}"')
            top, at = stack[-1]
            if PAIRS[c] != top:
                raise JSError(f'line {line}: "{c}" closes "{top}" from line {at}: a bracket is missing or extra somewhere')
            stack.pop()
            i += 1
            prev = "/" if c == "}" else "word"
        elif _word_char(c):
            j = i
            while j < n and (_word_char(text[j]) or (text[j] == "." and c.isdigit())):
                j += 1
            prev = "/" if text[i:j] in REGEX_AFTER else "word"
            i = j
        else:
            prev = "/"
            i += 1
    if stack:
        top, at = stack[-1]
        raise JSError(f'"{top}" from line {at} is not closed')


def check(path: Path, use_node: bool = True) -> None:
    """Raise JSError if the script would not parse: Node's own check when Node is installed, the brackets otherwise."""
    node = shutil.which("node") if use_node else None
    if node:
        res = subprocess.run([node, "--check", str(path)], capture_output=True, text=True)
        if res.returncode:
            raise JSError((res.stderr or res.stdout).strip()[-1500:])
        return
    check_brackets(Path(path).read_text(encoding="utf-8"))


def main(argv: list[str]) -> int:
    failed = False
    for name in argv:
        try:
            check(Path(name))
        except (JSError, OSError) as exc:
            print(f"{name}: {exc}", file=sys.stderr)
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
