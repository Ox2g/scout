---
name: scout-wechat-batch
description: 批量收录微信内置浏览器里仍然打开的公众号文章。先读取标签栏可见标题，只恢复这些标签对应的链接，逐篇查重、抓正文、写入 Scout 并汇总；不在标签栏里的地址不收录。
---

# Scout 微信批量收录

用于「把这批公众号文章全部收录」「这个窗口里的文章都要」这类批量请求。单篇收录和摘要改写仍用 scout-clip，标签维护用 scout-tags。

用户只要求列链接时，执行第 1–2 步后直接给表，不进入收录。**不在标签栏里的地址一律不收录**，即使缓存里还能找到。

## 1. 读标签栏

先截取微信文章窗口（Computer Use 的窗口截图，或 `screencapture -x -o -l <窗口ID>` 后裁顶部约 110 像素），从左到右逐个读出标签标题：

- 截断的照抄，保留末尾的省略号，例如 `基于…`、`Anth…`、`3万…`。
- 完全被关闭按钮遮住、只剩 `…` 的当前标签，用页面正文的一级标题补一行完整标题。
- 一行一个，按标签栏顺序写入 `/tmp/wechat-tabs.txt`，重复的标签重复写（例如两个 `Anth…` 就写两行）。

这些标题就是本次收录的边界，不读标签栏就不要开始收录。

## 2. 从本机恢复链接

从 Scout 源码根目录运行，Python 3.11 以上。

```bash
python3 scripts/ops/wechat_article_links.py \
  --since-minutes 60 \
  --tab-titles-file /tmp/wechat-tabs.txt \
  --format md
```

- 前提是这些文章在**微信内置浏览器**里点开过。外部浏览器（Chrome、Safari）的记录不在本流程内。
- 脚本合并浏览器缓存里近期的 `mp.weixin.qq.com/s` 访问记录与同目录 `Share Data`（明文 SQLite）里的标题、公众号名，按 `__biz + mid + idx + sn` 归并，再按标签标题做前缀过滤：只有标题能对上某个标签的文章才输出，已关闭标签的历史记录会被排除。
- 时间窗默认 30 分钟。刚准备完窗口可调小，要「今天打开的全部」用 `--since 2026-12-14T00:00:00`。多账号用 `--profile multitab_<id>` 限定，不加时扫描所有含缓存的 profile。
- 必须传 `--tab-titles-file`；不传时脚本会警告结果可能包含已关闭的标签。
- 标题为空表示 `Share Data` 未命中，不要编造标题；先打开该标签确认标题，再决定是否收录。

脚本写到 stderr 的两类提示必须转达：

- `已排除 N 篇不在标签栏的文章`：正常过滤结果，可在汇总里一句话说明。
- `标签栏中这些标题没有对应的缓存记录`：说明有标签没被恢复（可能更早打开、没重新加载，或标签栏标题被截得过短）。让用户在该标签上刷新一次再重跑，或单独提供该文章的链接；不要猜链接，也不要拿缓存里别的文章顶替。

不要在微信内置浏览器里尝试「⋮ → Copy Link」或任何点击/按键自动化：该视图不暴露无障碍树，Computer Use 的事件到不了页面。

## 3. 逐篇查重

对每个规范链接先查重，查重和保存使用同一 Python 3.11+ 环境、同一资料库配置。指定其他资料库时两个子命令前都成对传入 `--vault`、`--db`。

```bash
python3 -m core.cli --host "<HOST_NAME>" check-url "<规范链接>"
```

- `status=duplicate`：记为「已收录」，跳过抓取和摘要。
- `status=not_found`：进入下一步。
- 命令失败或结果不明：跳过该条并记录原因，继续处理其余链接。

批量时先把所有链接查完，再逐篇收录，避免中途重复抓取。

## 4. 抓取正文

```bash
curl -sS -m 30 \
  -A 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15' \
  -H 'Accept-Language: zh-CN,zh;q=0.9' \
  -H 'Referer: https://mp.weixin.qq.com/' \
  "<规范链接>" -o "/tmp/scout-wechat-<文章序号>.html"
```

- 响应里出现「环境异常」「去验证」「请在微信客户端打开」或缺少 `id="js_content"` 时，隔 2–3 秒重试一次；仍受限就按 scout-clip 记为 `pending_retry`，继续下一篇，最后统一汇报，不要伪造摘要。
- 临时 HTML 放在仓库外，收尾时删除。

## 5. 写概要并收录

按 scout-clip「新收录」第 3–4 步写有原文依据的中文概要，然后逐篇调用一次：

```bash
python3 -m core.cli --host "<HOST_NAME>" clip "<规范链接>" \
  --html-file "/tmp/scout-wechat-<文章序号>.html" \
  --summary "$SUMMARY"
```

文章标题、公众号、正文和图都取自本次抓到的 HTML，不用缓存里的标题替代正文。

## 6. 汇总

给出结果表：标题、公众号、已分配标签、阅读建议及理由、Obsidian 相对路径。另列跳过项（已收录）、失败项（受限原因、是否 `pending_retry`）和标签栏中没恢复出链接的标签。有图片下载失败时提示可用 `retry-images <article_id>` 补图。

## 边界

- 只处理 `mp.weixin.qq.com/s` 文章；视频号、小程序、朋友圈链接不在范围。
- 只收录标签栏里仍然打开的文章；缓存里已关闭标签的记录不输出、不收录。
- 微信目录只读：脚本把 `Share Data` 复制到临时目录后查询即删，不得写入微信容器，也不上传链接。
- 正文不可读时不保存截断页面，也不重打标签或改推荐策略。
