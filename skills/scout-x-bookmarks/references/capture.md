# X 页面与 Scout 输入

在源码根目录以 `core/sources.py` 的 `extract_x_content` 为准。若浏览器导出的 HTML 已可正确解析，直接使用。否则仅转换已核实的可见内容，保留原文顺序，转义文本和属性值。不要保存整个会话、脚本、登录凭据或评论区。

## 书签指向 /status/

有些 X 页面没有旧版的 `data-testid`。定位外层主帖中与书签 ID 匹配的时间链接，已编辑帖的时间链接可能有 `/history` 后缀。核实后将真实主帖字段映射为下列结构，替换示意值。无日期时省略时间节点，无图片时省略图片区。只使用该帖实际媒体地址，保留查询参数，正文里的外链保留完整目标地址。

```html
<article data-testid="tweet" data-tweet-id="123456789">
  <div data-testid="User-Name">@example</div>
  <a href="https://x.com/example/status/123456789"><time datetime="2026-01-01"></time></a>
  <div data-testid="tweetText">示例首段。示例末段。</div>
  <div data-testid="tweetPhoto"><img src="https://example.org/image.jpg" alt="示例图"></div>
</article>
```

仅在核实可见主帖和完整内容后使用此映射。若原链接展示完整长文，取标题和全部正文块，保留原书签 URL。当前状态解析器会合并空白并把图片放在文末，告知用户排版限制。不能将只有预览的卡片改标成正文。

## 已取得独立长文链接

直接处理真实的 `/article/` 或 `/i/articles/` 地址时，须用该地址查重与保存，并将已知对应书签链接作为查重别名。保留完整的 `twitterArticleReadView` 或 `x-article-body` 正文容器、标题、段落和原图。不要凭状态 ID 拼造独立长文地址。别名只参与本次查重，不会自动保存为永久映射。

## 写入前检查

用同环境的 `core.sources.extract_x_content(url, raw_html)` 只读预检。检查 `blocked_reason`、`body_markdown`、`authors` 与 `images`，将正文按空白归一化后对照浏览器全文。若有截断、错帖、混入回复或丢图，先修正采集范围。真实登录墙或预览页保留原状，交给 Scout 判断受限原因。
