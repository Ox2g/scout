# 官方研究补录

状态：R1–R5 implemented，用户已确认验收。

| ID | 依赖 | 验收与验证 |
| --- | --- | --- |
| R1 | 无 | 从 OpenAI 双入口、Anthropic 总表与七分类、Google DeepMind 与 Gemini、DeepSeek 研究和动态枚举公开链接。离线样例验证翻页、异常与重复，在线只读对照数量 |
| R2 | R1 | 按 Scout URL 查缺，保留多来源，失败显式报告。隔离库验证写入、重跑跳过和断点续跑 |
| R3 | R2 | Agent 通过 scout-clip 逐篇阅读、总结和写入。验证技能入口、交接说明与 Python 回归，不写真实库 |
| R4 | R1、R2 | 在 anthropic 组读取 [Claude 站点地图](https://claude.dev/sitemap.xml)，只加入博客文章。离线验证过滤、去重与失败隔离 |
| R5 | R4 | 更新技能说明，隔离库在线验证示例文章与站点地图覆盖，运行 Python 回归 |

## 2026-12-18 验证

- 用户确认 R4–R5 后，已合并至本地 master，项目技能与 WorkBuddy 安装副本已同步，WorkBuddy ZIP 已通过完整性检查。

- R4 通过。隔离空库在线查缺，Anthropic 九个入口无错误，去重后 264 个网址。博客 24 篇与站点地图逐条一致，含 [Rethinking Claude Code best practices](https://claude.dev/blog/rethinking-claude-code-best-practices/)。数量随官网更新变化。
- R5 通过。Homebrew Python 3.12 运行 `python3.12 -B -m unittest discover -s tests -t .` 全部 143 项通过，含官网专项 15 项。用户目录下的 Python 3.12 在主分支与本分支均有 SQLite 打开标签回滚备份失败的问题。未写个人库或更新已安装副本。

## 2026-12-16 验证

- 验收复测包含 WorkBuddy 包内脚本入口，Python 3.12 全量 131 项通过，含专项 13 项。已安装的技能和脚本与维护源一致，从主目录运行包内脚本在隔离空库查到 DeepSeek 47 条。

- R1 通过。[官网索引脚本](../../../scripts/ops/official_research.py)以独立空库跑完 15 项，errors 为空。Anthropic 239，OpenAI 349，DeepMind 745，Gemini 421，DeepSeek 47。DeepMind 与 Gemini 重合 41，合计 1,760 个唯一网址。数量随官网更新变化，含论文、模型卡与动态。
- R2 通过。[专项测试](../../../tests/test_official_research.py)使用合成 HTML、临时 Vault、SQLite 和日志目录，验证生成队列、CLI 保存、再次查缺跳过，以及本地文件缺失后的恢复。
- R3 已验证[技能入口](../../../skills/scout-official-research/SKILL.md)与依赖，Python 3.12 运行 `python3.12 -B -m unittest discover -s tests -t .` 共 130 项通过，含专项 12 项。现有 OCR 测试需要沙箱外系统 Vision。未执行个人库收录、新宿主会话加载和全量正文验证。交接时按[安装说明](../../ops/agent-skills.md)或直接读取技能维护源。
