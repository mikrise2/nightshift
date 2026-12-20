"""Nightshift deploying itself: self-update.sh checks the new version first and keeps the old one,
rollback.sh / the systemd rollback put it back, the service reports a rollback and confirms a good deploy."""
import asyncio
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from app import selfdeploy

ROOT = Path(__file__).resolve().parent.parent

# needs /proc, cgroups, GNU coreutils or systemd: on a Mac these are skipped, the server runs them before a deploy
LINUX_ONLY = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux only (checked on the server)")


def _run(*args, cwd=None, env=None, check=True):
    res = subprocess.run(list(args), cwd=cwd, env=env, capture_output=True, text=True)
    if check:
        assert res.returncode == 0, res.stdout + res.stderr
    return res


def _write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


@pytest.fixture()
def setup(tmp_path):
    """A project clone with a tiny “app” and a running service folder with an older version of it."""
    src = tmp_path / "src"
    for name in ("self-update.sh", "rollback.sh"):
        _write(src / "deploy" / name, (ROOT / "deploy" / name).read_text())
    _write(src / "app" / "__init__.py", "")
    _write(src / "app" / "main.py", "VERSION = 'new'\n")
    _write(src / "app" / "__main__.py",
           "import pathlib, sys\npathlib.Path('reloaded').write_text(' '.join(sys.argv[1:]))\n")
    _write(src / "static" / "index.html", "new page")
    _write(src / "requirements.txt", "fastapi\n")
    _run("git", "init", "-q", "-b", "main", cwd=src)
    _run("git", "-c", "user.name=T", "-c", "user.email=t@t", "add", "-A", cwd=src)
    _run("git", "-c", "user.name=T", "-c", "user.email=t@t", "commit", "-qm", "new", cwd=src)

    app = tmp_path / "svc"
    (app / ".venv" / "bin").mkdir(parents=True)
    os.symlink(sys.executable, app / ".venv" / "bin" / "python")
    pip = app / ".venv" / "bin" / "pip"
    pip.write_text("#!/bin/sh\necho \"$@\" >> \"$(dirname \"$0\")/pip-calls\"\n")
    pip.chmod(pip.stat().st_mode | stat.S_IEXEC)
    _write(app / "app" / "__init__.py", "")
    _write(app / "app" / "main.py", "VERSION = 'old'\n")
    _write(app / "app" / "__main__.py", (src / "app" / "__main__.py").read_text())
    _write(app / "app" / "only_old.py", "")
    _write(app / "static" / "index.html", "old page")
    _write(app / "requirements.txt", "fastapi\n")
    _write(app / ".deployed-rev", "old123\n")
    _write(app / ".env", "SECRET=1\n")
    _write(app / "data" / "nightshift.db", "db")
    env = dict(os.environ, NIGHTSHIFT_APP_DIR=str(app))
    return src, app, env


@LINUX_ONLY
def test_self_update_checks_keeps_previous_and_restarts(setup):
    src, app, env = setup
    res = _run("bash", "deploy/self-update.sh", cwd=src, env=env)
    rev = _run("git", "rev-parse", "--short", "HEAD", cwd=src).stdout.strip()
    assert (app / "app" / "main.py").read_text() == "VERSION = 'new'\n"
    assert not (app / "app" / "only_old.py").exists()  # app/ is replaced whole, no stale modules
    assert (app / "static" / "index.html").read_text() == "new page"
    assert (app / ".previous" / "app" / "main.py").read_text() == "VERSION = 'old'\n"
    assert (app / ".previous" / "static" / "index.html").read_text() == "old page"
    assert (app / ".previous" / "REV").read_text().strip() == "old123"
    assert (app / ".deployed-rev").read_text().strip() == rev
    assert (app / ".deploy-pending").exists()
    assert (app / "reloaded").read_text() == f"reload deploy {rev}"
    assert (app / ".env").read_text() == "SECRET=1\n" and (app / "data" / "nightshift.db").exists()
    assert not (app / ".deploy-stage").exists()
    assert not (app / ".venv" / "bin" / "pip-calls").exists()  # requirements did not change
    assert "Checking the new version" in res.stdout


@LINUX_ONLY
def test_broken_version_is_refused_before_anything_changes(setup):
    src, app, env = setup
    for broken in ("def broken(:\n", "import module_that_is_not_installed\n"):
        _write(src / "app" / "main.py", broken)
        _run("git", "-c", "user.name=T", "-c", "user.email=t@t", "commit", "-qam", "broken", cwd=src)
        res = _run("bash", "deploy/self-update.sh", cwd=src, env=env, check=False)
        assert res.returncode != 0 and "failed the check" in res.stderr
        assert (app / "app" / "main.py").read_text() == "VERSION = 'old'\n"
        assert not (app / ".previous").exists() and not (app / ".deploy-pending").exists()
        assert not (app / "reloaded").exists() and not (app / ".deploy-stage").exists()


@LINUX_ONLY
def test_a_broken_interface_script_is_refused(setup):
    src, app, env = setup
    _write(src / "app" / "jscheck.py", (ROOT / "app" / "jscheck.py").read_text())
    _write(src / "static" / "app.js", "fill(head, h('div', {}, x);\nfunction f() {}\n")
    _run("git", "-c", "user.name=T", "-c", "user.email=t@t", "add", "-A", cwd=src)
    _run("git", "-c", "user.name=T", "-c", "user.email=t@t", "commit", "-qm", "broken js", cwd=src)
    res = _run("bash", "deploy/self-update.sh", cwd=src, env=env, check=False)
    assert res.returncode != 0 and "static/app.js" in res.stderr and "failed the check" in res.stderr
    assert (app / "app" / "main.py").read_text() == "VERSION = 'old'\n" and not (app / "static" / "app.js").exists()
    _write(src / "static" / "app.js", "fill(head, h('div', {}, x));\nfunction f() {}\n")
    _run("git", "-c", "user.name=T", "-c", "user.email=t@t", "commit", "-qam", "fixed js", cwd=src)
    _run("bash", "deploy/self-update.sh", cwd=src, env=env)
    assert (app / "static" / "app.js").exists()


@LINUX_ONLY
def test_new_requirements_are_installed_before_the_switch(setup):
    src, app, env = setup
    _write(src / "requirements.txt", "fastapi\nhttpx\n")
    _run("git", "-c", "user.name=T", "-c", "user.email=t@t", "commit", "-qam", "deps", cwd=src)
    _run("bash", "deploy/self-update.sh", cwd=src, env=env)
    assert "requirements.txt" in (app / ".venv" / "bin" / "pip-calls").read_text()


@LINUX_ONLY
def test_rollback_script_puts_the_previous_version_back(setup):
    src, app, env = setup
    _run("bash", "deploy/self-update.sh", cwd=src, env=env)
    (app / "reloaded").unlink()
    _run("bash", "deploy/rollback.sh", cwd=src, env=env)
    assert (app / "app" / "main.py").read_text() == "VERSION = 'old'\n"
    assert (app / "static" / "index.html").read_text() == "old page"
    assert (app / ".deployed-rev").read_text().strip() == "old123"
    assert not (app / ".deploy-pending").exists()
    assert (app / "reloaded").read_text().startswith("reload rollback")


def _systemd_rollback(app: Path, tmp: Path, failed: bool = True) -> tuple[subprocess.CompletedProcess, list[str]]:
    """Run the root rollback script with a fake systemctl; `failed`: what `is-failed` says about the service."""
    calls = tmp / "systemctl-calls"
    stub = tmp / "systemctl"
    stub.write_text(f"#!/bin/sh\necho \"$@\" >> {calls}\n"
                    f"if [ \"$1\" = is-failed ]; then exit {0 if failed else 1}; fi\n")
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
    env = dict(os.environ, NIGHTSHIFT_APP_DIR=str(app), SYSTEMCTL=str(stub), NS_USER=_user(),
               NS_RESTART_STAMP=str(tmp / "stamp"))
    res = subprocess.run(["bash", str(ROOT / "deploy" / "server" / "nightshift-rollback.sh")], env=env,
                         capture_output=True, text=True)
    lines = calls.read_text().splitlines() if calls.exists() else []
    calls.unlink(missing_ok=True)
    return res, lines


def _user() -> str:
    return subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip()


@LINUX_ONLY
def test_systemd_rollback_after_a_failed_deploy(setup, tmp_path):
    src, app, env = setup
    _run("bash", "deploy/self-update.sh", cwd=src, env=env)  # the new version “crashes at start”
    res, calls = _systemd_rollback(app, tmp_path)
    assert res.returncode == 0, res.stdout + res.stderr
    assert (app / "app" / "main.py").read_text() == "VERSION = 'old'\n"
    assert not (app / ".deploy-pending").exists()
    note = json.loads((app / "data" / "rollback.json").read_text())
    assert note["to"] == "old123" and note["from"] != "old123"
    assert calls == ["reset-failed nightshift.service", "start nightshift.service"]


@LINUX_ONLY
def test_without_a_deploy_systemd_restarts_by_itself(setup, tmp_path):
    src, app, env = setup  # no deploy pending: the service fell for another reason
    res, calls = _systemd_rollback(app, tmp_path, failed=False)  # auto-restart under way (Restart=always)
    assert res.returncode == 0 and calls == ["is-failed --quiet nightshift.service"]
    assert (app / "app" / "main.py").read_text() == "VERSION = 'old'\n"


@LINUX_ONLY
def test_a_stuck_service_is_started_once(setup, tmp_path):
    src, app, env = setup  # failed and not restarted by systemd any more
    res, calls = _systemd_rollback(app, tmp_path)
    assert res.returncode == 0
    assert calls == ["is-failed --quiet nightshift.service", "reset-failed nightshift.service", "start nightshift.service"]
    res, calls = _systemd_rollback(app, tmp_path)
    assert res.returncode == 1 and calls == ["is-failed --quiet nightshift.service"]  # not in a loop: the owner looks


def test_service_reports_a_rollback_and_confirms_a_good_deploy(env, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import create_app

    cfg = env["cfg"]
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    (cfg.data_dir / "rollback.json").write_text(json.dumps({"from": "bad1234", "to": "good567", "at": "now"}))
    with TestClient(create_app(cfg)) as client:
        client.headers.update({"X-Nightshift": "1"})
        assert client.post("/api/login", json={"password": "secret-pass"}).status_code == 200
        items = client.get("/api/activity?limit=20").json()["items"]
    assert any("Automatic rollback" in a["message"] and "bad1234" in a["message"] and "good567" in a["message"] for a in items)
    assert not (cfg.data_dir / "rollback.json").exists() and list(cfg.data_dir.glob("rollback-*.json"))

    monkeypatch.setenv("NIGHTSHIFT_APP_DIR", str(tmp_path))
    (tmp_path / ".deploy-pending").write_text("1")
    (tmp_path / ".deployed-rev").write_text("abc1234\n")

    class Activity:
        def __init__(self):
            self.items = []

        def add(self, message, level="info", *args):
            self.items.append((message, level))

    activity = Activity()
    asyncio.run(selfdeploy.confirm_later(activity, delay=0.05))
    assert not (tmp_path / ".deploy-pending").exists()
    assert activity.items and "abc1234" in activity.items[0][0] and activity.items[0][1] == "success"


# ---------------------------------------------------------------- deploy commands of other projects
def test_push_and_wait_pushes_and_waits_for_the_new_build(tmp_path):
    import http.server
    import threading

    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text('<script src="index.js?v=100"></script>')
    handler = lambda *a, **kw: http.server.SimpleHTTPRequestHandler(*a, directory=str(site), **kw)  # noqa: E731
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/index.html"

    origin = tmp_path / "origin.git"
    _run("git", "init", "-q", "--bare", "-b", "web", str(origin))
    work = tmp_path / "work"
    _run("git", "clone", "-q", str(origin), str(work))
    for args in (["checkout", "-q", "-b", "web"], ["commit", "-q", "--allow-empty", "-m", "one"],
                 ["push", "-q", "origin", "web"], ["commit", "-q", "--allow-empty", "-m", "two"]):
        _run("git", "-c", "user.name=T", "-c", "user.email=t@t", *args, cwd=work)
    script = str(ROOT / "deploy" / "helpers" / "push-and-wait.sh")
    env = dict(os.environ, POLL_SEC="0.2")

    # “CI” deploys a new build a little after the push
    threading.Timer(1.0, lambda: (site / "index.html").write_text('<script src="index.js?v=200"></script>')).start()
    res = _run("bash", script, "web", url, "1", cwd=work, env=env)
    assert "index.js?v=200" in res.stdout and "Pushing commits to web: 1" in res.stdout
    assert _run("git", "rev-parse", "web", cwd=origin).stdout == _run("git", "rev-parse", "HEAD", cwd=work).stdout

    res = _run("bash", script, "web", url, "1", cwd=work, env=env)  # nothing new
    assert "no new commits" in res.stdout

    _run("git", "-c", "user.name=T", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "three", cwd=work)
    res = _run("bash", script, "web", url, "0", cwd=work, env=env, check=False)  # CI never deploys
    assert res.returncode == 1 and "No new build showed up" in res.stderr

    _run("git", "checkout", "-q", "-b", "feat/x", cwd=work)  # another branch checked out: not pushed by mistake
    _run("git", "-c", "user.name=T", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "four", cwd=work)
    res = _run("bash", script, "web", url, "0", cwd=work, env=env, check=False)
    assert res.returncode == 1 and "the branch feat/x" in res.stderr
    assert _run("git", "rev-parse", "web", cwd=origin).stdout != _run("git", "rev-parse", "HEAD", cwd=work).stdout
    server.shutdown()


@LINUX_ONLY
def test_run_deploy_unit_streams_the_log_and_returns_the_result(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "myapp.log"
    fake = bin_dir / "systemctl"
    stamp = tmp_path / "started"
    fake.write_text(f"""#!/bin/sh
case "$1" in
  cat) exit 0 ;;
  show) cat {stamp} 2>/dev/null || echo 0 ;;
  start)
    if [ -n "$FAKE_DENY" ]; then echo "Failed to start $2: Access denied" >&2; exit 4; fi
    date +%s%N > {stamp}; echo "== Backup" >> {log}; sleep 1; echo "Done: in production abc" >> {log}
    exit "${{FAKE_CODE:-0}}" ;;
esac
""")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    script = str(ROOT / "deploy" / "helpers" / "run-deploy-unit.sh")
    env = dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}")
    res = _run("bash", script, "myapp", str(log), env=env)
    assert "== Backup" in res.stdout and "Done: in production abc" in res.stdout
    log.write_text("")
    res = _run("bash", script, "myapp", str(log), env=dict(env, FAKE_CODE="3"), check=False)
    assert res.returncode == 3 and "The deploy failed" in res.stdout and "Done:" in res.stdout
    res = _run("bash", script, "myapp", str(log), env=dict(env, FAKE_DENY="1"), check=False)
    assert res.returncode == 4 and "did not start" in res.stdout and "Access denied" in res.stderr
    assert "Done:" not in res.stdout  # the previous deploy's log is not passed off as this one


# ------------------------------------------------------------ who may start the server's deploy units

SVC = "/system.slice/nightshift.service"
SESSION = "/user.slice/user-0.slice/session-3.scope"
CHECK = str(ROOT / "deploy" / "server" / "caller-check")
# pid → (parent, cgroup, name); the service's main process is 100
CHAINS = {
    "the button": ({400: (300, SVC + "/deploy", "systemctl"), 300: (200, SVC + "/deploy", "bash"),
                    200: (100, SVC + "/deploy", "sh"), 100: (1, SVC + "/app", "python")}, True),
    "the owner's console": ({400: (300, SESSION, "systemctl"), 300: (200, SESSION, "runuser"),
                             200: (1, SESSION, "bash")}, True),
    "a task": ({400: (300, SVC + "/runs/run-7", "systemctl"), 300: (200, SVC + "/runs/run-7", "bash"),
                200: (100, SVC + "/runs/run-7", "claude"), 100: (1, SVC + "/app", "python")}, False),
    "a task that moved itself into deploy/": (
        {400: (300, SVC + "/deploy", "systemctl"), 300: (200, SVC + "/deploy", "bash"),
         200: (100, SVC + "/runs/run-7", "claude"), 100: (1, SVC + "/app", "python")}, False),
    "a health check or a git hook": ({400: (300, SVC + "/app", "systemctl"), 300: (100, SVC + "/app", "sh"),
                                      100: (1, SVC + "/app", "python")}, False),
    "a remote-control session": ({400: (300, SVC + "/app", "systemctl"), 300: (200, SVC + "/app", "bash"),
                                  200: (100, SVC + "/app", "claude"), 100: (1, SVC + "/app", "python")}, False),
    "a claude process in deploy/": ({400: (300, SVC + "/deploy", "systemctl"), 300: (100, SVC + "/deploy", "claude"),
                                     100: (1, SVC + "/app", "python")}, False),
    "came loose and moved into deploy/": ({400: (300, SVC + "/deploy", "systemctl"),
                                           300: (1, SVC + "/deploy", "sh")}, False),
    "deploy/ under a foreign parent": ({400: (300, SVC + "/deploy", "systemctl"), 300: (1, SESSION, "runuser")}, False),
    "the main process itself": ({100: (1, SVC + "/app", "python")}, False),
    "a cgroup of its own below deploy/": ({400: (300, SVC + "/deploy/x", "systemctl"), 300: (100, SVC + "/deploy", "sh"),
                                           100: (1, SVC + "/app", "python")}, False),
}


def _fake_proc(root: Path, procs: dict) -> Path:
    for pid, (ppid, cgroup, comm) in procs.items():
        _write(root / str(pid) / "cgroup", f"0::{cgroup}\n")
        _write(root / str(pid) / "comm", comm + "\n")
        _write(root / str(pid) / "status", f"Name:\t{comm}\nState:\tS (sleeping)\nTgid:\t{pid}\nPid:\t{pid}\nPPid:\t{ppid}\n")
    return root


@pytest.mark.parametrize("name", list(CHAINS))
def test_caller_check(tmp_path, name):
    procs, allowed = CHAINS[name]
    proc = _fake_proc(tmp_path / "proc", procs)
    res = _run("sh", CHECK, str(max(procs)), env={**os.environ, "NS_PROC": str(proc), "NS_MAIN_PID": "100"},
               check=False)
    assert (res.returncode == 0) == allowed, name


def test_caller_check_refuses_when_unsure(tmp_path):
    proc = _fake_proc(tmp_path / "proc", CHAINS["the button"][0])
    for arg, main in (("400", ""), ("400", "x1"), ("", "100"), ("4x", "100"), ("999", "100")):
        res = _run("sh", CHECK, arg, env={**os.environ, "NS_PROC": str(proc), "NS_MAIN_PID": main}, check=False)
        assert res.returncode != 0, (arg, main)  # no main process known, no such process: no


@pytest.mark.skipif(not shutil.which("node"), reason="no node to run the polkit rule")
def test_polkit_rule(tmp_path):
    script = tmp_path / "rule-test.js"
    script.write_text(r"""
const fs = require('fs');
let rule; const calls = [];
const polkit = {Result: {YES: 'yes', NO: 'no'}, addRule: f => { rule = f; },
  spawn: argv => { calls.push(argv); if (argv[1] === '13') throw new Error('exit 1'); return ''; }};
eval(fs.readFileSync(process.argv[2], 'utf8'));
const ask = (id, unit, verb, user, pid) => rule({id, lookup: k => ({unit, verb})[k]}, {user, pid}) ?? null;
const units = 'org.freedesktop.systemd1.manage-units';
console.log(JSON.stringify({
  start: ask(units, 'nightshift-deploy@myapp.service', 'start', 'nightshift', 12),
  refused_caller: ask(units, 'nightshift-deploy@myapp.service', 'start', 'nightshift', 13),
  stop: ask(units, 'nightshift-deploy@myapp.service', 'stop', 'nightshift', 12),
  other_unit: ask(units, 'myapp.service', 'restart', 'nightshift', 12),
  odd_name: ask(units, 'nightshift-deploy@../x.service', 'start', 'nightshift', 12),
  other_user: ask(units, 'nightshift-deploy@myapp.service', 'start', 'someone', 12),
  other_action: ask('org.freedesktop.login1.reboot', '', '', 'nightshift', 12),
  calls}));
""")
    res = _run("node", str(script), str(ROOT / "deploy" / "server" / "50-nightshift-deploy.rules"))
    out = json.loads(res.stdout)
    assert out["start"] == "yes" and out["refused_caller"] == "no" and out["stop"] == "no"
    assert out["other_unit"] is None and out["odd_name"] is None and out["other_user"] is None
    assert out["other_action"] is None  # other rules decide: this one says nothing
    assert out["calls"] == [["/usr/local/lib/nightshift-deploy/caller-check", "12"],
                            ["/usr/local/lib/nightshift-deploy/caller-check", "13"]]


def test_claude_inside_nightshift_only_proposes_settings(tmp_path, monkeypatch):
    from app import cli

    def proc_with(cgroup, chain):
        root = tmp_path / f"p{len(list(tmp_path.iterdir()))}"
        _write(root / "self" / "cgroup", f"0::{cgroup}\n")
        return _fake_proc(root, chain)

    monkeypatch.delenv("CLAUDECODE", raising=False)
    plain = {300: (200, SVC + "/app", "bash"), 200: (100, SVC + "/app", "sh"), 100: (1, SVC + "/app", "python")}
    assert cli.claude_in_service(proc_with(SVC + "/runs/run-3", plain), ppid=300)       # a task
    assert not cli.claude_in_service(proc_with(SVC + "/deploy", plain), ppid=300)      # the deploy button
    rc = {300: (200, SVC + "/app", "bash"), 200: (100, SVC + "/app", "claude"), 100: (1, SVC + "/app", "python")}
    assert cli.claude_in_service(proc_with(SVC + "/app", rc), ppid=300)                # a remote-control session
    assert not cli.claude_in_service(proc_with(SESSION, rc), ppid=300)                 # the owner's console
    assert not cli.claude_in_service(tmp_path / "none")                                # no /proc: not Linux
    monkeypatch.setenv("CLAUDECODE", "1")
    assert cli.claude_in_service(proc_with(SVC + "/app", plain), ppid=300)
    assert not cli.claude_in_service(proc_with(SESSION, plain), ppid=300)  # Claude Code on the owner's console


def test_a_failed_start_exits_with_an_error(monkeypatch):
    """uvicorn.Server.run() just returns when the start fails; systemd must see an error code (auto-rollback)."""
    import types

    import uvicorn

    from app import main

    started = {"value": False}

    class FakeServer:
        def __init__(self, config):
            self.started = False

        def run(self, sockets=None):
            self.started = started["value"]

    cfg = types.SimpleNamespace(host="127.0.0.1", port=0, data_dir="d", claude_bin="c", trusted_proxies=[],
                                proxy_only=False)
    monkeypatch.setattr(main, "load_config", lambda: cfg)
    monkeypatch.setattr(main, "create_app", lambda cfg: object())
    monkeypatch.setattr(uvicorn, "Server", FakeServer)
    monkeypatch.setattr(uvicorn, "Config", lambda *a, **kw: None)
    with pytest.raises(SystemExit) as exc:
        main.run()
    assert exc.value.code == 3
    started["value"] = True
    main.run()  # a normal stop: no error
