import tempfile
import unittest
from pathlib import Path

from core.db import ScoutDatabase
from core.scanner import ClippingScanner
from tests.fixtures.synthetic_vault import create_legacy_compatibility_vault


class TestS01Scanner(unittest.TestCase):
    def test_rescan_only_invalidates_changed_files(self):
        from core.tags_sync import TagSyncService
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = ScoutDatabase(root / "scout.sqlite3")
            db.migrate()
            create_legacy_compatibility_vault(root)
            scanner = ClippingScanner(db=db, vault_root=root,
                                      tag_sync_hook=TagSyncService(db).sync_from_frontmatter)
            def versions():
                scanner.scan()
                with db.connect() as conn:
                    return dict(conn.execute("SELECT article_id, revision FROM article_revisions"))
            versions()
            before = versions()
            self.assertEqual(before, versions())
            with next((root / "Clippings").glob("*.md")).open("a") as f:
                f.write("\n新内容")
            self.assertEqual(len(versions().items() - before.items()), 1)

    def test_scan_legacy_fixtures_twice_without_duplicates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "vault"
            db = ScoutDatabase(root / "scout.sqlite3")
            db.migrate()
            create_legacy_compatibility_vault(vault)

            scanner = ClippingScanner(db=db, vault_root=vault)
            first = scanner.scan()
            second = scanner.scan()

            self.assertEqual(first.indexed_count, 4)
            self.assertEqual(second.indexed_count, 4)

            with db.connect() as conn:
                rows = conn.execute(
                    "SELECT relative_path, source_url, normalized_url, created_date, published_date, status, summary FROM articles ORDER BY relative_path"
                ).fetchall()
            self.assertEqual(len(rows), 4)

            by_path = {r["relative_path"]: r for r in rows}
            # Standard clipping with empty published date still has created_date
            std = by_path["Clippings/Agent 长期记忆对照实验笔记.md"]
            self.assertEqual(std["created_date"], "2026-12-09")
            self.assertIsNone(std["published_date"])
            self.assertEqual(std["status"], "indexed")
            self.assertIn("对照实验", std["summary"])

            # Short embed clipping strips utm_source in normalized_url
            short_embed = by_path["Clippings/短文件名嵌入样本.md"]
            self.assertEqual(short_embed["normalized_url"], "https://example.org/blog/short-embed")
            self.assertEqual(short_embed["status"], "indexed")

            # Missing frontmatter note is previewable and marked needs_metadata without guessing URL
            missing = by_path["Clippings/缺少属性的存量笔记.md"]
            self.assertEqual(missing["status"], "needs_metadata")
            self.assertIsNone(missing["source_url"])
            self.assertIsNone(missing["normalized_url"])

    def test_file_rename_recovery_preserves_article_id_and_updates_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "vault"
            db = ScoutDatabase(root / "scout.sqlite3")
            db.migrate()
            paths = create_legacy_compatibility_vault(vault)

            scanner = ClippingScanner(db=db, vault_root=vault)
            scanner.scan()

            with db.connect() as conn:
                orig = conn.execute(
                    "SELECT id, relative_path FROM articles WHERE relative_path = ?",
                    ("Clippings/短文件名嵌入样本.md",),
                ).fetchone()
            self.assertIsNotNone(orig)

            # Rename file on disk
            new_path = paths["short_filename_embed"].with_name("重命名后的短嵌入样本.md")
            paths["short_filename_embed"].rename(new_path)

            res = scanner.scan()
            self.assertEqual(res.moved_count, 1)

            with db.connect() as conn:
                rows = conn.execute("SELECT id, relative_path FROM articles WHERE id = ?", (orig["id"],)).fetchall()
                total = conn.execute("SELECT COUNT(*) FROM articles").fetchone()[0]
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["relative_path"], "Clippings/重命名后的短嵌入样本.md")
            self.assertEqual(total, 4)

    def test_duplicate_source_conflict_is_flagged_not_merged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "vault"
            db = ScoutDatabase(root / "scout.sqlite3")
            db.migrate()
            paths = create_legacy_compatibility_vault(vault)

            # Create a second file with the exact same source URL
            dup = vault / "Clippings" / "重复来源副本.md"
            dup.write_text(paths["short_filename_embed"].read_text(encoding="utf-8"), encoding="utf-8")

            scanner = ClippingScanner(db=db, vault_root=vault)
            res = scanner.scan()
            self.assertGreaterEqual(res.conflict_count, 1)

            with db.connect() as conn:
                conflicts = conn.execute("SELECT relative_path, status FROM articles WHERE status = 'conflict'").fetchall()
            self.assertEqual(len(conflicts), 1)

    def test_summary_edit_in_markdown_refreshes_index(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "vault"
            db = ScoutDatabase(root / "scout.sqlite3")
            db.migrate()
            paths = create_legacy_compatibility_vault(vault)

            scanner = ClippingScanner(db=db, vault_root=vault)
            scanner.scan()

            text = paths["standard_full_embed"].read_text(encoding="utf-8")
            updated = text.replace("对照实验", "更新后的三组对照实验")
            paths["standard_full_embed"].write_text(updated, encoding="utf-8")
            scanner.scan()

            with db.connect() as conn:
                row = conn.execute(
                    "SELECT summary, summary_version FROM articles WHERE relative_path = ?",
                    ("Clippings/Agent 长期记忆对照实验笔记.md",),
                ).fetchone()
            self.assertIn("更新后的三组对照实验", row["summary"])
            self.assertGreaterEqual(row["summary_version"], 2)

    def test_unreadable_or_invalid_source_preserves_old_index_and_continues(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "vault"
            db = ScoutDatabase(root / "scout.sqlite3")
            db.migrate()
            paths = create_legacy_compatibility_vault(vault)
            scanner = ClippingScanner(db, vault)
            scanner.scan()
            bad = [paths["short_filename_embed"], paths["standard_full_embed"]]
            with db.connect() as conn:
                snapshot = {row["relative_path"]: dict(row) for row in conn.execute("SELECT * FROM articles")}

            bad[0].write_bytes(b"\xff")
            bad[1].write_text('---\nsource: "https://["\n---\nBody', encoding="utf-8")
            (vault / "Clippings" / "z-new.md").write_text(
                '---\nsource: "https://example.org/new"\n---\nBody', encoding="utf-8"
            )
            report = scanner.scan()
            self.assertEqual(len(report.errors), 2)
            self.assertEqual(report.created_count, 1)
            with db.connect() as conn:
                for path in bad:
                    rel = path.relative_to(vault).as_posix()
                    row = conn.execute("SELECT * FROM articles WHERE relative_path = ?", (rel,)).fetchone()
                    self.assertEqual(dict(row), snapshot[rel])

    def test_url_identity_preserves_non_tracking_parameters_and_checks_exact_hosts(self) -> None:
        from core.frontmatter import detect_source_type, normalize_url

        self.assertEqual(
            normalize_url("https://example.org/page?s=one&t=2&ref=refdoc&utm_source=fixture"),
            "https://example.org/page?ref=refdoc&s=one&t=2",
        )
        self.assertEqual(normalize_url("https://example.org/page?s=2&s=1"), "https://example.org/page?s=2&s=1")
        self.assertEqual(normalize_url("https://www.twitter.com/u/status/12?s=20&t=abc"), "https://x.com/u/status/12")
        self.assertEqual(normalize_url("https://twitter.com.example.org/p?t=abc"), "https://twitter.com.example.org/p?t=abc")
        self.assertEqual(detect_source_type("https://mp.weixin.qq.com.example.org/page"), "webpage")
        self.assertIsNone(normalize_url("ftp://example.org/page"))
        self.assertIsNone(normalize_url("https://["))
        self.assertEqual(detect_source_type("https://["), "unknown")

    def test_image_embed_resolution_and_vault_boundary_guard(self) -> None:
        from core.frontmatter import resolve_local_image_embed

        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp) / "vault"
            create_legacy_compatibility_vault(vault)

            # Full path embed resolves cleanly
            full_resolved, err = resolve_local_image_embed(
                vault,
                "Clippings/Agent 长期记忆对照实验笔记.md",
                "Clippings/_resources/Agent 长期记忆对照实验笔记/0123456789abcdef0123456789abcdef_MD5.png",
            )
            self.assertIsNone(err)
            self.assertIsNotNone(full_resolved)
            self.assertTrue(full_resolved.exists())

            # Short filename embed resolves from sibling _resources/<stem>/
            short_resolved, err2 = resolve_local_image_embed(
                vault,
                "Clippings/短文件名嵌入样本.md",
                "abcdef0123456789abcdef0123456789_MD5.png",
            )
            self.assertIsNone(err2)
            self.assertIsNotNone(short_resolved)
            self.assertTrue(short_resolved.exists())

            # Path traversal outside vault is blocked
            escaped, err3 = resolve_local_image_embed(
                vault,
                "Clippings/短文件名嵌入样本.md",
                "../../etc/passwd",
            )
            self.assertIsNone(escaped)
            self.assertEqual(err3, "path_outside_vault")


if __name__ == "__main__":
    unittest.main()
