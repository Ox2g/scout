"""SQLite database management, migrations, and seed vocabulary for Scout."""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from core.logging_utils import utc_now_iso

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"


def _migration_statements(script: str) -> Iterator[str]:
    """Split on SQLite statement boundaries, including triggers and quoted semicolons."""
    start = 0
    for end, char in enumerate(script, start=1):
        if char == ";" and sqlite3.complete_statement(script[start:end]):
            yield script[start:end]
            start = end
    if script[start:].strip():
        yield script[start:]


SEED_TOPIC_TAGS: list[dict[str, object]] = [
    {
        "id": "tag-topic-ai-agent",
        "name": "AI 智能体",
        "definition": "智能体的执行过程、工具编排和任务交接",
        "aliases": ["Agent", "Harness Engineering", "AI Agent"],
        "examples": ["长期运行 Agent 的交接清单与工具编排设计"],
    },
    {
        "id": "tag-topic-model-reasoning",
        "name": "模型与推理",
        "definition": "模型能力、推理方法、能力评测",
        "aliases": ["LLM", "推理模型"],
        "examples": ["新推理模型的基准测试与能力边界分析"],
    },
    {
        "id": "tag-topic-context-memory",
        "name": "上下文与记忆",
        "definition": "上下文管理、长期记忆、信息压缩",
        "aliases": ["Context Engineering", "Agent Memory"],
        "examples": ["长上下文检索失败的对照实验与记忆更新策略"],
    },
    {
        "id": "tag-topic-knowledge-eng",
        "name": "知识工程",
        "definition": "知识检索、图谱、本体与领域建模",
        "aliases": ["RAG", "Ontology", "知识图谱"],
        "examples": ["面向业务领域的本体建模与混合检索实践"],
    },
    {
        "id": "tag-topic-software-eng",
        "name": "软件工程",
        "definition": "编程实践、规格、测试与交付",
        "aliases": ["TDD", "Spec", "CI"],
        "examples": ["规格驱动开发与测试驱动交付的工程实践"],
    },
    {
        "id": "tag-topic-data-eng",
        "name": "数据工程",
        "definition": "数据采集、存储、清洗与质量",
        "aliases": ["ETL", "数据管道"],
        "examples": ["端到端数据管道的质量校验与增量同步"],
    },
    {
        "id": "tag-topic-product-org",
        "name": "产品与组织",
        "definition": "产品设计、用户研究、团队工作方法",
        "aliases": ["产品迭代", "团队协作"],
        "examples": ["产品验证节奏与跨职能团队协作实践"],
    },
    {
        "id": "tag-topic-pkm",
        "name": "个人知识管理",
        "definition": "个人阅读、笔记、整理和知识复用",
        "aliases": ["Obsidian", "个人 Wiki"],
        "examples": ["使用 Obsidian 构建个人剪藏与知识索引工作流"],
    },
]

READING_HINT_TAGS: list[str] = ["动态", "观点", "教程", "案例", "研究", "工具发布"]


class ScoutDatabase:
    """Manages SQLite connections, WAL locking, migrations, and initial seeds."""

    def __init__(self, db_path: Path | str, busy_timeout_ms: int = 5000) -> None:
        self.db_path = Path(db_path)
        self.busy_timeout_ms = busy_timeout_ms

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=self.busy_timeout_ms / 1000.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            self._enable_wal(conn)
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _enable_wal(self, conn: sqlite3.Connection) -> None:
        # The first transition from a new DB to WAL can return SQLITE_BUSY
        # immediately even with a busy timeout on the connection.
        deadline = time.monotonic() + self.busy_timeout_ms / 1000
        while True:
            try:
                conn.execute("PRAGMA journal_mode = WAL").fetchone()
                return
            except sqlite3.OperationalError as exc:
                error = getattr(exc, "sqlite_errorcode", 0) & 0xff
                remaining = deadline - time.monotonic()
                if error not in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED} or remaining <= 0:
                    raise
                time.sleep(min(0.02, remaining))

    def migrate(self) -> None:
        migration_files = sorted(MIGRATIONS_DIR.glob("*.sql"))
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version TEXT PRIMARY KEY,
                    applied_at_utc TEXT NOT NULL
                )
                """
            )
            applied = {
                row["version"]
                for row in conn.execute("SELECT version FROM schema_migrations").fetchall()
            }
            executing_script = False

            def authorize(action: int, *_args: str | None) -> int:
                # The transaction boundary belongs to the migrator.
                if executing_script and action in {sqlite3.SQLITE_TRANSACTION, sqlite3.SQLITE_SAVEPOINT}:
                    return sqlite3.SQLITE_DENY
                return sqlite3.SQLITE_OK

            conn.set_authorizer(authorize)
            for sql_file in migration_files:
                version = sql_file.stem
                if version in applied:
                    continue
                sql_text = sql_file.read_text(encoding="utf-8")
                executing_script = True
                try:
                    for statement in _migration_statements(sql_text):
                        conn.execute(statement)
                finally:
                    executing_script = False
                conn.execute(
                    "INSERT INTO schema_migrations (version, applied_at_utc) VALUES (?, ?)",
                    (version, now),
                )
            self._seed_defaults(conn, now)

    def _seed_defaults(self, conn: sqlite3.Connection, now: str) -> None:
        # Seed taxonomy version 1
        conn.execute(
            """
            INSERT OR IGNORE INTO taxonomy_versions (version, action, summary, diff_json, affected_articles_json, created_at_utc)
            VALUES (1, 'seed', 'Initial Scout MVP seed vocabulary', '{}', '[]', ?)
            """,
            (now,),
        )

        # Seed system tag 'clippings'
        conn.execute(
            """
            INSERT OR IGNORE INTO tags (id, name, kind, definition, aliases_json, examples_json, status, taxonomy_version, created_at_utc, updated_at_utc)
            VALUES ('tag-system-clippings', 'clippings', 'system', 'Obsidian clipping marker', '[]', '[]', 'active', 1, ?, ?)
            """,
            (now, now),
        )

        # Seed topic tags
        for topic in SEED_TOPIC_TAGS:
            conn.execute(
                """
                INSERT OR IGNORE INTO tags (id, name, kind, definition, aliases_json, examples_json, status, taxonomy_version, created_at_utc, updated_at_utc)
                VALUES (?, ?, 'topic', ?, ?, ?, 'active', 1, ?, ?)
                """,
                (
                    topic["id"],
                    topic["name"],
                    topic["definition"],
                    json.dumps(topic["aliases"], ensure_ascii=False),
                    json.dumps(topic["examples"], ensure_ascii=False),
                    now,
                    now,
                ),
            )

        # Retain the stable IDs used by earlier databases and their article links.
        for name in READING_HINT_TAGS:
            tag_id = f"tag-format-{uuid.uuid5(uuid.NAMESPACE_DNS, name).hex[:12]}"
            conn.execute(
                """
                INSERT OR IGNORE INTO tags (id, name, kind, definition, aliases_json, examples_json, status, taxonomy_version, created_at_utc, updated_at_utc)
                VALUES (?, ?, 'topic', '', '[]', '[]', 'active', 1, ?, ?)
                """,
                (tag_id, name, now, now),
            )

        # Seed initial recommendation policy version 1
        existing_policy = conn.execute("SELECT COUNT(*) FROM policy_versions").fetchone()[0]
        if existing_policy == 0:
            initial_rules = {
                "learned_rules": [],
                "defaults": {
                    "evidence_boost_keywords": ["实验", "对照", "评测", "实测", "可复现", "基准", "案例", "反例", "benchmark", "ablation"],
                    "brief_news_keywords": ["发布", "上线", "快讯", "宣布", "预告", "release"],
                },
            }
            conn.execute(
                """
                INSERT INTO policy_versions (
                    version, parent_version, action, summary,
                    rules_before_json, rules_after_json, scope_json,
                    evidence_feedback_ids_json, rationale, effective_at_utc,
                    source_host, is_active
                ) VALUES (1, NULL, 'initial', 'Initial default recommendation policy', '{}', ?, '{}', '[]', 'Default cold-start policy', ?, 'system', 1)
                """,
                (json.dumps(initial_rules, ensure_ascii=False), now),
            )
