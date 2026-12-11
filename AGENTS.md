# Scout 项目规约

## 项目边界

- Scout 面向单用户、自托管的中英文阅读场景。首期范围和验收以 [MVP 设计稿](docs/features/scout-mvp/design.md)及其确认记录为准。设计稿处于评审阶段，按 [MVP 实施清单](docs/features/scout-mvp/work.md)跟踪实施进度。
- [仓库结构规约](docs/specs/repository-layout.md)统一定义源码、文档、脚本和本地运行文件的归属。后续开发沿用 Rust workspace 和 Axum 服务端渲染架构。

## 开发与验证

- HTTP 层负责请求、响应和页面组合。文章处理与判重逻辑放在 `scout-pipeline`，数据库与队列放在 `scout-storage`，模型服务适配放在 `scout-llm`。
- 业务代码实现后使用 Cargo 验证。涉及 SQL 迁移或队列的改动使用隔离的带 pgvector 的测试 PostgreSQL。测试数据与真实阅读数据分开管理。
- 文档和工程配置调整验证相对链接、状态和目标文件。服务可运行后，在交付中记录对应命令和实际验证结果。
