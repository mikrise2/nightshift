"""Safe browsing and previewing of files inside a project folder.

The Nightshift agent ships this module too: for a project that lives on a device it answers the same
questions (a folder's listing, a preview, a file's bytes) about its own copy. Stdlib only."""
from __future__ import annotations

import mimetypes
from pathlib import Path
from typing import Any

from .i18n import tr

HIDDEN = {".git"}
TEXT_LIMIT = 1_000_000
LIST_LIMIT = 3000
RAW_LIMIT = 15 * 1024 * 1024   # the most a device sends of one file (the server is short of memory)

IMAGE_TYPES = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
    ".webp": "image/webp", ".svg": "image/svg+xml", ".ico": "image/x-icon", ".bmp": "image/bmp",
    ".avif": "image/avif",
}
MARKDOWN = {".md", ".markdown", ".mdx"}
HTML = {".html", ".htm"}
PDF = {".pdf"}


class PathError(ValueError):
    pass


def resolve_inside(root: str | Path, rel: str | None) -> Path:
    base = Path(root).resolve()
    rel = (rel or "").replace("\\", "/").strip("/")
    target = (base / rel).resolve() if rel else base
    if target != base and base not in target.parents:
        raise PathError(tr("The path leads outside the project"))
    if any(part in HIDDEN for part in target.relative_to(base).parts):
        raise PathError(tr("Git's own files are not shown"))
    return target


def list_dir(root: str | Path, rel: str | None) -> dict[str, Any]:
    base = Path(root).resolve()
    target = resolve_inside(base, rel)
    if not target.is_dir():
        raise PathError(tr("This is not a folder"))
    entries = []
    for child in target.iterdir():
        if child.name in HIDDEN:
            continue
        try:
            st = child.stat()
        except OSError:
            continue
        entries.append({
            "name": child.name,
            "path": child.relative_to(base).as_posix(),
            "dir": child.is_dir(),
            "size": None if child.is_dir() else st.st_size,
            "mtime": st.st_mtime,
        })
        if len(entries) >= LIST_LIMIT:
            break
    entries.sort(key=lambda e: (not e["dir"], e["name"].lower()))
    rel_path = target.relative_to(base).as_posix() if target != base else ""
    parent = None if target == base else (target.parent.relative_to(base).as_posix() if target.parent != base else "")
    return {"path": rel_path, "parent": parent, "entries": entries, "truncated": len(entries) >= LIST_LIMIT}


def guess_type(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in IMAGE_TYPES:
        return IMAGE_TYPES[ext]
    mime, _ = mimetypes.guess_type(path.name)
    return mime or "application/octet-stream"


def preview(root: str | Path, rel: str) -> dict[str, Any]:
    target = resolve_inside(root, rel)
    if not target.is_file():
        raise PathError(tr("File not found"))
    st = target.stat()
    ext = target.suffix.lower()
    info: dict[str, Any] = {
        "path": target.relative_to(Path(root).resolve()).as_posix(),
        "name": target.name,
        "size": st.st_size,
        "mtime": st.st_mtime,
        "mime": guess_type(target),
    }
    if ext in IMAGE_TYPES:
        info["kind"] = "image"
        return info
    if ext in PDF:
        info["kind"] = "pdf"
        return info
    with target.open("rb") as fh:
        head = fh.read(TEXT_LIMIT + 1)
    if b"\0" in head[:8192]:
        info["kind"] = "binary"
        return info
    text = head[:TEXT_LIMIT].decode("utf-8", errors="replace")
    info["truncated"] = len(head) > TEXT_LIMIT
    info["text"] = text
    info["kind"] = "markdown" if ext in MARKDOWN else "html" if ext in HTML else "text"
    return info


def read_raw(root: str | Path, rel: str, limit: int = RAW_LIMIT) -> tuple[bytes, str]:
    """A file's bytes and type, for a device's copy of a project; refuses files over the limit."""
    target = resolve_inside(root, rel)
    if not target.is_file():
        raise PathError(tr("File not found"))
    if target.stat().st_size > limit:
        raise PathError(tr("The file is bigger than {size} MB: open it on the device", size=limit // (1024 * 1024)))
    return target.read_bytes(), guess_type(target)


def existing(root: str | Path, paths: list[str]) -> list[str]:
    """Which of the paths are files in the folder."""
    out = []
    for rel in paths[:5000]:
        try:
            if resolve_inside(root, rel).is_file():
                out.append(rel)
        except (PathError, OSError, ValueError):
            continue
    return out
