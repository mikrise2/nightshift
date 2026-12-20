#!/usr/bin/env python3
"""A stand-in for the Claude Code CLI used by the tests.

It speaks the same stream-json protocol (system/init, assistant, user, rate_limit_event, result)
and keeps fake plan utilization in a JSON state file so tests can drive the limit guard.

Prompt keywords:
  TURNS:n   number of agent turns (default 2)
  SLOW:s    sleep s seconds per turn
  WRITE:f   create/modify file f in the working directory
  FAIL      finish with is_error
  REJECT    hit the 5-hour limit (rejected rate_limit_event + error result)
  BIGWEEK   every turn adds 4% to the weekly window
  AUTHFAIL  fail like a broken login (401)
  PROPOSE   end the answer with a ```nightshift-tasks block of new tasks
  SIGOK     answer SIGINT with a "success" result (empty text), as the real CLI sometimes does

With CLAUDE_CONFIG_DIR set it also writes a transcript in the real CLI layout
($CLAUDE_CONFIG_DIR/projects/<folder>/<session>.jsonl), and it imitates `--cloud`
and `remote-control`. FAKE_AUTH_BROKEN=1 makes every request fail with a 401.
"""
import json
import os
import signal
import sys
import time
import uuid

STATE = os.environ.get("FAKE_CLAUDE_STATE", "/tmp/fake_claude_state.json")
SESSIONS = os.environ.get("FAKE_CLAUDE_SESSIONS", "/tmp/fake_claude_sessions")
ARGV_LOG = os.environ.get("FAKE_CLAUDE_ARGV_LOG")


def load_state():
    now = time.time()
    try:
        with open(STATE) as fh:
            state = json.load(fh)
    except (OSError, ValueError):
        state = {}
    state.setdefault("five_hour", 0.10)
    state.setdefault("seven_day", 0.30)
    state.setdefault("five_resets", now + 3 * 3600)
    state.setdefault("week_resets", now + 4 * 86400)
    state.setdefault("step", 0.01)
    if now >= state["five_resets"]:
        state["five_hour"], state["five_resets"] = 0.0, now + 5 * 3600
    if now >= state["week_resets"]:
        state["seven_day"], state["week_resets"] = 0.0, now + 7 * 86400
    return state


def save_state(state):
    tmp = STATE + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(state, fh)
    os.replace(tmp, STATE)


def emit(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def rate_event(state, session_id, rejected=False):
    status = "rejected" if rejected or state["five_hour"] >= 1 or state["seven_day"] >= 1 else "allowed"
    return {
        "type": "rate_limit_event",
        "rate_limit_info": {
            "status": status,
            "resetsAt": int(state["five_resets"]),
            "rateLimitType": "five_hour",
            "overageStatus": "rejected",
            "isUsingOverage": False,
            "unifiedWindows": {
                "five_hour": {"utilization": round(state["five_hour"], 4), "resetsAt": int(state["five_resets"])},
                "seven_day": {"utilization": round(state["seven_day"], 4), "resetsAt": int(state["week_resets"])},
            },
        },
        "uuid": str(uuid.uuid4()),
        "session_id": session_id,
    }


CONFIG_DIR = os.environ.get("CLAUDE_CONFIG_DIR")


def transcript_path(session_id, cwd):
    if not CONFIG_DIR:
        return None
    folder = os.path.join(CONFIG_DIR, "projects", cwd.replace("/", "-").replace(".", "-"))
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, session_id + ".jsonl")


def find_transcript(session_id):
    if not CONFIG_DIR:
        return None
    root = os.path.join(CONFIG_DIR, "projects")
    if not os.path.isdir(root):
        return None
    for folder in os.listdir(root):
        path = os.path.join(root, folder, session_id + ".jsonl")
        if os.path.exists(path):
            return path
    return None


class Transcript:
    def __init__(self, path, session_id, cwd):
        self.path, self.session_id, self.cwd = path, session_id, cwd

    def write(self, kind, message=None, **extra):
        if not self.path:
            return
        entry = {"parentUuid": None, "isSidechain": False, "userType": "external", "cwd": self.cwd,
                 "sessionId": self.session_id, "version": "2.1.341", "gitBranch": "main", "entrypoint": "sdk-cli",
                 "type": kind, "uuid": str(uuid.uuid4()),
                 "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())}
        if message is not None:
            entry["message"] = message
        entry.update(extra)
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def raw(self, obj):
        if self.path:
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(obj, ensure_ascii=False) + "\n")


def fake_cloud(args):
    if "-p" in args:  # follow-up: claude -p --cloud <id> --output-format json, message on stdin
        target = option(args, "--cloud")
        message = sys.stdin.read()
        if not message.strip():
            print(json.dumps({"ok": False, "session_id": target, "error": "empty message"}))
            return 1
        if ARGV_LOG:
            with open(ARGV_LOG, "a") as fh:
                fh.write(json.dumps({"cloud_message": message, "to": target}) + "\n")
        print(json.dumps({"ok": True, "session_id": target, "url": f"https://claude.ai/code/{target}"}))
        return 0
    task = option(args, "--cloud", "")
    if "CLOUDFAIL" in task:
        print("Error: GitHub isn't connected to your Claude account, so this repository can't be cloned in the cloud",
              file=sys.stderr)
        return 1
    session = "session_01FAKE" + uuid.uuid4().hex[:12].upper()
    print("Created cloud session.")
    print(f"Session ID: {session}")
    print(f"View: https://claude.ai/code/{session}?from=cli")
    return 0


def fake_remote_control(args):
    if os.environ.get("FAKE_RC_FAIL"):
        print("Error: Remote Control requires claude.ai subscription auth.", flush=True)
        return 1
    stop = {"flag": False}
    signal.signal(signal.SIGINT, lambda *_: stop.update(flag=True))
    signal.signal(signal.SIGTERM, lambda *_: stop.update(flag=True))
    print("\x1b[1mRemote Control\x1b[0m server is running", flush=True)
    print("Open https://claude.ai/code?environment=env_fake123 to connect", flush=True)
    while not stop["flag"]:
        time.sleep(0.1)
    print("Stopped.", flush=True)
    return 0


def option(args, name, default=None):
    if name in args:
        i = args.index(name)
        if i + 1 < len(args):
            return args[i + 1]
    return default


def main():
    args = sys.argv[1:]
    if ARGV_LOG:
        with open(ARGV_LOG, "a") as fh:
            fh.write(json.dumps({"argv": args, "cwd": os.getcwd(),
                                 "nightshift_env": sorted(k for k in os.environ if k.startswith("NIGHTSHIFT"))}) + "\n")
    if args[:1] in (["-v"], ["--version"]):
        print("2.1.341 (Claude Code)")
        return 0
    if args[:1] == ["remote-control"]:
        return fake_remote_control(args)
    if "--cloud" in args:
        return fake_cloud(args)
    if args[:2] == ["auth", "status"]:
        print(json.dumps({"loggedIn": True, "authMethod": "claude.ai", "subscriptionType": "max",
                          "email": "test@example.com", "accessToken": "should-not-leak"}))
        return 0
    if "-p" not in args:
        print("interactive mode is not supported by the fake", file=sys.stderr)
        return 2
    if option(args, "--output-format") != "stream-json" or "--verbose" not in args:
        print("Error: --output-format stream-json requires --verbose", file=sys.stderr)
        return 1

    prompt = args[args.index("-p") + 1]
    if "stdin" in prompt:
        prompt += "\n" + sys.stdin.read()
    os.makedirs(SESSIONS, exist_ok=True)
    resume = option(args, "--resume")
    session_id = resume or option(args, "--session-id") or str(uuid.uuid4())
    session_file = os.path.join(SESSIONS, session_id + ".json")
    forked_from = None
    if resume and "--fork-session" in args:
        forked_from, session_id = resume, str(uuid.uuid4())
    if resume:
        known = os.path.join(SESSIONS, resume + ".json")
        if os.path.exists(known):
            with open(known) as fh:
                session = json.load(fh)
        elif find_transcript(resume):  # a session started outside Nightshift
            session = {"cost": 0.0, "prompts": []}
        else:
            emit({"type": "result", "subtype": "error_during_execution", "is_error": True,
                  "result": f"No conversation found with session ID: {resume}", "session_id": resume,
                  "total_cost_usd": 0, "num_turns": 0, "duration_ms": 1})
            return 1
    else:
        session = {"cost": 0.0, "prompts": []}
    session["prompts"].append(prompt)
    if forked_from:
        session_file = os.path.join(SESSIONS, session_id + ".json")
    previous = find_transcript(forked_from or resume) if (forked_from or resume) else None
    tpath = previous if (previous and not forked_from) else transcript_path(session_id, os.getcwd())
    if previous and forked_from and tpath:
        with open(previous, encoding="utf-8") as src, open(tpath, "w", encoding="utf-8") as dst:
            dst.write(src.read().replace(forked_from, session_id))
    transcript = Transcript(tpath, session_id, os.getcwd())

    model = option(args, "--model") or "claude-sonnet-5-5"
    probe = "connectivity probe" in (option(args, "--system-prompt") or "")
    state = load_state()

    interrupted = {"flag": False}

    def on_sigint(_sig, _frame):
        interrupted["flag"] = True

    signal.signal(signal.SIGINT, on_sigint)

    if os.environ.get("FAKE_AUTH_BROKEN") or "AUTHFAIL" in prompt:
        emit({"type": "system", "subtype": "init", "session_id": session_id, "model": model, "cwd": os.getcwd()})
        emit({"type": "result", "subtype": "success", "is_error": True, "api_error_status": 401, "session_id": session_id,
              "result": "Failed to authenticate. API Error: 401 OAuth access token is invalid.", "num_turns": 0,
              "duration_ms": 5, "total_cost_usd": 0})
        return 1

    if not probe:
        transcript.raw({"type": "custom-title", "customTitle": option(args, "--name"), "sessionId": session_id}) \
            if option(args, "--name") else None
        transcript.write("user", {"role": "user", "content": prompt})
        transcript.raw({"type": "last-prompt", "lastPrompt": prompt, "sessionId": session_id})

    emit({"type": "system", "subtype": "init", "session_id": session_id, "model": model,
          "permissionMode": option(args, "--permission-mode", "default"), "tools": ["Bash", "Read", "Edit"],
          "cwd": os.getcwd(), "apiKeySource": "none"})

    if probe:
        emit(rate_event(state, session_id))
        emit({"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "ok"}]},
              "session_id": session_id})
        emit({"type": "result", "subtype": "success", "is_error": False, "result": "ok", "session_id": session_id,
              "total_cost_usd": 0.0004, "num_turns": 1, "duration_ms": 300})
        return 0

    turns = 2
    slow = 0.0
    for word in prompt.replace("\n", " ").split():
        if word.startswith("TURNS:"):
            turns = int(word.split(":", 1)[1])
        elif word.startswith("SLOW:"):
            slow = float(word.split(":", 1)[1])
    started = time.time()
    for turn in range(turns):
        if interrupted["flag"]:
            break
        state = load_state()
        state["five_hour"] += state["step"]
        state["seven_day"] += 0.04 if "BIGWEEK" in prompt else state["step"]
        save_state(state)
        emit(rate_event(state, session_id))
        if state["five_hour"] >= 1:
            emit({"type": "result", "subtype": "error_during_execution", "is_error": True, "session_id": session_id,
                  "result": "Claude usage limit reached. Your limit will reset at 5pm.", "api_error_status": 429,
                  "total_cost_usd": session["cost"], "num_turns": turn, "duration_ms": 10})
            save_session(session_file, session)
            return 1
        tool_id = f"toolu_{turn}"
        assistant_message = {"id": f"msg_{turn}", "role": "assistant", "model": model, "content": [
            {"type": "text", "text": f"Step {turn + 1}: working on the task."},
            {"type": "tool_use", "id": tool_id, "name": "Bash", "input": {"command": f"echo step {turn + 1}"}},
        ]}
        emit({"type": "assistant", "session_id": session_id, "parent_tool_use_id": None, "message": assistant_message})
        transcript.write("assistant", assistant_message)
        session["cost"] += 0.05
        for _ in range(int(slow * 10)):
            if interrupted["flag"]:
                break
            time.sleep(0.1)
        tool_message = {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": tool_id, "content": f"step {turn + 1}", "is_error": False}]}
        emit({"type": "user", "session_id": session_id, "message": tool_message})
        transcript.write("user", tool_message)

    for word in prompt.replace("\n", " ").split():
        if word.startswith("WRITE:"):
            name = word.split(":", 1)[1]
            os.makedirs(os.path.dirname(name) or ".", exist_ok=True)
            with open(name, "a", encoding="utf-8") as fh:
                fh.write(f"# {name}\nCreated by a task ({len(session['prompts'])}).\n")

    save_session(session_file, session)
    if interrupted["flag"] and "SIGOK" in prompt:  # like the real CLI sometimes: a "success" for the cut turn
        emit({"type": "result", "subtype": "success", "is_error": False, "session_id": session_id, "result": "",
              "total_cost_usd": round(session["cost"], 4), "num_turns": turns, "duration_ms": 10})
        return 0
    if interrupted["flag"]:
        emit({"type": "result", "subtype": "error_during_execution", "is_error": True, "session_id": session_id,
              "result": "", "terminal_reason": "aborted_tools", "total_cost_usd": round(session["cost"], 4),
              "num_turns": turns, "duration_ms": int((time.time() - started) * 1000)})
        return 130
    if "REJECT" in prompt:
        state = load_state()
        state["five_hour"] = 1.0
        save_state(state)
        emit(rate_event(state, session_id, rejected=True))
        emit({"type": "result", "subtype": "error_during_execution", "is_error": True, "session_id": session_id,
              "result": "Claude usage limit reached. Your limit will reset at 5pm.", "api_error_status": 429,
              "total_cost_usd": round(session["cost"], 4), "num_turns": turns, "duration_ms": 10})
        return 1
    if "FAIL" in prompt:
        emit({"type": "result", "subtype": "error_during_execution", "is_error": True, "session_id": session_id,
              "result": "Something broke: tests are red", "total_cost_usd": round(session["cost"], 4),
              "num_turns": turns, "duration_ms": 10})
        return 1
    report = "## Report\n- Done: everything in the task\n- Files: see the list"
    if "You are setting up Nightshift" in prompt:  # "settings from a description": answer with a JSON block
        report = ("Looked at the services and the README.\n```json\n" + json.dumps({
            "services": ["demo-app"], "links": "Site | https://demo.example.com",
            "server_notes": "Production: /opt/demo, service demo-app.", "permission_mode": "bypassPermissions",
        }) + "\n```\nAdded a service and a link." if "NOJSON" not in prompt else "Didn't understand what to change.")
    if "Check which tasks of the project" in prompt:  # "check what is done": tasks titled DONE are done
        verdicts = []
        for line in prompt.splitlines():
            if line.startswith("- #"):
                task_id = int(line[3:].split()[0])
                verdict = "done" if "DONE" in line else "partial" if "PART" in line else "not_done"
                verdicts.append({"id": task_id, "verdict": verdict, "evidence": f"looked at task {task_id}"})
        verdicts.append({"id": 99999, "verdict": "done", "evidence": "someone else's"})
        report = "Checked.\n```nightshift-done\n" + json.dumps(verdicts) + "\n```"
        if "NODONEBLOCK" in prompt:
            report = "Found nothing to say."
    if "ASKME" in prompt:  # can't go on without the owner
        report += "\n\n```nightshift-question\n" + json.dumps(
            {"question": "Which database to use?", "options": ["SQLite", "Postgres"]}) + "\n```"
    if "PROPOSE" in prompt:  # new tasks found on the way, in the block Nightshift asks for
        report += "\n\n```nightshift-tasks\n" + json.dumps([
            {"title": "Existing task", "prompt": "duplicate"},
            {"title": "Fix the Android export", "prompt": "The APK is built unsigned: set up a keystore.",
             "kind": "claude", "priority": 1},
            {"title": "Check on a phone", "kind": "manual"},
        ]) + "\n```"
    final_message = {"role": "assistant", "model": model, "content": [{"type": "text", "text": report}]}
    emit({"type": "assistant", "session_id": session_id, "message": final_message})
    transcript.write("assistant", final_message)
    transcript.raw({"type": "cost-state", "sessionId": session_id, "totalCostUSD": round(session["cost"], 4)})
    emit({"type": "result", "subtype": "success", "is_error": False, "session_id": session_id,
          "result": report,
          "total_cost_usd": round(session["cost"], 4), "num_turns": turns,
          "duration_ms": int((time.time() - started) * 1000) + 5})
    return 0


def save_session(path, session):
    with open(path, "w") as fh:
        json.dump(session, fh)


if __name__ == "__main__":
    sys.exit(main())
