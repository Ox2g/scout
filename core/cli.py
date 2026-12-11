"""Unified Scout CLI entry point for all Agent hosts (Codex, WorkBuddy, DeepSeek Harness, Antigravity)."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from core.clipper import ScoutClipper
from core.config import load_config
from core.db import ScoutDatabase
from core.logging_utils import ScoutLogger
from core.scanner import ClippingScanner
from core.tags_sync import TagSyncService


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="scout", description="Scout local clipping, indexing, and recommendation CLI")
    parser.add_argument("--config", help="Path to config.toml")
    parser.add_argument("--vault", help="Override Obsidian vault root directory")
    parser.add_argument("--db", help="Override SQLite database path")
    parser.add_argument("--log-dir", help="Override structured log directory")
    parser.add_argument("--trace-id", help="Trace ID propagated from caller")
    parser.add_argument("--host", default="local", help="Calling Agent host identifier")

    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("migrate", help="Run SQLite migrations and seed defaults")
    sub.add_parser("scan", help="Scan Clippings/ directory and sync manual Markdown tags")

    clip_p = sub.add_parser("clip", help="Clip a URL or captured HTML into Obsidian and SQLite")
    clip_p.add_argument("url", help="Article source URL")
    clip_p.add_argument("--html-file", help="Optional path to HTML captured from user browser")
    clip_p.add_argument("--summary", help="Optional Agent-authored Chinese summary")
    clip_p.add_argument("--tags", help="Optional comma-separated tags")
    clip_p.add_argument("--created-date", help="Optional YYYY-MM-DD collection date")

    retry_p = sub.add_parser("retry-images", help="Retry downloading missing images for an article")
    retry_p.add_argument("article_id", help="Article ID")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    cfg = load_config(args.config, vault_root=args.vault, db_path=args.db, log_dir=args.log_dir)
    logger = ScoutLogger(log_dir=cfg.log_dir)
    db = ScoutDatabase(cfg.db_path)
    db.migrate()

    if args.command == "migrate":
        print(json.dumps({"status": "ok", "db": str(cfg.db_path)}, ensure_ascii=False))
        return 0

    if args.command == "scan":
        tag_svc = TagSyncService(db)
        scanner = ClippingScanner(
            db=db,
            vault_root=cfg.vault_root,
            clippings_subdir=cfg.clippings_subdir,
            logger=logger,
            tag_sync_hook=tag_svc.sync_from_frontmatter,
        )
        report = scanner.scan(trace_id=args.trace_id)
        print(json.dumps(asdict(report), ensure_ascii=False))
        return 0

    if args.command == "clip":
        provided_html = Path(args.html_file).read_text(encoding="utf-8") if args.html_file else None
        provided_tags = [t.strip() for t in args.tags.split(",") if t.strip()] if args.tags else None
        clipper = ScoutClipper(
            db=db,
            vault_root=cfg.vault_root,
            clippings_subdir=cfg.clippings_subdir,
            logger=logger,
        )
        res = clipper.clip_url(
            args.url,
            provided_html=provided_html,
            provided_summary=args.summary,
            provided_tags=provided_tags,
            created_date=args.created_date,
            source_host=args.host,
            trace_id=args.trace_id,
        )
        print(json.dumps(asdict(res), ensure_ascii=False))
        return 0 if res.status in {"clipped", "duplicate"} else 2

    if args.command == "retry-images":
        clipper = ScoutClipper(db=db, vault_root=cfg.vault_root, clippings_subdir=cfg.clippings_subdir, logger=logger)
        res = clipper.writer.retry_missing_images(args.article_id)
        print(json.dumps(asdict(res), ensure_ascii=False))
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
