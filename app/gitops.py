"""Git helpers: change detection per run, auto-commit, history, tags and releases.

Projects that are not git repositories still get change detection through a file snapshot.
"""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any

from .claude_cli import safe_env
from .i18n import tr

SKIP_DIRS = {
    ".git", "node_modules", ".venv", "venv", "env", "__pycache__", ".mypy_cache", ".pytest_cache",
    ".ruff_cache", ".tox", ".gradle", ".dart_tool", ".cache", ".next", ".nuxt", ".idea", ".nightshift",
}
SNAPSHOT_LIMIT = 50_000
CLAUDE_MARKERS = ("Co-Authored-By: Claude", "Nightshift task #")


def _env() -> dict[str, str]:
    env = safe_env()  # hooks and ssh run with it: a task may have rewritten them
    env.update({"GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C", "GIT_PAGER": "cat"})
    return env


def git(path: str | Path, *args: str, timeout: int = 60, input_text: str | None = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            ["git", "-C", str(path), *args], capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout, env=_env(), input=input_text,
            stdin=None if input_text is not None else subprocess.DEVNULL,
        )
    except FileNotFoundError:
        return subprocess.CompletedProcess(["git", *args], 127, "", tr("git is not installed"))
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(["git", *args], 124, "", tr("git: timed out"))


def is_repo(path: str | Path) -> bool:
    res = git(path, "rev-parse", "--is-inside-work-tree", timeout=15)
    return res.returncode == 0 and res.stdout.strip() == "true"


def head(path: str | Path) -> str | None:
    res = git(path, "rev-parse", "--verify", "-q", "HEAD", timeout=15)
    return res.stdout.strip() or None if res.returncode == 0 else None


def porcelain(path: str | Path) -> list[tuple[str, str, str | None]]:
    """[(XY, path, original_path)] from `git status --porcelain=v1 -z`."""
    res = git(path, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    if res.returncode != 0:
        return []
    items: list[tuple[str, str, str | None]] = []
    parts = res.stdout.split("\0")
    i = 0
    while i < len(parts):
        entry = parts[i]
        i += 1
        if len(entry) < 4:
            continue
        xy, file_path = entry[:2], entry[3:]
        original = None
        if "R" in xy or "C" in xy:
            original = parts[i] if i < len(parts) else None
            i += 1
        items.append((xy, file_path, original))
    return items


def _hash(path: Path) -> str | None:
    try:
        stat = path.stat()
        if not path.is_file():
            return None
        if stat.st_size > 50 * 1024 * 1024:
            return f"size:{stat.st_size}:{stat.st_mtime_ns}"
        digest = hashlib.sha1()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None


def _walk(root: Path) -> dict[str, list[int]]:
    files: dict[str, list[int]] = {}
    stack = [root]
    while stack and len(files) < SNAPSHOT_LIMIT:
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    if entry.is_dir(follow_symlinks=False):
                        if entry.name not in SKIP_DIRS:
                            stack.append(Path(entry.path))
                    elif entry.is_file(follow_symlinks=False):
                        st = entry.stat(follow_symlinks=False)
                        rel = Path(entry.path).relative_to(root).as_posix()
                        files[rel] = [st.st_mtime_ns, st.st_size]
        except OSError:
            continue
    return files


def snapshot(path: str | Path) -> dict[str, Any]:
    root = Path(path)
    if is_repo(root):
        dirty = {p: _hash(root / p) for _xy, p, _orig in porcelain(root)}
        return {"git": True, "head": head(root), "dirty": dirty, "clean": not dirty}
    return {"git": False, "files": _walk(root)}


_STATUS = {"A": "added", "M": "modified", "D": "deleted", "R": "renamed", "C": "added", "T": "modified"}


def diff_commits(root: Path, before: str | None, after: str) -> list[dict]:
    if before is None:
        empty = git(root, "hash-object", "-t", "tree", "--stdin", input_text="").stdout.strip()
        before = empty or "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
    res = git(root, "diff", "--name-status", "-z", "-M", before, after)
    if res.returncode != 0:
        return []
    parts = [p for p in res.stdout.split("\0")]
    changes: list[dict] = []
    i = 0
    while i < len(parts):
        code = parts[i]
        i += 1
        if not code:
            continue
        letter = code[0]
        if letter in ("R", "C"):
            old, new = parts[i], parts[i + 1] if i + 1 < len(parts) else ""
            i += 2
            changes.append({"path": new, "change": _STATUS.get(letter, "modified"), "from": old, "committed": True})
        else:
            file_path = parts[i] if i < len(parts) else ""
            i += 1
            changes.append({"path": file_path, "change": _STATUS.get(letter, "modified"), "committed": True})
    return changes


def changes_since(path: str | Path, snap: dict[str, Any]) -> tuple[list[dict], str | None]:
    """Files created/changed/deleted since the snapshot, plus the new HEAD (git only)."""
    root = Path(path)
    if not snap:
        return [], None
    if snap.get("git"):
        after_head = head(root)
        result: dict[str, dict] = {}
        if after_head and after_head != snap.get("head"):
            for change in diff_commits(root, snap.get("head"), after_head):
                result[change["path"]] = change
        before_dirty: dict[str, str | None] = snap.get("dirty") or {}
        for xy, file_path, original in porcelain(root):
            if file_path in before_dirty and before_dirty[file_path] == _hash(root / file_path):
                continue  # dirty before the run and untouched since
            if xy == "??" or "A" in xy:
                change = "added"
            elif "D" in xy:
                change = "deleted"
            elif "R" in xy:
                change = "renamed"
            else:
                change = "modified"
            item = {"path": file_path, "change": change, "committed": False}
            if original:
                item["from"] = original
            result[file_path] = item
        return sorted(result.values(), key=lambda c: c["path"]), after_head
    before_files: dict[str, list[int]] = snap.get("files") or {}
    after_files = _walk(root)
    changes = []
    for rel, meta in after_files.items():
        old = before_files.get(rel)
        if old is None:
            changes.append({"path": rel, "change": "added", "committed": False})
        elif old != meta:
            changes.append({"path": rel, "change": "modified", "committed": False})
    for rel in before_files.keys() - after_files.keys():
        changes.append({"path": rel, "change": "deleted", "committed": False})
    return sorted(changes, key=lambda c: c["path"]), None


def _identity_args(root: Path) -> list[str]:
    name = git(root, "config", "user.name").stdout.strip()
    email = git(root, "config", "user.email").stdout.strip()
    args: list[str] = []
    if not name:
        args += ["-c", "user.name=Nightshift"]
    if not email:
        args += ["-c", "user.email=nightshift@localhost"]
    return args


def commit_all(path: str | Path, subject: str, body: str) -> tuple[str | None, str | None]:
    """Commit everything in the working tree. Returns (new_head, error)."""
    root = Path(path)
    status = porcelain(root)
    if not status:
        return head(root), None
    unmerged = [p for xy, p, _ in status if "U" in xy or xy in ("AA", "DD")]
    if unmerged:  # never commit conflict markers: someone (a task, a person) is in the middle of a merge
        return None, tr("auto-commit skipped: a merge is not finished in the folder, conflict in {files}", files=", ".join(unmerged[:5]))
    res = git(root, "add", "-A")
    if res.returncode != 0:
        return None, res.stderr.strip()[:500]
    message = subject.strip().splitlines()[0][:72] if subject.strip() else "Nightshift task"
    res = git(root, *_identity_args(root), "commit", "--no-verify", "-q", "-m", message, "-m", body)
    if res.returncode != 0:
        return None, (res.stderr or res.stdout).strip()[:500]
    return head(root), None


def init_repo(path: str | Path) -> str | None:
    res = git(path, "init", "-q")
    return None if res.returncode == 0 else res.stderr.strip()[:500]


_LOGIN_ERRORS = ("could not read username", "could not read password", "authentication failed",
                 "terminal prompts disabled", "invalid username or password")
_HTTPS_REPO = re.compile(r"^https://(?:[^@/]+@)?(github\.com|gitlab\.com|bitbucket\.org)/([\w.-]+(?:/[\w.-]+)+)/?$")


def ssh_url(url: str) -> str | None:
    """git@host:owner/repo.git for an HTTPS address of GitHub, GitLab or Bitbucket; None for anything else."""
    match = _HTTPS_REPO.match(url.strip())
    if not match:
        return None
    path = match.group(2).removesuffix(".git")
    return f"git@{match.group(1)}:{path}.git"


def https_url(url: str) -> str | None:
    """https://host/owner/repo.git for an SSH address of GitHub, GitLab or Bitbucket; None for anything else."""
    match = _SSH_REPO.match(url.strip())
    if not match or match.group(1).lower() not in ("github.com", "gitlab.com", "bitbucket.org"):
        return None
    return f"https://{match.group(1).lower()}/{match.group(2).removesuffix('.git')}.git"


_SCP_REPO = re.compile(r"^(?:([\w.-]+)@)?([\w-]+):(?!/)(.+)$")


def device_url(url: str) -> str:
    """The address for another computer: a Host alias of this server's ~/.ssh/config (github-myapp:me/app.git)
    means nothing there, so it becomes the real host (git@github.com:me/app.git)."""
    url = url.strip()
    match = _SCP_REPO.match(url)
    if not match or "://" in url or match.group(2) == "localhost":
        return url
    real = ssh_hostname(match.group(2))
    if real == match.group(2):
        return url
    return f"{match.group(1) or 'git'}@{real}:{match.group(3)}"


def _clone_once(url: str, dest: str | Path) -> str | None:
    try:
        res = subprocess.run(
            ["git", "clone", "--quiet", url, str(dest)], capture_output=True, text=True,
            timeout=600, env=_env(), stdin=subprocess.DEVNULL,
        )
    except FileNotFoundError:
        return tr("git is not installed")
    except subprocess.TimeoutExpired:
        return tr("git clone: timed out")
    return None if res.returncode == 0 else res.stderr.strip()[:1000]


_DENIED_ERRORS = ("repository not found", "could not read from remote repository", "permission denied",
                  "access denied", "does not appear to be a git repository")
_SSH_REPO = re.compile(r"^(?:ssh://)?git@([\w.-]+)[:/](.+)$")


def ssh_aliases(host: str, config: Path | None = None) -> list[str]:
    """Host aliases from ~/.ssh/config that point at this host: GitHub gives a deploy key to one repository
    only, so each private repository gets its own key under its own alias (Host github-<name>)."""
    path = config or Path.home() / ".ssh" / "config"
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    aliases: list[str] = []
    names: list[str] = []
    for line in lines:
        parts = line.strip().split(None, 1)
        if len(parts) < 2 or parts[0].startswith("#"):
            continue
        key, value = parts[0].lower(), parts[1].strip()
        if key in ("host", "match"):
            names = [n for n in value.split() if not any(c in n for c in "*?!")] if key == "host" else []
        elif key == "hostname" and value.lower() == host.lower():
            aliases += [n for n in names if n.lower() != host.lower() and n not in aliases]
    return aliases


def clone(url: str, dest: str | Path) -> str | None:
    """Clone. Nobody can type a login, so when the address is refused other ways in are tried:
    an HTTPS address of GitHub, GitLab or Bitbucket over SSH, and an SSH address through every Host alias
    of ~/.ssh/config for that host (each with its own deploy key). The error then says what to do."""
    url = url.strip()
    error = _clone_once(url, dest)
    if not error:
        return None
    lowered = error.lower()
    login = any(marker in lowered for marker in _LOGIN_ERRORS)
    base = ssh_url(url) if login else url if any(marker in lowered for marker in _DENIED_ERRORS) else None
    match = _SSH_REPO.match(base) if base else None
    if not match:
        if login:
            return tr("{error}. The repository asks for a login over HTTPS: it is private or the address is wrong. "
                      "Use its SSH address and add this server's SSH key to the repository (Deploy keys)", error=error)
        return error
    candidates = ([base] if base != url else []) + [f"{alias}:{match.group(2)}" for alias in ssh_aliases(match.group(1))]
    last = error
    for candidate in candidates:
        last = _clone_once(candidate, dest)
        if not last:
            return None
    https = https_url(base)
    if https and not url.startswith("https://") and not _clone_once(https, dest):
        return None  # a laptop often has a GitHub login in its credential helper (macOS keychain), not an SSH key
    tried = ", ".join(candidates) if candidates else url
    return tr("{error}. This server's SSH keys have no access to the repository (tried: {tried}). Add a key to "
              "its Deploy keys; GitHub gives one key to one repository only, so a new repository needs its own key "
              "and a Host alias for it in ~/.ssh/config, then the address {alias}:{path}",
              error=last, tried=tried, alias=f"github-{Path(match.group(2)).stem.lower()}", path=match.group(2))


_GITHUB_PATH = re.compile(r"^([\w.-]+)/([\w.-]+?)(?:\.git)?/?$")


def github_repo(url: str) -> tuple[str, str] | None:
    """(owner, repo) of a GitHub address: https://github.com/o/r, git@github.com:o/r.git, an ~/.ssh/config
    alias of github.com (github-r:o/r.git) or just o/r. None for anything else."""
    url = url.strip()
    if not url:
        return None
    path = None
    if match := _HTTPS_REPO.match(url):
        path = match.group(2) if match.group(1) == "github.com" else None
    elif match := _SSH_REPO.match(url):
        path = match.group(2) if match.group(1).lower() == "github.com" else None
    elif "://" not in url and (match := _SCP_REPO.match(url)):
        path = match.group(3) if ssh_hostname(match.group(2)).lower() == "github.com" else None
    elif "://" not in url and ":" not in url and "@" not in url:
        path = url
    match = _GITHUB_PATH.match(path or "")
    if not match or match.group(2) in (".", ".."):
        return None
    return match.group(1), match.group(2)


def _host_blocks(text: str) -> dict[str, dict[str, str]]:
    """Host name → its options (lowercase keys) and the Nightshift marker above it, from an ~/.ssh/config."""
    blocks: dict[str, dict[str, str]] = {}
    current: list[dict[str, str]] = []
    marker = ""
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("# Nightshift deploy key for "):
            marker = stripped.removeprefix("# Nightshift deploy key for ").strip()
            continue
        parts = stripped.split(None, 1)
        if len(parts) < 2 or parts[0].startswith("#"):
            continue
        key, value = parts[0].lower(), parts[1].strip()
        if key in ("host", "match"):
            current = []
            if key == "host":
                for name in value.split():
                    current.append(blocks.setdefault(name, {"repo": marker}))
            marker = ""
        else:
            for block in current:
                block.setdefault(key, value)
    return blocks


def make_deploy_key(url: str, ssh_dir: Path | None = None) -> dict[str, Any]:
    """A deploy key of its own for a GitHub repository: ~/.ssh/<slug>_ed25519 and a Host alias github-<slug> in
    ~/.ssh/config (GitHub gives one key to one repository only). Reuses both when they are already there.
    Returns the public key, the address to clone through the alias and the page where the key is added."""
    repo = github_repo(url)
    if not repo:
        raise ValueError(tr("A GitHub repository address is needed, for example git@github.com:user/repo.git"))
    owner, name = repo
    full = f"{owner}/{name}"
    ssh_dir = ssh_dir or Path.home() / ".ssh"
    ssh_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    config = ssh_dir / "config"
    try:
        text = config.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        text = ""
    blocks = _host_blocks(text)

    def clean(raw: str) -> str:
        return re.sub(r"[^a-z0-9_-]+", "-", raw.lower()).strip("-") or "repo"

    slug = clean(name)
    existing = blocks.get(f"github-{slug}")
    if existing and existing.get("repo") and existing["repo"].lower() != full.lower():
        slug = clean(f"{owner}-{name}")  # the alias belongs to a repository of the same name of another owner
        existing = blocks.get(f"github-{slug}")
    alias = f"github-{slug}"
    if existing and existing.get("hostname", "").lower() not in ("", "github.com"):
        raise ValueError(tr("{alias} in ~/.ssh/config points at another host", alias=alias))
    key_file = ssh_dir / f"{slug}_ed25519"
    if existing and existing.get("identityfile"):
        key_file = Path(os.path.expanduser(existing["identityfile"]))
    created = False
    if not key_file.exists():
        try:
            res = subprocess.run(
                ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", f"nightshift-{slug}", "-f", str(key_file)],
                capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL, env=safe_env(),
            )
        except FileNotFoundError as exc:
            raise ValueError(tr("ssh-keygen is not installed")) from exc
        except subprocess.TimeoutExpired as exc:
            raise ValueError(tr("ssh-keygen: timed out")) from exc
        if res.returncode != 0:
            raise ValueError(f"ssh-keygen: {(res.stderr or res.stdout).strip()[:500]}")
        created = True
    pub = Path(f"{key_file}.pub")
    try:
        public_key = pub.read_text(encoding="utf-8").strip()
    except OSError:
        try:
            res = subprocess.run(["ssh-keygen", "-y", "-f", str(key_file)], capture_output=True, text=True,
                                 timeout=30, stdin=subprocess.DEVNULL, env=safe_env())
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ValueError(tr("Can't read the public key {path}", path=pub)) from exc
        if res.returncode != 0:
            raise ValueError(tr("Can't read the public key {path}", path=pub))
        public_key = res.stdout.strip()
    if not existing:
        home = str(Path.home())
        shown = str(key_file)
        if shown.startswith(home + os.sep):
            shown = "~" + shown[len(home):]
        block = (f"# Nightshift deploy key for {full}\nHost {alias}\n    HostName github.com\n    User git\n"
                 f"    IdentityFile {shown}\n    IdentitiesOnly yes\n")
        sep = "" if not text or text.endswith("\n\n") else "\n" if text.endswith("\n") else "\n\n"
        with config.open("a", encoding="utf-8") as fh:
            fh.write(sep + block)
        config.chmod(0o600)
        _SSH_HOSTS.pop(alias, None)
    return {
        "alias": alias, "key_file": str(key_file), "public_key": public_key, "created": created,
        "clone_url": f"{alias}:{full}.git", "repo": full,
        "settings_url": f"https://github.com/{full}/settings/keys/new",
    }


# --------------------------------------------------------------------- history & releases

def log(path: str | Path, rev_range: str | None = None, limit: int = 50) -> list[dict]:
    args = ["log", f"-n{limit}", "--format=%H%x1f%h%x1f%an%x1f%aI%x1f%s%x1f%b%x1e"]
    if rev_range:
        args.append(rev_range)
    res = git(path, *args)
    if res.returncode != 0:
        return []
    commits = []
    for record in res.stdout.split("\x1e"):
        record = record.strip("\n")
        if not record.strip():
            continue
        fields = record.split("\x1f")
        if len(fields) < 6:
            continue
        sha, short, author, date, subject, body = fields[:6]
        commits.append({
            "sha": sha, "short": short, "author": author, "date": date, "subject": subject,
            "by_claude": any(marker in body for marker in CLAUDE_MARKERS),
        })
    return commits


def tags(path: str | Path, limit: int = 100) -> list[dict]:
    fmt = "%(refname:short)%1f%(objectname:short)%1f%(creatordate:iso-strict)%1f%(contents:subject)%1f%(contents:body)%1e"
    res = git(path, "for-each-ref", "refs/tags", "--sort=-creatordate", f"--count={limit}", f"--format={fmt}")
    if res.returncode != 0:
        return []
    items = []
    for record in res.stdout.split("\x1e"):
        record = record.strip("\n")
        if not record.strip():
            continue
        fields = record.split("\x1f")
        if len(fields) < 5:
            continue
        name, sha, date, subject, body = fields[:5]
        items.append({"name": name, "sha": sha, "date": date, "subject": subject, "body": body.strip()})
    return items


_SEMVER = re.compile(r"^(v?)(\d+)\.(\d+)\.(\d+)$")


def suggest_versions(tag_list: list[dict]) -> dict[str, str]:
    for tag in tag_list:
        m = _SEMVER.match(tag["name"])
        if m:
            prefix, major, minor, patch = m.group(1), int(m.group(2)), int(m.group(3)), int(m.group(4))
            return {
                "patch": f"{prefix}{major}.{minor}.{patch + 1}",
                "minor": f"{prefix}{major}.{minor + 1}.0",
                "major": f"{prefix}{major + 1}.0.0",
            }
    return {"patch": "v0.1.0", "minor": "v0.1.0", "major": "v1.0.0"}


_TAG_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,99}$")


def create_tag(path: str | Path, name: str, message: str) -> str | None:
    root = Path(path)
    if not _TAG_NAME.match(name) or ".." in name or name.endswith((".lock", "/", ".")):
        return tr("Invalid version name")
    if head(root) is None:
        return tr("The repository has no commits yet")
    args = ["tag", "-a", name, "--cleanup=verbatim", "-m", name]
    if message.strip() and message.strip() != name:
        args += ["-m", message.strip()]  # notes become the tag body; '#' headings survive
    res = git(root, *_identity_args(root), *args)
    return None if res.returncode == 0 else (res.stderr or res.stdout).strip()[:500]


def push_tag(path: str | Path, name: str) -> str | None:
    res = git(path, "push", "origin", f"refs/tags/{name}", timeout=120)
    return None if res.returncode == 0 else (res.stderr or res.stdout).strip()[:1000]


_SSH_HOSTS: dict[str, str] = {}


def ssh_hostname(alias: str) -> str:
    """The real host behind an ~/.ssh/config alias (Host github-myapp → HostName github.com)."""
    if "." in alias or alias in ("localhost",):
        return alias
    if alias not in _SSH_HOSTS:
        real = alias
        try:
            res = subprocess.run(["ssh", "-G", "--", alias], capture_output=True, text=True, timeout=5,
                                 stdin=subprocess.DEVNULL, env=safe_env())
            for line in res.stdout.splitlines():
                key, _, value = line.partition(" ")
                if key == "hostname" and value.strip():
                    real = value.strip()
                    break
        except (OSError, subprocess.TimeoutExpired):
            pass
        _SSH_HOSTS[alias] = real
    return _SSH_HOSTS[alias]


def remote_web_url(path: str | Path) -> str | None:
    res = git(path, "remote", "get-url", "origin", timeout=15)
    url = res.stdout.strip() if res.returncode == 0 else ""
    if not url:
        return None
    if url.startswith(("http://", "https://")):
        without_credentials = re.sub(r"//[^@/]+@", "//", url)
        return re.sub(r"\.git/?$", "", without_credentials)
    m = re.match(r"^(?:ssh://)?(?:[^@/]+@)?([^:/]+)(?::\d+)?[:/](.+?)(?:\.git)?/?$", url)
    return f"https://{ssh_hostname(m.group(1))}/{m.group(2)}" if m else None


def parse_branch_line(line: str) -> dict[str, Any]:
    """`## main...origin/main [ahead 1, behind 2]` → branch, upstream, ahead, behind."""
    text = line[3:] if line.startswith("## ") else line
    info: dict[str, Any] = {"branch": text, "upstream": None, "ahead": 0, "behind": 0, "gone": False}
    m = re.match(r"^(?:No commits yet on |Initial commit on )?(\S+?)(?:\.\.\.(\S+))?(?: \[(.+)\])?$", text)
    if not m:
        return info
    info["branch"], info["upstream"] = m.group(1), m.group(2)
    for part in (m.group(3) or "").split(","):
        part = part.strip()
        if part.startswith("ahead "):
            info["ahead"] = int(part[6:] or 0)
        elif part.startswith("behind "):
            info["behind"] = int(part[7:] or 0)
        elif part == "gone":
            info["gone"] = True
    return info


def last_fetch(path: str | Path) -> float | None:
    res = git(path, "rev-parse", "--git-path", "FETCH_HEAD", timeout=10)
    if res.returncode != 0:
        return None
    fetch_head = Path(res.stdout.strip())
    if not fetch_head.is_absolute():
        fetch_head = Path(path) / fetch_head
    try:
        return fetch_head.stat().st_mtime
    except OSError:
        return None


def fetch(path: str | Path) -> str | None:
    """`git fetch --prune origin`; None when it worked, otherwise a short human explanation."""
    res = git(path, "fetch", "--prune", "--quiet", "origin", timeout=120)
    if res.returncode == 0:
        return None
    text = (res.stderr or res.stdout).strip()
    if "Permission denied (publickey)" in text or "Could not read from remote repository" in text:
        return tr("no access to the repository: add the server's deploy key in the repository settings")
    if "does not appear to be a git repository" in text or "No such remote" in text:
        return tr("the repository has no remote “origin”")
    return text[-500:] or tr("git fetch: exit code {code}", code=res.returncode)


def status_info(path: str | Path) -> dict[str, Any]:
    root = Path(path)
    if not is_repo(root):
        return {"is_repo": False}
    branch_line = git(root, "status", "-sb", "--porcelain=v1").stdout.splitlines()[:1]
    branch_info = parse_branch_line(branch_line[0]) if branch_line else {"branch": "", "upstream": None,
                                                                         "ahead": 0, "behind": 0, "gone": False}
    dirty = porcelain(root)
    last = log(root, limit=1)
    has_remote = git(root, "remote", "get-url", "origin", timeout=10).returncode == 0
    fetched = last_fetch(root) if has_remote else None
    return {
        "is_repo": True,
        **branch_info,
        "dirty_count": len(dirty),
        "dirty": [{"xy": xy, "path": p} for xy, p, _ in dirty[:50]],
        "last_commit": last[0] if last else None,
        "remote_url": remote_web_url(root),
        "has_remote": has_remote,
        "last_fetch": fetched,
    }


def file_diff(path: str | Path, sha: str | None, file_path: str) -> str:
    root = Path(path)
    if sha:
        if not re.fullmatch(r"[0-9a-fA-F]{4,64}", sha):
            return ""
        res = git(root, "show", "--format=", "--no-color", sha, "--", file_path)
    else:
        res = git(root, "diff", "--no-color", "HEAD", "--", file_path)
        if res.returncode != 0 or not res.stdout.strip():
            res = git(root, "diff", "--no-color", "--", file_path)
    return res.stdout[:400_000] if res.returncode == 0 else ""


def fast_forward(path: str | Path) -> str:
    """Brings a clean copy up to its upstream (after a device pushed): "updated", "current", or why not
    (in English, for the log): no folder, local changes, no upstream, a failed fetch, diverged."""
    root = Path(path)
    if not root.is_dir() or not is_repo(root):
        return "not a repository"
    if porcelain(root):
        return "local changes"
    if git(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}", timeout=10).returncode != 0:
        return "no upstream"
    error = fetch(root)
    if error:
        return f"fetch failed: {error}"
    before = head(root)
    if git(root, "merge", "--ff-only", "--quiet", "@{u}", timeout=120).returncode != 0:
        return "diverged"
    return "updated" if head(root) != before else "current"


# ------------------------------------------------------------------ branches: unpushed and unmerged work
REF_RE = re.compile(r"^refs/(heads|remotes/origin)/[A-Za-z0-9._@+/-]{1,200}$")


def default_branch(path: str | Path) -> str | None:
    """origin's default branch (origin/HEAD), else main/master, else the current branch."""
    res = git(path, "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD", timeout=10)
    if res.returncode == 0 and res.stdout.strip().startswith("origin/"):
        return res.stdout.strip()[len("origin/"):]
    heads = set(git(path, "for-each-ref", "--format=%(refname:short)", "refs/heads", timeout=10).stdout.split())
    for name in ("main", "master"):
        if name in heads:
            return name
    current = git(path, "rev-parse", "--abbrev-ref", "HEAD", timeout=10).stdout.strip()
    return current if current and current != "HEAD" else None


def _ref_ok(path: str | Path, ref: str) -> bool:
    return bool(REF_RE.match(ref)) and ".." not in ref and not ref.endswith((".lock", "/")) \
        and git(path, "rev-parse", "--verify", "-q", f"{ref}^{{commit}}", timeout=10).returncode == 0


def _main_ref(path: str | Path, main: str) -> str:
    """What a merge goes on top of: the local main branch unless origin's is newer (it is fast-forwarded first)."""
    local, remote = f"refs/heads/{main}", f"refs/remotes/origin/{main}"
    has_local = git(path, "rev-parse", "--verify", "-q", local, timeout=10).returncode == 0
    has_remote = git(path, "rev-parse", "--verify", "-q", remote, timeout=10).returncode == 0
    if has_local and has_remote:
        return local if git(path, "merge-base", "--is-ancestor", remote, local, timeout=10).returncode == 0 else remote
    return local if has_local else remote


def _left_right(path: str | Path, base: str, ref: str) -> tuple[int, int]:
    """(commits only in base, commits only in ref)."""
    res = git(path, "rev-list", "--left-right", "--count", f"{base}...{ref}", timeout=30)
    try:
        left, right = res.stdout.split()
        return int(left), int(right)
    except ValueError:
        return 0, 0


def merge_preview(path: str | Path, base: str, ref: str) -> dict[str, Any]:
    """What merging `ref` into `base` would give, without touching anything (git merge-tree, git ≥ 2.38)."""
    res = git(path, "merge-tree", "--write-tree", "--name-only", "--no-messages", base, ref, timeout=60)
    if res.returncode not in (0, 1):
        return {}
    lines = [line for line in res.stdout.splitlines() if line.strip()]
    if res.returncode == 1:
        return {"conflict": True, "files": lines[1:21]}
    base_tree = git(path, "rev-parse", f"{base}^{{tree}}", timeout=10).stdout.strip()
    return {"conflict": False, "no_changes": bool(lines) and lines[0].strip() == base_tree}


def worktree_branches(path: str | Path) -> dict[str, str]:
    """branch → folder for every worktree (the project folder included)."""
    res = git(path, "worktree", "list", "--porcelain", timeout=10)
    out: dict[str, str] = {}
    folder = None
    for line in res.stdout.splitlines():
        if line.startswith("worktree "):
            folder = line[len("worktree "):]
        elif line.startswith("branch refs/heads/") and folder:
            out[line[len("branch refs/heads/"):]] = folder
    return out


def branch_report(path: str | Path) -> dict[str, Any]:
    """Work that is not on GitHub yet or not in the main branch: local commits to push, branches to merge
    (remote ones included). Branches whose content is already in main (squash-merged) are left out."""
    root = Path(path)
    if not root.is_dir() or not is_repo(root):
        return {"is_repo": False}
    main = default_branch(root)
    has_remote = git(root, "remote", "get-url", "origin", timeout=10).returncode == 0
    current = git(root, "rev-parse", "--abbrev-ref", "HEAD", timeout=10).stdout.strip()
    base = _main_ref(root, main) if main else None
    worktrees = worktree_branches(root)
    fmt = "%(refname)%00%(upstream:short)%00%(upstream:track)%00%(objectname:short)%00%(committerdate:iso-strict)%00%(subject)"
    rows = git(root, "for-each-ref", f"--format={fmt}", "refs/heads", "refs/remotes/origin", timeout=30).stdout.splitlines()
    local_names = {r.split("\0")[0][len("refs/heads/"):] for r in rows if r.startswith("refs/heads/")}
    branches: list[dict[str, Any]] = []
    for line in rows:
        parts = line.split("\0")
        if len(parts) != 6:
            continue
        ref, upstream, track, sha, date, subject = parts
        remote = ref.startswith("refs/remotes/")
        name = ref[len("refs/remotes/origin/"):] if remote else ref[len("refs/heads/"):]
        if remote and (name in ("HEAD", main) or name in local_names):
            continue
        unpushed = 0
        if not remote and has_remote:
            res = git(root, "rev-list", "--count", ref, "--not", "--remotes=origin", timeout=30)
            unpushed = int(res.stdout.strip() or 0) if res.returncode == 0 else 0
        behind, unmerged = _left_right(root, base, ref) if base and name != main else (0, 0)
        preview: dict[str, Any] = merge_preview(root, base, ref) if unmerged else {}
        if preview.get("no_changes"):
            unmerged = 0  # its changes are already in main (e.g. squash-merged on GitHub)
        if not unpushed and not unmerged:
            continue
        gone = "[gone]" in track
        folder = worktrees.get(name) if not remote else None
        branches.append({
            "name": name, "ref": ref, "remote": remote, "upstream": upstream or None, "gone": gone,
            "unpushed": unpushed, "unmerged": unmerged, "behind_main": behind, "is_main": name == main and not remote,
            "current": not remote and name == current, "conflict": bool(preview.get("conflict")),
            "conflict_files": preview.get("files") or [],
            "worktree": folder if folder and Path(folder).resolve() != root.resolve() else None,
            "last": {"sha": sha, "date": date, "subject": subject},
        })
    branches.sort(key=lambda b: b["last"]["date"], reverse=True)
    branches.sort(key=lambda b: not b["is_main"])
    merging = git(root, "rev-parse", "-q", "--verify", "MERGE_HEAD", timeout=10).returncode == 0
    return {"is_repo": True, "main": main, "current": current, "has_remote": has_remote, "branches": branches,
            "ci": (root / ".github" / "workflows").is_dir(), "merging": merging, "checked_at": time.time()}


def push_branch(path: str | Path, ref: str) -> str | None:
    """git push of a local branch (to its upstream name, creating the remote branch if needed)."""
    if not ref.startswith("refs/heads/") or not _ref_ok(path, ref):
        return tr("Invalid branch")
    name = ref[len("refs/heads/"):]
    upstream = git(path, "rev-parse", "--abbrev-ref", f"{name}@{{upstream}}", timeout=10).stdout.strip()
    target = upstream[len("origin/"):] if upstream.startswith("origin/") else name
    res = git(path, "push", "--set-upstream", "origin", f"{ref}:refs/heads/{target}", timeout=180)
    return None if res.returncode == 0 else (res.stderr or res.stdout).strip()[-1000:]


def merge_branch(path: str | Path, ref: str, push: bool = True) -> dict[str, Any]:
    """Merge a branch (local or origin's) into the main branch, fast-forward when possible, and push main.
    Where main is checked out in another folder than the project's, or nowhere, a temporary worktree is used,
    so the project folder stays as it is. A conflict aborts the merge and is reported."""
    import shutil
    import tempfile

    root = Path(path)
    main = default_branch(root)
    if not _ref_ok(root, ref):
        return {"ok": False, "error": tr("Invalid branch")}
    if not main or ref in (f"refs/heads/{main}", f"refs/remotes/origin/{main}"):
        return {"ok": False, "error": tr("Can't tell which branch to merge into")}
    has_remote = git(root, "remote", "get-url", "origin", timeout=10).returncode == 0
    if has_remote:
        error = fetch(root)
        if error:
            return {"ok": False, "error": error}
    if git(root, "rev-parse", "--verify", "-q", f"refs/heads/{main}", timeout=10).returncode != 0:
        res = git(root, "branch", "--track", main, f"origin/{main}", timeout=30)
        if res.returncode != 0:
            return {"ok": False, "error": (res.stderr or res.stdout).strip()[-500:]}
    where = worktree_branches(root).get(main)
    temp = None
    if where is None:
        temp = tempfile.mkdtemp(prefix="nightshift-merge-")
        res = git(root, "worktree", "add", "--quiet", temp, main, timeout=120)
        if res.returncode != 0:
            shutil.rmtree(temp, ignore_errors=True)
            return {"ok": False, "error": (res.stderr or res.stdout).strip()[-500:]}
        where = temp
    try:
        if git(where, "rev-parse", "-q", "--verify", "MERGE_HEAD", timeout=10).returncode == 0:
            return {"ok": False, "error": tr("The previous merge is not finished in {where}: finish or abort it "
                                             "(git merge --abort)", where=where)}
        dirty = porcelain(where)
        if any(xy[0] not in " ?" for xy, _, _ in dirty):
            return {"ok": False, "error": tr("There are staged changes (git add) in {where}: commit them first", where=where)}
        changed = set(git(where, "diff", "--name-only", f"refs/heads/{main}...{ref}", timeout=30).stdout.splitlines())
        touched = sorted(p for xy, p, _ in dirty if xy != "??" and p in changed)
        if touched:
            return {"ok": False, "error": tr("Uncommitted edits in files the branch changes: {files}", files=", ".join(touched[:5]))}
        if has_remote and git(where, "rev-parse", "--verify", "-q", f"refs/remotes/origin/{main}", timeout=10).returncode == 0:
            if git(where, "merge", "--ff-only", "--quiet", f"origin/{main}", timeout=120).returncode != 0:
                return {"ok": False, "error": tr("The local {main} has diverged from origin/{main}: sort it out first", main=main)}
        before = head(where)
        res = git(where, *_identity_args(Path(where)), "merge", "--no-edit", ref, timeout=180)
        if res.returncode != 0:
            in_merge = git(where, "rev-parse", "-q", "--verify", "MERGE_HEAD", timeout=10).returncode == 0
            if not in_merge:
                return {"ok": False, "error": (res.stderr or res.stdout).strip()[-800:]}
            files = [p for xy, p, _ in porcelain(where) if "U" in xy or xy in ("AA", "DD")]
            git(where, "merge", "--abort", timeout=60)
            return {"ok": False, "conflict": True, "files": files[:50],
                    "error": tr("Merge conflict") + (f": {', '.join(files[:5])}" if files else "") + tr(" — the merge was aborted")}
        after = head(where)
        result: dict[str, Any] = {"ok": True, "main": main, "merged": before != after, "head": after, "pushed": False}
        if push and has_remote:
            pushed = git(where, "push", "origin", f"refs/heads/{main}:refs/heads/{main}", timeout=180)
            if pushed.returncode == 0:
                result["pushed"] = True
            else:
                result["push_error"] = (pushed.stderr or pushed.stdout).strip()[-1000:]
        return result
    finally:
        if temp:
            git(root, "worktree", "remove", "--force", temp, timeout=60)
            shutil.rmtree(temp, ignore_errors=True)
            git(root, "worktree", "prune", timeout=30)


def merge_in_progress(path: str | Path) -> bool:
    return git(path, "rev-parse", "-q", "--verify", "MERGE_HEAD", timeout=10).returncode == 0
