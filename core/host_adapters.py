"""Cross-host capability probe and unified clipping entry verification (S07)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

TARGET_HOSTS = ("codex", "workbuddy", "deepseek-harness", "antigravity")
SOURCE_KINDS = ("webpage", "wechat", "x_status", "x_article")

HOST_SPEC: dict[str, dict[str, Any]] = {
    "codex": {
        "display_name": "Codex",
        "app": "Codex.app",
        "binaries": ["codex"],
        "skill_dirs": ["~/.codex/skills/scout-clip"],
    },
    "workbuddy": {
        "display_name": "WorkBuddy",
        "app": "WorkBuddy.app",
        "binaries": ["workbuddy"],
        "skill_dirs": ["~/.workbuddy/skills/scout-clip"],
    },
    "deepseek-harness": {
        "display_name": "DeepSeek Harness",
        "app": "DeepSeek Harness.app",
        "binaries": ["deepseek-harness", "ds-harness"],
        "skill_dirs": ["~/.deepseek/skills/scout-clip"],
    },
    "antigravity": {
        "display_name": "Antigravity",
        "app": "Antigravity.app",
        "binaries": ["agy", "antigravity"],
        "skill_dirs": ["~/.gemini/config/skills/scout-clip", "~/.gemini/antigravity/skills/scout-clip"],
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


@dataclass(frozen=True)
class HostCapability:
    host: str
    app_path: str | None
    cli_path: str | None
    host_skill_path: str | None
    repo_skill_path: str | None
    skill_discovery: str = "not_verified"
    browser_access: str = "not_verified"


def probe_host_capability(host: str, repo_root: Path) -> HostCapability:
    spec = HOST_SPEC[host]
    home = Path.home()
    apps = [folder / spec["app"] for folder in (Path("/Applications"), home / "Applications")]
    app = next((str(path) for path in apps if (path / "Contents" / "Info.plist").is_file()), None)
    cli = next((path for name in spec["binaries"] if (path := shutil.which(name))), None)
    skill_candidates = [Path(path).expanduser() / "SKILL.md" for path in spec["skill_dirs"]]
    host_skill = next((str(path) for path in skill_candidates if path.is_file()), None)
    repo_skill = repo_root / "skills" / "scout-clip" / "SKILL.md"
    return HostCapability(host, app, cli, host_skill, str(repo_skill) if repo_skill.is_file() else None)


def verify_all_hosts(
    *,
    repo_root: Path,
    work_dir: Path,
) -> dict[str, Any]:
    """Runs prepared HTML through the local CLI with each host label."""
    work_dir.mkdir(parents=True, exist_ok=True)
    host_reports: list[dict[str, Any]] = []

    for idx, host in enumerate(TARGET_HOSTS, start=1):
        cap = probe_host_capability(host, repo_root)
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
                "--config",
                str(host_work / "isolated.toml"),
                "--vault",
                str(vault_dir),
                "--db",
                str(db_path),
                "--log-dir",
                str(host_work / "logs"),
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

            sources_report[src] = {
                "status": "cli_only" if cli_ok else "cli_failed",
                "cli_write_ok": cli_ok,
                "live_source": "not_verified",
                "blocked_reason": None if cli_ok else f"统一本地写入入口执行失败: {proc.stderr.strip() or proc.stdout.strip()}",
                "recovery_method": (
                    "用目标宿主的实际会话调用剪藏 skill、打开来源并核对结果。"
                    f"已采集的页面可用 `python3 -m core.cli --host {host} clip <URL> --html-file <file>` 收录。"
                    if cli_ok else "检查 Python、SQLite 与测试目录写权限后重试"
                ),
            }

        recovery_steps = []
        if not cap.app_path and not cap.cli_path:
            recovery_steps.append(f"确认 {HOST_SPEC[host]['display_name']} 的实际安装位置")
        if not cap.host_skill_path:
            recovery_steps.append(f"安装 `skills/scout-clip` 至目标宿主的 skill 搜索目录")
        recovery_steps.append("在宿主会话中确认 skill 被发现并逐项实测真实来源")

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
