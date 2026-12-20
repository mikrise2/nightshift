"""Files attached to session messages: photos, PDFs, documents.

A file is uploaded first (it waits in uploads/pending/<token>/), then attached when the message is sent:
it moves to uploads/task-<id>/<n>/ and the message gets a block with the absolute paths, so Claude opens
them with its Read tool (photos and PDFs it reads itself). Word, Excel and PowerPoint files also get a
plain-text copy next to them, because Claude cannot read those formats directly.
"""
from __future__ import annotations

import csv
import io
import json
import re
import secrets
import shutil
import time
import unicodedata
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from .i18n import tr

UPLOAD_LIMIT = 25 * 1024 * 1024
MAX_FILES = 10
PENDING_TTL = 24 * 3600
XML_LIMIT = 50 * 1024 * 1024        # an Office file's XML part larger than this is not unpacked (zip bombs)
TEXT_COPY_LIMIT = 2 * 1024 * 1024

IMAGE = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
PDF = {".pdf"}
OFFICE = {".docx": "Word document", ".xlsx": "Excel spreadsheet", ".pptx": "PowerPoint presentation"}  # tr() on use
TEXT = {".txt", ".md", ".csv", ".tsv", ".json", ".log", ".yaml", ".yml", ".xml", ".html", ".py", ".js", ".ts",
        ".dart", ".kt", ".java", ".swift", ".sql", ".sh", ".toml", ".ini", ".cfg", ".srt"}
TOKEN_RE = re.compile(r"^[0-9a-f]{16}$")
BLOCK_HEAD = "[Attachments: files on the server, open them with the Read tool]"  # tr() on use


class UploadError(ValueError):
    pass


def safe_name(name: str) -> str:
    name = unicodedata.normalize("NFC", (name or "").replace("\\", "/").rsplit("/", 1)[-1]).strip()
    name = re.sub(r"[^\w .()\-+@]", "_", name, flags=re.UNICODE).strip(" .")
    if not name:
        return "file"
    stem, dot, ext = name.rpartition(".")
    if dot and len(ext) <= 10:
        return f"{stem[:100]}.{ext}"
    return name[:110]


def kind_of(name: str) -> str:
    ext = Path(name).suffix.lower()
    if ext in IMAGE:
        return "image"
    if ext in PDF:
        return "pdf"
    if ext in OFFICE:
        return "office"
    if ext in TEXT:
        return "text"
    if ext in (".heic", ".heif"):
        return "heic"
    return "other"


def _fmt_size(n: int) -> str:
    if n >= 1024 * 1024:
        return tr("{n} MB", n=f"{n / 1024 / 1024:.1f}")
    return tr("{n} KB", n=max(1, round(n / 1024)))


# ------------------------------------------------------------------ text copies of Office files
def _xml(zf: zipfile.ZipFile, name: str) -> ElementTree.Element | None:
    try:
        info = zf.getinfo(name)
    except KeyError:
        return None
    if info.file_size > XML_LIMIT:
        raise UploadError(tr("the file is too big to get the text out of it"))
    return ElementTree.fromstring(zf.read(info))


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def docx_text(path: Path) -> str:
    with zipfile.ZipFile(path) as zf:
        root = _xml(zf, "word/document.xml")
    if root is None:
        return ""
    lines = []
    for p in root.iter():
        if _local(p.tag) != "p":
            continue
        parts = []
        for node in p.iter():
            name = _local(node.tag)
            if name == "t" and node.text:
                parts.append(node.text)
            elif name == "tab":
                parts.append("\t")
            elif name in ("br", "cr"):
                parts.append("\n")
        lines.append("".join(parts))
    return "\n".join(lines).strip()


def _col_index(ref: str) -> int:
    letters = re.match(r"[A-Z]+", ref or "")
    n = 0
    for ch in letters.group(0) if letters else "A":
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def xlsx_text(path: Path, max_rows: int = 5000) -> str:
    with zipfile.ZipFile(path) as zf:
        shared_root = _xml(zf, "xl/sharedStrings.xml")
        shared = []
        if shared_root is not None:
            for si in shared_root:
                shared.append("".join(t.text or "" for t in si.iter() if _local(t.tag) == "t"))
        workbook = _xml(zf, "xl/workbook.xml")
        rels = _xml(zf, "xl/_rels/workbook.xml.rels")
        targets = {}
        if rels is not None:
            for rel in rels:
                targets[rel.get("Id")] = rel.get("Target", "")
        sheets = []
        if workbook is not None:
            for node in workbook.iter():
                if _local(node.tag) == "sheet":
                    rid = next((v for k, v in node.attrib.items() if k.endswith("}id")), None)
                    target = targets.get(rid, "")
                    target = target.lstrip("/")
                    if not target.startswith("xl/"):
                        target = "xl/" + target
                    sheets.append((node.get("name") or tr("Sheet"), target))
        out = []
        for name, target in sheets:
            root = _xml(zf, target)
            if root is None:
                continue
            buf = io.StringIO()
            writer = csv.writer(buf)
            count = 0
            for row in root.iter():
                if _local(row.tag) != "row":
                    continue
                cells: dict[int, str] = {}
                for c in row:
                    if _local(c.tag) != "c":
                        continue
                    kind = c.get("t")
                    value = ""
                    if kind == "inlineStr":
                        value = "".join(t.text or "" for t in c.iter() if _local(t.tag) == "t")
                    else:
                        v = next((x for x in c if _local(x.tag) == "v"), None)
                        value = v.text or "" if v is not None else ""
                        if kind == "s" and value.isdigit() and int(value) < len(shared):
                            value = shared[int(value)]
                    cells[_col_index(c.get("r", ""))] = value
                if cells:
                    writer.writerow([cells.get(i, "") for i in range(max(cells) + 1)])
                count += 1
                if count >= max_rows:
                    writer.writerow([tr("… more rows are not shown (over {n})", n=max_rows)])
                    break
            out.append(f"## {name}\n{buf.getvalue().strip()}")
    return "\n\n".join(out).strip()


def pptx_text(path: Path) -> str:
    with zipfile.ZipFile(path) as zf:
        names = sorted((n for n in zf.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)),
                       key=lambda n: int(re.search(r"(\d+)\.xml$", n).group(1)))
        out = []
        for i, name in enumerate(names, 1):
            root = _xml(zf, name)
            if root is None:
                continue
            texts = [t.text for t in root.iter() if _local(t.tag) == "t" and t.text]
            out.append("## " + tr("Slide {n}", n=i) + "\n" + "\n".join(texts))
    return "\n\n".join(out).strip()


def office_text(path: Path) -> str:
    ext = path.suffix.lower()
    try:
        if ext == ".docx":
            return docx_text(path)
        if ext == ".xlsx":
            return xlsx_text(path)
        if ext == ".pptx":
            return pptx_text(path)
    except (zipfile.BadZipFile, ElementTree.ParseError, KeyError, ValueError, OSError):
        return ""
    return ""


# ------------------------------------------------------------------ storage
class Uploads:
    def __init__(self, data_dir: Path):
        self.root = Path(data_dir) / "uploads"
        self.pending = self.root / "pending"

    def task_dir(self, task_id: int) -> Path:
        return self.root / f"task-{int(task_id)}"

    async def save(self, name: str, chunks) -> dict[str, Any]:
        """Stream an upload to uploads/pending/<token>/<name>."""
        token = secrets.token_hex(8)
        folder = self.pending / token
        folder.mkdir(parents=True, exist_ok=True)
        filename = safe_name(name)
        target = folder / filename
        size = 0
        try:
            with target.open("wb") as fh:
                async for chunk in chunks:
                    size += len(chunk)
                    if size > UPLOAD_LIMIT:
                        raise UploadError(tr("The file is bigger than {n} MB", n=UPLOAD_LIMIT // 1024 // 1024))
                    fh.write(chunk)
            if size == 0:
                raise UploadError(tr("Empty file"))
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        meta = {"name": filename, "size": size, "kind": kind_of(filename), "at": time.time()}
        (folder / ".meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        return {"id": token, **meta, "url": f"/api/uploads/file/pending/{token}/{filename}"}

    def discard(self, token: str) -> None:
        if TOKEN_RE.match(token or ""):
            shutil.rmtree(self.pending / token, ignore_errors=True)

    def attach(self, task_id: int, tokens: list[str]) -> list[dict[str, Any]]:
        """Move uploaded files to the task's folder; returns what Claude needs to know about them."""
        tokens = [t for t in dict.fromkeys(tokens or []) if TOKEN_RE.match(t or "")]
        if not tokens:
            return []
        if len(tokens) > MAX_FILES:
            raise UploadError(tr("No more than {n} files in one message", n=MAX_FILES))
        base = self.task_dir(task_id)
        base.mkdir(parents=True, exist_ok=True)
        existing = [int(p.name) for p in base.iterdir() if p.is_dir() and p.name.isdigit()]
        folder = base / str(max(existing, default=0) + 1)
        folder.mkdir()
        attached = []
        for token in tokens:
            src = self.pending / token
            meta_path = src / ".meta.json"
            if not meta_path.is_file():
                raise UploadError(tr("Attachment not found: upload the file again"))
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            name = meta["name"]
            dest = folder / name
            n = 1
            while dest.exists():
                stem, dot, ext = name.rpartition(".")
                dest = folder / (f"{stem} ({n}).{ext}" if dot else f"{name} ({n})")
                n += 1
            shutil.move(str(src / name), dest)
            shutil.rmtree(src, ignore_errors=True)
            item = {"name": dest.name, "path": str(dest.resolve()), "size": meta["size"], "kind": meta["kind"]}
            if meta["kind"] == "office":
                text = office_text(dest)
                if text:
                    copy = dest.with_name(dest.name + ".txt")
                    copy.write_text(text[:TEXT_COPY_LIMIT], encoding="utf-8")
                    item["text_copy"] = str(copy.resolve())
            attached.append(item)
        return attached

    @staticmethod
    def block(files: list[dict[str, Any]]) -> str:
        if not files:
            return ""
        labels = {"image": tr("photo"), "pdf": "PDF", "text": tr("text"),
                  "heic": tr("HEIC photo: Claude can't open it, a JPEG is needed"), "other": tr("file")}
        lines = [tr(BLOCK_HEAD)]
        for f in files:
            ext = Path(f["name"]).suffix.lower()
            label = tr(OFFICE[ext]) if ext in OFFICE else labels.get(f["kind"], tr("file"))
            extra = tr("; text: {path}", path=f["text_copy"]) if f.get("text_copy") else ""
            lines.append(f"- {f['path']} ({label}, {_fmt_size(int(f['size']))}{extra})")
        return "\n".join(lines)

    def resolve(self, rel: str) -> Path | None:
        """A stored file by its path under uploads/ (pending or attached), never outside."""
        root = self.root.resolve()
        target = (root / (rel or "").replace("\\", "/").lstrip("/")).resolve()
        if root not in target.parents or not target.is_file() or target.name == ".meta.json":
            return None
        return target

    def prune(self) -> int:
        """Uploads never sent with a message are removed after a day."""
        removed = 0
        if not self.pending.is_dir():
            return 0
        cutoff = time.time() - PENDING_TTL
        for folder in self.pending.iterdir():
            try:
                if folder.is_dir() and folder.stat().st_mtime < cutoff:
                    shutil.rmtree(folder, ignore_errors=True)
                    removed += 1
            except OSError:
                continue
        return removed
