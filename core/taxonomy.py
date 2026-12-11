"""Conversational taxonomy evolution, historical reclassification, and rollback (S08)."""

from __future__ import annotations

import json
import re
import sqlite3
import uuid
from pathlib import Path
from typing import Any

from core.db import ScoutDatabase
from core.frontmatter import (
    parse_markdown_document,
    update_frontmatter_preserving_unknown,
)
from core.logging_utils import ScoutLogger, utc_now_iso
from core.tags_sync import TagSyncService, normalize_tag_name


class TaxonomyService:
    """Manages category creation, merging, splitting, resumable reclassification, and rollback."""

    def __init__(
        self,
        db: ScoutDatabase,
        *,
        vault_root: Path | str | None = None,
        logger: ScoutLogger | None = None,
    ) -> None:
        self.db = db
        self.vault_root = Path(vault_root).resolve() if vault_root else None
        self.logger = logger
        self.tag_sync = TagSyncService(db)

    def _next_version(self, conn: sqlite3.Connection) -> int:
        row = conn.execute("SELECT COALESCE(MAX(version), 0) AS v FROM taxonomy_versions").fetchone()
        return int(row["v"]) + 1

    def _read_article_text_for_matching(self, art: sqlite3.Row) -> tuple[str, str]:
        """Summary-first matching; falls back to disk Markdown body when summary is short/missing."""
        title = art["title"] or ""
        summary = (art["summary"] or "").strip()
        if len(summary) >= 20:
            return title, summary
        if self.vault_root and art["relative_path"] and not art["relative_path"].startswith("pending://"):
            p = self.vault_root / art["relative_path"]
            if p.is_file():
                try:
                    parsed = parse_markdown_document(p.read_text(encoding="utf-8"))
                    return title, f"{summary}\n{parsed.body}"
                except OSError:
                    pass
        return title, summary

    def _score_tag_match(self, tag_row: sqlite3.Row, title: str, text: str) -> tuple[int, list[str]]:
        name = tag_row["name"]
        aliases = json.loads(tag_row["aliases_json"] or "[]")
        definition = tag_row["definition"] or ""

        cues: list[str] = [name] + [str(a) for a in aliases if str(a).strip()]
        for tok in re.split(r"[、，,。；;（）()\s/]+", definition):
            t = tok.strip()
            if len(t) >= 2 and t not in {"面向", "相关", "方法", "问题", "区别于"}:
                cues.append(t)

        title_low = title.lower()
        text_low = text.lower()
        score = 0
        hits: list[str] = []
        seen: set[str] = set()
        for cue in cues:
            c = cue.lower()
            if c in seen or len(c) < 2:
                continue
            seen.add(c)
            pts = 0
            if c in title_low:
                pts += 3
            if c in text_low:
                pts += 2
            if pts > 0:
                score += pts
                hits.append(cue)
        return score, hits

    def _sync_markdown_tags_preserving_manual(
        self,
        conn: sqlite3.Connection,
        article_id: str,
        now: str,
        *,
        removed_tag_names: set[str] | None = None,
    ) -> None:
        """Re-reads Markdown on disk (preserving manual edits & unknown fields) and writes back active tags."""
        if not self.vault_root:
            return
        art = conn.execute("SELECT relative_path FROM articles WHERE id = ?", (article_id,)).fetchone()
        if not art or art["relative_path"].startswith("pending://"):
            return
        md_path = self.vault_root / art["relative_path"]
        if not md_path.is_file():
            return
        try:
            original_bytes = md_path.read_bytes()
            raw_text = original_bytes.decode("utf-8")
            parsed = parse_markdown_document(raw_text)
            if not parsed.has_frontmatter or not parsed.frontmatter_valid:
                return
            # Import any newly added manual markdown tags (excluding tags intentionally removed by this operation)
            raw_tags = parsed.fields.get("tags")
            tag_values = raw_tags if isinstance(raw_tags, list) else ([raw_tags] if raw_tags else [])
            excluded = {normalize_tag_name(n).lower() for n in (removed_tag_names or set())}
            filtered_raw = [
                str(t)
                for t in tag_values
                if normalize_tag_name(str(t)).lower() not in excluded
            ]
            if filtered_raw:
                self.tag_sync.sync_from_frontmatter(conn, article_id, filtered_raw, now)

            active_tags = [
                r["name"]
                for r in conn.execute(
                    """
                    SELECT t.name, t.kind FROM article_tags at JOIN tags t ON t.id = at.tag_id
                    WHERE at.article_id = ? AND at.suppressed = 0 AND t.status = 'active'
                    ORDER BY CASE WHEN t.name = 'clippings' THEN 0 ELSE 1 END, t.name ASC
                    """,
                    (article_id,),
                ).fetchall()
            ]
            if "clippings" not in active_tags:
                active_tags.insert(0, "clippings")

            updated_text = update_frontmatter_preserving_unknown(raw_text, {"tags": active_tags})
            if updated_text != raw_text:
                tmp_path = md_path.with_name(f".{md_path.name}.{uuid.uuid4().hex[:6]}.tmp")
                try:
                    tmp_path.write_bytes(updated_text.encode("utf-8"))
                    if md_path.read_bytes() != original_bytes:
                        return
                    tmp_path.replace(md_path)
                finally:
                    tmp_path.unlink(missing_ok=True)
            conn.execute(
                "UPDATE articles SET last_synced_tags_json = ?, updated_at_utc = ? WHERE id = ?",
                (json.dumps(active_tags, ensure_ascii=False), now, article_id),
            )
        except (OSError, UnicodeError):
            return

    def create_category(
        self,
        *,
        name: str,
        definition: str,
        aliases: list[str] | None = None,
        examples: list[str] | None = None,
        boundary_note: str = "",
        kind: str = "topic",
    ) -> dict[str, Any]:
        clean_name = normalize_tag_name(name)
        if not clean_name:
            raise ValueError("category name cannot be empty")
        now = utc_now_iso()
        with self.db.connect() as conn:
            ver = self._next_version(conn)
            existing = conn.execute("SELECT * FROM tags WHERE LOWER(name) = LOWER(?)", (clean_name,)).fetchone()
            if existing is not None:
                tag_id = existing["id"]
                old_aliases = json.loads(existing["aliases_json"] or "[]")
                merged_aliases = sorted(set(old_aliases) | set(aliases or []))
                conn.execute(
                    """
                    UPDATE tags
                    SET definition = ?, aliases_json = ?, examples_json = ?, status = 'active',
                        taxonomy_version = ?, updated_at_utc = ?
                    WHERE id = ?
                    """,
                    (
                        definition,
                        json.dumps(merged_aliases, ensure_ascii=False),
                        json.dumps(examples or [], ensure_ascii=False),
                        ver,
                        now,
                        tag_id,
                    ),
                )
            else:
                tag_id = f"tag-{kind}-{uuid.uuid4().hex[:10]}"
                conn.execute(
                    """
                    INSERT INTO tags (id, name, kind, definition, aliases_json, examples_json, status, taxonomy_version, created_at_utc, updated_at_utc)
                    VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?, ?)
                    """,
                    (
                        tag_id,
                        clean_name,
                        kind,
                        definition,
                        json.dumps(aliases or [], ensure_ascii=False),
                        json.dumps(examples or [], ensure_ascii=False),
                        ver,
                        now,
                        now,
                    ),
                )

            diff = {
                "tag_id": tag_id,
                "name": clean_name,
                "definition": definition,
                "aliases": aliases or [],
                "boundary_note": boundary_note,
            }
            conn.execute(
                """
                INSERT INTO taxonomy_versions (version, action, summary, diff_json, affected_articles_json, created_at_utc)
                VALUES (?, 'create', ?, ?, '[]', ?)
                """,
                (ver, f"新增分类「{clean_name}」", json.dumps(diff, ensure_ascii=False), now),
            )

        return {"tag_id": tag_id, "name": clean_name, "taxonomy_version": ver}

    def preview_reclassify(self, *, target_tag_name: str, min_score: int = 3) -> dict[str, Any]:
        with self.db.connect() as conn:
            tag_row = conn.execute(
                "SELECT * FROM tags WHERE LOWER(name) = LOWER(?) AND status = 'active'",
                (normalize_tag_name(target_tag_name),),
            ).fetchone()
            if tag_row is None:
                raise KeyError(f"active tag not found: {target_tag_name}")

            articles = conn.execute("SELECT * FROM articles WHERE status = 'indexed' ORDER BY created_date DESC").fetchall()
            matches: list[dict[str, Any]] = []
            for art in articles:
                title, text = self._read_article_text_for_matching(art)
                score, hits = self._score_tag_match(tag_row, title, text)
                if score >= min_score:
                    matches.append(
                        {
                            "article_id": art["id"],
                            "title": art["title"],
                            "score": score,
                            "hits": hits,
                        }
                    )
        return {
            "target_tag": tag_row["name"],
            "affected_count": len(matches),
            "matches": matches,
        }

    def reclassify_history(
        self,
        *,
        taxonomy_version: int,
        target_tag_name: str,
        min_score: int = 3,
        _fail_after_count: int | None = None,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        applied = 0
        skipped = 0
        processed_now = 0

        with self.db.connect() as conn:
            tag_row = conn.execute(
                "SELECT * FROM tags WHERE LOWER(name) = LOWER(?) AND status = 'active'",
                (normalize_tag_name(target_tag_name),),
            ).fetchone()
            if tag_row is None:
                raise KeyError(f"active tag not found: {target_tag_name}")
            articles = conn.execute("SELECT * FROM articles WHERE status = 'indexed' ORDER BY id ASC").fetchall()

        for art in articles:
            with self.db.connect() as conn:
                existing_job = conn.execute(
                    "SELECT status FROM reclassify_jobs WHERE taxonomy_version = ? AND article_id = ?",
                    (taxonomy_version, art["id"]),
                ).fetchone()
                if existing_job is not None and existing_job["status"] in {"applied", "skipped"}:
                    if existing_job["status"] == "applied":
                        applied += 1
                    else:
                        skipped += 1
                    continue

            title, text = self._read_article_text_for_matching(art)
            score, hits = self._score_tag_match(tag_row, title, text)

            if score >= min_score:
                if _fail_after_count is not None and processed_now >= _fail_after_count:
                    raise RuntimeError("simulated interruption during batch reclassification")
                with self.db.connect() as conn:
                    # Check if already linked or suppressed
                    rel = conn.execute(
                        "SELECT source, suppressed FROM article_tags WHERE article_id = ? AND tag_id = ?",
                        (art["id"], tag_row["id"]),
                    ).fetchone()
                    if rel is not None and rel["suppressed"] == 1:
                        status = "skipped"
                        added: list[str] = []
                        reason = "tag suppressed by manual removal"
                        skipped += 1
                    elif rel is not None:
                        status = "skipped"
                        added = []
                        reason = "already tagged"
                        skipped += 1
                    else:
                        conn.execute(
                            """
                            INSERT INTO article_tags (
                                article_id, tag_id, source, suppressed, taxonomy_version, rationale, created_at_utc, updated_at_utc
                            ) VALUES (?, ?, 'agent_auto', 0, ?, ?, ?, ?)
                            """,
                            (
                                art["id"],
                                tag_row["id"],
                                taxonomy_version,
                                f"历史重分类命中：{', '.join(hits[:4])}",
                                now,
                                now,
                            ),
                        )
                        self._sync_markdown_tags_preserving_manual(conn, art["id"], now)
                        status = "applied"
                        added = [tag_row["name"]]
                        reason = f"matched cues: {', '.join(hits[:4])}"
                        applied += 1
                        processed_now += 1

                    conn.execute(
                        """
                        INSERT INTO reclassify_jobs (id, taxonomy_version, article_id, status, added_tags_json, removed_tags_json, reason, updated_at_utc)
                        VALUES (?, ?, ?, ?, ?, '[]', ?, ?)
                        ON CONFLICT(taxonomy_version, article_id) DO UPDATE SET
                            status = excluded.status,
                            added_tags_json = excluded.added_tags_json,
                            reason = excluded.reason,
                            updated_at_utc = excluded.updated_at_utc
                        """,
                        (
                            f"job-{uuid.uuid4().hex[:10]}",
                            taxonomy_version,
                            art["id"],
                            status,
                            json.dumps(added, ensure_ascii=False),
                            reason,
                            now,
                        ),
                    )
            else:
                with self.db.connect() as conn:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO reclassify_jobs (id, taxonomy_version, article_id, status, added_tags_json, removed_tags_json, reason, updated_at_utc)
                        VALUES (?, ?, ?, 'skipped', '[]', '[]', 'below threshold', ?)
                        """,
                        (f"job-{uuid.uuid4().hex[:10]}", taxonomy_version, art["id"], now),
                    )
                skipped += 1

        return {
            "taxonomy_version": taxonomy_version,
            "target_tag": tag_row["name"],
            "applied_count": applied,
            "skipped_count": skipped,
        }

    def merge_categories(self, *, source_name: str, target_name: str) -> dict[str, Any]:
        now = utc_now_iso()
        with self.db.connect() as conn:
            src = conn.execute(
                "SELECT * FROM tags WHERE LOWER(name) = LOWER(?) AND status = 'active'",
                (normalize_tag_name(source_name),),
            ).fetchone()
            tgt = conn.execute(
                "SELECT * FROM tags WHERE LOWER(name) = LOWER(?) AND status = 'active'",
                (normalize_tag_name(target_name),),
            ).fetchone()
            if src is None:
                raise KeyError(f"source tag not found: {source_name}")
            if tgt is None:
                raise KeyError(f"target tag not found: {target_name}")
            if src["id"] == tgt["id"]:
                raise ValueError("source and target tags are identical")

            ver = self._next_version(conn)
            tgt_aliases = json.loads(tgt["aliases_json"] or "[]")
            src_aliases = json.loads(src["aliases_json"] or "[]")
            new_aliases = sorted(set(tgt_aliases) | set(src_aliases) | {src["name"]})

            conn.execute(
                "UPDATE tags SET aliases_json = ?, taxonomy_version = ?, updated_at_utc = ? WHERE id = ?",
                (json.dumps(new_aliases, ensure_ascii=False), ver, now, tgt["id"]),
            )
            conn.execute(
                "UPDATE tags SET status = 'merged', merged_into_tag_id = ?, taxonomy_version = ?, updated_at_utc = ? WHERE id = ?",
                (tgt["id"], ver, now, src["id"]),
            )

            links = conn.execute(
                "SELECT * FROM article_tags WHERE tag_id = ?",
                (src["id"],),
            ).fetchall()
            deduped = 0
            migrated = 0
            affected_ids: list[str] = []
            for link in links:
                aid = link["article_id"]
                affected_ids.append(aid)
                existing_tgt = conn.execute(
                    "SELECT * FROM article_tags WHERE article_id = ? AND tag_id = ?",
                    (aid, tgt["id"]),
                ).fetchone()
                if existing_tgt is not None:
                    deduped += 1
                    # Keep stronger provenance (manual overrides auto)
                    if link["source"] in {"manual_markdown", "user_chat"} and existing_tgt["source"] == "agent_auto":
                        conn.execute(
                            "UPDATE article_tags SET source = ?, suppressed = 0, updated_at_utc = ? WHERE article_id = ? AND tag_id = ?",
                            (link["source"], now, aid, tgt["id"]),
                        )
                    conn.execute(
                        "DELETE FROM article_tags WHERE article_id = ? AND tag_id = ?",
                        (aid, src["id"]),
                    )
                else:
                    migrated += 1
                    conn.execute(
                        "UPDATE article_tags SET tag_id = ?, taxonomy_version = ?, updated_at_utc = ? WHERE article_id = ? AND tag_id = ?",
                        (tgt["id"], ver, now, aid, src["id"]),
                    )
                self._sync_markdown_tags_preserving_manual(conn, aid, now)

            conn.execute(
                """
                INSERT INTO taxonomy_versions (version, action, summary, diff_json, affected_articles_json, created_at_utc)
                VALUES (?, 'merge', ?, ?, ?, ?)
                """,
                (
                    ver,
                    f"将「{src['name']}」合并入「{tgt['name']}」并保留旧称为别名",
                    json.dumps({"source_id": src["id"], "target_id": tgt["id"], "alias_added": src["name"]}, ensure_ascii=False),
                    json.dumps(affected_ids, ensure_ascii=False),
                    now,
                ),
            )

        return {
            "taxonomy_version": ver,
            "merged_source": src["name"],
            "target": tgt["name"],
            "migrated_articles": migrated,
            "deduplicated_articles": deduped,
        }

    def split_category(
        self,
        *,
        source_name: str,
        new_categories: list[dict[str, Any]],
        min_score: int = 2,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self.db.connect() as conn:
            src = conn.execute(
                "SELECT * FROM tags WHERE LOWER(name) = LOWER(?) AND status = 'active'",
                (normalize_tag_name(source_name),),
            ).fetchone()
            if src is None:
                raise KeyError(f"source tag not found: {source_name}")
            ver = self._next_version(conn)

            child_rows: list[sqlite3.Row] = []
            for spec in new_categories:
                cname = normalize_tag_name(spec["name"])
                existing = conn.execute("SELECT * FROM tags WHERE LOWER(name) = LOWER(?)", (cname,)).fetchone()
                if existing is not None:
                    cid = existing["id"]
                    conn.execute(
                        "UPDATE tags SET definition = ?, aliases_json = ?, status = 'active', taxonomy_version = ?, updated_at_utc = ? WHERE id = ?",
                        (
                            spec.get("definition", existing["definition"]),
                            json.dumps(spec.get("aliases", []), ensure_ascii=False),
                            ver,
                            now,
                            cid,
                        ),
                    )
                else:
                    cid = f"tag-topic-{uuid.uuid4().hex[:10]}"
                    conn.execute(
                        """
                        INSERT INTO tags (id, name, kind, definition, aliases_json, examples_json, status, taxonomy_version, created_at_utc, updated_at_utc)
                        VALUES (?, ?, 'topic', ?, ?, '[]', 'active', ?, ?, ?)
                        """,
                        (
                            cid,
                            cname,
                            spec.get("definition", ""),
                            json.dumps(spec.get("aliases", []), ensure_ascii=False),
                            ver,
                            now,
                            now,
                        ),
                    )
                child_rows.append(conn.execute("SELECT * FROM tags WHERE id = ?", (cid,)).fetchone())

            articles = conn.execute(
                """
                SELECT a.* FROM articles a
                JOIN article_tags at ON at.article_id = a.id
                WHERE at.tag_id = ? AND at.suppressed = 0
                """,
                (src["id"],),
            ).fetchall()

            assigned_count = 0
            needs_review_ids: list[str] = []

            for art in articles:
                title, text = self._read_article_text_for_matching(art)
                scored = []
                for child in child_rows:
                    sc, hits = self._score_tag_match(child, title, text)
                    if sc >= min_score:
                        scored.append((sc, child, hits))
                scored.sort(key=lambda item: (-item[0], item[1]["name"]))

                if not scored:
                    needs_review_ids.append(art["id"])
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO reclassify_jobs (id, taxonomy_version, article_id, status, added_tags_json, removed_tags_json, reason, updated_at_utc)
                        VALUES (?, ?, ?, 'needs_review', '[]', '[]', '拆分归属不明确，待人工复核', ?)
                        """,
                        (f"job-{uuid.uuid4().hex[:10]}", ver, art["id"], now),
                    )
                    continue

                best_child = scored[0][1]
                conn.execute(
                    """
                    INSERT OR IGNORE INTO article_tags (
                        article_id, tag_id, source, suppressed, taxonomy_version, rationale, created_at_utc, updated_at_utc
                    ) VALUES (?, ?, 'agent_auto', 0, ?, ?, ?, ?)
                    """,
                    (
                        art["id"],
                        best_child["id"],
                        ver,
                        f"拆分自「{src['name']}」命中：{', '.join(scored[0][2][:4])}",
                        now,
                        now,
                    ),
                )
                self._sync_markdown_tags_preserving_manual(conn, art["id"], now)
                conn.execute(
                    """
                    INSERT OR REPLACE INTO reclassify_jobs (id, taxonomy_version, article_id, status, added_tags_json, removed_tags_json, reason, updated_at_utc)
                    VALUES (?, ?, ?, 'applied', ?, '[]', 'split assigned', ?)
                    """,
                    (
                        f"job-{uuid.uuid4().hex[:10]}",
                        ver,
                        art["id"],
                        json.dumps([best_child["name"]], ensure_ascii=False),
                        now,
                    ),
                )
                assigned_count += 1

            conn.execute(
                """
                INSERT INTO taxonomy_versions (version, action, summary, diff_json, affected_articles_json, created_at_utc)
                VALUES (?, 'split', ?, ?, ?, ?)
                """,
                (
                    ver,
                    f"拆分「{src['name']}」为 {', '.join(c['name'] for c in child_rows)}",
                    json.dumps({"source_id": src["id"], "children": [c["name"] for c in child_rows]}, ensure_ascii=False),
                    json.dumps([a["id"] for a in articles], ensure_ascii=False),
                    now,
                ),
            )

        return {
            "taxonomy_version": ver,
            "assigned_count": assigned_count,
            "needs_review_article_ids": needs_review_ids,
        }

    def rollback_version(self, target_version: int) -> dict[str, Any]:
        """Reverts ONLY automated tag changes made under target_version while keeping manual tags intact."""
        now = utc_now_iso()
        reverted_articles = 0
        with self.db.connect() as conn:
            ver_row = conn.execute("SELECT * FROM taxonomy_versions WHERE version = ?", (target_version,)).fetchone()
            if ver_row is None:
                raise KeyError(f"taxonomy version not found: {target_version}")
            new_ver = self._next_version(conn)

            jobs = conn.execute(
                "SELECT * FROM reclassify_jobs WHERE taxonomy_version = ? AND status = 'applied'",
                (target_version,),
            ).fetchall()

            for job in jobs:
                aid = job["article_id"]
                added_names = json.loads(job["added_tags_json"] or "[]")
                changed = False
                for tname in added_names:
                    trow = conn.execute("SELECT id FROM tags WHERE LOWER(name) = LOWER(?)", (tname,)).fetchone()
                    if trow is None:
                        continue
                    # Only remove automated link; NEVER delete manual_markdown / user_chat
                    cur = conn.execute(
                        """
                        DELETE FROM article_tags
                        WHERE article_id = ? AND tag_id = ? AND source = 'agent_auto' AND taxonomy_version = ?
                        """,
                        (aid, trow["id"], target_version),
                    )
                    if cur.rowcount > 0:
                        changed = True
                if changed:
                    reverted_articles += 1
                    self._sync_markdown_tags_preserving_manual(
                        conn,
                        aid,
                        now,
                        removed_tag_names=set(added_names),
                    )

            conn.execute(
                "UPDATE taxonomy_versions SET rolled_back_by_version = ? WHERE version = ?",
                (new_ver, target_version),
            )
            conn.execute(
                """
                INSERT INTO taxonomy_versions (version, action, summary, diff_json, affected_articles_json, created_at_utc)
                VALUES (?, 'rollback', ?, ?, '[]', ?)
                """,
                (
                    new_ver,
                    f"回滚分类版本 v{target_version} 的自动重分类变更",
                    json.dumps({"rolled_back_version": target_version}, ensure_ascii=False),
                    now,
                ),
            )

        return {
            "new_taxonomy_version": new_ver,
            "rolled_back_version": target_version,
            "reverted_articles": reverted_articles,
        }
