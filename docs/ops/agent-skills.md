# Skill 安装与使用

**状态** `current` · 2026-12-16

## 准备

[`scout-official-research`](../../skills/scout-official-research/SKILL.md) 通过[官网索引脚本](../../scripts/ops/official_research.py)查缺，再调用 scout-clip 补录。需要 Python 3.11+、curl 和对应版本的 Scout 源码。示例「用 scout-official-research 补录 Anthropic 和 OpenAI 缺失的文章」。只检查时明确说「只查缺」。

[`scout-x-bookmarks`](../../skills/scout-x-bookmarks/SKILL.md) 读取 X「历史 → 书签」，可以只列链接、只查缺或补录。补录需要同时准备 `scout-clip`、已登录的浏览器和能将正文 HTML 交给本地 CLI 的宿主。不能调用另一技能时，直接读取 [scout-clip 维护源](../../skills/scout-clip/SKILL.md)。

`scout-clip` 收录链接、写入中文概要与标签，并给出阅读建议。 `scout-tags` 用于新增、合并和维护标签，也能预览历史重分类的影响。`scout-wechat-batch` 把微信内置浏览器里已经点开的一批公众号文章恢复成链接清单，逐篇查重、抓正文并收录。[`scout-wechat-starred-urls`](../../skills/scout-wechat-starred-urls/SKILL.md) 调用[本机 Swift 脚本](../../skills/scout-wechat-starred-urls/scripts/scout-starred.swift)，通过 Vision OCR 自动识别首篇，从 Mac 剪贴板取得完整链接后在文章内取消星标，按指定篇数循环。此技能无需配置 Scout 资料库。

先在 Scout 的「资料库 → 配置 Vault…」选择 Obsidian 的 `Clippings`。安装命令在 Scout 源码根目录运行，Agent 会话也打开同一目录。系统需要 Python 3.11 或更新版本；运行 `python3 -m core.cli --help` 可以检查本地入口。

## Codex、Antigravity 和 DeepSeek Harness

这三个 Agent 都支持在当前项目的 `.agents/skills` 中查找技能。运行一次以下命令即可为该项目准备六份技能。已有同名目录会直接复用。

```bash
mkdir -p .agents/skills
for skill in scout-clip scout-tags scout-wechat-batch scout-wechat-starred-urls scout-x-bookmarks scout-official-research; do
  destination=".agents/skills/$skill"
  if [ ! -e "$destination" ] && [ ! -L "$destination" ]; then
    cp -R "skills/$skill" "$destination"
  fi
  test -f "$destination/SKILL.md" && printf '%s\n' "$destination/SKILL.md"
done
```

- **Codex**：在 Scout 项目开新对话，输入 `$` 搜索技能，或直接点名 `$scout-clip`。 [Codex 技能文档](https://developers.openai.com/codex/skills)
- **Antigravity**：在 Scout 本机项目开新会话，在输入框搜索 `/scout-clip`。个人级技能目录为 `~/.gemini/config/skills`。 [Antigravity 技能文档](https://antigravity.google/docs/skills/)
- **DeepSeek Harness**：选择 Scout 为本地工作区，重新打开会话，在技能列表中找 `scout-clip`、`scout-tags`、`scout-wechat-batch`、`scout-wechat-starred-urls`、`scout-x-bookmarks` 和 `scout-official-research`。它也支持项目级 `.dsh/skills`。 [DeepSeek Harness 技能目录](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/subsystems/skills.md#local-discovery-priority)

## 已有安装的更新

上述安装命令会跳过已有目录。更新前比较 `skills/` 下的维护源和实际安装副本，保留本机定制，再同步新版并重开会话。WorkBuddy 需要重新打包导入。用一篇带图文章核对[图文概要](../specs/clippings.md#图文概要)，检查结论、依据和图注。再次提交该链接，确认 Agent 先执行 `check-url`，命中后只回复「已收录」，跳过网页抓取和摘要生成。

## WorkBuddy

先把技能打成独立 ZIP。

```bash
mkdir -p runtime/skill-packages
ditto -c -k --keepParent skills/scout-clip runtime/skill-packages/scout-clip.zip
ditto -c -k --keepParent skills/scout-tags runtime/skill-packages/scout-tags.zip
ditto -c -k --keepParent skills/scout-wechat-batch runtime/skill-packages/scout-wechat-batch.zip
ditto -c -k --keepParent skills/scout-wechat-starred-urls runtime/skill-packages/scout-wechat-starred-urls.zip
ditto -c -k --keepParent skills/scout-x-bookmarks runtime/skill-packages/scout-x-bookmarks.zip
stage="$(mktemp -d)/scout-official-research"
mkdir -p "$stage/scripts"
cp skills/scout-official-research/SKILL.md "$stage/"
cp scripts/ops/official_research.py "$stage/scripts/"
ditto -c -k --norsrc --keepParent "$stage" runtime/skill-packages/scout-official-research.zip
unzip -t runtime/skill-packages/scout-official-research.zip
```

在 WorkBuddy 打开「专家·技能·连接器 → 添加技能 → 上传技能」，逐个上传 ZIP。随后新建本地任务，把工作目录选为 Scout 源码根目录，并在对话中选择对应技能。 [WorkBuddy 本地技能说明](https://intl.cloud.tencent.com/zh/document/product/1316/84504)

## 试用与验证

安装后在新会话中先确认能看到六个技能名，再用下面的方式发出任务。应在模型的处理记录里看到相应技能被加载。

- X 书签「用 scout-x-bookmarks 检查我的 X 书签前 5 条，只列缺失项。」确认能读取对应账号的主帖后，可用「用 scout-x-bookmarks 把我的 X 书签全部查重并补录到 Scout。」再次运行应跳过已收录项。

- 收录文章「用 scout-clip 收录这个链接：<文章链接>。给我中文概要、标签、阅读建议及保存路径。」
- 维护标签「用 scout-tags 给历史文章预览‘AI 智能体’标签的补标范围，列出受影响的文章。」
- 批量收录「用 scout-wechat-batch 把我在微信里刚打开的这批公众号文章全部收录。」
- 星标导链接「用 scout-wechat-starred-urls 导出微信星标列表前 2 篇文章的 URL 并取消这两篇的星标。」

微信或 X 的收录还依赖目标 Agent 能读取实际正文。技能已加载、浏览器可读取正文、保存到 Scout 资料库，应分别核对。

## 无 LLM 运行微信星标脚本

在 Mac 的 iPhone 镜像中打开微信星标列表。按[技能说明](../../skills/scout-wechat-starred-urls/SKILL.md)检查窗口尺寸、权限和通用剪贴板。从项目根目录直接执行以下命令会实际取消最多两篇星标。把 2 替换为本批篇数。

```sh
swift skills/scout-wechat-starred-urls/scripts/scout-starred.swift --count 2
```

脚本输出到标准输出。仅验证而不操作微信时，运行 `python3.12 -B -m unittest tests.test_starred_skill`，使用合成图片和模拟界面。
