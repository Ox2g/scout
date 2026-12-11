"""Vocabulary tagging and Obsidian Markdown manual tag sync (S03)."""

from __future__ import annotations

import json
import re
import sqlite3
import uuid
from dataclasses import dataclass, field

from core.db import ScoutDatabase
from core.logging_utils import utc_now_iso

_FORMAT_SIGNALS: dict[str, list[str]] = {
    "工具发布": ["发布", "上线", "release", "v1.", "v2.", "v3.", "新版本", "推出新工具", "开源发布"],
    "研究": ["对照实验", "实验设计", "论文", "ablation", "benchmark", "基准评测", "研究", "消融"],
    "案例": ["案例", "复盘", "实战", "落地", "经验", "交接清单", "生产实践", "case study"],
    "教程": ["教程", "指南", "一步步", "如何", "手把手", "tutorial", "guide", "最佳实践"],
    "观点": ["观点", "反思", "认为", "为什么", "思考", "评论", "判断"],
    "动态": ["快讯", "动态", "消息", "公告", "今日", "刚刚", "宣布"],
}


def normalize_tag_name(raw: str) -> str:
    cleaned = (raw or "").strip()
    while cleaned.startswith("#"):
        cleaned = cleaned[1:].strip()
    return cleaned


@dataclass
class ClassificationResult:
    topics: list[str] = field(default_factory=list)
    content_format: str | None = None
    rationale: dict[str, str] = field(default_factory=dict)


class TagSyncService:
    """Manages tag resolution, Markdown manual tag import, suppression, and classification."""

    def __init__(self, db: ScoutDatabase) -> None:
        self.db = db

    def current_taxonomy_version(self, conn: sqlite3.Connection) -> int:
        row = conn.execute("SELECT COALESCE(MAX(version), 1) AS v FROM taxonomy_versions").fetchone()
        return int(row["v"])

    def _resolve_canonical_tag(self, conn: sqlite3.Connection, clean_name: str) -> sqlite3.Row | None:
        # 1. Exact name match (case-insensitive)
        row = conn.execute(
            "SELECT * FROM tags WHERE LOWER(name) = LOWER(?)",
            (clean_name,),
        ).fetchone()
        if row is not None:
            return self._follow_merge(conn, row)

        # 2. Confirmed alias match (case-insensitive)
        all_tags = conn.execute("SELECT * FROM tags WHERE status IN ('active', 'merged')").fetchall()
        needle = clean_name.lower()
        for candidate in all_tags:
            aliases = json.loads(candidate["aliases_json"] or "[]")
            if any(normalize_tag_name(str(a)).lower() == needle for a in aliases):
                return self._follow_merge(conn, candidate)
        return None

    def _follow_merge(self, conn: sqlite3.Connection, row: sqlite3.Row) -> sqlite3.Row:
        visited: set[str] = set()
        current = row
        while current["merged_into_tag_id"] and current["id"] not in visited:
            visited.add(current["id"])
            nxt = conn.execute("SELECT * FROM tags WHERE id = ?", (current["merged_into_tag_id"],)).fetchone()
            if nxt is None:
                break
            current = nxt
        return current

    def resolve_or_create_tag(
        self,
        conn: sqlite3.Connection,
        raw_name: str,
        *,
        now: str | None = None,
        kind: str = "topic",
        definition: str = "",
    ) -> sqlite3.Row | None:
        clean = normalize_tag_name(raw_name)
        if not clean:
            return None
        resolved = self._resolve_canonical_tag(conn, clean)
        if resolved is not None:
            return resolved

        ts = now or utc_now_iso()
        tax_ver = self.current_taxonomy_version(conn)
        tag_id = f"tag-{kind}-{uuid.uuid4().hex[:10]}"
        conn.execute(
            """
            INSERT INTO tags (id, name, kind, definition, aliases_json, examples_json, status, taxonomy_version, created_at_utc, updated_at_utc)
            VALUES (?, ?, ?, ?, '[]', '[]', 'active', ?, ?, ?)
            """,
            (tag_id, clean, kind, definition or f"用户手工导入标签：{clean}", tax_ver, ts, ts),
        )
        return conn.execute("SELECT * FROM tags WHERE id = ?", (tag_id,)).fetchone()

    def sync_from_frontmatter(
        self,
        conn: sqlite3.Connection,
        article_id: str,
        raw_tags: list[str],
        now: str | None = None,
    ) -> list[str]:
        """Synchronizes YAML frontmatter tags into SQLite with manual provenance & removal suppression."""
        ts = now or utc_now_iso()
        tax_ver = self.current_taxonomy_version(conn)
        article_row = conn.execute(
            "SELECT last_synced_tags_json FROM articles WHERE id = ?",
            (article_id,),
        ).fetchone()
        prior_synced = json.loads((article_row["last_synced_tags_json"] if article_row else None) or "[]")
        prior_synced_set = {normalize_tag_name(t).lower() for t in prior_synced if normalize_tag_name(t)}
        existing_links = conn.execute(
            "SELECT tag_id, source, suppressed FROM article_tags WHERE article_id = ?",
            (article_id,),
        ).fetchall()
        existing_by_tag_id = {r["tag_id"]: r for r in existing_links}
        is_initial_import = len(prior_synced) == 0 and len(existing_links) == 0

        resolved_tag_rows: list[sqlite3.Row] = []
        seen_ids: set[str] = set()
        for raw in raw_tags:
            tag_row = self.resolve_or_create_tag(conn, raw, now=ts)
            if tag_row is not None and tag_row["id"] not in seen_ids:
                seen_ids.add(tag_row["id"])
                resolved_tag_rows.append(tag_row)

        current_canonical_names: list[str] = []
        for tag_row in resolved_tag_rows:
            tag_id = tag_row["id"]
            tag_name = tag_row["name"]
            current_canonical_names.append(tag_name)
            existing = existing_by_tag_id.get(tag_id)

            if existing is None:
                # Newly appearing tag
                if is_initial_import:
                    source = "imported_existing"
                elif tag_name.lower() in prior_synced_set:
                    source = "imported_existing"
                else:
                    source = "manual_markdown"
                conn.execute(
                    """
                    INSERT OR IGNORE INTO article_tags (
                        article_id, tag_id, source, suppressed, taxonomy_version, rationale, created_at_utc, updated_at_utc
                    ) VALUES (?, ?, ?, 0, ?, 'synced from markdown frontmatter', ?, ?)
                    """,
                    (article_id, tag_id, source, tax_ver, ts, ts),
                )
            elif existing["suppressed"] == 1:
                # User manually re-added a previously suppressed tag
                conn.execute(
                    """
                    UPDATE article_tags
                    SET suppressed = 0, source = 'manual_markdown', updated_at_utc = ?
                    WHERE article_id = ? AND tag_id = ?
                    """,
                    (ts, article_id, tag_id),
                )

        # Detect explicit user removals by comparing canonical tag IDs (safe across aliases and merges)
        if prior_synced_set:
            current_ids = {tag_row["id"] for tag_row in resolved_tag_rows}
            for prior_name in prior_synced_set:
                if prior_name == "clippings":
                    continue
                prior_row = self._resolve_canonical_tag(conn, prior_name)
                if prior_row is not None and prior_row["kind"] != "system" and prior_row["id"] not in current_ids:
                    conn.execute(
                        """
                        UPDATE article_tags
                        SET suppressed = 1, updated_at_utc = ?
                        WHERE article_id = ? AND tag_id = ?
                        """,
                        (ts, article_id, prior_row["id"]),
                    )

        conn.execute(
            "UPDATE articles SET last_synced_tags_json = ?, updated_at_utc = ? WHERE id = ?",
            (json.dumps(current_canonical_names, ensure_ascii=False), ts, article_id),
        )
        return current_canonical_names

    def assign_article_tags(
        self,
        conn: sqlite3.Connection,
        article_id: str,
        tag_names: list[str],
        now: str | None = None,
        *,
        source: str = "agent_auto",
        rationale: str = "",
    ) -> list[str]:
        """Assigns tags to an article while respecting manual provenance and removal suppression."""
        ts = now or utc_now_iso()
        tax_ver = self.current_taxonomy_version(conn)
        assigned: list[str] = []
        for raw in tag_names:
            tag_row = self.resolve_or_create_tag(conn, raw, now=ts)
            if tag_row is None:
                continue
            existing = conn.execute(
                "SELECT source, suppressed FROM article_tags WHERE article_id = ? AND tag_id = ?",
                (article_id, tag_row["id"]),
            ).fetchone()
            if existing is not None:
                if existing["suppressed"] == 1 and source == "agent_auto":
                    # Never automatically re-add a tag the user explicitly removed
                    continue
                if existing["suppressed"] == 1 and source in {"manual_markdown", "user_chat"}:
                    conn.execute(
                        """
                        UPDATE article_tags
                        SET suppressed = 0, source = ?, taxonomy_version = ?, rationale = ?, updated_at_utc = ?
                        WHERE article_id = ? AND tag_id = ?
                        """,
                        (source, tax_ver, rationale, ts, article_id, tag_row["id"]),
                    )
                elif source in {"manual_markdown", "user_chat"} and existing["source"] == "agent_auto":
                    conn.execute(
                        """
                        UPDATE article_tags
                        SET source = ?, rationale = ?, updated_at_utc = ?
                        WHERE article_id = ? AND tag_id = ?
                        """,
                        (source, rationale, ts, article_id, tag_row["id"]),
                    )
                assigned.append(tag_row["name"])
            else:
                conn.execute(
                    """
                    INSERT INTO article_tags (
                        article_id, tag_id, source, suppressed, taxonomy_version, rationale, created_at_utc, updated_at_utc
                    ) VALUES (?, ?, ?, 0, ?, ?, ?, ?)
                    """,
                    (article_id, tag_row["id"], source, tax_ver, rationale, ts, ts),
                )
                assigned.append(tag_row["name"])
        return assigned

    def classify_article(
        self,
        *,
        title: str,
        summary: str | None = None,
        body: str = "",
    ) -> ClassificationResult:
        """Selects 0-3 topic tags and at most 1 format tag from active SQLite vocabulary."""
        title_low = (title or "").lower()
        summary_low = (summary or "").lower()
        body_low = (body or "").lower()

        with self.db.connect() as conn:
            topic_rows = conn.execute(
                "SELECT id, name, definition, aliases_json, examples_json FROM tags WHERE kind = 'topic' AND status = 'active'"
            ).fetchall()
            format_rows = conn.execute(
                "SELECT name FROM tags WHERE kind = 'format' AND status = 'active'"
            ).fetchall()

        active_formats = {r["name"] for r in format_rows}
        scored_topics: list[tuple[int, str, list[str]]] = []

        for row in topic_rows:
            name = row["name"]
            aliases = json.loads(row["aliases_json"] or "[]")
            definition = row["definition"] or ""
            # Build meaningful lexical cues from name, aliases, and definition clauses
            cues: list[str] = [name]
            cues.extend(str(a) for a in aliases if str(a).strip())
            for token in re.split(r"[、，,。；;\s/]+", definition):
                tok = token.strip()
                if len(tok) >= 2:
                    cues.append(tok)

            score = 0
            hits: list[str] = []
            seen_cue: set[str] = set()
            for cue in cues:
                cue_low = cue.lower()
                if cue_low in seen_cue or len(cue_low) < 2:
                    continue
                seen_cue.add(cue_low)
                cue_score = 0
                if cue_low in title_low:
                    cue_score += 3
                if cue_low in summary_low:
                    cue_score += 2
                body_count = body_low.count(cue_low)
                if body_count >= 2:
                    cue_score += 2
                elif body_count == 1:
                    cue_score += 1
                if cue_score > 0:
                    score += cue_score
                    hits.append(cue)

            # Require score >= 2 so a single passing mention in body does not over-tag
            if score >= 2:
                scored_topics.append((score, name, hits))

        scored_topics.sort(key=lambda item: (-item[0], item[1]))
        chosen_topics = [name for _, name, _ in scored_topics[:3]]
        rationale = {
            name: f"命中主题线索：{', '.join(hits[:4])}"
            for _, name, hits in scored_topics[:3]
        }

        # Pick at most 1 content format
        best_fmt: str | None = None
        best_fmt_score = 0
        for fmt_name, signals in _FORMAT_SIGNALS.items():
            if fmt_name not in active_formats:
                continue
            fscore = 0
            for sig in signals:
                s_low = sig.lower()
                if s_low in title_low:
                    fscore += 3
                if s_low in summary_low:
                    fscore += 2
                if s_low in body_low:
                    fscore += 1
            if fscore > best_fmt_score:
                best_fmt_score = fscore
                best_fmt = fmt_name

        chosen_format = best_fmt if best_fmt_score >= 2 else None
        if chosen_format:
            rationale[chosen_format] = f"内容形式归类为「{chosen_format}」"

        return ClassificationResult(
            topics=chosen_topics,
            content_format=chosen_format,
            rationale=rationale,
        )
