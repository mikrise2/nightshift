import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import Config  # noqa: E402
from app.scheduler import Scheduler  # noqa: E402

FAKE = str(ROOT / "tests" / "fake_claude.py")


def write_state(path: Path, **values):
    now = time.time()
    state = {"five_hour": 0.10, "seven_day": 0.30, "five_resets": now + 3 * 3600,
             "week_resets": now + 4 * 86400, "step": 0.01}
    state.update(values)
    path.write_text(json.dumps(state))
    return state


@pytest.fixture
def env(tmp_path, monkeypatch):
    state = tmp_path / "state.json"
    sessions = tmp_path / "sessions"
    argv_log = tmp_path / "argv.log"
    monkeypatch.setenv("FAKE_CLAUDE_STATE", str(state))
    monkeypatch.setenv("FAKE_CLAUDE_SESSIONS", str(sessions))
    monkeypatch.setenv("FAKE_CLAUDE_ARGV_LOG", str(argv_log))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-be-stripped")
    claude_home = tmp_path / "claude-home"
    claude_home.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(claude_home))
    monkeypatch.setattr(Scheduler, "GRACE_SIGINT", 5.0)
    monkeypatch.setattr(Scheduler, "GRACE_SIGTERM", 2.0)
    write_state(state)
    projects = tmp_path / "projects"
    projects.mkdir()
    cfg = Config(
        data_dir=tmp_path / "data", host="127.0.0.1", port=0, password="secret-pass", auth_enabled=True,
        cookie_secure=False, claude_bin=FAKE, projects_root=projects, api_key=None, telegram_token=None,
        telegram_chat_id=None, webhook_url=None, public_url=None,
    )
    os_env = {**os.environ, "NIGHTSHIFT_ENV_FILE": str(tmp_path / "no.env")}
    return {"cfg": cfg, "state": state, "argv_log": argv_log, "projects": projects, "tmp": tmp_path,
            "claude_home": claude_home, "root": Path(__file__).resolve().parent.parent, "os_env": os_env}


@pytest.fixture
def client(env):
    from fastapi.testclient import TestClient

    from app.main import create_app

    app = create_app(env["cfg"])
    with TestClient(app) as c:
        c.headers.update({"X-Nightshift": "1"})
        r = c.post("/api/login", json={"password": "secret-pass"})
        assert r.status_code == 200, r.text
        c.app_ref = app
        yield c


def make_repo(path: Path, with_commit: bool = True) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    if with_commit:
        (path / "README.md").write_text("# demo\n")
        subprocess.run(["git", "-C", str(path), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(path), "-c", "user.name=T", "-c", "user.email=t@t", "commit", "-qm", "init"],
                       check=True)
    return path


def wait_for(client, task_id, statuses, timeout=30.0):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = client.get(f"/api/tasks/{task_id}").json()
        if last["task"]["status"] in statuses:
            return last
        time.sleep(0.2)
    raise AssertionError(f"task {task_id} stuck in {last['task']['status'] if last else '?'}: {json.dumps(last, ensure_ascii=False)[:2000]}")


def argv_calls(env):
    path = env["argv_log"]
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
