import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from core.clipper import ScoutClipper
from core.db import ScoutDatabase
from core.extractor import ExtractedDocument
from core.frontmatter import parse_markdown_document
from core.recommender import RecommendationService
from core.scanner import ClippingScanner


class TestBackfill(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.db = ScoutDatabase(self.root / "test.sqlite3")
        self.db.migrate()
        self.vault = self.root / "vault"
        self.folder = self.vault / "Clippings"
        self.folder.mkdir(parents=True)
        self.scanner = ClippingScanner(self.db, self.vault)

    def test_retry_success_gets_short_excerpt_fallback_tag_and_recommendation(self):
        url = "https://example.org/night"
        def extract(url, html):
            return ExtractedDocument("夜色", url, html, blocked_reason=None if html else "blocked")

        clipper = ScoutClipper(self.db, self.vault, source_extractors={"webpage": extract})
        pending = clipper.clip_url(url, provided_html="")
        self.assertEqual(pending.status, "pending_retry")
        self.assertFalse(pending.tags)
        self.assertIsNone(pending.summary)
        self.assertIsNone(pending.recommendation_tier)
        result = clipper.clip_url(url, provided_html="夜雨初停。", provided_tags=[])
        self.assertEqual(result.article_id, pending.article_id)
        self.assertEqual(result.summary, "**原文摘录**\n\n夜雨初停。")
        self.assertEqual(result.tags, ["其他"])
        self.assertIn(result.recommendation_tier, ("精读", "略读", "仅需了解"))
        doc = parse_markdown_document((self.vault / result.relative_path).read_text())
        self.assertIn("其他", doc.fields["tags"])
        self.assertEqual(doc.fields["summary"], result.summary)

    def test_rescan_fills_legacy_with_and_without_source_once(self):
        body = "实验团队完成三组对照实验，召回率由 52% 提高到 80%。\n"
        local = self.folder / "缺少属性的存量笔记.md"
        local.write_text(body)
        online = self.folder / "历史文章.md"
        prefix = "---\r\nsource: https://example.org/a\r\ncreated: 2025-01-02\r\n# 备注\r\nmemo: 保留\r\n"
        online.write_bytes((prefix + "tags: [clippings]\r\n---\r\n\r\n" + body).encode())
        report = self.scanner.scan()
        self.assertFalse(report.errors)
        snapshots = {p: p.read_bytes() for p in (local, online)}
        self.assertTrue(snapshots[online].startswith(prefix.encode()))
        for path, content in snapshots.items():
            doc = parse_markdown_document(content.decode())
            self.assertIn("研究", doc.fields.get("tags", []))
            self.assertIn("80%", doc.fields["summary"])
            self.assertTrue(content.endswith(body.encode()))
        self.assertNotIn("source", parse_markdown_document(local.read_text()).fields)
        self.scanner.scan()
        with self.db.connect() as conn:
            rows = conn.execute("SELECT a.*, r.tier, r.rationale FROM articles a "
                                "LEFT JOIN recommendations r ON a.id=r.article_id").fetchall()
            self.assertEqual(len(rows), 2)
            self.assertEqual({row["status"] for row in rows}, {"indexed", "needs_metadata"})
            for row in rows:
                path = self.vault / row["relative_path"]
                self.assertEqual(path.read_bytes(), snapshots[path])
                self.assertEqual(row["summary"], parse_markdown_document(path.read_text()).fields["summary"])
                self.assertEqual(row["summary_version"], 1)
                self.assertIn(row["tier"], ("精读", "略读", "仅需了解"))
                self.assertTrue(row["rationale"])
                tag = conn.execute("SELECT source FROM article_tags a JOIN tags t ON a.tag_id=t.id "
                                   "WHERE article_id=? AND t.name='研究'", (row["id"],)).fetchone()
                self.assertEqual(tag["source"], "agent_auto")

    def test_existing_record_and_manual_edits_survive_rescan(self):
        path = self.folder / "旧笔记.md"
        path.write_text("---\ntags: [我的分类]\n---\n")
        self.scanner.scan()
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM articles").fetchone()
            self.assertIsNone(row["summary"])
        service = RecommendationService(self.db)
        service.recommend_article(row["id"])
        path.write_text(path.read_text() + "这是一次关于数据处理的对照实验，有三组结果。")
        self.scanner.scan()
        doc = parse_markdown_document(path.read_text())
        self.assertTrue(doc.fields.get("summary"))
        self.assertEqual(doc.fields["tags"], ["我的分类"])
        with self.db.connect() as conn:
            current = conn.execute("SELECT tier FROM recommendations WHERE article_id=? AND is_current=1",
                                   (row["id"],)).fetchone()
            self.assertNotEqual(current["tier"], "待总结")
        service.override_recommendation(row["id"], "精读", reason="我的选择")
        text = "---\nsummary: 手工概要\ntags: [我的分类]\nmemo: 原值\n---\n正文"
        path.write_text(text)
        self.scanner.scan()
        self.assertEqual(path.read_text(), text)
        with self.db.connect() as conn:
            current = conn.execute("SELECT * FROM recommendations WHERE is_current=1").fetchone()
            self.assertEqual(current["override_reason"], "我的选择")
            self.assertTrue(current["is_manual_override"])

    def test_do_not_restore_a_removed_tag(self):
        path = self.folder / "研究.md"
        path.write_text("---\ntags: [clippings, 研究]\nsummary: 手写\n---\n对照实验。")
        self.scanner.scan()
        edited = path.read_text().replace("[clippings, 研究]", "[clippings]")
        path.write_text(edited)
        for _ in range(2):
            self.scanner.scan()
            self.assertEqual(path.read_text(), edited)
            with self.db.connect() as conn:
                self.assertEqual(conn.execute("SELECT suppressed FROM article_tags a JOIN tags t "
                                              "ON a.tag_id=t.id WHERE t.name='研究'").fetchone()[0], 1)

    def test_concurrent_edit_preserves_last_known_index_and_other_files_progress(self):
        path = self.folder / "a.md"
        path.write_text("---\nsummary: 原概要\ntags: [手工]\n---\n正文")
        self.scanner.scan()
        path.write_text("---\ntags: [手工]\n---\n正文")
        other = self.folder / "b.md"
        other.write_text("另一个笔记的正文。")
        original = Path.read_bytes

        def edit(note):
            if note == path:
                path.write_text("---\nsummary: 最新概要\ntags: [手工]\n---\n修改的正文")
            return original(note)

        with patch.object(Path, "read_bytes", edit):
            report = self.scanner.scan()
        self.assertTrue(report.errors)
        self.assertIn("最新概要", path.read_text())
        with self.db.connect() as conn:
            self.assertEqual(conn.execute("SELECT summary FROM articles WHERE title='a'").fetchone()[0], "原概要")
        self.assertIn("原文摘录", other.read_text())
        self.scanner.scan()
        with self.db.connect() as conn:
            self.assertEqual(conn.execute("SELECT summary FROM articles WHERE title='a'").fetchone()[0], "最新概要")

    def test_malformed_or_linked_note_cannot_be_rewritten(self):
        outside = self.root / "private.md"
        outside.write_text("不可更改")
        (self.folder / "link.md").symlink_to(outside)
        broken = self.folder / "bad.md"
        broken.write_text("---\ntags:\n    - sample\n")
        report = self.scanner.scan()
        self.assertEqual(outside.read_text(), "不可更改")
        self.assertEqual(broken.read_text(), "---\ntags:\n    - sample\n")
        self.assertEqual(len(report.errors), 2)
