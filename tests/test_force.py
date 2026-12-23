"""“Run now”: a run over the thresholds from the settings, but not over Anthropic's own limits."""
import time

from conftest import wait_for, write_state
from test_api import add_task, create_project
from test_sessions import wait_until
from test_core import NOW, info, s, tracker  # noqa: F401 - fixtures

from app.usage import check_forced, check_running, check_start


def test_forced_checks(s, tracker):  # noqa: F811
    assert check_forced(s, tracker, NOW, allow_stale=False).ok  # no data yet: the run itself will bring it
    tracker.apply(info(0.97, 0.95), "run", NOW)
    assert not check_start(s, tracker, "", NOW, allow_stale=True).ok
    assert check_forced(s, tracker, NOW, allow_stale=False).ok
    assert not check_running(s, tracker, info(0.97, 0.95), "", NOW).ok
    assert check_running(s, tracker, info(0.97, 0.95), "", NOW, forced=True).ok
    # paid overage and a limit Anthropic closed still stop it
    overage = {**info(1.0, 1.0), "isUsingOverage": True}
    assert not check_running(s, tracker, overage, "", NOW, forced=True).ok
    rejected = info(1.0, 0.95, status="rejected")
    assert not check_running(s, tracker, rejected, "", NOW, forced=True).ok
    tracker.apply(rejected, "run", NOW)
    blocked = check_forced(s, tracker, NOW, allow_stale=False)
    assert not blocked.ok and blocked.until and not blocked.need_probe
    assert check_forced(s, tracker, NOW + 1800, allow_stale=False).need_probe


def test_force_waiting_task_over_cap_hours_and_pause(client, env):
    write_state(env["state"], five_hour=0.955, seven_day=0.93)
    project_id, _ = create_project(client, env)
    other = add_task(client, project_id, "Ordinary")
    task_id = add_task(client, project_id, "Urgent TURNS:3", run_after="2099-01-01T00:00:00+00:00")
    wait_until(lambda: client.get("/api/status").json()["scheduler"]["state"] == "waiting",
               what="the scheduler to stop at the thresholds")
    hour = time.gmtime().tm_hour
    off = f"{(hour + 5) % 24:02d}:00-{(hour + 6) % 24:02d}:00"
    assert client.patch("/api/settings", json={"active_hours": off, "timezone": "UTC"}).status_code == 200
    client.post("/api/scheduler/pause")

    assert client.post(f"/api/tasks/{task_id}/force").status_code == 200
    assert client.get(f"/api/tasks/{task_id}").json()["task"]["forced"] == 1
    data = wait_for(client, task_id, {"done", "failed", "todo"})
    assert data["task"]["status"] == "done" and len(data["runs"]) == 1, data  # went over 90% without a pause
    assert data["task"]["forced"] == 0
    time.sleep(1)
    assert client.get(f"/api/tasks/{other}").json()["task"]["status"] == "queued"  # only the forced one ran


def test_force_resumes_paused_task_and_running_one_passes_cap(client, env):
    write_state(env["state"], seven_day=0.80)
    project_id, _ = create_project(client, env)
    task_id = add_task(client, project_id, "Big BIGWEEK TURNS:6 SLOW:0.3")
    assert wait_for(client, task_id, {"paused", "done", "failed"})["task"]["status"] == "paused"
    assert client.post(f"/api/tasks/{task_id}/force").status_code == 200
    data = wait_for(client, task_id, {"done", "failed"})
    assert data["task"]["status"] == "done" and data["runs"][0]["kind"] == "resume", data

    write_state(env["state"], seven_day=0.80)
    client.post("/api/usage/probe")
    second_project, _ = create_project(client, env, name="second")
    running = add_task(client, second_project, "SLOW:1 TURNS:4 BIGWEEK", queue=False)
    assert client.post(f"/api/tasks/{running}/force").status_code == 200
    assert client.post(f"/api/tasks/{running}/force").status_code == 200  # pressing twice is harmless
    data = wait_for(client, running, {"done", "failed", "paused"}, timeout=60)
    assert data["task"]["status"] == "done" and len(data["runs"]) == 1, data


def test_force_cannot_beat_the_real_limit(client, env):
    write_state(env["state"], five_resets=time.time() + 3600)
    project_id, _ = create_project(client, env)
    task_id = add_task(client, project_id, "REJECT TURNS:1", queue=False)
    client.post(f"/api/tasks/{task_id}/force")
    data = wait_for(client, task_id, {"paused", "done", "failed"})
    assert data["task"]["status"] == "paused" and data["task"]["forced"] == 1
    client.post(f"/api/tasks/{task_id}/force")
    # Wait for the scheduler's decision on this very task instead of a fixed pause: under load (the full test run
    # on a small server) its tick can come later than any fixed sleep. Only check_forced, picking a forced queued
    # task, gives a reason naming Anthropic, and no such task existed before this press.
    def waits_for_anthropic():
        state = client.get("/api/status").json()["scheduler"]
        return state if state["state"] == "waiting" and "Anthropic" in state["reason"] else None

    sched = wait_until(waits_for_anthropic, what="the scheduler to wait for Anthropic's limit")
    assert sched["until"]
    data = client.get(f"/api/tasks/{task_id}").json()
    assert data["task"]["status"] == "queued" and len(data["runs"]) == 1, data  # it decided to wait, not to start
    client.post(f"/api/tasks/{task_id}/unqueue")
    assert client.get(f"/api/tasks/{task_id}").json()["task"]["forced"] == 0
    manual = add_task(client, project_id, "Buy a domain", queue=False, kind="manual")
    assert client.post(f"/api/tasks/{manual}/force").status_code == 409


def test_force_session_and_cloud_message(client, env, monkeypatch):
    import app.cloud as cloud_module

    fired = []

    def fake_fire(url, token, text, timeout=60):
        fired.append(text)
        return {"ok": True, "session_id": "session_01FORCED", "url": "https://claude.ai/code/session_01FORCED"}

    monkeypatch.setattr(cloud_module, "fire_routine", fake_fire)
    write_state(env["state"], seven_day=0.95)
    project_id, _ = create_project(client, env)
    r = client.post("/api/sessions", json={"project_id": project_id, "prompt": "Hello TURNS:1"}).json()
    time.sleep(1.5)
    session = client.get(f"/api/sessions/{r['session_id']}").json()["session"]
    assert session["task_status"] == "queued" and session["forced"] is False
    client.post(f"/api/tasks/{r['task_id']}/force")
    assert wait_for(client, r["task_id"], {"done", "failed"})["task"]["status"] == "done"

    url = "https://api.anthropic.com/v1/claude_code/routines/trig_01ABC/fire"
    assert client.put(f"/api/projects/{project_id}/cloud",
                      json={"fire_url": url, "token": "sk-ant-oat01-" + "t" * 40}).status_code == 200
    for text in ("First", "Urgent"):
        client.post("/api/sessions", json={"project_id": project_id, "prompt": text, "where": "cloud"})
    time.sleep(1)
    pending = {m["text"]: m["id"] for m in client.get("/api/cloud").json()["pending"]}
    assert not fired and set(pending) == {"First", "Urgent"}
    assert client.post(f"/api/cloud/messages/{pending['Urgent']}/force").status_code == 200
    deadline = time.time() + 10
    while not fired and time.time() < deadline:
        time.sleep(0.1)
    time.sleep(0.5)
    assert fired == ["Urgent"]
    assert client.post(f"/api/cloud/messages/{pending['Urgent']}/force").status_code == 409
