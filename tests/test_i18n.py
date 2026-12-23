"""The interface language: every text that goes through tr() has a Russian translation, with the same placeholders,
and no Russian is left in the code outside the dictionaries."""
import ast
import importlib
import json
import re
from pathlib import Path

import pytest

from app import i18n
from app.i18n_ru import RU, RU_PLURALS

ROOT = Path(__file__).resolve().parent.parent
PLACEHOLDER = re.compile(r"\{(\w*)\}")
CYRILLIC = re.compile("[\u0400-\u04ff]")


def _strings(node):
    """String constants in an expression; for a dict only its values (keys are codes, not texts)."""
    if isinstance(node, ast.Constant):
        return [node.value] if isinstance(node.value, str) else []
    if isinstance(node, ast.Dict):
        return [s for v in node.values for s in _strings(v)]
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get":
        return _strings(node.func.value) + [s for a in node.args[1:] for s in _strings(a)]
    if isinstance(node, ast.Subscript):
        return _strings(node.value)
    if isinstance(node, ast.IfExp):  # the condition is code, the branches are texts
        return _strings(node.body) + _strings(node.orelse)
    if isinstance(node, (ast.JoinedStr, ast.Compare)):
        return []
    return [s for child in ast.iter_child_nodes(node) for s in _strings(child)]


def _runtime(module, node):
    """The value of a module-level name or attribute (WINDOW_TITLES, questions.WAIT_REASON), or None."""
    try:
        if isinstance(node, ast.Name):
            return getattr(module, node.id)
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            return getattr(getattr(module, node.value.id), node.attr)
    except AttributeError:
        return None
    return None


def _values(value):
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _values(v)]
    return []


def _parents(tree):
    parents = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[child] = node
    return parents


def _for_values(module, loop, name):
    """`for a, b in ITERABLE` / `for k, v in D.items()`: the strings the loop variable takes."""
    target = loop.target
    elts = target.elts if isinstance(target, ast.Tuple) else [target]
    names = [t.id if isinstance(t, ast.Name) else None for t in elts]
    if name not in names:
        return None
    pos = names.index(name)
    it = loop.iter
    if isinstance(it, ast.Call) and isinstance(it.func, ast.Attribute) and it.func.attr == "items":
        value = _runtime(module, it.func.value)
        return [v for v in value.values() if isinstance(v, str)] if pos == 1 and isinstance(value, dict) else []
    items = _runtime(module, it)
    if items is None and isinstance(it, (ast.Tuple, ast.List)):
        items = ast.literal_eval(it)
    out = []
    for item in items or ():
        part = item[pos] if isinstance(item, (tuple, list)) and len(names) > 1 else item
        if isinstance(part, str):
            out.append(part)
    return out


# tr()/translate() calls that only pass on a text checked elsewhere
PASS_THROUGH = {
    ("db.py", "default"),        # the default of a setting in LOCALIZED_DEFAULTS: see test_localized_defaults
    ("scheduler.py", "text"),    # _variants(): a stored reason in both languages
}


def python_keys():
    keys = {}
    for path in sorted((ROOT / "app").glob("*.py")):
        if path.name in ("i18n.py", "i18n_ru.py", "__main__.py"):
            continue
        module = importlib.import_module(f"app.{path.stem}")
        tree = ast.parse(path.read_text(encoding="utf-8"))
        parents = _parents(tree)
        for node in ast.walk(tree):
            # self._note = ("text", {params}): shown later with tr()
            targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
            if any(isinstance(t, ast.Attribute) and t.attr == "_note" for t in targets) and node.value is not None:
                if isinstance(node.value, ast.Tuple) and isinstance(node.value.elts[0], ast.Constant):
                    keys.setdefault(node.value.elts[0].value, f"{path.name}:{node.lineno}")
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("tr", "translate")):
                continue
            if not node.args:
                continue
            arg, where = node.args[0], f"{path.name}:{node.lineno}"
            found = _strings(arg)
            value = _runtime(module, arg.value if isinstance(arg, ast.Subscript) else
                             arg.func.value if isinstance(arg, ast.Call) and isinstance(arg.func, ast.Attribute) else arg)
            found += _values(value)
            if isinstance(arg, ast.Name) and value is None and (path.name, arg.id) not in PASS_THROUGH:
                scopes, scope = [], node  # the enclosing functions, the nearest first
                while scope in parents:
                    scope = parents[scope]
                    if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Module)):
                        scopes.append(scope)
                for scope in scopes:
                    for inner in ast.walk(scope):
                        if isinstance(inner, ast.Assign) and any(isinstance(t, ast.Name) and t.id == arg.id for t in inner.targets):
                            found += _strings(inner.value)
                        if isinstance(inner, (ast.For, ast.comprehension)):
                            found += _for_values(module, inner, arg.id) or []
                    if found:
                        break
                if not found:
                    raise AssertionError(f"{where}: can't tell what tr({arg.id}) translates")
            for text in found:
                keys.setdefault(text, where)
    return keys


def js_keys(text):
    keys = {}
    for m in re.finditer(r"\btr\(\s*'((?:[^'\\]|\\.)*)'", text):
        key = m.group(1).encode("utf-8").decode("unicode_escape").encode("latin-1").decode("utf-8")
        keys.setdefault(key, text.count("\n", 0, m.start()) + 1)
    return keys


def ru_js():
    text = (ROOT / "static" / "ru.js").read_text(encoding="utf-8")
    return json.loads(text[text.index("{"):text.rindex("}") + 1])


def test_every_python_text_has_a_translation():
    keys = python_keys()
    assert len(keys) > 300
    missing = {k: where for k, where in keys.items() if k not in RU}
    assert not missing, missing


def test_every_web_text_has_a_translation():
    app_js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
    keys, ru = js_keys(app_js), ru_js()
    assert len(keys) > 700
    missing = {k: line for k, line in keys.items() if k not in ru["strings"]}
    assert not missing, missing
    unused = sorted(set(ru["strings"]) - set(keys))
    assert not unused, unused
    for one, many in re.findall(r"\bplural\([^,]+,\s*'([^']+)',\s*'([^']+)'\)", app_js):
        assert len(ru["plurals"].get(one, ())) == 3, one


def test_localized_defaults():
    from app.db import LOCALIZED_DEFAULTS, SETTINGS_SPEC

    for key in LOCALIZED_DEFAULTS:
        assert SETTINGS_SPEC[key][1] in RU, key


@pytest.mark.parametrize("table", ["python", "web"])
def test_translations_keep_the_placeholders(table):
    pairs = RU.items() if table == "python" else ru_js()["strings"].items()
    wrong = {k: v for k, v in pairs if sorted(PLACEHOLDER.findall(k)) != sorted(PLACEHOLDER.findall(v))}
    assert not wrong, wrong
    for key, value in pairs:
        assert key.strip() and value.strip() and not CYRILLIC.search(key), key


def test_tr_switches_language():
    try:
        i18n.set_language("ru")
        assert i18n.tr("Task not found") == RU["Task not found"]
        assert i18n.tr("“{name}”: deploy started", name="x") == RU["“{name}”: deploy started"].format(name="x")
        assert i18n.tr("a text with no translation") == "a text with no translation"
        i18n.set_language("de")  # unknown: English
        assert i18n.language() == "en" and i18n.tr("Task not found") == "Task not found"
    finally:
        i18n.set_language("en")


def test_no_russian_outside_the_dictionaries():
    allowed = {"app/i18n_ru.py", "static/ru.js"}
    found = []
    for path in sorted(ROOT.rglob("*")):
        rel = path.relative_to(ROOT).as_posix()
        if (not path.is_file() or rel in allowed or rel.startswith((".git/", ".venv/", "data/", ".local/"))
                or "__pycache__" in rel or path.suffix in (".png", ".jpg", ".ico", ".pyc", ".db")):
            continue
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except UnicodeDecodeError:
            continue
        for number, line in enumerate(lines, 1):
            if CYRILLIC.search(line) and not line.rstrip().endswith("// both languages"):
                found.append(f"{rel}:{number}: {line.strip()[:80]}")
    assert not found, found


def test_switching_the_language(client, env, monkeypatch, capsys):
    """The setting switches the server's texts and the page (with the Russian dictionary) at once."""
    from types import SimpleNamespace

    from app import cli as cli_mod

    try:
        assert client.get("/api/tasks/99999").json()["detail"] == "Task not found"
        page = client.get("/").text
        assert '<html lang="en">' in page and "ru.js" not in page
        assert client.patch("/api/settings", json={"ui_language": "ru"}).status_code == 200
        assert client.get("/api/tasks/99999").json()["detail"] == RU["Task not found"]
        assert client.get("/api/me").json()["language"] == "ru"
        page = client.get("/").text
        assert '<html lang="ru">' in page and page.index("/static/ru.js") < page.index("/static/app.js")
        from app.db import SETTINGS_SPEC

        prompts = client.get("/api/settings").json()["settings"]  # defaults the owner never changed follow the language
        assert prompts["continue_prompt"] == RU[SETTINGS_SPEC["continue_prompt"][1]]
    finally:
        client.patch("/api/settings", json={"ui_language": "en"})
    assert client.get("/api/tasks/99999").json()["detail"] == "Task not found"

    # In-process, not `python -m app` in a subprocess: run by a task of Nightshift itself (its cgroup is inherited),
    # the command would rightly refuse to change a setting. That guard has its own tests in test_selfdeploy.py.
    monkeypatch.setenv("NIGHTSHIFT_ENV_FILE", env["os_env"]["NIGHTSHIFT_ENV_FILE"])
    monkeypatch.setenv("NIGHTSHIFT_DATA_DIR", str(env["cfg"].data_dir))
    monkeypatch.setattr(cli_mod, "claude_in_service", lambda: False)

    def cli(*args):
        capsys.readouterr()
        try:
            cli_mod.setting(list(args))
            code, message = 0, ""
        except SystemExit as exc:
            code, message = (exc.code, "") if isinstance(exc.code, int) else (1, str(exc.code))
        out, err = capsys.readouterr()
        return SimpleNamespace(returncode=code, stdout=out, stderr=err + message)

    assert cli("ui_language", "ru").returncode == 0
    assert cli("ui_language").stdout.strip() == '"ru"'
    assert client.get("/api/settings").json()["settings"]["ui_language"] == "ru"
    wrong = cli("ui_language", "de")
    assert wrong.returncode != 0 and "ui_language" in wrong.stderr
    assert cli("nope").returncode != 0
    assert cli("ui_language", "en").returncode == 0
    assert i18n.language() == "en"  # the command changed the stored setting, not this process's language
