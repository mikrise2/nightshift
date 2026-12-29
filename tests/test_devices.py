"""Devices: a computer runs queued tasks through the Nightshift agent (app/agent.py)."""
import json
import os
import socket
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path

import httpx
import pytest

from conftest import FAKE, argv_calls, make_repo


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def live(env):
    """The app on a real port: the agent talks to it over HTTP the way it does over the internet."""
    import uvicorn

    from app.main import create_app

    app = create_app(env["cfg"])
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="on", timeout_graceful_shutdown=2))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 20
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    base = f"http://127.0.0.1:{port}"
    client = httpx.Client(base_url=base, headers={"X-Nightshift": "1"}, timeout=30)
    assert client.post("/api/login", json={"password": "secret-pass"}).status_code == 200
    yield {"client": client, "base": base, "app": app}
    client.close()
    server.should_exit = True
    thread.join(15)


def wait_status(client, task_id, statuses, timeout=40.0):
    deadline = time.time() + timeout
    data = None
    while time.time() < deadline:
        data = client.get(f"/api/tasks/{task_id}").json()
        if data["task"]["status"] in statuses:
            return data
        time.sleep(0.2)
    raise AssertionError(f"task {task_id}: {json.dumps(data, ensure_ascii=False)[:3000]}")


def git(path, *args):
    return subprocess.run(["git", "-C", str(path), *args], capture_output=True, text=True).stdout.strip()


def start_agent(base, token, root):
    from app.agent import Agent, Api

    agent = Agent(Api(base, token), Path(root), claude_bin=FAKE)
    thread = threading.Thread(target=agent.loop, daemon=True)
    thread.start()
    return agent


def project_with_origin(env, client, name="game"):
    """A project whose server folder is a clone of a bare repository the device can clone too."""
    source = make_repo(env["tmp"] / "source")
    bare = env["tmp"] / "origin.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(source), str(bare)], check=True)
    folder = env["projects"] / name
    subprocess.run(["git", "clone", "-q", str(bare), str(folder)], check=True)
    r = client.post("/api/projects", json={"name": name, "path": str(folder)})
    assert r.status_code == 200, r.text
    return r.json()["id"], bare


def test_task_runs_on_a_device(live, env):
    client = live["client"]
    project_id, bare = project_with_origin(env, client)
    device = client.post("/api/devices", json={"name": "MacBook"}).json()
    assert device["token"].startswith("nsd_")
    assert client.put(f"/api/projects/{project_id}/env", json={"text": "SECRET=42\n"}).status_code == 200
    r = client.patch(f"/api/projects/{project_id}", json={"config": {"device_id": device["id"]}})
    assert r.status_code == 200, r.text

    laptop = env["tmp"] / "laptop"
    agent = start_agent(live["base"], device["token"], laptop)
    try:
        r = client.post(f"/api/projects/{project_id}/tasks",
                        json={"prompt": "Write notes WRITE:notes.md TURNS:2", "title": "Notes", "queue": True})
        task_id = r.json()["id"]
        data = wait_status(client, task_id, {"done", "failed"})
        assert data["task"]["status"] == "done", data
        assert data["task"]["device_name"] == "MacBook" and data["device"]["online"]
        run = data["runs"][0]
        assert run["device_name"] == "MacBook" and run["status"] == "success" and run["num_turns"] == 2
        assert [c["path"] for c in run["changes"]] == ["notes.md"] and run["changes"][0]["committed"]

        # it ran in the device's own copy, cloned from the project's git address
        work = laptop / "game"
        calls = [c for c in argv_calls(env) if "-p" in c["argv"] and "connectivity probe" not in json.dumps(c)]
        assert calls[-1]["cwd"] == str(work)
        assert (work / "notes.md").is_file()
        # the environment kept on the server is there, and never in git
        assert (work / ".env").read_text() == "SECRET=42\n"
        assert ".env" not in git(work, "ls-files")
        # the auto-commit was pushed, so the server and other devices get it
        assert git(bare, "log", "-1", "--format=%s") == "Notes"
        assert "Nightshift task #" in git(bare, "log", "-1", "--format=%b")
        # the server's clean copy is brought up to the push (the Artifacts tab sees the file)
        server_copy = env["projects"] / "game"
        deadline = time.time() + 20
        while not (server_copy / "notes.md").is_file() and time.time() < deadline:
            time.sleep(0.1)
        assert (server_copy / "notes.md").is_file()

        # the log is on the site as for a run on the server
        entries = client.get(f"/api/runs/{run['id']}/log").json()["entries"]
        kinds = [e["k"] for e in entries]
        assert "init" in kinds and [k for k in kinds if k != "raw"][-1] == "result"
        assert any(e["k"] == "raw" and "cloning" in e["text"] for e in entries)

        devices = client.get("/api/devices").json()["devices"]
        assert devices[0]["online"] and devices[0]["root"] == str(laptop) and not devices[0]["outdated"]

        # a follow-up goes on in the same session on the device
        r = client.post(f"/api/tasks/{task_id}/followup", json={"prompt": "One more WRITE:more.md TURNS:1"})
        assert r.status_code == 200, r.text
        data = wait_status(client, task_id, {"done", "failed"})
        assert data["task"]["status"] == "done", data
        follow = [c for c in argv_calls(env) if "--resume" in c["argv"]]
        assert follow and follow[-1]["cwd"] == str(work)
        assert git(bare, "log", "-1", "--format=%s") == "Notes"  # the same task title
        assert (work / "more.md").is_file()
    finally:
        agent.stop.set()


def test_project_files_are_read_from_its_device(live, env):
    """A project that lives on a laptop (the server has an empty folder): the Artifacts tab asks the agent."""
    client = live["client"]
    r = client.post("/api/projects", json={"name": "game", "path": str(env["projects"] / "game"), "create": True})
    assert r.status_code == 200, r.text
    project_id = r.json()["id"]
    device = client.post("/api/devices", json={"name": "MacBook"}).json()
    client.patch(f"/api/projects/{project_id}", json={"config": {"device_id": device["id"]}})
    base = f"/api/projects/{project_id}"

    # the device is not connected: a clear error, and the pictures tab is just empty
    r = client.get(f"{base}/tree")
    assert r.status_code == 409 and "MacBook" in r.json()["detail"]
    gal = client.get(f"{base}/gallery").json()
    assert gal["total"] == 0 and "MacBook" in gal["error"] and gal["source"]["kind"] == "device"

    laptop = env["tmp"] / "laptop"
    work = make_repo(laptop / "game")
    (work / "art").mkdir()
    picture = b"\x89PNG\r\n\x1a\n" + b"\0" * 64
    (work / "art" / "hero.png").write_bytes(picture)
    (work / ".godot").mkdir()
    (work / ".godot" / "cache.png").write_bytes(picture)
    (work / "README.md").write_text("# demo\nchanged on the laptop\n")
    agent = start_agent(live["base"], device["token"], laptop)
    try:
        deadline = time.time() + 10
        while not client.get("/api/devices").json()["devices"][0]["online"] and time.time() < deadline:
            time.sleep(0.1)
        listing = client.get(f"{base}/tree").json()
        assert listing["source"]["kind"] == "device" and listing["source"]["device_name"] == "MacBook"
        assert {e["name"] for e in listing["entries"]} == {"art", ".godot", "README.md"}
        assert [e["name"] for e in client.get(f"{base}/tree", params={"path": "art"}).json()["entries"]] == ["hero.png"]
        assert client.get(f"{base}/tree", params={"path": "../.."}).status_code == 400

        info = client.get(f"{base}/file", params={"path": "README.md"}).json()
        assert info["kind"] == "markdown" and "changed on the laptop" in info["text"]
        assert info["raw_url"].startswith("/dfiles/")
        raw = client.get(info["base_url"] + "art/hero.png")
        assert raw.status_code == 200 and raw.content == picture and raw.headers["content-type"] == "image/png"
        assert client.get(info["base_url"] + "nope.txt").status_code == 404
        assert "+changed on the laptop" in client.get(f"{base}/diff", params={"path": "README.md"}).json()["diff"]

        gal = client.get(f"{base}/gallery").json()
        assert gal["error"] is None and gal["base_url"].startswith("/dfiles/")
        assert [i["path"] for g in gal["groups"] for i in g["items"]] == ["art/hero.png"]  # not the engine's cache
        assert client.get(f"{base}/artifacts").json()["source"]["kind"] == "device"

        # the server's own (empty) folder can still be chosen
        assert client.get(f"{base}/tree", params={"source": "server"}).json()["entries"] == []
    finally:
        agent.stop.set()


def test_fast_forward_only_a_clean_copy(env):
    from app import gitops

    source = make_repo(env["tmp"] / "src")
    bare = env["tmp"] / "o.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(source), str(bare)], check=True)
    copy, other = env["tmp"] / "copy", env["tmp"] / "other"
    for target in (copy, other):
        subprocess.run(["git", "clone", "-q", str(bare), str(target)], check=True)
    assert gitops.fast_forward(copy) == "current"
    (other / "a.txt").write_text("a")
    subprocess.run(["git", "-C", str(other), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(other), "-c", "user.name=T", "-c", "user.email=t@t", "commit", "-qm", "a"], check=True)
    subprocess.run(["git", "-C", str(other), "push", "-q"], check=True)
    (copy / "local.txt").write_text("mine")
    assert gitops.fast_forward(copy) == "local changes" and not (copy / "a.txt").exists()
    (copy / "local.txt").unlink()
    assert gitops.fast_forward(copy) == "updated" and (copy / "a.txt").is_file()
    assert gitops.fast_forward(env["tmp"] / "missing") == "not a repository"


def test_stop_a_task_on_a_device(live, env):
    client = live["client"]
    project_id, _bare = project_with_origin(env, client)
    device = client.post("/api/devices", json={"name": "Desktop"}).json()
    agent = start_agent(live["base"], device["token"], env["tmp"] / "pc")
    try:
        r = client.post(f"/api/projects/{project_id}/tasks",
                        json={"prompt": "Long SLOW:1 TURNS:30", "queue": True, "device_id": device["id"]})
        task_id = r.json()["id"]
        wait_status(client, task_id, {"running"})
        status = client.get("/api/status").json()
        assert status["running"][0]["device_name"] == "Desktop"
        assert client.post(f"/api/tasks/{task_id}/stop").status_code == 200
        data = wait_status(client, task_id, {"todo", "failed", "done"}, timeout=60)
        assert data["task"]["status"] == "todo" and data["runs"][0]["status"] == "stopped", data
    finally:
        agent.stop.set()


def test_offline_device_holds_its_tasks(client, env):
    path = make_repo(env["projects"] / "demo")
    project_id = client.post("/api/projects", json={"name": "demo", "path": str(path)}).json()["id"]
    device = client.post("/api/devices", json={"name": "Laptop"}).json()
    r = client.post(f"/api/projects/{project_id}/tasks", json={"prompt": "x", "queue": True, "device_id": device["id"]})
    task_id = r.json()["id"]
    time.sleep(1.0)
    item = next(i for i in client.get("/api/queue").json()["items"] if i["id"] == task_id)
    assert item["status"] == "queued" and "Laptop" in item["blocked"] and item["device_name"] == "Laptop"
    assert not [c for c in argv_calls(env) if "-p" in c["argv"] and "connectivity probe" not in json.dumps(c)]

    # moved to the server, it runs there
    assert client.patch(f"/api/tasks/{task_id}", json={"device_id": 0}).status_code == 200
    deadline = time.time() + 30
    while client.get(f"/api/tasks/{task_id}").json()["task"]["status"] != "done" and time.time() < deadline:
        time.sleep(0.2)
    assert client.get(f"/api/tasks/{task_id}").json()["task"]["status"] == "done"

    # a removed device never hands its queued tasks to the server quietly
    other = client.post(f"/api/projects/{project_id}/tasks",
                        json={"prompt": "y", "queue": True, "device_id": device["id"]}).json()["id"]
    assert client.delete(f"/api/devices/{device['id']}").status_code == 200
    task = client.get(f"/api/tasks/{other}").json()["task"]
    assert task["status"] == "todo" and task["device_id"] is None and "removed" in task["wait_reason"]


def test_device_tokens_and_access(client, env):
    device = client.post("/api/devices", json={"name": "Laptop"}).json()
    anon = httpx.Client(transport=client._transport, base_url=str(client.base_url), headers={"X-Nightshift": "1"})
    bearer = {"Authorization": f"Bearer {device['token']}"}
    assert anon.post("/api/agent/hello", json={"info": {}}).status_code == 401
    assert anon.post("/api/agent/hello", json={"info": {}}, headers={"Authorization": "Bearer nsd_wrong"}).status_code == 401
    r = anon.post("/api/agent/hello", json={"info": {"platform": "Darwin 24", "root": "/Users/me/ns"}}, headers=bearer)
    assert r.status_code == 200 and r.json()["device"]["name"] == "Laptop"
    # a device token opens only the agent's side, not the owner's interface
    assert anon.get("/api/devices", headers=bearer).status_code == 401
    assert anon.get("/api/projects", headers=bearer).status_code == 401
    # an unknown run is refused and stopped on the device
    assert anon.post("/api/agent/runs/999/events", json={"lines": []}, headers=bearer).json() == {"known": False, "stop": "kill"}
    assert anon.get("/api/agent/sessions/00000000-0000-0000-0000-000000000000", headers=bearer).status_code == 404
    # a new token replaces the old one
    new = client.post(f"/api/devices/{device['id']}/token").json()["token"]
    assert anon.post("/api/agent/hello", json={"info": {}}, headers=bearer).status_code == 401
    assert anon.post("/api/agent/hello", json={"info": {}}, headers={"Authorization": f"Bearer {new}"}).status_code == 200
    listed = client.get("/api/devices").json()["devices"][0]
    assert listed["platform"] == "Darwin 24" and listed["online"] and "token" not in json.dumps(listed)
    # the token never shows in the list, and the project's environment stays out of the project page
    assert device["token"] not in json.dumps(client.get("/api/devices").json())


def test_device_session_belongs_to_its_project(client, env):
    """A session the agent uploads has the device's folder inside: it is still shown in its project, with the device."""
    import gzip

    path = make_repo(env["projects"] / "demo")
    project_id = client.post("/api/projects", json={"name": "demo", "path": str(path)}).json()["id"]
    device = client.post("/api/devices", json={"name": "MacBook"}).json()
    db = client.app.state.db
    main_id, fork_id = "11111111-2222-3333-4444-555555555555", "66666666-7777-8888-9999-000000000000"
    task_id = client.post(f"/api/projects/{project_id}/tasks", json={"prompt": "x", "device_id": device["id"]}).json()["id"]
    db.update("tasks", task_id, session_id=main_id, status="done")
    runs = [db.insert("runs", task_id=task_id, project_id=project_id, kind="start", status="success", session_id=sid,
                      device_id=device["id"], started_at="2026-01-01T00:00:00Z") for sid in (main_id, fork_id)]
    anon = httpx.Client(transport=client._transport, base_url=str(client.base_url), headers={"X-Nightshift": "1"})
    bearer = {"Authorization": f"Bearer {device['token']}"}
    for run_id, sid in zip(runs, (main_id, fork_id)):
        lines = [{"type": "user", "cwd": "/Users/me/nightshift/demo", "sessionId": sid, "timestamp": "2026-01-01T00:00:00Z",
                  "message": {"role": "user", "content": f"hello from the laptop {sid[:4]}"}}]
        body = gzip.compress("".join(json.dumps(line) + "\n" for line in lines).encode())
        r = anon.put(f"/api/agent/sessions/{sid}?run_id={run_id}", content=body, headers=bearer)
        assert r.status_code == 200, r.text

    sessions = {s["id"]: s for s in client.get("/api/sessions").json()["sessions"]}
    for sid in (main_id, fork_id):
        assert sessions[sid]["project_id"] == project_id and sessions[sid]["project_name"] == "demo"
        assert sessions[sid]["device_id"] == device["id"] and sessions[sid]["device_name"] == "MacBook"
        assert sessions[sid]["cwd"] == "/Users/me/nightshift/demo"
    assert sessions[main_id]["task_id"] == task_id and sessions[fork_id]["task_id"] is None
    assert [s["id"] for s in client.get(f"/api/sessions?project_id={project_id}").json()["sessions"]] != []
    card = client.get(f"/api/sessions/{main_id}").json()["session"]
    assert card["project_id"] == project_id and card["device_name"] == "MacBook"

    # a session in the project's folder under ~/.claude/projects without a task is in the project too
    from app.sessions import project_folder_name

    stray = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    folder = env["claude_home"] / "projects" / project_folder_name(str(path))
    (folder / f"{stray}.jsonl").write_text(json.dumps({"type": "user", "cwd": "/Users/me/elsewhere", "sessionId": stray,
                                                       "message": {"role": "user", "content": "hi"}}) + "\n")
    card = client.get(f"/api/sessions/{stray}").json()["session"]
    assert card["project_id"] == project_id and card["device_id"] is None

    # continuing the forked session goes to the device, in the project, not to a folder on the server
    db.update("tasks", task_id, session_id=None)
    r = client.post(f"/api/sessions/{fork_id}/message", json={"text": "go on"})
    assert r.status_code == 200, r.text
    task = client.get(f"/api/tasks/{r.json()['task_id']}").json()["task"]
    assert task["project_id"] == project_id and task["device_id"] == device["id"] and not task["cwd"]


def test_agent_package_runs(client, env, tmp_path):
    data = client.get("/api/agent/download").content
    pyz = tmp_path / "dl" / "nightshift-agent.pyz"
    pyz.parent.mkdir()
    pyz.write_bytes(data)
    names = zipfile.ZipFile(pyz).namelist()
    assert "__main__.py" in names and "app/agent.py" in names and "app/main.py" not in names
    home = tmp_path / "agent-home"
    run_env = {**os.environ, "NIGHTSHIFT_AGENT_HOME": str(home)}
    out = subprocess.run([sys.executable, "-I", str(pyz), "--help"], capture_output=True, text=True, env=run_env,
                         cwd=str(tmp_path))
    assert out.returncode == 0 and "connect" in out.stdout
    out = subprocess.run([sys.executable, "-I", str(pyz), "connect", "--server", "https://ns.example", "--token",
                          "nsd_x", "--dir", str(tmp_path / "work"), "--no-run"], capture_output=True, text=True,
                         env=run_env, cwd=str(tmp_path))
    assert out.returncode == 0, out.stderr
    saved = json.loads((home / "agent.json").read_text())
    assert saved["server"] == "https://ns.example" and saved["root"] == str(tmp_path / "work")
    assert (home / "nightshift-agent.pyz").is_file()
    if os.name != "nt":
        assert oct((home / "agent.json").stat().st_mode & 0o777) == "0o600"


def test_agent_package_works_on_python_3_9():
    """The agent runs on the computer's own python3: on macOS that is 3.9, while the server has a newer one.

    ast with feature_version=(3, 9) refuses newer syntax (match, except*, parenthesized with-items...). An
    annotation like `str | None` parses on 3.9 but fails when the def runs, unless annotations stay strings."""
    import ast
    import io

    from app.devices import build_agent_zip

    archive = zipfile.ZipFile(io.BytesIO(build_agent_zip()))
    sources = [name for name in archive.namelist() if name.endswith(".py")]
    assert "__main__.py" in sources and "app/agent.py" in sources
    for name in sources:
        text = archive.read(name).decode("utf-8")
        try:
            tree = ast.parse(text, filename=name, feature_version=(3, 9))
        except SyntaxError as exc:
            raise AssertionError(f"{name}: not Python 3.9 syntax: {exc}") from exc
        lazy = any(isinstance(node, ast.ImportFrom) and node.module == "__future__"
                   and any(alias.name == "annotations" for alias in node.names) for node in tree.body)
        annotations = [node.returns for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
        annotations += [node.annotation for node in ast.walk(tree) if isinstance(node, (ast.arg, ast.AnnAssign))]
        unions = [ann.lineno for ann in annotations if ann is not None
                  and any(isinstance(n, ast.BinOp) and isinstance(n.op, ast.BitOr) for n in ast.walk(ann))]
        assert lazy or not unions, f"{name}: `X | Y` annotations need `from __future__ import annotations` on 3.9 (lines {sorted(set(unions))})"


def test_project_env_and_device_settings(client, env):
    path = make_repo(env["projects"] / "demo")
    project_id = client.post("/api/projects", json={"name": "demo", "path": str(path)}).json()["id"]
    assert client.get(f"/api/projects/{project_id}/env").json() == {"file": ".env", "text": ""}
    client.put(f"/api/projects/{project_id}/env", json={"text": "A=1\nB=2\n"})
    project = client.get(f"/api/projects/{project_id}").json()
    assert project["env_lines"] == 2 and "A=1" not in json.dumps(project)
    assert client.patch(f"/api/projects/{project_id}", json={"config": {"device_folder": "../x"}}).status_code == 400
    assert client.patch(f"/api/projects/{project_id}", json={"config": {"env_file": "../.env"}}).status_code == 400
    assert client.patch(f"/api/projects/{project_id}", json={"config": {"device_id": 77}}).status_code == 400
    assert client.patch(f"/api/projects/{project_id}", json={"config": {"device_folder": "My Game", "env_file": "config/.env"}}).status_code == 200
    assert client.get(f"/api/projects/{project_id}/env").json()["file"] == "config/.env"


def test_device_run_survives_a_restart_of_nightshift(env):
    """A deploy restarts Nightshift: the run on the device goes on, and the new process picks it up."""
    import uvicorn

    from app.main import create_app

    port = free_port()
    base = f"http://127.0.0.1:{port}"

    def serve():
        server = uvicorn.Server(uvicorn.Config(create_app(env["cfg"]), host="127.0.0.1", port=port,
                                               log_level="warning", lifespan="on", timeout_graceful_shutdown=2))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        deadline = time.time() + 20
        while not server.started and time.time() < deadline:
            time.sleep(0.05)
        client = httpx.Client(base_url=base, headers={"X-Nightshift": "1"}, timeout=30)
        assert client.post("/api/login", json={"password": "secret-pass"}).status_code == 200
        return server, thread, client

    server, thread, client = serve()
    project_id, bare = project_with_origin(env, client)
    device = client.post("/api/devices", json={"name": "MacBook"}).json()
    agent = start_agent(base, device["token"], env["tmp"] / "laptop")
    try:
        task_id = client.post(f"/api/projects/{project_id}/tasks", json={
            "prompt": "Slow WRITE:slow.md SLOW:1 TURNS:6", "title": "Slow", "queue": True,
            "device_id": device["id"]}).json()["id"]
        wait_status(client, task_id, {"running"})
        time.sleep(1.5)
        client.close()
        server.should_exit = True
        thread.join(30)
        time.sleep(1.0)  # the agent keeps the events while the server is away

        server, thread, client = serve()
        data = wait_status(client, task_id, {"done", "failed", "paused", "todo"}, timeout=60)
        assert data["task"]["status"] == "done", data
        assert len(data["runs"]) == 1 and data["runs"][0]["status"] == "success"
        assert data["runs"][0]["num_turns"] == 6
        assert git(bare, "log", "-1", "--format=%s") == "Slow"
    finally:
        agent.stop.set()
        client.close()
        server.should_exit = True
        thread.join(15)


def test_agent_uses_macos_keychain_when_python_has_no_certificates(monkeypatch, tmp_path):
    """Python from python.org on macOS has no CA certificates: the agent takes the system ones (as curl does)."""
    import ssl

    from app import agent

    bundle = next((p for p in ("/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt",
                               "/etc/ssl/cert.pem") if Path(p).is_file()), None)
    if bundle is None:
        pytest.skip("no system CA bundle to stand in for the keychain")
    monkeypatch.setenv("NIGHTSHIFT_AGENT_HOME", str(tmp_path))
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    monkeypatch.setattr(agent, "_SSL_CONTEXT", None)
    monkeypatch.setattr(agent.ssl, "create_default_context", lambda: ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT))
    monkeypatch.setitem(sys.modules, "certifi", None)
    monkeypatch.setattr(agent.sys, "platform", "darwin")
    monkeypatch.setattr(agent, "_system_roots_pem", lambda: Path(bundle).read_text())
    context = agent.ssl_context()
    assert context.cert_store_stats()["x509_ca"] > 10
    assert (tmp_path / "cacerts.pem").is_file()
    assert agent.Api("http://127.0.0.1:1", "nsd_x")._context() is None


def wait_init(client, task_id, timeout=30.0):
    """Until the run's CLI has reported its session (init): only then can a stopped run go on in it."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        runs = client.get(f"/api/tasks/{task_id}").json()["runs"]
        if runs and any(e["k"] == "init" for e in client.get(f"/api/runs/{runs[0]['id']}/log").json()["entries"]):
            return
        time.sleep(0.2)
    raise AssertionError("no init line")


def test_pause_a_device(live, env):
    """A paused device starts nothing; what runs there is paused and goes on in the same session on resume."""
    client = live["client"]
    project_id, _bare = project_with_origin(env, client)
    device = client.post("/api/devices", json={"name": "Studio"}).json()
    agent = start_agent(live["base"], device["token"], env["tmp"] / "studio")
    try:
        r = client.post(f"/api/projects/{project_id}/tasks",
                        json={"prompt": "Long SLOW:1 TURNS:30", "queue": True, "device_id": device["id"]})
        task_id = r.json()["id"]
        data = wait_status(client, task_id, {"running"})
        wait_init(client, task_id)
        r = client.patch(f"/api/devices/{device['id']}", json={"paused": True})
        assert r.status_code == 200 and r.json()["stopped"] == 1, r.text
        assert client.get("/api/devices").json()["devices"][0]["paused"]
        deadline = time.time() + 60
        while time.time() < deadline:
            data = client.get(f"/api/tasks/{task_id}").json()
            if data["task"]["status"] == "queued" and data["runs"] and data["runs"][0]["status"] != "running":
                break
            time.sleep(0.2)
        assert data["task"]["status"] == "queued" and data["runs"][0]["status"] == "paused", data
        assert data["task"]["next_kind"] == "resume"
        time.sleep(1.5)
        item = next(i for i in client.get("/api/queue").json()["items"] if i["id"] == task_id)
        assert item["status"] == "queued" and "paused" in item["blocked"], item
        # not even “run now” starts it on a paused device
        assert client.post(f"/api/tasks/{task_id}/force").status_code == 200
        time.sleep(1.5)
        assert client.get(f"/api/tasks/{task_id}").json()["task"]["status"] == "queued"

        assert client.patch(f"/api/devices/{device['id']}", json={"paused": False}).status_code == 200
        data = wait_status(client, task_id, {"done", "failed"}, timeout=60)
        assert data["task"]["status"] == "done" and len(data["runs"]) == 2, data
        assert data["runs"][0]["kind"] == "resume" and data["runs"][0]["session_id"] == data["runs"][1]["session_id"]
    finally:
        agent.stop.set()


def test_pause_the_server(client, env):
    path = make_repo(env["projects"] / "demo")
    project_id = client.post("/api/projects", json={"name": "demo", "path": str(path)}).json()["id"]
    r = client.post(f"/api/projects/{project_id}/tasks", json={"prompt": "Long SLOW:1 TURNS:30", "queue": True})
    task_id = r.json()["id"]
    deadline = time.time() + 30
    while client.get(f"/api/tasks/{task_id}").json()["task"]["status"] != "running" and time.time() < deadline:
        time.sleep(0.1)
    wait_init(client, task_id)
    r = client.post("/api/server/pause")
    assert r.status_code == 200 and r.json()["stopped"] == 1, r.text
    assert client.get("/api/status").json()["server_paused"]
    deadline = time.time() + 60
    while time.time() < deadline:
        data = client.get(f"/api/tasks/{task_id}").json()
        if data["task"]["status"] == "queued" and data["runs"][0]["status"] != "running":
            break
        time.sleep(0.2)
    assert data["task"]["status"] == "queued" and data["runs"][0]["status"] == "paused", data
    other = client.post(f"/api/projects/{project_id}/tasks", json={"prompt": "quick", "queue": True}).json()["id"]
    client.post(f"/api/tasks/{other}/force")
    time.sleep(1.5)
    items = {i["id"]: i for i in client.get("/api/queue").json()["items"]}
    assert "server is paused" in items[task_id]["blocked"] and items[other]["status"] == "queued"
    # the settings form can't switch it around the pause (and the stop of what runs)
    assert client.patch("/api/settings", json={"server_paused": False}).status_code == 200
    assert not client.get("/api/status").json()["server_paused"]
    deadline = time.time() + 30
    while {client.get(f"/api/tasks/{t}").json()["task"]["status"] for t in (task_id, other)} != {"done"} \
            and time.time() < deadline:
        time.sleep(0.2)
    data = client.get(f"/api/tasks/{task_id}").json()
    assert data["task"]["status"] == "done" and data["runs"][0]["kind"] == "resume", data
