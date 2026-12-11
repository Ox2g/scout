import concurrent.futures
import datetime as dt
import tempfile
import unittest
from pathlib import Path

from core.db import ScoutDatabase
from core.recommender import RecommendationService
from core.tags_sync import TagSyncService
from core.writer import ClippingPayload, ClippingWriter


class TestS15CrossHostPolicyAndRollback(unittest.TestCase):
    def _save(self, writer: ClippingWriter, title: str, url: str, summary: str, tags: list[str]) -> str:
        return writer.save(
            ClippingPayload(
                title=title,
                source_url=url,
                created_date="2026-12-11",
                summary=summary,
                tags=tags,
                body_markdown="正文。",
            )
        ).article_id

    def test_cross_host_sharing_replay_idempotency_and_concurrency(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "vault"
            db = ScoutDatabase(root / "scout.sqlite3")
            db.migrate()
            tag_svc = TagSyncService(db)
            writer = ClippingWriter(db=db, vault_root=vault, tag_assign_hook=tag_svc.assign_article_tags)

            codex_rec = RecommendationService(db)
            agy_rec = RecommendationService(db)
            wb_rec = RecommendationService(db)

            a1 = self._save(writer, "工具快讯 1", "https://example.org/r1", "宣布新版本上线。", ["AI 智能体", "工具发布"])
            a2 = self._save(writer, "工具快讯 2", "https://example.org/r2", "发布新版本公告。", ["AI 智能体", "工具发布"])

            codex_rec.recommend_article(a1, source_host="codex")
            codex_rec.recommend_article(a2, source_host="codex")

            # Host Codex records overrides; WorkBuddy replays the exact same overrides -> must dedupe
            # Also test an article whose initial tier was 精读 so from_tier changes between call 1 and replay call 2
            a_exp = self._save(
                writer,
                "工具发布含少量基准",
                "https://example.org/r-exp",
                "新版本发布公告，附带一个简单基准对照实验。",
                ["AI 智能体", "工具发布"],
            )
            r_exp_init = codex_rec.recommend_article(a_exp, source_host="codex")
            self.assertEqual(r_exp_init.tier, "精读")

            codex_rec.override_recommendation(a_exp, "仅需了解", reason="快讯无需精读", source_host="codex")
            wb_rec.override_recommendation(a_exp, "仅需了解", reason="快讯无需精读", source_host="workbuddy")
            codex_rec.override_recommendation(a1, "仅需了解", reason="快讯无需精读", source_host="codex")
            wb_rec.override_recommendation(a1, "仅需了解", reason="快讯无需精读", source_host="workbuddy")
            codex_rec.override_recommendation(a2, "仅需了解", reason="快讯无需精读", source_host="codex")
            wb_rec.override_recommendation(a2, "仅需了解", reason="快讯无需精读", source_host="workbuddy")

            with db.connect() as conn:
                fb_count = conn.execute("SELECT COUNT(*) FROM feedback_events").fetchone()[0]
            self.assertEqual(fb_count, 3, "Identical feedback replayed across hosts must only store once even when initial tier changed")

            # Concurrent policy learning across 4 hosts simultaneously -> must produce exactly 1 policy bump (v2)
            def trigger_learn(host_name: str):
                svc = RecommendationService(db)
                return svc.learn_from_feedback(source_host=host_name)

            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(trigger_learn, ["codex", "workbuddy", "deepseek-harness", "antigravity"]))

            updated_calls = [r for r in results if r.updated]
            self.assertEqual(len(updated_calls), 1)
            self.assertEqual(updated_calls[0].policy_version, 2)

            # Antigravity host reads shared v2 policy immediately
            a3 = self._save(writer, "工具快讯 3", "https://example.org/r3", "工具 C 宣布发布新版，附简单更新说明。", ["AI 智能体", "工具发布"])
            r3 = agy_rec.recommend_article(a3, source_host="antigravity")
            self.assertEqual(r3.policy_version, 2)
            self.assertEqual(r3.tier, "仅需了解")

    def test_temporary_preference_expiry_and_rollback_without_retrigger_preserving_manual_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "vault"
            db = ScoutDatabase(root / "scout.sqlite3")
            db.migrate()
            tag_svc = TagSyncService(db)
            writer = ClippingWriter(db=db, vault_root=vault, tag_assign_hook=tag_svc.assign_article_tags)

            now = {"t": dt.datetime(2026, 12, 11, 10, 0, 0, tzinfo=dt.timezone.utc)}
            rec = RecommendationService(db, clock=lambda: now["t"])

            # Learn a rule: AI 智能体 + 工具发布 -> 仅需了解 (v2)
            t1 = self._save(writer, "发布 1", "https://example.org/p1", "新版本上线公告。", ["AI 智能体", "工具发布"])
            t2 = self._save(writer, "发布 2", "https://example.org/p2", "新版本发布快讯。", ["AI 智能体", "工具发布"])
            rec.recommend_article(t1)
            rec.recommend_article(t2)
            rec.override_recommendation(t1, "仅需了解", reason="快讯不精读", source_host="macos")
            rec.override_recommendation(t2, "仅需了解", reason="快讯不精读", source_host="macos")
            upd = rec.learn_from_feedback(source_host="codex")
            self.assertTrue(upd.updated)
            learned_ver = upd.policy_version

            # Temporary explicit preference for 7 days overrides learned rule
            rec.add_explicit_preference(
                statement="这周重点跟进该工具发布",
                scope_topics=["AI 智能体"],
                content_formats=["工具发布"],
                direction="pin_tier",
                target_tier="精读",
                valid_until_utc=(now["t"] + dt.timedelta(days=7)).isoformat(),
                source_host="antigravity",
            )

            # Day +2: explicit preference active -> 精读
            now["t"] = dt.datetime(2026, 12, 13, 10, 0, 0, tzinfo=dt.timezone.utc)
            t3 = self._save(writer, "发布 3（本周内）", "https://example.org/p3", "工具本周发布小版本。", ["AI 智能体", "工具发布"])
            r3 = rec.recommend_article(t3, source_host="codex")
            self.assertEqual(r3.tier, "精读")
            self.assertIn("这周重点跟进该工具发布", r3.rationale)

            # Day +8: temporary preference expired -> reverts to learned v2 rule (仅需了解)
            now["t"] = dt.datetime(2026, 12, 19, 10, 0, 0, tzinfo=dt.timezone.utc)
            t4 = self._save(writer, "发布 4（过期后）", "https://example.org/p4", "工具下周发布小版本。", ["AI 智能体", "工具发布"])
            r4 = rec.recommend_article(t4, source_host="deepseek-harness")
            self.assertEqual(r4.tier, "仅需了解")
            self.assertIn("学习", r4.rationale)

            # Inspect history & rollback learned_ver
            history = rec.inspect_policy_history()
            self.assertTrue(any(h["version"] == learned_ver and h["evidence_feedback_ids"] for h in history))

            rb = rec.rollback_policy(learned_ver, source_host="antigravity", reason="恢复默认推荐策略")
            self.assertEqual(rb["rolled_back_version"], learned_ver)
            self.assertEqual(len(rb["retracted_feedback_ids"]), 2)

            # Next learn cycle MUST NOT re-trigger from the retracted old feedback
            relearn = rec.learn_from_feedback(source_host="codex")
            self.assertFalse(relearn.updated)
            self.assertEqual(relearn.policy_version, rb["new_policy_version"])

            # Manual override on t1 is preserved even when re-recommending t1
            r_t1_after = rec.recommend_article(t1, source_host="codex")
            self.assertTrue(r_t1_after.is_manual_override)
            self.assertEqual(r_t1_after.tier, "仅需了解")


if __name__ == "__main__":
    unittest.main()
