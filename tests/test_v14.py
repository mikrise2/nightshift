"""1.4: tasks Claude proposes, the memory guard, leftovers of finished runs, branches to push and merge."""
import json
import os
import subprocess
import sys
import time

import pytest
from conftest import argv_calls, make_repo, wait_for

from app import cgroups, gitops, memguard, proposals

# memguard reads /proc on Linux and falls back to psutil elsewhere (macOS, Windows)
NEEDS_MEMORY_SOURCE = pytest.mark.skipif(not sys.platform.startswith("linux") and memguard.psutil is None,
                                         reason="needs /proc or psutil")


def create_project(client, env, name="demo", **config):
    path = make_repo(env["projects"] / name)
    r = client.post("/api/projects", json={"name": name, "path": str(path), "config": config})
    assert r.status_code == 200, r.text
    return r.json()["id"], path


# ---------------------------------------------------------------- proposed tasks
def test_parse_proposals():
    text = "Done.\n```nightshift-tasks\n" + json.dumps([
        {"title": "  Make   an export ", "prompt": "in detail", "kind": "manual", "priority": 5},
        {"title": ""}, "As a string", 42,
    ]) + "\n```"
    items = proposals.parse(text)
    assert items == [
        {"title": "Make an export", "prompt": "in detail", "kind": "manual", "priority": 1},
        {"title": "As a string", "prompt": "", "kind": "claude", "priority": 0},
    ]
    assert proposals.parse("no block") == []
    assert proposals.parse("```nightshift-tasks\nnot json\n```") == []
    assert proposals.parse('```nightshift-tasks\n{"tasks": [{"title": "A"}]}\n```')[0]["title"] == "A"
    assert proposals.is_duplicate("Fix the Android export!", ["fix the android export"])
    assert not proposals.is_duplicate("Add a voice", ["Fix the Android export"])


def test_session_end_proposes_tasks(client, env):
    pid, _ = create_project(client, env, "props")
    client.post(f"/api/projects/{pid}/tasks", json={"title": "Existing task"})
    task_id = client.post(f"/api/projects/{pid}/tasks", json={"prompt": "PROPOSE do it", "queue": True}).json()["id"]
    wait_for(client, task_id, {"done"})
    # the run was asked for the block
    argv = [c["argv"] for c in argv_calls(env) if "argv" in c and "PROPOSE do it" in c["argv"]][0]
    assert "nightshift-tasks" in argv[argv.index("--append-system-prompt") + 1]
    tasks = client.get(f"/api/projects/{pid}/tasks").json()["tasks"]
    proposed = {t["title"]: t for t in tasks if t["status"] == "proposed"}
    assert set(proposed) == {"Fix the Android export", "Check on a phone"}  # the duplicate is skipped
    android = proposed["Fix the Android export"]
    assert android["proposed_by"] == task_id and android["proposed_by_title"] and android["priority"] == 1
    assert proposed["Check on a phone"]["kind"] == "manual"
    activity = client.get(f"/api/activity?project_id={pid}&limit=20").json()["items"]
    assert any("Claude proposed tasks: 2" in a["message"] for a in activity)
    # "queue all" leaves proposals alone
    assert client.post(f"/api/projects/{pid}/queue-all").status_code == 200
    assert client.get(f"/api/tasks/{android['id']}").json()["task"]["status"] == "proposed"
    # approve into the queue, reject the other one
    assert client.post(f"/api/tasks/{android['id']}/approve", json={"queue": True}).status_code == 200
    assert client.get(f"/api/tasks/{android['id']}").json()["task"]["status"] in ("queued", "running", "done")
    manual = proposed["Check on a phone"]["id"]
    assert client.post(f"/api/tasks/{manual}/reject").status_code == 200
    assert client.get(f"/api/tasks/{manual}").status_code == 404
    assert client.post(f"/api/tasks/{android['id']}/reject").status_code == 400  # no longer a proposal


def test_proposals_can_be_turned_off(client, env):
    client.patch("/api/settings", json={"propose_prompt": ""})
    pid, _ = create_project(client, env, "noprops")
    task_id = client.post(f"/api/projects/{pid}/tasks", json={"prompt": "PROPOSE do it", "queue": True}).json()["id"]
    wait_for(client, task_id, {"done"})
    tasks = client.get(f"/api/projects/{pid}/tasks").json()["tasks"]
    assert not [t for t in tasks if t["status"] == "proposed"]


# ---------------------------------------------------------------- memory
@NEEDS_MEMORY_SOURCE
def test_memory_reading_works_here():
    mem = memguard.read()
    assert mem is not None and mem.limit > 0 and 0 <= mem.used <= mem.limit * 2


def test_memory_guard_pauses_newest_run(client, env, monkeypatch):
    from app.scheduler import MEMORY_REASON

    sched = client.app.state.scheduler
    client.patch("/api/settings", json={"max_parallel": 2, "mem_start_pct": 100})
    a, _ = create_project(client, env, "mem-a")
    b, _ = create_project(client, env, "mem-b")
    first = client.post(f"/api/projects/{a}/tasks", json={"prompt": "TURNS:30 SLOW:0.5 first", "queue": True}).json()["id"]
    wait_for(client, first, {"running"})
    sched.handles[first].started -= 300  # as if it had been running a while (the warm-up is over)
    sched.wake()
    second = client.post(f"/api/projects/{b}/tasks", json={"prompt": "TURNS:30 SLOW:0.5 second", "queue": True}).json()["id"]
    wait_for(client, second, {"running"})

    hot = memguard.MemState(used=790 * memguard.MB, limit=800 * memguard.MB, pressure=40.0, source="cgroup")
    monkeypatch.setattr(memguard, "read", lambda: hot)
    s = sched.settings.all()
    for i in range(sched.MEM_STRIKES):
        client.portal.call(sched._memory_check, s, time.time() + 15 * (i + 1))  # in the app's loop, like ticks
    paused = wait_for(client, second, {"paused"}, timeout=60)["task"]
    assert paused["wait_reason"].startswith(MEMORY_REASON) and paused["next_kind"] == "resume"
    assert client.get(f"/api/tasks/{first}").json()["task"]["status"] == "running"  # the older one goes on
    assert sched._memory_block(s, time.time())  # nothing new starts next to it for a while
    status = client.get("/api/status").json()
    assert status["memory"]["limit_mb"] == 800

    # memory is fine again and the other run is over: the paused one comes back by itself, same session
    monkeypatch.setattr(memguard, "read", lambda: memguard.MemState(100 * memguard.MB, 800 * memguard.MB, 0.0, "cgroup"))
    client.post(f"/api/tasks/{first}/stop")
    wait_for(client, first, {"todo", "done"}, timeout=90)
    sched._mem_calm_until = 0
    sched.wake()
    done = wait_for(client, second, {"done"}, timeout=120)
    assert done["runs"][0]["kind"] == "resume"


def test_memory_gate_holds_second_start(client, env, monkeypatch):
    sched = client.app.state.scheduler
    client.patch("/api/settings", json={"max_parallel": 2, "mem_start_pct": 60})
    monkeypatch.setattr(memguard, "read", lambda: memguard.MemState(600 * memguard.MB, 800 * memguard.MB, 1.0, "cgroup"))
    a, _ = create_project(client, env, "gate-a")
    b, _ = create_project(client, env, "gate-b")
    first = client.post(f"/api/projects/{a}/tasks", json={"prompt": "TURNS:20 SLOW:0.5 first", "queue": True}).json()["id"]
    wait_for(client, first, {"running"})  # the first run always starts
    second = client.post(f"/api/projects/{b}/tasks", json={"prompt": "second", "queue": True}).json()["id"]
    time.sleep(2)
    assert client.get(f"/api/tasks/{second}").json()["task"]["status"] == "queued"
    assert "once it is clear" in client.get("/api/status").json()["scheduler"]["reason"]  # warm-up of the first
    sched.handles[first].started -= 300
    sched.wake()
    time.sleep(1.5)
    assert client.get(f"/api/tasks/{second}").json()["task"]["status"] == "queued"
    assert "waits for memory" in client.get("/api/status").json()["scheduler"]["reason"]
    client.post(f"/api/tasks/{first}/stop")
    wait_for(client, second, {"done"}, timeout=90)
    assert sched.memory is not None


@NEEDS_MEMORY_SOURCE
def test_leftovers_of_a_run_are_stopped(tmp_path):
    env = dict(os.environ, **{memguard.RUN_MARK: "987654"})
    # a daemon in its own session (like pg_ctl's postgres) and a plain child
    code = ("import os,subprocess,sys,time\n"
            "subprocess.Popen([sys.executable,'-c','import time; time.sleep(120)'], start_new_session=True)\n"
            "time.sleep(120)\n")
    proc = subprocess.Popen([sys.executable, "-c", code], env=env, start_new_session=True)
    for _ in range(50):
        if len(memguard.run_processes(987654)) >= 2:
            break
        time.sleep(0.1)
    assert len(memguard.run_processes(987654)) >= 2
    found = memguard.kill_leftovers(987654, proc.pid, grace=3)
    assert found >= 2
    proc.wait(timeout=5)
    time.sleep(0.3)
    assert memguard.run_processes(987654) == []


class _FakeProc:
    def __init__(self, pid, environ):
        self.pid = pid
        self.info = {"pid": pid, "environ": environ}


def _no_proc(monkeypatch, tmp_path):
    monkeypatch.setattr(memguard, "PROC", tmp_path / "no-proc")  # as on a Mac: no /proc at all
    monkeypatch.setattr(memguard, "cgroup_dir", lambda: None)


def test_memory_reading_falls_back_to_psutil(monkeypatch, tmp_path):
    _no_proc(monkeypatch, tmp_path)

    class FakePsutil:
        @staticmethod
        def virtual_memory():
            return type("VM", (), {"total": 16000 * memguard.MB, "available": 6000 * memguard.MB})()

    monkeypatch.setattr(memguard, "psutil", FakePsutil)
    mem = memguard.read()
    assert mem is not None and mem.source == "system" and mem.pressure == -1.0
    assert mem.limit == 16000 * memguard.MB and mem.used == 10000 * memguard.MB

    monkeypatch.setattr(memguard, "psutil", None)  # neither /proc nor psutil: no reading, no guard
    assert memguard.read() is None


def test_run_processes_falls_back_to_psutil(monkeypatch, tmp_path):
    _no_proc(monkeypatch, tmp_path)
    me = os.getpid()
    procs = [
        _FakeProc(101, {memguard.RUN_MARK: "42", "PATH": "/bin"}),
        _FakeProc(102, {memguard.RUN_MARK: "421"}),           # another run
        _FakeProc(103, None),                                 # AccessDenied: psutil leaves None
        _FakeProc(104, {}),
        _FakeProc(me, {memguard.RUN_MARK: "42"}),             # Nightshift itself never counts
        _FakeProc(105, {memguard.RUN_MARK: "42"}),
    ]

    class FakePsutil:
        @staticmethod
        def process_iter(attrs):
            assert "environ" in attrs
            return iter(procs)

    monkeypatch.setattr(memguard, "psutil", FakePsutil)
    assert memguard.run_processes(42) == [101, 105]

    class Broken:
        @staticmethod
        def process_iter(attrs):
            raise RuntimeError("boom")

    monkeypatch.setattr(memguard, "psutil", Broken)
    assert memguard.run_processes(42) == []
    monkeypatch.setattr(memguard, "psutil", None)
    assert memguard.run_processes(42) == []


def test_leftovers_are_stopped_through_psutil(monkeypatch, tmp_path):
    if memguard.psutil is None:
        pytest.skip("psutil is not installed")
    if os.name == "nt":
        pytest.skip("kill_leftovers does nothing on Windows")
    _no_proc(monkeypatch, tmp_path)  # the real psutil, the way it runs on a Mac
    env = dict(os.environ, **{memguard.RUN_MARK: "987655"})
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"], env=env,
                            start_new_session=True)
    try:
        for _ in range(50):
            if proc.pid in memguard.run_processes(987655):
                break
            time.sleep(0.1)
        assert proc.pid in memguard.run_processes(987655)
        assert memguard._alive(proc.pid)
        assert memguard.kill_leftovers(987655, None, grace=3) >= 1
        proc.wait(timeout=5)
        assert not memguard._alive(proc.pid)
        assert memguard.run_processes(987655) == []
    finally:
        if proc.poll() is None:
            proc.kill()


# ---------------------------------------------------------------- branches
def _git(path, *args):
    res = subprocess.run(["git", "-C", str(path), *args], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    return res.stdout.strip()


def _setup_branches(tmp_path):
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    seed = tmp_path / "seed"
    subprocess.run(["git", "clone", "-q", str(origin), str(seed)], check=True, capture_output=True)
    for repo in (seed,):
        _git(repo, "config", "user.email", "t@t")
        _git(repo, "config", "user.name", "T")
    (seed / "app.txt").write_text("one\ntwo\nthree\n")
    _git(seed, "checkout", "-q", "-b", "main")
    _git(seed, "add", "-A")
    _git(seed, "commit", "-qm", "init")
    _git(seed, "push", "-q", "origin", "main")
    # a branch pushed to GitHub by a cloud session, never merged
    _git(seed, "checkout", "-q", "-b", "fix/remote")
    (seed / "remote.txt").write_text("fix\n")
    _git(seed, "add", "-A")
    _git(seed, "commit", "-qm", "remote fix")
    _git(seed, "push", "-q", "origin", "fix/remote")
    # a branch whose change conflicts with main
    _git(seed, "checkout", "-q", "main")
    _git(seed, "checkout", "-q", "-b", "fix/conflict")
    (seed / "app.txt").write_text("one\nTWO (branch)\nthree\n")
    _git(seed, "commit", "-qam", "conflicting")
    _git(seed, "push", "-q", "origin", "fix/conflict")
    # a branch squash-merged on GitHub: its content is already in main
    _git(seed, "checkout", "-q", "main")
    _git(seed, "checkout", "-q", "-b", "fix/squashed")
    (seed / "squash.txt").write_text("s\n")
    _git(seed, "add", "-A")
    _git(seed, "commit", "-qm", "squash me")
    _git(seed, "push", "-q", "origin", "fix/squashed")
    _git(seed, "checkout", "-q", "main")
    (seed / "squash.txt").write_text("s\n")
    (seed / "app.txt").write_text("one\nTWO (main)\nthree\n")
    _git(seed, "add", "-A")
    _git(seed, "commit", "-qm", "squashed fix/squashed + main change")
    _git(seed, "push", "-q", "origin", "main")
    # the server's working copy with a local commit on main and a local branch, neither pushed
    work = tmp_path / "work"
    subprocess.run(["git", "clone", "-q", str(origin), str(work)], check=True, capture_output=True)
    _git(work, "config", "user.email", "t@t")
    _git(work, "config", "user.name", "T")
    (work / "local.txt").write_text("auto-commit of a task\n")
    _git(work, "add", "-A")
    _git(work, "commit", "-qm", "task result")
    _git(work, "checkout", "-q", "-b", "feat/local")
    (work / "feature.txt").write_text("f\n")
    _git(work, "add", "-A")
    _git(work, "commit", "-qm", "feature")
    _git(work, "checkout", "-q", "main")
    return origin, work


def test_branch_report_push_and_merge(tmp_path):
    origin, work = _setup_branches(tmp_path)
    report = gitops.branch_report(work)
    names = {b["name"]: b for b in report["branches"]}
    assert report["main"] == "main" and report["has_remote"]
    assert set(names) == {"main", "feat/local", "fix/remote", "fix/conflict"}  # fix/squashed is already in main
    assert names["main"]["is_main"] and names["main"]["unpushed"] == 1
    assert names["feat/local"]["unpushed"] == 2 and names["feat/local"]["unmerged"] == 1  # it sits on the unpushed main
    assert names["fix/remote"]["remote"] and names["fix/remote"]["unmerged"] == 1 and not names["fix/remote"]["conflict"]
    assert names["fix/conflict"]["conflict"] and names["fix/conflict"]["conflict_files"] == ["app.txt"]

    assert gitops.push_branch(work, "refs/heads/main") is None
    assert gitops.push_branch(work, "refs/heads/../x") == "Invalid branch"
    report = gitops.branch_report(work)
    assert "main" not in {b["name"] for b in report["branches"]}

    # merge a remote branch into main: main is checked out in the project folder
    (work / "notes.txt").write_text("untracked notes survive\n")
    result = gitops.merge_branch(work, "refs/remotes/origin/fix/remote")
    assert result["ok"] and result["merged"] and result["pushed"], result
    assert (work / "remote.txt").exists() and (work / "notes.txt").exists()
    assert _git(origin, "rev-parse", "main") == _git(work, "rev-parse", "main")

    # a conflict is reported and leaves nothing half-merged
    result = gitops.merge_branch(work, "refs/remotes/origin/fix/conflict")
    assert not result["ok"] and result["conflict"] and "app.txt" in result["files"]
    assert subprocess.run(["git", "-C", str(work), "rev-parse", "-q", "--verify", "MERGE_HEAD"],
                          capture_output=True).returncode != 0
    assert _git(work, "status", "--porcelain", "--untracked-files=no") == ""

    # with the project folder on another branch the merge happens in a temporary worktree
    _git(work, "checkout", "-q", "feat/local")
    result = gitops.merge_branch(work, "refs/heads/feat/local")
    assert result["ok"] and result["pushed"], result
    assert _git(work, "rev-parse", "--abbrev-ref", "HEAD") == "feat/local"
    assert len(_git(work, "worktree", "list").splitlines()) == 1
    names = {b["name"] for b in gitops.branch_report(work)["branches"]}
    assert names == {"fix/conflict"}


def test_branches_api(client, env, tmp_path):
    origin, work = _setup_branches(tmp_path)
    r = client.post("/api/projects", json={"name": "br", "path": str(work)})
    pid = r.json()["id"]
    data = client.get(f"/api/projects/{pid}/branches").json()
    assert {b["name"] for b in data["branches"]} == {"main", "feat/local", "fix/remote", "fix/conflict"}
    data = client.post(f"/api/projects/{pid}/branches/merge", json={"ref": "refs/remotes/origin/fix/remote"}).json()
    assert data["result"]["pushed"] and "fix/remote" not in {b["name"] for b in data["branches"]}
    r = client.post(f"/api/projects/{pid}/branches/merge", json={"ref": "refs/remotes/origin/fix/conflict"})
    assert r.status_code == 409 and "Merge conflict" in r.json()["detail"]
    data = client.post(f"/api/projects/{pid}/branches/push", json={"ref": "refs/heads/feat/local"}).json()
    feat = [b for b in data["branches"] if b["name"] == "feat/local"][0]
    assert feat["unpushed"] == 0 and feat["unmerged"] == 1
    summary = [p for p in client.get("/api/projects").json()["projects"] if p["id"] == pid][0]["branches"]
    assert summary == {"unpushed": 0, "unmerged": 2, "conflicts": 1}
    activity = client.get(f"/api/activity?project_id={pid}&limit=20").json()["items"]
    assert any("merged into main" in a["message"] for a in activity)


def test_stopped_run_reported_as_success_is_not_done(client, env):
    """The CLI may answer our SIGINT with a “success” result: the task is stopped, not done."""
    pid, _ = create_project(client, env, "sigok")
    task_id = client.post(f"/api/projects/{pid}/tasks", json={"prompt": "TURNS:30 SLOW:0.5 SIGOK work", "queue": True}).json()["id"]
    wait_for(client, task_id, {"running"})
    time.sleep(1.0)
    assert client.post(f"/api/tasks/{task_id}/stop").status_code == 200
    data = wait_for(client, task_id, {"todo", "done"}, timeout=90)
    task = data["task"]
    assert task["status"] == "todo" and task["next_kind"] == "resume", task
    assert data["runs"][0]["status"] == "stopped"


def test_single_run_that_stalls_the_service_is_stopped(client, env, monkeypatch):
    sched = client.app.state.scheduler
    pid, _ = create_project(client, env, "starve")
    # long enough (~80 s) not to end on its own on a loaded machine; the stop cuts it within a turn
    task_id = client.post(f"/api/projects/{pid}/tasks", json={"prompt": "TURNS:40 SLOW:2 heavy tests", "queue": True}).json()["id"]
    wait_for(client, task_id, {"running"})
    handle = sched.handles[task_id]
    # A run stalls after it has started working: before the CLI's init line there is no session to resume
    # (a slow start on a loaded machine), and the task would be requeued from scratch instead.
    deadline = time.time() + 30
    while not handle.saw_init and time.time() < deadline:
        time.sleep(0.1)
    assert handle.saw_init and not handle.stop_mode
    run_id = handle.run_id
    # a “test database” the run started, in its own session like pg_ctl's postgres
    env_mark = dict(os.environ, **{memguard.RUN_MARK: str(run_id)})
    tool = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"], env=env_mark, start_new_session=True)
    stalled = memguard.MemState(700 * memguard.MB, 800 * memguard.MB, 85.0, "cgroup")
    monkeypatch.setattr(memguard, "read", lambda: stalled)
    s = sched.settings.all()
    for i in range(sched.MEM_STARVE_STRIKES):
        client.portal.call(sched._memory_check, s, time.time() + 15 * (i + 1))
    assert tool.wait(timeout=10) is not None  # its tools are killed at once
    data = wait_for(client, task_id, {"todo"}, timeout=90)
    task = data["task"]
    assert "is short of" in task["last_error"] and task["next_kind"] == "resume", task
    assert data["runs"][0]["status"] == "stopped"


def _fake_cgroup(tmp_path):
    root = tmp_path / "svc"
    root.mkdir()
    (root / "cgroup.controllers").write_text("cpu io memory pids\n")
    (root / "cgroup.procs").write_text(f"{os.getpid()}\n")
    (root / "cgroup.subtree_control").write_text("")
    (root / "memory.high").write_text(str(800 * memguard.MB))
    (root / "memory.max").write_text(str(1000 * memguard.MB))
    return root


def test_run_cgroups_fence(tmp_path):
    root = _fake_cgroup(tmp_path)
    cg = cgroups.RunCgroups()
    cg.setup(root=root)
    assert cg.active and cg.limit == 640 * memguard.MB
    assert (root / "app" / "cgroup.procs").read_text().strip() == str(os.getpid())  # Nightshift moved to app/
    assert "memory" in (root / "cgroup.subtree_control").read_text()
    assert "memory" in (root / "runs" / "cgroup.subtree_control").read_text()  # per-run accounting
    assert (root / "runs" / "memory.max").read_text() == str(640 * memguard.MB)
    cg.setup(limit_mb=300)  # a new limit from the settings
    assert (root / "runs" / "memory.max").read_text() == str(300 * memguard.MB) and cg.limit == 300 * memguard.MB

    proc = subprocess.Popen(cg.wrap(7, [sys.executable, "-c", "import time; time.sleep(30)"]))
    for _ in range(50):
        if cg.processes(7):
            break
        time.sleep(0.1)
    assert cg.processes(7) == [proc.pid]  # the shell put itself into runs/run-7, then became the command
    assert cg.kill_all(7) == 1
    assert proc.wait(timeout=5) == -9

    (root / "runs" / "memory.current").write_text(str(500 * memguard.MB))
    (root / "runs" / "memory.stat").write_text(f"anon {300 * memguard.MB}\ninactive_file {100 * memguard.MB}\n")
    mem = cg.reading()
    assert mem.source == "runs" and mem.used == 400 * memguard.MB and mem.limit == 300 * memguard.MB
    (root / "runs" / "run-7" / "memory.events").write_text("low 0\nhigh 0\nmax 4\noom 1\noom_kill 2\n")
    assert cg.oom_kills(7) == 2


def test_only_the_service_cgroup_itself_is_set_up(tmp_path, monkeypatch):
    """Tests run by a task (runs/run-<id>) or by the deploy button (deploy/) start apps of their own: those must not
    move processes or create cgroups there, even though the folder is writable for them."""
    for name in ("run-7", "deploy", "app"):
        (tmp_path / name).mkdir()
        root = _fake_cgroup(tmp_path / name).rename(tmp_path / name / name)  # named like the cgroup it stands for
        monkeypatch.setattr(memguard, "cgroup_dir", lambda root=root: root)
        cg = cgroups.RunCgroups()
        cg.setup()
        assert not cg.active and not (root / "app").exists() and not (root / "runs").exists(), name
    (tmp_path / "x").mkdir()
    service = _fake_cgroup(tmp_path / "x").rename(tmp_path / "x" / "nightshift.service")
    monkeypatch.setattr(memguard, "cgroup_dir", lambda: service)
    cg = cgroups.RunCgroups()
    cg.setup()
    assert cg.active and (service / "app").is_dir() and (service / "runs").is_dir()


def test_no_delegated_cgroup_changes_nothing(tmp_path):
    root = _fake_cgroup(tmp_path)
    (root / "cgroup.controllers").write_text("cpu io pids\n")  # memory not available to us
    cg = cgroups.RunCgroups()
    cg.setup(root=root)
    assert not cg.active and cg.wrap(1, ["claude"]) == ["claude"] and cg.reading() is None


def test_runs_start_inside_their_cgroup(client, env, tmp_path):
    sched = client.app.state.scheduler
    root = _fake_cgroup(tmp_path)
    sched.cgroups.setup(root=root)
    pid, _ = create_project(client, env, "fenced")
    task_id = client.post(f"/api/projects/{pid}/tasks", json={"prompt": "do it", "queue": True}).json()["id"]
    data = wait_for(client, task_id, {"done"})
    run = data["runs"][0]
    procs = root / "runs" / f"run-{run['id']}" / "cgroup.procs"
    assert procs.read_text().split() == [str(run["pid"])]
    # its shell commands raise their own OOM score
    assert (env["cfg"].data_dir / "tool-env.sh").read_text().startswith("echo 1000 > /proc/self/oom_score_adj")


def test_merges_clicked_in_a_row_run_one_after_another(client, env, tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    origin, work = _setup_branches(tmp_path)
    pid = client.post("/api/projects", json={"name": "race", "path": str(work)}).json()["id"]
    client.get(f"/api/projects/{pid}/branches")
    refs = ["refs/remotes/origin/fix/remote", "refs/heads/feat/local"]
    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda ref: client.post(f"/api/projects/{pid}/branches/merge", json={"ref": ref}), refs))
    assert [r.status_code for r in responses] == [200, 200], [r.text for r in responses]
    assert all(r.json()["result"]["pushed"] for r in responses)  # no push lost to a race
    for ref in ("fix/remote", "feat/local"):
        name = ref if ref == "feat/local" else f"refs/remotes/origin/{ref}"
        assert subprocess.run(["git", "-C", str(work), "merge-base", "--is-ancestor", name, "origin/main"]).returncode == 0
    assert _git(origin, "rev-parse", "main") == _git(work, "rev-parse", "main")


def test_resolve_conflict_task_is_created_once(client, env, tmp_path):
    origin, work = _setup_branches(tmp_path)
    pid = client.post("/api/projects", json={"name": "resolve", "path": str(work)}).json()["id"]
    client.patch("/api/settings", json={"scheduler_paused": True})  # keep the task in the queue
    ref = "refs/remotes/origin/fix/conflict"
    first = client.post(f"/api/projects/{pid}/branches/resolve", json={"ref": ref}).json()
    second = client.post(f"/api/projects/{pid}/branches/resolve", json={"ref": ref}).json()
    assert first["created"] and not second["created"] and first["task_id"] == second["task_id"]
    task = client.get(f"/api/tasks/{first['task_id']}").json()["task"]
    assert task["title"] == "Merge fix/conflict into main (conflict)" and task["status"] == "queued"
    assert "app.txt" in task["prompt"] and "origin/fix/conflict" in task["prompt"]
    branches = {b["name"]: b for b in client.get(f"/api/projects/{pid}/branches").json()["branches"]}
    assert branches["fix/conflict"]["task"] == {"id": first["task_id"], "status": "queued"}
    assert branches["fix/remote"]["task"] is None
    assert client.post(f"/api/projects/{pid}/branches/resolve", json={"ref": "refs/heads/nope"}).status_code == 404


def test_branch_buttons_wait_for_a_running_task_and_an_unfinished_merge(client, env, tmp_path):
    origin, work = _setup_branches(tmp_path)
    pid = client.post("/api/projects", json={"name": "busy", "path": str(work)}).json()["id"]
    task_id = client.post(f"/api/projects/{pid}/tasks", json={"prompt": "TURNS:30 SLOW:0.5 work", "queue": True}).json()["id"]
    wait_for(client, task_id, {"running"})
    data = client.get(f"/api/projects/{pid}/branches").json()
    assert data["busy"]["task_id"] == task_id
    r = client.post(f"/api/projects/{pid}/branches/merge", json={"ref": "refs/remotes/origin/fix/remote"})
    assert r.status_code == 409
    client.post(f"/api/tasks/{task_id}/stop")
    wait_for(client, task_id, {"todo", "done"}, timeout=90)
    # a merge left half-done in the project folder (a crashed task, a person in a terminal)
    subprocess.run(["git", "-C", str(work), "merge", "--no-edit", "origin/fix/conflict"], capture_output=True)
    data = client.get(f"/api/projects/{pid}/branches?refresh=1").json()
    assert data["merging"] and data["busy"] is None
    r = client.post(f"/api/projects/{pid}/branches/merge", json={"ref": "refs/remotes/origin/fix/remote"})
    assert r.status_code == 400 and "is not finished" in r.json()["detail"]


def test_autocommit_never_commits_conflict_markers(tmp_path):
    origin, work = _setup_branches(tmp_path)
    subprocess.run(["git", "-C", str(work), "merge", "--no-edit", "origin/fix/conflict"], capture_output=True)
    before = _git(work, "rev-parse", "HEAD")
    (work / "other.txt").write_text("the work of another task\n")
    new_head, error = gitops.commit_all(work, "task", "body")
    assert new_head is None and "a merge is not finished" in error and "app.txt" in error
    assert _git(work, "rev-parse", "HEAD") == before


def test_interrupted_merge_goes_on_before_new_work_in_the_same_folder(client, env, tmp_path):
    origin, work = _setup_branches(tmp_path)
    pid = client.post("/api/projects", json={"name": "order", "path": str(work)}).json()["id"]
    client.patch("/api/settings", json={"scheduler_paused": True})
    # a merge task was interrupted halfway: the folder is mid-merge, the task waits to be resumed
    subprocess.run(["git", "-C", str(work), "merge", "--no-edit", "origin/fix/conflict"], capture_output=True)
    merge_task = client.post(f"/api/projects/{pid}/tasks", json={"title": "Merge fix/conflict into main (conflict)",
                                                                  "prompt": "merge it"}).json()["id"]
    new_task = client.post(f"/api/projects/{pid}/tasks", json={"title": "New work", "prompt": "do something new",
                                                               "priority": 1}).json()["id"]
    db = client.app.state.db
    for t in (new_task, merge_task):
        assert client.post(f"/api/tasks/{t}/queue", json={"mode": "fresh"}).status_code == 200
    db.update("tasks", merge_task, next_kind="resume", next_prompt="go on", session_id="s-merge")
    sched = client.app.state.scheduler
    order = [r["id"] for r in sched.queue_rows() if r["project_id"] == pid]
    assert order.index(merge_task) < order.index(new_task)  # despite the new task's higher priority
    new_row = next(r for r in sched.queue_rows() if r["id"] == new_task)
    assert "is not finished" in sched.blocked_reason(new_row, time.time(), set())
    merge_row = next(r for r in sched.queue_rows() if r["id"] == merge_task)
    assert sched.blocked_reason(merge_row, time.time(), set()) is None
