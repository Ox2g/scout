# Scout 脚本清单

**状态** `current` · 2026-12-16

本清单记录 `scripts/` 下全部受管脚本的职责与用法；实际执行入口以脚本本身为准。

| 路径 | 职责 | 测试覆盖 |
| --- | --- | --- |
| [verify_hosts.py](ops/verify_hosts.py) | 检测宿主安装路径，按四个宿主标签各跑一次离线收录。实际 skill 加载、浏览器访问和真实来源需另行现场验证 | [宿主测试](../tests/test_s07_host_adapters.py) |
| [wechat_article_links.py](ops/wechat_article_links.py) | 只读微信文章请求键、页面头和分享记录。必须提供可见标题。`--format report` 分列标签候选和去重清单，`json` 仅返回唯一匹配项，`md` 用于预览。参见[批量技能](../skills/scout-wechat-batch/SKILL.md) | [提取测试](../tests/test_wechat_article_links.py) |
| [official_research.py](ops/official_research.py) | 从根目录运行 `python3 -m scripts.ops.official_research`，只读查询官网目录和本机索引。可重复指定 `--source`，用 `--output` 写入私有临时目录的新 JSON 队列。重新运行可重建，队列不入库。参见[补录技能](../skills/scout-official-research/SKILL.md) | [查缺与续跑测试](../tests/test_official_research.py) |
| [setup_acceptance_env.py](ops/setup_acceptance_env.py) | 生成合成 Obsidian 和 SQLite，或复用同路径下带有效标记的样本 | [验收脚本测试](../tests/test_acceptance_setup.py) |
| [build_macos_app.sh](ops/build_macos_app.sh) | 编译并装配含系统图标的 `Scout.app`，输出应用包路径 | [验收脚本测试](../tests/test_acceptance_setup.py) |
| [launch_acceptance_app.sh](ops/launch_acceptance_app.sh) | 创建或复用隔离样本、构建并启动 `Scout.app` | [验收脚本测试](../tests/test_acceptance_setup.py) |

## 构建与启动 macOS 客户端

在仓库根目录运行以下命令。应用包默认位于 `client/macos/.build/Scout.app`，可通过 `SCOUT_SWIFT_BUILD_DIR` 指定构建目录。

```bash
APP="$(bash scripts/ops/build_macos_app.sh)"
"$APP/Contents/MacOS/ScoutApp" --repo "$PWD"
```

扫描需要 Python 3.11 或更新版本。可以通过 `SCOUT_PYTHON` 指定解释器的绝对路径。验收启动器会自动选择可用版本，重新扫描沿用同一解释器及样本的配置和日志。

```bash
bash scripts/ops/launch_acceptance_app.sh
```

默认启动在 `.runtime-test/acceptance.*` 下创建新的合成资料库。将已有带标记的样本路径作为唯一参数可以恢复上次验收的状态。显式运行 `python3.11 scripts/ops/setup_acceptance_env.py --target-dir <目录> --reset` 前先关闭相应验收窗口。重建会将旧样本整个移动到报告中的 `previous_fixture` 路径。包含文件但缺少有效标记的目标目录会被拒绝。默认样本和重建备份均放在 Git 忽略的运行时目录中。
