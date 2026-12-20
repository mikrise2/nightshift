"""Nightshift deploying itself: what deploy/self-update.sh leaves for the service, and the systemd rollback.

self-update.sh keeps the running version in .previous/ and writes .deploy-pending before the restart. A new
version that keeps running for CONFIRM_AFTER seconds removes the marker. One that crashes before that makes
systemd give up (StartLimitBurst) and start nightshift-rollback.service, which puts .previous/ back and leaves
data/rollback.json for the next start to report (deploy/server/).
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Any

from .config import BASE_DIR
from .i18n import tr

CONFIRM_AFTER = 120.0


def app_dir() -> Path:
    return Path(os.environ.get("NIGHTSHIFT_APP_DIR") or BASE_DIR)


def deployed_rev() -> str | None:
    try:
        return (app_dir() / ".deployed-rev").read_text().strip() or None
    except OSError:
        return None


def take_rollback_note(data_dir: Path) -> dict[str, Any] | None:
    """The note nightshift-rollback.sh left: read it once (it is kept, renamed, for the record)."""
    path = data_dir / "rollback.json"
    try:
        note = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    try:
        path.rename(data_dir / f"rollback-{time.strftime('%Y%m%d-%H%M%S')}.json")
    except OSError:
        path.unlink(missing_ok=True)
    return note if isinstance(note, dict) else None


async def confirm_later(activity: Any, delay: float | None = None) -> None:
    """After a self-deploy: once this version has run for a while, it is the good one — no rollback needed."""
    marker = app_dir() / ".deploy-pending"
    if not marker.exists():
        return
    wait = CONFIRM_AFTER if delay is None else delay
    await asyncio.sleep(wait)
    try:
        marker.unlink()
    except FileNotFoundError:
        return
    rev = deployed_rev()
    activity.add(tr("Nightshift deploy{rev} passed the check: the service has worked {sec} s without failures",
                    rev=f" {rev}" if rev else "", sec=int(wait)), "success")
