"""Material brought over from claude.ai: chats, artifacts, docs, project notes and knowledge files.

There is no API for reading claude.ai, so two official routes feed this store:

* the data export (claude.ai → Settings → Privacy → Export data), imported with
  `python -m app import-claude-export <zip or folder>`. Older exports are one zip with
  `conversations.json` and `projects.json`; newer ones are a manifest with several zips
  (conversations, projects/<uuid>.json, memories, frames = artifact list, claude_code_cloud =
  Claude Code projects with their messages, memory and session transcripts). Newer exports do not
  say which claude.ai project a chat belongs to, so an import plan (JSON) can name it;
* a prepared bundle (`manifest.json` + files), e.g. artifacts and docs read through Claude's own
  tools, imported with `python -m app import-claude-bundle <dir>`.

Everything is stored under ``<data dir>/claude/<item id>/`` and indexed in the ``claude_items``
table. Imports are idempotent: an item is identified by its ``source_id`` and replaced on re-import.
"""
from __future__ import annotations

import io
import json
import re
import shutil
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

from .db import Database, utcnow
from .i18n import tr

KINDS = ("chat", "doc", "notes", "design", "artifact", "knowledge", "instructions")
TEXT_EXT = {".md", ".txt", ".json", ".html", ".htm", ".svg", ".css", ".js", ".jsx", ".tsx", ".ts", ".py",
            ".mmd", ".csv", ".yaml", ".yml", ".xml", ".sh", ".dart", ".kt", ".java", ".go", ".rs", ".sql"}
ARTIFACT_EXT = {
    "text/markdown": ".md", "text/html": ".html", "image/svg+xml": ".svg", "application/vnd.ant.react": ".jsx",
    "application/vnd.ant.mermaid": ".mmd", "text/plain": ".txt",
}
CODE_EXT = {"python": ".py", "javascript": ".js", "typescript": ".ts", "tsx": ".tsx", "jsx": ".jsx", "html": ".html",
            "css": ".css", "json": ".json", "bash": ".sh", "shell": ".sh", "sql": ".sql", "dart": ".dart",
            "kotlin": ".kt", "java": ".java", "go": ".go", "rust": ".rs", "yaml": ".yaml", "markdown": ".md"}
SAFE_NAME = re.compile(r"[^\w.\- ]+", re.U)


def store_root(data_dir: Path) -> Path:
    return data_dir / "claude"


def _norm_ts(value: Any) -> str | None:
    if not value:
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000 if value > 1e12 else value, timezone.utc).isoformat(timespec="seconds")
    return str(value)


def safe_relpath(name: str) -> str:
    """A relative path that cannot leave the item's folder."""
    parts = [SAFE_NAME.sub("_", p).strip() or "_" for p in PurePosixPath(name.replace("\\", "/")).parts
             if p not in ("", ".", "..", "/")]
    return "/".join(parts) or "file"


class ClaudeStore:
    def __init__(self, db: Database, data_dir: Path):
        self.db = db
        self.root = store_root(data_dir)

    # ------------------------------------------------------------------ items
    def folder(self, item_id: int) -> Path:
        return self.root / str(item_id)

    def upsert(self, *, kind: str, source_id: str, title: str, project_id: int | None = None, url: str | None = None,
               claude_project: str | None = None, created_at: str | None = None, updated_at: str | None = None,
               meta: dict | None = None, files: dict[str, bytes | str] | None = None,
               keep_project: bool = True) -> int:
        if kind not in KINDS:
            raise ValueError(f"unknown kind {kind}")
        now = utcnow()
        existing = self.db.one("SELECT id, project_id FROM claude_items WHERE source_id = ?", (source_id,))
        if existing:
            item_id = existing["id"]
            # A project chosen by hand in the UI survives a re-import.
            project = existing["project_id"] if keep_project and existing["project_id"] else project_id
            self.db.update("claude_items", item_id, kind=kind, title=title[:300], project_id=project, url=url,
                           claude_project=claude_project, created_at=created_at, updated_at=updated_at,
                           meta=json.dumps(meta or {}, ensure_ascii=False), imported_at=now)
        else:
            item_id = self.db.insert("claude_items", kind=kind, source_id=source_id, title=title[:300],
                                     project_id=project_id, url=url, claude_project=claude_project,
                                     created_at=created_at, updated_at=updated_at,
                                     meta=json.dumps(meta or {}, ensure_ascii=False), imported_at=now)
        if files is not None:
            folder = self.folder(item_id)
            if folder.exists():
                shutil.rmtree(folder)
            folder.mkdir(parents=True, exist_ok=True)
            for name, content in files.items():
                target = folder / safe_relpath(name)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content.encode("utf-8") if isinstance(content, str) else content)
        return item_id

    def get(self, item_id: int) -> dict | None:
        row = self.db.one("SELECT c.*, p.name AS project_name FROM claude_items c "
                          "LEFT JOIN projects p ON p.id = c.project_id WHERE c.id = ?", (item_id,))
        if row:
            row["meta"] = json.loads(row["meta"] or "{}")
        return row

    def files(self, item_id: int) -> list[dict]:
        folder = self.folder(item_id)
        if not folder.is_dir():
            return []
        result = []
        for path in sorted(folder.rglob("*")):
            if path.is_file():
                result.append({"path": path.relative_to(folder).as_posix(), "size": path.stat().st_size})
        return result

    def resolve(self, item_id: int, relpath: str) -> Path | None:
        folder = self.folder(item_id).resolve()
        target = (folder / relpath).resolve()
        if folder not in target.parents or not target.is_file():
            return None
        return target

    def read_text(self, item_id: int, relpath: str, limit: int = 2_000_000) -> str | None:
        target = self.resolve(item_id, relpath)
        if target is None:
            return None
        data = target.read_bytes()[:limit]
        return data.decode("utf-8", "replace")

    def delete(self, item_id: int) -> None:
        self.db.run("DELETE FROM claude_items WHERE id = ?", (item_id,))
        shutil.rmtree(self.folder(item_id), ignore_errors=True)

    def listing(self, project_id: int | None = None, unassigned: bool = False, kind: str | None = None) -> list[dict]:
        where, params = [], []
        if project_id:
            where.append("c.project_id = ?")
            params.append(project_id)
        elif unassigned:
            where.append("c.project_id IS NULL")
        if kind:
            where.append("c.kind = ?")
            params.append(kind)
        sql = ("SELECT c.id, c.kind, c.title, c.url, c.project_id, c.claude_project, c.created_at, c.updated_at, "
               "c.imported_at, c.meta, p.name AS project_name FROM claude_items c "
               "LEFT JOIN projects p ON p.id = c.project_id")
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY COALESCE(c.updated_at, c.imported_at) DESC"
        rows = self.db.all(sql, tuple(params))
        for row in rows:
            row["meta"] = json.loads(row["meta"] or "{}")
        return rows


# ---------------------------------------------------------------------- project matching

def project_by_name(db: Database, name: str | None) -> dict | None:
    if not name:
        return None
    return db.one("SELECT id, name, path FROM projects WHERE lower(name) = lower(?) AND archived = 0", (name.strip(),))


def resolve_project(db: Database, claude_project: str | None, mapping: dict[str, str]) -> int | None:
    """Nightshift project for a claude.ai project name: an explicit map entry, else the same name."""
    if not claude_project:
        return None
    for key, target in mapping.items():
        if key.strip().lower() == claude_project.strip().lower():
            found = project_by_name(db, target)
            return found["id"] if found else None
    found = project_by_name(db, claude_project)
    return found["id"] if found else None


# ---------------------------------------------------------------------- bundle import

def import_bundle(store: ClaudeStore, bundle: Path) -> dict[str, int]:
    """manifest.json: {"items": [...], "tasks": [...]}. Item files are paths relative to the bundle."""
    manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    db = store.db
    stats = {"items": 0, "tasks": 0, "tasks_updated": 0, "tasks_closed": 0, "skipped": 0}
    for item in manifest.get("items", []):
        project = project_by_name(db, item.get("project"))
        files = {}
        for name, rel in (item.get("files") or {}).items():
            source = (bundle / rel).resolve()
            if bundle.resolve() not in source.parents or not source.is_file():
                raise ValueError(f"bad file in manifest: {rel}")
            files[name] = source.read_bytes()
        store.upsert(kind=item["kind"], source_id=item["source_id"], title=item["title"],
                     project_id=project["id"] if project else None, url=item.get("url"),
                     claude_project=item.get("claude_project"), created_at=item.get("created_at"),
                     updated_at=item.get("updated_at"), meta=item.get("meta"), files=files)
        stats["items"] += 1
    for task in manifest.get("tasks", []):
        project = project_by_name(db, task.get("project"))
        if project is None:
            stats["skipped"] += 1
            continue
        stats_key = upsert_task(db, project["id"], task)
        stats[stats_key] += 1
    return stats


def upsert_task(db: Database, project_id: int, task: dict) -> str:
    """A manual task from Claude material. Re-import updates the text and never reopens a task; a task
    still “todo” is closed only when the bundle marks it done after a check (“verified”)."""
    now = utcnow()
    done = task.get("status") == "done"
    done_at = _norm_ts(task.get("done_at")) or now
    existing = db.one("SELECT id, status FROM tasks WHERE source_ref = ?", (task["source_id"],))
    if existing:
        fields: dict[str, Any] = {"title": task["title"][:300], "prompt": task.get("prompt", ""), "updated_at": now}
        if done and task.get("verified") and existing["status"] == "todo":
            fields.update(status="done", done_at=done_at)
            db.update("tasks", existing["id"], **fields)
            return "tasks_closed"
        db.update("tasks", existing["id"], **fields)
        return "tasks_updated"
    position = float(db.scalar("SELECT COALESCE(MAX(position), 0) + 1 FROM tasks") or 1)
    db.insert("tasks", project_id=project_id, title=task["title"][:300], prompt=task.get("prompt", ""), kind="manual",
              status="done" if done else "todo", priority=max(-1, min(1, int(task.get("priority") or 0))), position=position,
              source_ref=task["source_id"], created_at=now, updated_at=now, done_at=done_at if done else None)
    return "tasks"


# ---------------------------------------------------------------------- data export import

class ExportReader:
    """Reads the official claude.ai export: one .zip, a folder (with files or with the several zips of
    a newer export) or a bare conversations.json."""

    def __init__(self, path: Path):
        self.path = path
        self._zips: list[zipfile.ZipFile] = []
        if path.is_file() and zipfile.is_zipfile(path):
            self._zips = [zipfile.ZipFile(path)]
        elif path.is_dir():  # newest first: of two exports in one folder the fresh one wins
            zips = sorted(path.rglob("*.zip"), key=lambda p: (p.stat().st_mtime, p.name), reverse=True)
            self._zips = [zipfile.ZipFile(p) for p in zips if zipfile.is_zipfile(p)]

    def _open(self, name: str) -> bytes | None:
        for zf in self._zips:
            for entry in zf.namelist():
                if entry == name or entry.endswith("/" + name):
                    return zf.read(entry)
        if self.path.is_dir():
            candidate = self.path / name
            if candidate.is_file():
                return candidate.read_bytes()
            found = next((p for p in self.path.rglob(PurePosixPath(name).name)
                          if p.is_file() and p.as_posix().endswith(name)), None)
            return found.read_bytes() if found else None
        if self._zips:
            return None
        if self.path.name == name:
            return self.path.read_bytes()
        sibling = self.path.parent / name
        return sibling.read_bytes() if sibling.is_file() else None

    def json(self, name: str) -> Any:
        raw = self._open(name)
        return json.load(io.BytesIO(raw)) if raw else None

    def json_matching(self, pattern: str) -> list[Any]:
        """Every JSON entry whose path matches the regex (e.g. one file per project)."""
        rx = re.compile(pattern)
        out = []
        for zf in self._zips:
            for entry in sorted(zf.namelist()):
                if rx.search(entry):
                    out.append(json.loads(zf.read(entry)))
        if not self._zips and self.path.is_dir():
            for p in sorted(self.path.rglob("*.json")):
                if rx.search(p.relative_to(self.path).as_posix()):
                    out.append(json.loads(p.read_bytes()))
        return out

    def entries(self) -> list[str]:
        if self._zips:
            return [entry for zf in self._zips for entry in zf.namelist()]
        if self.path.is_dir():
            return [p.relative_to(self.path).as_posix() for p in self.path.rglob("*") if p.is_file()]
        return [self.path.name]

    def cloud(self, name: str) -> list[dict]:
        """Rows of a claude_code_cloud/<name> file ({"claude_code_cloud": [...]})."""
        data = self.json(f"claude_code_cloud/{name}")
        rows = data.get("claude_code_cloud") if isinstance(data, dict) else data
        return [r for r in rows or [] if isinstance(r, dict)]


def _conversation_project(conv: dict) -> str | None:
    for key in ("project_uuid", "projectUuid", "project_id"):
        if isinstance(conv.get(key), str) and conv[key]:
            return conv[key]
    project = conv.get("project")
    if isinstance(project, dict):
        return project.get("uuid") or project.get("id")
    return None


def _message_parts(message: dict) -> tuple[str, list[dict]]:
    """Text of a message and the artifact operations in it."""
    texts: list[str] = []
    artifacts: list[dict] = []
    content = message.get("content")
    if isinstance(content, list) and content:
        for block in content:
            if not isinstance(block, dict):
                continue
            btype = block.get("type")
            if btype == "text" and block.get("text"):
                texts.append(block["text"])
            elif btype == "tool_use" and block.get("name") in ("artifacts", "create_artifact", "update_artifact"):
                data = block.get("input") or {}
                if isinstance(data, dict):
                    artifacts.append(data)
    if not texts and isinstance(message.get("text"), str):
        texts.append(message["text"])
    return "\n\n".join(t for t in texts if t), artifacts


def _apply_artifact(state: dict[str, dict], op: dict) -> str | None:
    key = str(op.get("id") or op.get("identifier") or op.get("title") or "artifact")
    command = op.get("command") or "create"
    current = state.get(key)
    if command in ("create", "rewrite") or current is None:
        state[key] = {"id": key, "title": op.get("title") or (current or {}).get("title") or key,
                      "type": op.get("type") or (current or {}).get("type") or "text/plain",
                      "language": op.get("language") or (current or {}).get("language"),
                      "content": op.get("content") or "", "versions": ((current or {}).get("versions") or 0) + 1}
    elif command == "update" and op.get("old_str") is not None:
        current["content"] = current["content"].replace(op["old_str"], op.get("new_str") or "", 1)
        current["versions"] += 1
    if op.get("title"):
        state[key]["title"] = op["title"]
    return key


def artifact_filename(art: dict) -> str:
    ext = ARTIFACT_EXT.get(art.get("type") or "", "")
    if art.get("type") == "application/vnd.ant.code":
        ext = CODE_EXT.get((art.get("language") or "").lower(), ".txt")
    base = safe_relpath(art.get("id") or "artifact")
    return base if base.endswith(ext) or not ext else base + ext


def _target(db: Database, name: str | None) -> int | None:
    found = project_by_name(db, name) if name else None
    return found["id"] if found else None


def _import_chat(store: ClaudeStore, conv: dict, target: int | None, claude_project: str | None,
                 stats: dict[str, Any]) -> None:
    title = (conv.get("name") or "").strip() or tr("Untitled chat")
    messages, artifact_state, order = [], {}, []
    for message in conv.get("chat_messages") or []:
        if not isinstance(message, dict):
            continue
        text, ops = _message_parts(message)
        refs = []
        for op in ops:
            key = _apply_artifact(artifact_state, op)
            if key and key not in order:
                order.append(key)
            if key:
                refs.append(key)
        attachments = [a.get("file_name") for a in (message.get("attachments") or []) + (message.get("files") or [])
                       if isinstance(a, dict) and a.get("file_name")]
        role = "user" if message.get("sender") in ("human", "user") else "assistant"
        if text or refs or attachments:
            messages.append({"role": role, "text": text, "ts": _norm_ts(message.get("created_at")),
                             "artifacts": refs, "attachments": attachments})
    if not messages:
        stats["skipped"] += 1
        return
    conv_id = conv["uuid"]
    artifact_items = {}
    for key in order:
        art = artifact_state[key]
        filename = artifact_filename(art)
        item_id = store.upsert(kind="artifact", source_id=f"chat:{conv_id}:artifact:{key}", title=art["title"],
                               project_id=target, url=f"https://claude.ai/chat/{conv_id}", claude_project=claude_project,
                               created_at=_norm_ts(conv.get("created_at")), updated_at=_norm_ts(conv.get("updated_at")),
                               files={filename: art["content"]},
                               meta={"file": filename, "type": art.get("type"), "language": art.get("language"),
                                     "versions": art.get("versions"), "chat": title})
        artifact_items[key] = {"id": item_id, "title": art["title"]}
        stats["artifacts"] += 1
    for message in messages:
        message["artifacts"] = [artifact_items[k] for k in message["artifacts"] if k in artifact_items]
    store.upsert(kind="chat", source_id=f"chat:{conv_id}", title=title, project_id=target,
                 url=f"https://claude.ai/chat/{conv_id}", claude_project=claude_project,
                 created_at=_norm_ts(conv.get("created_at")), updated_at=_norm_ts(conv.get("updated_at")),
                 files={"chat.json": json.dumps({"messages": messages}, ensure_ascii=False)},
                 meta={"messages": len(messages), "artifacts": len(artifact_items),
                       "summary": (conv.get("summary") or "")[:500]})
    stats["chats"] += 1


def import_export(store: ClaudeStore, path: Path, mapping: dict[str, str] | None = None,
                  include_unfiled: bool = False, match: dict[str, str] | None = None,
                  plan: dict | None = None) -> dict[str, Any]:
    """Import chats (and the artifacts inside them), project instructions and knowledge files and,
    from newer exports, Claude Code projects (messages, threads, memory, sessions) and memory files.

    * mapping: claude.ai project name → Nightshift project name;
    * match: Nightshift project name → regex; chats outside any claude.ai project whose title
      matches go to that project;
    * include_unfiled: also keep the other chats outside projects (without a project);
    * plan: the same two maps under "map"/"match", plus what a newer export does not say itself —
      "chat_projects" {chat uuid: claude.ai project name}, "chat_targets" {chat uuid: Nightshift
      project}, "channels" {channel id: {"project": name | null} | {"skip": true}}, "sessions"
      {session id: channel id}, "memory" {memory path: {"project", "claude_project"}}, "artifacts"
      {artifact id: {"project", "claude_project"}} and "links" (items that only point to Claude)."""
    plan = plan or {}
    mapping = {**(plan.get("map") or {}), **(mapping or {})}
    match = {**(plan.get("match") or {}), **(match or {})}
    db = store.db
    if plan.get("redact"):
        store = _Redacting(store, plan["redact"])  # type: ignore[assignment]
    reader = ExportReader(path)
    conversations = reader.json("conversations.json")
    projects = reader.json("projects.json")
    if not isinstance(projects, list):
        projects, seen = [], set()
        for project in reader.json_matching(r"(^|/)projects/[^/]+\.json$"):
            if isinstance(project, dict) and project.get("uuid") not in seen:
                seen.add(project.get("uuid"))
                projects.append(project)
    channels = reader.cloud("channels/channels.json")
    if not isinstance(conversations, list) and not projects and not channels:
        raise ValueError(tr("The export has neither conversations.json nor projects"))
    conversations = conversations if isinstance(conversations, list) else []
    project_names = {p.get("uuid"): p.get("name") for p in projects if isinstance(p, dict)}
    chat_projects = plan.get("chat_projects") or {}
    chat_targets = plan.get("chat_targets") or {}
    matchers = [(name, re.compile(rx, re.I)) for name, rx in match.items()]
    stats: dict[str, Any] = {"chats": 0, "artifacts": 0, "knowledge": 0, "threads": 0, "sessions": 0, "notes": 0,
                             "links": 0, "skipped": 0, "unmapped_projects": set()}

    for project in projects:
        if not isinstance(project, dict) or project.get("is_starter_project"):
            continue
        name = project.get("name") or tr("Project")
        target = resolve_project(db, name, mapping)
        if target is None:
            stats["unmapped_projects"].add(name)
        if (project.get("prompt_template") or "").strip():
            store.upsert(kind="instructions", source_id=f"project:{project.get('uuid')}:instructions",
                         title=tr("{name}: project instructions", name=name), project_id=target, claude_project=name,
                         created_at=_norm_ts(project.get("created_at")), updated_at=_norm_ts(project.get("updated_at")),
                         files={"instructions.md": project["prompt_template"]}, meta={"format": "md"})
            stats["knowledge"] += 1
        for doc in project.get("docs") or []:
            if not isinstance(doc, dict) or not doc.get("content"):
                continue
            filename = doc.get("filename") or "file.txt"
            store.upsert(kind="knowledge", source_id=f"project:{project.get('uuid')}:doc:{doc.get('uuid') or filename}",
                         title=filename, project_id=target, claude_project=name,
                         created_at=_norm_ts(doc.get("created_at")), updated_at=_norm_ts(doc.get("created_at")),
                         files={safe_relpath(filename): doc["content"]}, meta={"file": safe_relpath(filename)})
            stats["knowledge"] += 1

    for conv in conversations:
        if not isinstance(conv, dict) or not conv.get("uuid"):
            continue
        conv_id = conv["uuid"]
        title = (conv.get("name") or "").strip()
        own = _conversation_project(conv)
        claude_project = project_names.get(own) if own else chat_projects.get(conv_id)
        target = resolve_project(db, claude_project, mapping) if claude_project else None
        if conv_id in chat_targets:
            target = _target(db, chat_targets[conv_id])
        elif claude_project is None:
            for name, rx in matchers:
                if rx.search(title):
                    target = _target(db, name)
                    break
            if target is None and not include_unfiled:
                stats["skipped"] += 1
                continue
        _import_chat(store, conv, target, claude_project, stats)

    artifacts = {a.get("id"): a for a in ((reader.json("artifacts/artifacts.json") or {}).get("artifacts") or [])
                 if isinstance(a, dict)}
    if channels:
        _import_channels(store, reader, channels, artifacts, plan, stats)
    _import_memory(store, reader, plan, stats)
    for art_id, where in (plan.get("artifacts") or {}).items():
        art = artifacts.get(art_id)
        if art:
            store.upsert(kind="artifact", source_id=f"artifact-link:{art_id}", title=art.get("title") or tr("Artifact"),
                         project_id=_target(db, where.get("project")), url=art.get("link"),
                         claude_project=where.get("claude_project"), created_at=_norm_ts(art.get("created_at")),
                         updated_at=_norm_ts(art.get("updated_at")),
                         files={f"{_slug(art.get('title') or 'artifact')}.md": _artifact_link_note(art)},
                         meta={"format": "md", "type": art.get("type"), "link_only": True})
            stats["links"] += 1
    for link in plan.get("links") or []:
        store.upsert(kind=link.get("kind") or "notes", source_id=link["source_id"], title=link["title"],
                     project_id=_target(db, link.get("project")), url=link.get("url"),
                     claude_project=link.get("claude_project"), created_at=_norm_ts(link.get("created_at")),
                     updated_at=_norm_ts(link.get("updated_at")), files={"note.md": link.get("note") or link["title"]},
                     meta={"format": "md", "link_only": True})
        stats["links"] += 1
    stats["unmapped_projects"] = sorted(stats["unmapped_projects"])
    stats["entries"] = len(reader.entries())
    return stats


class _Redacting:
    """Store wrapper that blanks given secrets (e.g. a password typed in a chat) in everything it saves."""

    def __init__(self, store: ClaudeStore, secrets: Iterable[str]):
        self._store = store
        self._secrets = sorted({s for s in secrets if s and len(s) >= 6}, key=len, reverse=True)

    @property
    def db(self) -> Database:
        return self._store.db

    def _clean(self, value: Any) -> Any:
        if isinstance(value, str):
            for secret in self._secrets:
                value = value.replace(secret, "••••••")
            return value
        if isinstance(value, dict):
            return {k: self._clean(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self._clean(v) for v in value]
        return value

    def upsert(self, **fields: Any) -> int:
        for key in ("files", "meta", "title"):
            if fields.get(key) is not None:
                fields[key] = self._clean(fields[key])
        return self._store.upsert(**fields)


def _artifact_link_note(art: dict) -> str:
    kinds = {"code": tr("app"), "claude_docs": tr("document"), "claude_design": tr("design")}
    return (f"# {art.get('title') or tr('Artifact')}\n\n"
            + tr("{kind} in Claude: {link}\n\nCreated {created}, changed {updated}. "
                 "The Claude export doesn't include the contents of artifacts, only the link.\n",
                 kind=kinds.get(art.get("type"), art.get("type") or tr("artifact")), link=art.get("link"),
                 created=(art.get("created_at") or "")[:10], updated=(art.get("updated_at") or "")[:10]))


# ---------------------------------------------------------------------- Claude Code projects (channels)

CHANNEL_POST_TOOLS = {"post_message"}
CHANNEL_INFO_TOOLS = {"update_progress_checklist", "rename_thread", "start_thread", "request_decision",
                      "start_remote_control", "stop_remote_control"}
CHANNEL_SILENT_TOOLS = {"no_reply_needed", "react", "unreact", "read_thread", "message_thread", "post_thread_card",
                        "summarize_recent_sessions", "list_thread_connectors", "get_project_settings"}


def _first_line(text: str, limit: int = 80) -> str:
    line = next((ln.strip() for ln in (text or "").splitlines() if ln.strip()), "")
    line = re.sub(r"^\[notice\]\s*", "", line)
    return line if len(line) <= limit else line[: limit - 1].rstrip() + "…"


def _channel_message(m: dict, artifacts: dict[str, dict]) -> dict:
    text = m.get("text") or ""
    notice = m.get("notice").get("text") if isinstance(m.get("notice"), dict) else None
    attachments = []
    for att in m.get("attachments") or []:
        if isinstance(att, dict):
            art = artifacts.get(att.get("name") or "")
            attachments.append(art.get("title") if art else (att.get("name") or tr("file")))
    if m.get("author_account_uuid"):
        role = "user"
    elif notice and not text:
        role, text = "info", notice
    else:
        role = "assistant"
    return {"role": role, "text": text, "ts": _norm_ts(m.get("created_at")), "artifacts": [], "attachments": attachments}


def _tool_input(raw: Any) -> Any:
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except ValueError:
            return raw
    return raw


def _tool_summary(data: Any) -> str:
    if isinstance(data, dict):
        for key in ("description", "command", "file_path", "path", "pattern", "url", "query", "title", "prompt",
                    "instructions", "text", "path_prefix"):
            if data.get(key):
                return _first_line(str(data[key]), 160)
        return _first_line(json.dumps(data, ensure_ascii=False), 160)
    return _first_line(str(data or ""), 160)


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + tr("\n… ({n} more characters)", n=len(text) - limit)


def session_messages(entries: list[dict]) -> list[dict]:
    """A Claude Code cloud session transcript as chat messages: the agent's posts as text, other tool
    calls as collapsible tool entries with their input and result."""
    entries = sorted(entries, key=lambda e: (e.get("created_at") or "", e.get("part") or 0))
    results: dict[str, tuple[str, bool]] = {}
    for entry in entries:
        for block in entry.get("content") or []:
            if isinstance(block, dict) and block.get("type") == "tool_result" and block.get("tool_use_id"):
                content = block.get("content")
                text = "\n".join(str(c) for c in content) if isinstance(content, list) else str(content or "")
                results[block["tool_use_id"]] = (text, bool(block.get("is_error")))
    out: list[dict] = []
    for entry in entries:
        ts = _norm_ts(entry.get("created_at"))
        for block in entry.get("content") or []:
            if not isinstance(block, dict):
                continue
            btype = block.get("type")
            if btype == "text" and block.get("text"):
                text = block["text"]
                if entry.get("role") == "assistant":
                    out.append({"role": "assistant", "text": text, "ts": ts})
                elif not text.startswith("[Image"):
                    out.append({"role": "info", "text": _clip(text, 600), "ts": ts})
            elif btype == "tool_use":
                name = block.get("name") or "tool"
                data = _tool_input(block.get("input"))
                if name in CHANNEL_SILENT_TOOLS:
                    continue
                if name in CHANNEL_POST_TOOLS and isinstance(data, dict) and data.get("text"):
                    out.append({"role": "assistant", "text": data["text"], "ts": ts})
                    continue
                if name in CHANNEL_INFO_TOOLS and isinstance(data, dict):
                    if name == "request_decision":
                        labels = ", ".join(o.get("label", "") for o in data.get("options") or [] if isinstance(o, dict))
                        text = tr("Question with options: {labels}", labels=labels)
                    elif name == "rename_thread":
                        text = tr("Thread named: {title}", title=data.get('title', ''))
                    else:
                        text = data.get("text") or data.get("instructions") or _tool_summary(data)
                        if name in ("start_thread", "start_remote_control"):
                            text = f"{tr('New thread') if name == 'start_thread' else 'Remote Control'}: {_clip(text, 1500)}"
                    out.append({"role": "info", "text": text, "ts": ts})
                    continue
                result, error = results.get(block.get("id") or block.get("tool_use_id") or "", (None, False))
                shown = json.dumps(data, ensure_ascii=False, indent=1) if isinstance(data, (dict, list)) else str(data or "")
                body = _clip(shown, 2000) + ("\n\n" + tr("— result —") + "\n" + _clip(result, 4000) if result is not None else "")
                out.append({"role": "tool", "name": name, "text": _tool_summary(data), "result": body,
                            "error": error, "ts": ts})
    return out


def _channel_for_session(start: str, channels: list[dict]) -> str | None:
    """The Claude Code project a session belongs to: the latest one created before the session began."""
    best = None
    for ch in sorted(channels, key=lambda c: c.get("created_at") or ""):
        if (ch.get("created_at") or "") <= start:
            best = ch.get("channel_id")
    return best


def _import_channels(store: ClaudeStore, reader: ExportReader, channels: list[dict], artifacts: dict[str, dict],
                     plan: dict, stats: dict[str, Any]) -> None:
    db = store.db
    messages = reader.cloud("channels/messages.json")
    memory = reader.cloud("channel_memory_files.json")
    transcripts = reader.cloud("channel_session_transcripts.json")
    conf_all = plan.get("channels") or {}
    by_session: dict[str, list[dict]] = {}
    for entry in transcripts:
        if entry.get("session_id"):
            by_session.setdefault(entry["session_id"], []).append(entry)
    session_channel = dict(plan.get("sessions") or {})
    for sid, entries in by_session.items():
        if sid not in session_channel:
            session_channel[sid] = _channel_for_session(min(e.get("created_at") or "" for e in entries), channels)

    for ch in channels:
        cid = ch.get("channel_id")
        content = ch.get("content") if isinstance(ch.get("content"), dict) else {}
        name = content.get("name") or cid
        conf = conf_all.get(cid) or {}
        if conf.get("skip") or ch.get("deleted_at"):
            stats["skipped"] += 1
            continue
        target = _target(db, conf.get("project"))
        url = f"https://claude.ai/code/project/{cid}"
        common = {"project_id": target, "url": url, "claude_project": name}
        own = sorted((m for m in messages if m.get("channel_id") == cid), key=lambda m: m.get("created_at") or "")
        timeline = [_channel_message(m, artifacts) for m in own if m.get("in_timeline")]
        if timeline:
            store.upsert(kind="chat", source_id=f"channel:{cid}:timeline", title=tr("{name}: project timeline", name=name),
                         created_at=_norm_ts(ch.get("created_at")), updated_at=timeline[-1]["ts"],
                         files={"chat.json": json.dumps({"messages": timeline}, ensure_ascii=False)},
                         meta={"messages": len(timeline), "summary": (content.get("topic") or "")[:500],
                               "source": "claude_code"}, **common)
            stats["chats"] += 1
        threads: dict[str, list[dict]] = {}
        for m in own:
            threads.setdefault(m.get("thread_root_message_id") or m.get("message_id"), []).append(m)
        for root_id, lst in threads.items():
            if len(lst) < 2 or all(m.get("in_timeline") for m in lst):
                continue
            root = next((m for m in lst if m.get("message_id") == root_id), lst[0])
            head = root.get("text") or (root.get("notice") or {}).get("text") or ""
            items = [_channel_message(m, artifacts) for m in lst]
            store.upsert(kind="chat", source_id=f"channel:{cid}:thread:{root_id}",
                         title=tr("{name}: thread “{head}”", name=name, head=_first_line(head, 70)), created_at=items[0]["ts"],
                         updated_at=items[-1]["ts"],
                         files={"chat.json": json.dumps({"messages": items}, ensure_ascii=False)},
                         meta={"messages": len(items), "source": "claude_code"}, **common)
            stats["threads"] += 1
        notes = [f for f in memory if f.get("channel") in (name, cid) and f.get("content")]
        if notes:
            body = "\n\n".join(f"## {f.get('path')}\n\n{f['content'].strip()}" for f in sorted(notes, key=lambda f: f.get("path") or ""))
            store.upsert(kind="notes", source_id=f"channel:{cid}:memory", title=tr("{name}: project memory", name=name),
                         updated_at=_norm_ts(max(f.get("updated_at") or "" for f in notes)),
                         files={"memory.md": "# " + tr("Memory of the project “{name}” in Claude", name=name) + f"\n\n{body}\n"},
                         meta={"format": "md", "file": "memory.md"}, **common)
            stats["notes"] += 1
        for sid, entries in sorted(by_session.items(), key=lambda kv: min(e.get("created_at") or "" for e in kv[1])):
            if session_channel.get(sid) != cid:
                continue
            msgs = session_messages(entries)
            if not msgs:
                continue
            start = msgs[0]["ts"] or ""
            posts = [m for m in msgs if m["role"] == "assistant"]
            tools = [m for m in msgs if m["role"] == "tool"]
            label = (_first_line(posts[0]["text"], 60) if posts
                     else _first_line(f"{tools[0]['name']}: {tools[0]['text']}", 60) if tools else tr("no messages"))
            store.upsert(kind="chat", source_id=f"cloud-session:{sid}",
                         title=tr("{name}: session {date} — {label}", name=name, date=start[:10], label=label), created_at=start, updated_at=msgs[-1]["ts"],
                         files={"chat.json": json.dumps({"messages": msgs}, ensure_ascii=False)},
                         meta={"messages": len(msgs), "session_id": sid, "source": "claude_code_session"}, **common)
            stats["sessions"] += 1


def _import_memory(store: ClaudeStore, reader: ExportReader, plan: dict, stats: dict[str, Any]) -> None:
    """Memory files the plan names (the rest of the account memory is personal and stays in Claude)."""
    wanted = plan.get("memory") or {}
    if not wanted:
        return
    files = []
    for doc in reader.json_matching(r"(^|/)memories/[^/]+\.json$"):
        files += [f for f in (doc.get("memory_files") or []) if isinstance(f, dict)]
    for f in files:
        where = wanted.get(f.get("path"))
        if not where or not f.get("content"):
            continue
        name = PurePosixPath(f["path"]).name
        store.upsert(kind="notes", source_id=f"memory:{f['path']}", title=where.get("title") or tr("Claude memory: {name}", name=name),
                     project_id=_target(store.db, where.get("project")), claude_project=where.get("claude_project"),
                     updated_at=_norm_ts(f.get("updated_at")), files={safe_relpath(name): f["content"]},
                     meta={"format": "md", "file": safe_relpath(name), "memory_path": f["path"]})
        stats["notes"] += 1


def parse_pairs(values: Iterable[str]) -> dict[str, str]:
    result = {}
    for value in values:
        if "=" not in value:
            raise SystemExit(f"Expected “name=value”: {value}")
        key, _, target = value.partition("=")
        result[key.strip()] = target.strip()
    return result


# ---------------------------------------------------------------------- context for Claude runs

def _slug(text: str, limit: int = 60) -> str:
    text = re.sub(r"[^\w\- ]+", "", text, flags=re.U).strip().replace(" ", "-")
    return (text[:limit] or "item").lower()


def materialize_context(store: ClaudeStore, project_id: int, target_root: Path) -> Path | None:
    """A folder with the project's Claude material as plain files, refreshed when the material
    changes. Runs get it through --add-dir, so Claude can read old chats, docs and designs."""
    rows = store.db.all("SELECT id, kind, title, url, imported_at, meta, claude_project FROM claude_items "
                        "WHERE project_id = ? ORDER BY kind, COALESCE(updated_at, imported_at)", (project_id,))
    if not rows:
        return None
    stamp = f"{len(rows)}:{max(r['imported_at'] or '' for r in rows)}:{sum(r['id'] for r in rows)}"
    folder = target_root / str(project_id)
    marker = folder / ".stamp"
    if marker.is_file() and marker.read_text() == stamp:
        return folder
    tmp = target_root / f".{project_id}.tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    index = ["# " + tr("Material from claude.ai for the project"), "",
             tr("Copies to read: chats, documents, notes, designs and artifacts. The originals are in Claude, see the links."), ""]
    for row in rows:
        kind, item_id = row["kind"], row["id"]
        name = f"{item_id}-{_slug(row['title'])}"
        src = store.folder(item_id)
        if kind == "chat":
            raw = store.read_text(item_id, "chat.json") or "{}"
            lines = [f"# {row['title']}", "", tr("Chat from Claude: {url}", url=row['url'] or ''), ""]
            for message in json.loads(raw).get("messages", []):
                who = tr("User") if message.get("role") == "user" else "Claude"
                lines += [f"## {who} · {message.get('ts') or ''}", "", message.get("text") or ""]
                for art in message.get("artifacts") or []:
                    lines.append(tr("[artifact: {title}, see artifacts/]", title=art.get('title')))
                lines.append("")
            rel = f"chats/{name}.md"
            (tmp / "chats").mkdir(exist_ok=True)
            (tmp / rel).write_text("\n".join(lines), encoding="utf-8")
        elif src.is_dir():
            sub = {"design": "designs", "artifact": "artifacts", "knowledge": "files"}.get(kind, "docs")
            dest = tmp / sub / name
            shutil.copytree(src, dest)
            rel = f"{sub}/{name}/"
        else:
            continue
        index.append(f"- [{tr(CLAUDE_KIND_LABEL.get(kind, kind))}] {row['title']} → {rel}")
    (tmp / "README.md").write_text("\n".join(index) + "\n", encoding="utf-8")
    (tmp / ".stamp").write_text(stamp)
    shutil.rmtree(folder, ignore_errors=True)
    tmp.rename(folder)
    return folder


CLAUDE_KIND_LABEL = {"chat": "chat", "doc": "document", "notes": "notes", "design": "design", "artifact": "artifact",
                     "knowledge": "project file", "instructions": "project instructions"}  # tr() on use
