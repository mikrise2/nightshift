"""Plan utilization tracking and the guard that decides whether a task may start or must pause."""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from .db import Database
from .i18n import tr

WEEK = 7 * 24 * 3600


def norm_ts(value: Any) -> float | None:
    if not isinstance(value, (int, float)) or value <= 0:
        return None
    return float(value) / 1000.0 if value > 1e12 else float(value)


def to_pct(value: Any) -> float | None:
    """The CLI reports utilization as a fraction (0.42 = 42%)."""
    if not isinstance(value, (int, float)):
        return None
    return round(float(value) * 100.0, 2)


@dataclass
class Window:
    name: str
    pct: float | None
    resets_at: float | None
    status: str | None
    updated_at: float
    source: str | None

    def reset_passed(self, now: float) -> bool:
        return self.resets_at is not None and now >= self.resets_at

    def effective(self, now: float) -> float | None:
        if self.reset_passed(now):
            return 0.0
        return self.pct

    def as_dict(self, now: float) -> dict:
        return {
            "name": self.name,
            "pct": self.pct,
            "effective": self.effective(now),
            "resets_at": self.resets_at,
            "status": self.status,
            "updated_at": self.updated_at,
            "age_s": round(now - self.updated_at),
            "reset_passed": self.reset_passed(now),
            "source": self.source,
        }


class UsageTracker:
    def __init__(self, db: Database):
        self.db = db
        self.windows: dict[str, Window] = {}
        self.overage_active = False
        self.last_status: str | None = None
        self.last_update: float | None = None
        self._last_sample = 0.0
        for row in db.all("SELECT * FROM usage_windows"):
            self.windows[row["name"]] = Window(
                row["name"], row["utilization"], row["resets_at"], row["status"], row["updated_at"], row["source"]
            )
            self.last_update = max(self.last_update or 0, row["updated_at"])

    def _set(self, name: str, pct: float | None, resets_at: float | None, status: str | None, now: float, source: str) -> None:
        old = self.windows.get(name)
        if pct is None and old is not None and not old.reset_passed(now):
            pct = old.pct
        if resets_at is None and old is not None:
            resets_at = old.resets_at
        if status is None and old is not None and old.status == "rejected" and not old.reset_passed(now):
            # Keep "rejected" only while nothing says the window has room again.
            if pct is None or pct >= 100:
                status = old.status
        window = Window(name, pct, resets_at, status, now, source)
        self.windows[name] = window
        self.db.run(
            "INSERT INTO usage_windows(name, utilization, resets_at, status, updated_at, source) VALUES(?,?,?,?,?,?) "
            "ON CONFLICT(name) DO UPDATE SET utilization=excluded.utilization, resets_at=excluded.resets_at, "
            "status=excluded.status, updated_at=excluded.updated_at, source=excluded.source",
            (name, window.pct, window.resets_at, window.status, now, source),
        )

    def apply(self, info: dict, source: str, now: float | None = None) -> bool:
        """Merge one rate_limit_info object from the CLI. Returns True if anything was recorded."""
        if not isinstance(info, dict):
            return False
        now = now or time.time()
        changed = False
        status = info.get("status")
        rtype = info.get("rateLimitType")
        unified = info.get("unifiedWindows")
        seen: set[str] = set()
        if isinstance(unified, dict):
            for name, w in unified.items():
                if not isinstance(w, dict):
                    continue
                pct = to_pct(w.get("utilization"))
                if pct is None:
                    continue
                self._set(name, pct, norm_ts(w.get("resetsAt")), status if name == rtype else None, now, source)
                seen.add(name)
                changed = True
        if rtype and rtype != "overage":
            pct = to_pct(info.get("utilization"))
            rejected = status == "rejected" and not info.get("isUsingOverage")
            if rejected:
                pct = max(pct or 0.0, 100.0)
            if rtype not in seen and (pct is not None or rejected):
                self._set(rtype, pct, norm_ts(info.get("resetsAt")), status, now, source)
                changed = True
            elif rtype in seen and rejected:
                self._set(rtype, max(self.windows[rtype].pct or 0.0, 100.0), None, status, now, source)
        self.overage_active = bool(info.get("isUsingOverage"))
        self.last_status = status
        if changed:
            self.last_update = now
            self._sample(now)
        return changed

    def _sample(self, now: float) -> None:
        if now - self._last_sample < 300:
            return
        self._last_sample = now
        five, week = self.windows.get("five_hour"), self.windows.get("seven_day")
        self.db.run(
            "INSERT INTO usage_samples(ts, five_hour, seven_day) VALUES(?,?,?)",
            (now, five.pct if five else None, week.pct if week else None),
        )
        self.db.run("DELETE FROM usage_samples WHERE ts < ?", (now - 14 * 24 * 3600,))

    def get(self, name: str) -> Window | None:
        return self.windows.get(name)

    def snapshot(self, now: float | None = None) -> dict[str, dict]:
        now = now or time.time()
        return {name: w.as_dict(now) for name, w in self.windows.items()}

    def compact(self, now: float | None = None) -> dict[str, float | None]:
        now = now or time.time()
        return {name: w.effective(now) for name, w in self.windows.items()}

    def samples(self, since: float) -> list[dict]:
        return self.db.all("SELECT ts, five_hour, seven_day FROM usage_samples WHERE ts >= ? ORDER BY ts", (since,))


# ------------------------------------------------------------------------- guard

@dataclass
class Decision:
    ok: bool
    reason: str = ""
    until: float | None = None
    need_probe: bool = False


def model_family(model: str | None) -> str | None:
    lowered = (model or "").lower()
    for family in ("opus", "sonnet", "haiku", "fable"):
        if family in lowered:
            return family
    return None


def weekly_level(tracker: UsageTracker, model: str | None, now: float) -> tuple[float | None, Window | None]:
    """Highest relevant 7-day utilization: the overall window plus the model-specific one if known."""
    best_pct: float | None = None
    best_window: Window | None = None
    names = ["seven_day"]
    family = model_family(model)
    if family:
        names.append(f"seven_day_{family}")
    for name in names:
        window = tracker.get(name)
        if window is None:
            continue
        pct = window.effective(now)
        if pct is not None and (best_pct is None or pct > best_pct):
            best_pct, best_window = pct, window
    return best_pct, best_window


def paced_cap(cap: float, resets_at: float | None, now: float) -> tuple[float, float | None]:
    """Even pacing: by day d of the weekly window the queue may use cap*(d+1)/7."""
    if not resets_at:
        return cap, None
    start = resets_at - WEEK
    elapsed_days = max(0.0, (now - start) / 86400.0)
    return min(cap, cap * (elapsed_days + 1.0) / 7.0), start


def check_forced(s: dict, tracker: UsageTracker, now: float, allow_stale: bool) -> Decision:
    """Start check for work the owner forced: the thresholds from the settings don't apply, only a window
    Anthropic itself has closed does."""
    for window in tracker.windows.values():
        if window.status == "rejected" and window.resets_at and window.resets_at > now and window.name != "overage":
            stale = now - window.updated_at > float(s["probe_max_age_min"]) * 60.0
            return Decision(False, tr("The “{name}” limit is used up at Anthropic: can't start before the reset", name=window.name),
                            window.resets_at, need_probe=stale and not allow_stale)
    return Decision(True)


def check_start(s: dict, tracker: UsageTracker, model: str | None, now: float, allow_stale: bool) -> Decision:
    five = tracker.get("five_hour")
    week = tracker.get("seven_day")
    max_age = float(s["probe_max_age_min"]) * 60.0

    def fresh(w: Window | None) -> bool:
        return w is not None and w.pct is not None and not w.reset_passed(now) and now - w.updated_at <= max_age

    if not allow_stale and not (fresh(five) and fresh(week)):
        return Decision(False, tr("Updating the limits data"), need_probe=True)

    five_pct = five.effective(now) if five else None
    week_pct, week_window = weekly_level(tracker, model, now)
    if five_pct is None or week_pct is None:
        if s["unknown_usage"] == "wait":
            return Decision(False, tr("No data on the subscription limits: the CLI didn't report them, waiting (see the settings)"))
        five_pct = five_pct or 0.0
        week_pct = week_pct or 0.0

    # A window the API explicitly rejected stays closed until its reset time.
    for window in tracker.windows.values():
        if window.status == "rejected" and window.resets_at and window.resets_at > now and window.name != "overage":
            return Decision(False, tr("The “{name}” limit is used up", name=window.name), window.resets_at)

    cap = float(s["weekly_cap"])
    reserve = float(s["start_reserve"])
    week_resets = week_window.resets_at if week_window else (week.resets_at if week else None)
    if week_pct + reserve >= cap:
        return Decision(
            False,
            tr("Week: {week}% — the queue threshold is {cap}% (with a {reserve}% reserve)", week=f"{week_pct:.0f}", cap=f"{cap:.0f}", reserve=f"{reserve:g}"),
            week_resets,
        )
    if s["pacing"] == "even":
        allowed, start = paced_cap(cap, week_resets, now)
        if week_pct + reserve >= allowed:
            until = None
            if start is not None:
                days_needed = 7.0 * (week_pct + reserve) / cap - 1.0
                until = start + days_needed * 86400.0
            return Decision(False, tr("Even pacing: up to {allowed}% of the week may be used by now, {week}% is used", allowed=f"{allowed:.0f}", week=f"{week_pct:.0f}"), until)

    session_cap = float(s["session_cap"])
    if five_pct >= session_cap:
        return Decision(
            False, tr("5-hour window: {five}% (threshold {cap}%)", five=f"{five_pct:.0f}", cap=f"{session_cap:.0f}"), five.resets_at if five else None
        )
    return Decision(True)


def check_running(s: dict, tracker: UsageTracker, info: dict, model: str | None, now: float,
                  forced: bool = False) -> Decision:
    """Called on every rate_limit_event of a running task. A forced run ignores the weekly threshold."""
    if s["block_overage"] and info.get("isUsingOverage"):
        until = norm_ts(info.get("resetsAt"))
        return Decision(False, tr("Paid extra usage switched on: stopping the task"), until)
    if info.get("status") == "rejected" and not info.get("isUsingOverage"):
        return Decision(False, tr("The “{name}” limit is used up", name=info.get('rateLimitType') or '?'), norm_ts(info.get("resetsAt")))
    if s["stop_at_cap"] and not forced:
        week_pct, week_window = weekly_level(tracker, model, now)
        cap = float(s["weekly_cap"])
        if week_pct is not None and week_pct >= cap:
            return Decision(
                False,
                tr("The week reached {week}% (threshold {cap}%): paused until the reset", week=f"{week_pct:.0f}", cap=f"{cap:.0f}"),
                week_window.resets_at if week_window else None,
            )
    return Decision(True)
