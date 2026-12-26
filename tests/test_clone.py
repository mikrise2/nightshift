"""git clone of a private repository over HTTPS: retried over SSH, and the error says what to do."""
from app import gitops

LOGIN = "fatal: could not read Username for 'https://github.com': terminal prompts disabled"


def test_ssh_url():
    assert gitops.ssh_url("https://github.com/me/repo") == "git@github.com:me/repo.git"
    assert gitops.ssh_url("https://github.com/me/repo.git") == "git@github.com:me/repo.git"
    assert gitops.ssh_url("https://github.com/me/repo/") == "git@github.com:me/repo.git"
    assert gitops.ssh_url("https://user@gitlab.com/group/sub/repo.git") == "git@gitlab.com:group/sub/repo.git"
    assert gitops.ssh_url("https://example.com/me/repo.git") is None
    assert gitops.ssh_url("git@github.com:me/repo.git") is None


def _fake(monkeypatch, results):
    calls = []

    def once(url, dest):
        calls.append(url)
        return results[url]
    monkeypatch.setattr(gitops, "_clone_once", once)
    return calls


def test_login_error_retries_over_ssh(monkeypatch, tmp_path):
    calls = _fake(monkeypatch, {"https://github.com/me/repo": LOGIN, "git@github.com:me/repo.git": None})
    assert gitops.clone("https://github.com/me/repo", tmp_path / "r") is None
    assert calls == ["https://github.com/me/repo", "git@github.com:me/repo.git"]


def test_both_fail_explains(monkeypatch, tmp_path):
    _fake(monkeypatch, {"https://github.com/me/repo": LOGIN,
                        "git@github.com:me/repo.git": "ERROR: Repository not found."})
    error = gitops.clone("https://github.com/me/repo", tmp_path / "r")
    assert "git@github.com:me/repo.git" in error and "Deploy keys" in error and "Repository not found" in error


def test_other_errors_untouched(monkeypatch, tmp_path):
    calls = _fake(monkeypatch, {"https://github.com/me/repo": "fatal: destination path exists"})
    assert gitops.clone("https://github.com/me/repo", tmp_path / "r") == "fatal: destination path exists"
    assert len(calls) == 1


def test_unknown_host_hint(monkeypatch, tmp_path):
    calls = _fake(monkeypatch, {"https://example.com/me/repo.git": LOGIN})
    error = gitops.clone("https://example.com/me/repo.git", tmp_path / "r")
    assert error.startswith(LOGIN) and "SSH" in error and len(calls) == 1


def test_real_clone_of_local_repo(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    assert gitops.init_repo(src) is None
    assert gitops.clone(str(src), tmp_path / "dst") is None
    assert (tmp_path / "dst" / ".git").is_dir()
