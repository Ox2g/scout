import tempfile
import unittest
from pathlib import Path

from core.db import ScoutDatabase
from core.frontmatter import parse_markdown_document
from core.scanner import ClippingScanner
from core.tags_sync import TagSyncService
from tests.fixtures.synthetic_vault import create_legacy_compatibility_vault


class TestS03TagsSync(unittest.TestCase):
    def test_manual_unknown_existing_and_alias_tags_imported_with_provenance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "vault"
            db = ScoutDatabase(root / "scout.sqlite3")
            db.migrate()
            paths = create_legacy_compatibility_vault(vault)

            tag_service = TagSyncService(db)
            scanner = ClippingScanner(db=db, vault_root=vault, tag_sync_hook=tag_service.sync_from_frontmatter)

            # First scan imports existing frontmatter tags as imported_existing
            scanner.scan()
            # Re-scan is idempotent
            scanner.scan()

            with db.connect() as conn:
                # #话题 in body of 短文件名嵌入样本 must NOT be imported
                body_tag = conn.execute("SELECT * FROM tags WHERE name = '话题'").fetchone()
                self.assertIsNone(body_tag)

                # #软件工程 in frontmatter must match seed tag 软件工程 (stripped leading #)
                art2 = conn.execute(
                    "SELECT id FROM articles WHERE relative_path = ?",
                    ("Clippings/短文件名嵌入样本.md",),
                ).fetchone()
                tags2 = conn.execute(
                    """
                    SELECT t.name, t.kind, at.source, at.suppressed
                    FROM article_tags at JOIN tags t ON t.id = at.tag_id
                    WHERE at.article_id = ?
                    """,
                    (art2["id"],),
                ).fetchall()
            by_name = {r["name"]: r for r in tags2}
            self.assertIn("软件工程", by_name)
            self.assertEqual(by_name["软件工程"]["source"], "imported_existing")
            self.assertEqual(by_name["clippings"]["kind"], "system")

            # Now user manually edits Markdown to add:
            # 1) unknown tag "智能体评测"
            # 2) nested manual tag "工程/基准"
            # 3) alias "AI Agent" -> should resolve to existing "AI 智能体"
            # 4) existing tag "模型与推理"
            md_path = paths["standard_full_embed"]
            text = md_path.read_text(encoding="utf-8")
            text = text.replace(
                "  - 上下文与记忆\n",
                "  - 上下文与记忆\n  - 智能体评测\n  - 工程/基准\n  - #AI Agent\n  - 模型与推理\n",
            )
            md_path.write_text(text, encoding="utf-8")

            # Scan twice continuously
            scanner.scan()
            scanner.scan()

            with db.connect() as conn:
                art1 = conn.execute(
                    "SELECT id, frontmatter_snapshot_json FROM articles WHERE relative_path = ?",
                    ("Clippings/Agent 长期记忆对照实验笔记.md",),
                ).fetchone()
                rows = conn.execute(
                    """
                    SELECT t.id, t.name, at.source, at.suppressed
                    FROM article_tags at JOIN tags t ON t.id = at.tag_id
                    WHERE at.article_id = ? AND at.suppressed = 0
                    """,
                    (art1["id"],),
                ).fetchall()
                # Ensure no duplicate tag created for alias "AI Agent"
                alias_tag = conn.execute("SELECT * FROM tags WHERE name = 'AI Agent'").fetchone()

            self.assertIsNone(alias_tag)
            names = {r["name"]: r["source"] for r in rows}
            self.assertEqual(names["智能体评测"], "manual_markdown")
            self.assertEqual(names["工程/基准"], "manual_markdown")
            self.assertEqual(names["AI 智能体"], "manual_markdown")
            self.assertEqual(names["模型与推理"], "manual_markdown")
            # Original imported tag keeps its original provenance
            self.assertEqual(names["上下文与记忆"], "imported_existing")
            # Unknown frontmatter properties preserved
            parsed = parse_markdown_document(md_path.read_text(encoding="utf-8"))
            self.assertEqual(parsed.fields.get("memo"), "保留原始手工备注")
            self.assertEqual(parsed.fields.get("custom_extra"), "keep-me")

    def test_manual_removal_suppresses_auto_readd_while_preserving_tag_and_other_articles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "vault"
            db = ScoutDatabase(root / "scout.sqlite3")
            db.migrate()
            paths = create_legacy_compatibility_vault(vault)

            tag_service = TagSyncService(db)
            scanner = ClippingScanner(db=db, vault_root=vault, tag_sync_hook=tag_service.sync_from_frontmatter)
            scanner.scan()

            # Remove "上下文与记忆" from article 1 manually
            md_path = paths["standard_full_embed"]
            text = md_path.read_text(encoding="utf-8").replace("  - 上下文与记忆\n", "")
            md_path.write_text(text, encoding="utf-8")
            scanner.scan()

            with db.connect() as conn:
                art1_id = conn.execute(
                    "SELECT id FROM articles WHERE relative_path = ?",
                    ("Clippings/Agent 长期记忆对照实验笔记.md",),
                ).fetchone()["id"]
                rel = conn.execute(
                    """
                    SELECT at.suppressed FROM article_tags at JOIN tags t ON t.id = at.tag_id
                    WHERE at.article_id = ? AND t.name = '上下文与记忆'
                    """,
                    (art1_id,),
                ).fetchone()
                self.assertIsNotNone(rel)
                self.assertEqual(rel["suppressed"], 1)

                # Attempting automated assignment must respect suppression
                tag_service.assign_article_tags(conn, art1_id, ["上下文与记忆"], source="agent_auto")
                rel2 = conn.execute(
                    """
                    SELECT at.suppressed FROM article_tags at JOIN tags t ON t.id = at.tag_id
                    WHERE at.article_id = ? AND t.name = '上下文与记忆'
                    """,
                    (art1_id,),
                ).fetchone()
                self.assertEqual(rel2["suppressed"], 1)

    def test_vocabulary_classifier_picks_from_one_tag_list(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = ScoutDatabase(Path(tmp) / "scout.sqlite3")
            db.migrate()
            tag_service = TagSyncService(db)
            result = tag_service.classify_article(
                title="如何为长期运行的 Agent 设计交接记录与 TDD 测试",
                summary="作者分享了一个工程案例，介绍多阶段 Agent 任务交接清单、Harness Engineering 与自动化测试实践。",
                body="本文详细复盘了智能体执行过程中的工具编排、任务交接、Spec 规格与 TDD 测试实践案例。",
            )
            self.assertIn("Harness Engineering", result.tags)
            self.assertIn("软件工程", result.tags)
            self.assertIn("案例", result.tags)
            self.assertLessEqual(len(result.tags), 4)
            combined = tag_service.classify_article(
                title="案例复盘实战教程：手把手指南",
                summary="案例复盘，手把手教程和指南。",
            )
            self.assertEqual(len({"教程", "案例"}.intersection(combined.tags)), 1)
            for title, expected in [
                ("Introducing Gemini Robotics", "具身智能"),
                ("Deep Reinforcement Learning", "强化学习"),
                ("Nano Banana 3 brings new image tools", "多模态"),
                ("Anthropic Claude Code 实战教程", "AI 编程"),
                ("看海量化交易回测", "量化交易"),
            ]:
                result = tag_service.classify_article(title=title)
                self.assertIn(expected, result.tags)
                self.assertNotIn("软件工程", result.tags)
                self.assertTrue(result.rationale[expected])
            with db.connect() as conn:
                for name in ["RAG", "知识图谱", "Harness Engineering", "Obsidian"]:
                    self.assertEqual(tag_service.resolve_or_create_tag(conn, name)["name"], name)


if __name__ == "__main__":
    unittest.main()
