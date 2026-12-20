"""The web interface's scripts parse: a lost bracket leaves the whole page empty (Nightshift 1.8.0 did that)."""
import re
import shutil
from pathlib import Path

import pytest

from app import jscheck

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = sorted((ROOT / "static").glob("*.js"))


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_scripts_parse(script):
    jscheck.check_brackets(script.read_text(encoding="utf-8"))  # what the server (no Node) can check
    if shutil.which("node"):
        jscheck.check(script)  # the full syntax, where Node is installed


def test_the_lost_bracket_of_1_8_0_is_caught():
    text = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
    fixed = "      deployButton(p, () => loadProject().catch(() => {})))));\n"
    assert fixed in text
    with pytest.raises(jscheck.JSError, match="from line"):
        jscheck.check_brackets(text.replace(fixed, fixed.replace(")))));", "))));"), 1))


@pytest.mark.parametrize("bad, where", [
    ("f(a, [1, 2);", "closes"),
    ("if (x) { y(); }}", "extra"),
    ("function f() {\n  g(1;\n}\n", 'closes "(" from line 2'),
    ("const s = 'abc;\n", "unclosed string"),
    ("const t = `a ${b} c;\n", "template literal"),
    ("/* comment\n", "unclosed comment"),
    ("h('div', {}, x\n", '"(" from line 1 is not closed'),
])
def test_broken_scripts(bad, where):
    with pytest.raises(jscheck.JSError, match=re.escape(where)):
        jscheck.check_brackets(bad)


@pytest.mark.parametrize("good", [
    "const r = /[(\\/]+/g; f(r);",                        # brackets and “/” inside a regular expression
    "const half = (a + b) / 2 / c;",                      # divisions
    "return /\\)/.test(s);",                              # a regex right after return
    "const s = 'a(b' + \"c[d\" + `e{f`;",                  # brackets inside strings
    "const t = `x ${y.map(z => `<${z}>`).join('}')} w`;",  # nested templates, a brace in a string inside ${…}
    "const o = `${ {a: 1}.a }`;",                        # an object literal inside ${…}
    "// (unclosed in a comment\n/* [ also */ f();",
    "x = a ?? b; y = c?.d;",
    "const n = 1.5e3 / 2; const m = .5;",
])
def test_valid_scripts(good):
    jscheck.check_brackets(good)


def test_command_line(tmp_path, capsys):
    bad = tmp_path / "bad.js"
    bad.write_text("f(1;\n")
    good = tmp_path / "good.js"
    good.write_text("f(1);\n")
    assert jscheck.main([str(good)]) == 0
    assert jscheck.main([str(bad)]) == 1 and "bad.js" in capsys.readouterr().err
