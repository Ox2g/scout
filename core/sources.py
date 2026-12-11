"""Source-specific HTML extractors for WeChat Official Accounts (S05) and X Status/Articles (S06)."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from core.extractor import ExtractedDocument, _CleanMarkdownHTMLParser
from core.frontmatter import X_HOSTS, split_http_url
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


@dataclass
class _XStatus:
    ids: set[str] = field(default_factory=set)
    user_chunks: list[str] = field(default_factory=list)
    text_chunks: list[str] = field(default_factory=list)
    images: dict[str, ImageAsset] = field(default_factory=dict)
    published_date: str | None = None
    has_article_preview_card: bool = False
    preview_article_url: str | None = None


def _x_status_id(url: str) -> str | None:
    parts = split_http_url(url)
    if parts is None or parts.hostname not in X_HOSTS:
        return None
    match = re.fullmatch(r"/(?:[A-Za-z0-9_]+|i/web)/status/([0-9]+)(?:/(?:photo|video)/[0-9]+)?/?", parts.path)
    return match.group(1) if match else None


def _resolve_http_link(base_url: str, href: str) -> str:
    if not href.strip():
        return ""
    try:
        link = urljoin(base_url, href)
    except ValueError:
        return ""
    return link if split_http_url(link) else ""


class _XPrimaryStatusParser(HTMLParser):
    """Collects identity and content from each top-level, non-reply tweet."""

    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.candidates: list[_XStatus] = []
        self._candidate: _XStatus | None = None
        self._frames: list[tuple[str, str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        d = {key: value or "" for key, value in attrs}
        testid = d.get("data-testid", "")
        href = d.get("href", "")
        is_tweet = tag == "article" and testid == "tweet"
        if not self._frames:
            if not is_tweet:
                return
            self._frames.append((tag, "", ""))
            if d.get("data-is-reply", "").lower() != "true":
                self._candidate = _XStatus()
                status_id = d.get("data-tweet-id", "")
                if re.fullmatch(r"[0-9]+", status_id):
                    self._candidate.ids.add(status_id)
            return

        candidate = self._candidate
        section = testid
        if is_tweet or testid == "quoteTweet":
            section = "excluded"
        elif testid == "article-preview-card" or "article-preview" in d.get("class", "").lower():
            section = "article-preview"
        elif testid == "card.wrapper":
            section = "link-card"
        if tag not in _VOID_HTML_TAGS:
            self._frames.append((tag, section, href))
        scopes = {frame[1] for frame in self._frames}
        if candidate is None or "excluded" in scopes:
            return
        if scopes.intersection({"article-preview", "link-card"}):
            if "article-preview" in scopes:
                candidate.has_article_preview_card = True
            link = _resolve_http_link(self.base_url, href) if tag == "a" else ""
            path = split_http_url(link)
            if path and path.hostname in X_HOSTS and (
                "/article/" in path.path or "/i/articles/" in path.path
            ):
                candidate.has_article_preview_card = True
                candidate.preview_article_url = link
            return

        if tag == "time" and "tweetText" not in scopes and "tweetPhoto" not in scopes:
            permalink = next((link for name, _, link in reversed(self._frames) if name == "a" and link), "")
            status_id = _x_status_id(_resolve_http_link(self.base_url, permalink))
            if status_id:
                candidate.ids.add(status_id)
                date = re.match(r"\d{4}-\d{2}-\d{2}", d.get("datetime", ""))
                if date:
                    candidate.published_date = date.group()
        if tag == "img" and "tweetPhoto" in scopes and d.get("src"):
            image_url = _resolve_http_link(self.base_url, d["src"].strip())
            if image_url:
                candidate.images.setdefault(image_url, ImageAsset(url=image_url, alt=d.get("alt", "").strip()))

    def handle_endtag(self, tag: str) -> None:
        for index in range(len(self._frames) - 1, -1, -1):
            if self._frames[index][0] == tag:
                del self._frames[index:]
                if not self._frames:
                    if self._candidate is not None:
                        self.candidates.append(self._candidate)
                    self._candidate = None
                break

    def handle_data(self, data: str) -> None:
        if self._candidate is None:
            return
        scopes = {frame[1] for frame in self._frames}
        if scopes.intersection({"excluded", "article-preview", "link-card"}):
            return
        if "User-Name" in scopes:
            self._candidate.user_chunks.append(data)
        if "tweetText" in scopes:
            self._candidate.text_chunks.append(data)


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
    url_parts = split_http_url(url)
    url_path = url_parts.path.lower() if url_parts else ""
    if "/article/" in url_path or "/i/articles/" in url_path:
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
    status_parser.close()
    requested_id = _x_status_id(url)
    matches = [candidate for candidate in status_parser.candidates if requested_id and requested_id in candidate.ids]
    if len(matches) != 1 or matches[0].ids != {requested_id}:
        return ExtractedDocument(
            title="X 状态未核实原帖",
            source_url=url,
            body_markdown="",
            source_type="x_status",
            blocked_reason="x_status_identity_unverified: 页面未提供唯一匹配的原帖，请在浏览器打开该状态后重试",
        )
    status = matches[0]

    if status.has_article_preview_card:
        hint = f"（全文链接：{status.preview_article_url}）" if status.preview_article_url else ""
        return ExtractedDocument(
            title="X 长文卡片预览（未取得全文）",
            source_url=url,
            body_markdown="",
            source_type="x_article",
            blocked_reason=f"x_article_preview_only: 仅获取到引导帖与卡片预览，未取得完整长文正文{hint}，请展开全文后重试",
        )

    body_text = " ".join("".join(status.text_chunks).split()).strip()
    if not body_text:
        return ExtractedDocument(
            title="X 状态未取得正文",
            source_url=url,
            body_markdown="",
            source_type="x_status",
            blocked_reason="x_empty_status: 未在主帖中提取到正文，请确认页面在浏览器中已完整渲染",
        )

    handle = _extract_x_handle(url, " ".join(status.user_chunks))
    # Build readable title from author handle + first sentence/clause
    first_clause = re.split(r"[。！？.!\n]", body_text, maxsplit=1)[0].strip()
    if len(first_clause) > 36:
        first_clause = first_clause[:36].rstrip()
    title = f"X状态-{handle}-{first_clause}"

    body_parts = [body_text]
    for img in status.images.values():
        body_parts.append(f"![{img.alt}]({img.url})")
    body_markdown = "\n\n".join(body_parts)

    return ExtractedDocument(
        title=title,
        source_url=url,
        body_markdown=body_markdown,
        authors=[f"[[{handle}]]"],
        published_date=status.published_date,
        description=first_clause,
        images=list(status.images.values()),
        source_type="x_status",
    )


def default_source_extractors():
    return {
        "wechat": extract_wechat_article,
        "x_status": extract_x_content,
        "x_article": extract_x_content,
    }
