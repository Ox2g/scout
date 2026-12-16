# Scout 仓库结构

**状态** `current`

## 根目录

[README](../../README.md)是项目入口，[AGENTS.md](../../AGENTS.md)是协作规约入口。源码目录随首个对应任务建立。

| 路径 | 职责 | 状态 |
| --- | --- | --- |
| `docs/specs/` | 当前有效的项目规约 | 已建立 |
| `docs/features/<topic>/` | 同一主题的设计、实施清单和验收记录 | 已建立 |
| `skills/scout-clip/` | 面向各 Agent 的链接收录、概要、打标与个性化推荐流程 | 计划 |
| `skills/scout-tags/` | 对话建类、规则迭代、历史重分类与结果核对 | 计划 |
| `skills/scout-wechat-batch/` | 按标签栏可见标题批量恢复微信内置浏览器里的公众号文章，逐篇查重、抓正文并收录 | 已建立 |
| [`skills/scout-x-bookmarks/`](../../skills/scout-x-bookmarks/SKILL.md) | 从 X 历史页读取书签主帖，按原链接查重并调用 scout-clip 补录 | 已建立 |
| [`skills/scout-official-research/`](../../skills/scout-official-research/SKILL.md) | 官方研究目录查缺与批量补录 | 已建立 |
| `core/` | 本地共享逻辑，包括剪藏读写、索引、标签同步、反馈与策略版本管理，以及供 skill 调用的入口 | 计划 |
| `core/migrations/` | SQLite 结构与版本迁移 | 计划 |
| `client/macos/` | macOS 桌面应用，负责展示推荐、收集反馈、筛选、预览和概要对比 | 计划 |
| `tests/fixtures/` | 跨模块复用的脱敏文章和图片样本 | 计划 |
| `runtime/` | 本机 SQLite 索引和运行文件，Git 忽略 | 运行时创建 |

产品 skill 的维护源放在 `skills/`。ai-stack 安装的工程辅助 skill 由安装器单独维护。本机 Obsidian 资料库在仓库外，应用按配置定位。见[首版需求](../features/scout-mvp/design.md)与[剪藏格式](clippings.md)。

## 文档归属与状态

- `docs/specs/` 放当前规约。面向运行系统的稳定契约归 `docs/contracts/`。以当前有效契约为验收依据，代码和测试用于核实实际行为，出现漂移时记录并校正。
- `docs/features/<topic>/design.md` 放功能设计和待确认口径，`work.md` 是该主题唯一的任务进度入口。接受设计后更新状态，完成时记录验收证据。
- 有材料时再建立 `docs/research/`、`docs/ops/`、`docs/wiki/` 或 `docs/adr/`，分别保存调研输入、运维手册、使用索引和架构决策。架构决策使用 `NNNN-<title>.md`，记录背景、决策和影响。
- 设计和实施清单在文首标明 `draft`、`planned`、`current`、`implemented`、`historical` 或 `superseded`。文档引用使用仓库相对链接，计划中的文件路径用代码格式标注。

## 版本控制边界

- 提交配置样例、数据迁移和构建所需的元数据。本机配置及浏览器凭据留在本地。
- 正式索引使用仓库根目录的 `runtime/scout.sqlite3`。验收用 `.runtime-test/` 或独立临时目录，隔离数据库与测试资料库。
- 可重建的文档产物放在主题的 `output/` 内，由相邻源文档或脚本说明输入和生成命令。
