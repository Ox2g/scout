import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from core.cli import main
from core.db import ScoutDatabase
from core.scanner import ClippingScanner


class ArticleActions(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.vault = self.root / "vault"
        self.folder = self.vault / "Clippings"
        self.folder.mkdir(parents=True)
        self.file = self.folder / "本地文章.md"
        self.file.write_text("正文", encoding="utf-8")
        self.db = ScoutDatabase(self.root / "scout.sqlite3")
        self.db.migrate()
        self.scanner = ClippingScanner(self.db, self.vault)
        self.scanner.scan()

    def rows(self):
        with self.db.connect() as db:
            return db.execute("SELECT * FROM articles ORDER BY relative_path").fetchall()

    def act(self, action, *rows):
        data = [{k: row[k] for k in ("id", "relative_path", "status", "content_hash")} for row in rows]
        args = ["--vault", str(self.vault), "--db", str(self.db.db_path),
                "--log-dir", str(self.root / "logs"), "article", action]
        with patch("sys.stdin", io.StringIO(json.dumps(data))), redirect_stdout(io.StringIO()):
            return main(args)

    def test_choices_persist_until_restored_or_issue_changes(self):
        for choice in ("ignore", "original"):
            with self.subTest(choice=choice):
                self.assertEqual(self.act(choice, *self.rows()), 0)
                for _ in range(2):
                    self.scanner.scan()
                    self.assertEqual(self.rows()[0]["attention_choice"], choice)
                self.assertEqual(self.act("restore", *self.rows()), 0)
                self.assertIsNone(self.rows()[0]["attention_choice"])
                self.assertEqual(self.file.read_text(), "正文")
        self.assertEqual(self.act("original", *self.rows()), 0)
        self.file.rename(self.root / "away.md")
        self.scanner.scan()
        self.assertIsNone(self.rows()[0]["attention_choice"])

    def test_batch_is_atomic_and_requires_current_pending_rows(self):
        (self.folder / "a.md").write_text("A")
        self.scanner.scan()
        before = self.rows()
        self.file.write_text("---\nsource: https://example.org\n---\n正文")
        self.scanner.scan()
        self.assertNotEqual(self.act("ignore", *before), 0)
        self.assertNotEqual(self.act("original", self.rows()[1]), 0)
        self.assertTrue(all(r["attention_choice"] is None for r in self.rows()))
        self.file.rename(self.root / "away.md")
        self.scanner.scan()
        self.assertNotEqual(self.act("original", self.rows()[1]), 0)
        self.assertEqual(self.act("ignore", *self.rows()), 0)
        self.assertEqual([r["attention_choice"] for r in self.rows()], ["ignore", "ignore"])
