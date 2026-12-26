"""Per-project configuration."""
from __future__ import annotations

import json
import re
from typing import Any

from .db import SettingsError
from .i18n import tr

PROJECT_DEFAULTS: dict[str, Any] = {
    "model": "",               # '' = global default
    "effort": "",
    "permission_mode": "",     # '' = global default
    "allowed_tools": "",       # permission rules, one per line
    "disallowed_tools": "",
    "append_prompt": "",       # extra instructions for every task of this project
    "add_dirs": "",            # extra directories Claude may use, one per line
    "max_turns": 0,
    "max_budget_usd": 0.0,
    "auto_commit": True,       # commit each successful task (only when the tree was clean before)
    "artifacts_dir": "",       # folder the Artifacts tab opens first
    "health_url": "",          # one URL per line
    "health_cmd": "",          # shell command, exit code 0 = healthy
    "services": "",            # systemd units, one per line: Nightshift checks that each one is active
    "links": "",               # “Name | https://…” per line: the site, admin page, store page, repository…
    "server_notes": "",        # markdown: how and where the project runs on the server
    "push_tags": False,
    # “Deploy” button: a shell command run in the project folder (e.g. `bash deploy/self-update.sh`).
    "deploy_cmd": "",
    "deploy_require_clean": True,  # refuse while the working copy has uncommitted changes
    "deploy_timeout_min": 30,
    # Remote Control: `claude remote-control` in this folder, so the project shows up as a computer
    # in the Claude app (claude.ai/code, phone) and new sessions can be started there.
    "remote_control": False,
    "rc_spawn": "same-dir",    # same-dir | worktree | session
    "rc_capacity": 4,
    "rc_permission_mode": "",  # '' = global default
    # Claude cloud: a scheduled task (routine) with an API trigger starts new cloud sessions for this
    # project. Its Fire URL lives here; the token is kept separately and never sent to the browser.
    "cloud_fire_url": "",
    # Devices (computers with the Nightshift agent). device_id: where new tasks of the project run (0 = the server).
    "device_id": 0,
    "device_folder": "",       # folder inside the device's projects folder ('' = from the project name)
    "device_git_url": "",      # cloned on a device that has no copy yet ('' = origin of the server folder)
    "device_push": True,       # push the auto-commit from the device, so other devices and the server get it
    "env_file": ".env",        # where the project's environment kept on the server is written on devices
}

UNIT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9@._:\\-]{0,199}$")  # no leading “-”: never an option
LINK_RE = re.compile(r"^(?:(?P<title>[^|]{1,120}?)\s*\|\s*)?(?P<url>https?://\S{3,1000})$")

# What “settings by description” (Claude) may propose. Everything that decides how Claude itself runs
# (permissions, tools, prompts, folders, budgets) stays with the owner.
AUTOCONFIG_KEYS = ("services", "health_url", "health_cmd", "links", "server_notes", "artifacts_dir", "push_tags",
                   "auto_commit", "deploy_cmd")

FIRE_URL_RE = re.compile(r"^https://api\.anthropic\.com/v1/claude_code/routines/trig_[A-Za-z0-9]+/fire$")

RC_SPAWN_MODES = ("same-dir", "worktree", "session")

DEVICE_FOLDER_RE = re.compile(r"^[A-Za-z0-9._-][A-Za-z0-9._ -]{0,99}$")
ENV_FILE_RE = re.compile(r"^[A-Za-z0-9._-][A-Za-z0-9._/-]{0,199}$")

PERMISSION_MODES = ("", "auto", "acceptEdits", "dontAsk", "plan", "bypassPermissions", "default")
EFFORTS = ("", "low", "medium", "high", "xhigh", "max", "ultracode")


def load_config(raw: str | None) -> dict[str, Any]:
    try:
        data = json.loads(raw or "{}")
    except ValueError:
        data = {}
    merged = dict(PROJECT_DEFAULTS)
    if isinstance(data, dict):
        merged.update({k: v for k, v in data.items() if k in PROJECT_DEFAULTS})
    return merged


def clean_config(changes: dict[str, Any], current: dict[str, Any] | None = None) -> dict[str, Any]:
    result = dict(current or PROJECT_DEFAULTS)
    for key, value in (changes or {}).items():
        if key not in PROJECT_DEFAULTS:
            continue
        default = PROJECT_DEFAULTS[key]
        if isinstance(default, bool):
            result[key] = bool(value)
        elif isinstance(default, int):
            try:
                number = int(value or 0)
            except (TypeError, ValueError) as exc:
                raise SettingsError(tr("{key}: a whole number is needed", key=key)) from exc
            if number < 0 or number > 100_000:
                raise SettingsError(tr("{key}: the value is out of range", key=key))
            result[key] = number
        elif isinstance(default, float):
            try:
                number = float(value or 0)
            except (TypeError, ValueError) as exc:
                raise SettingsError(tr("{key}: a number is needed", key=key)) from exc
            if number < 0 or number > 100_000:
                raise SettingsError(tr("{key}: the value is out of range", key=key))
            result[key] = number
        else:
            text = str(value or "")
            if len(text) > 20_000:
                raise SettingsError(tr("{key}: the value is too long", key=key))
            result[key] = text
    if result["permission_mode"] not in PERMISSION_MODES:
        raise SettingsError(tr("permission_mode: unknown mode"))
    if result["effort"] not in EFFORTS:
        raise SettingsError(tr("effort: unknown value"))
    if result["rc_spawn"] not in RC_SPAWN_MODES:
        raise SettingsError(tr("rc_spawn: allowed are same-dir, worktree or session"))
    if not 1 <= int(result["rc_capacity"]) <= 32:
        raise SettingsError(tr("rc_capacity: from 1 to 32"))
    if not 1 <= int(result["deploy_timeout_min"] or 30) <= 600:
        raise SettingsError(tr("deploy_timeout_min: from 1 to 600 minutes"))
    result["deploy_timeout_min"] = int(result["deploy_timeout_min"] or 30)
    result["deploy_cmd"] = str(result["deploy_cmd"] or "").strip()
    if len(result["deploy_cmd"]) > 2000:
        raise SettingsError(tr("deploy_cmd: the command is too long"))
    if result["rc_permission_mode"] not in PERMISSION_MODES:
        raise SettingsError(tr("rc_permission_mode: unknown mode"))
    units = [line.strip() for line in str(result["services"] or "").splitlines() if line.strip()]
    bad = [u for u in units if not UNIT_RE.match(u)]
    if bad:
        raise SettingsError(tr("services: “{name}” doesn't look like a systemd service name", name=bad[0][:60]))
    if len(units) > 20:
        raise SettingsError(tr("services: no more than 20 services"))
    result["services"] = "\n".join(units)
    links = [line.strip() for line in str(result["links"] or "").splitlines() if line.strip()]
    bad = [line for line in links if not LINK_RE.match(line)]
    if bad:
        raise SettingsError(tr("links: “{line}” — a line like “Title | https://…” or just an address is needed", line=bad[0][:60]))
    if len(links) > 30:
        raise SettingsError(tr("links: no more than 30 links"))
    result["links"] = "\n".join(links)
    result["device_folder"] = str(result["device_folder"] or "").strip()
    if result["device_folder"] and (not DEVICE_FOLDER_RE.match(result["device_folder"]) or result["device_folder"] in (".", "..")):
        raise SettingsError(tr("The folder on devices must be a plain folder name (letters, digits, . _ -)"))
    result["device_git_url"] = str(result["device_git_url"] or "").strip()
    if result["device_git_url"] and (result["device_git_url"].startswith("-") or len(result["device_git_url"]) > 500
                                     or any(c.isspace() for c in result["device_git_url"])):
        raise SettingsError(tr("device_git_url: a git address without spaces is needed"))
    result["env_file"] = str(result["env_file"] or "").strip() or ".env"
    if not ENV_FILE_RE.match(result["env_file"]) or ".." in result["env_file"].split("/"):
        raise SettingsError(tr("env_file: a file name inside the project is needed, like .env or config/.env"))
    result["cloud_fire_url"] = str(result["cloud_fire_url"] or "").strip()
    if result["cloud_fire_url"] and not FIRE_URL_RE.match(result["cloud_fire_url"]):
        raise SettingsError(tr("The Fire URL should look like https://api.anthropic.com/v1/claude_code/routines/trig_…/fire"))
    return result


def parse_links(text: str) -> list[dict[str, str]]:
    out = []
    for line in str(text or "").splitlines():
        m = LINK_RE.match(line.strip())
        if m:
            url = m.group("url")
            out.append({"title": (m.group("title") or "").strip() or re.sub(r"^https?://", "", url).rstrip("/"), "url": url})
    return out


AUTOCONFIG_FIELDS_HELP = """- "description": a string — briefly, what the project is;
- "services": systemd services that must be running, one per line (for example "myapp");
- "health_url": addresses to check, one per line; an answer of 2xx/3xx means all is well;
- "health_cmd": a check command (exit code 0 means all is well) or an empty string;
- "links": useful links, lines like "Title | https://…" (site, admin panel, repository, store);
- "server_notes": markdown — where and how the project runs on the server: folders, user, ports, domains, how
  a new version is rolled out, backups, what must not be touched without the owner;
- "deploy_cmd": the command that rolls out a new version (the “Deploy” button runs it in the project folder
  as the Nightshift user), or ""; only what this user can really run without sudo or a password;
- "artifacts_dir": the project folder that opens first on the “Artifacts” tab (or "");
- "push_tags": true/false — whether to push release tags to origin;
- "auto_commit": true/false — whether to commit the result of every successful task."""  # tr() on use


def autoconfig_prompt(project: dict, description: str) -> str:
    current = load_config(project.get("config"))
    shown = {"description": project.get("description") or "", **{k: current[k] for k in AUTOCONFIG_KEYS}}
    return tr(
        'You are setting up Nightshift, a dashboard that watches the project “{name}” '
        '(folder {path}) on this server.\n\n'
        'The owner wrote what is needed:\n“{description}”\n\n'
        'Current settings (JSON):\n```json\n{settings}\n```\n\n'
        "First look at how everything really works, changing nothing: the project's README and docs, "
        'git remotes and branches, systemd services (systemctl status/show/list-units/cat), open ports (ss -ltnp), '
        'deploy files. You may not change files, run or restart anything.\n\n'
        'Answer with one ```json block containing only the fields that need to change (leave the others out):\n'
        '{fields}\n\n'
        'After the JSON block, write in a sentence or two what you change and why. If there is nothing to change, return an empty '
        'object {{}}. The owner will see the changes and decide whether to apply them.',
        name=project["name"], path=project["path"], description=description,
        settings=json.dumps(shown, ensure_ascii=False, indent=2), fields=tr(AUTOCONFIG_FIELDS_HELP),
    )


def _json_candidates(text: str) -> list[tuple[Any, int, int]]:
    found: list[tuple[Any, int, int]] = []
    for m in re.finditer(r"```(?:json)?\s*\n(.*?)```", text, re.S):
        try:
            found.append((json.loads(m.group(1)), m.start(), m.end()))
        except ValueError:
            continue
    if found:
        return found
    decoder = json.JSONDecoder()
    for m in re.finditer(r"\{", text):
        try:
            value, end = decoder.raw_decode(text, m.start())
        except ValueError:
            continue
        if isinstance(value, dict):
            found.append((value, m.start(), end))
    return found


def config_changes_from_answer(answer: str, project: dict) -> tuple[dict[str, Any], str]:
    """The settings Claude proposes in its answer, checked like a manual edit, only what differs.
    Returns (changes, Claude's note). Raises SettingsError when there is nothing usable."""
    candidates = [c for c in _json_candidates(answer or "") if isinstance(c[0], dict)]
    if not candidates:
        raise SettingsError(tr("Claude did not return a JSON block with settings"))
    data, start, end = candidates[-1]
    note = ((answer[:start] + " " + answer[end:]).strip()) if answer else ""
    current = load_config(project.get("config"))
    wanted: dict[str, Any] = {}
    for key, value in data.items():
        if key != "description" and key not in AUTOCONFIG_KEYS:
            continue
        if isinstance(value, list):
            value = "\n".join(str(v).strip() for v in value if str(v).strip())
        wanted[key] = value
    description = wanted.pop("description", None)
    cleaned = clean_config(wanted, current)
    changes = {k: cleaned[k] for k in wanted if cleaned[k] != current.get(k)}
    if description is not None:
        description = " ".join(str(description).split())[:5000]
        if description != (project.get("description") or ""):
            changes["description"] = description
    return changes, note
