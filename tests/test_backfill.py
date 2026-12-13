import tempfile
import unittest
from pathlib import Path

from core.clipper import ScoutClipper
from core.db import ScoutDatabase
from core.extractor import ExtractedDocument
from core.frontmatter import parse_markdown_document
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
