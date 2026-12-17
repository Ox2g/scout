import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from core.cli import main
from core.clipper import ScoutClipper
from core.db import ScoutDatabase
from core.extractor import extract_ordinary_webpage, generate_grounded_chinese_summary
from core.frontmatter import parse_markdown_document
from tests.fixtures.synthetic_vault import TINY_PNG_BYTES

SYNTHETIC_BLOG_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <title>构建高可靠 Agent Harness 的四项工程实践 | Engineering Blog</title>
  <meta name="author" content="林工程">
  <meta name="description" content="总结长期运行 Agent 的交接、测试与状态恢复经验。">
  <meta property="article:published_time" content="2026-12-10T09:00:00Z">
</head>
<body>
  <nav><a href="/">首页</a><a href="/about">关于</a></nav>
  <main>
    <article>
      <h1>构建高可靠 Agent Harness 的四项工程实践</h1>
      <p>在 120 次长程任务基准评测中，我们发现 68% 的失败来自交接状态缺失，而不是模型推理能力不足。</p>
      <h2>1. 显式任务清单与状态回放</h2>
      <blockquote>所有跨会话状态必须落盘到结构化文件，而不是留在聊天上下文里。</blockquote>
      <p>我们参考了 <a href="https://example.org/spec-guide">规格驱动交付指南</a> 中的验证清单设计。</p>
      <pre><code class="language-python">def verify_handoff(state_path: str) -> bool:
    return bool(state_path)
</code></pre>
      <figure>
        <img src="https://cdn.example.org/harness-flow.png" alt="交接架构图">
      </figure>
      <h2>2. 自动化回归验证</h2>
      <ul>
        <li>每次增量提交前运行完整单测</li>
        <li>在隔离目录执行写入与中断恢复演练</li>
      </ul>
    </article>
  </main>
  <section class="comments">
    <h3>评论区</h3>
    <p>沙发！写得不错，无关评论不应出现在正文。</p>
  </section>
  <footer>Copyright 2026 Synthetic Corp</footer>
</body>
</html>
"""


class TestS04WebpageClipper(unittest.TestCase):
    def test_deepmind_publication_metadata_without_abstract_needs_retry(self):
        url = "https://deepmind.google/research/publications/123/"
        page = """<main>April 22, 2025<h1>Paper</h1><a href="/paper">View publication</a>
                  {}<h2>Authors</h2>Example<h2>Venue</h2>Conference</main>"""
        self.assertEqual(extract_ordinary_webpage(url, page.format("")).blocked_reason,
                         "publication_missing_abstract")
        self.assertIsNone(extract_ordinary_webpage(
            url, page.format("<h2>Abstract</h2><p>\u200b研究结论。</p>")).blocked_reason)

    def test_inline_article_card_does_not_replace_main_text(self):
        doc = extract_ordinary_webpage("https://example.org", """
            <main><p>第一段</p><article class="card card--general">案例</article>
            <p>末段</p></main>""")
        for text in ("第一段", "案例", "末段"):
            self.assertIn(text, doc.body_markdown)

    def test_navigation_only_is_retryable_even_with_summary_then_short_post_succeeds(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = ScoutDatabase(root / "index.sqlite3")
            db.migrate()
            clipper = ScoutClipper(db, root / "vault")
            url = "https://example.org/story"
            for fragment in ("", "<h1>只有标题</h1>", '<a href="#page-content">Skip to main content</a>',
                             '<a href="/#content">Jump to Content</a><a href="/">Cloud</a>'):
                with self.subTest(fragment=fragment):
                    result = clipper.clip_url(url, provided_html=fragment, provided_summary="已有概要")
                    self.assertEqual(result.status, "pending_retry")
                    self.assertEqual(result.retry_reason, "empty_or_navigation_only")
                    self.assertFalse(list(root.rglob("*.md")))
            saved = clipper.clip_url(url, provided_html="<article><h1>消息</h1><p>已发布。</p></article>")
            self.assertEqual(saved.status, "clipped")
            self.assertIn("已发布。", Path(saved.absolute_path).read_text())
            self.assertEqual(clipper.clip_url(url, provided_html="").status, "duplicate")

    def test_main_story_beats_related_article_cards_and_header_images(self):
        doc = extract_ordinary_webpage("https://example.org", """
            <a href="#main">Skip to main content</a><img src="/logo">
            <main><h1>印度合作</h1><p>ANRF</p><img src="/figure">
            <p>WeatherNext</p><section class="news-group"><article class="card">
            <img src="/promo">其他新闻</article></section></main>站外信息""")
        self.assertIn("ANRF", doc.body_markdown)
        self.assertIn("WeatherNext", doc.body_markdown)
        for noise in ("Skip to", "其他新闻", "站外信息"):
            self.assertNotIn(noise, doc.body_markdown)
        self.assertEqual([a.url for a in doc.images], ["https://example.org/figure"])

    def test_footer_layout_wrapper_keeps_the_paper_abstract(self):
        doc = extract_ordinary_webpage("https://arxiv.org/abs/1234.56789", """
            <div class="flex-wrap-footer"><main><blockquote class="abstract">论文摘要</blockquote></main>
            <div class="site-footer">页脚广告</div></div>""")
        self.assertIn("论文摘要", doc.body_markdown)
        self.assertNotIn("页脚广告", doc.body_markdown)

    def test_void_tags_never_swallow_following_article_or_leak_footer(self):
        for void in ("<img src='/logo'>", "<input>", "<br>", "<link>", "<meta/>", "<img/>"):
            with self.subTest(void=void):
                doc = extract_ordinary_webpage("https://example.org", f"""
                    <nav><div>{void}菜单</div>更多导航</nav>
                    <article><p>开头</p>{void}<p>结尾</p></article>外部广告""")
                self.assertIn("开头", doc.body_markdown)
                self.assertIn("结尾", doc.body_markdown)
                self.assertNotIn("导航", doc.body_markdown)
                self.assertNotIn("外部广告", doc.body_markdown)

    def test_check_url_distinguishes_empty_index_from_lookup_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "empty index.sqlite3"
            args = ["--vault", str(root / "vault"), "--db", str(db_path), "check-url"]
            url = "https://example.org/story"
            for content, link, code, status in (
                (b"", url, 0, "not_found"),
                (b"broken index", url, 2, "error"),
                (b"", "invalid", 2, "error"),
            ):
                with self.subTest(content=content, link=link):
                    db_path.write_bytes(content)
                    with redirect_stdout(io.StringIO()) as output:
                        self.assertEqual(main([*args, link]), code)
                    self.assertEqual(json.loads(output.getvalue())["status"], status)
                    self.assertEqual(db_path.read_bytes(), content)

    def test_check_url_before_capture(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "vault"
            db = ScoutDatabase(root / "scout.sqlite3")
            url = "https://blog.example.org/agent-harness"

            def check(link: str) -> dict:
                args = ["--vault", str(vault), "--db", str(db.db_path), "check-url", link]
                output = io.StringIO()
                with (
                    redirect_stdout(output),
                    patch("core.clipper.default_html_fetcher") as fetch,
                    patch("core.clipper.generate_grounded_chinese_summary") as summarize,
                ):
                    self.assertEqual(main(args), 0)
                    fetch.assert_not_called()
                    summarize.assert_not_called()
                return json.loads(output.getvalue())

            self.assertEqual(check(url), {"status": "not_found"})
            self.assertFalse(db.db_path.exists())
            self.assertFalse(vault.exists())
            db.migrate()
            clipper = ScoutClipper(db, vault, image_fetcher=lambda url: (TINY_PNG_BYTES, "png"))
            clipper.writer.record_pending_retry(url, "retry")
            self.assertEqual(check(url), {"status": "not_found"})
            saved = clipper.clip_url(url, provided_html=SYNTHETIC_BLOG_HTML)
            self.assertEqual(saved.status, "clipped")
            article = Path(saved.absolute_path)
            original = article.read_bytes()
            self.assertEqual(check(url + "?utm_medium=chat"), {"status": "duplicate", "message": "已收录"})
            self.assertEqual(check(url + "?id=2"), {"status": "not_found"})
            self.assertEqual(article.read_bytes(), original)
            article.unlink()
            self.assertEqual(check(url), {"status": "not_found"})

    def test_fallback_omits_an_isolated_author_handle_but_keeps_mentions(self) -> None:
        sentence = "团队与 @scout_architect 在评测后发布了实验数据。"
        summary = generate_grounded_chinese_summary("测试", "@scout_architect\n\n" + sentence)
        self.assertEqual(summary, "**原文摘录**\n\n" + sentence)

    def test_summary_reuses_only_selected_body_images_across_file_index_and_receipt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = ScoutDatabase(root / "db")
            db.migrate()
            fetched = []

            def fetch(url):
                fetched.append(url)
                return TINY_PNG_BYTES, "png"

            clipper = ScoutClipper(db, root / "vault", image_fetcher=fetch)
            image = "https://cdn.example.org/harness-flow.png"
            lead = "**交接缺失**占失败的 68%。\n\n### 样本\n- 120 次评测"
            for i, alt in enumerate((None, "", "图示交接步骤")):
                with self.subTest(alt=alt):
                    url = f"https://example.org/article/{i}"
                    summary = lead if alt is None else f"{lead}\n\n![{alt}]({image})"
                    result = clipper.clip_url(url, provided_html=SYNTHETIC_BLOG_HTML, provided_summary=summary)
                    doc = parse_markdown_document(Path(result.absolute_path).read_text())
                    embed = next(line for line in doc.body.splitlines() if line.startswith("![["))
                    expected = lead if alt is None else f"{lead}\n\n{embed}"
                    if alt:
                        expected += f"\n*{alt}*"
                    self.assertEqual(doc.fields["summary"], expected)
                    self.assertEqual(result.summary, expected)
                    self.assertEqual(clipper.clip_url(url).summary, expected)
            self.assertEqual(fetched, [image] * 3)

    def test_fallback_groups_excerpts_without_changing_numbers_or_inventing_evidence(self) -> None:
        opening = "首轮试点中，研究人员主要使用工具阅读文献。"
        finding = "问卷发现平均耗时相差 1.9 倍。"
        limit = "样本仅覆盖参与试点的研究人员。"
        body = opening + finding + limit
        self.assertEqual(
            generate_grounded_chinese_summary("试点", body),
            f"**原文摘录**\n\n{opening}\n\n- {finding}\n- {limit}",
        )
        self.assertEqual(generate_grounded_chinese_summary("试点", opening), f"**原文摘录**\n\n{opening}")

    def test_clip_ordinary_webpage_preserves_structure_code_links_images_and_grounded_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "vault"
            db = ScoutDatabase(root / "scout.sqlite3")
            db.migrate()

            clipper = ScoutClipper(
                db=db,
                vault_root=vault,
                html_fetcher=lambda url: SYNTHETIC_BLOG_HTML,
                image_fetcher=lambda url: (TINY_PNG_BYTES, "png"),
            )
            res = clipper.clip_url("https://blog.example.org/agent-harness")

            self.assertEqual(res.status, "clipped")
            self.assertEqual(res.source_type, "webpage")
            self.assertTrue(res.relative_path.startswith("Clippings/"))
            self.assertTrue(res.summary)
            # Grounded summary must reference real content from the article (e.g. 120 / 68% / 交接 / Harness)
            self.assertTrue(any(k in res.summary for k in ("120", "68%", "交接", "Harness", "基准")))
            self.assertIn("Harness Engineering", res.tags)
            with db.connect() as conn:
                self.assertTrue(conn.execute("SELECT rationale FROM article_tags JOIN tags ON tag_id=id "
                                             "WHERE name='Harness Engineering'").fetchone()[0])

            md_text = (vault / res.relative_path).read_text(encoding="utf-8")
            self.assertIn("## 1. 显式任务清单与状态回放", md_text)
            self.assertIn("> 所有跨会话状态必须落盘到结构化文件", md_text)
            self.assertIn("[规格驱动交付指南](https://example.org/spec-guide)", md_text)
            self.assertIn("```python", md_text)
            self.assertIn("def verify_handoff", md_text)
            self.assertIn("![[Clippings/_resources/", md_text)
            # Nav, comments, footer must be excluded
            self.assertNotIn("无关评论不应出现在正文", md_text)
            self.assertNotIn("Copyright 2026 Synthetic Corp", md_text)

    def test_duplicate_url_submission_returns_existing_record(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "vault"
            db = ScoutDatabase(root / "scout.sqlite3")
            db.migrate()
            clipper = ScoutClipper(
                db=db,
                vault_root=vault,
                html_fetcher=lambda url: SYNTHETIC_BLOG_HTML,
                image_fetcher=lambda url: (TINY_PNG_BYTES, "png"),
            )
            r1 = clipper.clip_url("https://blog.example.org/agent-harness")
            r2 = clipper.clip_url("https://blog.example.org/agent-harness?utm_medium=chat")
            self.assertEqual(r1.article_id, r2.article_id)
            self.assertTrue(r2.is_duplicate)
            self.assertEqual(len(list((vault / "Clippings").glob("*.md"))), 1)


if __name__ == "__main__":
    unittest.main()
