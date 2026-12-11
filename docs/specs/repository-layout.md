# Scout 仓库结构

**状态** `current`

## 根目录

[README](../../README.md)是项目入口，[AGENTS.md](../../AGENTS.md)是协作规约入口。源码目录随首个对应任务建立。

| 路径 | 职责 | 状态 |
| --- | --- | --- |
| `docs/specs/` | 当前有效的项目规约 | 已建立 |
| `docs/features/<topic>/` | 同一主题的设计、实施清单和验收记录 | 已建立 |
| `crates/scout-core/` | 领域类型、接口和错误定义，独立于 I/O | 计划 |
| `crates/scout-pipeline/` | 文章提取、新颖性判断、实体解析和 worker 流程 | 计划 |
| `crates/scout-storage/` | PostgreSQL 仓储、任务队列和数据库集成测试 | 计划 |
| `crates/scout-llm/` | 文本模型与向量服务适配，包含测试替身 | 计划 |
| `crates/scout-web/` | Axum 路由、服务端模板和 Web 静态资源 | 计划 |
| `crates/scout-cli/` | 单二进制入口，装配 Web、worker 和运维子命令 | 计划 |
| `migrations/` | 版本化数据库迁移 | 计划 |
| `extension/` | 独立的浏览器扩展 | 后续阶段 |
| `scripts/` | 当前规模下统一存放开发脚本，首个计划入口为 `scripts/smoke.sh` | 计划 |
| `.github/workflows/` | CI 验证入口 | 计划 |

Cargo workspace、Rust 工具链、开发 Compose 和配置样例在对应任务中落到仓库根目录。crate 内的详细文件清单见 [MVP 实施清单](../features/scout-mvp/2026-05-17-work.md#file-map)。

## 文档归属与状态

- `docs/specs/` 放当前规约。面向运行系统的稳定契约归 `docs/contracts/`。以当前有效契约为验收依据，代码和测试用于核实实际行为，出现漂移时记录并校正。
- `docs/features/<topic>/design.md` 放功能设计和待确认口径，`work.md` 是该主题唯一的任务进度入口。接受设计后更新状态，完成时记录验收证据。
- 有材料时再建立 `docs/research/`、`docs/ops/`、`docs/wiki/` 或 `docs/adr/`，分别保存调研输入、运维手册、使用索引和架构决策。架构决策使用 `NNNN-<title>.md`，记录背景、决策和影响。
- 设计和实施清单在文首标明 `draft`、`planned`、`current`、`implemented`、`historical` 或 `superseded`。文档引用使用仓库相对链接，计划中的文件路径用代码格式标注。

## 版本控制边界

- 提交配置样例、迁移和构建所需的元数据。Cargo workspace 启用后提交 `Cargo.lock`，启用 SQLx 离线检查后提交 `.sqlx/` 元数据。
- `.env`、`config.toml`、真实数据、运行文件和验收临时文件留在本地。文件型运行数据用 `.runtime/`，需要隔离的本地验收用 `.runtime-test/`。
- 可重建的文档产物放在主题的 `output/` 内，由相邻源文档或脚本说明输入和生成命令。
