"""Vault clipping scanner and SQLite indexer (S01 + S03 hook)."""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from core.backfill import fill_missing
from core.db import ScoutDatabase
from core.frontmatter import (
    ParsedMarkdown,
    detect_source_type,
    normalize_url,
    parse_markdown_document,
)
from core.logging_utils import ScoutLogger, utc_now_iso
from core.recommender import RecommendationService
from core.tags_sync import TagSyncService
from core.writer import vault_write_lock


@dataclass
class ScanReport:
    indexed_count: int = 0
    completed_count: int = 0
    created_count: int = 0
    updated_count: int = 0
    moved_count: int = 0
    conflict_count: int = 0
    needs_metadata_count: int = 0
    missing_on_disk_count: int = 0
    errors: list[str] = field(default_factory=list)


class ClippingScanner:
    """Scans Clippings/ in an Obsidian vault into SQLite idempotently."""

    def __init__(
        self,
        db: ScoutDatabase,
        vault_root: Path | str,
        *,
        clippings_subdir: str = "Clippings",
        logger: ScoutLogger | None = None,
        tag_sync_hook: Callable | None = None,
    ) -> None:
        self.db = db
        self.vault_root = Path(vault_root).resolve()
        self.clippings_subdir = clippings_subdir
        self.logger = logger
        self.tags = TagSyncService(db)
        self.tag_sync_hook = tag_sync_hook or self.tags.sync_from_frontmatter

    def scan(self, *, trace_id: str | None = None) -> ScanReport:
        t0 = time.monotonic()
        tid = (
            self.logger.start_operation(
                "scanner",
                "scan_vault",
                trace_id=trace_id,
                fields={"clippingsSubdir": self.clippings_subdir},
            )
            if self.logger
            else (trace_id or "")
        )
        report = ScanReport()
        clippings_dir = self.vault_root / self.clippings_subdir
        if not clippings_dir.exists():
            if self.logger:
                self.logger.end_operation(
                    "scanner",
                    "scan_vault",
                    trace_id=tid,
                    status="success",
                    duration_ms=int((time.monotonic() - t0) * 1000),
                    message="clippings directory does not exist yet",
                )
            return report

        if clippings_dir.resolve() != clippings_dir or not clippings_dir.resolve().is_relative_to(self.vault_root):
            raise ValueError("invalid clippings directory")
        with vault_write_lock(clippings_dir):
            return self._scan_files(clippings_dir, report, tid, t0)

    def _scan_files(self, clippings_dir: Path, report: ScanReport, tid: str, t0: float) -> ScanReport:
        md_files = sorted(p for p in clippings_dir.iterdir() if p.is_file() and p.suffix.lower() == ".md")
        now = utc_now_iso()

        # Pre-parse files to detect duplicate normalized_url conflicts across live files on disk
        parsed_entries: list[tuple[str, Path, ParsedMarkdown, str, str | None, str | None]] = []
        url_to_paths: dict[str, list[str]] = {}
        seen_paths: set[str] = set()
        for md_path in md_files:
            rel_path = md_path.relative_to(self.vault_root).as_posix()
            seen_paths.add(rel_path)
            if md_path.is_symlink():
                report.errors.append(f"{rel_path}: skipped symlink")
                continue
            try:
                raw_text = md_path.read_text(encoding="utf-8")
            except (OSError, UnicodeError) as exc:
                report.errors.append(f"{rel_path}: unreadable ({exc})")
                continue
            parsed = parse_markdown_document(raw_text)
            content_hash = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()
            source_url = parsed.fields.get("source") if parsed.frontmatter_valid else None
            source_url = str(source_url).strip() if source_url else None
            norm_url = normalize_url(source_url)
            if source_url and not norm_url:
                report.errors.append(f"{rel_path}: invalid source URL")
            parsed_entries.append((rel_path, md_path, parsed, content_hash, source_url, norm_url))
            if norm_url:
                url_to_paths.setdefault(norm_url, []).append(rel_path)

        recommendations = []
        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            for rel_path, md_path, parsed, content_hash, source_url, norm_url in parsed_entries:
                existing_by_path = conn.execute(
                    "SELECT * FROM articles WHERE relative_path = ?",
                    (rel_path,),
                ).fetchone()
                if source_url and not norm_url and existing_by_path is not None and existing_by_path["normalized_url"]:
                    continue
                fields = parsed.fields if parsed.frontmatter_valid else {}
                title = str(fields.get("title") or md_path.stem).strip()
                authors_raw = fields.get("author")
                if isinstance(authors_raw, list):
                    authors = [str(a) for a in authors_raw if str(a).strip()]
                elif authors_raw:
                    authors = [str(authors_raw)]
                else:
                    authors = []
                published = str(fields["published"]).strip() if fields.get("published") else None
                created = str(fields["created"]).strip() if fields.get("created") else None
                description = str(fields["description"]).strip() if fields.get("description") else None
                summary = str(fields["summary"]).strip() if fields.get("summary") else None
                source_type = detect_source_type(source_url)

                # Determine status
                status = "indexed"
                conflict_details = None
                if not parsed.has_frontmatter or not parsed.frontmatter_valid:
                    status = "needs_metadata"
                    report.needs_metadata_count += 1
                    if not parsed.frontmatter_valid:
                        conflict_details = f"malformed_frontmatter: {parsed.error}"
                        report.errors.append(f"{rel_path}: malformed frontmatter")
                        if existing_by_path is not None:
                            conn.execute("UPDATE articles SET status=?, conflict_details=? WHERE id=?",
                                         (status, conflict_details, existing_by_path["id"]))
                            continue
                elif not norm_url:
                    status = "needs_metadata"
                    report.needs_metadata_count += 1

                # Detect live duplicate source URL conflict across multiple files on disk
                live_paths_for_url = url_to_paths.get(norm_url, []) if norm_url else []
                is_conflict_duplicate = False
                if norm_url and len(live_paths_for_url) > 1 and rel_path != live_paths_for_url[0]:
                    is_conflict_duplicate = True
                    status = "conflict"
                    conflict_details = json.dumps(
                        {"conflicting_paths": live_paths_for_url, "source_url": source_url},
                        ensure_ascii=False,
                    )
                    report.conflict_count += 1

                # Lookup existing article by relative_path or (if moved) by normalized_url
                existing_by_url = (
                    conn.execute(
                        "SELECT * FROM articles WHERE normalized_url = ?",
                        (norm_url,),
                    ).fetchone()
                    if norm_url and not is_conflict_duplicate
                    else None
                )

                target_row = existing_by_path
                if target_row is None and existing_by_url is not None:
                    # Check if old path no longer exists on disk -> rename/move recovery!
                    old_disk_path = self.vault_root / existing_by_url["relative_path"]
                    if not old_disk_path.exists():
                        target_row = existing_by_url
                        report.moved_count += 1
                    else:
                        # Both old and new paths exist -> conflict
                        is_conflict_duplicate = True
                        status = "conflict"
                        conflict_details = json.dumps(
                            {
                                "conflicting_paths": [existing_by_url["relative_path"], rel_path],
                                "source_url": source_url,
                            },
                            ensure_ascii=False,
                        )
                        report.conflict_count += 1

                stored_norm_url = None if is_conflict_duplicate else norm_url
                fm_snapshot = json.dumps(fields, ensure_ascii=False)

                conn.execute("SAVEPOINT scan_article")
                if target_row is None:
                    article_id = f"art-{uuid.uuid4().hex[:12]}"
                    summary_version = 1 if summary else 0
                    conn.execute(
                        """
                        INSERT INTO articles (
                            id, source_url, normalized_url, relative_path, title,
                            authors_json, published_date, created_date, description,
                            summary, summary_version, status, source_type,
                            frontmatter_snapshot_json, content_hash, conflict_details,
                            created_at_utc, updated_at_utc
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            article_id,
                            source_url,
                            stored_norm_url,
                            rel_path,
                            title,
                            json.dumps(authors, ensure_ascii=False),
                            published,
                            created,
                            description,
                            summary,
                            summary_version,
                            status,
                            source_type,
                            fm_snapshot,
                            content_hash,
                            conflict_details,
                            now,
                            now,
                        ),
                    )
                else:
                    article_id = target_row["id"]
                    old_summary = target_row["summary"]
                    summary_version = int(target_row["summary_version"] or 0)
                    if summary and summary != old_summary:
                        summary_version += 1
                    # Keep original created_date if disk file doesn't have one
                    effective_created = created or target_row["created_date"]
                    conn.execute(
                        """
                        UPDATE articles
                        SET source_url = ?,
                            normalized_url = ?,
                            relative_path = ?,
                            title = ?,
                            authors_json = ?,
                            published_date = ?,
                            created_date = ?,
                            description = ?,
                            summary = ?,
                            summary_version = ?,
                            status = ?,
                            source_type = ?,
                            frontmatter_snapshot_json = ?,
                            content_hash = ?,
                            conflict_details = ?,
                            updated_at_utc = ?
                        WHERE id = ?
                        """,
                        (
                            source_url,
                            stored_norm_url,
                            rel_path,
                            title,
                            json.dumps(authors, ensure_ascii=False),
                            published,
                            effective_created,
                            description,
                            summary,
                            summary_version,
                            status,
                            source_type,
                            fm_snapshot,
                            content_hash,
                            conflict_details,
                            now,
                            article_id,
                        ),
                    )

                # Sync frontmatter tags if hook registered and frontmatter valid
                if self.tag_sync_hook and parsed.has_frontmatter and parsed.frontmatter_valid:
                    raw_tags = fields.get("tags")
                    tag_list = raw_tags if isinstance(raw_tags, list) else ([raw_tags] if raw_tags else [])
                    self.tag_sync_hook(conn, article_id, [str(t) for t in tag_list], now)

                try:
                    changed, recommend = fill_missing(conn, self.tags, article_id, md_path, parsed, now)
                    if changed or recommend:
                        report.completed_count += 1
                    if recommend:
                        recommendations.append(article_id)
                except (OSError, ValueError) as exc:
                    conn.execute("ROLLBACK TO scan_article")
                    report.errors.append(f"{rel_path}: {exc}")
                    continue
                finally:
                    conn.execute("RELEASE scan_article")
                report.indexed_count += 1
                if target_row is None:
                    report.created_count += 1
                else:
                    report.updated_count += 1

            # Mark previously indexed files that disappeared from disk as offline_or_missing (do NOT delete tags/rows)
            all_rows = conn.execute(
                "SELECT id, relative_path, status FROM articles WHERE status NOT IN ('pending_retry')"
            ).fetchall()
            for row in all_rows:
                if row["relative_path"] not in seen_paths:
                    disk_file = self.vault_root / row["relative_path"]
                    if not disk_file.exists():
                        conn.execute(
                            "UPDATE articles SET status = 'offline_or_missing', updated_at_utc = ? WHERE id = ?",
                            (now, row["id"]),
                        )
                        report.missing_on_disk_count += 1

        recommender = RecommendationService(self.db, logger=self.logger)
        for article_id in recommendations:
            recommender.recommend_article(article_id, source_host="scan", trace_id=tid)

        if self.logger:
            self.logger.end_operation(
                "scanner",
                "scan_vault",
                trace_id=tid,
                status="success",
                duration_ms=int((time.monotonic() - t0) * 1000),
                fields={
                    "indexedCount": report.indexed_count,
                    "movedCount": report.moved_count,
                    "conflictCount": report.conflict_count,
                    "needsMetadataCount": report.needs_metadata_count,
                },
            )
        return report
