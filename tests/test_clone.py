"""git clone of a private repository over HTTPS: retried over SSH, and the error says what to do."""
from app import gitops

DENIED = "ERROR: Repository not found.\nfatal: Could not read from remote repository."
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
    monkeypatch.setattr(gitops, "ssh_aliases", lambda host: [])
    calls = _fake(monkeypatch, {"https://github.com/me/repo": LOGIN, "git@github.com:me/repo.git": None})
    assert gitops.clone("https://github.com/me/repo", tmp_path / "r") is None
    assert calls == ["https://github.com/me/repo", "git@github.com:me/repo.git"]


def test_ssh_aliases(tmp_path):
    config = tmp_path / "config"
    config.write_text("""# keys
Host github-a
  HostName github.com
  IdentityFile ~/.ssh/a
Host *.internal
  HostName github.com
Host gh-b other-b
  hostname GitHub.com
Host box
  HostName 10.0.0.1
""")
    assert gitops.ssh_aliases("github.com", config) == ["github-a", "gh-b", "other-b"]
    assert gitops.ssh_aliases("gitlab.com", config) == []
    assert gitops.ssh_aliases("github.com", tmp_path / "missing") == []


def test_denied_ssh_tries_aliases(monkeypatch, tmp_path):
    monkeypatch.setattr(gitops, "ssh_aliases", lambda host: ["github-a", "github-b"])
    calls = _fake(monkeypatch, {"git@github.com:me/repo.git": DENIED, "github-a:me/repo.git": DENIED,
                                "github-b:me/repo.git": None})
    assert gitops.clone("git@github.com:me/repo.git", tmp_path / "r") is None
    assert calls == ["git@github.com:me/repo.git", "github-a:me/repo.git", "github-b:me/repo.git"]


def test_denied_ssh_falls_back_to_https(monkeypatch, tmp_path):
    monkeypatch.setattr(gitops, "ssh_aliases", lambda host: [])
    calls = _fake(monkeypatch, {"git@github.com:me/repo.git": DENIED, "https://github.com/me/repo.git": None})
    assert gitops.clone("git@github.com:me/repo.git", tmp_path / "r") is None
    assert calls == ["git@github.com:me/repo.git", "https://github.com/me/repo.git"]


def test_https_url():
    assert gitops.https_url("git@github.com:me/repo.git") == "https://github.com/me/repo.git"
    assert gitops.https_url("git@GitLab.com:g/s/repo") == "https://gitlab.com/g/s/repo.git"
    assert gitops.https_url("git@example.com:me/repo.git") is None
    assert gitops.https_url("https://github.com/me/repo") is None


def test_device_url(monkeypatch):
    hosts = {"github-app": "github.com", "box": "box"}
    monkeypatch.setattr(gitops, "ssh_hostname", lambda alias: hosts.get(alias, alias))
    assert gitops.device_url("github-app:me/app.git") == "git@github.com:me/app.git"
    assert gitops.device_url("deploy@github-app:me/app.git") == "deploy@github.com:me/app.git"
    assert gitops.device_url(" git@github.com:me/app.git ") == "git@github.com:me/app.git"
    assert gitops.device_url("box:repos/app.git") == "box:repos/app.git"
    assert gitops.device_url("https://github.com/me/app") == "https://github.com/me/app"
    assert gitops.device_url("ssh://git@github-app/me/app.git") == "ssh://git@github-app/me/app.git"
    assert gitops.device_url("/srv/git/app") == "/srv/git/app"
    assert gitops.device_url("localhost:app") == "localhost:app"


def test_https_login_then_aliases(monkeypatch, tmp_path):
    monkeypatch.setattr(gitops, "ssh_aliases", lambda host: ["github-a"])
    calls = _fake(monkeypatch, {"https://github.com/me/repo": LOGIN, "git@github.com:me/repo.git": DENIED,
                                "github-a:me/repo.git": None})
    assert gitops.clone("https://github.com/me/repo", tmp_path / "r") is None
    assert calls[-1] == "github-a:me/repo.git"


def test_all_denied_explains(monkeypatch, tmp_path):
    monkeypatch.setattr(gitops, "ssh_aliases", lambda host: ["github-a"])
    _fake(monkeypatch, {"git@github.com:me/Repo.git": DENIED, "github-a:me/Repo.git": DENIED,
                        "https://github.com/me/Repo.git": LOGIN})
    error = gitops.clone("git@github.com:me/Repo.git", tmp_path / "r")
    assert "Repository not found" in error and "Deploy keys" in error
    assert "github-a:me/Repo.git" in error and "github-repo:me/Repo.git" in error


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
