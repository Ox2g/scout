import fcntl
import io
import os
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from core.cli import main
from core.db import ScoutDatabase
from core.scanner import ClippingScanner
from core.writer import ClippingWriter


class ArticleActions(unittest.TestCase):
    def test_purge_rechecks_each_file_after_the_first_unlink(self):
        image = self.folder / "_resources" / self.file.stem / "b.png"
        image.parent.mkdir(parents=True)
        image.write_bytes(b"original")
        self.assertEqual(self.act("delete", *self.rows()), 0)
        _, entries = self.trash_action("list", [])
        batch = self.vault / ".trash" / entries[0]["id"]
        replaced = batch / image.relative_to(self.vault)
        unlink = Path.unlink

        def replace_second(path, **kwargs):
            unlink(path, **kwargs)
            if path.name == self.file.name:
                replaced.write_bytes(b"changed by another app")

        with patch.object(Path, "unlink", replace_second):
            self.assertNotEqual(self.trash_action("purge", [batch.name])[0], 0)
        self.assertEqual(replaced.read_bytes(), b"changed by another app")
        replaced.write_bytes(b"original")
        self.assertEqual(self.trash_action("purge", [batch.name])[0], 0)

    def test_purge_checks_snapshot_and_leaves_unowned_files_alone(self):
        self.assertEqual(self.act("delete", *self.rows()), 0)
        _, entries = self.trash_action("list", [])
        batch = self.vault / ".trash" / entries[0]["id"]
        note = batch / "Clippings" / self.file.name
        unrelated = batch / "Clippings" / "other.md"
        unrelated.write_text("other")
        outsider = batch.parent / ("Scout-" + "1" * 32)
        outsider.mkdir()
        (outsider / "other.md").write_text("other")
        ids = [batch.name]
        self.assertNotEqual(self.trash_action("purge", ids + [outsider.name])[0], 0)
        self.assertTrue(note.is_file())
        note.write_text("changed")
        self.assertNotEqual(self.trash_action("purge", ids)[0], 0)
        note.unlink()
        note.symlink_to(unrelated)
        self.assertNotEqual(self.trash_action("purge", ids)[0], 0)
        note.unlink()
        note.write_text(self.original)
        self.assertEqual(self.trash_action("purge", ids)[0], 0)
        self.assertFalse(note.exists())
        self.assertEqual(unrelated.read_text(), "other")
        self.assertEqual((outsider / "other.md").read_text(), "other")
        self.assertEqual(self.trash_action("list", []), (0, []))

    def trash_action(self, action, ids):
        args = ["--vault", str(self.vault), "--db", str(self.db.db_path),
                "--log-dir", str(self.root / "logs"), "trash", action]
        out = io.StringIO()
        with patch("sys.stdin", io.StringIO(json.dumps(ids))), redirect_stdout(out):
            code = main(args)
        return code, json.loads(out.getvalue())

    def test_trash_restores_files_and_index_without_overwrite(self):
        before = self.rows()
        image = self.folder / "_resources" / self.file.stem / "a.png"
        image.parent.mkdir(parents=True)
        image.write_bytes(b"image")
        self.assertEqual(self.act("delete", *before), 0)
        code, entries = self.trash_action("list", [])
        self.assertEqual(code, 0)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["count"], 2)
        ids = [entries[0]["id"]]
        image.write_bytes(b"new")
        self.assertNotEqual(self.trash_action("recover", ids)[0], 0)
        self.assertFalse(self.file.exists())
        self.assertEqual(image.read_bytes(), b"new")
        image.unlink()
        self.assertEqual(self.trash_action("recover", ids)[0], 0)
        self.assertEqual(self.file.read_text(), self.original)
        self.assertEqual(image.read_bytes(), b"image")
        self.assertEqual(self.rows(), before)
        self.assertEqual(self.trash_action("list", []), (0, []))

    def test_mixed_delete_counts_and_rolls_back_stale_batch(self):
        ClippingWriter(self.db, self.vault).record_pending_retry("https://example.org", "blocked")
        rows = self.rows()
        self.assertNotEqual(self.act("delete", *rows, rows[0]), 0)
        self.assertEqual(len(self.rows()), 2)
        self.assertEqual(self.file.read_text(), self.original)
        self.assertEqual(self.act("delete", *rows), 0)
        self.assertEqual(json.loads(self.output.getvalue()), {"moved": 1, "records_only": 1})
        self.assertEqual(self.rows(), [])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.vault = self.root / "vault"
        self.folder = self.vault / "Clippings"
        self.folder.mkdir(parents=True)
        self.file = self.folder / "本地文章.md"
        self.file.write_text("正文", encoding="utf-8")
        self.db = ScoutDatabase(self.root / "scout.sqlite3")
        self.db.migrate()
        self.scanner = ClippingScanner(self.db, self.vault)
        self.scanner.scan()
        self.original = self.file.read_text()
        self.assertTrue(self.original.endswith("正文"))

    def rows(self):
        with self.db.connect() as db:
            return db.execute("SELECT * FROM articles ORDER BY relative_path").fetchall()

    def act(self, action, *rows):
        keys = ("id", "relative_path", "status", "content_hash", "attention_choice")
        data = [{k: row[k] for k in keys} for row in rows]
        args = ["--vault", str(self.vault), "--db", str(self.db.db_path),
                "--log-dir", str(self.root / "logs"), "article", action]
        self.output = io.StringIO()
        with patch("sys.stdin", io.StringIO(json.dumps(data))), redirect_stdout(self.output):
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
                self.assertEqual(self.file.read_text(), self.original)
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

    def test_scan_locks_the_directory_before_reading(self):
        original = Path.read_text

        def read(path, **kwargs):
            if path == self.file:
                fd = os.open(self.folder, os.O_RDONLY)
                try:
                    with self.assertRaises(BlockingIOError):
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                finally:
                    os.close(fd)
            return original(path, **kwargs)

        with patch.object(Path, "read_text", read):
            self.scanner.scan()

    def test_delete_trashes_markdown_and_private_images_and_does_not_reindex(self):
        assets = self.folder / "_resources" / self.file.stem
        assets.mkdir(parents=True)
        (assets / "图 1.png").write_bytes(b"private")
        shared = assets / "共用.jpg"
        shared.write_bytes(b"shared")
        (self.vault / "引用.md").write_text("![[共用.jpg]]")
        (assets / "笔记.txt").write_text("unrelated")
        self.assertEqual(self.act("delete", *self.rows()), 0)
        self.assertFalse(self.file.exists())
        self.assertFalse((assets / "图 1.png").exists())
        self.assertEqual(shared.read_bytes(), b"shared")
        self.assertTrue((assets / "笔记.txt").exists())
        trash = self.vault / ".trash"
        self.assertEqual(next(trash.rglob("图 1.png")).read_bytes(), b"private")
        self.assertEqual(next(trash.rglob(self.file.name)).read_text(), self.original)
        self.scanner.scan()
        self.assertEqual(self.rows(), [])

    def test_missing_and_failed_capture_can_be_removed(self):
        self.file.unlink()
        self.scanner.scan()
        ClippingWriter(self.db, self.vault).record_pending_retry("https://example.org", "blocked")
        for row in self.rows():
            self.assertEqual(self.act("delete", row), 0)
        self.assertEqual(self.rows(), [])

    def test_stale_or_unsafe_deletion_keeps_record(self):
        old = self.rows()[0]
        self.file.write_text("新内容")
        self.assertNotEqual(self.act("delete", old), 0)
        self.scanner.scan()
        self.assertNotEqual(self.act("delete", old), 0)
        outside = self.root / "outside.md"
        self.file.rename(outside)
        self.file.symlink_to(outside)
        self.assertNotEqual(self.act("delete", *self.rows()), 0)
        self.assertTrue(self.file.is_symlink())
        self.assertTrue(outside.read_text().endswith("新内容"))
        self.assertEqual(len(self.rows()), 1)

    def test_failed_move_restores_files_and_record(self):
        assets = self.folder / "_resources" / self.file.stem
        assets.mkdir(parents=True)
        image = assets / "a.png"
        image.write_bytes(b"image")
        rename = Path.rename

        def fail_second(path, target):
            if path == image:
                raise OSError("busy")
            return rename(path, target)

        with patch.object(Path, "rename", fail_second):
            self.assertNotEqual(self.act("delete", *self.rows()), 0)
        self.assertEqual(self.file.read_text(), self.original)
        self.assertEqual(image.read_bytes(), b"image")
        self.assertEqual(len(self.rows()), 1)

    def test_reject_changed_choice(self):
        stale = self.rows()[0]
        self.assertEqual(self.act("original", stale), 0)
        self.assertNotEqual(self.act("ignore", stale), 0)

    def test_last_moment_edit_rolls_back_delete(self):
        self.assertEqual(self.act("original", *self.rows()), 0)
        rename = Path.rename

        def edit(path, target):
            if path == self.file:
                path.write_text("Obsidian 刚刚保存")
            return rename(path, target)

        with patch.object(Path, "rename", edit):
            self.assertNotEqual(self.act("delete", *self.rows()), 0)
        self.assertEqual(self.file.read_text(), "Obsidian 刚刚保存")
        self.assertEqual(self.rows()[0]["attention_choice"], "original")

    def test_refuses_symlinked_resource_folder_and_trash(self):
        outside = self.root / "other"
        outside.mkdir()
        image = outside / "a.png"
        image.write_bytes(b"image")
        for link in (self.folder / "_resources", self.vault / ".trash"):
            link.symlink_to(outside)
            self.assertNotEqual(self.act("delete", *self.rows()), 0)
            self.assertTrue(self.file.exists())
            self.assertEqual(image.read_bytes(), b"image")
            link.unlink()

    def test_encoded_image_reference_is_shared(self):
        assets = self.folder / "_resources" / self.file.stem
        assets.mkdir(parents=True)
        image = assets / "图 1.png"
        image.write_bytes(b"image")
        (self.vault / "elsewhere.md").write_text("![](Clippings/_resources/本地文章/%E5%9B%BE%201.png)")
        self.assertEqual(self.act("delete", *self.rows()), 0)
        self.assertTrue(image.exists())
