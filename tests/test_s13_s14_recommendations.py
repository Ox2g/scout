import datetime as dt
import tempfile
import unittest
from pathlib import Path

from core.cli import build_parser
from core.clipper import ScoutClipper
from core.db import ScoutDatabase
from core.recommender import RecommendationService
from core.tags_sync import TagSyncService
from core.writer import ClippingPayload, ClippingWriter


class TestS13AndS14Recommendations(unittest.TestCase):
    def test_preference_cli_accepts_one_tag_list_and_keeps_old_arguments(self) -> None:
        parser = build_parser()
        base = ["prefer", "优先看教程", "--direction", "boost"]
        current = parser.parse_args([*base, "--tags", "AI 智能体,教程"])
        self.assertEqual(current.topics, "AI 智能体,教程")
        old = parser.parse_args([*base, "--topics", "AI 智能体", "--formats", "教程"])
        self.assertEqual((old.topics, old.formats), ("AI 智能体", "教程"))

    def _save_article(
        self,
        writer: ClippingWriter,
        title: str,
        url: str,
        summary: str | None,
        tags: list[str],
        body: str = "正文内容。",
    ) -> str:
        res = writer.save(
            ClippingPayload(
                title=title,
                source_url=url,
                created_date="2026-12-11",
                summary=summary,
                tags=tags,
                body_markdown=body,
            )
        )
        return res.article_id

    def test_s13_cold_start_missing_summary_and_explicit_focus(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "vault"
            db = ScoutDatabase(root / "scout.sqlite3")
            db.migrate()
            tag_svc = TagSyncService(db)
            writer = ClippingWriter(db=db, vault_root=vault, tag_assign_hook=tag_svc.assign_article_tags)
            rec_svc = RecommendationService(db)

            # 1. Missing summary -> 待总结
            no_sum_id = self._save_article(
                writer,
                "无概要文章",
                "https://example.org/no-sum",
                summary=None,
                tags=["AI 智能体"],
            )
            r_no_sum = rec_svc.recommend_article(no_sum_id)
            self.assertEqual(r_no_sum.tier, "待总结")

            # 2. Cold start differentiates empirical experiment vs survey vs brief release
            exp_id = self._save_article(
                writer,
                "Agent 记忆检索对照实验",
                "https://example.org/exp",
                summary="作者进行了三组可复现对照实验，量化长上下文检索失败率，给出完整实测数据。",
                tags=["AI 智能体", "上下文与记忆", "研究"],
            )
            survey_id = self._save_article(
                writer,
                "Agent 记忆方案年度综述",
                "https://example.org/survey",
                summary="这篇综述对比了五种记忆更新框架，最后两节总结了各自的适用场景。",
                tags=["AI 智能体", "上下文与记忆", "观点"],
            )
            news_id = self._save_article(
                writer,
                "Agent CLI v3.0 发布快讯",
                "https://example.org/news",
                summary="该动态宣布新版本上线时间，尚未提供评测数据或实测结果。",
                tags=["AI 智能体", "工具发布"],
            )

            r_exp = rec_svc.recommend_article(exp_id)
            r_survey = rec_svc.recommend_article(survey_id)
            r_news = rec_svc.recommend_article(news_id)

            self.assertEqual(r_exp.tier, "精读")
            self.assertIn("偏好", r_exp.rationale)  # cold start explains limited preference evidence
            self.assertEqual(r_survey.tier, "略读")
            self.assertEqual(r_news.tier, "仅需了解")

            # 3. Explicit focus direction overrides default
            rec_svc.add_explicit_preference(
                statement="这周重点跟进该工具发布",
                scope_topics=["AI 智能体"],
                content_formats=["工具发布"],
                direction="pin_tier",
                target_tier="精读",
                valid_until_utc=(dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=7)).isoformat(),
                source_host="codex",
            )
            news2_id = self._save_article(
                writer,
                "Agent CLI v3.1 发布快讯",
                "https://example.org/news-31",
                summary="宣布 v3.1 版本发布与上线窗口。",
                tags=["AI 智能体", "工具发布"],
            )
            r_news2 = rec_svc.recommend_article(news2_id)
            self.assertEqual(r_news2.tier, "精读")
            self.assertIn("这周重点跟进该工具发布", r_news2.rationale)

    def test_s14_autonomous_learning_from_repeated_overrides_and_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "vault"
            db = ScoutDatabase(root / "scout.sqlite3")
            db.migrate()
            tag_svc = TagSyncService(db)
            writer = ClippingWriter(db=db, vault_root=vault, tag_assign_hook=tag_svc.assign_article_tags)
            rec_svc = RecommendationService(db)

            # User repeatedly demotes tool release news to 仅需了解 across 2 distinct articles
            n1 = self._save_article(
                writer,
                "工具 A 发布公告",
                "https://example.org/tool-a",
                summary="工具 A 新版本上线，附带安装命令与更新列表，实测细节较少。",
                tags=["AI 智能体", "工具发布"],
            )
            n2 = self._save_article(
                writer,
                "工具 B 发布快讯",
                "https://example.org/tool-b",
                summary="工具 B 宣布新版发布，支持新的 CLI 参数，无基准评测。",
                tags=["AI 智能体", "工具发布"],
            )
            rec_svc.recommend_article(n1)
            rec_svc.recommend_article(n2)
            rec_svc.override_recommendation(n1, "仅需了解", reason="快讯没有实测数据", source_host="macos")
            rec_svc.override_recommendation(n2, "仅需了解", reason="工具发布只需看概要", source_host="macos")

            # User repeatedly promotes reproducible experiment articles to 精读 across 2 distinct articles
            e1 = self._save_article(
                writer,
                "记忆机制可复现实验 1",
                "https://example.org/exp-1",
                summary="介绍一种轻量实验设置，含可复现脚本与对照指标。",
                tags=["AI 智能体", "案例"],
            )
            e2 = self._save_article(
                writer,
                "记忆机制可复现实验 2",
                "https://example.org/exp-2",
                summary="复盘生产环境可复现实验结果与误差分析。",
                tags=["AI 智能体", "案例"],
            )
            rec_svc.recommend_article(e1)
            rec_svc.recommend_article(e2)
            rec_svc.override_recommendation(e1, "精读", reason="有可复现实验", source_host="macos")
            rec_svc.override_recommendation(e2, "精读", reason="带可复现实验数据", source_host="macos")

            # Single open on an unrelated topic article must NOT trigger demotion
            unrelated = self._save_article(
                writer,
                "数据管道架构综述",
                "https://example.org/data-pipe",
                summary="系统综述流批一体数据管道设计，重点看后半段容错方案。",
                tags=["数据工程", "观点"],
            )
            r_unrel_before = rec_svc.recommend_article(unrelated)
            rec_svc.record_reading_event(unrelated, "article_open", source_host="macos")

            # New articles after autonomous learning
            new_news = self._save_article(
                writer,
                "工具 C 发布公告",
                "https://example.org/tool-c",
                summary="工具 C 发布新版本，提供实测样例但核心仍是发布公告。",
                tags=["AI 智能体", "工具发布"],
            )
            new_exp = self._save_article(
                writer,
                "Agent 编排可复现实验 3",
                "https://example.org/exp-3",
                summary="给出可复现实验脚本和延迟分布对比。",
                tags=["AI 智能体", "案例"],
            )
            r_new_news = rec_svc.recommend_article(new_news)
            r_new_exp = rec_svc.recommend_article(new_exp)

            self.assertEqual(r_new_news.tier, "仅需了解")
            self.assertEqual(r_new_exp.tier, "精读")
            self.assertGreater(r_new_news.policy_version, 1)
            # Rationale should mention learned preference for content format / evidence
            self.assertTrue("工具发布" in r_new_news.rationale or "快讯" in r_new_news.rationale or "学习" in r_new_news.rationale)
            self.assertTrue("可复现" in r_new_exp.rationale or "实验" in r_new_exp.rationale or "学习" in r_new_exp.rationale)

            # Unrelated topic keeps original policy
            unrelated2 = self._save_article(
                writer,
                "数据管道架构综述 2",
                "https://example.org/data-pipe-2",
                summary="这篇综述对比了两种数据管道容错方案，重点看最后两节。",
                tags=["数据工程", "观点"],
            )
            r_unrel_after = rec_svc.recommend_article(unrelated2)
            self.assertEqual(r_unrel_after.tier, r_unrel_before.tier)

    def test_clipper_returns_recommendation_in_reply(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "vault"
            db = ScoutDatabase(root / "scout.sqlite3")
            db.migrate()
            rec_svc = RecommendationService(db)
            clipper = ScoutClipper(
                db=db,
                vault_root=vault,
                html_fetcher=lambda u: "<article><h1>Agent 评测实测</h1><p>本文包含 50 组对照实验和可复现基准数据。</p></article>",
                recommender=rec_svc,
            )
            res = clipper.clip_url("https://example.org/agent-bench")
            self.assertIn(res.recommendation_tier, {"精读", "略读", "仅需了解"})
            self.assertTrue(res.recommendation_rationale)


if __name__ == "__main__":
    unittest.main()
