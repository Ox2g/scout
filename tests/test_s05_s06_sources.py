import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from core.cli import main
from core.clipper import ScoutClipper
from core.db import ScoutDatabase
from core.recommender import RecommendationService
from core.sources import extract_wechat_article, extract_x_content
from tests.fixtures.synthetic_vault import TINY_PNG_BYTES

WECHAT_READABLE_HTML = """<!DOCTYPE html>
<html>
<head>
  <meta property="og:title" content="公众号深度复盘：长程 Agent 记忆压测">
</head>
<body>
  <h1 id="activity-name">公众号深度复盘：长程 Agent 记忆压测</h1>
  <div id="meta_content">
    <a id="js_name">系统工程实验室</a>
    <em id="publish_time">2026-12-10</em>
  </div>
  <div id="js_content">
    <p>我们在真实任务队列中跑了 80 轮记忆召回对照实验，记录了上下文压缩后的准确率变化。</p>
    <p><img data-src="https://mmbiz.qpic.cn/synthetic_chart.png" alt="记忆压测曲线"></p>
    <p>结论表明，显式结构化摘要比直接截断历史消息减少 42% 的遗忘错误。</p>
  </div>
</body>
</html>
"""

WECHAT_BLOCKED_HTML = """<!DOCTYPE html>
<html>
<head><title>微信公众平台</title></head>
<body>
  <div class="weui-msg">
    <h2>环境异常</h2>
    <p>当前环境异常，完成验证后即可继续访问。</p>
    <a href="#">去验证</a>
  </div>
</body>
</html>
"""

X_SHORT_STATUS_HTML = """<!DOCTYPE html>
<html>
<body>
  <main>
    <article data-testid="tweet" data-primary="true">
      <div data-testid="User-Name"><span>Ada Engineer</span><span>@ada_dev</span></div>
      <div data-testid="tweetText">刚刚完成 Agent 评测框架的回归基准，错误恢复率从 61% 提升到 89%。</div>
      <div data-testid="tweetPhoto"><img src="https://pbs.twimg.com/media/bench_result.png" alt="bench"></div>
      <a href="/ada_dev/status/1900000000000000099"><time datetime="2026-12-11T02:00:00.000Z">Dec 11, 2026</time></a>
    </article>
    <article data-testid="tweet" data-is-reply="true">
      <div data-testid="User-Name"><span>Random Commenter</span><span>@commenter</span></div>
      <div data-testid="tweetText">这条评论回复绝对不应该混入原帖正文！</div>
    </article>
    <section class="more-posts">
      <h2>Discover more</h2>
      <p>推荐流里的无关帖子不应出现。</p>
    </section>
  </main>
</body>
</html>
"""

X_FULL_ARTICLE_HTML = """<!DOCTYPE html>
<html>
<head>
  <meta property="og:title" content="为什么多 Agent 交接需要不可变契约">
</head>
<body>
  <main>
    <div data-testid="twitterArticleReadView">
      <h1>为什么多 Agent 交接需要不可变契约</h1>
      <div data-testid="User-Name"><span>@architect_x</span></div>
      <p>本文基于六个生产团队的实践，拆解多 Agent 协作中最容易静默失效的三种状态漂移。</p>
      <h2>一、统一本地索引作为唯一事实来源</h2>
      <p>所有 Agent 共用同一套 SQLite 索引与版本号，避免上下文覆盖彼此的写入。</p>
      <img src="https://pbs.twimg.com/media/x_article_diagram.png" alt="契约图">
    </div>
    <section class="replies">
      <p>评论区的吐槽不应该混入长文正文。</p>
    </section>
  </main>
</body>
</html>
"""

X_PREVIEW_CARD_ONLY_HTML = """<!DOCTYPE html>
<html>
<body>
  <main>
    <article data-testid="tweet" data-primary="true">
      <div data-testid="User-Name"><span>@architect_x</span></div>
      <a href="/architect_x/status/1900000000000000100"><time datetime="2026-12-11">Dec 11</time></a>
      <div data-testid="tweetText">写了一篇关于 Agent 长期记忆架构的长文，点卡片看全文。</div>
      <div data-testid="article-preview-card">
        <h3>Agent 长期记忆架构万字长文</h3>
        <p>本文探讨了长期记忆分层设计……（仅预览片段）</p>
        <a href="https://x.com/architect_x/article/999888777">Read full article</a>
      </div>
    </article>
  </main>
</body>
</html>
"""



WECHAT_PAGE_LEVEL_NOISE_HTML = """<!DOCTYPE html>
<html>
<head>
  <meta property="og:title" content="Ontology 设计速查">
</head>
<body id="activity-detail" class="zh_CN wx_wap_page mm_appmsg comment_feature discuss_tab appmsg_skin_default">
  <h1 id="activity-name">Ontology 设计速查</h1>
  <div id="meta_content"><a id="js_name">Datablau</a></div>
  <div class="rich_media_content js_underline_content" id="js_content" style="visibility: hidden; opacity: 0;">
    <p>Ontology 不是数据的镜子，而是组织运转方式的模型。</p>
    <p>先理解领域，再设计对象模型，最后映射源数据。</p>
  </div>
</body>
</html>
"""

class TestS05AndS06Sources(unittest.TestCase):
    def test_x_selects_verified_permalink_and_ignores_quotes(self) -> None:
        page = """
          <article data-testid="tweet"><a href="/other/status/222"><time>Dec 11</time></a>
            <div data-testid="tweetText">无关帖子</div>
          </article>
          <article data-testid="tweet">
            <a href="/i/web/status/111"><time datetime="2026-12-11">Dec 11</time></a>
            <div data-testid="tweetText">目标正文</div>
            <div data-testid="quoteTweet">
              <a href="/quoted/status/333"><time>Dec 11</time></a>
              <div data-testid="tweetText">引用帖子</div>
            </div>
          </article>
          <article data-testid="tweet" data-is-reply="true">
            <a href="/target/status/111"><time>Dec 11</time></a>
            <div data-testid="tweetText">无关回复</div>
          </article>
        """
        result = extract_x_content("https://x.com/target/status/111", page)
        self.assertIsNone(result.blocked_reason)
        self.assertEqual(result.body_markdown, "目标正文")
        self.assertEqual(result.published_date, "2026-12-11")
        quoted = extract_x_content("https://x.com/quoted/status/333", page)
        self.assertIn("x_status_identity_unverified", quoted.blocked_reason or "")

    def test_x_leaves_unverified_or_duplicate_candidates_pending(self) -> None:
        url = "https://x.com/target/status/111"
        unverified = """
          <article data-testid="tweet" data-primary="true">
            <div data-testid="tweetText">含有一个外站链接
              <a href="https://x.com.example.org/target/status/111"><time>Dec 11</time></a>
            </div>
          </article>
        """
        matched = """
          <article data-testid="tweet" data-tweet-id="111">
            <div data-testid="tweetText">同一个身份</div>
          </article>
        """
        for page in [unverified, matched * 2]:
            with self.subTest(page=page):
                result = extract_x_content(url, page)
                self.assertIn("x_status_identity_unverified", result.blocked_reason or "")
                self.assertEqual(result.body_markdown, "")

    def test_x_normal_link_cards_and_malformed_secondary_links_do_not_hide_a_verified_status(self) -> None:
        url = "https://x.com/target/status/111"
        page = """
          <article data-testid="tweet" data-tweet-id="111">
            <a href="https://["><time>broken timestamp link</time></a>
            <div data-testid="tweetText">普通链接分享</div>
            <div data-testid="card.wrapper"><a href="https://example.org/article/22">外站正文</a></div>
          </article>
        """
        resolved = extract_x_content(url, page)
        self.assertIsNone(resolved.blocked_reason)
        self.assertEqual(resolved.body_markdown, "普通链接分享")

    def test_s05_wechat_page_level_comment_class_keeps_article_body(self) -> None:
        url = "https://mp.weixin.qq.com/s?__biz=MzA0&mid=102&idx=1&sn=noise"
        doc = extract_wechat_article(url, WECHAT_PAGE_LEVEL_NOISE_HTML)
        self.assertIsNone(doc.blocked_reason)
        self.assertIn("Ontology 不是数据的镜子", doc.body_markdown)
        self.assertIn("先理解领域", doc.body_markdown)

    def test_wechat_preflight_checks_the_share_alias_before_capture(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "vault"
            db = ScoutDatabase(root / "scout.sqlite3")
            db.migrate()
            short = "https://mp.weixin.qq.com/s/Abcdef123"
            long = "https://mp.weixin.qq.com/s?__biz=MzA0&mid=100&idx=1&sn=xyz"
            args = ["--vault", str(vault), "--db", str(db.db_path), "check-url", long, "--alias"]
            clipper = ScoutClipper(db, vault, image_fetcher=lambda u: (TINY_PNG_BYTES, "png"))
            saved = clipper.clip_url(short, provided_html=WECHAT_READABLE_HTML)
            self.assertEqual(saved.status, "clipped")
            for alias, code, status in [(short, 0, "duplicate"), (short + "x", 0, "not_found"),
                                         ("invalid", 2, "error")]:
                with redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(main([*args, alias]), code)
                    self.assertEqual(json.loads(output.getvalue())["status"], status)
            self.assertEqual(len(list(vault.rglob("*.md"))), 1)

    def test_s05_wechat_readable_and_blocked_retry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "vault"
            db = ScoutDatabase(root / "scout.sqlite3")
            db.migrate()
            url = "https://mp.weixin.qq.com/s?__biz=MzA0&mid=100&idx=1&sn=xyz"

            # First attempt hits WeChat captcha/blocked page
            blocked_clipper = ScoutClipper(
                db=db,
                vault_root=vault,
                html_fetcher=lambda u: WECHAT_BLOCKED_HTML,
                image_fetcher=lambda u: (TINY_PNG_BYTES, "png"),
                recommender=RecommendationService(db),
            )
            r_blocked = blocked_clipper.clip_url(url)
            self.assertEqual(r_blocked.status, "pending_retry")
            self.assertIn("wechat", r_blocked.source_type)
            self.assertTrue(r_blocked.retry_reason)
            # Must NOT write broken HTML file to Obsidian
            self.assertEqual(list((vault / "Clippings").glob("*.md")) if (vault / "Clippings").exists() else [], [])

            # Retry with readable HTML captured from user browser succeeds and reuses article_id
            ok_clipper = ScoutClipper(
                db=db,
                vault_root=vault,
                html_fetcher=lambda u: WECHAT_READABLE_HTML,
                image_fetcher=lambda u: (TINY_PNG_BYTES, "png"),
                recommender=RecommendationService(db),
            )
            r_ok = ok_clipper.clip_url(url)
            self.assertEqual(r_ok.status, "clipped")
            self.assertEqual(r_ok.article_id, r_blocked.article_id)
            self.assertEqual(r_ok.title, "公众号深度复盘：长程 Agent 记忆压测")
            md = (vault / r_ok.relative_path).read_text(encoding="utf-8")
            self.assertIn("系统工程实验室", md)
            self.assertIn("![[Clippings/_resources/", md)
            self.assertIn("42%", md)

    def test_s06_x_short_status_excludes_replies_and_recommendations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "vault"
            db = ScoutDatabase(root / "scout.sqlite3")
            db.migrate()
            clipper = ScoutClipper(
                db=db,
                vault_root=vault,
                html_fetcher=lambda u: X_SHORT_STATUS_HTML,
                image_fetcher=lambda u: (TINY_PNG_BYTES, "png"),
                recommender=RecommendationService(db),
            )
            res = clipper.clip_url("https://x.com/ada_dev/status/1900000000000000099")
            self.assertEqual(res.status, "clipped")
            self.assertEqual(res.source_type, "x_status")
            self.assertIn("ada_dev", res.title)
            md = (vault / res.relative_path).read_text(encoding="utf-8")
            self.assertIn("89%", md)
            self.assertIn("![[Clippings/_resources/", md)
            self.assertNotIn("这条评论回复绝对不应该混入原帖正文", md)
            self.assertNotIn("推荐流里的无关帖子不应出现", md)

    def test_s06_x_full_article_and_preview_only_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "vault"
            db = ScoutDatabase(root / "scout.sqlite3")
            db.migrate()

            # 1. Card-preview-only must be refused as pending_retry
            preview_clipper = ScoutClipper(
                db=db,
                vault_root=vault,
                html_fetcher=lambda u: X_PREVIEW_CARD_ONLY_HTML,
                image_fetcher=lambda u: (TINY_PNG_BYTES, "png"),
            )
            r_prev = preview_clipper.clip_url("https://x.com/architect_x/status/1900000000000000100")
            self.assertEqual(r_prev.status, "pending_retry")
            self.assertIn("preview", (r_prev.retry_reason or "").lower())
            self.assertEqual(list((vault / "Clippings").glob("*.md")) if (vault / "Clippings").exists() else [], [])

            # 2. Expanded full X Article clips cleanly
            full_clipper = ScoutClipper(
                db=db,
                vault_root=vault,
                html_fetcher=lambda u: X_FULL_ARTICLE_HTML,
                image_fetcher=lambda u: (TINY_PNG_BYTES, "png"),
                recommender=RecommendationService(db),
            )
            r_full = full_clipper.clip_url("https://x.com/architect_x/article/999888777")
            self.assertEqual(r_full.status, "clipped")
            self.assertEqual(r_full.source_type, "x_article")
            self.assertEqual(r_full.title, "为什么多 Agent 交接需要不可变契约")
            md = (vault / r_full.relative_path).read_text(encoding="utf-8")
            self.assertIn("统一本地索引作为唯一事实来源", md)
            self.assertIn("![[Clippings/_resources/", md)
            self.assertNotIn("评论区的吐槽不应该混入长文正文", md)


if __name__ == "__main__":
    unittest.main()
