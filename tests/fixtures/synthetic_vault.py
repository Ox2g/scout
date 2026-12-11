"""Reusable desensitized synthetic Obsidian vault & HTML fixtures for Scout MVP."""

from __future__ import annotations

import base64
from pathlib import Path

# Valid 1x1 teal PNG bytes for synthetic local image assets (never private data)
TINY_PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


def create_legacy_compatibility_vault(vault_root: Path) -> dict[str, Path]:
    """Constructs all 5 legacy compatibility sample types from docs/specs/clippings.md."""
    clippings = vault_root / "Clippings"
    clippings.mkdir(parents=True, exist_ok=True)
    paths: dict[str, Path] = {}

    # 1. Standard 7-field WeChat clipping with empty published/description + full-path image embeds
    stem1 = "Agent 长期记忆对照实验笔记"
    res1 = clippings / "_resources" / stem1
    res1.mkdir(parents=True, exist_ok=True)
    (res1 / "0123456789abcdef0123456789abcdef_MD5.png").write_bytes(TINY_PNG_BYTES)
    p1 = clippings / f"{stem1}.md"
    p1.write_text(
        "---\n"
        f'title: "{stem1}"\n'
        'source: "https://mp.weixin.qq.com/s?__biz=MzA0MDAwMDAwMA==&mid=2650000001&idx=1&sn=abc123"\n'
        "author:\n"
        '  - "[[实验观察员]]"\n'
        "published:\n"
        "created: 2026-12-09\n"
        "description:\n"
        "tags:\n"
        "  - clippings\n"
        "  - 上下文与记忆\n"
        "memo: 保留原始手工备注\n"
        "custom_extra: keep-me\n"
        "summary: |-\n"
        "  作者设计了三组对照实验，验证长上下文检索失败时的召回下降规律。\n"
        "  文中附完整评测脚本和实验数据，适合关注 Agent 长期记忆的读者精读。\n"
        "---\n\n"
        "# 实验背景\n\n"
        "长上下文并不等于可靠的长期记忆。\n\n"
        f"![[Clippings/_resources/{stem1}/0123456789abcdef0123456789abcdef_MD5.png]]\n",
        encoding="utf-8",
    )
    paths["standard_full_embed"] = p1

    # 2. Short-filename-only image embeds + unquoted YAML scalars
    stem2 = "短文件名嵌入样本"
    res2 = clippings / "_resources" / stem2
    res2.mkdir(parents=True, exist_ok=True)
    (res2 / "abcdef0123456789abcdef0123456789_MD5.png").write_bytes(TINY_PNG_BYTES)
    p2 = clippings / f"{stem2}.md"
    p2.write_text(
        "---\n"
        "title: 短文件名嵌入样本\n"
        "source: https://example.org/blog/short-embed?utm_source=rss\n"
        "author:\n"
        "published: 2026-12-08\n"
        "created: 2026-12-10\n"
        "description: 演示短文件名嵌入与无引号标量\n"
        "tags:\n"
        "  - clippings\n"
        "  - #软件工程\n"
        "---\n\n"
        "正文中的 #话题 不应被导入为标签。\n\n"
        "![[abcdef0123456789abcdef0123456789_MD5.png]]\n",
        encoding="utf-8",
    )
    paths["short_filename_embed"] = p2

    # 3. X status clipping with remote Markdown image references
    stem3 = "X状态-工具新版本快讯"
    p3 = clippings / f"{stem3}.md"
    p3.write_text(
        "---\n"
        f'title: "{stem3}"\n'
        'source: "https://x.com/devtools_demo/status/1900000000000000001"\n'
        "author:\n"
        '  - "[[@devtools_demo]]"\n'
        "published: 2026-12-10\n"
        "created: 2026-12-10\n"
        'description: "CLI v2.4 发布公告"\n'
        "tags:\n"
        "  - clippings\n"
        "  - AI 智能体\n"
        "  - 工具发布\n"
        "summary: |-\n"
        "  该短帖宣布 CLI v2.4 上线，支持新的并行命令参数，但未给出性能评测数据。\n"
        "---\n\n"
        "CLI v2.4 今日上线。\n\n"
        "![preview](https://pbs.twimg.com/media/synthetic_demo_image.jpg)\n",
        encoding="utf-8",
    )
    paths["remote_image_x_status"] = p3

    # 4. Legacy note completely missing YAML frontmatter
    stem4 = "缺少属性的存量笔记"
    p4 = clippings / f"{stem4}.md"
    p4.write_text(
        "# 未整理的历史摘录\n\n"
        "这是一篇没有 YAML frontmatter 的旧笔记，应当只读可预览并标记为待补资料。\n",
        encoding="utf-8",
    )
    paths["missing_frontmatter"] = p4

    return paths
