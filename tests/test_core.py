from datetime import datetime
import os

import pytest

from app import claude_cli
from app.db import Database, Settings, SettingsError
from app.schedule import active_now, parse_ranges
from app.usage import UsageTracker, check_running, check_start, paced_cap

NOW = 1_800_000_000.0


def info(five, week, status="allowed", five_reset=NOW + 3600, week_reset=NOW + 3 * 86400, **extra):
    data = {
        "status": status, "resetsAt": five_reset, "rateLimitType": "five_hour", "isUsingOverage": False,
        "unifiedWindows": {
            "five_hour": {"utilization": five, "resetsAt": five_reset},
            "seven_day": {"utilization": week, "resetsAt": week_reset},
        },
    }
    data.update(extra)
    return data


@pytest.fixture
def tracker(tmp_path):
    return UsageTracker(Database(tmp_path / "t.db"))


@pytest.fixture
def s(tmp_path):
    return Settings(Database(tmp_path / "s.db")).all()


def test_apply_reads_unified_windows(tracker):
    assert tracker.apply(info(0.42, 0.61), "run", NOW)
    assert tracker.get("five_hour").pct == 42.0
    assert tracker.get("seven_day").pct == 61.0
    assert tracker.get("seven_day").resets_at == NOW + 3 * 86400


def test_milliseconds_and_warning_window(tracker):
    tracker.apply({"status": "allowed_warning", "rateLimitType": "seven_day_opus", "utilization": 0.83,
                   "resetsAt": (NOW + 100) * 1000}, "run", NOW)
    window = tracker.get("seven_day_opus")
    assert window.pct == 83.0 and window.resets_at == NOW + 100


def test_rejected_marks_window_full_and_clears_after_room(tracker):
    tracker.apply(info(0.99, 0.5, status="rejected"), "run", NOW)
    assert tracker.get("five_hour").pct == 100.0 and tracker.get("five_hour").status == "rejected"
    tracker.apply(info(0.2, 0.5), "run", NOW + 10)
    assert tracker.get("five_hour").status != "rejected"


def test_start_needs_probe_when_stale(tracker, s):
    d = check_start(s, tracker, "", NOW, allow_stale=False)
    assert not d.ok and d.need_probe
    tracker.apply(info(0.1, 0.3), "probe", NOW)
    assert check_start(s, tracker, "", NOW + 60, allow_stale=False).ok
    later = NOW + s["probe_max_age_min"] * 60 + 1
    assert check_start(s, tracker, "", later, allow_stale=False).need_probe


def test_weekly_cap_with_reserve(tracker, s):
    tracker.apply(info(0.1, 0.875), "run", NOW)  # 87.5 + 2 reserve < 90
    assert check_start(s, tracker, "", NOW, allow_stale=True).ok
    tracker.apply(info(0.1, 0.885), "run", NOW)  # 88.5 + 2 >= 90
    d = check_start(s, tracker, "", NOW, allow_stale=True)
    assert not d.ok and "Week" in d.reason and d.until == NOW + 3 * 86400


def test_model_specific_week(tracker, s):
    tracker.apply(info(0.1, 0.5), "run", NOW)
    tracker.apply({"status": "allowed_warning", "rateLimitType": "seven_day_opus", "utilization": 0.95,
                   "resetsAt": NOW + 5000}, "run", NOW)
    assert not check_start(s, tracker, "opus", NOW, allow_stale=True).ok
    assert check_start(s, tracker, "sonnet", NOW, allow_stale=True).ok


def test_session_cap_and_reset(tracker, s):
    tracker.apply(info(0.96, 0.2), "run", NOW)
    d = check_start(s, tracker, "", NOW, allow_stale=True)
    assert not d.ok and d.until == NOW + 3600
    # after the 5-hour reset the window counts as empty
    assert check_start(s, tracker, "", NOW + 3601, allow_stale=True).ok


def test_unknown_usage_policy(tracker, s):
    assert not check_start(s, tracker, "", NOW, allow_stale=True).ok
    s["unknown_usage"] = "run"
    assert check_start(s, tracker, "", NOW, allow_stale=True).ok


def test_even_pacing(tracker, s):
    s["pacing"] = "even"
    week_reset = NOW + 6 * 86400  # we are on day 1 of the window
    tracker.apply(info(0.1, 0.20, week_reset=week_reset), "run", NOW)
    allowed, _ = paced_cap(90, week_reset, NOW)
    assert 25 < allowed < 26.5  # 90 * 2/7
    assert check_start(s, tracker, "", NOW, allow_stale=True).ok
    tracker.apply(info(0.1, 0.25, week_reset=week_reset), "run", NOW)
    d = check_start(s, tracker, "", NOW, allow_stale=True)
    assert not d.ok and d.until and NOW < d.until < week_reset


def test_running_guard(tracker, s):
    tracker.apply(info(0.3, 0.905), "run", NOW)
    assert not check_running(s, tracker, info(0.3, 0.905), "", NOW).ok
    s["stop_at_cap"] = False
    assert check_running(s, tracker, info(0.3, 0.905), "", NOW).ok
    overage = info(0.3, 0.5, isUsingOverage=True)
    assert not check_running(s, tracker, overage, "", NOW).ok


def test_settings_validation(tmp_path):
    settings = Settings(Database(tmp_path / "v.db"))
    assert settings.update({"weekly_cap": "85"})["weekly_cap"] == 85.0
    with pytest.raises(SettingsError):
        settings.update({"weekly_cap": 150})
    with pytest.raises(SettingsError):
        settings.update({"active_hours": "evening"})
    with pytest.raises(SettingsError):
        settings.update({"timezone": "Mars/Base"})
    assert settings.update({"timezone": "Europe/Berlin", "active_hours": "22:00-08:00"})["timezone"] == "Europe/Berlin"


def test_active_hours_overnight():
    assert parse_ranges("22:00-08:00, 13:00-14:00") == [(1320, 480), (780, 840)]
    tz = "Europe/Berlin"
    from zoneinfo import ZoneInfo

    at = lambda h, m: datetime(2026, 12, 15, h, m, tzinfo=ZoneInfo(tz)).timestamp()  # noqa: E731
    assert active_now("22:00-08:00", tz, at(23, 30))[0]
    assert active_now("22:00-08:00", tz, at(7, 59))[0]
    inside, next_start = active_now("22:00-08:00", tz, at(12, 0))
    assert not inside and next_start == at(22, 0)
    assert active_now("", tz, at(12, 0)) == (True, None)


def test_build_command_layout():
    spec = claude_cli.RunSpec(prompt="-dash prompt", session_id="abc", model="opus", permission_mode="auto",
                              allowed_tools=["Bash(git commit *)", "Read"], append_prompt="rules")
    args, stdin = claude_cli.build_command("claude", spec, (2, 1, 341))
    assert stdin is None
    assert args[:3] == ["claude", "-p", "\n-dash prompt"]  # prompt first, protected from flag parsing
    assert args[args.index("--session-id") + 1] == "abc"
    assert args[args.index("--permission-prompts") + 1] == "none"
    assert args[-3:] == ["--allowedTools", "Bash(git commit *)", "Read"]
    old_args, _ = claude_cli.build_command("claude", spec, (2, 1, 100))
    assert "--permission-prompts" not in old_args
    long_spec = claude_cli.RunSpec(prompt="x" * (claude_cli.ARG_PROMPT_LIMIT + 1), resume="r1")
    args, stdin = claude_cli.build_command("claude", long_spec, None)
    assert stdin and args[2] == claude_cli.STDIN_PROMPT_STUB and "--resume" in args


def test_child_env_strips_api_keys():
    env = claude_cli.child_env({"ANTHROPIC_API_KEY": "x", "PATH": "/bin"}, "subscription", "k")
    assert "ANTHROPIC_API_KEY" not in env and env["PATH"] == "/bin"
    assert claude_cli.child_env({}, "api", "k")["ANTHROPIC_API_KEY"] == "k"


def test_child_env_strips_service_secrets():
    secrets = {"NIGHTSHIFT_PASSWORD": "pw", "NIGHTSHIFT_API_KEY": "key", "NIGHTSHIFT_TELEGRAM_TOKEN": "tg",
               "NIGHTSHIFT_WEBHOOK_URL": "https://hook"}
    base = {**secrets, "PATH": "/bin", "NIGHTSHIFT_PORT": "8787", "CLAUDE_CODE_OAUTH_TOKEN": "oauth"}
    subscription = claude_cli.child_env(base, "subscription", "key")
    api = claude_cli.child_env(base, "api", "key")
    login = claude_cli.login_env(base)
    for env in (subscription, api, login):
        assert not secrets.keys() & env.keys()
        assert env["PATH"] == "/bin" and env["NIGHTSHIFT_PORT"] == "8787"
    assert "ANTHROPIC_API_KEY" not in subscription and "ANTHROPIC_API_KEY" not in login
    assert api["ANTHROPIC_API_KEY"] == "key"
    assert subscription["CLAUDE_CODE_OAUTH_TOKEN"] == "oauth" and "CLAUDE_CODE_OAUTH_TOKEN" not in login
    assert base["NIGHTSHIFT_PASSWORD"] == "pw"  # the service's own environment is left alone


def test_summaries():
    entries = claude_cli.summarize({"type": "assistant", "message": {"content": [
        {"type": "text", "text": "hello"}, {"type": "tool_use", "name": "Edit", "input": {"file_path": "a.py"}}]}})
    assert [e["k"] for e in entries] == ["text", "tool"] and entries[1]["text"] == "a.py"
    assert "week 61%" in claude_cli.summarize({"type": "rate_limit_event", "rate_limit_info": info(0.2, 0.61)})[0]["text"]
    assert claude_cli.looks_like_limit("Claude usage limit reached")
    assert not claude_cli.looks_like_limit("Reached maximum number of turns")


SERVICE_SECRETS = {"NIGHTSHIFT_PASSWORD": "pw-secret", "NIGHTSHIFT_API_KEY": "key-secret",
                   "NIGHTSHIFT_TELEGRAM_TOKEN": "tg-secret", "NIGHTSHIFT_WEBHOOK_URL": "https://hook-secret"}
DUMP_SECRETS = "".join(f"echo {name}=${{{name}:-none}}\n" for name in SERVICE_SECRETS)


def test_safe_env_drops_only_service_secrets(monkeypatch):
    for name, value in SERVICE_SECRETS.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("NIGHTSHIFT_PORT", "8787")
    env = claude_cli.safe_env()
    assert not SERVICE_SECRETS.keys() & env.keys()
    assert env["NIGHTSHIFT_PORT"] == "8787" and "PATH" in env
    assert claude_cli.safe_env({"NIGHTSHIFT_PASSWORD": "x", "A": "1"}) == {"A": "1"}


@pytest.mark.skipif(os.name == "nt", reason="shell hook")
def test_git_hook_does_not_see_service_secrets(tmp_path, monkeypatch):
    from app import gitops
    for name, value in SERVICE_SECRETS.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("GIT_AUTHOR_NAME", "T")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "t@example.com")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "T")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "t@example.com")
    assert gitops.init_repo(tmp_path) is None
    out = tmp_path.parent / f"{tmp_path.name}-hook.txt"
    hook = tmp_path / ".git" / "hooks" / "pre-commit"
    hook.write_text(f"#!/bin/sh\n{{\n{DUMP_SECRETS}}} > '{out}'\n", encoding="utf-8")
    hook.chmod(0o755)
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")
    gitops.git(tmp_path, "add", "-A")
    res = gitops.git(tmp_path, "commit", "-q", "-m", "test")
    assert res.returncode == 0, res.stderr
    dumped = out.read_text(encoding="utf-8")
    assert "secret" not in dumped and dumped.count("=none") == len(SERVICE_SECRETS)


@pytest.mark.skipif(os.name == "nt", reason="POSIX shell")
def test_check_command_does_not_see_service_secrets(tmp_path, monkeypatch):
    from app import health
    for name, value in SERVICE_SECRETS.items():
        monkeypatch.setenv(name, value)
    script = tmp_path / "check.sh"
    script.write_text(DUMP_SECRETS, encoding="utf-8")
    result = health.check_command("sh check.sh", str(tmp_path))
    assert result["ok"], result
    assert "secret" not in result["detail"] and result["detail"].count("=none") == len(SERVICE_SECRETS)


def test_notifications_default_to_errors_and_questions(tmp_path):
    settings = Settings(Database(tmp_path / "n.db"))
    assert settings.get("notify_events") == ["failed"] and settings.get("notify_questions") is True


def test_saved_notify_events_lose_everything_but_errors_once(tmp_path):
    path = tmp_path / "old.db"
    db = Database(path)
    db.run("DELETE FROM settings WHERE key = '_notify_errors_only'")      # as saved by 1.9.x
    Settings(db).update({"notify_events": ["done", "failed", "paused", "waiting"]})
    db.close()
    settings = Settings(Database(path))
    assert settings.get("notify_events") == ["failed"]
    settings.update({"notify_events": ["done", "failed"]})                 # the owner's later choice stays
    assert Settings(Database(path)).get("notify_events") == ["done", "failed"]


def test_prompts_ask_for_questions_and_manual_instructions():
    from app.db import DEFAULT_UNATTENDED_PROMPT
    from app.proposals import DEFAULT_PROPOSE_PROMPT
    from app.questions import DEFAULT_QUESTION_PROMPT

    assert "Don't ask clarifying questions" not in DEFAULT_UNATTENDED_PROMPT
    for prompt in (DEFAULT_UNATTENDED_PROMPT, DEFAULT_QUESTION_PROMPT, DEFAULT_PROPOSE_PROMPT):
        assert "commands" in prompt
    assert "you may and should ask" in DEFAULT_QUESTION_PROMPT
