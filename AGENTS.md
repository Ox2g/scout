# Scout 项目规约

## 项目边界

- Scout 帮助个人汇总和初筛日常阅读。Agent 接受文章链接，通过 skill 收录、总结和维护分类。macOS 桌面应用读取本机 Obsidian 资料库与 SQLite 索引。
- 按[首版需求](docs/features/scout-mvp/design.md)和[实施清单](docs/features/scout-mvp/work.md)推进。以[剪藏格式](docs/specs/clippings.md)约束文件读写，以[仓库结构规约](docs/specs/repository-layout.md)确定目录归属。

## 开发与验证

- 共用本地写入逻辑维护文章、图片、标签与索引。新增 Markdown 手工标签自动导入 SQLite。验证并发收录、重复扫描和中断恢复。
- 使用临时 SQLite 和隔离的 Obsidian 测试资料库。真实文章、图片、数据库和浏览器会话数据留在本机。客户端改动在 macOS 实际运行验收。
- 文档和工程配置调整验证相对链接、状态和目标文件。各 Agent 的能力按宿主逐项核验。

## Scout worktree

- 主工作区保持在 `master`。开发前用 `git worktree list --porcelain` 和 `git status --short --branch` 核对主仓库与已有 checkout，复用本任务的隔离工作区。
- 基于 `master` 创建隔离工作树，遵守宿主路径和项目钩子。交接记录绝对路径、分支和基线，明确实现与测试的工作目录。
- 在任务 worktree 中验证并启动隔离验收。用户确认后回主工作区集成到 `master`，核实任务提交已保留，并检查未提交文件、被忽略的本机资料和任务进程。安全清理本任务的工作区时，按创建方式解除宿主绑定或从主工作区移除手工工作树，再复查 Git 登记和分支。

## ai-stack 管理

- 共享规约、项目 hooks 和日志 skill 由 ai-stack 安装器维护。更新时从 ai-stack 仓库对本仓库分别运行 `./install <Scout 路径>` 与 `./install --claude <Scout 路径>`。Scout 专用规约写在受管区块之外。
- 项目 hooks 的入口分别是 `.codex/hooks.json` 和 `.claude/settings.json`。安装或更新后启动对应工具的新会话，按宿主提示审查配置。

<!-- ai-stack:begin codex-policy -->
## 工程协作

- 范围内由 AI 主导推进，遵循 TDD 和 Tidy First。代码先观察测试按预期失败，再实现，通过后才重构并复验。结构与语义分开提交，结构先行。只提交验证过的任务改动，不自动推送。
- 功能、修复和实验使用隔离 worktree，主工作区用于检查、规约、设计和集成。核对基线与冲突，遵守宿主和项目钩子的路径限制。按项目要求在工作树内验收，通过后按授权回主工作区核对目标分支、集成并安全清理。
- 用补丁修改文件。文档和配置检查格式、链接、路径及生效范围，代码保留可复现测试。报告验证结果和提交号。

## 日志体系

- 修改 API、CLI、worker 或长运行服务的日志时按 `$ai-stack-logging` 和项目日志契约执行，契约默认放在 `docs/contracts/logging-contract.md`。纯静态前端无需文件日志。
- TraceLog 与模块透传 `traceId`，记录开始和终态、`durationMs` 及稳定的 `errorCode`。凭据和敏感信息禁止入日志。
- 系统时间用带时区的 UTC ISO 8601。结构化文件日志按自然日轮转，默认使用 UTC，保留 7 天。启动时及每日最多一次清理已识别的过期日志。分区时区例外须配置并写入契约，不改变业务时间。测试覆盖传播、轮转、保留、脱敏和写入失败。

## 项目文档规约

- 按职责使用 `contracts/`、`specs/`、`features/`、`research/`、`workflow/`、`ops/`、`wiki/` 或具体领域目录，避免泛化目录。设计、契约和流程标明状态，每个领域只维护一个权威来源，调研与速查引用它。
- 可重建产物放在主题下的 `output/`，默认忽略，注明来源与重建方式，检查跟踪状态。引用优先用稳定路径和符号。

## 项目脚本规约

- 按职责使用 `scripts/ops/` 和 `scripts/workflow/`，小项目可共用 `scripts/`。按动作命名，在清单登记职责与入口，实际配置为准。
- Shell 默认 `set -euo pipefail`，校验输入、提示用法、失败非零退出。不硬编码机器路径、凭据或生产数据。副作用需可预演、幂等或有明确提示，备份、重置和删除先校验范围。
- 可断言逻辑用隔离测试，避免依赖生产服务和用户数据。生成脚本注明输入、输出、重建命令和忽略策略。
<!-- ai-stack:end codex-policy -->
