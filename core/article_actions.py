"""Explicit desktop actions on a snapshot of the selected records."""

import hashlib
import os
import sqlite3
import unicodedata
import uuid
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import unquote

from core.db import ScoutDatabase
from core.trash import remember
from core.writer import vault_write_lock

IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".avif", ".svg", ".bmp", ".heic", ".tiff"}


def _private_images(vault: Path, article: Path) -> list[Path]:
    resources = article.parent / "_resources"
    folder = resources / article.stem
    if article.stem in {".", ".."} or resources.is_symlink() or folder.is_symlink():
        raise ValueError("图片目录不安全")
    if not folder.is_dir():
        return []
    images = [p for p in folder.iterdir() if p.suffix.lower() in IMAGE_TYPES
              and not p.is_symlink() and p.is_file()]
    if not images:
        return []

    # A short Obsidian embed can reference an image from anywhere in the vault.
    def normalized(text: str) -> str:
        return unicodedata.normalize("NFC", text).casefold()

    def fail(error):
        raise error

    remaining = {normalized(p.name): p for p in images}
    for directory, dirs, names in os.walk(vault, onerror=fail):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for name in names:
            note = Path(directory) / name
            if note == article or note.suffix.lower() not in {".md", ".canvas", ".base"} or note.is_symlink():
                continue
            text = normalized(note.read_text(encoding="utf-8"))
            decoded = unquote(text)
            for key in list(remaining):
                if key in text or key in decoded:
                    del remaining[key]
            if not remaining:
                return []
    return list(remaining.values())


def _restore(source: Path, destination: Path) -> None:
    if not os.path.lexists(source):
        destination.rename(source)


def _verify_article(path: Path, expected: str) -> None:
    if path.is_symlink() or not path.is_file():
        raise ValueError("文章不可用，请重新扫描")
    digest = hashlib.sha256(path.read_text(encoding="utf-8").encode("utf-8")).hexdigest()
    if digest != expected:
        raise ValueError("文章已修改，请重新扫描")


def _trash(conn: sqlite3.Connection, vault: Path, row: sqlite3.Row, rollback: ExitStack) -> bool:
    relative = row["relative_path"]
    if row["status"] == "pending_retry" and relative == f"pending://{row['id']}":
        return False
    article = vault / relative
    if (article.parent != vault / "Clippings" or article.suffix.lower() != ".md"
            or Path(relative).is_absolute() or article.is_symlink()):
        raise ValueError("剪藏路径不安全")
    images = _private_images(vault, article)
    files = []
    if row["status"] == "offline_or_missing":
        if os.path.lexists(article):
            raise ValueError("文件已恢复，请重新扫描")
    else:
        _verify_article(article, row["content_hash"])
        files.append(article)
    trash = vault / ".trash"
    if trash.is_symlink():
        raise ValueError("回收站路径不安全")
    batch = trash / f"Scout-{uuid.uuid4().hex}"
    for source in files + images:
        destination = batch / source.relative_to(vault)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if source.is_symlink() or source.resolve() != source or destination.resolve() != destination:
            raise ValueError("路径已变化")
        source.rename(destination)
        rollback.callback(_restore, source, destination)
        if source == article:
            _verify_article(destination, row["content_hash"])
    if os.path.lexists(article):
        raise ValueError("文章已重新出现，请重新扫描")
    if files or images:
        remember(conn, vault, batch, row, files + images)
    return bool(files or images)


def apply_action(db: ScoutDatabase, vault: Path, action: str, targets: list[dict]) -> dict[str, int]:
    if not isinstance(targets, list) or not targets:
        raise ValueError("请选择文章")
    with ExitStack() as stack, ExitStack() as rollback:
        if action == "delete":
            folder = vault / "Clippings"
            if folder.is_symlink() or not folder.is_dir():
                raise ValueError("请在有效资料库中删除")
            stack.enter_context(vault_write_lock(folder))
        with db.connect() as conn:
            moved = _update(conn, vault, action, targets, rollback)
        rollback.pop_all()
        return {"moved": moved, "records_only": len(targets) - moved}


def _update(conn: sqlite3.Connection, vault: Path, action: str, targets: list[dict], rollback: ExitStack) -> int:
    moved = 0
    conn.execute("BEGIN IMMEDIATE")
    for target in targets:
        if not isinstance(target, dict) or not isinstance(target.get("id"), str):
            raise ValueError("无效的文章")
        row = conn.execute("SELECT * FROM articles WHERE id = ?", (target["id"],)).fetchone()
        if row is None or any(k not in target or target[k] != row[k]
                              for k in ("relative_path", "status", "content_hash", "attention_choice")):
            raise ValueError("文章已变化，请重新扫描")
        if action == "delete":
            moved += _trash(conn, vault, row, rollback)
            conn.execute("DELETE FROM articles WHERE id = ?", (row["id"],))
            continue
        if action == "restore":
            choice = None
        elif action == "ignore" and row["status"] != "indexed":
            choice = "ignore"
        elif (action == "original" and row["status"] == "needs_metadata"
              and not row["source_url"] and not row["conflict_details"]):
            choice = "original"
        else:
            raise ValueError("文章状态不适用")
        conn.execute("UPDATE articles SET attention_choice = ? WHERE id = ?", (choice, row["id"]))
    return moved
