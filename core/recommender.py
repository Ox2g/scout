"""Three-tier reading recommendation, feedback, autonomous policy learning, and rollback (S13-S15)."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import sqlite3
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

from core.db import READING_HINT_TAGS, ScoutDatabase
from core.logging_utils import ScoutLogger, utc_now_iso

TIER_DEEP = "精读"
TIER_SKIM = "略读"
TIER_FYI = "仅需了解"
TIER_PENDING = "待总结"
VALID_TIERS = {TIER_DEEP, TIER_SKIM, TIER_FYI}

_TIER_RANK = {TIER_FYI: 0, TIER_SKIM: 1, TIER_DEEP: 2}
_RANK_TO_TIER = {0: TIER_FYI, 1: TIER_SKIM, 2: TIER_DEEP}

_EVIDENCE_PATTERNS: dict[str, list[str]] = {
    "reproducible_experiment": ["对照实验", "可复现", "实测", "消融", "基准评测", "实验设计", "误差分析", "benchmark", "ablation"],
    "brief_release_news": ["发布", "上线", "快讯", "宣布", "公告", "新版本", "版本更新", "上线时间"],
    "survey_overview": ["综述", "对比了", "盘点", "总结了", "概览", "框架对比", "年度综述"],
    "case_study": ["案例", "复盘", "生产环境", "交接清单", "落地实践", "反例"],
}


_NEGATED_EVIDENCE_RE = re.compile(
    r"(尚未|未提供|未给出|没有|缺乏|缺少|无)[^，。；\n]{0,10}(对照实验|可复现|实测|消融|基准评测|实验设计|评测|benchmark)",
    re.IGNORECASE,
)


def extract_evidence_signals(title: str, summary: str, content_format: str | None = None) -> list[str]:
    text = f"{title or ''}\n{summary or ''}".lower()
    # Mask negated evidence statements such as "尚未提供实测结果" so they don't count as positive evidence
    positive_text = _NEGATED_EVIDENCE_RE.sub("", text)
    signals: list[str] = []
    for sig_name, keywords in _EVIDENCE_PATTERNS.items():
        haystack = positive_text if sig_name == "reproducible_experiment" else text
        if any(kw.lower() in haystack for kw in keywords):
            signals.append(sig_name)
    if content_format == "工具发布" and "brief_release_news" not in signals:
        signals.append("brief_release_news")
    if content_format == "研究" and "reproducible_experiment" not in signals:
        signals.append("reproducible_experiment")
    return signals


def _parse_utc(ts: str | None) -> dt.datetime | None:
    if not ts:
        return None
    parsed = dt.datetime.fromisoformat(ts)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


@dataclass
class RecommendationResult:
    recommendation_id: str
    article_id: str
    tier: str
    rationale: str
    summary_version: int
    policy_version: int
    is_manual_override: bool = False
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass
class PolicyUpdateResult:
    updated: bool
    policy_version: int
    summary: str
    applied_rules: list[dict[str, Any]] = field(default_factory=list)
    consumed_feedback_ids: list[str] = field(default_factory=list)


class RecommendationService:
    """Computes grounded recommendations, ingests feedback, learns policies, and supports rollback."""

    def __init__(
        self,
        db: ScoutDatabase,
        *,
        logger: ScoutLogger | None = None,
        clock: Callable[[], dt.datetime] | None = None,
    ) -> None:
        self.db = db
        self.logger = logger
        self._clock = clock or (lambda: dt.datetime.now(dt.timezone.utc))

    def _now_dt(self) -> dt.datetime:
        now = self._clock()
        if now.tzinfo is None:
            return now.replace(tzinfo=dt.timezone.utc)
        return now.astimezone(dt.timezone.utc)

    def _now_iso(self) -> str:
        return self._now_dt().isoformat()

    def _get_article_context(self, conn: sqlite3.Connection, article_id: str) -> dict[str, Any]:
        art = conn.execute("SELECT * FROM articles WHERE id = ?", (article_id,)).fetchone()
        if art is None:
            raise KeyError(f"article not found: {article_id}")
        tag_rows = conn.execute(
            """
            SELECT t.name
            FROM article_tags at JOIN tags t ON t.id = at.tag_id
            WHERE at.article_id = ? AND at.suppressed = 0 AND t.status = 'active'
              AND t.kind != 'system'
            ORDER BY t.name
            """,
            (article_id,),
        ).fetchall()
        topics = [r["name"] for r in tag_rows]
        # Historical feedback has a single optional format field. Match preferences against all tags below.
        content_format = next((name for name in topics if name in READING_HINT_TAGS), "")
        signals = extract_evidence_signals(art["title"], art["summary"] or "", content_format)
        return {
            "article": art,
            "topics": topics,
            "content_format": content_format,
            "signals": signals,
        }

    def _get_active_policy(self, conn: sqlite3.Connection) -> sqlite3.Row:
        row = conn.execute(
            "SELECT * FROM policy_versions WHERE is_active = 1 ORDER BY version DESC LIMIT 1"
        ).fetchone()
        if row is None:
            raise RuntimeError("no active policy version found")
        return row

    def _expire_preferences(self, conn: sqlite3.Connection, now_dt: dt.datetime) -> int:
        rows = conn.execute(
            "SELECT id, valid_until_utc FROM user_preferences WHERE status = 'active' AND valid_until_utc IS NOT NULL"
        ).fetchall()
        expired_count = 0
        now_iso = now_dt.isoformat()
        for r in rows:
            until = _parse_utc(r["valid_until_utc"])
            if until is not None and until <= now_dt:
                conn.execute(
                    "UPDATE user_preferences SET status = 'expired', updated_at_utc = ? WHERE id = ?",
                    (now_iso, r["id"]),
                )
                expired_count += 1
        return expired_count

    def add_explicit_preference(
        self,
        *,
        statement: str,
        scope_topics: list[str] | None = None,
        content_formats: list[str] | None = None,
        evidence_preference: str = "",
        direction: str = "boost",
        target_tier: str = TIER_DEEP,
        valid_until_utc: str | None = None,
        source_host: str = "local",
    ) -> str:
        if direction not in {"boost", "demote", "pin_tier"}:
            raise ValueError(f"invalid direction: {direction}")
        now_iso = self._now_iso()
        pref_id = f"pref-{uuid.uuid4().hex[:10]}"
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO user_preferences (
                    id, scope_topics_json, content_formats_json, evidence_preference,
                    direction, target_tier, statement, is_explicit,
                    valid_from_utc, valid_until_utc, status, source_host,
                    created_at_utc, updated_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, 'active', ?, ?, ?)
                """,
                (
                    pref_id,
                    json.dumps(scope_topics or [], ensure_ascii=False),
                    json.dumps(content_formats or [], ensure_ascii=False),
                    evidence_preference,
                    direction,
                    target_tier,
                    statement,
                    now_iso,
                    valid_until_utc,
                    source_host,
                    now_iso,
                    now_iso,
                ),
            )
        return pref_id

    def override_recommendation(
        self,
        article_id: str,
        new_tier: str,
        *,
        reason: str = "",
        source_host: str = "local",
        dedupe_key: str | None = None,
    ) -> RecommendationResult:
        if new_tier not in VALID_TIERS:
            raise ValueError(f"invalid tier: {new_tier!r}")
        now_iso = self._now_iso()
        with self.db.connect() as conn:
            ctx = self._get_article_context(conn, article_id)
            art = ctx["article"]
            policy = self._get_active_policy(conn)

            current_rec = conn.execute(
                "SELECT * FROM recommendations WHERE article_id = ? AND is_current = 1 ORDER BY created_at_utc DESC LIMIT 1",
                (article_id,),
            ).fetchone()
            from_tier = current_rec["tier"] if current_rec else None

            conn.execute(
                "UPDATE recommendations SET is_current = 0 WHERE article_id = ? AND is_current = 1",
                (article_id,),
            )
            rec_id = f"rec-{uuid.uuid4().hex[:12]}"
            rationale = f"用户手工改档为「{new_tier}」" + (f"：{reason}" if reason else "。")
            conn.execute(
                """
                INSERT INTO recommendations (
                    id, article_id, tier, rationale, evidence_json,
                    summary_version, policy_version, is_manual_override,
                    override_reason, is_current, created_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, 1, ?)
                """,
                (
                    rec_id,
                    article_id,
                    new_tier,
                    rationale,
                    json.dumps({"override_reason": reason, "source_host": source_host}, ensure_ascii=False),
                    int(art["summary_version"] or 0),
                    int(policy["version"]),
                    reason,
                    now_iso,
                ),
            )

            # Record idempotent feedback event
            resolved_dedupe = dedupe_key or self._compute_feedback_dedupe_key(
                article_id, "tier_override", from_tier or "", new_tier, reason
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO feedback_events (
                    id, dedupe_key, article_id, event_type, from_tier, to_tier,
                    reason, topics_json, content_format, evidence_signals_json,
                    source_host, created_at_utc
                ) VALUES (?, ?, ?, 'tier_override', ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"fb-{uuid.uuid4().hex[:12]}",
                    resolved_dedupe,
                    article_id,
                    from_tier,
                    new_tier,
                    reason,
                    json.dumps(ctx["topics"], ensure_ascii=False),
                    ctx["content_format"],
                    json.dumps(ctx["signals"], ensure_ascii=False),
                    source_host,
                    now_iso,
                ),
            )

        return RecommendationResult(
            recommendation_id=rec_id,
            article_id=article_id,
            tier=new_tier,
            rationale=rationale,
            summary_version=int(art["summary_version"] or 0),
            policy_version=int(policy["version"]),
            is_manual_override=True,
        )

    def _compute_feedback_dedupe_key(
        self,
        article_id: str,
        event_type: str,
        from_tier: str,
        to_tier: str,
        reason: str,
    ) -> str:
        # Exclude from_tier so replaying the same override decision after tier already changed stays idempotent
        raw = f"{article_id}|{event_type}|{to_tier}|{reason.strip()}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]

    def record_reading_event(
        self,
        article_id: str,
        event_type: str,
        *,
        source_host: str = "macos",
    ) -> None:
        if event_type not in {"article_open", "article_revisit", "compare_include"}:
            raise ValueError(f"unsupported reading event: {event_type}")
        now_iso = self._now_iso()
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO reading_events (id, article_id, event_type, source_host, created_at_utc)
                VALUES (?, ?, ?, ?, ?)
                """,
                (f"re-{uuid.uuid4().hex[:12]}", article_id, event_type, source_host, now_iso),
            )
            # Only repeated active engagement (>=3 revisits/compares on the same article) emits a weak positive signal.
            # Single open or unread NEVER generates demotion feedback.
            active_count = conn.execute(
                """
                SELECT COUNT(*) FROM reading_events
                WHERE article_id = ? AND event_type IN ('article_revisit', 'compare_include')
                """,
                (article_id,),
            ).fetchone()[0]
            if active_count >= 3:
                ctx = self._get_article_context(conn, article_id)
                dedupe = self._compute_feedback_dedupe_key(article_id, "repeated_engagement", "", TIER_DEEP, "weak_signal")
                conn.execute(
                    """
                    INSERT OR IGNORE INTO feedback_events (
                        id, dedupe_key, article_id, event_type, from_tier, to_tier,
                        reason, topics_json, content_format, evidence_signals_json,
                        source_host, created_at_utc
                    ) VALUES (?, ?, ?, 'article_revisit', NULL, ?, '多次主动回看或加入对比', ?, ?, ?, ?, ?)
                    """,
                    (
                        f"fb-{uuid.uuid4().hex[:12]}",
                        dedupe,
                        article_id,
                        TIER_DEEP,
                        json.dumps(ctx["topics"], ensure_ascii=False),
                        ctx["content_format"],
                        json.dumps(ctx["signals"], ensure_ascii=False),
                        source_host,
                        now_iso,
                    ),
                )

    def learn_from_feedback(
        self,
        *,
        source_host: str = "local",
        max_retries: int = 3,
    ) -> PolicyUpdateResult:
        """Consumes unconsumed feedback events and publishes a new policy version using optimistic locking."""
        for attempt in range(max_retries):
            try:
                return self._learn_once(source_host=source_host)
            except sqlite3.IntegrityError:
                if attempt == max_retries - 1:
                    raise
                time.sleep(0.02 * (attempt + 1))
        raise RuntimeError("failed to acquire policy version after retries")

    def _learn_once(self, *, source_host: str) -> PolicyUpdateResult:
        now_iso = self._now_iso()
        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            active = self._get_active_policy(conn)
            cur_version = int(active["version"])
            rules_before = json.loads(active["rules_after_json"] or "{}")
            learned_rules: list[dict[str, Any]] = list(rules_before.get("learned_rules", []))

            # Only consume unconsumed AND non-retracted direct/strong feedback
            unconsumed = conn.execute(
                """
                SELECT * FROM feedback_events
                WHERE consumed_by_policy_version IS NULL
                  AND retracted_by_policy_version IS NULL
                  AND to_tier IN (?, ?, ?)
                ORDER BY created_at_utc ASC
                """,
                (TIER_DEEP, TIER_SKIM, TIER_FYI),
            ).fetchall()

            if not unconsumed:
                return PolicyUpdateResult(
                    updated=False,
                    policy_version=cur_version,
                    summary="no unconsumed feedback",
                )

            # Group evidence by (topic, content_format, evidence_signal) across distinct articles
            buckets: dict[tuple[str, str, str], list[sqlite3.Row]] = {}
            for fb in unconsumed:
                topics = json.loads(fb["topics_json"] or "[]") or ["*"]
                fmt = fb["content_format"] or ""
                signals = json.loads(fb["evidence_signals_json"] or "[]")
                # Prefer specific evidence signal or content format as pattern key
                pattern_signals = signals if signals else [""]
                for topic in topics:
                    for sig in pattern_signals:
                        if not fmt and not sig:
                            continue
                        buckets.setdefault((topic, fmt, sig), []).append(fb)

            new_or_updated_rules: list[dict[str, Any]] = []
            consumed_ids: set[str] = set()

            for (topic, fmt, sig), rows in sorted(buckets.items()):
                # Deduplicate by article_id (latest feedback per article wins)
                per_article: dict[str, sqlite3.Row] = {}
                for r in rows:
                    if r["article_id"]:
                        per_article[r["article_id"]] = r
                if len(per_article) < 2:
                    continue

                # Check directional consistency across distinct articles
                target_tiers = {r["to_tier"] for r in per_article.values()}
                if len(target_tiers) != 1:
                    # Conflicting evidence -> keep prior policy unchanged!
                    continue

                target_tier = next(iter(target_tiers))
                article_ids = sorted(per_article.keys())
                fb_ids = [r["id"] for r in per_article.values()]
                reasons = [r["reason"] for r in per_article.values() if r["reason"]]

                # Check if an identical rule already exists with same target_tier
                rule_key = f"{topic}|{fmt}|{sig}"
                existing_idx = next(
                    (i for i, rule in enumerate(learned_rules) if rule.get("rule_key") == rule_key),
                    None,
                )
                label_parts = [p for p in (topic if topic != "*" else "", fmt, self._signal_label(sig)) if p]
                description = f"基于 {len(article_ids)} 篇同类反馈，学习到「{' / '.join(label_parts)}」更倾向「{target_tier}」"
                new_rule = {
                    "rule_key": rule_key,
                    "topic": topic,
                    "content_format": fmt,
                    "evidence_signal": sig,
                    "target_tier": target_tier,
                    "evidence_article_ids": article_ids,
                    "evidence_feedback_ids": fb_ids,
                    "sample_reasons": reasons[:3],
                    "description": description,
                    "updated_at_utc": now_iso,
                }
                if existing_idx is not None:
                    if learned_rules[existing_idx].get("target_tier") == target_tier:
                        # Still mark these feedback rows consumed without creating redundant churn
                        consumed_ids.update(fb_ids)
                        continue
                    learned_rules[existing_idx] = new_rule
                else:
                    learned_rules.append(new_rule)

                new_or_updated_rules.append(new_rule)
                consumed_ids.update(fb_ids)

            if not new_or_updated_rules:
                if consumed_ids:
                    for fid in consumed_ids:
                        conn.execute(
                            "UPDATE feedback_events SET consumed_by_policy_version = ? WHERE id = ?",
                            (cur_version, fid),
                        )
                return PolicyUpdateResult(
                    updated=False,
                    policy_version=cur_version,
                    summary="evidence insufficient or conflicting; kept existing policy",
                )

            next_version = cur_version + 1
            rules_after = dict(rules_before)
            rules_after["learned_rules"] = learned_rules
            scope = {
                "topics": sorted({r["topic"] for r in new_or_updated_rules}),
                "formats": sorted({r["content_format"] for r in new_or_updated_rules if r["content_format"]}),
                "signals": sorted({r["evidence_signal"] for r in new_or_updated_rules if r["evidence_signal"]}),
            }
            summary_text = "；".join(r["description"] for r in new_or_updated_rules)

            conn.execute("UPDATE policy_versions SET is_active = 0 WHERE is_active = 1")
            conn.execute(
                """
                INSERT INTO policy_versions (
                    version, parent_version, action, summary,
                    rules_before_json, rules_after_json, scope_json,
                    evidence_feedback_ids_json, rationale, effective_at_utc,
                    source_host, is_active
                ) VALUES (?, ?, 'auto_learn', ?, ?, ?, ?, ?, ?, ?, ?, 1)
                """,
                (
                    next_version,
                    cur_version,
                    summary_text,
                    json.dumps(rules_before, ensure_ascii=False),
                    json.dumps(rules_after, ensure_ascii=False),
                    json.dumps(scope, ensure_ascii=False),
                    json.dumps(sorted(consumed_ids), ensure_ascii=False),
                    summary_text,
                    now_iso,
                    source_host,
                ),
            )
            for fid in consumed_ids:
                conn.execute(
                    "UPDATE feedback_events SET consumed_by_policy_version = ? WHERE id = ?",
                    (next_version, fid),
                )

            return PolicyUpdateResult(
                updated=True,
                policy_version=next_version,
                summary=summary_text,
                applied_rules=new_or_updated_rules,
                consumed_feedback_ids=sorted(consumed_ids),
            )

    def _signal_label(self, signal: str) -> str:
        mapping = {
            "reproducible_experiment": "可复现实验/实测证据",
            "brief_release_news": "发布快讯",
            "survey_overview": "综述/对比",
            "case_study": "工程案例/复盘",
        }
        return mapping.get(signal, signal)

    def recommend_article(
        self,
        article_id: str,
        *,
        source_host: str = "local",
        respect_manual_override: bool = True,
        trace_id: str | None = None,
    ) -> RecommendationResult:
        # Step 1: Consume any newly eligible feedback before recommending
        self.learn_from_feedback(source_host=source_host)

        now_dt = self._now_dt()
        now_iso = now_dt.isoformat()
        with self.db.connect() as conn:
            self._expire_preferences(conn, now_dt)
            ctx = self._get_article_context(conn, article_id)
            art = ctx["article"]
            policy = self._get_active_policy(conn)
            policy_ver = int(policy["version"])

            if respect_manual_override:
                existing_override = conn.execute(
                    """
                    SELECT * FROM recommendations
                    WHERE article_id = ? AND is_current = 1 AND is_manual_override = 1
                    ORDER BY created_at_utc DESC LIMIT 1
                    """,
                    (article_id,),
                ).fetchone()
                if existing_override is not None:
                    return RecommendationResult(
                        recommendation_id=existing_override["id"],
                        article_id=article_id,
                        tier=existing_override["tier"],
                        rationale=existing_override["rationale"],
                        summary_version=int(existing_override["summary_version"]),
                        policy_version=int(existing_override["policy_version"]),
                        is_manual_override=True,
                    )

            summary = (art["summary"] or "").strip()
            if not summary:
                tier = TIER_PENDING
                rationale = "该文章尚无概要，显示为「待总结」，补齐概要后再生成阅读建议。"
                evidence: dict[str, Any] = {"reason": "missing_summary"}
            else:
                tier, rationale, evidence = self._evaluate_tier(conn, ctx, policy, now_dt)

            conn.execute(
                "UPDATE recommendations SET is_current = 0 WHERE article_id = ? AND is_current = 1",
                (article_id,),
            )
            rec_id = f"rec-{uuid.uuid4().hex[:12]}"
            conn.execute(
                """
                INSERT INTO recommendations (
                    id, article_id, tier, rationale, evidence_json,
                    summary_version, policy_version, is_manual_override,
                    override_reason, is_current, created_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, '', 1, ?)
                """,
                (
                    rec_id,
                    article_id,
                    tier,
                    rationale,
                    json.dumps(evidence, ensure_ascii=False),
                    int(art["summary_version"] or 0),
                    policy_ver,
                    now_iso,
                ),
            )

        return RecommendationResult(
            recommendation_id=rec_id,
            article_id=article_id,
            tier=tier,
            rationale=rationale,
            summary_version=int(art["summary_version"] or 0),
            policy_version=policy_ver,
            is_manual_override=False,
            evidence=evidence,
        )

    def _evaluate_tier(
        self,
        conn: sqlite3.Connection,
        ctx: dict[str, Any],
        policy: sqlite3.Row,
        now_dt: dt.datetime,
    ) -> tuple[str, str, dict[str, Any]]:
        topics: list[str] = ctx["topics"]
        signals: list[str] = ctx["signals"]
        summary: str = ctx["article"]["summary"] or ""

        # 1. Explicit active preferences ALWAYS take top precedence
        active_prefs = conn.execute(
            "SELECT * FROM user_preferences WHERE status = 'active' ORDER BY created_at_utc DESC"
        ).fetchall()
        for pref in active_prefs:
            until = _parse_utc(pref["valid_until_utc"])
            if until is not None and until <= now_dt:
                continue
            p_topics = json.loads(pref["scope_topics_json"] or "[]")
            p_formats = json.loads(pref["content_formats_json"] or "[]")
            p_ev = (pref["evidence_preference"] or "").strip()

            topic_match = not p_topics or bool(set(p_topics) & set(topics))
            fmt_match = not p_formats or bool(set(p_formats) & set(topics))
            ev_match = not p_ev or (p_ev in signals or p_ev.lower() in summary.lower())
            if topic_match and fmt_match and ev_match:
                if pref["direction"] == "pin_tier" and pref["target_tier"] in VALID_TIERS:
                    chosen = pref["target_tier"]
                elif pref["direction"] == "boost":
                    chosen = TIER_DEEP
                else:
                    chosen = TIER_FYI
                rationale = f"依据你的明确偏好「{pref['statement']}」，结合概要内容建议「{chosen}」。"
                return chosen, rationale, {"source": "explicit_preference", "preference_id": pref["id"]}

        # 2. Learned policy rules (specific topic+format+signal match beats wildcard)
        rules_data = json.loads(policy["rules_after_json"] or "{}")
        learned_rules: list[dict[str, Any]] = list(rules_data.get("learned_rules", []))
        matched_rules: list[tuple[int, dict[str, Any]]] = []
        for rule in learned_rules:
            r_topic = rule.get("topic", "*")
            r_fmt = rule.get("content_format", "")
            r_sig = rule.get("evidence_signal", "")
            if r_topic != "*" and r_topic not in topics:
                continue
            if r_fmt and r_fmt not in topics:
                continue
            if r_sig and r_sig not in signals:
                continue
            specificity = (2 if r_topic != "*" else 0) + (2 if r_fmt else 0) + (2 if r_sig else 0)
            matched_rules.append((specificity, rule))

        if matched_rules:
            matched_rules.sort(key=lambda item: (-item[0], item[1].get("updated_at_utc", "")))
            best = matched_rules[0][1]
            chosen = best["target_tier"]
            rationale = (
                f"依据近期反馈学习到的标签与证据偏好（{best['description']}），"
                f"本篇命中相关特征，建议「{chosen}」。"
            )
            return chosen, rationale, {"source": "learned_policy", "rule_key": best["rule_key"], "policy_version": int(policy["version"])}

        # 3. Cold-start / default heuristic based strictly on summary content
        has_any_pref_or_learning = bool(active_prefs) or bool(learned_rules)
        prefix = "" if has_any_pref_or_learning else "当前偏好依据有限，结合概要初步判断："
        if "reproducible_experiment" in signals or "case_study" in signals:
            return (
                TIER_DEEP,
                f"{prefix}概要包含实测数据、对照实验或可复用工程案例，建议精读实验设计与细节。",
                {"source": "cold_start_content", "signals": signals},
            )
        if "survey_overview" in signals or {"教程", "观点"}.intersection(topics):
            return (
                TIER_SKIM,
                f"{prefix}概要属于综述、教程或方案对比，可快速略读核心结论与差异段落。",
                {"source": "cold_start_content", "signals": signals},
            )
        if "brief_release_news" in signals or {"工具发布", "动态"}.intersection(topics):
            return (
                TIER_FYI,
                f"{prefix}概要已覆盖发布与动态要点且缺乏实测证据，仅需了解即可。",
                {"source": "cold_start_content", "signals": signals},
            )
        return (
            TIER_SKIM,
            f"{prefix}概要提供了主题核心信息，建议先略读重点段落再决定是否深入。",
            {"source": "cold_start_content", "signals": signals},
        )

    def inspect_policy_history(self, limit: int = 10) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM policy_versions ORDER BY version DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            {
                "version": int(r["version"]),
                "parent_version": r["parent_version"],
                "action": r["action"],
                "summary": r["summary"],
                "scope": json.loads(r["scope_json"] or "{}"),
                "evidence_feedback_ids": json.loads(r["evidence_feedback_ids_json"] or "[]"),
                "rationale": r["rationale"],
                "effective_at_utc": r["effective_at_utc"],
                "source_host": r["source_host"],
                "rolled_back_from_version": r["rolled_back_from_version"],
                "is_active": bool(r["is_active"]),
            }
            for r in rows
        ]

    def rollback_policy(
        self,
        target_policy_version: int,
        *,
        source_host: str = "local",
        reason: str = "用户撤回自动策略调整",
    ) -> dict[str, Any]:
        """Reverts an automated policy adjustment and retracts its evidence feedback so it never re-triggers."""
        now_iso = self._now_iso()
        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            target = conn.execute(
                "SELECT * FROM policy_versions WHERE version = ?",
                (target_policy_version,),
            ).fetchone()
            if target is None:
                raise KeyError(f"policy version not found: {target_policy_version}")
            if target["action"] != "auto_learn":
                raise ValueError("only auto_learn policy versions can be rolled back")

            active = self._get_active_policy(conn)
            cur_version = int(active["version"])
            next_version = cur_version + 1

            # Restore rules_before_json of the rolled-back version
            restored_rules_json = target["rules_before_json"] or "{}"
            current_rules_json = active["rules_after_json"] or "{}"
            evidence_ids = json.loads(target["evidence_feedback_ids_json"] or "[]")

            conn.execute("UPDATE policy_versions SET is_active = 0 WHERE is_active = 1")
            conn.execute(
                """
                INSERT INTO policy_versions (
                    version, parent_version, action, summary,
                    rules_before_json, rules_after_json, scope_json,
                    evidence_feedback_ids_json, rationale, effective_at_utc,
                    source_host, rolled_back_from_version, is_active
                ) VALUES (?, ?, 'rollback', ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                """,
                (
                    next_version,
                    cur_version,
                    f"撤回策略版本 v{target_policy_version}：{reason}",
                    current_rules_json,
                    restored_rules_json,
                    target["scope_json"],
                    json.dumps(evidence_ids, ensure_ascii=False),
                    reason,
                    now_iso,
                    source_host,
                    target_policy_version,
                ),
            )

            # Mark all evidence feedback from the rolled-back version as retracted so it won't re-trigger
            for fid in evidence_ids:
                conn.execute(
                    """
                    UPDATE feedback_events
                    SET retracted_by_policy_version = ?
                    WHERE id = ?
                    """,
                    (next_version, fid),
                )

            return {
                "new_policy_version": next_version,
                "rolled_back_version": target_policy_version,
                "retracted_feedback_ids": evidence_ids,
            }
