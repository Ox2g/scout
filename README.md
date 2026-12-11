# Scout

Scout 帮你先看概要，再决定哪些文章值得细读。把公众号、X 状态或长文、普通网页的链接发给 Agent，由收录 skill 保存到 Obsidian，生成中文概要并打标签。macOS 客户端从本机资料库读取文章，支持筛选、预览和多篇概要对比。

当前处于需求与设计阶段。计划用 SQLite 维护文章链接、资料库相对路径与标签，允许通过 Agent 对话和 Markdown 属性增加分类。

| 文档 | 用途 |
| --- | --- |
| [首版需求](docs/features/scout-mvp/design.md) | 从发送链接到决定是否细读的流程 |
| [剪藏格式](docs/specs/clippings.md) | Obsidian 属性、图片目录和历史文章兼容 |
| [标签设计](docs/features/scout-mvp/tags.md) | 预设分类、手工标签导入与历史重分类 |
| [实施清单](docs/features/scout-mvp/work.md) | 依赖、验收条件和任务进度 |
| [仓库结构规约](docs/specs/repository-layout.md) | 目录职责、文档层级和本地文件管理 |
| [项目协作规约](AGENTS.md) | 项目边界、开发约定和交付要求 |
