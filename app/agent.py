"""Nightshift agent: runs the Nightshift queue's tasks on this computer.

One command connects a computer (the web interface shows it with the token: Settings → Devices):

    python3 nightshift-agent.pyz connect --server https://nightshift.example.com --token nsd_… --dir ~/nightshift

After that ``python3 ~/.nightshift/nightshift-agent.pyz`` (or the service ``install-service`` sets up) keeps it
running. The agent only makes outgoing HTTPS requests to the server: it asks for work, starts ``claude -p`` in the
project's folder inside --dir (cloning it on first use), writes the project's .env from the server, and sends the
CLI's events back, so the task, its log and its result are on the Nightshift site as usual. After a run it makes
the auto-commit, pushes it and keeps the Claude session on the server, so the next run can be on any device.

Needs Python 3.9+, git and Claude Code signed in on this computer (``claude auth login``). Stdlib only.
Logs go to stderr in English.
"""
from __future__ import annotations

import argparse
import gzip
import io
import json
import logging
import os
import platform
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import tarfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from . import __version__, claude_cli, files, gallery, gitops, screen
from .i18n import set_language, tr
from .sessions import claude_home, project_folder_name, valid_session_id

log = logging.getLogger("nightshift.agent")

GRACE_SIGINT = 45.0
GRACE_SIGTERM = 15.0
HEARTBEAT = 10.0          # an empty batch of events at least this often while a run goes on
BATCH_WAIT = 0.5
FINISH_RETRY_FOR = 6 * 3600.0
ASK_WORKERS = 4           # questions about files answered at once (a gallery asks for many pictures)


def agent_home() -> Path:
    raw = os.environ.get("NIGHTSHIFT_AGENT_HOME", "").strip()
    return Path(raw).expanduser() if raw else Path.home() / ".nightshift"


def config_path() -> Path:
    return agent_home() / "agent.json"


def load_config() -> dict[str, Any]:
    try:
        data = json.loads(config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_config(data: dict[str, Any]) -> None:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)  # the token
    except OSError:
        pass
    os.replace(tmp, path)


# --------------------------------------------------------------------------- talking to the server

MACOS_KEYCHAINS = ("/System/Library/Keychains/SystemRootCertificates.keychain", "/Library/Keychains/System.keychain")
_SSL_CONTEXT: ssl.SSLContext | None = None


def _system_roots_pem() -> str:
    """The trusted root certificates of macOS (curl and Safari use them) in PEM: Python from python.org
    doesn't read the keychain and ships with no certificates until “Install Certificates.command” is run."""
    chunks = []
    for keychain in MACOS_KEYCHAINS:
        if not Path(keychain).exists():
            continue
        try:
            out = subprocess.run(["security", "find-certificate", "-a", "-p", keychain],
                                 capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.SubprocessError):
            continue
        if out.returncode == 0:
            chunks.append(out.stdout)
    return "".join(chunks)


def ssl_context() -> ssl.SSLContext:
    """Python's default certificates; when it has none (python.org builds on macOS), certifi if installed,
    otherwise the macOS keychain, saved to ~/.nightshift/cacerts.pem."""
    global _SSL_CONTEXT
    if _SSL_CONTEXT is not None:
        return _SSL_CONTEXT
    context = ssl.create_default_context()
    if not context.cert_store_stats().get("x509_ca") and not os.environ.get("SSL_CERT_FILE"):
        cafile = None
        try:
            import certifi  # type: ignore[import-not-found]

            cafile = certifi.where()
        except ImportError:
            if sys.platform == "darwin":
                pem = _system_roots_pem()
                if "BEGIN CERTIFICATE" in pem:
                    target = agent_home() / "cacerts.pem"
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(pem, encoding="utf-8")
                    cafile = str(target)
        if cafile:
            try:
                context.load_verify_locations(cafile=cafile)
                log.info("TLS: Python has no certificates of its own, using %s", cafile)
            except (OSError, ssl.SSLError) as exc:
                log.warning("TLS: could not load %s: %s", cafile, exc)
    _SSL_CONTEXT = context
    return context

class ApiError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(f"HTTP {status}: {detail}")
        self.status, self.detail = status, detail


class Api:
    def __init__(self, server: str, token: str):
        self.server = server.rstrip("/")
        self.token = token

    def _context(self) -> ssl.SSLContext | None:
        return ssl_context() if self.server.startswith("https:") else None

    def request(self, method: str, path: str, payload: Any = None, data: bytes | None = None,
                timeout: float = 60.0, raw: bool = False, content_type: str = "application/json") -> Any:
        body = data
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(self.server + path, data=body, method=method)
        req.add_header("Authorization", f"Bearer {self.token}")
        req.add_header("X-Nightshift", "1")
        req.add_header("User-Agent", f"nightshift-agent/{__version__}")
        if body is not None:
            req.add_header("Content-Type", content_type)
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=self._context()) as resp:  # noqa: S310
                content = resp.read()
        except urllib.error.HTTPError as exc:
            text = exc.read().decode("utf-8", "replace")
            try:
                detail = json.loads(text).get("detail") or text
            except ValueError:
                detail = text
            raise ApiError(exc.code, str(detail)[:500]) from None
        if raw:
            return content
        return json.loads(content.decode("utf-8")) if content else {}

    def download(self, path: str, target: Path, timeout: float = 600.0) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".part")
        req = urllib.request.Request(self.server + path)
        req.add_header("Authorization", f"Bearer {self.token}")
        req.add_header("User-Agent", f"nightshift-agent/{__version__}")
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=self._context()) as resp, \
                    open(tmp, "wb") as fh:  # noqa: S310
                shutil.copyfileobj(resp, fh, 1024 * 1024)
        except urllib.error.HTTPError as exc:
            tmp.unlink(missing_ok=True)
            raise ApiError(exc.code, exc.reason) from None
        os.replace(tmp, target)


def retrying(fn, what: str, give_up_after: float = FINISH_RETRY_FOR, stop: threading.Event | None = None):
    """Calls fn until it works: the server may be restarting (a deploy) or the network may be away."""
    started, delay = time.time(), 2.0
    while True:
        try:
            return fn()
        except ApiError as exc:
            if exc.status in (400, 401, 403, 404, 409, 413, 422):
                raise
            error = str(exc)
        except (OSError, ValueError) as exc:
            error = str(exc)
        if time.time() - started > give_up_after or (stop is not None and stop.is_set()):
            raise TimeoutError(f"{what}: {error}")
        log.warning("%s failed (%s), retrying in %.0f s", what, error, delay)
        time.sleep(delay)
        delay = min(delay * 2, 30.0)


# --------------------------------------------------------------------------- preparing the project

def _git_ok(path: Path, *args: str, timeout: int = 600) -> tuple[bool, str]:
    out = gitops.git(path, *args, timeout=timeout)
    return out.returncode == 0, (out.stderr or out.stdout).strip()


def prepare_folder(root: Path, project: dict, say) -> Path:
    """The project's folder on this device: cloned from its git address the first time."""
    folder = root / project["folder"]
    if folder.is_dir() and any(folder.iterdir()):
        return folder
    url = (project.get("git_url") or "").strip()
    if url:
        say(f"cloning {url} into {folder}")
        folder.parent.mkdir(parents=True, exist_ok=True)
        if folder.is_dir():
            folder.rmdir()
        error = gitops.clone(url, folder)
        if error:
            raise RuntimeError(f"git clone {url}: {error}")
        return folder
    say(f"creating the empty folder {folder} (the project has no git address)")
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def write_env(folder: Path, project: dict, say, backups: Path | None = None) -> None:
    """The project's environment kept on the server goes into its .env here (never into git)."""
    text, name = project.get("env") or "", project.get("env_name") or ".env"
    if not text:
        return
    target = (folder / name).resolve()
    if folder.resolve() not in target.parents:
        raise RuntimeError(f"the env file {name} is outside the project folder")
    if gitops.is_repo(folder):
        tracked = gitops.git(folder, "ls-files", "--error-unmatch", "--", name).returncode == 0
        if tracked:
            say(f"{name} is tracked by git: not written (keep secrets out of the repository)")
            return
        exclude = folder / ".git" / "info" / "exclude"
        try:
            lines = exclude.read_text(encoding="utf-8").splitlines() if exclude.is_file() else []
            if "/" + name not in lines and name not in lines:
                exclude.parent.mkdir(parents=True, exist_ok=True)
                with exclude.open("a", encoding="utf-8") as fh:
                    fh.write(("\n" if lines and lines[-1] else "") + "/" + name + "\n")
        except OSError:
            pass
    current = target.read_text(encoding="utf-8", errors="replace") if target.is_file() else None
    if current == text:
        return
    if current is not None and backups is not None:
        # outside the project, so that an auto-commit never picks the old secrets up
        backup = backups / project["folder"] / (name.replace("/", "_") + f".{int(time.time())}")
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(target, backup)
        say(f"{name} differed from the one kept on the server: the old one is saved in {backup}")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    say(f"{name} written from the server")


def unpack(data_path: Path, target: Path) -> None:
    tmp = target.with_name(target.name + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    with tarfile.open(data_path, "r:gz") as archive:
        for member in archive.getmembers():
            name = member.name
            if not member.isfile() or name.startswith(("/", "\\")) or ".." in Path(name).parts:
                continue  # only plain files inside the folder
            dest = tmp / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            src = archive.extractfile(member)
            if src is None:
                continue
            with src, open(dest, "wb") as fh:
                shutil.copyfileobj(src, fh)
    shutil.rmtree(target, ignore_errors=True)
    os.replace(tmp, target)


def session_path(session_id: str) -> Path | None:
    root = claude_home() / "projects"
    if not root.is_dir():
        return None
    found = sorted(root.glob(f"*/{session_id}.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    return found[0] if found else None


def ensure_session(api: Api, session_id: str, cwd: Path, say) -> None:
    """--resume finds a session only in the folder of the current directory: bring it here (from another
    folder on this computer, or from the server where the last device left it)."""
    target = claude_home() / "projects" / project_folder_name(str(cwd)) / f"{session_id}.jsonl"
    local = session_path(session_id)
    if local is not None and local.resolve() == target.resolve():
        return
    try:
        api.download(f"/api/agent/sessions/{session_id}", target)
        say("the session came from the server")
        return
    except ApiError as exc:
        if exc.status != 404:
            raise
    if local is not None:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(local, target)
    else:
        say("the session to continue was not found here or on the server")


# --------------------------------------------------------------------------- one run

class Run:
    def __init__(self, agent: "Agent", job: dict):
        self.agent, self.job = agent, job
        self.api = agent.api
        self.run_id = int(job["run_id"])
        self.proc: subprocess.Popen | None = None
        self.lines: list[str] = []
        self.stderr: list[str] = []
        self.stderr_tail: list[str] = []
        self.lock = threading.Lock()
        self.seq = 0
        self.done = threading.Event()
        self.abandoned = threading.Event()
        self.stop_level = 0               # 0 none, 1 interrupt, 2 terminate, 3 kill
        self.stop_at: float | None = None
        self.result: dict | None = None
        self.result_at: float | None = None
        self.session_id = job["spec"].get("resume") or job["spec"].get("session_id")
        self.pushed = False
        self.screen_config: Path | None = None
        self.thread = threading.Thread(target=self.main, name=f"run-{self.run_id}", daemon=True)

    # events -------------------------------------------------------------
    def say(self, text: str) -> None:
        log.info("run %s: %s", self.run_id, text)
        with self.lock:
            self.lines.append(f"nightshift-agent: {text}")

    def flush(self, final: bool = False) -> None:
        with self.lock:
            lines, stderr = list(self.lines), list(self.stderr)
            seq = self.seq
        if not lines and not stderr and not final:
            answer = self.api.request("POST", f"/api/agent/runs/{self.run_id}/events",
                                      {"seq": seq, "lines": [], "stderr": []}, timeout=30)
        else:
            answer = self.api.request("POST", f"/api/agent/runs/{self.run_id}/events",
                                      {"seq": seq, "lines": lines, "stderr": stderr}, timeout=60)
            with self.lock:
                del self.lines[:len(lines)]
                del self.stderr[:len(stderr)]
                self.seq += len(lines)
        if not answer.get("known", True):
            log.warning("run %s: the server no longer knows this run, stopping it", self.run_id)
            self.abandoned.set()
            self.signal("kill")
        elif answer.get("stop"):
            self.signal(answer["stop"])

    def sender(self) -> None:
        last = 0.0
        while not self.done.is_set() and not self.abandoned.is_set():
            time.sleep(BATCH_WAIT)
            if self.done.is_set():
                break  # report() sends the rest
            with self.lock:
                pending = bool(self.lines or self.stderr)
            if not pending and time.time() - last < HEARTBEAT:
                continue
            try:
                self.flush()
                last = time.time()
            except ApiError as exc:
                if exc.status == 404:
                    self.abandoned.set()
                    self.signal("kill")
                else:
                    log.warning("run %s: sending events failed: %s", self.run_id, exc)
            except (OSError, ValueError) as exc:
                log.warning("run %s: sending events failed (%s); will retry", self.run_id, exc)

    # stopping -------------------------------------------------------------
    def signal(self, how: str) -> None:
        level = {"interrupt": 1, "terminate": 2, "kill": 3}.get(how, 0)
        if level <= self.stop_level:
            return
        self.stop_level = level
        if self.stop_at is None:
            self.stop_at = time.time()
            threading.Thread(target=self.escalate, daemon=True).start()
        self._send(level)

    def _send(self, level: int) -> None:
        proc = self.proc
        if proc is None or proc.poll() is not None:
            return
        try:
            if level == 1:
                proc.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGINT)  # type: ignore[attr-defined]
            elif level == 2:
                proc.terminate()
            elif os.name == "nt":
                proc.kill()
            else:
                os.killpg(proc.pid, signal.SIGKILL)
        except (OSError, ValueError):
            pass

    def escalate(self) -> None:
        for wait, level in ((GRACE_SIGINT, 2), (GRACE_SIGTERM, 3)):
            deadline = time.time() + wait
            while time.time() < deadline:
                if self.proc is not None and self.proc.poll() is not None:
                    return
                if self.done.is_set():
                    return
                time.sleep(0.5)
            if self.stop_level < level:
                self.stop_level = level
                self._send(level)

    # the run --------------------------------------------------------------
    def main(self) -> None:
        threading.Thread(target=self.sender, daemon=True).start()
        finish: dict[str, Any] = {"exit_code": None, "changes": [], "stderr": []}
        try:
            self.execute(finish)
        except Exception as exc:  # noqa: BLE001 - whatever happens, the server must hear about it
            log.exception("run %s failed", self.run_id)
            finish["prepare_error"] = finish.get("prepare_error") or str(exc)[:2000]
        finally:
            if self.screen_config is not None:
                self.screen_config.unlink(missing_ok=True)
            self.done.set()
            self.report(finish)
            self.agent.forget(self)

    def execute(self, finish: dict[str, Any]) -> None:
        job, project = self.job, self.job["project"]
        set_language(job.get("language"))
        root = self.agent.root
        try:
            folder = prepare_folder(root, project, self.say)
            write_env(folder, project, self.say, root / ".nightshift" / "env-backups")
            spec_data = dict(job["spec"])
            marks: dict[str, str] = {}
            if job.get("context"):
                target = root / ".nightshift" / "context" / str(project["id"])
                bundle = root / ".nightshift" / "tmp" / f"context-{self.run_id}.tar.gz"
                self.api.download(f"/api/agent/runs/{self.run_id}/bundle/context", bundle)
                unpack(bundle, target)
                bundle.unlink(missing_ok=True)
                marks["{{NIGHTSHIFT_CONTEXT}}"] = str(target)
            if job.get("uploads"):
                target = root / ".nightshift" / "uploads" / f"task-{job['task_id']}"
                bundle = root / ".nightshift" / "tmp" / f"uploads-{self.run_id}.tar.gz"
                self.api.download(f"/api/agent/runs/{self.run_id}/bundle/uploads", bundle)
                unpack(bundle, target)
                bundle.unlink(missing_ok=True)
                marks["{{NIGHTSHIFT_UPLOADS}}"] = str(target)

            def fill(text: str) -> str:
                for mark, value in marks.items():
                    text = text.replace(mark, value)
                return text

            spec_data["prompt"] = fill(spec_data.get("prompt") or "")
            spec_data["append_prompt"] = fill(spec_data.get("append_prompt") or "")
            spec_data["add_dirs"] = [fill(d) for d in spec_data.get("add_dirs") or [] if "{{NIGHTSHIFT_" not in fill(d)]
            spec = claude_cli.RunSpec(**{k: v for k, v in spec_data.items() if k in claude_cli.RunSpec.__dataclass_fields__})
            if job.get("screen"):
                self.add_screen(spec, root)
            if spec.resume:
                ensure_session(self.api, spec.resume, folder, self.say)
        except Exception as exc:  # noqa: BLE001
            finish["prepare_error"] = str(exc)[:2000]
            self.say(f"could not prepare the project: {exc}")
            return
        if self.stop_level:
            return

        snap = gitops.snapshot(folder)
        finish["git_before"] = snap.get("head")
        if job.get("kind") == "resume" and snap.get("git") and not snap.get("clean"):
            if set(snap.get("dirty") or {}) <= set(job.get("own_changes") or []):
                snap["clean"], snap["inherited"] = True, sorted(snap.get("dirty") or {})

        args, stdin_text = claude_cli.build_command(self.agent.claude_bin, spec, self.agent.cli_version)
        env = claude_cli.child_env(dict(os.environ), "subscription", None)
        popen: dict[str, Any] = {
            "cwd": str(folder), "env": env, "stdout": subprocess.PIPE, "stderr": subprocess.PIPE,
            "stdin": subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
        }
        if os.name == "nt":
            popen["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
        else:
            popen["start_new_session"] = True
        try:
            self.proc = subprocess.Popen(args, **popen)
        except OSError as exc:
            finish["prepare_error"] = f"could not start Claude Code ({self.agent.claude_bin}): {exc}"
            return
        if self.stop_level:
            self._send(self.stop_level)
        self.say(f"claude started in {folder}")

        def pump_stderr() -> None:
            for raw in iter(self.proc.stderr.readline, b""):
                text = raw.decode("utf-8", "replace").rstrip()[:2000]
                with self.lock:
                    self.stderr.append(text)
                self.stderr_tail = (self.stderr_tail + [text])[-80:]

        def feed() -> None:
            try:
                self.proc.stdin.write((stdin_text or "").encode("utf-8"))
                self.proc.stdin.close()
            except OSError:
                pass

        threading.Thread(target=pump_stderr, daemon=True).start()
        if stdin_text is not None:
            threading.Thread(target=feed, daemon=True).start()
        for raw in iter(self.proc.stdout.readline, b""):
            text = raw.decode("utf-8", "replace").rstrip("\n")
            if not text.strip():
                continue
            try:
                event = json.loads(text)
            except ValueError:
                event = None
            if isinstance(event, dict):
                if event.get("type") == "result":
                    self.result, self.result_at = event, time.time()
                elif event.get("type") == "system" and event.get("subtype") == "init" and event.get("session_id"):
                    self.session_id = event["session_id"]
            with self.lock:
                self.lines.append(text)
        finish["exit_code"] = self.proc.wait()
        if self.abandoned.is_set():
            return

        res = self.result or {}
        cut = self.stop_at is not None and (self.result_at is None or self.result_at >= self.stop_at)
        success = bool(res) and not res.get("is_error") and not str(res.get("terminal_reason") or "").startswith("aborted") \
            and not cut
        changes, git_after = gitops.changes_since(folder, snap)
        if success and job.get("auto_commit") and snap.get("git") and snap.get("clean") and (changes or snap.get("inherited")):
            new_head, error = gitops.commit_all(folder, job.get("title") or "Nightshift task", job.get("commit_body") or "")
            if new_head and not error:
                git_after = new_head
                changes = gitops.diff_commits(folder, snap.get("head"), new_head)
                if job.get("push"):
                    finish["push_error"] = self.push(folder)
                    finish["pushed"] = self.pushed
            elif error:
                finish["commit_error"] = error
        finish["changes"], finish["git_after"] = changes, git_after
        self.upload_session(folder)

    def add_screen(self, spec: claude_cli.RunSpec, root: Path) -> None:
        """The device lets Claude see and control its screen: the agent's own MCP server for it."""
        state = screen.probe()
        if not state.get("ok"):
            self.say(f"the screen tools may not work here: {state.get('error')}")
        config = root / ".nightshift" / "tmp" / f"screen-mcp-{self.run_id}.json"
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text(json.dumps(screen.mcp_config(sys.executable, code_path())), encoding="utf-8")
        self.screen_config = config
        spec.mcp_configs = [*spec.mcp_configs, str(config)]
        spec.allowed_tools = [*spec.allowed_tools, f"mcp__{screen.MCP_NAME}"]
        self.say("Claude can see and control the screen of this computer in this run")

    def push(self, folder: Path) -> str | None:
        if not gitops.git(folder, "remote").stdout.strip():
            return None  # nowhere to push: a local-only project
        upstream = gitops.git(folder, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}").returncode == 0
        ok, out = _git_ok(folder, *(("push",) if upstream else ("push", "-u", "origin", "HEAD")), timeout=300)
        if ok:
            self.say("the commit is pushed")
            self.pushed = True
            return None
        self.say(f"git push failed: {out[:300]}")
        return out[:1000]

    def upload_session(self, folder: Path) -> None:
        if not self.session_id or not valid_session_id(self.session_id):
            return
        path = session_path(self.session_id)
        if path is None:
            return
        buffer = io.BytesIO()
        with open(path, "rb") as src, gzip.GzipFile(fileobj=buffer, mode="wb") as dst:
            shutil.copyfileobj(src, dst, 1024 * 1024)
        try:
            retrying(lambda: self.api.request("PUT", f"/api/agent/sessions/{self.session_id}?run_id={self.run_id}",
                                              data=buffer.getvalue(), timeout=300, content_type="application/gzip"),
                     "uploading the session", give_up_after=600)
        except (ApiError, TimeoutError) as exc:
            log.warning("run %s: the session stays only on this computer: %s", self.run_id, exc)

    def report(self, finish: dict[str, Any]) -> None:
        if self.abandoned.is_set():
            return
        finish["stderr"] = self.stderr_tail[-80:]
        try:
            retrying(lambda: self.flush(final=True), "sending the last events")
            if self.abandoned.is_set():
                return
            retrying(lambda: self.api.request("POST", f"/api/agent/runs/{self.run_id}/finish", finish, timeout=60),
                     "reporting the end of the run")
        except (ApiError, TimeoutError) as exc:
            log.error("run %s: could not report the end to the server: %s", self.run_id, exc)


# --------------------------------------------------------------------------- the server's questions about files

_SCREEN_SIZE: list = [None, 0.0]   # the screen's size and when it was learnt (a click shouldn't ask every time)


def answer_screen(ask: dict) -> Any:
    """The web interface looks at this computer's screen (a picture) or clicks and types on it."""
    if ask.get("op") == "screen":
        shot = screen.capture(int(ask.get("max_side") or screen.MAX_SIDE))
        _SCREEN_SIZE[:] = [(shot.screen_width, shot.screen_height), time.time()]
        return shot.data, shot.mime
    action = ask.get("action") if isinstance(ask.get("action"), dict) else {}
    if _SCREEN_SIZE[0] is None or time.time() - _SCREEN_SIZE[1] > 30:
        _SCREEN_SIZE[:] = [screen.backend().screen_size(), time.time()]
    screen.perform(action, screen.by_fraction(_SCREEN_SIZE[0]))
    return {"ok": True}


def answer_ask(root: Path, ask: dict) -> Any:
    """The server asks about this device's copy of a project (the Artifacts tab): a dict, or (bytes, mime)."""
    if ask.get("op") in ("screen", "input"):
        return answer_screen(ask)
    base = root.resolve()
    folder = (base / str(ask.get("folder") or "")).resolve()
    if folder == base or base not in folder.parents:
        raise files.PathError(tr("The path leads outside the project"))
    if not folder.is_dir():
        raise files.PathError(tr("The project is not on this device yet (no folder {folder})", folder=str(folder)))
    op, rel = ask.get("op"), str(ask.get("path") or "")
    if op == "list":
        return files.list_dir(folder, rel)
    if op == "preview":
        return files.preview(folder, rel)
    if op == "raw":
        return files.read_raw(folder, rel)
    if op == "diff":
        files.resolve_inside(folder, rel)
        sha = ask.get("sha") if isinstance(ask.get("sha"), str) else None
        return {"diff": gitops.file_diff(folder, sha, rel)}
    if op == "images":
        return {"images": gallery.image_sizes(folder)}
    if op == "exists":
        paths = [str(x) for x in ask.get("paths") or []]
        return {"exists": files.existing(folder, paths)}
    raise ValueError(f"unknown question: {op}")


# --------------------------------------------------------------------------- the agent

class Agent:
    def __init__(self, api: Api, root: Path, claude_bin: str = "claude"):
        self.api, self.root = api, root
        self.claude_bin = claude_bin
        self.cli_version: tuple[int, ...] | None = None
        self.claude_version: str | None = None
        self.runs: dict[int, Run] = {}
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.ask_slots = threading.BoundedSemaphore(ASK_WORKERS)

    def info(self) -> dict[str, Any]:
        env = claude_cli.child_env(dict(os.environ), "subscription", None)
        version, _error = claude_cli.cli_version(self.claude_bin, env)
        self.claude_version = version
        self.cli_version = claude_cli.parse_version(version)
        git = shutil.which("git")
        return {
            "platform": f"{platform.system()} {platform.release()} {platform.machine()}".strip(),
            "root": str(self.root), "agent_version": __version__, "claude_version": version or "",
            "hostname": socket.gethostname()[:100], "python": platform.python_version(), "git": bool(git),
            "screen": screen.probe(),
        }

    def forget(self, run: Run) -> None:
        with self.lock:
            self.runs.pop(run.run_id, None)

    def hello(self) -> dict:
        self.root.mkdir(parents=True, exist_ok=True)
        answer = retrying(lambda: self.api.request("POST", "/api/agent/hello", {"info": self.info()}, timeout=30),
                          "connecting to the server", give_up_after=float("inf"), stop=self.stop)
        set_language(answer.get("language"))
        log.info("connected to %s as the device “%s”; projects in %s", self.api.server, answer["device"]["name"], self.root)
        return answer

    def loop(self, once: bool = False) -> None:
        answer = self.hello()
        delay = 2.0
        while not self.stop.is_set():
            with self.lock:
                running = list(self.runs)
            try:
                reply = self.api.request("POST", "/api/agent/poll", {"running": running, "wait": not once},
                                         timeout=float(answer.get("poll") or 25) + 20)
                delay = 2.0
            except ApiError as exc:
                if exc.status == 401:
                    log.error("the server refused the token: %s", exc.detail)
                    raise SystemExit(2) from None
                log.warning("poll failed: %s", exc)
                time.sleep(delay)
                delay = min(delay * 2, 30.0)
                continue
            except (OSError, ValueError) as exc:
                log.warning("the server is unreachable (%s), retrying in %.0f s", exc, delay)
                time.sleep(delay)
                delay = min(delay * 2, 30.0)
                continue
            for run_id, how in (reply.get("stops") or {}).items():
                with self.lock:
                    run = self.runs.get(int(run_id))
                if run is not None:
                    run.signal(how)
            for ask in reply.get("asks") or []:
                threading.Thread(target=self.answer, args=(ask,), name="ask", daemon=True).start()
            for job in reply.get("jobs") or []:
                run = Run(self, job)
                with self.lock:
                    self.runs[run.run_id] = run
                log.info("run %s: task #%s “%s” in %s", run.run_id, job.get("task_id"), job.get("title"),
                         job["project"]["folder"])
                run.thread.start()
            if reply.get("version") and reply["version"] != __version__ and not self.runs:
                self.self_update(reply["version"])
            if once:
                with self.lock:
                    threads = [r.thread for r in self.runs.values()]
                for thread in threads:
                    thread.join()
                return

    def answer(self, ask: dict) -> None:
        ask_id = urllib.parse.quote(str(ask.get("id") or ""), safe="")
        with self.ask_slots:
            try:
                result = answer_ask(self.root, ask)
            except (OSError, ValueError, screen.ScreenError) as exc:  # files.PathError is a ValueError
                result = {"error": str(exc) or exc.__class__.__name__}
            except Exception as exc:  # noqa: BLE001 - a bad question must not stop the agent
                log.exception("answering %s", ask.get("op"))
                result = {"error": str(exc) or exc.__class__.__name__}
        try:
            if isinstance(result, tuple):
                data, mime = result
                self.api.request("POST", f"/api/agent/asks/{ask_id}?mime={urllib.parse.quote(mime, safe='')}",
                                 data=data, timeout=300, content_type="application/octet-stream")
            else:
                self.api.request("POST", f"/api/agent/asks/{ask_id}", result, timeout=60)
        except (ApiError, OSError, ValueError) as exc:
            log.warning("could not send the answer about %s: %s", ask.get("op"), exc)

    def self_update(self, version: str) -> None:
        """The server has a newer Nightshift: take its agent and start again (only between runs)."""
        current = Path(sys.argv[0]).resolve()
        if current.suffix != ".pyz" or not current.is_file():
            return
        log.info("updating the agent %s → %s", __version__, version)
        try:
            self.api.download("/api/agent/download", current)
        except (ApiError, OSError) as exc:
            log.warning("could not update the agent: %s", exc)
            return
        os.execv(sys.executable, [sys.executable, str(current), *sys.argv[1:]])


# --------------------------------------------------------------------------- the command line

def code_path() -> str:
    """Where the agent's code is: the .pyz itself, or the folder that holds the app package."""
    return str(Path(__file__).resolve().parent.parent)


def screen_test(out: Path) -> int:
    """Takes a screenshot and moves the mouse a little: on macOS the first run asks for the permissions."""
    state = screen.probe()
    print(json.dumps(state, indent=2, ensure_ascii=False))
    print(f"Python: {os.path.realpath(sys.executable)}")
    code = 0
    try:
        shot = screen.capture()
        if not out.suffix:
            out = out.with_suffix(".jpg" if shot.mime == "image/jpeg" else ".png")
        out.write_bytes(shot.data)
        print(f"Screenshot: {out} ({shot.width}x{shot.height} px, screen {shot.screen_width}x{shot.screen_height})")
    except screen.ScreenError as exc:
        print(f"Screenshot failed: {exc}")
        code = 1
    try:
        width, height = screen.backend().screen_size()
        screen.backend().move(width // 2, height // 2)
        print(f"Mouse moved to the middle of the screen ({width // 2}, {height // 2})")
    except (screen.ScreenError, ValueError) as exc:
        print(f"Mouse control failed: {exc}")
        code = 1
    return code


def install_service(pyz: Path) -> str:
    """Starts the agent with the computer: a launchd agent on macOS, a systemd user service on Linux."""
    python = sys.executable
    if sys.platform == "darwin":
        plist = Path.home() / "Library" / "LaunchAgents" / "com.nightshift.agent.plist"
        plist.parent.mkdir(parents=True, exist_ok=True)
        logs = agent_home() / "agent.log"
        path_env = os.environ.get("PATH", "/usr/bin:/bin")
        plist.write_text(f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.nightshift.agent</string>
  <key>ProgramArguments</key><array><string>{python}</string><string>{pyz}</string><string>run</string></array>
  <key>EnvironmentVariables</key><dict><key>PATH</key><string>{path_env}</string></dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>{logs}</string>
  <key>StandardErrorPath</key><string>{logs}</string>
</dict></plist>
""", encoding="utf-8")
        subprocess.run(["launchctl", "unload", str(plist)], capture_output=True)
        subprocess.run(["launchctl", "load", "-w", str(plist)], check=False)
        return f"launchd agent {plist} (log: {logs})"
    if sys.platform.startswith("linux"):
        unit = Path.home() / ".config" / "systemd" / "user" / "nightshift-agent.service"
        unit.parent.mkdir(parents=True, exist_ok=True)
        path_env = os.environ.get("PATH", "/usr/bin:/bin")
        unit.write_text(f"""[Unit]
Description=Nightshift agent (runs Nightshift tasks on this computer)
After=network-online.target

[Service]
ExecStart={python} {pyz} run
Environment=PATH={path_env}
Restart=always
RestartSec=10

[Install]
WantedBy=default.target
""", encoding="utf-8")
        subprocess.run(["systemctl", "--user", "daemon-reload"], check=False)
        subprocess.run(["systemctl", "--user", "enable", "--now", "nightshift-agent"], check=False)
        return f"systemd user service {unit} (log: journalctl --user -u nightshift-agent -f)"
    raise SystemExit("install-service: only macOS and Linux; on Windows add `python nightshift-agent.pyz run` "
                     "to the Task Scheduler with the trigger “At log on”")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="nightshift-agent", description="Runs Nightshift tasks on this computer.")
    sub = parser.add_subparsers(dest="command")
    connect = sub.add_parser("connect", help="save the server, the token and the projects folder, then run")
    connect.add_argument("--server", required=True, help="the Nightshift address, e.g. https://nightshift.example.com")
    connect.add_argument("--token", required=True, help="the device token from Settings → Devices")
    connect.add_argument("--dir", default="~/nightshift", help="where the projects live on this computer")
    connect.add_argument("--claude", default="", help="path to the claude binary (default: found in PATH)")
    connect.add_argument("--service", action="store_true", help="also start the agent with the computer")
    connect.add_argument("--no-run", action="store_true", help="only save the settings")
    run = sub.add_parser("run", help="run with the saved settings (the default)")
    run.add_argument("--once", action="store_true", help=argparse.SUPPRESS)
    sub.add_parser("install-service", help="start the agent with the computer (macOS, Linux)")
    sub.add_parser("status", help="show the saved settings")
    test = sub.add_parser("screen-test", help="check the screenshot and the mouse control (asks for permissions on macOS)")
    test.add_argument("--out", default="", help="where to save the screenshot (default: ~/.nightshift/screen-test.*)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    pyz = agent_home() / "nightshift-agent.pyz"
    here = Path(sys.argv[0]).resolve() if sys.argv and sys.argv[0] else None
    if args.command == "connect":
        claude_bin = args.claude or shutil.which("claude") or str(Path.home() / ".local" / "bin" / "claude")
        save_config({"server": args.server.rstrip("/"), "token": args.token.strip(),
                     "root": str(Path(args.dir).expanduser().resolve()), "claude": claude_bin})
        if here is not None and here.suffix == ".pyz" and here.is_file() and here != pyz.resolve():
            pyz.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(here, pyz)
        print(f"Saved to {config_path()}. The agent: {pyz}")
        if args.service:
            print("Service:", install_service(pyz))
            return
        if args.no_run:
            return
    elif args.command == "install-service":
        print("Service:", install_service(pyz if pyz.is_file() else here))
        return
    elif args.command == "screen-test":
        target = Path(args.out).expanduser() if args.out else agent_home() / "screen-test"
        target.parent.mkdir(parents=True, exist_ok=True)
        raise SystemExit(screen_test(target))
    elif args.command == "status":
        data = load_config()
        print(json.dumps({**data, "token": (data.get("token") or "")[:8] + "…"}, indent=2))
        return
    config = load_config()
    if not config.get("server") or not config.get("token"):
        raise SystemExit("Not connected yet: run `connect --server … --token …` (the command is in Nightshift → "
                         "Settings → Devices)")
    agent = Agent(Api(config["server"], config["token"]), Path(config.get("root") or "~/nightshift").expanduser(),
                  config.get("claude") or "claude")
    try:
        agent.loop(once=bool(getattr(args, "once", False)))
    except KeyboardInterrupt:
        agent.stop.set()
        with agent.lock:
            runs = list(agent.runs.values())
        for run in runs:
            run.signal("interrupt")
        for run in runs:
            run.thread.join(GRACE_SIGINT + GRACE_SIGTERM + 5)


if __name__ == "__main__":
    main()
