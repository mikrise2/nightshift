"""Pictures of a project for the Artifacts tab: schemes, screenshots, illustrations, mockups — not code.

Images are taken from the repository (tracked and new files), minus what is clearly not a picture anyone
looks at: build output, platform icon sets, engine caches, dependencies. They are grouped by folder; the
project's artifacts_dir comes first, then folders whose names suggest schemes and screens.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from . import gitops

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".avif", ".bmp"}
SKIP_PARTS = {
    "node_modules", ".git", "build", "dist", "out", ".dart_tool", ".godot", ".import", ".tools", "addons", "vendor",
    "Pods", ".venv", "venv", "__pycache__", "export", "coverage", ".next", ".cache", "target", "DerivedData",
}
SKIP_PREFIXES = (
    "android/app/src/main/res/", "ios/Runner/Assets.xcassets/", "macos/Runner/Assets.xcassets/", "web/icons/",
    "windows/runner/resources/", "linux/", "client/android/app/src/main/res/", "client/ios/Runner/Assets.xcassets/",
    "client/macos/Runner/Assets.xcassets/", "client/web/icons/", "client/windows/runner/resources/",
)
INTERESTING = ("doc", "design", "shot", "screen", "diagram", "schem", "art", "mock", "preview", "illustr", "image",
               "img", "media", "figure", "picture", "card")
MAX_IMAGES = 3000


def _skipped(path: str) -> bool:
    parts = path.split("/")
    if any(p in SKIP_PARTS for p in parts[:-1]) or path.startswith(SKIP_PREFIXES):
        return True
    name = parts[-1].lower()
    return name.startswith(("favicon", "apple-touch-icon")) or name.endswith(".9.png")


def list_images(root: Path) -> list[str]:
    if gitops.is_repo(root):
        res = gitops.git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard", timeout=60)
        candidates = [p for p in res.stdout.split("\0") if p]
    else:
        candidates = []
        for folder, dirs, names in os.walk(root):
            dirs[:] = [d for d in dirs if d not in SKIP_PARTS and not d.startswith(".")]
            for name in names:
                candidates.append(str(Path(folder, name).relative_to(root)).replace(os.sep, "/"))
            if len(candidates) > 50_000:
                break
    out = []
    for path in candidates:
        if Path(path).suffix.lower() in IMAGE_EXT and not _skipped(path):
            out.append(path)
            if len(out) >= MAX_IMAGES:
                break
    return out


def image_sizes(root: str | Path) -> list[list]:
    """[[path, size]] of the project's pictures (the agent sends this for a device's copy)."""
    root = Path(root)
    if not root.is_dir():
        return []
    out = []
    for path in list_images(root):
        try:
            out.append([path, (root / path).stat().st_size])
        except OSError:
            continue
    return out


def scan(root: str | Path, artifacts_dir: str = "", from_tasks: dict[str, dict] | None = None) -> dict[str, Any]:
    """{"groups": [{"dir", "items": [{"path", "size", "task"?}]}], "recent": [...], "total"}"""
    return group(image_sizes(root), artifacts_dir, from_tasks)


def group(images: list, artifacts_dir: str = "", from_tasks: dict[str, dict] | None = None) -> dict[str, Any]:
    from_tasks = from_tasks or {}
    groups: dict[str, list[dict]] = {}
    for entry in images[:MAX_IMAGES]:
        path, size = str(entry[0]), entry[1]
        item: dict[str, Any] = {"path": path, "size": size}
        if path in from_tasks:
            item["task"] = from_tasks[path]
        groups.setdefault(path.rsplit("/", 1)[0] if "/" in path else "", []).append(item)
    preferred = artifacts_dir.strip().strip("/")

    def rank(folder: str) -> tuple:
        low = folder.lower()
        return (not (preferred and (folder == preferred or folder.startswith(preferred + "/"))),
                not any(word in low for word in INTERESTING), -len(groups[folder]), folder)

    ordered = [{"dir": folder, "items": sorted(groups[folder], key=lambda i: i["path"])} for folder in sorted(groups, key=rank)]
    recent = sorted((i for items in groups.values() for i in items if "task" in i),
                    key=lambda i: i["task"].get("at") or "", reverse=True)[:40]
    return {"groups": ordered, "recent": recent, "total": sum(len(v) for v in groups.values())}
