import concurrent.futures
import tempfile
import unittest
from pathlib import Path

from core.db import ScoutDatabase
from core.writer import ClippingPayload, ClippingWriter, ImageAsset
from tests.fixtures.synthetic_vault import TINY_PNG_BYTES


class TestS02ClippingWriter(unittest.TestCase):
    def test_save_article_with_images_and_chinese_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "vault"
            db = ScoutDatabase(root / "scout.sqlite3")
            db.migrate()

            def fake_downloader(url: str) -> tuple[bytes, str]:
                return TINY_PNG_BYTES, "png"

            writer = ClippingWriter(db=db, vault_root=vault, image_fetcher=fake_downloader)
            payload = ClippingPayload(
                title="如何构建可靠的 Agent 交接机制",
                source_url="https://example.org/agent-handoff?utm_source=demo",
                authors=["[[张三]]"],
                published_date="2026-12-10",
                created_date="2026-12-11",
                description="讨论多阶段 Agent 任务交接清单",
                summary="作者用一个失败案例说明，任务交接遗漏验证步骤会导致问题反复出现。\n文中给出了可复用的交接清单。",
                tags=["AI 智能体", "软件工程", "案例"],
                body_markdown="# 正文\n\n第一段说明。\n\n![架构图](https://cdn.example.org/arch.png)\n",
                images=[ImageAsset(url="https://cdn.example.org/arch.png", alt="架构图")],
            )
            result = writer.save(payload)

            self.assertFalse(result.is_duplicate)
            self.assertEqual(result.missing_images, [])
            md_path = vault / result.relative_path
            self.assertTrue(md_path.exists())
            text = md_path.read_text(encoding="utf-8")
            self.assertIn("title: \"如何构建可靠的 Agent 交接机制\"", text)
            self.assertIn("summary: |-", text)
            self.assertIn("  - clippings", text)
            self.assertIn("![[Clippings/_resources/如何构建可靠的 Agent 交接机制/", text)
            res_dir = vault / "Clippings" / "_resources" / "如何构建可靠的 Agent 交接机制"
            self.assertTrue(res_dir.is_dir())
            saved_imgs = list(res_dir.glob("*_MD5.png"))
            self.assertEqual(len(saved_imgs), 1)
            self.assertEqual(len(saved_imgs[0].name.split("_MD5")[0]), 32)
            self.assertTrue(result.obsidian_uri.startswith("obsidian://"))

            with db.connect() as conn:
                row = conn.execute("SELECT * FROM articles WHERE id = ?", (result.article_id,)).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["relative_path"], result.relative_path)
            self.assertEqual(row["normalized_url"], "https://example.org/agent-handoff")

    def test_plain_text_article_creates_no_resource_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "vault"
            db = ScoutDatabase(root / "scout.sqlite3")
            db.migrate()
            writer = ClippingWriter(db=db, vault_root=vault)
            res = writer.save(
                ClippingPayload(
                    title="纯文本短评",
                    source_url="https://example.org/plain-note",
                    created_date="2026-12-11",
                    summary="仅有一段文字的纯文本观点。",
                    body_markdown="纯文本内容，没有图片。",
                )
            )
            self.assertTrue((vault / res.relative_path).exists())
            self.assertFalse((vault / "Clippings" / "_resources" / "纯文本短评").exists())

    def test_same_title_different_source_gets_stable_suffix_and_matching_resources(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "vault"
            db = ScoutDatabase(root / "scout.sqlite3")
            db.migrate()
            writer = ClippingWriter(db=db, vault_root=vault, image_fetcher=lambda u: (TINY_PNG_BYTES, "png"))

            r1 = writer.save(
                ClippingPayload(
                    title="周报摘要",
                    source_url="https://a.example.org/weekly-1",
                    created_date="2026-12-11",
                    summary="来源 A 的周报。",
                    body_markdown="正文 A\n\n![图](https://a.example.org/1.png)\n",
                    images=[ImageAsset(url="https://a.example.org/1.png", alt="图")],
                )
            )
            r2 = writer.save(
                ClippingPayload(
                    title="周报摘要",
                    source_url="https://b.example.org/weekly-2",
                    created_date="2026-12-11",
                    summary="来源 B 的周报。",
                    body_markdown="正文 B\n\n![图](https://b.example.org/2.png)\n",
                    images=[ImageAsset(url="https://b.example.org/2.png", alt="图")],
                )
            )

            self.assertNotEqual(r1.relative_path, r2.relative_path)
            stem2 = Path(r2.relative_path).stem
            self.assertTrue(stem2.startswith("周报摘要-"))
            self.assertTrue((vault / "Clippings" / "_resources" / stem2).is_dir())
            self.assertIn(f"![[Clippings/_resources/{stem2}/", (vault / r2.relative_path).read_text(encoding="utf-8"))

    def test_missing_image_reported_and_recovered_on_retry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "vault"
            db = ScoutDatabase(root / "scout.sqlite3")
            db.migrate()

            attempts = {"n": 0}

            def flaky_fetcher(url: str) -> tuple[bytes, str]:
                attempts["n"] += 1
                if attempts["n"] == 1:
                    raise RuntimeError("network timeout")
                return TINY_PNG_BYTES, "png"

            writer = ClippingWriter(db=db, vault_root=vault, image_fetcher=flaky_fetcher)
            payload = ClippingPayload(
                title="缺图补图测试",
                source_url="https://example.org/retry-img",
                created_date="2026-12-11",
                summary="测试图片下载失败后重试补齐。",
                body_markdown="说明段落\n\n![图表](https://cdn.example.org/chart.png)\n",
                images=[ImageAsset(url="https://cdn.example.org/chart.png", alt="图表")],
            )
            r1 = writer.save(payload)
            self.assertEqual(r1.missing_images, ["https://cdn.example.org/chart.png"])
            text1 = (vault / r1.relative_path).read_text(encoding="utf-8")
            self.assertIn("![图表](https://cdn.example.org/chart.png)", text1)

            # Retry repairing missing images
            r2 = writer.retry_missing_images(r1.article_id)
            self.assertEqual(r2.missing_images, [])
            text2 = (vault / r1.relative_path).read_text(encoding="utf-8")
            self.assertIn("![[Clippings/_resources/缺图补图测试/", text2)
            self.assertNotIn("https://cdn.example.org/chart.png", text2)

    def test_concurrent_duplicate_save_and_crash_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "vault"
            db = ScoutDatabase(root / "scout.sqlite3")
            db.migrate()
            writer = ClippingWriter(db=db, vault_root=vault)

            payload = ClippingPayload(
                title="并发去重文章",
                source_url="https://example.org/concurrent-article",
                created_date="2026-12-11",
                summary="并发提交同一链接应当去重。",
                body_markdown="并发正文。",
            )

            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(lambda _: writer.save(payload), range(4)))

            article_ids = {r.article_id for r in results}
            self.assertEqual(len(article_ids), 1)
            self.assertEqual(len(list((vault / "Clippings").glob("*.md"))), 1)

            # Simulate crash after file_written before DB commit for a new article
            crash_payload = ClippingPayload(
                title="中断恢复文章",
                source_url="https://example.org/crash-recover",
                created_date="2026-12-11",
                summary="写入文件后中断，重试应复用已落盘文件补齐索引。",
                body_markdown="中断测试正文。",
            )
            with self.assertRaises(RuntimeError):
                writer.save(crash_payload, _simulate_crash_before_db_commit=True)

            # File exists on disk, DB does not have article yet, operation_journal has file_written
            self.assertTrue((vault / "Clippings" / "中断恢复文章.md").exists())
            with db.connect() as conn:
                art = conn.execute(
                    "SELECT * FROM articles WHERE normalized_url = ?",
                    ("https://example.org/crash-recover",),
                ).fetchone()
                op = conn.execute(
                    "SELECT state FROM operation_journal WHERE normalized_url = ?",
                    ("https://example.org/crash-recover",),
                ).fetchone()
            self.assertIsNone(art)
            self.assertEqual(op["state"], "file_written")

            # Retry recovers cleanly without creating a second file
            recovered = writer.save(crash_payload)
            self.assertEqual(recovered.relative_path, "Clippings/中断恢复文章.md")
            self.assertEqual(len(list((vault / "Clippings").glob("中断恢复文章*.md"))), 1)
            with db.connect() as conn:
                art2 = conn.execute(
                    "SELECT * FROM articles WHERE normalized_url = ?",
                    ("https://example.org/crash-recover",),
                ).fetchone()
            self.assertIsNotNone(art2)


if __name__ == "__main__":
    unittest.main()
