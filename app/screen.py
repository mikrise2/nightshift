"""The screen of a device: screenshots, the mouse and the keyboard.

Two users, one module (stdlib only: it ships inside nightshift-agent.pyz and runs on the device's own python3):

* the web interface: Settings → Devices → “Screen” shows the device's screen and passes clicks, scrolling and
  keys on (the server asks the agent with the ``screen`` and ``input`` questions, see ``agent.answer_ask``);
* Claude in a task on the device: the agent gives ``claude`` a small MCP server (``mcp_main``, tools
  ``screenshot``, ``click``, ``type_text``, ``key``...), so Claude can look at the app it builds and use it.

Each system has its own tools, all of them standard or one package away:

* macOS: ``screencapture`` and ``sips`` for pictures, CoreGraphics events through ``osascript -l JavaScript``
  for the mouse and the keys, the clipboard (``pbcopy``) for typing text in any language. The process needs
  the permissions “Screen Recording” and “Accessibility” (System Settings → Privacy & Security);
* Linux (X11): ``xdotool`` for the mouse and the keys; ImageMagick (``import``), ``ffmpeg``, ``scrot``,
  ``gnome-screenshot``, ``spectacle`` or ``grim`` for pictures;
* Windows: PowerShell with System.Drawing and user32 (nothing to install).

Coordinates: a screenshot is scaled down (``max_side``), and a click is given either in the picture's pixels
(Claude) or as fractions of the screen (the web interface); both become the screen's own input coordinates
(points on a Retina Mac) here.
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .i18n import tr

MAX_SIDE = 1280          # the long side of a screenshot by default (Claude scales bigger pictures down anyway)
JPEG_QUALITY = 70
TIMEOUT = 30
MCP_NAME = "nightshift-screen"
BUTTONS = ("left", "right", "middle")
ACTIONS = ("click", "double", "right", "middle", "move", "drag", "scroll", "type", "key", "down", "up")
TEXT_LIMIT = 5000


class ScreenError(Exception):
    """The screen can't be read or controlled here; the message says what to install or allow."""


@dataclass
class Shot:
    data: bytes
    mime: str
    width: int           # the picture, in pixels
    height: int
    screen_width: int    # the screen, in the units clicks are given in
    screen_height: int


def fit(width: int, height: int, max_side: int) -> tuple[int, int]:
    """The size of a picture scaled down so that its long side is at most max_side."""
    if max_side <= 0 or max(width, height) <= max_side:
        return width, height
    ratio = max_side / float(max(width, height))
    return max(1, round(width * ratio)), max(1, round(height * ratio))


def image_size(data: bytes) -> tuple[int, int]:
    """Width and height of a PNG, JPEG, GIF or BMP picture from its header; (0, 0) when unknown."""
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
        return struct.unpack(">II", data[16:24])
    if data[:6] in (b"GIF87a", b"GIF89a") and len(data) >= 10:
        return struct.unpack("<HH", data[6:10])
    if data[:2] == b"BM" and len(data) >= 26:
        width, height = struct.unpack("<ii", data[18:26])
        return abs(width), abs(height)
    if data[:2] == b"\xff\xd8":
        i = 2
        while i + 9 < len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            length = struct.unpack(">H", data[i + 2:i + 4])[0]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                height, width = struct.unpack(">HH", data[i + 5:i + 9])
                return width, height
            i += 2 + length
    return 0, 0


def mime_of(data: bytes) -> str:
    if data[:2] == b"\xff\xd8":
        return "image/jpeg"
    if data[:4] == b"\x89PNG":
        return "image/png"
    if data[:2] == b"BM":
        return "image/bmp"
    return "image/png"


# --------------------------------------------------------------------------- key names

# Names people and Claude use for keys → one canonical name.
KEY_ALIASES = {
    "return": "enter", "ret": "enter", "esc": "escape", "del": "delete", "forwarddelete": "delete",
    "bksp": "backspace", "back": "backspace", "pgup": "pageup", "page_up": "pageup", "pgdn": "pagedown",
    "page_down": "pagedown", "arrowleft": "left", "arrowright": "right", "arrowup": "up", "arrowdown": "down",
    "control": "ctrl", "ctl": "ctrl", "option": "alt", "opt": "alt", "command": "cmd", "meta": "cmd",
    "super": "cmd", "win": "cmd", "windows": "cmd", "spacebar": " ", "space": " ", "ins": "insert",
}
MODIFIERS = ("ctrl", "shift", "alt", "cmd")
NAMED_KEYS = ("enter", "escape", "tab", "backspace", "delete", "home", "end", "pageup", "pagedown", "left",
              "right", "up", "down", "insert", " ") + tuple(f"f{i}" for i in range(1, 13))


def parse_combo(combo: str) -> tuple[list[str], str]:
    """“ctrl+shift+t”, “Cmd+C”, “Enter” → (modifiers, key). The key is a named key or a single character."""
    text = (combo or "").strip()
    if not text:
        raise ValueError(tr("No key given"))
    if text == "+":
        return [], "+"
    parts = text.split("+")
    if text.endswith("++"):
        parts = parts[:-2] + ["+"]
    mods: list[str] = []
    key = ""
    for i, raw in enumerate(parts):
        name = raw.strip()
        low = KEY_ALIASES.get(name.lower(), name.lower())
        if not name and raw == " ":
            low = " "
        if i < len(parts) - 1:
            if low not in MODIFIERS:
                raise ValueError(tr("Unknown modifier “{name}” in “{combo}” (use ctrl, shift, alt, cmd)", name=name, combo=combo))
            if low not in mods:
                mods.append(low)
        else:
            key = low if (low in NAMED_KEYS or low in MODIFIERS) else (name if len(name) == 1 else low)
    if key in MODIFIERS:  # a lone modifier press
        return mods, key
    if key not in NAMED_KEYS and len(key) != 1:
        raise ValueError(tr("Unknown key “{key}” (named keys: {keys})", key=key,
                            keys=", ".join(k.strip() or "space" for k in NAMED_KEYS)))
    return mods, key


# --------------------------------------------------------------------------- backends

def _run(args: list[str], timeout: float = TIMEOUT, input_data: bytes | None = None,
         env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(args, input=input_data, capture_output=True, timeout=timeout, env=env)
    except FileNotFoundError:
        raise ScreenError(tr("{tool} is not installed", tool=args[0])) from None
    except subprocess.TimeoutExpired:
        raise ScreenError(tr("{tool} did not finish in {seconds} s", tool=Path(args[0]).name,
                              seconds=f"{timeout:.0f}")) from None


def _check(out: subprocess.CompletedProcess, what: str) -> None:
    if out.returncode != 0:
        detail = (out.stderr or out.stdout or b"").decode("utf-8", "replace").strip()
        raise ScreenError(tr("{what} failed: {detail}", what=what, detail=detail[:500] or f"exit code {out.returncode}"))


class Backend:
    name = "none"

    def probe(self) -> dict[str, Any]:
        return {"ok": False, "backend": self.name, "error": tr("No screen support on this system")}

    def capture(self, max_side: int) -> Shot:
        raise ScreenError(self.probe()["error"])

    def screen_size(self) -> tuple[int, int]:
        raise ScreenError(self.probe()["error"])

    def move(self, x: int, y: int) -> None:
        raise ScreenError(self.probe()["error"])

    def click(self, x: int, y: int, button: str = "left", count: int = 1) -> None:
        raise ScreenError(self.probe()["error"])

    def press(self, x: int, y: int, button: str, down: bool) -> None:
        raise ScreenError(self.probe()["error"])

    def drag(self, x1: int, y1: int, x2: int, y2: int) -> None:
        self.move(x1, y1)
        self.press(x1, y1, "left", True)
        time.sleep(0.05)
        steps = 8
        for i in range(1, steps + 1):
            self.move(x1 + (x2 - x1) * i // steps, y1 + (y2 - y1) * i // steps)
            time.sleep(0.02)
        self.press(x2, y2, "left", False)

    def scroll(self, x: int, y: int, dx: int, dy: int) -> None:
        raise ScreenError(self.probe()["error"])

    def type_text(self, text: str) -> None:
        raise ScreenError(self.probe()["error"])

    def key(self, mods: list[str], key: str) -> None:
        raise ScreenError(self.probe()["error"])


# ---- macOS

MAC_KEYCODES = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11, "q": 12, "w": 13,
    "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25,
    "7": 26, "-": 27, "8": 28, "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35, "enter": 36,
    "l": 37, "j": 38, "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43, "/": 44, "n": 45, "m": 46, ".": 47,
    "tab": 48, " ": 49, "`": 50, "backspace": 51, "escape": 53, "cmd": 55, "shift": 56, "alt": 58, "ctrl": 59,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100, "f9": 101, "f10": 109,
    "f11": 103, "f12": 111, "insert": 114, "home": 115, "pageup": 116, "delete": 117, "end": 119,
    "pagedown": 121, "left": 123, "right": 124, "down": 125, "up": 126,
}
MAC_SHIFTED = {"!": "1", "@": "2", "#": "3", "$": "4", "%": "5", "^": "6", "&": "7", "*": "8", "(": "9", ")": "0",
               "_": "-", "+": "=", "{": "[", "}": "]", "|": "\\", ":": ";", '"': "'", "<": ",", ">": ".", "?": "/",
               "~": "`"}
MAC_FLAGS = {"shift": 0x20000, "ctrl": 0x40000, "alt": 0x80000, "cmd": 0x100000}

# One JavaScript for Automation program for every mouse and key event: CoreGraphics through the ObjC bridge.
MAC_JXA = r"""
ObjC.import('CoreGraphics');
function pt(x, y) { return {x: x, y: y}; }
function mouse(type, x, y, button, clicks) {
  var e = $.CGEventCreateMouseEvent(null, type, pt(x, y), button);
  if (clicks) $.CGEventSetIntegerValueField(e, 1, clicks);
  $.CGEventPost(0, e);
}
function run(argv) {
  var a = JSON.parse(argv[0]);
  var codes = {left: [1, 2, 0], right: [3, 4, 1], middle: [25, 26, 2]};
  if (a.op === 'size') {
    var b = $.CGDisplayBounds($.CGMainDisplayID());
    return JSON.stringify({w: b.size.width, h: b.size.height});
  }
  if (a.op === 'move') { mouse(5, a.x, a.y, 0, 0); return 'ok'; }
  if (a.op === 'press') {
    var c = codes[a.button] || codes.left;
    mouse(a.down ? c[0] : c[1], a.x, a.y, c[2], 1);
    return 'ok';
  }
  if (a.op === 'drag_to') { mouse(6, a.x, a.y, 0, 0); return 'ok'; }
  if (a.op === 'click') {
    var c = codes[a.button] || codes.left;
    mouse(5, a.x, a.y, 0, 0);
    for (var i = 1; i <= a.count; i++) {
      mouse(c[0], a.x, a.y, c[2], i);
      mouse(c[1], a.x, a.y, c[2], i);
    }
    return 'ok';
  }
  if (a.op === 'scroll') {
    mouse(5, a.x, a.y, 0, 0);
    var e = null;
    try { e = $.CGEventCreateScrollWheelEvent2(null, 1, 2, -a.dy, -a.dx, 0); } catch (err) { e = null; }
    if (!e) {
      e = $.CGEventCreate(null);
      $.CGEventSetType(e, 22);
      $.CGEventSetIntegerValueField(e, 11, -a.dy);
      $.CGEventSetIntegerValueField(e, 12, -a.dx);
    }
    $.CGEventPost(0, e);
    return 'ok';
  }
  if (a.op === 'key') {
    for (var j = 0; j < a.codes.length; j++) {
      var k = $.CGEventCreateKeyboardEvent(null, a.codes[j], true);
      $.CGEventSetFlags(k, a.flags);
      $.CGEventPost(0, k);
    }
    for (var m = a.codes.length - 1; m >= 0; m--) {
      var u = $.CGEventCreateKeyboardEvent(null, a.codes[m], false);
      $.CGEventSetFlags(u, m === a.codes.length - 1 ? a.flags : 0);
      $.CGEventPost(0, u);
    }
    return 'ok';
  }
  throw new Error('unknown op ' + a.op);
}
"""


class MacBackend(Backend):
    name = "macos"

    def probe(self) -> dict[str, Any]:
        missing = [t for t in ("screencapture", "osascript", "sips") if not shutil.which(t)]
        if missing:
            return {"ok": False, "backend": self.name, "error": tr("Missing: {tools}", tools=", ".join(missing))}
        return {"ok": True, "backend": self.name,
                "note": tr("Needs the permissions Screen Recording and Accessibility for {python}",
                           python=os.path.realpath(sys.executable))}

    def _jxa(self, payload: dict) -> str:
        out = _run(["osascript", "-l", "JavaScript", "-e", MAC_JXA, json.dumps(payload)])
        if out.returncode != 0:
            detail = out.stderr.decode("utf-8", "replace").strip()
            if "not allowed" in detail.lower() or "accessibility" in detail.lower() or "-1743" in detail:
                raise ScreenError(tr("macOS refused to control the mouse and keyboard: allow it in System Settings → "
                                     "Privacy & Security → Accessibility for {python} ({detail})",
                                     python=os.path.realpath(sys.executable), detail=detail[:200]))
            raise ScreenError(tr("{what} failed: {detail}", what="osascript", detail=detail[:500]))
        return out.stdout.decode("utf-8", "replace").strip()

    def screen_size(self) -> tuple[int, int]:
        size = json.loads(self._jxa({"op": "size"}))
        return int(size["w"]), int(size["h"])

    def capture(self, max_side: int) -> Shot:
        with tempfile.TemporaryDirectory(prefix="nightshift-screen-") as tmp:
            raw, small = os.path.join(tmp, "screen.png"), os.path.join(tmp, "screen.jpg")
            _check(_run(["screencapture", "-x", "-m", "-t", "png", raw]), "screencapture")
            if not os.path.isfile(raw) or os.path.getsize(raw) == 0:
                raise ScreenError(tr("screencapture made no picture: allow Screen Recording in System Settings → "
                                     "Privacy & Security for {python}", python=os.path.realpath(sys.executable)))
            args = ["sips", "-s", "format", "jpeg", "-s", "formatOptions", str(JPEG_QUALITY)]
            if max_side > 0:
                args += ["-Z", str(max_side)]
            out = _run(args + [raw, "--out", small])
            path = small if out.returncode == 0 and os.path.isfile(small) else raw
            data = Path(path).read_bytes()
        width, height = image_size(data)
        try:
            sw, sh = self.screen_size()
        except ScreenError:
            sw, sh = width, height  # no Accessibility yet: the picture still works
        return Shot(data, mime_of(data), width, height, sw, sh)

    def move(self, x: int, y: int) -> None:
        self._jxa({"op": "move", "x": x, "y": y})

    def click(self, x: int, y: int, button: str = "left", count: int = 1) -> None:
        self._jxa({"op": "click", "x": x, "y": y, "button": button, "count": count})

    def press(self, x: int, y: int, button: str, down: bool) -> None:
        self._jxa({"op": "press", "x": x, "y": y, "button": button, "down": down})

    def drag(self, x1: int, y1: int, x2: int, y2: int) -> None:
        self.move(x1, y1)
        self.press(x1, y1, "left", True)
        for i in range(1, 9):
            self._jxa({"op": "drag_to", "x": x1 + (x2 - x1) * i // 8, "y": y1 + (y2 - y1) * i // 8})
        self.press(x2, y2, "left", False)

    def scroll(self, x: int, y: int, dx: int, dy: int) -> None:
        self._jxa({"op": "scroll", "x": x, "y": y, "dx": dx, "dy": dy})

    def key(self, mods: list[str], key: str) -> None:
        flags = 0
        for mod in mods:
            flags |= MAC_FLAGS[mod]
        base = key.lower() if len(key) == 1 else key
        if len(key) == 1 and key in MAC_SHIFTED:
            base = MAC_SHIFTED[key]
            flags |= MAC_FLAGS["shift"]
        elif len(key) == 1 and key.isalpha() and key.isupper():
            flags |= MAC_FLAGS["shift"]
        if base not in MAC_KEYCODES:
            raise ScreenError(tr("No key code for “{key}”: type it as text instead", key=key))
        codes = [MAC_KEYCODES[m] for m in mods] + [MAC_KEYCODES[base]]
        self._jxa({"op": "key", "codes": codes, "flags": flags})

    def type_text(self, text: str) -> None:
        """Through the clipboard (any language and keyboard layout); the text the clipboard had is put back."""
        env = {**os.environ, "LANG": "en_US.UTF-8", "LC_ALL": "en_US.UTF-8"}
        before = _run(["pbpaste"], env=env)
        _check(_run(["pbcopy"], input_data=text.encode("utf-8"), env=env), "pbcopy")
        self.key(["cmd"], "v")
        time.sleep(0.4)
        if before.returncode == 0 and before.stdout:
            _run(["pbcopy"], input_data=before.stdout, env=env)


# ---- Linux (X11)

X_KEYS = {"enter": "Return", "escape": "Escape", "tab": "Tab", "backspace": "BackSpace", "delete": "Delete",
          "home": "Home", "end": "End", "pageup": "Page_Up", "pagedown": "Page_Down", "left": "Left",
          "right": "Right", "up": "Up", "down": "Down", "insert": "Insert", " ": "space", "ctrl": "ctrl",
          "shift": "shift", "alt": "alt", "cmd": "super"}
X_CHARS = {"+": "plus", "-": "minus", "=": "equal", ",": "comma", ".": "period", "/": "slash", "\\": "backslash",
           ";": "semicolon", "'": "apostrophe", "`": "grave", "[": "bracketleft", "]": "bracketright",
           "!": "exclam", "@": "at", "#": "numbersign", "$": "dollar", "%": "percent", "^": "asciicircum",
           "&": "ampersand", "*": "asterisk", "(": "parenleft", ")": "parenright", "_": "underscore",
           "{": "braceleft", "}": "braceright", "|": "bar", ":": "colon", '"': "quotedbl", "<": "less",
           ">": "greater", "?": "question", "~": "asciitilde"}
X_BUTTONS = {"left": "1", "middle": "2", "right": "3"}


class X11Backend(Backend):
    name = "x11"

    def env(self) -> dict[str, str]:
        env = dict(os.environ)
        if not env.get("DISPLAY") and not env.get("WAYLAND_DISPLAY"):
            env["DISPLAY"] = ":0"  # a systemd user service doesn't always get the desktop's variables
        return env

    def _grabbers(self) -> list[str]:
        order = ("import", "magick", "ffmpeg", "scrot", "gnome-screenshot", "spectacle", "grim")
        return [name for name in order if shutil.which(name)]

    def probe(self) -> dict[str, Any]:
        grabbers = self._grabbers()
        problems = []
        if not grabbers:
            problems.append(tr("no screenshot tool (install ImageMagick: sudo apt install imagemagick)"))
        if not shutil.which("xdotool"):
            problems.append(tr("no xdotool for the mouse and keys (sudo apt install xdotool)"))
        wayland = bool(os.environ.get("WAYLAND_DISPLAY")) or os.environ.get("XDG_SESSION_TYPE") == "wayland"
        info: dict[str, Any] = {"ok": not problems, "backend": self.name, "tools": grabbers}
        if problems:
            info["error"] = "; ".join(problems)
        if wayland:
            info["note"] = tr("A Wayland session: xdotool reaches only X11 windows; choose an Xorg session at login")
        return info

    def _xdo(self, *args: str) -> str:
        if not shutil.which("xdotool"):
            raise ScreenError(tr("no xdotool for the mouse and keys (sudo apt install xdotool)"))
        out = _run(["xdotool", *args], env=self.env())
        _check(out, "xdotool")
        return out.stdout.decode("utf-8", "replace")

    def screen_size(self) -> tuple[int, int]:
        parts = self._xdo("getdisplaygeometry").split()
        return int(parts[0]), int(parts[1])

    def _resize(self, path: str, out_path: str, max_side: int) -> str:
        tool = shutil.which("magick") or shutil.which("convert")
        if not tool:
            return path
        args = [tool, path, "-quality", str(JPEG_QUALITY)]
        if max_side > 0:
            args += ["-resize", f"{max_side}x{max_side}>"]
        out = _run(args + [out_path], env=self.env())
        return out_path if out.returncode == 0 and os.path.isfile(out_path) else path

    def capture(self, max_side: int) -> Shot:
        grabbers = self._grabbers()
        if not grabbers:
            raise ScreenError(tr("no screenshot tool (install ImageMagick: sudo apt install imagemagick)"))
        env = self.env()
        errors = []
        with tempfile.TemporaryDirectory(prefix="nightshift-screen-") as tmp:
            raw, small = os.path.join(tmp, "screen.png"), os.path.join(tmp, "screen.jpg")
            for tool in grabbers:
                args = {
                    "import": ["import", "-silent", "-window", "root", raw],
                    "magick": ["magick", "import", "-silent", "-window", "root", raw],
                    "ffmpeg": ["ffmpeg", "-loglevel", "error", "-y", "-f", "x11grab", "-i", env.get("DISPLAY") or ":0",
                               "-frames:v", "1", raw],
                    "scrot": ["scrot", "-o", raw],
                    "gnome-screenshot": ["gnome-screenshot", "-f", raw],
                    "spectacle": ["spectacle", "-b", "-n", "-f", "-o", raw],
                    "grim": ["grim", raw],
                }[tool]
                try:
                    out = _run(args, env=env)
                except ScreenError as exc:
                    errors.append(str(exc))
                    continue
                if out.returncode == 0 and os.path.isfile(raw) and os.path.getsize(raw) > 0:
                    break
                errors.append(f"{tool}: {(out.stderr or b'').decode('utf-8', 'replace').strip()[:200]}")
            else:
                raise ScreenError(tr("Could not take a screenshot: {errors}", errors="; ".join(errors)))
            data = Path(self._resize(raw, small, max_side)).read_bytes()
        width, height = image_size(data)
        try:
            sw, sh = self.screen_size()
        except (ScreenError, ValueError, IndexError):
            sw, sh = width, height
        return Shot(data, mime_of(data), width, height, sw, sh)

    def move(self, x: int, y: int) -> None:
        self._xdo("mousemove", str(x), str(y))

    def click(self, x: int, y: int, button: str = "left", count: int = 1) -> None:
        self._xdo("mousemove", str(x), str(y), "click", "--repeat", str(count), "--delay", "80", X_BUTTONS[button])

    def press(self, x: int, y: int, button: str, down: bool) -> None:
        self._xdo("mousemove", str(x), str(y), "mousedown" if down else "mouseup", X_BUTTONS[button])

    def scroll(self, x: int, y: int, dx: int, dy: int) -> None:
        args = ["mousemove", str(x), str(y)]
        if dy:
            args += ["click", "--repeat", str(abs(dy)), "--delay", "30", "5" if dy > 0 else "4"]
        if dx:
            args += ["click", "--repeat", str(abs(dx)), "--delay", "30", "7" if dx > 0 else "6"]
        self._xdo(*args)

    def type_text(self, text: str) -> None:
        self._xdo("type", "--delay", "12", "--", text)

    def key(self, mods: list[str], key: str) -> None:
        name = X_KEYS.get(key) or X_CHARS.get(key) or (key.upper() if key.startswith("f") and len(key) > 1 else key)
        self._xdo("key", "--", "+".join([X_KEYS[m] for m in mods] + [name]))


# ---- Windows

WIN_VK = {"enter": 0x0D, "escape": 0x1B, "tab": 0x09, "backspace": 0x08, "delete": 0x2E, "home": 0x24,
          "end": 0x23, "pageup": 0x21, "pagedown": 0x22, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
          "insert": 0x2D, " ": 0x20, "ctrl": 0x11, "shift": 0x10, "alt": 0x12, "cmd": 0x5B,
          ";": 0xBA, "=": 0xBB, ",": 0xBC, "-": 0xBD, ".": 0xBE, "/": 0xBF, "`": 0xC0, "[": 0xDB, "\\": 0xDC,
          "]": 0xDD, "'": 0xDE}
WIN_VK.update({f"f{i}": 0x6F + i for i in range(1, 13)})

WIN_PRELUDE = r"""
$ErrorActionPreference = 'Stop'
Add-Type -TypeDefinition @'
using System; using System.Runtime.InteropServices;
public static class NsInput {
  [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
  [DllImport("user32.dll")] public static extern void mouse_event(uint f, int x, int y, int d, IntPtr e);
  [DllImport("user32.dll")] public static extern void keybd_event(byte vk, byte scan, uint f, IntPtr e);
  [DllImport("user32.dll")] public static extern int GetSystemMetrics(int i);
}
'@
[void][NsInput]::SetProcessDPIAware()
$a = ConvertFrom-Json $env:NIGHTSHIFT_SCREEN_ARGS
"""

WIN_SCRIPT = WIN_PRELUDE + r"""
$downs = @{ left = 0x2; right = 0x8; middle = 0x20 }
$ups = @{ left = 0x4; right = 0x10; middle = 0x40 }
switch ($a.op) {
  'size' { Write-Output ("{0} {1}" -f [NsInput]::GetSystemMetrics(0), [NsInput]::GetSystemMetrics(1)) }
  'capture' {
    Add-Type -AssemblyName System.Drawing
    $w = [NsInput]::GetSystemMetrics(0); $h = [NsInput]::GetSystemMetrics(1)
    $bmp = New-Object System.Drawing.Bitmap $w, $h
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.CopyFromScreen(0, 0, 0, 0, $bmp.Size)
    $tw = [int]$a.tw; $th = [int]$a.th
    if ($tw -gt 0 -and ($tw -ne $w -or $th -ne $h)) {
      $small = New-Object System.Drawing.Bitmap $tw, $th
      $g2 = [System.Drawing.Graphics]::FromImage($small)
      $g2.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
      $g2.DrawImage($bmp, 0, 0, $tw, $th)
      $bmp = $small
    }
    $codec = [System.Drawing.Imaging.ImageCodecInfo]::GetImageEncoders() | Where-Object { $_.MimeType -eq 'image/jpeg' }
    $params = New-Object System.Drawing.Imaging.EncoderParameters 1
    $params.Param[0] = New-Object System.Drawing.Imaging.EncoderParameter ([System.Drawing.Imaging.Encoder]::Quality), ([long]$a.q)
    $bmp.Save($a.path, $codec, $params)
    Write-Output ("{0} {1}" -f $w, $h)
  }
  'move' { [void][NsInput]::SetCursorPos($a.x, $a.y) }
  'press' {
    [void][NsInput]::SetCursorPos($a.x, $a.y)
    $flag = if ($a.down) { $downs[$a.button] } else { $ups[$a.button] }
    [NsInput]::mouse_event($flag, 0, 0, 0, [IntPtr]::Zero)
  }
  'click' {
    [void][NsInput]::SetCursorPos($a.x, $a.y)
    for ($i = 0; $i -lt $a.count; $i++) {
      [NsInput]::mouse_event($downs[$a.button], 0, 0, 0, [IntPtr]::Zero)
      [NsInput]::mouse_event($ups[$a.button], 0, 0, 0, [IntPtr]::Zero)
      Start-Sleep -Milliseconds 60
    }
  }
  'scroll' {
    [void][NsInput]::SetCursorPos($a.x, $a.y)
    if ($a.dy) { [NsInput]::mouse_event(0x800, 0, 0, [int](-120 * $a.dy), [IntPtr]::Zero) }
    if ($a.dx) { [NsInput]::mouse_event(0x1000, 0, 0, [int](120 * $a.dx), [IntPtr]::Zero) }
  }
  'key' {
    foreach ($vk in $a.codes) { [NsInput]::keybd_event([byte]$vk, 0, 0, [IntPtr]::Zero) }
    [array]::Reverse($a.codes)
    foreach ($vk in $a.codes) { [NsInput]::keybd_event([byte]$vk, 0, 2, [IntPtr]::Zero) }
  }
  'type' {
    Add-Type -AssemblyName System.Windows.Forms
    $escaped = [regex]::Replace($a.text, '[+^%~(){}\[\]]', '{$0}')
    $escaped = $escaped -replace "`r?`n", '{ENTER}'
    [System.Windows.Forms.SendKeys]::SendWait($escaped)
  }
}
"""


class WindowsBackend(Backend):
    name = "windows"

    def probe(self) -> dict[str, Any]:
        if not shutil.which("powershell") and not shutil.which("pwsh"):
            return {"ok": False, "backend": self.name, "error": tr("PowerShell is not found")}
        return {"ok": True, "backend": self.name}

    def _ps(self, payload: dict) -> str:
        shell = shutil.which("powershell") or shutil.which("pwsh") or "powershell"
        env = {**os.environ, "NIGHTSHIFT_SCREEN_ARGS": json.dumps(payload)}
        encoded = base64.b64encode(WIN_SCRIPT.encode("utf-16-le")).decode("ascii")
        out = _run([shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded],
                   env=env, timeout=60)
        _check(out, "PowerShell")
        return out.stdout.decode("utf-8", "replace").strip()

    def screen_size(self) -> tuple[int, int]:
        parts = self._ps({"op": "size"}).split()
        return int(parts[-2]), int(parts[-1])

    def capture(self, max_side: int) -> Shot:
        sw, sh = self.screen_size()
        tw, th = fit(sw, sh, max_side)
        with tempfile.TemporaryDirectory(prefix="nightshift-screen-") as tmp:
            path = os.path.join(tmp, "screen.jpg")
            self._ps({"op": "capture", "path": path, "tw": tw, "th": th, "q": JPEG_QUALITY})
            data = Path(path).read_bytes()
        width, height = image_size(data)
        return Shot(data, mime_of(data), width or tw, height or th, sw, sh)

    def move(self, x: int, y: int) -> None:
        self._ps({"op": "move", "x": x, "y": y})

    def click(self, x: int, y: int, button: str = "left", count: int = 1) -> None:
        self._ps({"op": "click", "x": x, "y": y, "button": button, "count": count})

    def press(self, x: int, y: int, button: str, down: bool) -> None:
        self._ps({"op": "press", "x": x, "y": y, "button": button, "down": down})

    def scroll(self, x: int, y: int, dx: int, dy: int) -> None:
        self._ps({"op": "scroll", "x": x, "y": y, "dx": dx, "dy": dy})

    def type_text(self, text: str) -> None:
        self._ps({"op": "type", "text": text})

    def key(self, mods: list[str], key: str) -> None:
        if len(key) == 1 and (key.isalnum() and key.isascii()):
            code = ord(key.upper())
        elif key in WIN_VK:
            code = WIN_VK[key]
        else:
            raise ScreenError(tr("No key code for “{key}”: type it as text instead", key=key))
        extra = [WIN_VK["shift"]] if len(key) == 1 and key.isalpha() and key.isupper() and "shift" not in mods else []
        self._ps({"op": "key", "codes": [WIN_VK[m] for m in mods] + extra + [code]})


# ---- a fake screen for the tests (NIGHTSHIFT_SCREEN_BACKEND=fake)

FAKE_PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00@\x00\x00\x00$\x08\x02\x00\x00\x00"
            b"\x00\x00\x00\x00\x00\x00\x00\x00IEND\xaeB`\x82")  # a 64×36 header: enough for image_size


class FakeBackend(Backend):
    """Records what it is asked to do (one JSON line per action in NIGHTSHIFT_SCREEN_FAKE_LOG)."""
    name = "fake"
    size = (1600, 900)

    def probe(self) -> dict[str, Any]:
        return {"ok": True, "backend": self.name}

    def _log(self, **entry: Any) -> None:
        path = os.environ.get("NIGHTSHIFT_SCREEN_FAKE_LOG")
        if path:
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry) + "\n")

    def screen_size(self) -> tuple[int, int]:
        return self.size

    def capture(self, max_side: int) -> Shot:
        self._log(op="capture", max_side=max_side)
        width, height = fit(self.size[0], self.size[1], max_side)
        data = FAKE_PNG[:16] + struct.pack(">II", width, height) + FAKE_PNG[24:]
        return Shot(data, "image/png", width, height, *self.size)

    def move(self, x: int, y: int) -> None:
        self._log(op="move", x=x, y=y)

    def click(self, x: int, y: int, button: str = "left", count: int = 1) -> None:
        self._log(op="click", x=x, y=y, button=button, count=count)

    def press(self, x: int, y: int, button: str, down: bool) -> None:
        self._log(op="press", x=x, y=y, button=button, down=down)

    def drag(self, x1: int, y1: int, x2: int, y2: int) -> None:
        self._log(op="drag", x1=x1, y1=y1, x2=x2, y2=y2)

    def scroll(self, x: int, y: int, dx: int, dy: int) -> None:
        self._log(op="scroll", x=x, y=y, dx=dx, dy=dy)

    def type_text(self, text: str) -> None:
        self._log(op="type", text=text)

    def key(self, mods: list[str], key: str) -> None:
        self._log(op="key", mods=mods, key=key)


_BACKEND: Backend | None = None
_LOCK = threading.Lock()   # one action at a time: a click must not land in the middle of a typed word


def backend() -> Backend:
    global _BACKEND
    forced = os.environ.get("NIGHTSHIFT_SCREEN_BACKEND", "").strip().lower()
    if forced == "fake":
        return FakeBackend()
    if _BACKEND is None:
        if sys.platform == "darwin":
            _BACKEND = MacBackend()
        elif os.name == "nt":
            _BACKEND = WindowsBackend()
        elif sys.platform.startswith(("linux", "freebsd", "openbsd")):
            _BACKEND = X11Backend()
        else:
            _BACKEND = Backend()
    return _BACKEND


def probe() -> dict[str, Any]:
    try:
        return backend().probe()
    except Exception as exc:  # noqa: BLE001 - a probe never breaks the agent's hello
        return {"ok": False, "backend": "?", "error": str(exc)[:300]}


def capture(max_side: int = MAX_SIDE) -> Shot:
    with _LOCK:
        return backend().capture(max(0, int(max_side)))


def _clamp(value: float, limit: int) -> int:
    return int(max(0, min(limit - 1 if limit > 0 else 0, round(value))))


def perform(action: dict, to_screen: Callable[[float, float], tuple[int, int]]) -> None:
    """One action of the mouse or the keyboard. to_screen turns the action's coordinates into the screen's."""
    kind = str(action.get("action") or "")
    if kind not in ACTIONS:
        raise ValueError(tr("Unknown action “{action}”", action=kind))
    impl = backend()

    def point(xk: str = "x", yk: str = "y") -> tuple[int, int]:
        try:
            return to_screen(float(action[xk]), float(action[yk]))
        except (KeyError, TypeError, ValueError):
            raise ValueError(tr("The action “{action}” needs a point on the screen", action=kind)) from None

    with _LOCK:
        if kind in ("click", "double", "right", "middle"):
            x, y = point()
            button = {"right": "right", "middle": "middle"}.get(kind, str(action.get("button") or "left"))
            if button not in BUTTONS:
                raise ValueError(tr("Unknown button “{button}”", button=button))
            count = 2 if kind == "double" else max(1, min(3, int(action.get("count") or 1)))
            impl.click(x, y, button, count)
        elif kind == "move":
            impl.move(*point())
        elif kind in ("down", "up"):
            x, y = point()
            button = str(action.get("button") or "left")
            if button not in BUTTONS:
                raise ValueError(tr("Unknown button “{button}”", button=button))
            impl.press(x, y, button, kind == "down")
        elif kind == "drag":
            x1, y1 = point()
            x2, y2 = point("x2", "y2")
            impl.drag(x1, y1, x2, y2)
        elif kind == "scroll":
            x, y = point()
            dx = max(-50, min(50, int(action.get("dx") or 0)))
            dy = max(-50, min(50, int(action.get("dy") or 0)))
            if dx or dy:
                impl.scroll(x, y, dx, dy)
        elif kind == "type":
            text = str(action.get("text") or "")
            if len(text) > TEXT_LIMIT:
                raise ValueError(tr("The text is longer than {n} characters", n=TEXT_LIMIT))
            if text:
                impl.type_text(text)
        elif kind == "key":
            combos = action.get("keys") or action.get("key") or ""
            for combo in ([combos] if isinstance(combos, str) else list(combos))[:20]:
                mods, key = parse_combo(str(combo))
                impl.key(mods, key)
                time.sleep(0.03)


def by_fraction(size: tuple[int, int]) -> Callable[[float, float], tuple[int, int]]:
    """Coordinates as fractions of the screen (0…1), as the web interface sends them."""
    width, height = size
    return lambda fx, fy: (_clamp(max(0.0, min(1.0, fx)) * width, width), _clamp(max(0.0, min(1.0, fy)) * height, height))


def by_picture(picture: tuple[int, int], screen: tuple[int, int]) -> Callable[[float, float], tuple[int, int]]:
    """Coordinates in a screenshot's pixels, as Claude reads them off the picture."""
    pw, ph = picture
    sw, sh = screen
    return lambda x, y: (_clamp(x * sw / max(1, pw), sw), _clamp(y * sh / max(1, ph), sh))


# --------------------------------------------------------------------------- the MCP server for Claude

PROTOCOL = "2025-06-18"

MCP_TOOLS: list[dict[str, Any]] = [
    {"name": "screenshot",
     "description": "Take a screenshot of this computer's main screen. Coordinates for the other tools are pixels "
                    "of the latest screenshot (the picture is scaled down; the tools scale back). Take a new one "
                    "after every action to see its effect.",
     "inputSchema": {"type": "object", "properties": {
         "max_side": {"type": "integer", "description": f"long side of the picture in pixels (default {MAX_SIDE})",
                      "minimum": 200, "maximum": 2560}}}},
    {"name": "click",
     "description": "Click at a point of the latest screenshot (left button by default; count 2 is a double-click).",
     "inputSchema": {"type": "object", "required": ["x", "y"], "properties": {
         "x": {"type": "number"}, "y": {"type": "number"},
         "button": {"type": "string", "enum": list(BUTTONS)},
         "count": {"type": "integer", "minimum": 1, "maximum": 3}}}},
    {"name": "move_mouse", "description": "Move the mouse pointer to a point of the latest screenshot (hover).",
     "inputSchema": {"type": "object", "required": ["x", "y"], "properties": {
         "x": {"type": "number"}, "y": {"type": "number"}}}},
    {"name": "drag", "description": "Press the left button at (x, y), move to (x2, y2) and release.",
     "inputSchema": {"type": "object", "required": ["x", "y", "x2", "y2"], "properties": {
         "x": {"type": "number"}, "y": {"type": "number"}, "x2": {"type": "number"}, "y2": {"type": "number"}}}},
    {"name": "mouse_button", "description": "Press or release a mouse button at a point (for holding a button).",
     "inputSchema": {"type": "object", "required": ["x", "y", "state"], "properties": {
         "x": {"type": "number"}, "y": {"type": "number"}, "state": {"type": "string", "enum": ["down", "up"]},
         "button": {"type": "string", "enum": list(BUTTONS)}}}},
    {"name": "scroll",
     "description": "Scroll at a point: dy > 0 scrolls down, dy < 0 up, dx > 0 right, dx < 0 left (in wheel clicks).",
     "inputSchema": {"type": "object", "required": ["x", "y"], "properties": {
         "x": {"type": "number"}, "y": {"type": "number"}, "dx": {"type": "integer"}, "dy": {"type": "integer"}}}},
    {"name": "type_text",
     "description": "Type text into the focused field (any language). On macOS it is pasted through the clipboard.",
     "inputSchema": {"type": "object", "required": ["text"], "properties": {"text": {"type": "string"}}}},
    {"name": "key",
     "description": "Press a key or a shortcut: “enter”, “escape”, “tab”, “backspace”, “delete”, arrows "
                    "(“left”…), “pageup”, “home”, “f5”, a character, or a combination such as “ctrl+s”, "
                    "“cmd+shift+t”, “alt+f4”. Several in order: a list.",
     "inputSchema": {"type": "object", "required": ["keys"], "properties": {
         "keys": {"anyOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}]}}}},
    {"name": "wait", "description": "Wait a number of seconds (up to 30), e.g. for an app to start.",
     "inputSchema": {"type": "object", "required": ["seconds"], "properties": {
         "seconds": {"type": "number", "minimum": 0, "maximum": 30}}}},
]


class McpServer:
    """The tools above over MCP's stdio transport (JSON-RPC, one message per line)."""

    def __init__(self) -> None:
        self.picture: tuple[int, int] | None = None
        self.screen: tuple[int, int] | None = None

    def to_screen(self) -> Callable[[float, float], tuple[int, int]]:
        if self.picture is None or self.screen is None:
            screen = backend().screen_size()
            return by_picture(fit(screen[0], screen[1], MAX_SIDE), screen)
        return by_picture(self.picture, self.screen)

    def call(self, name: str, args: dict) -> list[dict]:
        if name == "screenshot":
            shot = capture(int(args.get("max_side") or MAX_SIDE))
            self.picture, self.screen = (shot.width, shot.height), (shot.screen_width, shot.screen_height)
            return [{"type": "image", "data": base64.b64encode(shot.data).decode("ascii"), "mimeType": shot.mime},
                    {"type": "text", "text": f"Screenshot {shot.width}×{shot.height} px (screen "
                                             f"{shot.screen_width}×{shot.screen_height})."}]
        if name == "wait":
            time.sleep(max(0.0, min(30.0, float(args.get("seconds") or 0))))
            return [{"type": "text", "text": "done"}]
        action = {"click": "click", "move_mouse": "move", "drag": "drag", "scroll": "scroll",
                  "type_text": "type", "key": "key"}.get(name)
        if name == "mouse_button":
            action = "down" if args.get("state") == "down" else "up"
        if action is None:
            raise ValueError(f"unknown tool {name}")
        perform({**args, "action": action}, self.to_screen())
        return [{"type": "text", "text": "done"}]

    def handle(self, message: dict) -> dict | None:
        method, msg_id = message.get("method"), message.get("id")
        if msg_id is None:
            return None  # a notification (initialized, cancelled): nothing to answer
        if method == "initialize":
            version = (message.get("params") or {}).get("protocolVersion") or PROTOCOL
            result: Any = {"protocolVersion": version, "capabilities": {"tools": {}},
                           "serverInfo": {"name": MCP_NAME, "version": "1"}}
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": MCP_TOOLS}
        elif method == "tools/call":
            params = message.get("params") or {}
            try:
                result = {"content": self.call(str(params.get("name")), dict(params.get("arguments") or {}))}
            except (ScreenError, ValueError, OSError) as exc:
                result = {"content": [{"type": "text", "text": f"Error: {exc}"}], "isError": True}
        else:
            return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32601, "message": f"no method {method}"}}
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def mcp_main(stdin=None, stdout=None) -> None:
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    server = McpServer()
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if not isinstance(message, dict):
            continue
        try:
            answer = server.handle(message)
        except Exception as exc:  # noqa: BLE001 - one bad call must not end the server
            answer = {"jsonrpc": "2.0", "id": message.get("id"), "error": {"code": -32603, "message": str(exc)[:500]}}
        if answer is not None:
            stdout.write(json.dumps(answer) + "\n")
            stdout.flush()


# The desktop session's variables: Claude Code may start MCP servers with a trimmed environment.
DESKTOP_VARS = ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "XDG_RUNTIME_DIR", "XDG_SESSION_TYPE",
                "DBUS_SESSION_BUS_ADDRESS")


def mcp_config(python: str, code_path: str) -> dict:
    """The --mcp-config for claude: this module's MCP server, run by the agent's own Python."""
    code = f"import sys; sys.path.insert(0, {code_path!r}); from app.screen import mcp_main; mcp_main()"
    env = {k: v for k, v in os.environ.items() if k.startswith("NIGHTSHIFT_SCREEN_") or k in DESKTOP_VARS}
    entry: dict[str, Any] = {"type": "stdio", "command": python, "args": ["-c", code]}
    if env:
        entry["env"] = env
    return {"mcpServers": {MCP_NAME: entry}}
