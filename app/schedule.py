"""Active-hours windows such as "22:00-08:00, 13:00-14:00" (overnight ranges allowed)."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .db import SettingsError
from .i18n import tr

_RANGE = re.compile(r"^\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*$")


def parse_ranges(spec: str, key: str = "active_hours") -> list[tuple[int, int]]:
    """Return (start_minute, end_minute) pairs; end may be <= start for overnight ranges."""
    ranges: list[tuple[int, int]] = []
    for part in re.split(r"[,;]", spec or ""):
        if not part.strip():
            continue
        m = _RANGE.match(part)
        if not m:
            raise SettingsError(tr("{key}: can't read “{part}”, the format is 22:00-08:00", key=key, part=part.strip()))
        h1, m1, h2, m2 = (int(x) for x in m.groups())
        if h1 > 24 or h2 > 24 or m1 > 59 or m2 > 59:
            raise SettingsError(tr("{key}: invalid time in “{part}”", key=key, part=part.strip()))
        start, end = (h1 * 60 + m1) % 1440, (h2 * 60 + m2) % 1440
        if start == end:
            start, end = 0, 1440  # "00:00-24:00" or equal ends: whole day
        ranges.append((start, end))
    return ranges


def resolve_tz(name: str) -> tzinfo:
    if name:
        try:
            return ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            pass
    local = datetime.now().astimezone().tzinfo
    return local if local is not None else ZoneInfo("UTC")


def _inside(minute: int, ranges: list[tuple[int, int]]) -> bool:
    for start, end in ranges:
        if start < end:
            if start <= minute < end:
                return True
        elif minute >= start or minute < end:  # overnight
            return True
    return False


def active_now(spec: str, tz_name: str, now_ts: float) -> tuple[bool, float | None]:
    """(inside, next_start_ts). With an empty spec the queue may always run."""
    try:
        ranges = parse_ranges(spec)
    except SettingsError:
        ranges = []
    if not ranges:
        return True, None
    tz = resolve_tz(tz_name)
    now = datetime.fromtimestamp(now_ts, tz)
    minute = now.hour * 60 + now.minute
    if _inside(minute, ranges):
        return True, None
    best: datetime | None = None
    for day in (0, 1):
        base = (now + timedelta(days=day)).replace(hour=0, minute=0, second=0, microsecond=0)
        for start, _end in ranges:
            candidate = base + timedelta(minutes=start)
            if candidate > now and (best is None or candidate < best):
                best = candidate
    return False, best.timestamp() if best else None


def inside_now(spec: str, tz_name: str, now_ts: float) -> bool:
    """Whether now falls in one of the ranges; an empty or broken spec never matches (quiet hours off)."""
    try:
        ranges = parse_ranges(spec)
    except SettingsError:
        return False
    if not ranges:
        return False
    now = datetime.fromtimestamp(now_ts, resolve_tz(tz_name))
    return _inside(now.hour * 60 + now.minute, ranges)
