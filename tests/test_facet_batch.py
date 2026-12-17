import tempfile
import unittest
from pathlib import Path

from core import facets
from core.db import ScoutDatabase
from core.config import ScoutConfig
from tests import test_s08_taxonomy_evolution as seed


class FacetMigrationTests(unittest.TestCase):
    def test_full_roundtrip(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            cfg = ScoutConfig(root/"vault", root/"db", root/"logs")
            db = ScoutDatabase(cfg.db_path)
            db.migrate()
            ids = seed.TestS08TaxonomyEvolution()._seed_articles(db, cfg.vault_root)
            backup = root/"backup"
            paths = list(cfg.clippings_dir.glob("*.md"))
            before = {p: p.read_bytes() for p in paths}
            self.assertTrue(hasattr(facets, "classify"))
            from core import facet_batch
            self.assertTrue(hasattr(facet_batch, "run"))
            preview = facet_batch.run(cfg)
            self.assertGreater(preview["changed"], 0)
            self.assertEqual(before, {p: p.read_bytes() for p in paths})
            self.assertEqual(facet_batch.run(cfg, backup=backup), preview)
            self.assertEqual(facet_batch.run(cfg)["changed"], 0)
            with db.connect() as conn:
                links = dict(conn.execute("SELECT name,source FROM article_tags JOIN tags ON tag_id=id WHERE article_id=?", (ids["eval"],)))
                self.assertEqual(links["手工精选"], "manual_markdown")
                self.assertIn("评测", links)
            with db.connect() as conn:
                conn.execute("UPDATE article_tags SET source='user_chat' WHERE article_id=? AND source='agent_auto'", (ids["eval"],))
            with self.assertRaises(ValueError):
                facet_batch.rollback(cfg, backup)
            with db.connect() as conn:
                conn.execute("UPDATE article_tags SET source='agent_auto' WHERE article_id=? AND source='user_chat'", (ids["eval"],))
            facet_batch.rollback(cfg, backup)
            self.assertEqual(before, {p: p.read_bytes() for p in paths})
            self.assertEqual(facet_batch.run(cfg), preview)
