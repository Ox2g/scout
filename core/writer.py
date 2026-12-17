"""Unified clipping writer with image saving, deduplication, and crash recovery (S02)."""

from __future__ import annotations

import datetime as dt
import fcntl
import hashlib
import json
import mimetypes
import os
import re
import time
import urllib.request
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from itertools import count
from typing import Callable, Iterator
from urllib.parse import quote

from core.db import ScoutDatabase
from core.frontmatter import (
    detect_source_type,
    normalize_url,
    parse_markdown_document,
    render_markdown_document,
    sanitize_filename_stem,
    stable_url_suffix,
)
from core.logging_utils import ScoutLogger, utc_now_iso


@contextmanager
def vault_write_lock(clippings_dir: Path) -> Iterator[None]:
    # All URLs share one Markdown/resource namespace, including across processes.
    clippings_dir.mkdir(parents=True, exist_ok=True)
    fd = os.open(clippings_dir, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)

_IMAGE_EXT_FROM_MIME = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/webp": "webp",
    "image/gif": "gif",
    "image/svg+xml": "svg",
    "image/avif": "avif",
}


def _infer_image_ext(url: str, content_type: str | None = None, data: bytes | None = None) -> str:
    if data:
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            return "png"
        if data.startswith(b"\xff\xd8\xff"):
            return "jpg"
        if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
            return "webp"
        if data.startswith((b"GIF87a", b"GIF89a")):
            return "gif"
    if content_type:
        mime = content_type.split(";", 1)[0].strip().lower()
        if mime in _IMAGE_EXT_FROM_MIME:
            return _IMAGE_EXT_FROM_MIME[mime]
    guessed, _ = mimetypes.guess_type(url.split("?", 1)[0])
    if guessed and guessed in _IMAGE_EXT_FROM_MIME:
        return _IMAGE_EXT_FROM_MIME[guessed]
    return "webp"


def default_image_fetcher(url: str, timeout: float = 15.0) -> tuple[bytes, str]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Scout/0.1"
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read()
        content_type = resp.headers.get("Content-Type")
    return data, _infer_image_ext(url, content_type, data)


@dataclass
class ImageAsset:
    url: str
    alt: str = ""
    local_bytes: bytes | None = None
    ext: str | None = None


@dataclass
class ClippingPayload:
    title: str
    source_url: str
    body_markdown: str
    summary: str | None = None
    authors: list[str] = field(default_factory=list)
    published_date: str | None = None
    created_date: str | None = None
    description: str | None = None
    tags: list[str] = field(default_factory=list)
    images: list[ImageAsset] = field(default_factory=list)
    source_type: str | None = None
    tag_reasons: dict[str, str] = field(default_factory=dict)


@dataclass
class SaveResult:
    article_id: str
    relative_path: str
    absolute_path: str
    obsidian_uri: str
    is_duplicate: bool = False
    missing_images: list[str] = field(default_factory=list)
    saved_images: list[str] = field(default_factory=list)
    recovered_from_journal: bool = False
    summary: str | None = None


class ClippingWriter:
    """Writes Obsidian clippings atomically with image resources, dedupe, and recovery."""

    def __init__(
        self,
        db: ScoutDatabase,
        vault_root: Path | str,
        *,
        clippings_subdir: str = "Clippings",
        image_fetcher: Callable[[str], tuple[bytes, str]] | None = None,
        logger: ScoutLogger | None = None,
        tag_assign_hook: Callable | None = None,
    ) -> None:
        self.db = db
        self.vault_root = Path(vault_root).resolve()
        self.clippings_subdir = clippings_subdir
        self.image_fetcher = image_fetcher or default_image_fetcher
        self.logger = logger
        self.tag_assign_hook = tag_assign_hook

    def _build_obsidian_uri(self, relative_path: str) -> str:
        vault_name = quote(self.vault_root.name)
        file_param = quote(relative_path)
        return f"obsidian://open?vault={vault_name}&file={file_param}"

    def _choose_relative_path(self, title: str, norm_url: str) -> tuple[str, str]:
        base_stem = sanitize_filename_stem(title)
        suffixed_stem = f"{base_stem}-{stable_url_suffix(norm_url)}"
        resources = self.vault_root / self.clippings_subdir / "_resources"
        with self.db.connect() as conn:
            for index in count():
                stem = base_stem if index == 0 else suffixed_stem if index == 1 else f"{suffixed_stem}-{index}"
                rel_path = f"{self.clippings_subdir}/{stem}.md"
                if os.path.lexists(self.vault_root / rel_path) or os.path.lexists(resources / stem):
                    continue
                if not conn.execute(
                    "SELECT 1 FROM articles WHERE relative_path = ? COLLATE NOCASE", (rel_path,)
                ).fetchone():
                    return rel_path, stem

    def _read_owned_markdown(
        self, relative_path: str, norm_url: str, *, digest: str | None = None
    ) -> str | None:
        path = self.vault_root / relative_path
        clippings = (self.vault_root / self.clippings_subdir).resolve()
        if path.is_symlink() or path.parent.resolve() != clippings:
            return None
        try:
            data = path.read_bytes()
            text = data.decode("utf-8")
        except (OSError, UnicodeError):
            return None
        if digest and hashlib.sha256(data).hexdigest() != digest:
            return None
        parsed = parse_markdown_document(text)
        source = str(parsed.fields.get("source") or "")
        return text if parsed.frontmatter_valid and normalize_url(source) == norm_url else None

    def _download_images(
        self,
        stem: str,
        images: list[ImageAsset],
    ) -> tuple[dict[str, str], list[str]]:
        saved_images: dict[str, str] = {}
        missing_images: list[str] = []
        res_dir = self.vault_root / self.clippings_subdir / "_resources" / stem
        res_dir_created = False

        for img in images:
            try:
                if img.local_bytes is not None:
                    data = img.local_bytes
                    ext = img.ext or _infer_image_ext(img.url, None, data)
                else:
                    data, ext = self.image_fetcher(img.url)
                    ext = ext or _infer_image_ext(img.url, None, data)
                digest = hashlib.md5(data).hexdigest()
                if not re.fullmatch(r"[a-zA-Z0-9]+", ext):
                    raise ValueError("invalid image extension")
                filename = f"{digest}_MD5.{ext}"
                if not res_dir_created:
                    if res_dir.is_symlink() or res_dir.parent.is_symlink():
                        raise ValueError("resource directory must be local to the clipping")
                    res_dir.mkdir(parents=True, exist_ok=True)
                    res_dir_created = True
                target = res_dir / filename
                tmp_target = res_dir / f".{filename}.{uuid.uuid4().hex[:6]}.tmp"
                tmp_target.write_bytes(data)
                tmp_target.replace(target)

                saved_images[img.url] = f"{self.clippings_subdir}/_resources/{stem}/{filename}"
            except Exception:
                missing_images.append(img.url)

        return saved_images, missing_images

    @staticmethod
    def _rewrite_summary_images(summary: str, images: dict[str, str]) -> str:
        """Localize standalone figures selected by the author, retaining each caption."""
        def replace(match: re.Match[str]) -> str:
            indent, caption, url = match.groups()
            path = images.get(url)
            if not path:
                return match.group()
            figure = f"{indent}![[{path}]]"
            return f"{figure}\n{indent}*{caption}*" if caption else figure

        return re.sub(r"^([ \t]*)!\[([^\]\n]*)\]\((.+)\)[ \t]*$", replace, summary, flags=re.MULTILINE)

    @staticmethod
    def _rewrite_image_links(body: str, images: dict[str, str], *, append_missing: bool) -> str:
        for url, relative_path in images.items():
            embed = f"![[{relative_path}]]"
            pattern = re.compile(r"!\[[^\]]*\]\(" + re.escape(url) + r"\)")
            body, matches = pattern.subn(lambda _: embed, body)
            if append_missing and not matches:
                if url in body:
                    body = body.replace(url, embed)
                else:
                    body = body.rstrip("\n") + f"\n\n{embed}\n"
        return body

    def save(
        self,
        payload: ClippingPayload,
        *,
        trace_id: str | None = None,
        _simulate_crash_before_db_commit: bool = False,
    ) -> SaveResult:
        t0 = time.monotonic()
        norm_url = normalize_url(payload.source_url)
        if not norm_url:
            raise ValueError(f"invalid source_url: {payload.source_url!r}")

        tid = (
            self.logger.start_operation(
                "writer",
                "save_clipping",
                trace_id=trace_id,
                fields={"normalizedUrl": norm_url},
            )
            if self.logger
            else (trace_id or "")
        )

        try:
            with vault_write_lock(self.vault_root / self.clippings_subdir):
                result = self._save_locked(payload, norm_url, _simulate_crash_before_db_commit=_simulate_crash_before_db_commit)
        except Exception as exc:
            if self.logger:
                self.logger.end_operation(
                    "writer", "save_clipping", trace_id=tid, status="error",
                    duration_ms=int((time.monotonic() - t0) * 1000),
                    error_code="CLIP_SAVE_FAILED", message=str(exc),
                )
            raise
        if self.logger:
            self.logger.end_operation(
                "writer", "save_clipping", trace_id=tid, status="success",
                duration_ms=int((time.monotonic() - t0) * 1000),
                fields={
                    "articleId": result.article_id,
                    "isDuplicate": result.is_duplicate,
                    "missingImageCount": len(result.missing_images),
                    "recovered": result.recovered_from_journal,
                },
            )
        return result

    def _save_locked(
        self,
        payload: ClippingPayload,
        norm_url: str,
        *,
        _simulate_crash_before_db_commit: bool = False,
    ) -> SaveResult:
        now = utc_now_iso()
        # 1. Check if already indexed by normalized_url
        with self.db.connect() as conn:
            existing = conn.execute(
                "SELECT * FROM articles WHERE normalized_url = ? AND status != 'pending_retry'",
                (norm_url,),
            ).fetchone()
            if existing is not None:
                abs_path = self.vault_root / existing["relative_path"]
                if self._read_owned_markdown(existing["relative_path"], norm_url) is not None:
                    return SaveResult(
                        article_id=existing["id"],
                        relative_path=existing["relative_path"],
                        absolute_path=str(abs_path),
                        obsidian_uri=self._build_obsidian_uri(existing["relative_path"]),
                        is_duplicate=True,
                        summary=existing["summary"],
                        missing_images=json.loads(existing["missing_images_json"] or "[]"),
                    )

            # Check for incomplete operation_journal entry (interrupt recovery!)
            pending_op = conn.execute(
                """
                SELECT * FROM operation_journal
                WHERE op_type = 'clip_save' AND normalized_url = ? AND state IN ('started', 'file_written')
                ORDER BY created_at_utc DESC LIMIT 1
                """,
                (norm_url,),
            ).fetchone()

        recovered_text = None
        if pending_op is not None and pending_op["target_path"]:
            op_payload = json.loads(pending_op["payload_json"] or "{}")
            digest = op_payload.get("content_hash")
            if digest or pending_op["state"] == "file_written":
                recovered_text = self._read_owned_markdown(
                    pending_op["target_path"], norm_url, digest=digest
                )
        recovered = recovered_text is not None
        if recovered:
            md_text = recovered_text
            op_id = pending_op["op_id"]
            target_rel = pending_op["target_path"]
            missing_images = list(op_payload.get("missing_images", []))
            saved_images = list(op_payload.get("saved_images", []))
            fields = parse_markdown_document(md_text).fields
            created_date = str(fields.get("created") or payload.created_date or dt.date.today().isoformat())
            tags_list = fields.get("tags") if isinstance(fields.get("tags"), list) else []
        else:
            if pending_op is not None:
                with self.db.connect() as conn:
                    conn.execute(
                        "UPDATE operation_journal SET state = 'failed', error_code = ?, updated_at_utc = ? WHERE op_id = ?",
                        ("CLIP_RECOVERY_TARGET_UNVERIFIED", now, pending_op["op_id"]),
                    )
            op_id = f"op-{uuid.uuid4().hex[:12]}"
            target_rel, stem = self._choose_relative_path(payload.title, norm_url)
            md_text, fields, created_date, tags_list, saved_images, missing_images = self._prepare_and_write_file(
                op_id, payload, norm_url, target_rel, stem, now
            )
        target_abs = self.vault_root / target_rel

        if _simulate_crash_before_db_commit:
            raise RuntimeError("simulated crash after file_written before db_committed")

        # 3. Commit SQLite index and mark operation_journal completed
        content_hash = hashlib.sha256(md_text.encode("utf-8")).hexdigest()
        source_type = payload.source_type or detect_source_type(payload.source_url)
        summary_text = (fields.get("summary") or payload.summary or "").strip() or None
        authors = fields.get("author") if isinstance(fields.get("author"), list) else list(payload.authors)

        with self.db.connect() as conn:
            # Re-check pending_retry row so retries reuse the same article_id
            retry_row = conn.execute(
                "SELECT id FROM articles WHERE normalized_url = ?",
                (norm_url,),
            ).fetchone()
            if retry_row is not None:
                article_id = retry_row["id"]
                conn.execute(
                    """
                    UPDATE articles
                    SET source_url = ?, relative_path = ?, title = ?, authors_json = ?,
                        published_date = ?, created_date = ?, description = ?,
                        summary = ?, summary_version = CASE WHEN ? IS NOT NULL THEN summary_version + 1 ELSE summary_version END,
                        status = 'indexed', source_type = ?, missing_images_json = ?,
                        frontmatter_snapshot_json = ?, content_hash = ?, retry_reason = NULL,
                        updated_at_utc = ?
                    WHERE id = ?
                    """,
                    (
                        payload.source_url,
                        target_rel,
                        payload.title,
                        json.dumps(authors, ensure_ascii=False),
                        payload.published_date,
                        created_date,
                        payload.description,
                        summary_text,
                        summary_text,
                        source_type,
                        json.dumps(missing_images, ensure_ascii=False),
                        json.dumps(fields, ensure_ascii=False),
                        content_hash,
                        now,
                        article_id,
                    ),
                )
            else:
                article_id = f"art-{uuid.uuid4().hex[:12]}"
                conn.execute(
                    """
                    INSERT INTO articles (
                        id, source_url, normalized_url, relative_path, title,
                        authors_json, published_date, created_date, description,
                        summary, summary_version, status, source_type,
                        missing_images_json, frontmatter_snapshot_json, last_synced_tags_json,
                        content_hash, created_at_utc, updated_at_utc
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'indexed', ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        article_id,
                        payload.source_url,
                        norm_url,
                        target_rel,
                        payload.title,
                        json.dumps(authors, ensure_ascii=False),
                        payload.published_date,
                        created_date,
                        payload.description,
                        summary_text,
                        1 if summary_text else 0,
                        source_type,
                        json.dumps(missing_images, ensure_ascii=False),
                        json.dumps(fields, ensure_ascii=False),
                        json.dumps(tags_list, ensure_ascii=False),
                        content_hash,
                        now,
                        now,
                    ),
                )

            if self.tag_assign_hook:
                if payload.tag_reasons:
                    for tag in tags_list:
                        self.tag_assign_hook(conn, article_id, [tag], now, source="agent_auto",
                                             rationale=payload.tag_reasons.get(tag, ""))
                else:
                    self.tag_assign_hook(conn, article_id, tags_list, now, source="agent_auto")

            conn.execute(
                """
                UPDATE operation_journal
                SET state = 'completed', updated_at_utc = ?
                WHERE op_id = ?
                """,
                (now, op_id),
            )

        return SaveResult(
            article_id=article_id,
            relative_path=target_rel,
            absolute_path=str(target_abs),
            obsidian_uri=self._build_obsidian_uri(target_rel),
            is_duplicate=False,
            missing_images=missing_images,
            saved_images=saved_images,
            recovered_from_journal=recovered,
            summary=summary_text,
        )

    def _prepare_and_write_file(
        self,
        op_id: str,
        payload: ClippingPayload,
        norm_url: str,
        target_rel: str,
        stem: str,
        now: str,
    ) -> tuple[str, dict[str, object], str, list[str], list[str], list[str]]:
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO operation_journal (op_id, op_type, normalized_url, target_path, state, payload_json, created_at_utc, updated_at_utc)
                VALUES (?, 'clip_save', ?, ?, 'started', '{}', ?, ?)
                """,
                (op_id, norm_url, target_rel, now, now),
            )

        downloaded, missing_images = self._download_images(stem, payload.images)
        rewritten_body = self._rewrite_image_links(payload.body_markdown, downloaded, append_missing=True)
        saved_images = list(downloaded.values())
        created_date = payload.created_date or dt.date.today().isoformat()

        deduped_tags: list[str] = ["clippings"]
        seen_lower = {"clippings"}
        for tag in payload.tags:
            clean = tag.strip().lstrip("#").strip()
            if clean and clean.lower() not in seen_lower:
                deduped_tags.append(clean)
                seen_lower.add(clean.lower())

        fields: dict[str, object] = {
            "title": payload.title,
            "source": payload.source_url,
            "author": list(payload.authors) if payload.authors else None,
            "published": payload.published_date or None,
            "created": created_date,
            "description": payload.description or None,
            "tags": deduped_tags,
            "summary": self._rewrite_summary_images(payload.summary.strip(), downloaded) if payload.summary else None,
        }
        md_text = render_markdown_document(fields, rewritten_body)

        target_abs = self.vault_root / target_rel
        operation_payload = {
            "saved_images": saved_images,
            "missing_images": missing_images,
            "content_hash": hashlib.sha256(md_text.encode("utf-8")).hexdigest(),
        }
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE operation_journal SET payload_json = ?, updated_at_utc = ? WHERE op_id = ?",
                (json.dumps(operation_payload, ensure_ascii=False), utc_now_iso(), op_id),
            )

        tmp_md = target_abs.with_name(f".{target_abs.name}.{uuid.uuid4().hex[:6]}.tmp")
        try:
            tmp_md.write_text(md_text, encoding="utf-8")
            # Publish the complete file without replacing a note created outside Scout.
            os.link(tmp_md, target_abs)
        finally:
            tmp_md.unlink(missing_ok=True)

        with self.db.connect() as conn:
            conn.execute(
                """
                UPDATE operation_journal
                SET state = 'file_written', updated_at_utc = ?
                WHERE op_id = ?
                """,
                (
                    utc_now_iso(),
                    op_id,
                ),
            )

        return md_text, fields, created_date, deduped_tags, saved_images, missing_images

    def retry_missing_images(self, article_id: str) -> SaveResult:
        with vault_write_lock(self.vault_root / self.clippings_subdir):
            return self._retry_missing_images_locked(article_id)

    def _retry_missing_images_locked(self, article_id: str) -> SaveResult:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM articles WHERE id = ?", (article_id,)).fetchone()
            if row is None:
                raise KeyError(f"article not found: {article_id}")
            missing = json.loads(row["missing_images_json"] or "[]")
            rel_path = row["relative_path"]

        abs_path = self.vault_root / rel_path
        if not abs_path.exists():
            raise FileNotFoundError(f"clipping file missing on disk: {abs_path}")

        if not missing:
            return SaveResult(
                article_id=article_id,
                relative_path=rel_path,
                absolute_path=str(abs_path),
                obsidian_uri=self._build_obsidian_uri(rel_path),
                missing_images=[],
            )

        stem = Path(rel_path).stem
        norm_url = row["normalized_url"]
        if not norm_url or self._read_owned_markdown(rel_path, norm_url) is None:
            raise ValueError("clipping file no longer matches its indexed source")
        assets = [ImageAsset(url=u) for u in missing]
        downloaded, still_missing = self._download_images(stem, assets)
        latest = self._read_owned_markdown(rel_path, norm_url)
        if latest is None:
            raise ValueError("clipping file changed source during image download")
        lines = latest.splitlines(keepends=True)
        delimiter = next(i for i, line in enumerate(lines[1:], 1) if line.rstrip() == "---")
        prefix = "".join(lines[: delimiter + 1])
        body = "".join(lines[delimiter + 1 :])
        # Restrict edits to the literal summary block written by Scout. A memo
        # or other property can contain exactly the same Markdown reference.
        repaired = re.sub(
            r"^summary:[ \t]*\|-?[ \t]*\n(?:[ \t].*\n|\n)*",
            lambda block: self._rewrite_summary_images(block.group(), downloaded),
            prefix,
            flags=re.MULTILINE,
        )
        new_text = repaired + self._rewrite_image_links(body, downloaded, append_missing=False)
        summary = parse_markdown_document(new_text).fields["summary"].strip() if repaired != prefix else None
        if new_text != latest:
            tmp_md = abs_path.with_name(f".{abs_path.name}.{uuid.uuid4().hex[:6]}.tmp")
            try:
                tmp_md.write_text(new_text, encoding="utf-8")
                if self._read_owned_markdown(rel_path, norm_url) != latest:
                    raise ValueError("clipping file was edited during image retry")
                tmp_md.replace(abs_path)
            finally:
                tmp_md.unlink(missing_ok=True)

        content_hash = hashlib.sha256(new_text.encode("utf-8")).hexdigest()
        now = utc_now_iso()
        with self.db.connect() as conn:
            conn.execute(
                """
                UPDATE articles
                SET missing_images_json = ?, content_hash = ?, updated_at_utc = ?,
                    summary = COALESCE(?, summary),
                    summary_version = summary_version + CASE WHEN ? IS NOT NULL AND summary IS NOT ? THEN 1 ELSE 0 END
                WHERE id = ?
                """,
                (json.dumps(still_missing, ensure_ascii=False), content_hash, now, summary, summary, summary, article_id),
            )

        return SaveResult(
            article_id=article_id,
            relative_path=rel_path,
            absolute_path=str(abs_path),
            obsidian_uri=self._build_obsidian_uri(rel_path),
            saved_images=list(downloaded.values()),
            missing_images=still_missing,
        )

    def record_pending_retry(
        self,
        source_url: str,
        reason: str,
        *,
        title: str | None = None,
        source_type: str | None = None,
    ) -> str:
        """Records an unretrieved/blocked URL in SQLite without writing broken HTML to Obsidian."""
        norm_url = normalize_url(source_url)
        if not norm_url:
            raise ValueError(f"invalid source_url: {source_url!r}")
        now = utc_now_iso()
        resolved_type = source_type or detect_source_type(source_url)
        with self.db.connect() as conn:
            existing = conn.execute(
                "SELECT id FROM articles WHERE normalized_url = ?",
                (norm_url,),
            ).fetchone()
            if existing:
                article_id = existing["id"]
                conn.execute(
                    """
                    UPDATE articles
                    SET status = 'pending_retry', retry_reason = ?, source_type = ?, updated_at_utc = ?
                    WHERE id = ?
                    """,
                    (reason, resolved_type, now, article_id),
                )
                return article_id

            article_id = f"art-{uuid.uuid4().hex[:12]}"
            placeholder_path = f"pending://{article_id}"
            conn.execute(
                """
                INSERT INTO articles (
                    id, source_url, normalized_url, relative_path, title,
                    created_date, status, source_type, retry_reason,
                    created_at_utc, updated_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, 'pending_retry', ?, ?, ?, ?)
                """,
                (
                    article_id,
                    source_url,
                    norm_url,
                    placeholder_path,
                    title or source_url,
                    dt.date.today().isoformat(),
                    resolved_type,
                    reason,
                    now,
                    now,
                ),
            )
            return article_id
