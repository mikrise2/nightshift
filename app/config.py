"""Configuration from environment variables and an optional .env file."""
from __future__ import annotations

import ipaddress
import os
import shutil
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

# `python -m app reload` drops this file in the data folder; the running service picks it up within seconds.
RESTART_REQUEST = "restart-request"


def load_dotenv(path: Path) -> None:
    """Tiny .env reader: KEY=VALUE per line. Variables already set in the environment win."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export "):].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key:
            os.environ.setdefault(key, value)


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _opt(name: str) -> str | None:
    value = os.environ.get(name, "").strip()
    return value or None


def find_claude_binary() -> str:
    """Locate the official Claude Code CLI. Services often run without ~/.local/bin on PATH."""
    explicit = _opt("NIGHTSHIFT_CLAUDE_BIN")
    if explicit:
        return explicit
    found = shutil.which("claude")
    if found:
        return found
    for candidate in (
        Path.home() / ".local" / "bin" / "claude",
        Path.home() / ".local" / "bin" / "claude.exe",
        Path("/usr/local/bin/claude"),
        Path("/usr/bin/claude"),
    ):
        if candidate.exists():
            return str(candidate)
    return "claude"


LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


@dataclass(frozen=True)
class Config:
    data_dir: Path
    host: str
    port: int
    password: str | None
    auth_enabled: bool
    cookie_secure: bool
    claude_bin: str
    projects_root: Path | None
    api_key: str | None
    telegram_token: str | None
    telegram_chat_id: str | None
    webhook_url: str | None
    public_url: str | None
    trusted_proxies: tuple = ()   # reverse proxies whose X-Forwarded-For / CF-Connecting-IP headers are believed
    proxy_only: bool = False      # with trusted_proxies: refuse every other peer except localhost
    cgroups: bool = False         # fence runs in their own cgroup with a memory limit (needs systemd Delegate=yes)

    @property
    def db_path(self) -> Path:
        return self.data_dir / "nightshift.db"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"


def load_config() -> Config:
    load_dotenv(Path(os.environ.get("NIGHTSHIFT_ENV_FILE", str(BASE_DIR / ".env"))))

    data_dir = Path(os.environ.get("NIGHTSHIFT_DATA_DIR", str(BASE_DIR / "data"))).expanduser().resolve()
    host = os.environ.get("NIGHTSHIFT_HOST", "127.0.0.1").strip() or "127.0.0.1"
    auth_enabled = _bool("NIGHTSHIFT_AUTH", True)
    if not auth_enabled and host not in LOCAL_HOSTS:
        # Never serve an unauthenticated control panel on a public interface.
        auth_enabled = True

    root = _opt("NIGHTSHIFT_PROJECTS_ROOT")
    projects_root = Path(root).expanduser().resolve() if root else None

    return Config(
        data_dir=data_dir,
        host=host,
        port=int(os.environ.get("NIGHTSHIFT_PORT", "8787")),
        password=_opt("NIGHTSHIFT_PASSWORD"),
        auth_enabled=auth_enabled,
        cookie_secure=_bool("NIGHTSHIFT_COOKIE_SECURE", False),
        claude_bin=find_claude_binary(),
        projects_root=projects_root,
        # Kept under our own name on purpose: an ANTHROPIC_API_KEY in the service
        # environment would silently switch every run from the subscription to API billing.
        api_key=_opt("NIGHTSHIFT_API_KEY"),
        telegram_token=_opt("NIGHTSHIFT_TELEGRAM_TOKEN"),
        telegram_chat_id=_opt("NIGHTSHIFT_TELEGRAM_CHAT_ID"),
        webhook_url=_opt("NIGHTSHIFT_WEBHOOK_URL"),
        public_url=_opt("NIGHTSHIFT_PUBLIC_URL"),
        trusted_proxies=parse_networks(os.environ.get("NIGHTSHIFT_TRUSTED_PROXIES", "")),
        proxy_only=_bool("NIGHTSHIFT_PROXY_ONLY", False),
        cgroups=_bool("NIGHTSHIFT_CGROUPS", True),
    )


def parse_networks(raw: str) -> tuple:
    networks = []
    for part in raw.replace(";", ",").split(","):
        part = part.strip()
        if part:
            networks.append(ipaddress.ip_network(part, strict=False))
    return tuple(networks)
