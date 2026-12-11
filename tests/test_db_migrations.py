import tempfile
import unittest
from pathlib import Path

from core.db import ScoutDatabase, SEED_TOPIC_TAGS, SEED_FORMAT_TAGS


class TestDatabaseMigrationsAndSeeds(unittest.TestCase):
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

            self.assertEqual(len(topic_rows), len(SEED_TOPIC_TAGS))
            self.assertEqual({r["name"] for r in topic_rows}, {t["name"] for t in SEED_TOPIC_TAGS})
            self.assertEqual({r["name"] for r in format_rows}, set(SEED_FORMAT_TAGS))
            self.assertEqual({r["name"] for r in system_rows}, {"clippings"})
            self.assertEqual(len(policy_rows), 1)
            self.assertEqual(policy_rows[0]["version"], 1)
            self.assertEqual(policy_rows[0]["is_active"], 1)


if __name__ == "__main__":
    unittest.main()
