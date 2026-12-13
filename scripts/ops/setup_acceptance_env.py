#!/usr/bin/env python3
"""Builds a clean, isolated synthetic Obsidian vault + SQLite DB for Scout MVP user acceptance."""

from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import json
import os
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.clipper import ScoutClipper
from core.db import ScoutDatabase
from core.logging_utils import ScoutLogger
from core.recommender import RecommendationService
from core.scanner import ClippingScanner
from core.tags_sync import TagSyncService
from tests.fixtures.synthetic_vault import TINY_PNG_BYTES, create_legacy_compatibility_vault

FIXTURE_MARKER = ".scout-acceptance.json"
FIXTURE_FORMAT = "scout-acceptance-v1"

TODAY_BLOG_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <title>长程 Agent 任务交接的对照实验与清单</title>
  <meta name="author" content="陈研">
  <meta property="article:published_time" content="2026-12-11">
</head>
<body>
  <article>
    <h1>长程 Agent 任务交接的对照实验与清单</h1>
    <p>团队在 96 个多步骤任务上做了三组对照实验：引入结构化状态清单与可复现验证命令后，任务一次通过率从 54% 提升到 87%。</p>
    <h2>核心验证清单</h2>
    <blockquote>每次交接必须附带基线提交号、隔离工作区路径与实际测试命令输出。</blockquote>
    <pre><code class="language-bash">python3 -m unittest discover -s tests -v</code></pre>
    <img src="https://cdn.example.org/handoff-experiment.svg" alt="对照实验结果图">
    <p>更多方法参考 <a href="https://example.org/harness-checklist">工程交接指南</a>。</p>
  </article>
</body>
</html>
"""

HANDOFF_SUMMARY = """引入交接清单和验证命令后，任务一次通过率从 **54% 升至 87%**。

### 实验怎么做
- 团队针对 **96 个多步骤任务**做了三组对照实验。
- 每次交接留下基线提交号、工作区路径和测试输出，方便接手者复查。

![一次通过率提高了 33 个百分点](https://cdn.example.org/handoff-experiment.svg)

**适用范围** 这组数据只覆盖参与实验的任务。复用前可细读原文的验证清单。"""

HANDOFF_CHART = """<svg xmlns="http://www.w3.org/2000/svg" width="640" height="176" viewBox="0 0 640 176">
  <rect width="640" height="176" rx="16" fill="#f0f4f8"/>
  <rect x="132" y="38" width="248.4" height="32" rx="6" fill="#91a5bc"/>
  <rect x="132" y="106" width="400.2" height="32" rx="6" fill="#147d73"/>
  <g fill="#182f43" font-size="26" font-family="sans-serif">
    <text x="28" y="64">引入前</text><text x="398" y="64">54%</text>
    <text x="28" y="132">引入后</text><text x="550" y="132">87%</text>
  </g>
</svg>"""

TODAY_WECHAT_HTML = """<!DOCTYPE html>
<html>
<body>
  <h1 id="activity-name">公众号综述：五种 Agent 长期记忆更新方案对比</h1>
  <a id="js_name">架构观察</a>
  <em id="publish_time">2026-12-11</em>
  <div id="js_content">
    <p>这篇综述对比了向量检索、摘要树、规则表、情景记忆与混合索引五种记忆更新方案。</p>
    <p><img data-src="https://mmbiz.qpic.cn/memory-overview.png" alt="记忆方案对比图"></p>
    <p>最后两节重点比较了混合索引与摘要树在冲突更新时的维护成本，适合按需略读。</p>
  </div>
</body>
</html>
"""

TODAY_X_STATUS_HTML = """<!DOCTYPE html>
<html>
<body>
  <article data-testid="tweet">
    <div data-testid="User-Name"><span>@cli_release_bot</span></div>
    <div data-testid="tweetText">Agent CLI v4.2 今日正式发布，支持新的输出格式选项，尚未提供性能基准评测。</div>
    <a href="/cli_release_bot/status/1900000000000009001"><time datetime="2026-12-11T06:00:00Z">Dec 11</time></a>
  </article>
</body>
</html>
"""

TODAY_X_ARTICLE_HTML = """<!DOCTYPE html>
<html>
<body>
  <div data-testid="twitterArticleReadView">
    <h1>跨宿主共享推荐策略的本地 SQLite 设计实战</h1>
    <div data-testid="User-Name"><span>@scout_architect</span></div>
    <p>本文给出可复现实验与并发压测案例，展示如何在 Codex、Antigravity 与桌面端之间通过 WAL 模式和版本号共享推荐策略。</p>
    <h2>乐观锁与幂等去重</h2>
    <p>每条用户改档反馈使用稳定 dedupe_key，重放与并发不会重复触发策略变更。</p>
    <img src="https://pbs.twimg.com/media/sqlite_wal_design.png" alt="SQLite 共享架构">
  </div>
</body>
</html>
"""


def build_acceptance_environment(target_dir: Path, *, reset: bool = False) -> dict[str, object]:
    target_dir = target_dir.expanduser()
    if target_dir.is_symlink():
        raise ValueError(f"refusing a symbolic link as the acceptance directory: {target_dir}")
    target_dir = target_dir.resolve()
    target_dir.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(target_dir.parent, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        return _prepare_fixture(target_dir, reset=reset)
    finally:
        os.close(fd)


def _prepare_fixture(target: Path, *, reset: bool) -> dict[str, object]:
    if target.exists() and not target.is_dir():
        raise ValueError(f"acceptance target is not a directory: {target}")
    owned = target.is_dir() and any(target.iterdir())
    if owned:
        marker_path = target / FIXTURE_MARKER
        if not marker_path.is_file() or marker_path.is_symlink():
            raise ValueError(f"refusing to write into an unmarked acceptance directory: {target}")
        marker = json.loads(marker_path.read_text(encoding="utf-8"))
        if marker.get("format") != FIXTURE_FORMAT or marker.get("root") != str(target):
            raise ValueError(f"fixture marker does not match the acceptance directory: {target}")
        if not reset:
            vault = target / "vault"
            database = target / "scout.sqlite3"
            clippings = vault / "Clippings"
            if not clippings.is_dir() or not database.is_file():
                raise ValueError(f"acceptance fixture is incomplete: {target}")
            paths = (vault, database, clippings, target / "isolated.toml", target / "logs", target / "logs/app")
            if any(path.is_symlink() for path in paths):
                raise ValueError(f"acceptance fixture paths must stay inside its directory: {target}")
            return {**marker["result"], "reused": True}

    backup = None
    with tempfile.TemporaryDirectory(prefix=".scout-acceptance-stage-", dir=target.parent) as temp:
        staged = Path(temp) / "fixture"
        summary = _seed_fixture(staged)
        (staged / "isolated.toml").write_text("[scout]\nclippings_subdir = 'Clippings'\n", encoding="utf-8")
        result = {
            **summary,
            "target_dir": str(target),
            "vault_root": str(target / "vault"),
            "db_path": str(target / "scout.sqlite3"),
            "log_dir": str(target / "logs/app"),
            "reused": False,
        }
        (staged / FIXTURE_MARKER).write_text(
            json.dumps({"format": FIXTURE_FORMAT, "root": str(target), "result": result}, ensure_ascii=False),
            encoding="utf-8",
        )
        if owned:
            backup = Path(tempfile.mkdtemp(prefix=f".{target.name}-backup-", dir=target.parent)) / "fixture"
            target.rename(backup)
        try:
            staged.rename(target)
        except OSError:
            if backup is not None and not target.exists():
                backup.rename(target)
            raise
    if backup is not None:
        result["previous_fixture"] = str(backup)
    return result


def _seed_fixture(target_dir: Path) -> dict[str, object]:
    vault_dir = target_dir / "vault"
    db_path = target_dir / "scout.sqlite3"
    log_dir = target_dir / "logs" / "app"
    vault_dir.mkdir(parents=True, exist_ok=True)

    logger = ScoutLogger(log_dir=log_dir)
    db = ScoutDatabase(db_path)
    db.migrate()

    # 1. Seed legacy compatibility fixtures (older dates: 2026-12-09 / 2026-12-10 + missing frontmatter)
    create_legacy_compatibility_vault(vault_dir)
    tag_svc = TagSyncService(db)
    scanner = ClippingScanner(db=db, vault_root=vault_dir, logger=logger, tag_sync_hook=tag_svc.sync_from_frontmatter)
    scan_report = scanner.scan()

    rec_svc = RecommendationService(db, logger=logger)
    with db.connect() as conn:
        legacy_ids = [r["id"] for r in conn.execute("SELECT id FROM articles").fetchall()]
    for aid in legacy_ids:
        rec_svc.recommend_article(aid, source_host="antigravity")

    # 2. Clip today's synthetic articles across webpage, WeChat, X status, and X article
    today_str = dt.date.today().isoformat()
    sample_pages = {
        "https://blog.example.org/agent-handoff-experiment": TODAY_BLOG_HTML,
        "https://mp.weixin.qq.com/s?__biz=MzA0&mid=2650000099&idx=1&sn=accept01": TODAY_WECHAT_HTML,
        "https://x.com/cli_release_bot/status/1900000000000009001": TODAY_X_STATUS_HTML,
        "https://x.com/scout_architect/article/1900000000000009002": TODAY_X_ARTICLE_HTML,
    }
    clipper = ScoutClipper(
        db=db,
        vault_root=vault_dir,
        html_fetcher=lambda url: sample_pages[url],
        image_fetcher=lambda url: (HANDOFF_CHART.encode(), "svg") if url.endswith(".svg") else (TINY_PNG_BYTES, "png"),
        logger=logger,
        recommender=rec_svc,
    )
    clipped_today = []
    for url in sample_pages:
        res = clipper.clip_url(
            url, created_date=today_str, source_host="antigravity",
            provided_summary=HANDOFF_SUMMARY if sample_pages[url] == TODAY_BLOG_HTML else None,
        )
        clipped_today.append({"article_id": res.article_id, "title": res.title, "tier": res.recommendation_tier})

    # 3. Record one blocked WeChat sample as pending_retry so "待补资料" view is testable
    clipper.writer.record_pending_retry(
        "https://mp.weixin.qq.com/s?__biz=MzA0&mid=2650000100&idx=1&sn=blocked01",
        "wechat_access_restricted: 检测到验证提示，请在浏览器打开后重试",
        title="待重试样本：访问受限的公众号文章",
        source_type="wechat",
    )

    return {
        "today_date": today_str,
        "legacy_indexed": scan_report.indexed_count,
        "today_clipped": clipped_today,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Create isolated synthetic acceptance environment for Scout MVP")
    parser.add_argument(
        "--target-dir",
        default=str(REPO_ROOT / ".runtime-test" / "acceptance"),
        help="Target isolated directory (default: .runtime-test/acceptance)",
    )
    parser.add_argument("--reset", action="store_true", help="Back up a marked fixture and replace it with fresh synthetic data")
    args = parser.parse_args()

    try:
        result = build_acceptance_environment(Path(args.target_dir), reset=args.reset)
    except (ValueError, OSError) as exc:
        parser.exit(1, f"Scout acceptance setup failed: {exc}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
