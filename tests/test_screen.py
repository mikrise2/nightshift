"""The screen of a device: screenshots and the mouse and keyboard, for the web interface and for Claude (MCP)."""
import io
import json
import struct
import subprocess
import sys
import time
from pathlib import Path

import pytest

from app import screen
from conftest import argv_calls
from test_devices import live, project_with_origin, start_agent, wait_status  # noqa: F401 - the live fixture


@pytest.fixture
def fake_screen(tmp_path, monkeypatch):
    log = tmp_path / "screen.log"
    monkeypatch.setenv("NIGHTSHIFT_SCREEN_BACKEND", "fake")
    monkeypatch.setenv("NIGHTSHIFT_SCREEN_FAKE_LOG", str(log))

    def actions():
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    return actions


def test_key_combinations():
    assert screen.parse_combo("ctrl+shift+t") == (["ctrl", "shift"], "t")
    assert screen.parse_combo("Cmd+C") == (["cmd"], "C")
    assert screen.parse_combo("Return") == ([], "enter")
    assert screen.parse_combo("esc") == ([], "escape")
    assert screen.parse_combo("ctrl++") == (["ctrl"], "+")
    assert screen.parse_combo("+") == ([], "+")
    assert screen.parse_combo("alt+F4") == (["alt"], "f4")
    assert screen.parse_combo("ctrl+space") == (["ctrl"], " ")
    assert screen.parse_combo("ArrowLeft") == ([], "left")
    assert screen.parse_combo("\u0436") == ([], "\u0436")
    for bad in ("", "hyper+x", "ctrl+banana"):
        with pytest.raises(ValueError):
            screen.parse_combo(bad)


def test_picture_sizes_and_coordinates():
    assert screen.fit(2880, 1800, 1280) == (1280, 800)
    assert screen.fit(800, 600, 1280) == (800, 600)
    png = screen.FAKE_PNG[:16] + struct.pack(">II", 300, 200) + screen.FAKE_PNG[24:]
    assert screen.image_size(png) == (300, 200)
    jpeg = b"\xff\xd8\xff\xe0\x00\x04ab\xff\xc0\x00\x11\x08\x01\x2c\x02\x58\x03"
    assert screen.image_size(jpeg) == (600, 300)
    assert screen.image_size(b"nope") == (0, 0)
    # a Retina Mac: the picture is 1280×800, the screen 1440×900 points
    assert screen.by_picture((1280, 800), (1440, 900))(640, 400) == (720, 450)
    assert screen.by_fraction((1920, 1080))(0.5, 1.0) == (960, 1079)


def test_backends_build_their_commands(monkeypatch):
    calls = []
    x11 = screen.X11Backend()
    monkeypatch.setattr(x11, "_xdo", lambda *args: calls.append(args) or "")
    x11.key(["ctrl", "shift"], "t")
    x11.key([], "enter")
    x11.key(["cmd"], "!")
    x11.click(10, 20, "right", 2)
    x11.scroll(5, 5, 0, -3)
    assert calls == [("key", "--", "ctrl+shift+t"), ("key", "--", "Return"), ("key", "--", "super+exclam"),
                     ("mousemove", "10", "20", "click", "--repeat", "2", "--delay", "80", "3"),
                     ("mousemove", "5", "5", "click", "--repeat", "3", "--delay", "30", "4")]

    sent = []
    mac = screen.MacBackend()
    monkeypatch.setattr(mac, "_jxa", lambda payload: sent.append(payload) or "ok")
    mac.key(["cmd"], "c")
    mac.key([], "?")
    assert sent[0] == {"op": "key", "codes": [55, 8], "flags": 0x100000}
    assert sent[1] == {"op": "key", "codes": [44], "flags": 0x20000}  # shift + /
    with pytest.raises(screen.ScreenError):
        mac.key([], "\u0436")

    payloads = []
    win = screen.WindowsBackend()
    monkeypatch.setattr(win, "_ps", lambda payload: payloads.append(payload) or "")
    win.key(["ctrl"], "s")
    win.key(["alt"], "f4")
    assert payloads == [{"op": "key", "codes": [0x11, ord("S")]}, {"op": "key", "codes": [0x12, 0x73]}]


def test_mcp_server_in_process(fake_screen):
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "screenshot", "arguments": {"max_side": 800}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "click", "arguments": {"x": 400, "y": 225}}},
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "key", "arguments": {"keys": ["ctrl+s", "enter"]}}},
        {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "key", "arguments": {"keys": "hyper+q"}}},
        {"jsonrpc": "2.0", "id": 7, "method": "nope"},
    ]
    out = io.StringIO()
    screen.mcp_main(io.StringIO("\n".join(json.dumps(r) for r in requests) + "\n"), out)
    answers = {a["id"]: a for a in map(json.loads, out.getvalue().splitlines())}
    assert set(answers) == {1, 2, 3, 4, 5, 6, 7}  # no answer to the notification
    assert answers[1]["result"]["protocolVersion"] == "2025-03-26"
    names = {t["name"] for t in answers[2]["result"]["tools"]}
    assert {"screenshot", "click", "type_text", "key", "scroll", "drag"} <= names
    picture = answers[3]["result"]["content"]
    assert picture[0]["type"] == "image" and picture[0]["mimeType"] == "image/png" and "800×450" in picture[1]["text"]
    assert answers[6]["result"]["isError"] and "hyper" in answers[6]["result"]["content"][0]["text"]
    assert answers[7]["error"]["code"] == -32601
    # the click on the 800×450 picture lands in the middle of the 1600×900 screen
    assert fake_screen()[1:] == [{"op": "click", "x": 800, "y": 450, "button": "left", "count": 1},
                                 {"op": "key", "mods": ["ctrl"], "key": "s"}, {"op": "key", "mods": [], "key": "enter"}]


def test_mcp_server_runs_as_claude_starts_it(fake_screen, tmp_path):
    """The command from --mcp-config works from any folder (Claude starts it in the project)."""
    from app.agent import code_path

    entry = screen.mcp_config(sys.executable, code_path())["mcpServers"][screen.MCP_NAME]
    assert entry["env"]["NIGHTSHIFT_SCREEN_BACKEND"] == "fake"
    messages = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "type_text", "arguments": {"text": "\u041f\u0440\u0438\u0432\u0435\u0442"}}}]
    out = subprocess.run([entry["command"], "-I", *entry["args"]], input="\n".join(map(json.dumps, messages)) + "\n",
                         capture_output=True, text=True, cwd=str(tmp_path), env=entry["env"], timeout=60)
    assert out.returncode == 0, out.stderr
    answers = [json.loads(line) for line in out.stdout.splitlines()]
    assert answers[1]["result"]["content"][0]["text"] == "done"
    assert fake_screen() == [{"op": "type", "text": "\u041f\u0440\u0438\u0432\u0435\u0442"}]


def test_command_carries_the_mcp_config():
    from app import claude_cli

    spec = claude_cli.RunSpec(prompt="hi", mcp_configs=["/tmp/screen.json"], allowed_tools=["mcp__nightshift-screen"])
    args, _ = claude_cli.build_command("claude", spec, None)
    assert args[args.index("--mcp-config") + 1] == "/tmp/screen.json"
    assert args.index("--mcp-config") < args.index("--allowedTools")


def wait_online(client, timeout=10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        devices = client.get("/api/devices").json()["devices"]
        if devices and devices[0]["online"]:
            return devices[0]
        time.sleep(0.1)
    raise AssertionError("the device did not come online")


def test_web_interface_sees_and_controls_the_screen(live, env, fake_screen):
    client = live["client"]
    device = client.post("/api/devices", json={"name": "MacBook"}).json()
    base = f"/api/devices/{device['id']}"
    # off by default: nothing is asked from the device
    assert client.get(f"{base}/screen").status_code == 403
    assert client.post(f"{base}/input", json={"action": "click", "x": 0.5, "y": 0.5}).status_code == 403
    assert client.patch(base, json={"screen": True}).status_code == 200
    # on, but the device is not connected
    r = client.get(f"{base}/screen")
    assert r.status_code == 409 and "MacBook" in r.json()["detail"]

    agent = start_agent(live["base"], device["token"], env["tmp"] / "laptop")
    try:
        info = wait_online(client)
        assert info["screen"] and info["name"] == "MacBook"
        assert info["info"]["screen"]["ok"] and info["info"]["screen"]["backend"] == "fake"
        r = client.get(f"{base}/screen", params={"max_side": 800})
        assert r.status_code == 200 and r.headers["content-type"] == "image/png"
        assert screen.image_size(r.content) == (800, 450)
        assert r.headers["cache-control"] == "no-store"

        for action in ({"action": "click", "x": 0.25, "y": 0.5}, {"action": "double", "x": 1, "y": 0},
                       {"action": "scroll", "x": 0.5, "y": 0.5, "dy": 3},
                       {"action": "drag", "x": 0, "y": 0, "x2": 0.5, "y2": 0.5},
                       {"action": "type", "text": "hello"}, {"action": "key", "keys": "cmd+tab"}):
            r = client.post(f"{base}/input", json=action)
            assert r.status_code == 200, r.text
        assert fake_screen()[1:] == [
            {"op": "click", "x": 400, "y": 450, "button": "left", "count": 1},
            {"op": "click", "x": 1599, "y": 0, "button": "left", "count": 2},
            {"op": "scroll", "x": 800, "y": 450, "dx": 0, "dy": 3},
            {"op": "drag", "x1": 0, "y1": 0, "x2": 800, "y2": 450},
            {"op": "type", "text": "hello"},
            {"op": "key", "mods": ["cmd"], "key": "tab"}]
        # the device's errors come back readable
        r = client.post(f"{base}/input", json={"action": "key", "keys": "hyper+x"})
        assert r.status_code == 400 and "hyper" in r.json()["detail"]
        assert client.post(f"{base}/input", json={"action": "click", "x": 2, "y": 0}).status_code == 422
        # renaming keeps working with the same endpoint
        assert client.patch(base, json={"name": "Mac"}).status_code == 200
        assert client.get("/api/devices").json()["devices"][0]["screen"]
        assert client.patch(base, json={"screen": False}).status_code == 200
        assert client.get(f"{base}/screen").status_code == 403
    finally:
        agent.stop.set()


def test_claude_gets_the_screen_tools_on_a_device_that_allows_it(live, env, fake_screen):
    client = live["client"]
    project_id, _bare = project_with_origin(env, client)
    device = client.post("/api/devices", json={"name": "MacBook"}).json()
    laptop = env["tmp"] / "laptop"
    agent = start_agent(live["base"], device["token"], laptop)
    try:
        def run_task(prompt):
            r = client.post(f"/api/projects/{project_id}/tasks",
                            json={"prompt": prompt, "queue": True, "device_id": device["id"]})
            task_id = r.json()["id"]
            data = wait_status(client, task_id, {"done", "failed"})
            assert data["task"]["status"] == "done", data
            calls = [c for c in argv_calls(env) if "-p" in c["argv"] and "connectivity probe" not in json.dumps(c)]
            return calls[-1]["argv"], data

        argv, _ = run_task("Without the screen TURNS:1")
        assert "--mcp-config" not in argv and "mcp__nightshift-screen" not in argv

        assert client.patch(f"/api/devices/{device['id']}", json={"screen": True}).status_code == 200
        argv, data = run_task("With the screen TURNS:1")
        config = Path(argv[argv.index("--mcp-config") + 1])
        assert config.parent == laptop / ".nightshift" / "tmp" and not config.exists()  # removed after the run
        allowed = argv[argv.index("--allowedTools") + 1:]
        assert "mcp__nightshift-screen" in allowed
        prompt = argv[argv.index("--append-system-prompt") + 1]
        assert "mcp__nightshift-screen__" in prompt
        entries = client.get(f"/api/runs/{data['runs'][0]['id']}/log").json()["entries"]
        assert any(e["k"] == "raw" and "screen of this computer" in e["text"] for e in entries)
    finally:
        agent.stop.set()
