import tempfile
import unittest
from pathlib import Path

from core.db import ScoutDatabase
from core.frontmatter import parse_markdown_document, update_frontmatter_preserving_unknown
from core.scanner import ClippingScanner
from core.tags_sync import TagSyncService
from core.taxonomy import TaxonomyService
from core.writer import ClippingPayload, ClippingWriter


MANUAL_METADATA = "memo: 必须保留的备注\n# Obsidian 备注\nextra:\n  review:\n    - true\n    - 2026-12-12\n"


class TestS08TaxonomyEvolution(unittest.TestCase):
    def _seed_articles(self, db: ScoutDatabase, vault: Path) -> dict[str, str]:
        tag_svc = TagSyncService(db)
        writer = ClippingWriter(db=db, vault_root=vault, tag_assign_hook=tag_svc.assign_article_tags)

        a1 = writer.save(
            ClippingPayload(
                title="智能体评测基准设计指南",
                source_url="https://example.org/agent-eval-1",
                created_date="2026-12-10",
                summary="系统介绍智能体评测（Agent Eval）的指标设计与回归基准集。",
                tags=["AI 智能体", "模型与推理"],
                body_markdown="# 正文\n\n智能体评测需要隔离测试集与稳定判分器。\n",
            )
        )
        a2 = writer.save(
            ClippingPayload(
                title="Agent 开发工具链实战",
                source_url="https://example.org/agent-dev-2",
                created_date="2026-12-10",
                summary="分享 Agent 开发与工具编排的日常工程实践。",
                tags=["AI 智能体", "Agent 开发"],
                body_markdown="# 正文\n\n聚焦 Agent 开发中的工具编排与任务交接。\n",
            )
        )
        a3 = writer.save(
            ClippingPayload(
                title="通用随笔（信息较少）",
                source_url="https://example.org/ambiguous-3",
                created_date="2026-12-11",
                summary="简短记录今天的阅读想法。",
                tags=["AI 智能体"],
                body_markdown="# 正文\n\n今天读了一些智能体相关讨论，待后续整理。\n",
            )
        )
        # Add a manual markdown tag & custom memo on a1 to test manual tag protection
        p1 = vault / a1.relative_path
        text1 = p1.read_text(encoding="utf-8")
        text1 = text1.replace("  - 模型与推理\n", "  - 模型与推理\n  - 手工精选\n" + MANUAL_METADATA)
        p1.write_bytes((text1 + "\n\n手工批注。\n").replace("\n", "\r\n").encode("utf-8"))
        ClippingScanner(db=db, vault_root=vault, tag_sync_hook=tag_svc.sync_from_frontmatter).scan()

        return {"eval": a1.article_id, "dev": a2.article_id, "ambig": a3.article_id}

    def test_create_preview_reclassify_interrupt_recovery_manual_protection_and_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "vault"
            db = ScoutDatabase(root / "scout.sqlite3")
            db.migrate()
            ids = self._seed_articles(db, vault)

            tax = TaxonomyService(db, vault_root=vault)

            # 1. Create new category "智能体评测"
            created = tax.create_category(
                name="智能体评测",
                definition="面向智能体任务成功率、基准测试与判分器的评测方法",
                aliases=["Agent Eval", "评测基准"],
                boundary_note="区别于「模型与推理」，聚焦端到端智能体系统评测而非单模型推理基准",
            )
            tax_ver = created["taxonomy_version"]

            # 2. Preview reclassification impact before applying
            preview = tax.preview_reclassify(target_tag_name="智能体评测")
            self.assertEqual(preview["affected_count"], 1)
            self.assertEqual(preview["matches"][0]["article_id"], ids["eval"])

            # 3. Simulate mid-batch interruption and recover cleanly on retry
            with self.assertRaises(RuntimeError):
                tax.reclassify_history(
                    taxonomy_version=tax_ver,
                    target_tag_name="智能体评测",
                    _fail_after_count=0,
                )

            resumed = tax.reclassify_history(
                taxonomy_version=tax_ver,
                target_tag_name="智能体评测",
            )
            self.assertEqual(resumed["applied_count"], 1)

            # Re-running same taxonomy version is strictly idempotent
            repeat = tax.reclassify_history(
                taxonomy_version=tax_ver,
                target_tag_name="智能体评测",
            )
            self.assertEqual(repeat["applied_count"], 1)

            # Verify eval article got 智能体评测 AND manual tag 手工精选 + memo are protected
            with db.connect() as conn:
                eval_tags = {
                    r["name"]: r["source"]
                    for r in conn.execute(
                        """
                        SELECT t.name, at.source FROM article_tags at JOIN tags t ON t.id = at.tag_id
                        WHERE at.article_id = ? AND at.suppressed = 0
                        """,
                        (ids["eval"],),
                    ).fetchall()
                }
                eval_rel = conn.execute("SELECT relative_path FROM articles WHERE id = ?", (ids["eval"],)).fetchone()["relative_path"]
            self.assertEqual(eval_tags["智能体评测"], "agent_auto")
            self.assertEqual(eval_tags["手工精选"], "manual_markdown")
            updated = (vault / eval_rel).read_bytes()
            expected_metadata = MANUAL_METADATA.replace("\n", "\r\n").encode("utf-8")
            expected_body_tail = "\r\n\r\n手工批注。\r\n".encode("utf-8")
            self.assertIn(expected_metadata, updated)
            self.assertTrue(updated.endswith(expected_body_tail))
            parsed = parse_markdown_document(updated.decode("utf-8"))
            self.assertEqual(parsed.fields.get("memo"), "必须保留的备注")
            self.assertIn("手工精选", parsed.fields.get("tags", []))
            self.assertIn("智能体评测", parsed.fields.get("tags", []))

            # 4. Rollback reverts ONLY automated change from tax_ver while keeping manual tag
            rb = tax.rollback_version(tax_ver)
            self.assertEqual(rb["reverted_articles"], 1)
            with db.connect() as conn:
                after_rb = {
                    r["name"]
                    for r in conn.execute(
                        """
                        SELECT t.name FROM article_tags at JOIN tags t ON t.id = at.tag_id
                        WHERE at.article_id = ? AND at.suppressed = 0
                        """,
                        (ids["eval"],),
                    ).fetchall()
                }
            self.assertNotIn("智能体评测", after_rb)
            self.assertIn("手工精选", after_rb)
            restored = (vault / eval_rel).read_bytes()
            self.assertIn(expected_metadata, restored)
            self.assertTrue(restored.endswith(expected_body_tail))

    def test_reclassification_imports_a_new_manual_scalar_tag_before_writeback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "vault"
            db = ScoutDatabase(root / "scout.sqlite3")
            db.migrate()
            article_id = self._seed_articles(db, vault)["eval"]
            with db.connect() as conn:
                relative_path = conn.execute("SELECT relative_path FROM articles WHERE id = ?", (article_id,)).fetchone()[0]
            clipping = vault / relative_path
            original = clipping.read_bytes().decode("utf-8")
            clipping.write_bytes(update_frontmatter_preserving_unknown(original, {"tags": "临时手工标注"}).encode("utf-8"))

            tax = TaxonomyService(db, vault_root=vault)
            category = tax.create_category(name="智能体评测", definition="智能体评测基准", aliases=["Agent Eval"])
            tax.reclassify_history(taxonomy_version=category["taxonomy_version"], target_tag_name="智能体评测")

            with db.connect() as conn:
                tag = conn.execute(
                    "SELECT at.source FROM article_tags at JOIN tags t ON t.id=at.tag_id "
                    "WHERE at.article_id=? AND t.name=? AND at.suppressed=0",
                    (article_id, "临时手工标注"),
                ).fetchone()
            self.assertIsNotNone(tag)
            self.assertEqual(tag[0], "manual_markdown")
            fields = parse_markdown_document(clipping.read_text(encoding="utf-8")).fields
            self.assertIn("临时手工标注", fields["tags"])

    def test_merge_keeps_alias_and_deduplicates_and_split_flags_ambiguous(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "vault"
            db = ScoutDatabase(root / "scout.sqlite3")
            db.migrate()
            ids = self._seed_articles(db, vault)

            tax = TaxonomyService(db, vault_root=vault)

            # Merge "Agent 开发" into "AI 智能体": article a2 had BOTH -> must keep single valid link & old name as alias
            merge_res = tax.merge_categories(source_name="Agent 开发", target_name="AI 智能体")
            self.assertEqual(merge_res["deduplicated_articles"], 1)
            with db.connect() as conn:
                ai_tag = conn.execute("SELECT id, aliases_json FROM tags WHERE name = 'AI 智能体'").fetchone()
                old_tag = conn.execute("SELECT status, merged_into_tag_id FROM tags WHERE name = 'Agent 开发'").fetchone()
                a2_ai_links = conn.execute(
                    "SELECT COUNT(*) FROM article_tags WHERE article_id = ? AND tag_id = ? AND suppressed = 0",
                    (ids["dev"], ai_tag["id"]),
                ).fetchone()[0]
            self.assertIn("Agent 开发", ai_tag["aliases_json"])
            self.assertEqual(old_tag["status"], "merged")
            self.assertEqual(old_tag["merged_into_tag_id"], ai_tag["id"])
            self.assertEqual(a2_ai_links, 1)

            # Split "AI 智能体" into two sub-categories; ambiguous article a3 must be queued for needs_review
            split_res = tax.split_category(
                source_name="AI 智能体",
                new_categories=[
                    {"name": "智能体编排", "definition": "工具编排与任务交接开发", "aliases": ["工具编排", "Agent 开发"]},
                    {"name": "智能体评测", "definition": "智能体评测指标与回归基准", "aliases": ["Agent Eval", "评测基准"]},
                ],
            )
            self.assertGreaterEqual(split_res["assigned_count"], 2)
            self.assertIn(ids["ambig"], split_res["needs_review_article_ids"])


if __name__ == "__main__":
    unittest.main()
