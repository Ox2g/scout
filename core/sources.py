"""Source-specific HTML extractors for WeChat Official Accounts (S05) and X Status/Articles (S06)."""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from core.extractor import ExtractedDocument, _CleanMarkdownHTMLParser
from core.writer import ImageAsset

_WECHAT_BLOCKED_MARKERS = [
    "环境异常",
    "完成验证后即可继续访问",
    "此内容因违规无法查看",
    "该内容已被发布者删除",
    "请在微信客户端打开链接",
    "访问过于频繁",
    "去验证",
]

_X_LOGIN_BLOCKED_MARKERS = [
    "log in to x",
    "sign in to x",
    "something went wrong. try reloading",
    "these posts are protected",
    "this post is unavailable",
]


def _extract_tag_text_by_id(raw_html: str, element_id: str) -> str:
    m = re.search(
        rf'id=["\']{re.escape(element_id)}["\'][^>]*>([\s\S]*?)</[a-zA-Z0-9]+>',
        raw_html,
        re.IGNORECASE,
    )
    if not m:
        return ""
    cleaned = re.sub(r"<[^>]+>", "", m.group(1))
    return " ".join(html.unescape(cleaned).split()).strip()


def extract_wechat_article(url: str, raw_html: str) -> ExtractedDocument:
    """Extracts WeChat Official Account article or flags restricted/captcha pages as blocked."""
    has_js_content = bool(re.search(r'id=["\']js_content["\']', raw_html, re.IGNORECASE))
    matched_marker = next((m for m in _WECHAT_BLOCKED_MARKERS if m in raw_html), None)

    if matched_marker and not has_js_content:
        return ExtractedDocument(
            title="微信公众号受限页面",
            source_url=url,
            body_markdown="",
            source_type="wechat",
            blocked_reason=f"wechat_access_restricted: 检测到访问受限/验证提示（{matched_marker}），请在用户浏览器正常打开后重试",
        )

    if not has_js_content:
        return ExtractedDocument(
            title="微信公众号未获取正文",
            source_url=url,
            body_markdown="",
            source_type="wechat",
            blocked_reason="wechat_missing_content: 页面缺少 #js_content 正文容器，可能需要登录或验证后重试",
        )

    parser = _CleanMarkdownHTMLParser(base_url=url, target_container_id="js_content")
    parser.feed(raw_html)
    body = parser.result_markdown()

    if len(body.strip()) < 10:
        return ExtractedDocument(
            title=_extract_tag_text_by_id(raw_html, "activity-name") or parser.resolved_title(),
            source_url=url,
            body_markdown="",
            source_type="wechat",
            blocked_reason="wechat_empty_body: 公众号正文为空，可能触发访问限制或已删除",
        )

    title = _extract_tag_text_by_id(raw_html, "activity-name") or parser.resolved_title()
    author_name = _extract_tag_text_by_id(raw_html, "js_name")
    authors = [f"[[{author_name}]]"] if author_name else []
    pub_raw = _extract_tag_text_by_id(raw_html, "publish_time")
    pub_match = re.search(r"(\d{4}-\d{2}-\d{2})", pub_raw)
    published_date = pub_match.group(1) if pub_match else parser.published_date

    return ExtractedDocument(
        title=title,
        source_url=url,
        body_markdown=body,
        authors=authors,
        published_date=published_date,
        description=parser.description,
        images=parser.images,
        source_type="wechat",
    )


_VOID_HTML_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}


class _XPrimaryStatusParser(HTMLParser):
    """Extracts only the primary X post, excluding replies and recommendations."""

    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.found_primary = False
        self._in_primary = False
        self._primary_depth = 0
        self._in_user = False
        self._user_depth = 0
        self._in_text = False
        self._text_depth = 0
        self._in_photo = False
        self._photo_depth = 0

        self.user_chunks: list[str] = []
        self.text_chunks: list[str] = []
        self.images: list[ImageAsset] = []
        self.published_date: str | None = None
        self.has_article_preview_card = False
        self.preview_article_url: str | None = None
        self._in_preview_card = False
        self._preview_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        d = {k.lower(): (v or "") for k, v in attrs}
        testid = d.get("data-testid", "")
        is_void = tag in _VOID_HTML_TAGS

        if tag == "article" and testid == "tweet":
            is_reply = d.get("data-is-reply", "").lower() == "true"
            if not self.found_primary and not is_reply:
                self.found_primary = True
                self._in_primary = True
                self._primary_depth = 1
                return
            elif self._in_primary and not is_void:
                self._primary_depth += 1
                return
            return

        if not self._in_primary:
            return

        if tag == "img" and self._in_photo:
            src = d.get("src", "").strip()
            if src and not src.startswith("data:"):
                abs_src = urljoin(self.base_url, src)
                if all(i.url != abs_src for i in self.images):
                    self.images.append(ImageAsset(url=abs_src, alt=d.get("alt", "").strip()))

        if is_void:
            return

        self._primary_depth += 1

        if testid == "User-Name":
            self._in_user = True
            self._user_depth = 1
        elif self._in_user:
            self._user_depth += 1

        if testid == "tweetText":
            self._in_text = True
            self._text_depth = 1
        elif self._in_text:
            self._text_depth += 1

        if testid == "tweetPhoto":
            self._in_photo = True
            self._photo_depth = 1
        elif self._in_photo:
            self._photo_depth += 1

        if testid in {"article-preview-card", "card.wrapper"} or "article-preview" in d.get("class", "").lower():
            self.has_article_preview_card = True
            self._in_preview_card = True
            self._preview_depth = 1
        elif self._in_preview_card:
            self._preview_depth += 1

        if tag == "a" and self._in_preview_card:
            href = d.get("href", "")
            if "/article/" in href or "/i/articles/" in href:
                self.preview_article_url = urljoin(self.base_url, href)

        if tag == "time" and not self.published_date:
            dt_attr = d.get("datetime", "")
            m = re.match(r"(\d{4}-\d{2}-\d{2})", dt_attr)
            if m:
                self.published_date = m.group(1)

    def handle_endtag(self, tag: str) -> None:
        if not self._in_primary:
            return
        if self._in_user:
            self._user_depth -= 1
            if self._user_depth <= 0:
                self._in_user = False
        if self._in_text:
            self._text_depth -= 1
            if self._text_depth <= 0:
                self._in_text = False
        if self._in_photo:
            self._photo_depth -= 1
            if self._photo_depth <= 0:
                self._in_photo = False
        if self._in_preview_card:
            self._preview_depth -= 1
            if self._preview_depth <= 0:
                self._in_preview_card = False

        self._primary_depth -= 1
        if self._primary_depth <= 0:
            self._in_primary = False

    def handle_data(self, data: str) -> None:
        if not self._in_primary:
            return
        if self._in_user:
            self.user_chunks.append(data)
        if self._in_text:
            self.text_chunks.append(data)


def _extract_x_handle(url: str, user_text: str) -> str:
    m = re.search(r"(@[A-Za-z0-9_]+)", user_text)
    if m:
        return m.group(1)
    parts = [p for p in urlsplit(url).path.split("/") if p]
    if parts and parts[0].lower() not in {"i", "home", "explore"}:
        return f"@{parts[0]}"
    return "@x_user"


def extract_x_content(url: str, raw_html: str) -> ExtractedDocument:
    """Extracts X Status or expanded X Article; rejects login walls and card-preview-only X Articles."""
    lower_html = raw_html.lower()
    if any(m in lower_html for m in _X_LOGIN_BLOCKED_MARKERS) and "tweettext" not in lower_html and "twitterarticlereadview" not in lower_html:
        return ExtractedDocument(
            title="X 页面访问受限",
            source_url=url,
            body_markdown="",
            source_type="x_status",
            blocked_reason="x_access_restricted: X 页面需要登录或当前不可访问，请在已登录浏览器中读取后重试",
        )

    # 1. Check for expanded full X Article container first
    article_match = re.search(
        r'(<div[^>]+data-testid=["\']twitterArticleReadView["\'][^>]*>[\s\S]*?</div>)(?=\s*<section|\s*</main|\s*</body>|$)',
        raw_html,
        re.IGNORECASE,
    )
    if article_match or "/article/" in url.lower() or "/i/articles/" in url.lower():
        if 'twitterArticleReadView' in raw_html or 'x-article-body' in raw_html:
            # Slice out the article block before replies/recommendations
            slice_html = raw_html
            reply_cut = re.search(r'<section[^>]+class=["\'][^"\']*(replies|comments|more-posts)[^"\']*["\']', raw_html, re.IGNORECASE)
            if reply_cut:
                slice_html = raw_html[: reply_cut.start()]
            parser = _CleanMarkdownHTMLParser(base_url=url)
            parser.feed(slice_html)
            body = parser.result_markdown()
            handle = _extract_x_handle(url, slice_html)
            title = parser.resolved_title()
            return ExtractedDocument(
                title=title,
                source_url=url,
                body_markdown=body,
                authors=[f"[[{handle}]]"],
                published_date=parser.published_date,
                description=parser.description,
                images=parser.images,
                source_type="x_article",
            )
        # URL points to an X article, but no expanded article read view was present
        return ExtractedDocument(
            title="X 长文未展开全文",
            source_url=url,
            body_markdown="",
            source_type="x_article",
            blocked_reason="x_article_preview_only: 未检测到展开的 X 长文正文容器，请在浏览器打开全文后再收录",
        )

    # 2. Primary X Status parsing
    status_parser = _XPrimaryStatusParser(base_url=url)
    status_parser.feed(raw_html)

    if status_parser.has_article_preview_card:
        hint = f"（全文链接：{status_parser.preview_article_url}）" if status_parser.preview_article_url else ""
        return ExtractedDocument(
            title="X 长文卡片预览（未取得全文）",
            source_url=url,
            body_markdown="",
            source_type="x_article",
            blocked_reason=f"x_article_preview_only: 仅获取到引导帖与卡片预览，未取得完整长文正文{hint}，请展开全文后重试",
        )

    body_text = " ".join("".join(status_parser.text_chunks).split()).strip()
    if not body_text:
        return ExtractedDocument(
            title="X 状态未取得正文",
            source_url=url,
            body_markdown="",
            source_type="x_status",
            blocked_reason="x_empty_status: 未在主帖中提取到正文，请确认页面在浏览器中已完整渲染",
        )

    handle = _extract_x_handle(url, " ".join(status_parser.user_chunks))
    # Build readable title from author handle + first sentence/clause
    first_clause = re.split(r"[。！？.!\n]", body_text, maxsplit=1)[0].strip()
    if len(first_clause) > 36:
        first_clause = first_clause[:36].rstrip()
    title = f"X状态-{handle}-{first_clause}"

    body_parts = [body_text]
    for img in status_parser.images:
        body_parts.append(f"![{img.alt}]({img.url})")
    body_markdown = "\n\n".join(body_parts)

    return ExtractedDocument(
        title=title,
        source_url=url,
        body_markdown=body_markdown,
        authors=[f"[[{handle}]]"],
        published_date=status_parser.published_date,
        description=first_clause,
        images=status_parser.images,
        source_type="x_status",
    )


def default_source_extractors():
    return {
        "wechat": extract_wechat_article,
        "x_status": extract_x_content,
        "x_article": extract_x_content,
    }
