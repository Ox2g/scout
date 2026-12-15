"""Unified Scout CLI entry point for all Agent hosts (Codex, WorkBuddy, DeepSeek Harness, Antigravity)."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from dataclasses import asdict
from pathlib import Path

from core.article_actions import apply_action
from core import trash
from core.clipper import ScoutClipper, is_clipped
from core.config import load_config
from core.db import ScoutDatabase
from core.logging_utils import ScoutLogger
from core.recommender import RecommendationService
from core.scanner import ClippingScanner
from core.tags_sync import TagSyncService
from core.taxonomy import TaxonomyService


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="scout", description="Scout local clipping, indexing, and recommendation CLI")
    parser.add_argument("--config", help="Path to config.toml")
    parser.add_argument("--vault", help="Override Obsidian vault root directory")
    parser.add_argument("--clippings-subdir", help="Override the folder under the vault root")
    parser.add_argument("--db", help="Override SQLite database path")
    parser.add_argument("--log-dir", help="Override structured log directory")
    parser.add_argument("--trace-id", help="Trace ID propagated from caller")
    parser.add_argument("--host", default="local", help="Calling Agent host identifier")

    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("migrate", help="Run SQLite migrations and seed defaults")
    sub.add_parser("trash").add_argument("action", choices=["list", "recover", "purge"])
    scan = sub.add_parser("scan", help="Sync Clippings and fill missing tags, summaries and recommendations")
    scan.add_argument("--counts-only", action="store_true", help="Return compact scan counts for the desktop app")
    article = sub.add_parser("article", help="Manage articles using selection snapshots on stdin (JSON)")
    article.add_argument("action", choices=["ignore", "restore", "original", "delete"])

    check = sub.add_parser("check-url", help="Check the local index before opening a URL")
    check.add_argument("url", help="Article source URL")
    check.add_argument("--alias", action="append", default=[], help="Also check a known alternate URL for this article")

    clip_p = sub.add_parser("clip", help="Clip a URL or captured HTML into Obsidian and SQLite")
    clip_p.add_argument("url", help="Article source URL")
    clip_p.add_argument("--html-file", help="Optional path to HTML captured from user browser")
    clip_p.add_argument("--summary", help="Optional Agent-authored Chinese summary")
    clip_p.add_argument("--tags", help="Optional comma-separated tags")
    clip_p.add_argument("--created-date", help="Optional YYYY-MM-DD collection date")

    retry_p = sub.add_parser("retry-images", help="Retry downloading missing images for an article")
    retry_p.add_argument("article_id", help="Article ID")

    rec_p = sub.add_parser("recommend", help="Generate or refresh recommendation for an article")
    rec_p.add_argument("article_id", help="Article ID")

    ovr_p = sub.add_parser("override", help="Manually override an article's recommendation tier")
    ovr_p.add_argument("article_id", help="Article ID")
    ovr_p.add_argument("tier", choices=["精读", "略读", "仅需了解"], help="Target reading tier")
    ovr_p.add_argument("--reason", default="", help="Optional reason for override")

    pref_p = sub.add_parser("prefer", help="Record an explicit reading preference")
    pref_p.add_argument("statement", help="User preference statement")
    pref_p.add_argument("--tags", "--topics", dest="topics", default="", help="Comma-separated tags")
    pref_p.add_argument("--formats", default="", help=argparse.SUPPRESS)
    pref_p.add_argument("--direction", default="boost", choices=["boost", "demote", "pin_tier"])
    pref_p.add_argument("--target-tier", default="精读", choices=["精读", "略读", "仅需了解"])
    pref_p.add_argument("--valid-until", help="Optional UTC ISO-8601 expiry timestamp")

    pol_hist = sub.add_parser("policy-history", help="Inspect recommendation policy history and evidence")
    pol_hist.add_argument("--limit", type=int, default=10)

    pol_rb = sub.add_parser("policy-rollback", help="Roll back an automated policy version")
    pol_rb.add_argument("version", type=int, help="Target auto_learn policy version to roll back")
    pol_rb.add_argument("--reason", default="用户撤回自动策略调整")

    tc = sub.add_parser("tag-create", help="Create a new topic category in SQLite")
    tc.add_argument("name")
    tc.add_argument("--definition", required=True)
    tc.add_argument("--aliases", default="")
    tc.add_argument("--boundary", default="")

    tr = sub.add_parser("tag-reclassify", help="Preview or execute historical reclassification for a tag")
    tr.add_argument("--version", type=int, required=True)
    tr.add_argument("--tag", required=True)
    tr.add_argument("--preview", action="store_true")

    tm = sub.add_parser("tag-merge", help="Merge source category into target category keeping old name as alias")
    tm.add_argument("source")
    tm.add_argument("target")

    trb = sub.add_parser("tag-rollback", help="Roll back automated changes from a taxonomy version")
    trb.add_argument("version", type=int)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    cfg = load_config(
        args.config, vault_root=args.vault, db_path=args.db, log_dir=args.log_dir,
        clippings_subdir=args.clippings_subdir,
    )
    if args.command == "check-url":
        try:
            duplicate = any(is_clipped(cfg.db_path, cfg.vault_root, url) for url in [args.url, *args.alias])
        except (ValueError, OSError, sqlite3.Error) as exc:
            print(json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False))
            return 2
        result = {"status": "duplicate", "message": "已收录"} if duplicate else {"status": "not_found"}
        print(json.dumps(result, ensure_ascii=False))
        return 0

    logger = ScoutLogger(log_dir=cfg.log_dir)
    db = ScoutDatabase(cfg.db_path)
    db.migrate()

    if args.command == "migrate":
        print(json.dumps({"status": "ok", "db": str(cfg.db_path)}, ensure_ascii=False))
        return 0

    if args.command == "trash":
        try:
            if args.action == "list":
                print(json.dumps(trash.entries(db, cfg.vault_root)))
            else:
                operation = trash.recover if args.action == "recover" else trash.purge
                operation(db, cfg.vault_root, json.load(sys.stdin))
                print(json.dumps({"status": "ok"}))
            return 0
        except (ValueError, OSError, sqlite3.Error) as exc:
            print(json.dumps({"error": str(exc)}))
            return 2

    if args.command == "article":
        try:
            result = apply_action(db, cfg.vault_root, args.action, json.load(sys.stdin))
            if args.action == "delete":
                print(json.dumps(result))
        except (ValueError, OSError) as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            return 2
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
        if args.counts_only:
            print(json.dumps({"completed": report.completed_count, "errors": len(report.errors)}))
        else:
            print(json.dumps(asdict(report), ensure_ascii=False))
        return 0

    if args.command == "clip":
        provided_html = Path(args.html_file).read_text(encoding="utf-8") if args.html_file else None
        provided_tags = [t.strip() for t in args.tags.split(",") if t.strip()] if args.tags else None
        rec_svc = RecommendationService(db, logger=logger)
        clipper = ScoutClipper(
            db=db,
            vault_root=cfg.vault_root,
            clippings_subdir=cfg.clippings_subdir,
            logger=logger,
            recommender=rec_svc,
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

    if args.command == "recommend":
        rec_svc = RecommendationService(db, logger=logger)
        res = rec_svc.recommend_article(args.article_id, source_host=args.host, trace_id=args.trace_id)
        print(json.dumps(asdict(res), ensure_ascii=False))
        return 0

    if args.command == "override":
        rec_svc = RecommendationService(db, logger=logger)
        res = rec_svc.override_recommendation(args.article_id, args.tier, reason=args.reason, source_host=args.host)
        print(json.dumps(asdict(res), ensure_ascii=False))
        return 0

    if args.command == "prefer":
        rec_svc = RecommendationService(db, logger=logger)
        topics = [t.strip() for t in args.topics.split(",") if t.strip()]
        formats = [f.strip() for f in args.formats.split(",") if f.strip()]
        pref_id = rec_svc.add_explicit_preference(
            statement=args.statement,
            scope_topics=topics,
            content_formats=formats,
            direction=args.direction,
            target_tier=args.target_tier,
            valid_until_utc=args.valid_until,
            source_host=args.host,
        )
        print(json.dumps({"preference_id": pref_id}, ensure_ascii=False))
        return 0

    if args.command == "policy-history":
        rec_svc = RecommendationService(db, logger=logger)
        print(json.dumps(rec_svc.inspect_policy_history(limit=args.limit), ensure_ascii=False))
        return 0

    if args.command == "policy-rollback":
        rec_svc = RecommendationService(db, logger=logger)
        print(json.dumps(rec_svc.rollback_policy(args.version, source_host=args.host, reason=args.reason), ensure_ascii=False))
        return 0

    if args.command == "tag-create":
        tax = TaxonomyService(db, vault_root=cfg.vault_root, logger=logger)
        aliases = [a.strip() for a in args.aliases.split(",") if a.strip()]
        res = tax.create_category(name=args.name, definition=args.definition, aliases=aliases, boundary_note=args.boundary)
        print(json.dumps(res, ensure_ascii=False))
        return 0

    if args.command == "tag-reclassify":
        tax = TaxonomyService(db, vault_root=cfg.vault_root, logger=logger)
        if args.preview:
            res = tax.preview_reclassify(target_tag_name=args.tag)
        else:
            res = tax.reclassify_history(taxonomy_version=args.version, target_tag_name=args.tag)
        print(json.dumps(res, ensure_ascii=False))
        return 0

    if args.command == "tag-merge":
        tax = TaxonomyService(db, vault_root=cfg.vault_root, logger=logger)
        res = tax.merge_categories(source_name=args.source, target_name=args.target)
        print(json.dumps(res, ensure_ascii=False))
        return 0

    if args.command == "tag-rollback":
        tax = TaxonomyService(db, vault_root=cfg.vault_root, logger=logger)
        res = tax.rollback_version(args.version)
        print(json.dumps(res, ensure_ascii=False))
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
