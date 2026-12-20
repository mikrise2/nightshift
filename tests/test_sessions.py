"""Sessions page: Claude Code sessions on the server, cloud sessions and Remote Control."""
import json
import time
import uuid

from conftest import argv_calls, make_repo, wait_for, write_state

from app.claude_cli import SERVICE_SECRET_VARS


def create_project(client, env, name="demo", **config):
    path = make_repo(env["projects"] / name)
    r = client.post("/api/projects", json={"name": name, "path": str(path), "config": config})
    assert r.status_code == 200, r.text
    return r.json()["id"], path


def wait_until(fn, timeout=30.0, what="condition"):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = fn()
        if last:
            return last
        time.sleep(0.2)
    raise AssertionError(f"timeout waiting for {what}: {last!r}")


def claude_calls(env):
    return [c["argv"] for c in argv_calls(env)
            if "argv" in c and "-p" in c["argv"] and "connectivity probe" not in json.dumps(c)]


def test_new_session_chat_and_fork(client, env):
    project_id, path = create_project(client, env)
    client.post("/api/scheduler/pause")  # the queue is paused, sessions still run
    r = client.post("/api/sessions", json={"project_id": project_id, "prompt": "Hi! Tell me about the project TURNS:1"})
    assert r.status_code == 200, r.text
    session_id, task_id = r.json()["session_id"], r.json()["task_id"]

    listed = client.get("/api/sessions").json()["sessions"]
    assert listed[0]["id"] == session_id  # visible right away, before it starts

    data = wait_for(client, task_id, {"done", "failed"})
    assert data["task"]["status"] == "done", data
    first = claude_calls(env)[-1]
    assert first[first.index("--session-id") + 1] == session_id
    # a session someone talks to gets no "work alone, don't ask questions" instructions,
    # only the request to list new tasks at the end
    appended = first[first.index("--append-system-prompt") + 1]
    assert "nobody is watching" not in appended and "nightshift-tasks" in appended

    session = client.get(f"/api/sessions/{session_id}").json()["session"]
    assert session["project_id"] == project_id and session["task_id"] == task_id
    assert session["title"].startswith("Hi!") and session["replies"] >= 1
    items = client.get(f"/api/sessions/{session_id}/transcript").json()["items"]
    kinds = [i["k"] for i in items]
    assert kinds[0] == "user" and "tool" in kinds and kinds[-1] == "assistant"
    tool = next(i for i in items if i["k"] == "tool")
    assert tool["name"] == "Bash" and tool["result"] == "step 1"

    # follow-up continues the same session
    r = client.post(f"/api/sessions/{session_id}/message", json={"text": "Now the tests TURNS:1"})
    assert r.status_code == 200, r.text
    assert r.json()["task_id"] == task_id
    wait_until(lambda: client.get(f"/api/tasks/{task_id}").json()["task"]["status"] == "done"
               and len(claude_calls(env)) >= 2, what="follow-up")
    second = claude_calls(env)[-1]
    assert second[second.index("--resume") + 1] == session_id and "--fork-session" not in second
    prompts = [i["text"] for i in client.get(f"/api/sessions/{session_id}/transcript").json()["items"] if i["k"] == "user"]
    assert prompts[-1].startswith("Now the tests")

    # fork: a new task that follows the new session id
    r = client.post(f"/api/sessions/{session_id}/message", json={"text": "Try it another way TURNS:1", "fork": True})
    fork_task = r.json()["task_id"]
    assert fork_task != task_id
    done = wait_for(client, fork_task, {"done", "failed"})
    forked = done["task"]["session_id"]
    assert forked and forked != session_id
    third = claude_calls(env)[-1]
    assert "--fork-session" in third
    assert client.get(f"/api/sessions/{forked}").json()["session"]["task_id"] == fork_task
    assert client.get(f"/api/tasks/{task_id}").json()["task"]["session_id"] == session_id

    # an ordinary queued task still waits for the paused queue
    t = client.post(f"/api/projects/{project_id}/tasks", json={"prompt": "TURNS:1", "queue": True}).json()["id"]
    time.sleep(1.5)
    assert client.get(f"/api/tasks/{t}").json()["task"]["status"] == "queued"


def test_external_session_is_listed_and_continued(client, env):
    folder = make_repo(env["projects"] / "side-project")
    session_id = str(uuid.uuid4())
    tdir = env["claude_home"] / "projects" / str(folder).replace("/", "-")
    tdir.mkdir(parents=True)
    lines = [
        {"type": "custom-title", "customTitle": "Manual session", "sessionId": session_id},
        {"type": "user", "cwd": str(folder), "sessionId": session_id, "timestamp": "2026-12-14T10:00:00.000Z",
         "entrypoint": "cli", "message": {"role": "user", "content": "<command-name>/init</command-name>"}},
        {"type": "user", "cwd": str(folder), "sessionId": session_id, "timestamp": "2026-12-14T10:01:00.000Z",
         "message": {"role": "user", "content": "Write a README"}},
        {"type": "assistant", "cwd": str(folder), "sessionId": session_id, "timestamp": "2026-12-14T10:02:00.000Z",
         "message": {"role": "assistant", "model": "claude-opus-5-5", "content": [{"type": "text", "text": "Done"}]}},
        {"type": "api-request-blob", "sessionId": session_id, "message": {"huge": "x" * 1000}},
    ]
    (tdir / f"{session_id}.jsonl").write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in lines) + "\n")

    sessions = client.get("/api/sessions").json()["sessions"]
    found = next(s for s in sessions if s["id"] == session_id)
    assert found["title"] == "Manual session" and found["project_id"] is None and found["source"] == "terminal"
    assert found["first_prompt"] == "/init" and found["model"] == "claude-opus-5-5"
    folders = client.get("/api/projects/discover").json()["folders"]
    assert any(f["path"] == str(folder) and f["sessions"] == 1 for f in folders)

    r = client.post(f"/api/sessions/{session_id}/message", json={"text": "Add a license TURNS:1"})
    assert r.status_code == 200, r.text
    task = wait_for(client, r.json()["task_id"], {"done", "failed"})
    assert task["task"]["status"] == "done", task
    call = [c for c in argv_calls(env) if "argv" in c and "--resume" in c["argv"]][-1]
    assert call["cwd"] == str(folder) and call["argv"][call["argv"].index("--resume") + 1] == session_id
    project = client.get("/api/projects").json()["projects"]
    assert any(p["path"] == str(folder) for p in project)  # the folder became a project
    assert client.get(f"/api/sessions/{session_id}").json()["session"]["project_id"] is not None


def test_auth_problem_holds_the_queue(client, env):
    project_id, _ = create_project(client, env)
    t = client.post(f"/api/projects/{project_id}/tasks", json={"prompt": "AUTHFAIL TURNS:1", "queue": True}).json()["id"]
    data = wait_until(lambda: (lambda d: d if d["task"]["wait_reason"] == "Waiting for a sign-in to Claude on the server" else None)(
        client.get(f"/api/tasks/{t}").json()), what="auth wait")
    assert data["task"]["status"] == "queued" and "401" in data["task"]["last_error"]
    status = client.get("/api/status").json()
    assert status["auth_problem"] and status["scheduler"]["state"] == "auth"
    # a successful probe clears it
    client.post("/api/usage/probe")
    assert client.get("/api/status").json()["auth_problem"] is None


def test_cloud_sessions(client, env, monkeypatch):
    import app.cloud as cloud_module

    fired = []

    def fake_fire(url, token, text, timeout=60):
        fired.append((url, token, text))
        if "CLOUDFAIL" in text:
            return {"ok": False, "error": "HTTP 401 — the API trigger token is wrong or revoked: {}"}
        sid = f"session_01FAKE{len(fired):04d}"
        return {"ok": True, "session_id": sid, "url": f"https://claude.ai/code/{sid}"}

    monkeypatch.setattr(cloud_module, "fire_routine", fake_fire)
    project_id, _ = create_project(client, env)

    # without a routine trigger the project can't start cloud sessions, and says why
    client.post("/api/sessions", json={"project_id": project_id, "prompt": "Too early", "where": "cloud"})
    failed = wait_until(lambda: [m for m in client.get("/api/cloud").json()["pending"] if m["status"] == "error"],
                        what="no routine")
    assert "API trigger" in failed[0]["error"] and not fired
    client.delete(f"/api/cloud/messages/{failed[0]['id']}")

    url = "https://api.anthropic.com/v1/claude_code/routines/trig_01ABCdef/fire"
    assert client.put(f"/api/projects/{project_id}/cloud", json={"fire_url": "https://evil.example/fire", "token": "x" * 40}).status_code == 400
    assert client.put(f"/api/projects/{project_id}/cloud", json={"fire_url": url, "token": "short"}).status_code == 400
    assert client.put(f"/api/projects/{project_id}/cloud", json={"fire_url": url, "token": "sk-ant-oat01-" + "t" * 40}).status_code == 200
    detail = client.get(f"/api/projects/{project_id}").json()
    assert detail["cloud"] == {"fire_url": url, "token_set": True}
    assert "sk-ant-oat01" not in json.dumps(detail)  # the token never goes back to the browser

    r = client.post("/api/sessions", json={"project_id": project_id, "prompt": "Fix the login in the cloud", "where": "cloud"})
    assert r.status_code == 200, r.text
    cloud = wait_until(lambda: client.get("/api/cloud").json()["sessions"], what="cloud session")
    session = cloud[0]
    assert session["id"] == "session_01FAKE0001" and session["url"] == "https://claude.ai/code/session_01FAKE0001"
    assert session["project_id"] == project_id and session["title"] == "Fix the login in the cloud"
    assert fired[0] == (url, "sk-ant-oat01-" + "t" * 40, "Fix the login in the cloud")

    # follow-ups go through the CLI: claude -p --cloud <id>, text on stdin
    r = client.post(f"/api/cloud/sessions/{session['id']}/message", json={"text": "And add a test"})
    assert r.status_code == 200
    wait_until(lambda: any(c.get("cloud_message") == "And add a test" and c.get("to") == session["id"]
                           for c in argv_calls(env)), what="cloud follow-up")
    messages = wait_until(lambda: [m for m in client.get("/api/cloud").json()["sessions"][0]["messages"]
                                   if m["kind"] == "message" and m["status"] == "sent"], what="sent")
    assert messages[0]["text"] == "And add a test"

    # errors are shown, not swallowed
    client.post("/api/sessions", json={"project_id": project_id, "prompt": "CLOUDFAIL", "where": "cloud"})
    failed = wait_until(lambda: [m for m in client.get("/api/cloud").json()["pending"] if m["status"] == "error"],
                        what="cloud error")
    assert "401" in failed[0]["error"]

    # over the weekly cap nothing is sent: it waits
    write_state(env["state"], seven_day=0.95)
    client.post("/api/usage/probe")
    count = len(fired)
    client.post("/api/sessions", json={"project_id": project_id, "prompt": "Later", "where": "cloud"})
    waiting = wait_until(lambda: client.get("/api/cloud").json()["state"]["waiting"], what="waiting")
    assert "Week" in waiting and len(fired) == count
    assert any(m["text"] == "Later" and m["status"] == "pending" for m in client.get("/api/cloud").json()["pending"])

    # a session started elsewhere can be tracked by its link
    r = client.post("/api/cloud/sessions", json={"ref": "https://claude.ai/code/session_01ABCDEFGH?from=x", "title": "Manual"})
    assert r.json()["id"] == "session_01ABCDEFGH"
    assert client.post("/api/cloud/sessions", json={"ref": "nope"}).status_code == 400
    assert client.delete(f"/api/projects/{project_id}/cloud").status_code == 200
    assert client.get(f"/api/projects/{project_id}").json()["cloud"]["token_set"] is False


def test_remote_control(client, env, monkeypatch):
    project_id, path = create_project(client, env)
    r = client.patch(f"/api/projects/{project_id}", json={"config": {"remote_control": True, "rc_spawn": "worktree"}})
    assert r.status_code == 200
    app = client.app_ref
    app.state.remote.wake()

    def server_state():
        detail = client.get(f"/api/projects/{project_id}").json()["remote"]
        return detail if detail and detail["state"] == "running" and detail["url"] else None

    detail = wait_until(server_state, what="remote control running")
    assert detail["url"] == "https://claude.ai/code?environment=env_fake123"
    rc_call = [c for c in argv_calls(env) if "argv" in c and c["argv"][:1] == ["remote-control"]][-1]
    assert rc_call["argv"][rc_call["argv"].index("--spawn") + 1] == "worktree" and rc_call["cwd"] == str(path)
    trusted = json.loads((env["claude_home"] / ".claude.json").read_text())
    assert trusted["projects"][str(path)]["hasTrustDialogAccepted"] is True

    # the week reaches the cap: Remote Control goes off
    write_state(env["state"], seven_day=0.91)
    client.post("/api/usage/probe")
    app.state.remote.wake()
    paused = wait_until(lambda: (lambda d: d if d and d["state"] == "paused" else None)(
        client.get(f"/api/projects/{project_id}").json()["remote"]), what="paused")
    assert "90%" in paused["reason"] and paused["pid"] is None

    # turning it off removes the server
    client.patch(f"/api/projects/{project_id}", json={"config": {"remote_control": False}})
    app.state.remote.wake()
    wait_until(lambda: client.get(f"/api/projects/{project_id}").json()["remote"] is None, what="removed")


def test_service_secrets_do_not_reach_claude(client, env, monkeypatch):
    """Runs, Remote Control and the small CLI calls: none of them gets the service's passwords and tokens."""
    for name in SERVICE_SECRET_VARS:
        monkeypatch.setenv(name, "service-secret")
    project_id, _path = create_project(client, env)
    task = client.post(f"/api/projects/{project_id}/tasks", json={"title": "t", "prompt": "Do it", "queue": True})
    assert task.status_code == 200, task.text
    wait_for(client, task.json()["id"], {"review", "done"})
    client.patch(f"/api/projects/{project_id}", json={"config": {"remote_control": True}})
    client.app_ref.state.remote.wake()

    def calls(first):
        return [c for c in argv_calls(env) if c.get("argv", [])[:1] == [first]]

    wait_until(lambda: calls("remote-control"), what="remote control started")
    client.post("/api/usage/probe")
    assert calls("-p")
    marked = [c for c in argv_calls(env) if "nightshift_env" in c]
    assert any("NIGHTSHIFT_RUN_ID" in c["nightshift_env"] for c in marked)  # the task's own run is among them
    assert not [c["argv"] for c in marked if set(SERVICE_SECRET_VARS) & set(c["nightshift_env"])]


def test_remote_control_needs_login(client, env, monkeypatch):
    monkeypatch.setenv("FAKE_RC_FAIL", "1")
    project_id, _ = create_project(client, env)
    client.patch(f"/api/projects/{project_id}", json={"config": {"remote_control": True}})
    client.app_ref.state.remote.wake()
    detail = wait_until(lambda: (lambda d: d if d and d["state"] == "error" else None)(
        client.get(f"/api/projects/{project_id}").json()["remote"]), what="rc error")
    assert "claude auth login" in detail["reason"]
