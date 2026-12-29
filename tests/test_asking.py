"""Questions about a project or a session: read-only runs that don't wait for the project's task."""
from conftest import wait_for
from test_sessions import claude_calls, create_project, wait_until

from app import asking


def option(argv, name):
    return argv[argv.index(name) + 1] if name in argv else None


def assert_read_only(argv):
    assert option(argv, "--permission-mode") == "dontAsk"
    allowed = argv[argv.index("--allowedTools") + 1:]
    assert "Read" in allowed and "Bash(git show *)" in allowed
    denied = argv[argv.index("--disallowedTools") + 1:]
    assert "Edit" in denied and "Write" in denied


def test_question_about_the_project_runs_next_to_its_task(client, env, monkeypatch):
    # a second run may start right away, whatever the memory of the machine running the tests
    monkeypatch.setattr(client.app_ref.state.scheduler, "_memory_block", lambda s, now: None)
    project_id, path = create_project(client, env)
    earlier = client.post(f"/api/projects/{project_id}/tasks", json={"prompt": "Add a changelog"}).json()["id"]
    busy = client.post(f"/api/projects/{project_id}/tasks", json={"prompt": "Long work SLOW:1 TURNS:6", "queue": True}).json()["id"]
    wait_for(client, busy, {"running"})

    r = client.post("/api/sessions", json={"project_id": project_id, "prompt": "What is done? TURNS:1", "ask": True})
    assert r.status_code == 200, r.text
    session_id, task_id = r.json()["session_id"], r.json()["task_id"]
    pending = client.get(f"/api/sessions/{session_id}").json()["session"]  # visible before it starts
    assert pending["ask"] and pending["title"] == "❓ What is done? TURNS:1"

    done = wait_for(client, task_id, {"done", "failed"})
    assert done["task"]["status"] == "done", done
    assert done["task"]["origin"] == asking.PROJECT
    # it didn't wait for the running task
    busy_run = client.get(f"/api/tasks/{busy}").json()["runs"][0]
    asked_run = done["runs"][0]
    assert not busy_run["finished_at"] or asked_run["started_at"] < busy_run["finished_at"], (busy_run, asked_run)

    argv = next(a for a in claude_calls(env) if option(a, "--session-id") == session_id)
    assert_read_only(argv)
    appended = option(argv, "--append-system-prompt")
    assert "question about the project “demo”" in appended
    assert f"#{earlier} [todo" in appended and f"#{busy} [running" in appended
    assert "nightshift-tasks" not in appended  # proposes nothing
    session = client.get(f"/api/sessions/{session_id}").json()["session"]
    assert session["ask"] and session["task_id"] == task_id

    # a follow-up in the question's session stays read-only
    r = client.post(f"/api/sessions/{session_id}/message", json={"text": "And what is left? TURNS:1"})
    assert r.status_code == 200 and r.json()["task_id"] == task_id
    wait_until(lambda: client.get(f"/api/tasks/{task_id}").json()["task"]["status"] == "done"
               and sum(option(a, "--resume") == session_id for a in claude_calls(env)) == 1, what="follow-up")
    assert_read_only(next(a for a in claude_calls(env) if option(a, "--resume") == session_id))

    # the task itself makes no commit of what the running task changes
    runs = client.get(f"/api/tasks/{task_id}").json()["runs"]
    assert runs and all(r["changes"] in (None, "[]", []) for r in runs)


def test_question_about_a_project_not_in_the_cloud(client, env):
    project_id, _ = create_project(client, env)
    r = client.post("/api/sessions", json={"project_id": project_id, "prompt": "Why?", "ask": True, "where": "cloud"})
    assert r.status_code == 400


def test_question_about_a_session_branches_off_read_only(client, env):
    project_id, _ = create_project(client, env)
    r = client.post("/api/sessions", json={"project_id": project_id, "prompt": "Build it TURNS:1"})
    session_id, task_id = r.json()["session_id"], r.json()["task_id"]
    wait_for(client, task_id, {"done"})

    r = client.post(f"/api/sessions/{session_id}/message", json={"text": "Why this way? TURNS:1", "ask": True})
    assert r.status_code == 200, r.text
    ask_task = r.json()["task_id"]
    assert ask_task != task_id
    # waiting to branch off, the question doesn't take over the session it asks about
    assert client.get(f"/api/sessions/{session_id}").json()["session"]["task_id"] in (task_id, ask_task)
    done = wait_for(client, ask_task, {"done", "failed"})
    assert done["task"]["status"] == "done", done
    assert done["task"]["origin"] == asking.SESSION and done["task"]["title"] == "❓ Why this way? TURNS:1"
    forked = done["task"]["session_id"]
    assert forked and forked != session_id

    argv = claude_calls(env)[-1]
    assert option(argv, "--resume") == session_id and "--fork-session" in argv
    assert_read_only(argv)
    assert "question about this conversation" in option(argv, "--append-system-prompt")
    assert client.get(f"/api/sessions/{session_id}").json()["session"]["task_id"] == task_id
    assert client.get(f"/api/sessions/{forked}").json()["session"]["ask"]
    assert client.get(f"/api/tasks/{task_id}").json()["task"]["session_id"] == session_id


def test_a_waiting_branch_off_does_not_own_its_source_session(client, env):
    project_id, _ = create_project(client, env)
    r = client.post("/api/sessions", json={"project_id": project_id, "prompt": "Build it TURNS:1"})
    session_id, task_id = r.json()["session_id"], r.json()["task_id"]
    wait_for(client, task_id, {"done"})
    db = client.app_ref.state.db
    fork = db.insert("tasks", project_id=project_id, title="❓ q", prompt="q", kind="claude", status="todo",
                     priority=0, position=99, session_id=session_id, interactive=1, origin=asking.SESSION,
                     next_prompt="q", next_kind="fork", created_at="2026-01-01T00:00:00Z", updated_at="2026-01-01T00:00:00Z")
    assert client.get(f"/api/sessions/{session_id}").json()["session"]["task_id"] == task_id
    r = client.post(f"/api/sessions/{session_id}/message", json={"text": "Go on TURNS:1"})
    assert r.json()["task_id"] == task_id
    wait_for(client, task_id, {"done"})
    assert db.one("SELECT next_kind FROM tasks WHERE id = ?", (fork,))["next_kind"] == "fork"


def test_project_note_lists_tasks_and_sessions(tmp_path):
    class Info:
        def __init__(self, sid, title, file):
            self.id, self.title, self.custom_title, self.first_prompt = sid, title, "", title
            self.last_prompt, self.updated_at, self.prompts, self.file = "later", "2026-12-01T10:00:00Z", 3, file

    tasks = [{"id": 7, "title": "Fix login", "status": "failed", "kind": "claude", "origin": "task",
              "updated_at": "2026-12-02T00:00:00Z", "done_at": None, "last_error": "tests fail"}]
    sessions = [Info("abc", "Talk about design", str(tmp_path / "f" / "abc.jsonl"))]
    note = asking.project_note({"name": "demo", "path": "/srv/demo"}, tasks, sessions, asking.session_dirs(sessions))
    assert "#7 [failed, 2026-12-02] Fix login — tests fail" in note
    assert "- abc [2026-12-01, 3] Talk about design — last message: later" in note
    assert str(tmp_path / "f") in note
    assert asking.title("\n  How?\nmore") == "❓ How?"
