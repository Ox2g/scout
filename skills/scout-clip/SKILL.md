---
name: scout-clip
description: 收录普通网页、微信公众号文章、X 状态与 X 长文到本机 Obsidian 资料库与 SQLite 索引，生成中文概要、主题标签与三档阅读建议。
---

# Scout Clip Skill

当用户发送文章链接、公众号链接或 X 帖子/长文链接要求收录，或希望根据阅读反馈调整推荐时，使用本 skill。

## 执行步骤

1. **获取页面内容**：
   - 普通网页：可直接由 `python3 -m core.cli clip <url>` 抓取，或由当前宿主的网页/浏览器能力抓取后通过 `--html-file` 传入。
   - 微信公众号 / X 状态 / X 长文：优先使用当前宿主可用的浏览器访问能力读取用户可见页面 DOM，保存临时 HTML 并传入 `--html-file`。若宿主缺少浏览器访问能力，明确告知用户缺失能力并提供替代方案（例如由用户在浏览器保存页面 HTML 或切换到具备浏览器能力的宿主）。
2. **生成有原文依据的中文概要**：
   - 基于实际正文总结文章谈什么、主要结论、关键数字/实验证据、适用条件与值得细读的部分，区分作者观点与已给证据。
   - 若遇到登录页、验证码页、访问受限页或仅有 X 卡片预览，严禁伪造摘要或保存截断页面；由 CLI 记录 `pending_retry` 并向用户说明重试原因。
3. **调用统一本地入口保存、打标与推荐**：
   ```bash
   python3 -m core.cli --vault "<VAULT_ROOT>" --db "<DB_PATH>" --host "<HOST_NAME>" clip "<URL>" \
     --html-file "<CAPTURED_HTML>" \
     --summary "<中文概要>"
   ```
4. **回复用户**：
   - 展示：文章标题、中文概要、阅读建议（「精读」/「略读」/「仅需了解」）及具体理由、已分配标签、Obsidian 相对路径与打开链接。
   - 若存在图片下载失败，单独列出缺失图片并提示可用 `retry-images <article_id>` 补图。
   - 重复提交同一链接时直接返回原记录，不重复写文件。

## 支持的宿主标识 (`--host`)

- `codex`
- `workbuddy`
- `deepseek-harness`
- `antigravity`
