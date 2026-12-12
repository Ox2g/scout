import concurrent.futures
import shutil
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from core.db import MIGRATIONS_DIR, READING_HINT_TAGS, ScoutDatabase, SEED_TOPIC_TAGS
from core.recommender import RecommendationService
from core.tags_sync import TagSyncService
from core.writer import ClippingPayload, ClippingWriter


class TestDatabaseMigrationsAndSeeds(unittest.TestCase):
    def test_failed_migration_rolls_back_schema_changes_and_marker(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            migration_dir = shutil.copytree(MIGRATIONS_DIR, root / "migrations")
            db = ScoutDatabase(root / "scout.sqlite3")
            db.migrate()
            faulty = migration_dir / "999_fixture.sql"
            faulty.write_text("CREATE TABLE fixture (note TEXT);\nINSERT INTO absent VALUES ('test');", encoding="utf-8")

            with patch("core.db.MIGRATIONS_DIR", migration_dir):
                with self.assertRaises(sqlite3.OperationalError):
                    db.migrate()
                with db.connect() as conn:
                    self.assertIsNone(conn.execute("SELECT name FROM sqlite_master WHERE name='fixture'").fetchone())
                    self.assertIsNone(conn.execute("SELECT version FROM schema_migrations WHERE version='999_fixture'").fetchone())
                faulty.write_text(
                    "CREATE TABLE fixture (note TEXT); INSERT INTO fixture VALUES ('value;with semicolon');",
                    encoding="utf-8",
                )
                db.migrate()
            with db.connect() as conn:
                self.assertEqual(conn.execute("SELECT note FROM fixture").fetchone()[0], "value;with semicolon")
                self.assertIsNotNone(conn.execute("SELECT version FROM schema_migrations WHERE version='999_fixture'").fetchone())

    def test_concurrent_initializers_apply_each_migration_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            migration_dir = shutil.copytree(MIGRATIONS_DIR, root / "migrations")
            (migration_dir / "999_fixture.sql").write_text(
                "CREATE TABLE fixture (id INTEGER PRIMARY KEY); INSERT INTO fixture VALUES (1);",
                encoding="utf-8",
            )
            barrier = threading.Barrier(6)

            def migrate(_index):
                barrier.wait(4)
                ScoutDatabase(root / "scout.sqlite3").migrate()

            with patch("core.db.MIGRATIONS_DIR", migration_dir):
                with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
                    list(pool.map(migrate, range(6), timeout=10))
            with ScoutDatabase(root / "scout.sqlite3").connect() as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM fixture").fetchone()[0], 1)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM policy_versions").fetchone()[0], 1)
    def test_initial_migration_and_idempotency(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "scout.sqlite3"
            db = ScoutDatabase(db_path)
            db.migrate()
            # Re-running migration must be idempotent
            db.migrate()

            with db.connect() as conn:
                tables = {
                    row[0]
                    for row in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                }
                expected_tables = {
                    "schema_migrations",
                    "articles",
                    "tags",
                    "article_tags",
                    "taxonomy_versions",
                    "reclassify_jobs",
                    "operation_journal",
                    "recommendations",
                    "user_preferences",
                    "feedback_events",
                    "policy_versions",
                    "reading_events",
                    "tag_candidates",
                }
                self.assertTrue(expected_tables.issubset(tables))

                journal_mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
                self.assertEqual(journal_mode.lower(), "wal")

    def test_seed_vocabulary_and_initial_policy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = ScoutDatabase(Path(tmp) / "scout.sqlite3")
            db.migrate()

            with db.connect() as conn:
                topic_rows = conn.execute(
                    "SELECT name, aliases_json FROM tags WHERE kind='topic' AND status='active'"
                ).fetchall()
                format_rows = conn.execute(
                    "SELECT name FROM tags WHERE kind='format' AND status='active'"
                ).fetchall()
                system_rows = conn.execute(
                    "SELECT name FROM tags WHERE kind='system'"
                ).fetchall()
                policy_rows = conn.execute(
                    "SELECT version, is_active FROM policy_versions"
                ).fetchall()

            self.assertEqual({r["name"] for r in topic_rows}, {t["name"] for t in SEED_TOPIC_TAGS} | set(READING_HINT_TAGS))
            self.assertEqual(format_rows, [])
            self.assertEqual({r["name"] for r in system_rows}, {"clippings"})
            self.assertEqual(len(policy_rows), 1)
            self.assertEqual(policy_rows[0]["version"], 1)
            self.assertEqual(policy_rows[0]["is_active"], 1)

    def test_legacy_tag_keeps_its_id_article_and_reading_preference(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old_migrations = root / "old-migrations"
            old_migrations.mkdir()
            shutil.copy(MIGRATIONS_DIR / "001_initial_schema.sql", old_migrations)
            db = ScoutDatabase(root / "scout.sqlite3")
            with patch("core.db.MIGRATIONS_DIR", old_migrations):
                db.migrate()
            with db.connect() as conn:
                conn.execute("UPDATE tags SET kind = 'format' WHERE name = '工具发布'")
                old_id = conn.execute("SELECT id FROM tags WHERE name = '工具发布'").fetchone()[0]
            tag_service = TagSyncService(db)
            saved = ClippingWriter(db, root / "vault", tag_assign_hook=tag_service.assign_article_tags).save(
                ClippingPayload("Fixture", "https://example.org/tool", "说明", summary="说明新增功能。", tags=["工具发布"])
            )
            service = RecommendationService(db)
            service.add_explicit_preference(
                statement="工具发布只需了解", content_formats=["工具发布"],
                direction="pin_tier", target_tier="仅需了解",
            )

            db.migrate()

            with db.connect() as conn:
                entry = conn.execute(
                    "SELECT t.id, t.kind FROM tags t JOIN article_tags a ON a.tag_id=t.id "
                    "WHERE a.article_id=? AND t.name='工具发布'", (saved.article_id,),
                ).fetchone()
                self.assertEqual(tuple(entry), (old_id, "topic"))
            self.assertEqual(service.recommend_article(saved.article_id).tier, "仅需了解")


if __name__ == "__main__":
    unittest.main()
