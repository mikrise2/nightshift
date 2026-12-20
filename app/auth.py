"""Password login, signed session cookies and short-lived file tokens."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path

from .config import Config
from .db import Settings

COOKIE_NAME = "ns_session"
SESSION_TTL = 30 * 24 * 3600
FILE_TOKEN_TTL = 3 * 3600
CSRF_HEADER = "x-nightshift"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 240_000)
    return f"pbkdf2${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _algo, salt, digest = stored.split("$")
    except ValueError:
        return False
    candidate = hashlib.pbkdf2_hmac("sha256", password.encode(), _unb64(salt), 240_000)
    return hmac.compare_digest(candidate, _unb64(digest))


class Auth:
    def __init__(self, cfg: Config, settings: Settings):
        self.cfg = cfg
        self.enabled = cfg.auth_enabled
        secret = settings.internal("session_secret")
        if not secret:
            secret = secrets.token_hex(32)
            settings.set_internal("session_secret", secret)
        self._secret = bytes.fromhex(secret)
        self._failures: dict[str, tuple[int, float]] = {}
        self._global: list[float] = []
        self.generated_password: str | None = None

        if cfg.password:
            self._password_hash = hash_password(cfg.password)
        else:
            stored = settings.internal("password_hash")
            if not stored:
                self.generated_password = secrets.token_urlsafe(12)
                stored = hash_password(self.generated_password)
                settings.set_internal("password_hash", stored)
                self._write_password_file(cfg.data_dir, self.generated_password)
            self._password_hash = stored

    @staticmethod
    def _write_password_file(data_dir: Path, password: str) -> None:
        path = data_dir / "initial-password.txt"
        path.write_text(
            "Password for signing in to Nightshift (set your own with NIGHTSHIFT_PASSWORD and delete this file):\n"
            f"{password}\n",
            encoding="utf-8",
        )
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass

    # ----------------------------------------------------------------- tokens
    def _sign(self, payload: dict) -> str:
        body = _b64(json.dumps(payload, separators=(",", ":")).encode())
        mac = _b64(hmac.new(self._secret, body.encode(), hashlib.sha256).digest())
        return f"{body}.{mac}"

    def _unsign(self, token: str) -> dict | None:
        try:
            body, mac = token.split(".", 1)
            expected = _b64(hmac.new(self._secret, body.encode(), hashlib.sha256).digest())
            if not hmac.compare_digest(mac, expected):
                return None
            payload = json.loads(_unb64(body))
        except (ValueError, TypeError):
            return None
        if not isinstance(payload, dict) or payload.get("exp", 0) < time.time():
            return None
        return payload

    def make_session(self) -> str:
        return self._sign({"t": "s", "exp": int(time.time()) + SESSION_TTL, "n": secrets.token_hex(4)})

    def check_session(self, token: str | None) -> bool:
        if not self.enabled:
            return True
        payload = self._unsign(token or "")
        return bool(payload and payload.get("t") == "s")

    def file_token(self, project_id: int) -> str:
        return self._sign({"t": "f", "p": project_id, "exp": int(time.time()) + FILE_TOKEN_TTL})

    def check_file_token(self, token: str, project_id: int) -> bool:
        payload = self._unsign(token)
        return bool(payload and payload.get("t") == "f" and payload.get("p") == project_id)

    def claude_token(self, item_id: int) -> str:
        return self._sign({"t": "c", "i": item_id, "exp": int(time.time()) + FILE_TOKEN_TTL})

    def check_claude_token(self, token: str, item_id: int) -> bool:
        payload = self._unsign(token)
        return bool(payload and payload.get("t") == "c" and payload.get("i") == item_id)

    # ----------------------------------------------------------------- login
    PER_CLIENT_LOCK = 10        # failures from one client before a 15-minute lockout
    GLOBAL_LOCK = 40            # failures from everyone in 15 minutes before logins pause
    WINDOW = 900.0

    def _prune(self, now: float) -> None:
        self._global = [t for t in self._global if now - t < self.WINDOW]
        for key, (_count, last) in list(self._failures.items()):
            if now - last >= self.WINDOW:
                del self._failures[key]

    def login_gate(self, client: str) -> tuple[float, int | None]:
        """(delay_seconds, retry_after_seconds when logins are blocked)."""
        now = time.time()
        self._prune(now)
        count, last = self._failures.get(client, (0, 0.0))
        if count >= self.PER_CLIENT_LOCK:
            return 0.0, int(self.WINDOW - (now - last)) + 1
        if len(self._global) >= self.GLOBAL_LOCK:
            return 0.0, int(self.WINDOW - (now - self._global[0])) + 1
        return (min(2.0 ** (count - 1), 20.0) if count else 0.0), None

    def try_login(self, client: str, password: str) -> bool:
        ok = verify_password(password, self._password_hash)
        if ok:
            self._failures.pop(client, None)
        else:
            now = time.time()
            count, _ = self._failures.get(client, (0, 0.0))
            self._failures[client] = (count + 1, now)
            self._global.append(now)
        return ok
