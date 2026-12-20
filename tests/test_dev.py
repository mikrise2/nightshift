"""Developing Nightshift on a laptop: dev/deploy.sh pushes to the server's repo (updateInstead), runs the tests
there and deploy/self-update.sh; dev/run-local.sh starts a separate instance that never reads the clone's .env."""
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _run(*args, cwd=None, env=None, check=True):
    res = subprocess.run(list(args), cwd=cwd, env=env, capture_output=True, text=True, timeout=120)
    if check:
        assert res.returncode == 0, res.stdout + res.stderr
    return res


def _git(cwd, *args):
    return _run("git", "-c", "user.name=T", "-c", "user.email=t@t", *args, cwd=cwd).stdout.strip()


def _exe(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


@pytest.fixture()
def laptop(tmp_path):
    """A “server” home with the project repo (as on the real server) and a laptop clone of it; ssh is faked:
    it runs the command in a shell in the server home, curl answers like the restarted service."""
    home = tmp_path / "server-home"
    repo = home / "projects" / "nightshift"
    repo.mkdir(parents=True)
    _git(repo, "init", "-q", "-b", "main")
    (repo / ".gitignore").write_text(".venv/\nself-update.log\n")
    (repo / "app").mkdir()
    (repo / "app" / "__init__.py").write_text('__version__ = "1.0.0"\n')
    (repo / "tests").mkdir()
    (repo / "tests" / "test_ok.py").write_text(
        "import pathlib\n\ndef test_ok():\n    assert 'FAIL' not in pathlib.Path('app/__init__.py').read_text()\n")
    _exe(repo / "deploy" / "self-update.sh", "git rev-parse --short HEAD > self-update.log\n")
    shutil.copytree(ROOT / "dev", repo / "dev")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "init")
    _git(repo, "config", "receive.denyCurrentBranch", "updateInstead")
    _exe(repo / ".venv" / "bin" / "python", f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')

    bin_dir = tmp_path / "bin"
    _exe(bin_dir / "ssh", f'#!/bin/sh\n[ "$1" = nightshift ] || exit 255\nshift\ncd "{home}" && exec bash -c "$*"\n')
    _exe(bin_dir / "curl", f'#!/bin/sh\nprintf \'{{"version":"%s"}}\' "$(sed -n \'s/^__version__ = "\\(.*\\)"/\\1/p\' '
                           f'"{repo}/app/__init__.py")"\n')
    _exe(bin_dir / "systemctl", "#!/bin/sh\necho active\n")
    env = dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}")

    clone = tmp_path / "laptop"
    _run("git", "clone", "-q", str(repo), str(clone))  # on the laptop: git clone nightshift:projects/nightshift
    _git(clone, "remote", "rename", "origin", "server")
    _git(clone, "config", "nightshift.ssh", "nightshift")
    _git(clone, "config", "nightshift.path", "projects/nightshift")
    _exe(clone / ".venv" / "bin" / "python", f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
    return clone, repo, env


def _bump(clone: Path, version: str, extra: str = ""):
    (clone / "app" / "__init__.py").write_text(f'__version__ = "{version}"\n{extra}')
    _git(clone, "commit", "-qam", version)


def test_deploy_from_the_laptop(laptop):
    clone, repo, env = laptop
    _bump(clone, "1.1.0")
    res = _run("bash", "dev/deploy.sh", cwd=clone, env=env)
    head = _git(clone, "rev-parse", "--short", "HEAD")
    assert _git(repo, "rev-parse", "--short", "HEAD") == head  # the server's working copy moved with the push
    assert (repo / "app" / "__init__.py").read_text().startswith('__version__ = "1.1.0"')
    assert (repo / "self-update.log").read_text().strip() == head  # deployed exactly what was pushed
    assert '"version":"1.1.0"' in res.stdout and "active" in res.stdout


def test_deploy_refuses_uncommitted_work_and_failing_tests(laptop):
    clone, repo, env = laptop
    (clone / "app" / "__init__.py").write_text('__version__ = "2.0.0"\n')
    res = _run("bash", "dev/deploy.sh", cwd=clone, env=env, check=False)
    assert res.returncode != 0 and "uncommitted" in res.stderr
    _git(clone, "checkout", "--", ".")

    _bump(clone, "2.0.0", "# FAIL\n")
    res = _run("bash", "dev/deploy.sh", "--skip-local-tests", cwd=clone, env=env, check=False)
    assert res.returncode != 0
    assert not (repo / "self-update.log").exists()  # the server's tests failed: nothing deployed
    res = _run("bash", "dev/deploy.sh", cwd=clone, env=env, check=False)
    assert res.returncode != 0 and "failed" in res.stdout  # caught here already


def test_deploy_wants_the_servers_commits_first(laptop):
    clone, repo, env = laptop
    (repo / "server.txt").write_text("a task on the server\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "server task")
    _bump(clone, "1.2.0")
    res = _run("bash", "dev/deploy.sh", cwd=clone, env=env, check=False)
    assert res.returncode != 0 and "git pull --rebase server main" in res.stderr
    assert not (repo / "self-update.log").exists()
    _git(clone, "pull", "-q", "--rebase", "server", "main")
    _run("bash", "dev/deploy.sh", "--skip-local-tests", cwd=clone, env=env)
    assert (repo / "server.txt").exists() and (repo / "self-update.log").exists()


def test_deploy_stops_when_the_servers_copy_is_dirty(laptop):
    clone, repo, env = laptop
    (repo / "app" / "__init__.py").write_text('__version__ = "1.0.0"\n# half-done work on the server\n')
    _bump(clone, "1.3.0")
    res = _run("bash", "dev/deploy.sh", "--skip-local-tests", cwd=clone, env=env, check=False)
    assert res.returncode != 0
    assert "half-done" in (repo / "app" / "__init__.py").read_text()  # nothing on the server was overwritten
    assert not (repo / "self-update.log").exists()


def test_run_local_is_a_separate_instance(tmp_path):
    """run-local.sh must not pick up the clone's .env (the server's bot token would get a second poller)."""
    clone = tmp_path / "clone"
    shutil.copytree(ROOT / "dev", clone / "dev")
    (clone / "tests").mkdir()
    shutil.copy(ROOT / "tests" / "fake_claude.py", clone / "tests" / "fake_claude.py")
    (clone / ".env").write_text("NIGHTSHIFT_TELEGRAM_TOKEN=server-token\n")
    py = clone / ".venv" / "bin" / "python"
    _exe(py, "#!/bin/sh\nenv | grep -E '^(NIGHTSHIFT|CLAUDE_CONFIG_DIR|FAKE_)' | sort\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("NIGHTSHIFT", "CLAUDE_CONFIG_DIR"))}
    out = _run("bash", "dev/run-local.sh", cwd=clone, env=dict(env, NIGHTSHIFT_TELEGRAM_TOKEN="x")).stdout
    seen = dict(line.split("=", 1) for line in out.splitlines() if "=" in line and not line.startswith(("Mode", "Night")))
    local = str(clone.resolve() / ".local")
    assert seen["NIGHTSHIFT_ENV_FILE"] == local + "/env" and seen["NIGHTSHIFT_DATA_DIR"] == local + "/data"
    assert seen["NIGHTSHIFT_PORT"] == "8788" and seen["NIGHTSHIFT_HOST"] == "127.0.0.1"
    assert seen["NIGHTSHIFT_CLAUDE_BIN"].endswith("tests/fake_claude.py")
    assert seen["CLAUDE_CONFIG_DIR"].startswith(local)
    assert "NIGHTSHIFT_TELEGRAM_TOKEN" not in seen
    out = _run("bash", "dev/run-local.sh", "--real", cwd=clone, env=env).stdout
    assert "NIGHTSHIFT_CLAUDE_BIN" not in out and "CLAUDE_CONFIG_DIR" not in out
