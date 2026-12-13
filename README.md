# Scout

把公众号、X 状态或长文、普通网页的链接发给 Agent，Scout 会将文章保存到 Obsidian，生成中文概要并打标签。Agent 根据你的关注方向建议精读、略读或仅需了解，说明理由，并从反馈中自主调整推荐策略。macOS 客户端支持筛选、预览和多篇概要对比。

首版已进入本机验收。SQLite 维护文章链接、资料库相对路径、标签和推荐策略。四个目标 Agent 的真实会话及浏览器采集仍待联调。

在 macOS 菜单栏选择「资料库 → 配置 Vault…」，填入或选中 Obsidian 的 `Clippings` 文件夹，再点击「保存并扫描」。Scout 会记住所选目录，重启后自动打开。要从终端启动带应用图标的 Scout，按[脚本清单](scripts/README.md#构建与启动-macos-客户端)构建并启动 `Scout.app`。

「保存并扫描」和「重新扫描」会给有正文的历史文章补写缺失的标签和概要到 Obsidian，并在 Scout 补齐阅读建议。已有手工标签、概要和改档会保留。抓取失败的链接可在「待重试」中查看原因，恢复访问后重新交给 Agent 收录。

在文章列表勾选标题左侧的方框，选中至少两篇后点右上角「对比已选」。在对比页可以继续勾选或取消勾选。窗口较窄时横向滚动查看其他文章，长概要可在卡片内上下滚动。点「查看详情」打开对应正文，按 Esc 退出对比会保留勾选，点「清空已选」会取消全部勾选。对比使用已保存的概要。

在 macOS 上运行 `bash scripts/ops/launch_acceptance_app.sh` 可用合成资料库打开客户端。解释器和验收目录的用法见[脚本清单](scripts/README.md)。

| 文档 | 用途 |
| --- | --- |
| [首版需求](docs/features/scout-mvp/design.md) | 从发送链接到决定是否细读的流程 |
| [阅读建议与策略学习](docs/features/scout-mvp/recommendations.md) | 三档建议、个性化理由、反馈和策略调整 |
| [剪藏格式](docs/specs/clippings.md) | Obsidian 属性、图片目录和历史文章兼容 |
| [标签设计](docs/features/scout-mvp/tags.md) | 预设分类、手工标签导入与历史重分类 |
| [实施清单](docs/features/scout-mvp/work.md) | 依赖、验收条件和任务进度 |
| [仓库结构规约](docs/specs/repository-layout.md) | 目录职责、文档层级和本地文件管理 |
| [项目协作规约](AGENTS.md) | 项目边界、开发约定和交付要求 |
| [Agent Skill 安装与使用](docs/ops/agent-skills.md) | 四个 Agent 的安装步骤、触发方式和使用示例 |
