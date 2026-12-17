"""Local facet migration."""
import json
import os
import sqlite3
import tempfile
from contextlib import closing
from hashlib import sha256
from collections import Counter
from pathlib import Path

from core.backfill import _digest
from core.db import ScoutDatabase
from core.facets import classify, FORMATS, ENTITIES
from core.frontmatter import parse_markdown_document, update_frontmatter_preserving_unknown
from core.logging_utils import utc_now_iso
from core.tags_sync import TagSyncService, normalize_tag_name
from core.writer import vault_write_lock


def _replace(path, original, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        f.write(data)
    try:
        os.chmod(tmp, path.stat().st_mode & 0o777)
        if path.resolve() != path or path.read_bytes() != original:
            raise ValueError("concurrent edit")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def _path(cfg, rel):
    path = cfg.vault_root / rel
    if path.resolve() != path or not path.is_relative_to(cfg.clippings_dir) or path.suffix != ".md":
        raise ValueError("unsafe clipping path")
    return path


def _plan(conn, cfg, article, rows, scores):
    aid = article["id"]
    path = _path(cfg, article["relative_path"])
    raw = path.read_bytes()
    text = raw.decode()
    if _digest(text) != article["content_hash"]:
        raise ValueError("unsynced")
    parsed = parse_markdown_document(text)
    tags = parsed.fields.get("tags")
    if not parsed.frontmatter_valid or not isinstance(tags, list):
        raise ValueError("metadata")
    sources = dict(conn.execute(
        "SELECT name,source FROM article_tags JOIN tags ON tag_id=id WHERE article_id=? AND suppressed=0", (aid,)))
    blocked = {r[0] for r in conn.execute(
        "SELECT name FROM article_tags JOIN tags ON tag_id=id WHERE article_id=? AND suppressed=1", (aid,))}
    preserved = [t for t in tags if normalize_tag_name(t) == "clippings"
                 or sources.get(normalize_tag_name(t)) != "agent_auto"]
    keep = {normalize_tag_name(t) for t in preserved}
    names, reasons = classify(article["title"], article["summary"] or "", parsed.body, rows, scores)
    auto = [n for n in names if n not in blocked | keep
            and not (n in FORMATS and keep.intersection(FORMATS))
            and not (n == "其他" and keep - set(FORMATS + ENTITIES + ["clippings"]))]
    target = preserved + auto
    updated = update_frontmatter_preserving_unknown(text, {"tags": target}) if target != tags else text
    checked = parse_markdown_document(updated)
    if (not checked.frontmatter_valid or checked.body != parsed.body
            or checked.fields != {**parsed.fields, "tags": target}):
        raise ValueError("validation")
    return raw, updated, checked.fields, auto, reasons


def _link_digest(conn, aid):
    links = [tuple(r) for r in conn.execute(
        "SELECT * FROM article_tags WHERE article_id=? ORDER BY tag_id", (aid,))]
    return sha256(json.dumps(links).encode()).hexdigest()


def run(cfg, backup=None, scores=None):
    """Preview by default. A fresh backup directory enables a single locked batch."""
    db = ScoutDatabase(cfg.db_path)
    service = TagSyncService(db)
    counts = Counter()
    now = utc_now_iso()
    changes = {}
    if backup:
        if backup.resolve().is_relative_to(cfg.vault_root):
            raise ValueError("backup inside vault")
        backup.mkdir(mode=0o700, parents=True)
    with vault_write_lock(cfg.clippings_dir), db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE" if backup else "BEGIN")
        if backup:
            with closing(sqlite3.connect(cfg.db_path.as_uri()+"?mode=ro", uri=True)) as src, closing(sqlite3.connect(backup/"before.db")) as dest:
                src.backup(dest)
                if dest.execute("pragma integrity_check").fetchone()[0] != "ok":
                    raise ValueError("backup")
            conn.execute("INSERT INTO taxonomy_versions(version,action,summary,created_at_utc) VALUES(?,?,?,?)",
                         (service.current_taxonomy_version(conn)+1, "facets", "多维标签", now))
        rows = conn.execute("SELECT name,aliases_json FROM tags WHERE status='active' AND kind!='system'").fetchall()
        for a in conn.execute("SELECT * FROM articles WHERE status!='pending_retry' ORDER BY id").fetchall():
            aid = a["id"]
            counts["total"] += 1
            try:
                raw, updated, fields, auto, reasons = _plan(conn, cfg, a, rows, (scores or {}).get(aid))
            except (OSError, ValueError) as exc:
                counts["skip:" + (str(exc) if type(exc) is ValueError else type(exc).__name__)] += 1
                continue
            if not set(fields["tags"]) - set(FORMATS + ENTITIES + ["clippings", "其他"]):
                counts["no_topic"] += 1
            if updated.encode() == raw:
                counts["unchanged"] += 1
                continue
            counts["changed"] += 1
            if not backup:
                continue
            key = str(len(changes))
            (backup/key).write_bytes(raw)
            conn.execute("""DELETE FROM article_tags WHERE article_id=? AND source='agent_auto'
                         AND suppressed=0 AND tag_id IN (SELECT id FROM tags WHERE kind!='system')""", (aid,))
            for tag in auto:
                service.assign_article_tags(conn, aid, [tag], now, rationale=reasons[tag])
            service.sync_from_frontmatter(conn, aid, fields["tags"], now)
            changes[aid] = [key, a["relative_path"], _digest(updated), _link_digest(conn, aid)]
            conn.execute("UPDATE articles SET frontmatter_snapshot_json=?, content_hash=? WHERE id=?",
                         (json.dumps(fields, ensure_ascii=False), _digest(updated), aid))
            (backup/(key+".new")).write_bytes(updated.encode())
        if backup:
            manifest = dict(db=str(cfg.db_path), vault=str(cfg.vault_root), changes=changes,
                            version=service.current_taxonomy_version(conn))
            (backup/"manifest.json").write_text(json.dumps(manifest))
            conn.execute("UPDATE taxonomy_versions SET affected_articles_json=? WHERE version=?",
                         (json.dumps(list(changes)), manifest["version"]))
            for key, rel, _, _ in changes.values():
                _replace(_path(cfg, rel), (backup/key).read_bytes(), (backup/(key+".new")).read_bytes())
    return counts


def rollback(cfg, backup):
    """Restore only affected tags and snapshots. Refuse subsequent edits."""
    info = json.loads((backup/"manifest.json").read_text())
    if info["db"] != str(cfg.db_path) or info["vault"] != str(cfg.vault_root):
        raise ValueError("wrong vault")
    db = ScoutDatabase(cfg.db_path)
    with vault_write_lock(cfg.clippings_dir), db.connect() as conn:
        conn.execute("ATTACH DATABASE ? AS old", ((backup/"before.db").as_uri()+"?mode=ro",))
        conn.execute("BEGIN IMMEDIATE")
        version = info["version"]
        current = TagSyncService(db).current_taxonomy_version(conn)
        if current not in (version, version-1):
            raise ValueError("taxonomy changed")
        pending = []
        for aid, (key, rel, digest, links) in info["changes"].items():
            if current == version and _link_digest(conn, aid) != links:
                raise ValueError("tags changed")
            path = _path(cfg, rel)
            raw = path.read_bytes()
            prior = (backup/key).read_bytes()
            if raw != prior and raw != (backup/(key+".new")).read_bytes():
                raise ValueError("file changed")
            expected = digest if current == version else _digest(prior.decode())
            row = conn.execute("SELECT content_hash,relative_path FROM articles WHERE id=?", (aid,)).fetchone()
            if not row or tuple(row) != (expected, rel):
                raise ValueError("index changed")
            if raw != prior:
                pending.append((path, raw, prior))
            if current == version:
                conn.execute("DELETE FROM article_tags WHERE article_id=?", (aid,))
                conn.execute("INSERT INTO article_tags SELECT * FROM old.article_tags WHERE article_id=?", (aid,))
                cols = "content_hash,frontmatter_snapshot_json,last_synced_tags_json,updated_at_utc"
                conn.execute(f"UPDATE articles SET ({cols})=(SELECT {cols} FROM old.articles WHERE id=?) WHERE id=?",
                             (aid, aid))
        for args in pending:
            _replace(*args)
        if current == version:
            conn.execute("UPDATE taxonomy_versions SET rolled_back_by_version=? WHERE version=?", (version+1, version))
            conn.execute("INSERT INTO taxonomy_versions(version,action,summary,created_at_utc) VALUES(?,?,?,?)",
                         (version+1, "rollback", "恢复多维标签前快照", utc_now_iso()))
