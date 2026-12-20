"""Small admin commands that work on the server without the web UI (and without the password).

    python -m app                                 start the service
    python -m app add-project NAME PATH [DESC]    register a folder as a project (idempotent)
    python -m app list-projects
    python -m app import-claude-export PATH [--map "Claude project=Nightshift project"]...
                     [--match "Nightshift project=regex"]... [--include-unfiled] [--plan PLAN.json]
                     PATH: the export zip, or a folder with the zips of a newer export
    python -m app import-claude-bundle DIR
    python -m app project-config NAME                    show the project's settings (JSON)
    python -m app project-config NAME --apply FILE|-     change settings from JSON (any setting; not from a
                                                         task or session of Claude inside Nightshift)
    python -m app project-config NAME --propose FILE|-   suggest server settings; the owner applies them in
                                                         the web interface (Settings tab)
    python -m app reload [REASON]                 restart the running service after a deploy: running tasks
                                                  pause and go on by themselves after the start
    python -m app setting [KEY [VALUE]]           show the settings or one of them, or change one (VALUE is JSON
                                                  or plain text; not from a task or session of Claude inside
                                                  Nightshift). Example: python -m app setting ui_language ru
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from .config import load_config
from .db import Database, Settings, SettingsError, utcnow
from .i18n import set_language, tr
from .projects import AUTOCONFIG_KEYS, PROJECT_DEFAULTS, clean_config, config_changes_from_answer, load_config as load_project_config


def add_project(name: str, path: str, description: str = "") -> int:
    cfg = load_config()
    folder = Path(path).expanduser().resolve()
    if not folder.is_dir():
        raise SystemExit(f"Folder not found: {folder}")
    db = Database(cfg.db_path)
    try:
        existing = db.one("SELECT id, name FROM projects WHERE path = ?", (str(folder),))
        if existing:
            print(f"Already there: #{existing['id']} {existing['name']} ({folder})")
            return existing["id"]
        now = utcnow()
        project_id = db.insert("projects", name=name.strip() or folder.name, path=str(folder), description=description,
                               config=json.dumps(clean_config({}), ensure_ascii=False), created_at=now, updated_at=now)
        db.insert("activity", ts=now, level="info", project_id=project_id, task_id=None,
                  message=tr("Project “{name}” added", name=name.strip() or folder.name))
        print(f"Added: #{project_id} {name} ({folder})")
        return project_id
    finally:
        db.close()


def list_projects() -> None:
    cfg = load_config()
    db = Database(cfg.db_path)
    try:
        for row in db.all("SELECT id, name, path, archived FROM projects ORDER BY id"):
            print(f"#{row['id']}\t{row['name']}\t{row['path']}{'  (archived)' if row['archived'] else ''}")
    finally:
        db.close()


def import_claude(command: str, args: list[str]) -> None:
    from .claude_import import ClaudeStore, import_bundle, import_export, parse_pairs

    cfg = load_config()
    db = Database(cfg.db_path)
    try:
        store = ClaudeStore(db, cfg.data_dir)
        if command == "import-claude-bundle":
            stats = import_bundle(store, Path(args[0]).expanduser())
        else:
            path, maps, matches, unfiled, plan = None, [], [], False, None
            i = 0
            while i < len(args):
                if args[i] == "--map":
                    maps.append(args[i + 1]); i += 2
                elif args[i] == "--match":
                    matches.append(args[i + 1]); i += 2
                elif args[i] == "--include-unfiled":
                    unfiled = True; i += 1
                elif args[i] == "--plan":
                    plan = json.loads(Path(args[i + 1]).expanduser().read_text(encoding="utf-8")); i += 2
                else:
                    path = args[i]; i += 1
            if not path:
                raise SystemExit("Give the path to the export (.zip, a folder or conversations.json)")
            plan = plan or {}
            if cfg.password:  # the interface password, if it was ever typed in a chat, is not copied here
                plan["redact"] = [*(plan.get("redact") or []), cfg.password]
            stats = import_export(store, Path(path).expanduser(), parse_pairs(maps), unfiled, parse_pairs(matches),
                                  plan=plan)
        print(json.dumps(stats, ensure_ascii=False, indent=2))
    finally:
        db.close()


def claude_in_service(proc: Path = Path("/proc"), ppid: int | None = None) -> bool:
    """Is this command run by Claude inside Nightshift — by a task (cgroup runs/) or a remote-control session?

    Such a run only proposes settings (--propose); the owner changes them from his console or in the app."""
    try:
        cgroup = (proc / "self" / "cgroup").read_text()
    except OSError:
        return False
    if "/nightshift.service" not in cgroup:
        return False  # the owner's console, another machine, the tests
    if "/nightshift.service/runs/" in cgroup or os.environ.get("CLAUDECODE"):
        return True
    pid = os.getppid() if ppid is None else ppid
    for _ in range(64):
        if pid <= 1:
            break
        try:
            if (proc / str(pid) / "comm").read_text().strip() == "claude":
                return True
            status = (proc / str(pid) / "status").read_text()
        except OSError:
            break
        match = re.search(r"^PPid:\s*(\d+)", status, re.M)
        if not match:
            break
        pid = int(match.group(1))
    return False


def _read_json(source: str) -> dict:
    import sys

    text = sys.stdin.read() if source == "-" else Path(source).expanduser().read_text(encoding="utf-8")
    data = json.loads(text)
    if not isinstance(data, dict):
        raise SystemExit("A JSON object with settings is needed")
    return data


def project_config(args: list[str]) -> None:
    cfg = load_config()
    db = Database(cfg.db_path)
    try:
        name = args[0]
        row = db.one("SELECT * FROM projects WHERE name = ? COLLATE NOCASE OR CAST(id AS TEXT) = ?", (name, name))
        if row is None:
            raise SystemExit(f"Project not found: {name}")
        current = load_project_config(row["config"])
        if len(args) == 1:
            print(json.dumps({"id": row["id"], "name": row["name"], "path": row["path"],
                              "description": row["description"], **current}, ensure_ascii=False, indent=2))
            return
        if len(args) != 3 or args[1] not in ("--apply", "--propose"):
            raise SystemExit("Usage: project-config NAME [--apply FILE|- | --propose FILE|-]")
        if args[1] == "--apply" and claude_in_service():
            raise SystemExit("From a task or a session of Claude only the owner changes project settings. Propose them: "
                             "project-config NAME --propose file.json, and the owner applies them on the “Settings” tab.")
        data = _read_json(args[2])
        if args[1] == "--apply":
            fields = {"updated_at": utcnow()}
            if "description" in data:
                fields["description"] = str(data.pop("description") or "")[:5000]
            unknown = [k for k in data if k not in PROJECT_DEFAULTS]
            if unknown:
                raise SystemExit(f"Unknown settings: {', '.join(unknown)}")
            try:
                fields["config"] = json.dumps(clean_config(data, current), ensure_ascii=False)
            except SettingsError as exc:
                raise SystemExit(str(exc)) from exc
            db.update("projects", row["id"], **fields)
            db.insert("activity", ts=utcnow(), level="info", project_id=row["id"], task_id=None,
                      message=tr("Project “{name}”: settings changed from the command line", name=row['name']))
            print(f"Saved: {', '.join(sorted(set(data) | ({'description'} if 'description' in fields else set())))}")
            return
        try:
            changes, _note = config_changes_from_answer("```json\n" + json.dumps(data, ensure_ascii=False) + "\n```", row)
        except SettingsError as exc:
            raise SystemExit(str(exc)) from exc
        skipped = [k for k in data if k != "description" and k not in AUTOCONFIG_KEYS]
        if not changes:
            print("Nothing to change: it is all like that already")
            return
        before = {k: (row["description"] if k == "description" else current.get(k)) for k in changes}
        Settings(db).set_internal(f"config_proposal:{row['id']}", json.dumps(
            {"task_id": None, "created_at": utcnow(), "changes": changes, "before": before,
             "note": tr("Proposed from the command line")}, ensure_ascii=False))
        print(f"Proposal saved: {', '.join(changes)}. Apply it in Nightshift, on the “Settings” tab.")
        if skipped:
            print(f"Skipped (only the owner changes these): {', '.join(skipped)}")
    finally:
        db.close()


def reload(reason: str) -> None:
    import time

    from .config import RESTART_REQUEST

    cfg = load_config()
    request = cfg.data_dir / RESTART_REQUEST
    request.write_text(reason.strip() or "deploy", encoding="utf-8")
    for _ in range(30):
        time.sleep(0.5)
        if not request.exists():
            print("Nightshift is restarting: running tasks pause and go on by themselves after the start.")
            return
    request.unlink(missing_ok=True)
    raise SystemExit("Nightshift did not answer within 15 seconds: is the service running? Restart it by hand.")


def setting(args: list[str]) -> None:
    """Show or change a setting from the command line, with the same checks as in the web interface."""
    cfg = load_config()
    db = Database(cfg.db_path)
    try:
        settings = Settings(db)
        current = settings.all()
        if not args:
            print(json.dumps(current, ensure_ascii=False, indent=2))
            return
        key = args[0]
        if key not in current:
            raise SystemExit(f"Unknown setting: {key}")
        if len(args) == 1:
            print(json.dumps(current[key], ensure_ascii=False))
            return
        if claude_in_service():
            raise SystemExit("Settings are the owner's: a task or session of Claude inside Nightshift can't change them")
        raw = " ".join(args[1:])
        try:
            value = json.loads(raw)
        except ValueError:
            value = raw
        try:
            result = settings.update({key: value})
        except SettingsError as exc:
            raise SystemExit(str(exc)) from None
        print(f"{key} = {json.dumps(result[key], ensure_ascii=False)}")
        if key == "ui_language":
            print("The running service switches the language after a restart: python -m app reload")
    finally:
        db.close()


def _use_interface_language() -> None:
    """What a command writes for the web interface (the activity feed, imported titles) follows its language."""
    cfg = load_config()
    if not cfg.db_path.exists():
        return
    db = Database(cfg.db_path)
    try:
        set_language(Settings(db).get("ui_language"))
    finally:
        db.close()


def main(argv: list[str]) -> None:
    if not argv:
        from .main import run

        run()
        return
    command, args = argv[0], argv[1:]
    if command != "reload":
        _use_interface_language()
    if command == "add-project" and len(args) >= 2:
        add_project(args[0], args[1], " ".join(args[2:]))
    elif command == "list-projects":
        list_projects()
    elif command in ("import-claude-export", "import-claude-bundle") and args:
        import_claude(command, args)
    elif command == "project-config" and args:
        project_config(args)
    elif command == "reload":
        reload(" ".join(args))
    elif command == "setting":
        setting(args)
    else:
        print(__doc__)
        raise SystemExit(2)
