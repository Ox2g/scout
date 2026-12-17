"""Fill missing clipping fields while the scanner holds the vault write lock."""

import hashlib
import json
import os
import sqlite3
import stat
import tempfile
from pathlib import Path

from core.extractor import generate_grounded_chinese_summary
from core.frontmatter import ParsedMarkdown, parse_markdown_document, update_frontmatter_preserving_unknown
from core.tags_sync import TagSyncService


def _digest(text: str) -> str:
    # Scanner and deletion checks read Markdown in universal-newline mode.
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _write_missing(path: Path, expected: str, updates: dict) -> tuple[dict, str]:
    original = path.read_bytes()
    text = original.decode("utf-8")
    if _digest(text) != expected:
        raise ValueError("article changed during scan")
    updated = update_frontmatter_preserving_unknown(text, updates)
    checked = parse_markdown_document(updated)
    if not checked.frontmatter_valid or any(checked.fields.get(k) != v for k, v in updates.items()):
        raise ValueError("cannot verify generated frontmatter")
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".scout-", delete=False) as tmp:
        staged = Path(tmp.name)
    try:
        staged.write_bytes(updated.encode("utf-8"))
        os.chmod(staged, stat.S_IMODE(path.stat().st_mode))
        if path.is_symlink() or path.resolve() != path or path.read_bytes() != original:
            raise ValueError("article changed during scan")
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)
    return checked.fields, _digest(updated)


def fill_missing(conn: sqlite3.Connection, tags: TagSyncService, article_id: str, path: Path,
                 parsed: ParsedMarkdown, now: str) -> tuple[bool, bool]:
    """Return whether Markdown changed and whether to recommend after commit."""
    if not parsed.frontmatter_valid or not parsed.body.strip():
        return False, False
    row = conn.execute("SELECT * FROM articles WHERE id=?", (article_id,)).fetchone()
    updates = {}
    summary = row["summary"]
    if not summary:
        summary = generate_grounded_chinese_summary(row["title"], parsed.body)
        updates["summary"] = summary
    links = conn.execute(
        """SELECT t.name, a.suppressed FROM article_tags a JOIN tags t ON t.id=a.tag_id
           WHERE a.article_id=? AND t.status='active' AND t.kind!='system'""", (article_id,)
    ).fetchall()
    if not any(not link["suppressed"] for link in links):
        removed = {link["name"] for link in links}
        classification = tags.classify_article(title=row["title"], summary=summary, body=parsed.body)
        candidates = classification.tags
        chosen = [name for name in (candidates or ["其他"]) if name not in removed
                  and not (removed and name == "其他")]
        if chosen:
            updates["tags"] = ["clippings", *chosen]
    if updates:
        fields, digest = _write_missing(path, row["content_hash"], updates)
        if "tags" in updates:
            for name in chosen:
                tags.assign_article_tags(conn, article_id, [name], now, rationale=classification.rationale[name])
            tags.sync_from_frontmatter(conn, article_id, updates["tags"], now)
        conn.execute(
            """UPDATE articles SET summary=?, summary_version=summary_version+?,
               frontmatter_snapshot_json=?, content_hash=? WHERE id=?""",
            (summary, int("summary" in updates), json.dumps(fields, ensure_ascii=False), digest, article_id),
        )
    current = conn.execute(
        "SELECT tier, is_manual_override, summary_version FROM recommendations WHERE article_id=? AND is_current=1",
        (article_id,),
    ).fetchone()
    recommend = current is None or (not current["is_manual_override"] and (
        bool(updates) or current["tier"] == "待总结" or current["summary_version"] != row["summary_version"]
    ))
    return bool(updates), recommend
