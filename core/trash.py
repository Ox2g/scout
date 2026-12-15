"""Manage only files recorded by this vault's Scout index."""

import hashlib
import json
import os
import re
import shutil
from contextlib import ExitStack, suppress
from pathlib import Path

from core.logging_utils import utc_now_iso
from core.writer import vault_write_lock


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def remember(conn, vault, batch, row, sources):
    paths = [p.relative_to(vault) for p in sources]
    manifest = {str(p): _digest(batch / p) for p in paths}
    tags = conn.execute("SELECT * FROM article_tags WHERE article_id=?", (row["id"],))
    conn.execute("INSERT INTO scout_trash (id,vault,deleted_at,article,tags,files) VALUES (?,?,?,?,?,?)",
                 (batch.name, str(vault.resolve()), utc_now_iso(), json.dumps(dict(row)),
                  json.dumps([dict(tag) for tag in tags]), json.dumps(manifest)))


def entries(db, vault):
    with db.connect() as conn:
        rows = conn.execute("SELECT * FROM scout_trash WHERE vault=? ORDER BY deleted_at DESC",
                            (str(vault.resolve()),))
        return [{"id": r["id"], "title": json.loads(r["article"])["title"],
                 "date": r["deleted_at"], "count": len(json.loads(r["files"])),
                 "path": json.loads(r["article"])["relative_path"]} for r in rows]


def _paths(vault, row, *, allow_missing=False):
    if not re.fullmatch(r"Scout-[0-9a-f]{32}", row["id"]):
        raise ValueError("无效回收目录")
    article = Path(json.loads(row["article"])["relative_path"])
    if article.parent != Path("Clippings") or article.suffix.lower() != ".md":
        raise ValueError("文章路径异常")
    batch = vault / ".trash" / row["id"]
    assets = article.parent / "_resources" / article.stem
    for name, digest in json.loads(row["files"]).items():
        rel = Path(name)
        if ".." in rel.parts or (rel != article and rel.parent != assets):
            raise ValueError("文件不在回收范围内")
        source = batch / rel
        if source.resolve() != source or source.is_symlink():
            raise ValueError("回收路径不安全")
        if allow_missing and not os.path.lexists(source):
            continue
        if not source.is_file() or _digest(source) != digest:
            raise ValueError("文件缺失或已变化")
        yield source, vault / rel


def _insert(conn, table, record):
    # Column names come exclusively from the local schema.
    columns = [r["name"] for r in conn.execute(f"PRAGMA table_info({table})") if r["name"] in record]
    marks = ",".join("?" for _ in columns)
    conn.execute(f"INSERT INTO {table} ({','.join(columns)}) VALUES ({marks})",
                 [record[c] for c in columns])


def purge(db, vault, ids):
    vault = vault.resolve()
    folder = vault / "Clippings"
    if (not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids)
            or len(set(ids)) != len(ids) or folder.is_symlink() or not folder.is_dir()):
        raise ValueError("无效的回收范围")
    with vault_write_lock(folder), db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        files = []
        for key in ids:
            row = conn.execute("SELECT * FROM scout_trash WHERE id=? AND vault=?", (key, str(vault))).fetchone()
            if row is None:
                raise ValueError("回收记录已变化")
            manifest = json.loads(row["files"])
            for source, dest in _paths(vault, row, allow_missing=True):
                files.append((source, manifest[str(dest.relative_to(vault))]))
        # Only unlink verified files. Missing files allow retry after interrupted cleanup.
        for source, digest in files:
            if source.resolve() != source or not source.is_file() or _digest(source) != digest:
                raise ValueError("回收文件已变化")
            source.unlink()
            _cleanup(source, vault / ".trash")
        conn.executemany("DELETE FROM scout_trash WHERE id=?", [(i,) for i in ids])


def _cleanup(source, trash):
    for parent in source.parents:
        if parent == trash:
            break
        with suppress(OSError):
            parent.rmdir()


def recover(db, vault, ids):
    vault = vault.resolve()
    folder = vault / "Clippings"
    if not isinstance(ids, list) or len(ids) != 1 or folder.is_symlink() or not folder.is_dir():
        raise ValueError("请选择一项恢复")
    with vault_write_lock(folder), ExitStack() as rollback:
        with db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM scout_trash WHERE id=? AND vault=?", (ids[0], str(vault))).fetchone()
            if row is None:
                raise ValueError("记录已变化")
            paths = list(_paths(vault, row))
            for source, dest in paths:
                if dest.resolve() != dest or os.path.lexists(dest):
                    raise ValueError("原位置已占用或不安全")
                dest.parent.mkdir(parents=True, exist_ok=True)
                with source.open("rb") as src, dest.open("xb") as out:
                    rollback.callback(dest.unlink, missing_ok=True)
                    shutil.copyfileobj(src, out)
            article = json.loads(row["article"])
            if any(str(dest.relative_to(vault)) == article["relative_path"] for _, dest in paths):
                _insert(conn, "articles", article)
                for tag in json.loads(row["tags"]):
                    _insert(conn, "article_tags", tag)
            conn.execute("DELETE FROM scout_trash WHERE id=?", (row["id"],))
        rollback.pop_all()
        for source, dest in paths:
            if _digest(source) == _digest(dest):
                source.unlink()
                _cleanup(source, vault / ".trash")
