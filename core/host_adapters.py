"""Cross-host capability probe and unified clipping entry verification (S07)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

TARGET_HOSTS = ("codex", "workbuddy", "deepseek-harness", "antigravity")
SOURCE_KINDS = ("webpage", "wechat", "x_status", "x_article")

HOST_SPEC: dict[str, dict[str, Any]] = {
    "codex": {
        "display_name": "Codex",
        "binaries": ["codex"],
        "skill_dirs": ["~/.codex/skills/scout-clip", ".agents/skills/scout-clip", "skills/scout-clip"],
        "browser_hint": "Playwright / browser-use / Chrome DevTools MCP",
    },
    "workbuddy": {
        "display_name": "WorkBuddy",
        "binaries": ["workbuddy"],
        "skill_dirs": ["~/.workbuddy/skills/scout-clip", "skills/scout-clip"],
        "browser_hint": "WorkBuddy 内置浏览器或导出页面 HTML 后传入 --html-file",
    },
    "deepseek-harness": {
        "display_name": "DeepSeek Harness",
        "binaries": ["deepseek-harness", "ds-harness"],
        "skill_dirs": ["~/.deepseek/skills/scout-clip", "skills/scout-clip"],
        "browser_hint": "DeepSeek Harness 浏览器工具或 --html-file 本地传入",
    },
    "antigravity": {
        "display_name": "Antigravity",
        "binaries": ["agy", "antigravity"],
        "skill_dirs": ["~/.gemini/config/skills/scout-clip", "~/.gemini/antigravity/skills/scout-clip", "skills/scout-clip"],
        "browser_hint": "Antigravity 内置 browser subagent / browser-harness",
    },
}

_SYNTHETIC_CHECK_HTML = {
    "webpage": "<article><h1>宿主统一入口验证页</h1><p>验证普通网页通过统一本地入口写入 Obsidian 与 SQLite，包含 100% 实测校验。</p></article>",
    "wechat": '<html><body><h1 id="activity-name">公众号宿主验证样本</h1><a id="js_name">测试号</a><div id="js_content"><p>用于核对统一入口对公众号 DOM 的提取与写入。</p></div></body></html>',
    "x_status": '<html><body><article data-testid="tweet" data-tweet-id="1900000000000000{idx}"><div data-testid="User-Name">@verify_bot</div><div data-testid="tweetText">用于验证 X 短帖在统一入口的保存与去重。</div></article></body></html>',
    "x_article": '<html><body><div data-testid="twitterArticleReadView"><h1>X长文宿主验证样本</h1><div data-testid="User-Name">@verify_bot</div><p>验证完整展开的 X 长文正文可通过统一入口保存。</p></div></body></html>',
}

_SYNTHETIC_CHECK_URL = {
    "webpage": "https://example.org/host-verify/{host}/webpage",
    "wechat": "https://mp.weixin.qq.com/s?__biz=MzA0&mid={mid}&idx=1&sn=verify",
    "x_status": "https://x.com/verify_bot/status/1900000000000000{idx}",
    "x_article": "https://x.com/verify_bot/article/1900000000000001{idx}",
}


@dataclass
class HostCapability:
    host: str
    installed: bool
    skill_discovered: bool
    has_browser: bool
    has_local_cli: bool
    detected_skill_path: str | None = None
    notes: list[str] = field(default_factory=list)


def probe_host_capability(host: str, repo_root: Path) -> HostCapability:
    spec = HOST_SPEC[host]
    installed = any(shutil.which(b) is not None for b in spec["binaries"])

    # Also recognize Antigravity/Codex via standard config dirs on macOS
    home = Path.home()
    if host == "antigravity" and (home / ".gemini" / "antigravity").exists():
        installed = True
    if host == "codex" and (home / ".codex").exists():
        installed = True

    detected_skill: str | None = None
    for candidate in spec["skill_dirs"]:
        p = Path(candidate).expanduser() if candidate.startswith("~") else (repo_root / candidate)
        if (p / "SKILL.md").is_file():
            detected_skill = str(p / "SKILL.md")
            break

    # Browser capability probe (honest local heuristic — does not assume browser works if host not installed)
    has_browser = False
    notes: list[str] = []
    if host == "antigravity" and installed:
        has_browser = True
        notes.append("检测到 Antigravity 环境；支持内置 browser subagent 采集动态页面")
    elif host == "codex" and installed:
        # Check if chrome-devtools or browser-use skill exists
        if (home / ".gemini" / "config" / "skills" / "browser-use").exists() or (home / ".codex" / "skills" / "browser-use").exists():
            has_browser = True
            notes.append("检测到 Codex 环境与 browser-use 能力")
        else:
            notes.append("检测到 Codex 环境，但未检测到内置浏览器扩展，动态受限页面需用 --html-file")
    else:
        if not installed:
            notes.append(f"本机未检测到 {spec['display_name']} 宿主安装；仅完成统一本地 CLI 写入入口核验")

    return HostCapability(
        host=host,
        installed=installed,
        skill_discovered=detected_skill is not None,
        has_browser=has_browser,
        has_local_cli=True,
        detected_skill_path=detected_skill,
        notes=notes,
    )


def verify_all_hosts(
    *,
    repo_root: Path,
    work_dir: Path,
    capability_override: dict[str, HostCapability] | None = None,
) -> dict[str, Any]:
    """Runs isolated unified CLI write verification for all 4 hosts and builds source matrix."""
    work_dir.mkdir(parents=True, exist_ok=True)
    host_reports: list[dict[str, Any]] = []

    for idx, host in enumerate(TARGET_HOSTS, start=1):
        cap = capability_override[host] if (capability_override and host in capability_override) else probe_host_capability(host, repo_root)
        host_work = work_dir / f"verify-{host}"
        vault_dir = host_work / "vault"
        db_path = host_work / "scout.sqlite3"
        html_dir = host_work / "html"
        html_dir.mkdir(parents=True, exist_ok=True)

        sources_report: dict[str, dict[str, Any]] = {}
        cli_write_ok = True

        for src in SOURCE_KINDS:
            html_file = html_dir / f"{src}.html"
            html_file.write_text(_SYNTHETIC_CHECK_HTML[src].format(idx=idx), encoding="utf-8")
            url = _SYNTHETIC_CHECK_URL[src].format(host=host, mid=100 + idx, idx=idx)

            # Execute actual unified CLI entry in isolated temp directory
            cmd = [
                sys.executable,
                "-m",
                "core.cli",
                "--vault",
                str(vault_dir),
                "--db",
                str(db_path),
                "--host",
                host,
                "clip",
                url,
                "--html-file",
                str(html_file),
            ]
            env = dict(os.environ)
            env["PYTHONPATH"] = str(repo_root)
            proc = subprocess.run(cmd, cwd=str(repo_root), env=env, capture_output=True, text=True)
            cli_ok = proc.returncode == 0
            if not cli_ok:
                cli_write_ok = False

            # Determine host-level source status honestly
            if not cli_ok:
                sources_report[src] = {
                    "status": "blocked",
                    "cli_write_ok": False,
                    "blocked_reason": f"统一本地写入入口执行失败: {proc.stderr.strip() or proc.stdout.strip()}",
                    "recovery_method": "检查 Python 环境、SQLite 写权限与资料库目录配置后重试",
                }
            elif src in {"wechat", "x_status", "x_article"} and (not cap.installed or not cap.has_browser):
                missing_part = "宿主未安装或未连接实时会话" if not cap.installed else "缺少浏览器页面访问能力"
                sources_report[src] = {
                    "status": "blocked",
                    "cli_write_ok": True,
                    "blocked_reason": f"{HOST_SPEC[host]['display_name']} {missing_part}，无法直接拉取受限/登录态 {src} 页面（统一本地写入入口已通过离线 HTML 验证）",
                    "recovery_method": f"在用户浏览器中打开页面并保存 HTML，通过 `python3 -m core.cli --host {host} clip <URL> --html-file <file>` 完成收录，或改用具备浏览器能力的宿主（{HOST_SPEC[host]['browser_hint']}）",
                }
            elif not cap.installed:
                sources_report[src] = {
                    "status": "blocked",
                    "cli_write_ok": True,
                    "blocked_reason": f"本机未安装 {HOST_SPEC[host]['display_name']} 宿主（统一本地 CLI 写入入口已通过验证）",
                    "recovery_method": f"安装 {HOST_SPEC[host]['display_name']} 并将 `skills/scout-clip` 链接至宿主 skill 目录后复测",
                }
            else:
                sources_report[src] = {
                    "status": "passed",
                    "cli_write_ok": True,
                    "blocked_reason": None,
                    "recovery_method": None,
                }

        recovery_steps: list[str] = []
        if not cap.installed:
            recovery_steps.append(f"安装并登录 {HOST_SPEC[host]['display_name']} 宿主环境")
        if not cap.skill_discovered:
            recovery_steps.append(
                f"将仓库 `skills/scout-clip` 软链或复制到 {HOST_SPEC[host]['skill_dirs'][0]}"
            )
        if not cap.has_browser:
            recovery_steps.append(
                f"为 {HOST_SPEC[host]['display_name']} 启用浏览器访问能力（{HOST_SPEC[host]['browser_hint']}），或使用 `--html-file` 降级路径"
            )

        host_reports.append(
            {
                "host": host,
                "display_name": HOST_SPEC[host]["display_name"],
                "capability": asdict(cap),
                "cli_write_ok": cli_write_ok,
                "sources": sources_report,
                "recovery_steps": recovery_steps,
            }
        )

    return {"hosts": host_reports}
