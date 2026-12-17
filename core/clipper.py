"""Unified URL clipping pipeline orchestrator (S04, extensible for S05/S06/S13)."""

from __future__ import annotations

import datetime as dt
import sqlite3
import time
import urllib.request
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from core.db import ScoutDatabase
from core.extractor import (
    ExtractedDocument,
    extract_ordinary_webpage,
    generate_grounded_chinese_summary,
)
from core.frontmatter import detect_source_type, normalize_url
from core.logging_utils import ScoutLogger
from core.recommender import RecommendationService
from core.sources import default_source_extractors
from core.tags_sync import TagSyncService
from core.writer import ClippingPayload, ClippingWriter, ImageAsset


def default_html_fetcher(url: str, timeout: float = 20.0) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        charset = resp.headers.get_content_charset() or "utf-8"
        return raw.decode(charset, errors="replace")


@dataclass
class ClipResult:
    status: str  # clipped | duplicate | pending_retry
    article_id: str
    source_url: str
    source_type: str
    title: str = ""
    summary: str | None = None
    tags: list[str] = field(default_factory=list)
    relative_path: str = ""
    absolute_path: str = ""
    obsidian_uri: str = ""
    is_duplicate: bool = False
    missing_images: list[str] = field(default_factory=list)
    retry_reason: str | None = None
    recommendation_tier: str | None = None
    recommendation_rationale: str | None = None
    trace_id: str = ""


def _indexed_article(conn: sqlite3.Connection, vault_root: Path, norm_url: str) -> sqlite3.Row | None:
    existing = conn.execute(
        "SELECT * FROM articles WHERE normalized_url = ? AND status = 'indexed'",
        (norm_url,),
    ).fetchone()
    if existing is not None and (vault_root / existing["relative_path"]).exists():
        return existing
    return None


def is_clipped(db_path: Path, vault_root: Path, url: str) -> bool:
    """Check the local index without initializing a database or starting a clip."""
    norm_url = normalize_url(url)
    if not norm_url:
        raise ValueError("Invalid article URL")
    try:
        if db_path.stat().st_size == 0:
            return False
    except FileNotFoundError:
        return False
    with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        return _indexed_article(conn, vault_root, norm_url) is not None


class ScoutClipper:
    """End-to-end local clipping service called by Agent skills and CLI."""

    def __init__(
        self,
        db: ScoutDatabase,
        vault_root: Path | str,
        *,
        clippings_subdir: str = "Clippings",
        html_fetcher: Callable[[str], str] | None = None,
        image_fetcher: Callable[[str], tuple[bytes, str]] | None = None,
        logger: ScoutLogger | None = None,
        recommender=None,
        source_extractors: dict[str, Callable[[str, str], ExtractedDocument]] | None = None,
    ) -> None:
        self.db = db
        self.vault_root = Path(vault_root).resolve()
        self.html_fetcher = html_fetcher or default_html_fetcher
        self.logger = logger
        self.tag_service = TagSyncService(db)
        self.writer = ClippingWriter(
            db=db,
            vault_root=self.vault_root,
            clippings_subdir=clippings_subdir,
            image_fetcher=image_fetcher,
            logger=logger,
            tag_assign_hook=self.tag_service.assign_article_tags,
        )
        self.recommender = recommender or RecommendationService(db, logger=logger)
        merged_extractors = default_source_extractors()
        if source_extractors:
            merged_extractors.update(source_extractors)
        self.source_extractors = merged_extractors

    def _extract_document(self, url: str, raw_html: str) -> ExtractedDocument:
        source_type = detect_source_type(url)
        extractor = self.source_extractors.get(source_type)
        if extractor is not None:
            return extractor(url, raw_html)
        return extract_ordinary_webpage(url, raw_html)

    def clip_url(
        self,
        url: str,
        *,
        provided_html: str | None = None,
        provided_summary: str | None = None,
        provided_tags: list[str] | None = None,
        created_date: str | None = None,
        source_host: str = "local",
        trace_id: str | None = None,
    ) -> ClipResult:
        t0 = time.monotonic()
        norm_url = normalize_url(url)
        if not norm_url:
            raise ValueError(f"invalid URL: {url!r}")

        tid = (
            self.logger.start_operation(
                "clipper",
                "clip_url",
                trace_id=trace_id,
                fields={"normalizedUrl": norm_url, "sourceHost": source_host},
            )
            if self.logger
            else (trace_id or "")
        )

        # Fast path: duplicate URL already clipped and present on disk
        with self.db.connect() as conn:
            existing = _indexed_article(conn, self.vault_root, norm_url)
            if existing is not None:
                existing_tags = [
                    r["name"]
                    for r in conn.execute(
                        """
                        SELECT t.name FROM article_tags at JOIN tags t ON t.id = at.tag_id
                        WHERE at.article_id = ? AND at.suppressed = 0 AND t.kind != 'system'
                        """,
                        (existing["id"],),
                    ).fetchall()
                ]
                rec = conn.execute(
                    "SELECT tier, rationale FROM recommendations WHERE article_id = ? AND is_current = 1 ORDER BY created_at_utc DESC LIMIT 1",
                    (existing["id"],),
                ).fetchone()
                if self.logger:
                    self.logger.end_operation(
                        "clipper",
                        "clip_url",
                        trace_id=tid,
                        status="success",
                        duration_ms=int((time.monotonic() - t0) * 1000),
                        fields={"articleId": existing["id"], "duplicate": True},
                    )
                return ClipResult(
                    status="duplicate",
                    article_id=existing["id"],
                    source_url=existing["source_url"] or url,
                    source_type=existing["source_type"],
                    title=existing["title"],
                    summary=existing["summary"],
                    tags=existing_tags,
                    relative_path=existing["relative_path"],
                    absolute_path=str(self.vault_root / existing["relative_path"]),
                    obsidian_uri=self.writer._build_obsidian_uri(existing["relative_path"]),
                    is_duplicate=True,
                    recommendation_tier=rec["tier"] if rec else None,
                    recommendation_rationale=rec["rationale"] if rec else None,
                    trace_id=tid,
                )

        # Fetch HTML if not supplied by host browser capture
        try:
            raw_html = provided_html if provided_html is not None else self.html_fetcher(url)
        except Exception as exc:
            reason = f"fetch_failed: {exc}"
            article_id = self.writer.record_pending_retry(url, reason)
            if self.logger:
                self.logger.end_operation(
                    "clipper",
                    "clip_url",
                    trace_id=tid,
                    status="error",
                    duration_ms=int((time.monotonic() - t0) * 1000),
                    error_code="FETCH_FAILED",
                    message=reason,
                    fields={"articleId": article_id},
                )
            return ClipResult(
                status="pending_retry",
                article_id=article_id,
                source_url=url,
                source_type=detect_source_type(url),
                retry_reason=reason,
                trace_id=tid,
            )

        extracted = self._extract_document(url, raw_html)
        if extracted.blocked_reason:
            article_id = self.writer.record_pending_retry(
                url,
                extracted.blocked_reason,
                title=extracted.title or url,
                source_type=extracted.source_type,
            )
            if self.logger:
                self.logger.end_operation(
                    "clipper",
                    "clip_url",
                    trace_id=tid,
                    status="error",
                    duration_ms=int((time.monotonic() - t0) * 1000),
                    error_code="CONTENT_BLOCKED_OR_INCOMPLETE",
                    message=extracted.blocked_reason,
                    fields={"articleId": article_id, "sourceType": extracted.source_type},
                )
            return ClipResult(
                status="pending_retry",
                article_id=article_id,
                source_url=url,
                source_type=extracted.source_type,
                title=extracted.title,
                retry_reason=extracted.blocked_reason,
                trace_id=tid,
            )

        summary = (
            provided_summary.strip()
            if provided_summary is not None and provided_summary.strip()
            else generate_grounded_chinese_summary(
                extracted.title,
                extracted.body_markdown,
                description=extracted.description,
            )
        )

        chosen_tags = [tag for tag in (provided_tags or []) if tag.strip().lstrip("#").lower() not in ("", "clippings")]
        reasons = {tag: "收录时指定" for tag in chosen_tags}
        if not chosen_tags:
            cls = self.tag_service.classify_article(
                title=extracted.title,
                summary=summary,
                body=extracted.body_markdown,
            )
            chosen_tags = cls.tags or ["其他"]
            reasons = cls.rationale

        save_res = self.writer.save(
            ClippingPayload(
                title=extracted.title,
                source_url=extracted.source_url,
                body_markdown=extracted.body_markdown,
                summary=summary,
                authors=extracted.authors,
                published_date=extracted.published_date,
                created_date=created_date or dt.date.today().isoformat(),
                description=extracted.description,
                tags=chosen_tags,
                tag_reasons=reasons,
                images=extracted.images,
                source_type=extracted.source_type,
            ),
            trace_id=tid,
        )

        rec_tier = None
        rec_rationale = None
        if self.recommender is not None:
            rec = self.recommender.recommend_article(
                save_res.article_id,
                source_host=source_host,
                trace_id=tid,
            )
            rec_tier = rec.tier
            rec_rationale = rec.rationale

        if self.logger:
            self.logger.end_operation(
                "clipper",
                "clip_url",
                trace_id=tid,
                status="success",
                duration_ms=int((time.monotonic() - t0) * 1000),
                fields={
                    "articleId": save_res.article_id,
                    "sourceType": extracted.source_type,
                    "missingImages": len(save_res.missing_images),
                },
            )

        return ClipResult(
            status="clipped",
            article_id=save_res.article_id,
            source_url=extracted.source_url,
            source_type=extracted.source_type,
            title=extracted.title,
            summary=save_res.summary,
            tags=chosen_tags,
            relative_path=save_res.relative_path,
            absolute_path=save_res.absolute_path,
            obsidian_uri=save_res.obsidian_uri,
            is_duplicate=save_res.is_duplicate,
            missing_images=save_res.missing_images,
            recommendation_tier=rec_tier,
            recommendation_rationale=rec_rationale,
            trace_id=tid,
        )
