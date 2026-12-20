import json
import subprocess
import time

from conftest import argv_calls, make_repo, wait_for, write_state


def create_project(client, env, name="demo", with_commit=True, **config):
    path = make_repo(env["projects"] / name, with_commit=with_commit)
    r = client.post("/api/projects", json={"name": name, "path": str(path), "config": config})
    assert r.status_code == 200, r.text
    return r.json()["id"], path


def add_task(client, project_id, prompt, queue=True, **extra):
    r = client.post(f"/api/projects/{project_id}/tasks", json={"prompt": prompt, "queue": queue, **extra})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_auth_and_csrf(env):
    from fastapi.testclient import TestClient

    from app.main import create_app

    with TestClient(create_app(env["cfg"])) as c:
        assert c.get("/api/status").status_code == 401
        # a personal service: search engines are asked not to index anything, the sign-in page included
        page = c.get("/")
        assert page.headers["x-robots-tag"].startswith("noindex") and 'name="robots" content="noindex' in page.text
        assert c.get("/api/status").headers["x-robots-tag"].startswith("noindex")
        assert c.get("/robots.txt").text == "User-agent: *\nDisallow: /\n"
        assert c.post("/api/login", json={"password": "x"}).status_code == 403  # no CSRF header
        c.headers["X-Nightshift"] = "1"
        assert c.post("/api/login", json={"password": "wrong"}).status_code == 401
        assert c.post("/api/login", json={"password": "secret-pass"}).status_code == 200
        assert c.get("/api/status").status_code == 200
        assert "frame-ancestors 'none'" in c.get("/").headers["content-security-policy"]


def test_full_task_lifecycle(client, env):
    project_id, path = create_project(client, env)
    task_id = add_task(client, project_id, "Write a report WRITE:docs/report.md TURNS:2", title="Report")
    data = wait_for(client, task_id, {"done", "failed"})
    assert data["task"]["status"] == "done", data
    run = data["runs"][0]
    assert run["status"] == "success" and run["cost_usd"] == 0.1 and run["num_turns"] == 2
    assert [c["path"] for c in run["changes"]] == ["docs/report.md"]
    assert run["changes"][0]["committed"] and run["git_after"]
    assert run["week_delta"] == 2.0  # two turns x 1%
    log = subprocess.run(["git", "-C", str(path), "log", "-1", "--format=%s%n%b"], capture_output=True, text=True).stdout
    assert log.startswith("Report") and "Co-Authored-By: Claude" in log

    # the CLI got the documented unattended flags, no API key and the prompt in the right place
    call = [c for c in argv_calls(env) if "-p" in c["argv"] and "connectivity probe" not in json.dumps(c)][0]["argv"]
    assert call[0] == "-p" and call[1].startswith("Write a report")
    assert call[call.index("--permission-mode") + 1] == "auto"
    assert call[call.index("--permission-prompts") + 1] == "none"
    assert "--append-system-prompt" in call and "--session-id" in call

    # usage was learned from the run's rate_limit_events
    status = client.get("/api/status").json()
    assert status["usage"]["windows"]["seven_day"]["pct"] >= 32
    assert "should-not-leak" not in json.dumps(status)

    # live log is readable
    entries = client.get(f"/api/runs/{run['id']}/log").json()["entries"]
    kinds = [e["k"] for e in entries]
    assert "init" in kinds and "tool" in kinds and kinds[-1] == "result"

    # artifacts & file preview with a sandboxed raw URL
    art = client.get(f"/api/projects/{project_id}/artifacts").json()
    assert art["files"][0]["path"] == "docs/report.md" and art["files"][0]["exists"]
    preview = client.get(f"/api/projects/{project_id}/file", params={"path": "docs/report.md"}).json()
    assert preview["kind"] == "markdown" and "Created by a task" in preview["text"]
    raw = client.get(preview["raw_url"])
    assert raw.status_code == 200 and "sandbox" in raw.headers["content-security-policy"]
    assert client.get(f"/api/projects/{project_id}/file", params={"path": "../../etc/passwd"}).status_code == 400
    assert client.get(f"/api/projects/{project_id}/file", params={"path": ".git/config"}).status_code == 400
    bad = preview["raw_url"].replace("/files/", "/files/x")
    assert client.get(bad).status_code == 404

    # versions: draft notes from done tasks, then release
    versions = client.get(f"/api/projects/{project_id}/versions").json()
    assert versions["is_repo"] and versions["suggest"]["patch"] == "v0.1.0"
    assert "- Report" in versions["notes_draft"]
    r = client.post(f"/api/projects/{project_id}/release", json={"version": "v0.1.0", "notes": versions["notes_draft"]})
    assert r.status_code == 200, r.text
    versions = client.get(f"/api/projects/{project_id}/versions").json()
    assert versions["latest"]["name"] == "v0.1.0" and versions["suggest"]["minor"] == "v0.2.0"
    assert versions["unreleased"] == [] and versions["done_tasks"] == []

    # follow-up resumes the same session
    assert client.post(f"/api/tasks/{task_id}/followup", json={"prompt": "Add a section WRITE:docs/extra.md"}).status_code == 200
    data = wait_for(client, task_id, {"done", "failed"})
    assert data["task"]["status"] == "done" and len(data["runs"]) == 2
    assert data["runs"][0]["kind"] == "followup" and data["runs"][0]["session_id"] == run["session_id"]
    assert abs(data["runs"][0]["cost_usd"] - 0.1) < 1e-6  # per-run delta, not the session total
    resume_call = argv_calls(env)[-1]["argv"]
    assert resume_call[resume_call.index("--resume") + 1] == run["session_id"]


def test_weekly_guard_blocks_then_waits(client, env):
    write_state(env["state"], seven_day=0.885)
    project_id, _ = create_project(client, env)
    task_id = add_task(client, project_id, "Must not start")
    time.sleep(2.5)
    task = client.get(f"/api/tasks/{task_id}").json()["task"]
    assert task["status"] == "queued"
    sched = client.get("/api/status").json()["scheduler"]
    assert sched["state"] == "waiting" and "Week" in sched["reason"] and sched["until"]
    queue = client.get("/api/queue").json()
    assert queue["items"][0]["id"] == task_id
    # limits go down (e.g. the week reset) -> a manual refresh lets the task run
    write_state(env["state"], seven_day=0.10)
    assert client.post("/api/usage/probe").json()["probe"]["ok"]
    assert wait_for(client, task_id, {"done", "failed"})["task"]["status"] == "done"


def test_pause_at_cap_and_resume_after_reset(client, env):
    write_state(env["state"], seven_day=0.80, week_resets=time.time() + 6)
    project_id, path = create_project(client, env)
    task_id = add_task(client, project_id, "A big task BIGWEEK TURNS:8 SLOW:0.3 WRITE:big.txt", title="Big")
    data = wait_for(client, task_id, {"paused", "failed", "done"}, timeout=30)
    task = data["task"]
    assert task["status"] == "paused", data
    assert "90%" in task["wait_reason"] and task["next_kind"] == "resume" and task["resume_after"]
    assert data["runs"][0]["status"] == "paused"
    # the fake week resets ~6 s after the start: the task is released, limits re-read and the session resumed
    data = wait_for(client, task_id, {"done", "failed"}, timeout=45)
    assert data["task"]["status"] == "done", data
    assert [r["kind"] for r in data["runs"]] == ["resume", "start"]
    assert data["runs"][0]["session_id"] == data["runs"][1]["session_id"]
    # the paused work and the final run end up in one auto-commit
    log = subprocess.run(["git", "-C", str(path), "log", "--format=%s"], capture_output=True, text=True).stdout.split("\n")
    assert log[0] == "Big"


def test_rejected_limit_pauses_until_reset(client, env):
    write_state(env["state"], five_resets=time.time() + 3600)
    project_id, _ = create_project(client, env)
    task_id = add_task(client, project_id, "REJECT TURNS:1")
    data = wait_for(client, task_id, {"paused", "failed", "done"})
    assert data["task"]["status"] == "paused"
    resume_after = data["task"]["resume_after"]
    assert resume_after and resume_after > data["task"]["updated_at"]
    status = client.get("/api/status").json()
    assert status["usage"]["windows"]["five_hour"]["pct"] == 100.0


def test_failure_then_manual_resume_and_stop(client, env):
    project_id, _ = create_project(client, env)
    failing = add_task(client, project_id, "FAIL TURNS:1")
    data = wait_for(client, failing, {"failed", "done"})
    assert data["task"]["status"] == "failed" and "Something broke" in data["task"]["last_error"]
    assert client.post(f"/api/tasks/{failing}/queue", json={"mode": "auto"}).status_code == 200
    data = wait_for(client, failing, {"done", "failed"})
    assert data["task"]["status"] == "done" and data["runs"][0]["kind"] == "resume"

    slow = add_task(client, project_id, "SLOW:2 TURNS:10")
    wait_for(client, slow, {"running"})
    time.sleep(0.5)
    assert client.post(f"/api/tasks/{slow}/stop").status_code == 200
    data = wait_for(client, slow, {"todo", "failed", "done"})
    assert data["task"]["status"] == "todo" and data["task"]["next_kind"] == "resume"
    assert data["runs"][0]["status"] == "stopped"

    # manual tasks are a plain checklist
    manual = add_task(client, project_id, "Buy a domain", queue=False, kind="manual")
    assert client.post(f"/api/tasks/{manual}/queue", json={}).status_code == 409
    assert client.post(f"/api/tasks/{manual}/done", json={"done": True}).status_code == 200
    tasks = {t["id"]: t for t in client.get(f"/api/projects/{project_id}/tasks").json()["tasks"]}
    assert tasks[manual]["status"] == "done"


def test_new_tasks_listed_first(client, env):
    project_id, _ = create_project(client, env)
    ids = [add_task(client, project_id, f"Task {i}", queue=False, kind="manual") for i in range(3)]
    high = add_task(client, project_id, "Important but old", queue=False, kind="manual", priority=1)
    newest = add_task(client, project_id, "The newest", queue=False, kind="manual")
    listed = [t["id"] for t in client.get(f"/api/projects/{project_id}/tasks").json()["tasks"]]
    assert listed == [newest, high, *reversed(ids)]


def test_dependencies_order_and_parallel_projects(client, env):
    project_id, _ = create_project(client, env)
    first = add_task(client, project_id, "First", queue=False)
    second = add_task(client, project_id, "Second", queue=True, depends_on=first)
    time.sleep(1.5)
    queue = client.get("/api/queue").json()["items"]
    assert any(i["id"] == second and "waits for task" in (i["blocked"] or "") for i in queue)
    client.post(f"/api/tasks/{first}/queue", json={})
    wait_for(client, first, {"done"})
    wait_for(client, second, {"done"})


def test_settings_endpoint_and_pause(client, env):
    r = client.patch("/api/settings", json={"weekly_cap": 80, "active_hours": "22:00-08:00"})
    assert r.status_code == 200 and r.json()["settings"]["weekly_cap"] == 80
    assert client.patch("/api/settings", json={"weekly_cap": 500}).status_code == 400
    client.post("/api/scheduler/pause")
    time.sleep(0.5)
    assert client.get("/api/status").json()["scheduler"]["state"] == "paused"
    client.post("/api/scheduler/resume")


def test_non_git_project_tracks_files(client, env):
    folder = env["projects"] / "plain"
    folder.mkdir()
    r = client.post("/api/projects", json={"name": "plain", "path": str(folder), "git_init": False})
    project_id = r.json()["id"]
    task_id = add_task(client, project_id, "WRITE:out/result.txt")
    data = wait_for(client, task_id, {"done", "failed"})
    assert data["runs"][0]["changes"] == [{"path": "out/result.txt", "change": "added", "committed": False}]
    assert client.get(f"/api/projects/{project_id}/versions").json() == {"is_repo": False}


def test_recovery_after_crash(client, env, monkeypatch):
    app = client.app_ref
    db, scheduler = app.state.db, app.state.scheduler
    project_id, _ = create_project(client, env)
    task_id = add_task(client, project_id, "x", queue=False)
    db.update("tasks", task_id, status="running", session_id="s-1")
    log_path = env["tmp"] / "crash.ndjson"
    log_path.write_text('{"type":"system","subtype":"init"}\n')
    db.insert("runs", task_id=task_id, project_id=project_id, kind="start", status="running", started_at="2026-01-01",
              log_path=str(log_path))
    monkeypatch.setattr(scheduler, "_release_paused", lambda now: None)   # the live loop would queue it at once
    scheduler.recover()
    task = db.one("SELECT * FROM tasks WHERE id = ?", (task_id,))
    # after a crash or a deploy the task is on pause until the restart is over, then goes on in its session
    assert task["status"] == "paused" and task["next_kind"] == "resume" and task["session_id"] == "s-1"
    assert "restarting" in task["wait_reason"]


def test_login_lockout_and_trusted_proxy(env, monkeypatch):
    import dataclasses
    import ipaddress

    from fastapi.testclient import TestClient

    from app.auth import Auth
    from app.main import create_app

    original = Auth.login_gate
    monkeypatch.setattr(Auth, "login_gate", lambda self, client: (0.0, original(self, client)[1]))
    with TestClient(create_app(env["cfg"])) as c:
        c.headers["X-Nightshift"] = "1"
        codes = [c.post("/api/login", json={"password": "nope"}).status_code for _ in range(11)]
        assert codes[:10] == [401] * 10 and codes[10] == 429  # this client is locked out
        assert c.post("/api/login", json={"password": "secret-pass"}).status_code == 429

    # Behind a trusted proxy the visitor IP comes from the header; with NIGHTSHIFT_PROXY_ONLY only
    # localhost and the proxy may connect at all.
    def app_for(name, proxy_only=True):
        return create_app(dataclasses.replace(env["cfg"], trusted_proxies=(ipaddress.ip_network("2001:db8::/32"),),
                                              proxy_only=proxy_only, data_dir=env["tmp"] / name))

    with TestClient(app_for("d1"), client=("203.0.113.7", 5555)) as direct:
        assert direct.get("/api/me").status_code == 403
    with TestClient(app_for("d0", proxy_only=False), client=("203.0.113.7", 5555)) as direct_ok:
        assert direct_ok.get("/api/me").status_code == 200
        direct_ok.headers["X-Nightshift"] = "1"
        # a direct visitor cannot pose as someone else through a forged header
        for _ in range(10):
            direct_ok.post("/api/login", json={"password": "bad"}, headers={"CF-Connecting-IP": "198.51.100.9"})
        assert direct_ok.post("/api/login", json={"password": "secret-pass"},
                              headers={"CF-Connecting-IP": "198.51.100.10"}).status_code == 429
    with TestClient(app_for("d2"), client=("2001:db8::10", 5555)) as via_proxy:
        via_proxy.headers["X-Nightshift"] = "1"
        assert via_proxy.get("/api/me").status_code == 200
        for _ in range(10):
            via_proxy.post("/api/login", json={"password": "bad"}, headers={"CF-Connecting-IP": "198.51.100.1"})
        blocked = via_proxy.post("/api/login", json={"password": "secret-pass"}, headers={"CF-Connecting-IP": "198.51.100.1"})
        assert blocked.status_code == 429
        # another visitor behind the same proxy is not locked out by the first one
        ok = via_proxy.post("/api/login", json={"password": "secret-pass"}, headers={"CF-Connecting-IP": "198.51.100.2"})
        assert ok.status_code == 200
    with TestClient(app_for("d3"), client=("127.0.0.1", 5555)) as local:
        assert local.get("/api/me").status_code == 200


def test_assets_are_versioned_for_cdn_caches(client):
    import re

    page = client.get("/")
    assert page.headers["cache-control"] == "no-cache"
    js = re.search(r'src="(/static/app\.js\?v=[0-9a-f]{12})"', page.text).group(1)
    css = re.search(r'href="(/static/style\.css\?v=[0-9a-f]{12})"', page.text).group(1)
    for url in (js, css):
        r = client.get(url)
        assert r.status_code == 200 and "immutable" in r.headers["cache-control"]
    assert client.get("/static/app.js").headers["cache-control"] == "no-cache"
    assert client.get("/api/status").headers["cache-control"] == "private, no-store"
