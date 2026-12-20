"""The project's “Deploy” button: the configured command runs in the project folder, in the background."""
import json
import os
import signal
import time

from conftest import make_repo

from app.deploys import state_key


def create_project(client, env, name="dep", **config):
    path = make_repo(env["projects"] / name)
    r = client.post("/api/projects", json={"name": name, "path": str(path), "config": config})
    assert r.status_code == 200, r.text
    return r.json()["id"], path


def wait_deploy(client, pid, timeout=20.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        d = client.get(f"/api/projects/{pid}/deploy").json()
        if d["deploy"] and not d["deploy"]["running"] and d["deploy"]["status"] != "running":
            return d
        time.sleep(0.1)
    raise AssertionError(f"deploy stuck: {d}")


def test_deploy_runs_command(client, env):
    pid, path = create_project(client, env, deploy_cmd='echo "deployed in $(pwd)"; echo "pw=${NIGHTSHIFT_PASSWORD:-none}"')
    project = client.get(f"/api/projects/{pid}").json()
    assert project["deploy"] is None and project["config"]["deploy_require_clean"] is True
    r = client.post(f"/api/projects/{pid}/deploy")
    assert r.status_code == 200, r.text
    assert r.json()["deploy"]["status"] == "running" and r.json()["deploy"]["rev"]
    d = wait_deploy(client, pid)
    assert d["deploy"]["status"] == "success" and d["deploy"]["exit_code"] == 0
    assert f"deployed in {path}" in d["log"]
    assert "pw=none" in d["log"]  # the service password does not reach the command
    assert "log_file" not in d["deploy"]
    assert client.get(f"/api/projects/{pid}").json()["deploy"]["status"] == "success"
    activity = client.get(f"/api/activity?project_id={pid}&limit=10").json()["items"]
    assert any("deploy succeeded" in a["message"] for a in activity)


def test_deploy_failure_and_guards(client, env):
    pid, path = create_project(client, env, "dep2")
    r = client.post(f"/api/projects/{pid}/deploy")
    assert r.status_code == 409 and "No deploy command" in r.json()["detail"]

    assert client.patch(f"/api/projects/{pid}", json={"config": {"deploy_cmd": "echo oops; exit 3"}}).status_code == 200
    (path / "dirty.txt").write_text("x")
    r = client.post(f"/api/projects/{pid}/deploy")
    assert r.status_code == 409 and "uncommitted" in r.json()["detail"]

    assert client.patch(f"/api/projects/{pid}", json={"config": {"deploy_require_clean": False}}).status_code == 200
    assert client.post(f"/api/projects/{pid}/deploy").status_code == 200
    d = wait_deploy(client, pid)
    assert d["deploy"]["status"] == "failed" and d["deploy"]["exit_code"] == 3
    assert "code 3" in d["deploy"]["error"] and "oops" in d["log"]
    activity = client.get(f"/api/activity?project_id={pid}&limit=10").json()["items"]
    assert any(a["level"] == "error" and "deploy failed" in a["message"] for a in activity)


def test_one_deploy_at_a_time_and_timeout(client, env):
    pid, _ = create_project(client, env, "dep3", deploy_cmd="sleep 30", deploy_timeout_min=1)
    assert client.post(f"/api/projects/{pid}/deploy").status_code == 200
    r = client.post(f"/api/projects/{pid}/deploy")
    assert r.status_code == 409 and "already being deployed" in r.json()["detail"]
    # while it runs the queue starts nothing in the project
    task_id = client.post(f"/api/projects/{pid}/tasks", json={"prompt": "do it", "queue": True}).json()["id"]
    time.sleep(1.0)
    queue = client.get("/api/queue").json()["items"]
    item = next(i for i in queue if i["id"] == task_id)
    assert item["status"] == "queued" and item["blocked"] == "the project is being deployed"
    # stop it the way a timeout does
    proc = client.app_ref.state.deploys.running[pid]
    os.killpg(proc.pid, signal.SIGTERM)
    d = wait_deploy(client, pid)
    assert d["deploy"]["status"] == "failed"


def test_config_validation(client, env):
    pid, _ = create_project(client, env, "dep4")
    r = client.patch(f"/api/projects/{pid}", json={"config": {"deploy_timeout_min": 601}})
    assert r.status_code == 400
    r = client.patch(f"/api/projects/{pid}", json={"config": {"deploy_cmd": "  make deploy  "}})
    assert client.get(f"/api/projects/{pid}").json()["config"]["deploy_cmd"] == "make deploy"


def test_recover_and_restart_marks(client, env):
    pid, _ = create_project(client, env, "dep5")
    app = client.app_ref
    settings, deploys = app.state.settings, app.state.deploys
    settings.set_internal(state_key(pid), json.dumps({"status": "running", "started_at": "x", "log_file": "nope.log"}))
    deploys.recover()
    assert deploys.public(pid)["status"] == "interrupted"
    # a restart asked while a deploy runs (Nightshift deploying itself) ends that deploy as “restarted”
    settings.set_internal(state_key(pid), json.dumps({"status": "running", "started_at": "x", "log_file": "nope.log"}))
    deploys.running[pid] = None
    try:
        assert deploys.mark_restart() == [pid]
    finally:
        deploys.running.pop(pid, None)
    assert deploys.public(pid)["status"] == "restarted"
    assert deploys.log_tail(pid) == ""


def test_deploy_command_runs_in_its_own_cgroup(client, env, tmp_path):
    """With the memory fence on, the button's command runs in deploy/: the only cgroup whose processes may start
    the server's deploy units (deploy/server/caller-check), unlike runs/ (tasks) and app/ (health checks, git)."""
    from app import memguard

    root = tmp_path / "svc"
    root.mkdir()
    (root / "cgroup.controllers").write_text("cpu io memory pids\n")
    (root / "cgroup.procs").write_text(f"{os.getpid()}\n")
    (root / "cgroup.subtree_control").write_text("")
    (root / "memory.max").write_text(str(1000 * memguard.MB))
    client.app.state.scheduler.cgroups.setup(root=root)
    pid, _ = create_project(client, env, deploy_cmd='echo "shell=$$"; echo "args=$0"')
    assert client.post(f"/api/projects/{pid}/deploy").status_code == 200
    d = wait_deploy(client, pid)
    assert d["deploy"]["status"] == "success", d["log"]
    shell = d["log"].rsplit("shell=", 1)[1].split()[0]  # the first line repeats the command
    assert (root / "deploy" / "cgroup.procs").read_text().split() == [shell]  # moved itself, then ran the command
    assert "args=/bin/sh" in d["log"]  # the command itself runs as before, by /bin/sh -c
