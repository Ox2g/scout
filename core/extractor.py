"""HTML extraction and Markdown conversion for ordinary webpages, WeChat, and X."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import urljoin

from core.writer import ImageAsset

_VOID_TAGS = frozenset("area base br col embed hr img input link meta param source track wbr".split())

_SKIP_TAGS = {"script", "style", "noscript", "nav", "footer", "aside", "svg", "iframe", "form", "button"}
_NOISE_CLASS_OR_ID_RE = re.compile(
    r"(^|[\s_-])(comments?|comment-list|reply|replies|recommend|recommended|related|sidebar|breadcrumb|share-bar|who-to-follow|discover-more|more-posts|footer|navbar|nav-bar|cookie-banner)($|[\s_-])",
    re.IGNORECASE,
)


@dataclass
class ExtractedDocument:
    title: str
    source_url: str
    body_markdown: str
    authors: list[str] = field(default_factory=list)
    published_date: str | None = None
    description: str | None = None
    images: list[ImageAsset] = field(default_factory=list)
    source_type: str = "webpage"
    blocked_reason: str | None = None


class _CleanMarkdownHTMLParser(HTMLParser):
    """Stdlib HTML-to-Markdown parser preserving headings, code, quotes, links, lists, images."""

    def __init__(self, base_url: str, *, target_container_id: str | None = None) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.target_container_id = target_container_id

        self.meta_title: str = ""
        self.h1_title: str = ""
        self.authors: list[str] = []
        self.published_date: str | None = None
        self.description: str | None = None

        self._in_title = False
        self._in_h1 = False
        self._in_target = target_container_id is None
        self._target_depth = 0
        self._article_found = False
        self._in_article = False
        self._article_depth = 0

        self._skip_depth = 0
        self._in_pre = False
        self._in_code = False
        self._code_lang = ""
        self._pre_buf: list[str] = []
        self._blockquote_depth = 0
        self._list_stack: list[str] = []
        self._link_stack: list[tuple[str, list[str]]] = []

        self._all_chunks: list[str] = []
        self._in_main = False
        self._main_chunks: list[str] = []
        self._article_chunks: list[str] = []
        self.images: list[ImageAsset] = []
        self._seen_img_urls: set[str] = set()

    def _active_chunks(self) -> list[str]:
        if self._in_article:
            return self._article_chunks
        if self._in_main:
            return self._main_chunks
        return self._all_chunks

    def _emit(self, text: str) -> None:
        if self._skip_depth > 0 or not self._in_target:
            return
        if self._link_stack:
            self._link_stack[-1][1].append(text)
            return
        self._active_chunks().append(text)

    def _is_noise_element(self, tag: str, attrs_dict: dict[str, str]) -> bool:
        if tag in {"html", "body"}:
            return False
        # arXiv wraps the entire page, including main, in flex-wrap-footer.
        cls = " ".join(c for c in attrs_dict.get("class", "").split() if c != "flex-wrap-footer")
        el_id = attrs_dict.get("id", "")
        role = attrs_dict.get("role", "").lower()
        if {"news-group", "news-group-section", "uni-article-newsletter"} & set(cls.split()):
            return True
        if role in {"navigation", "complementary", "contentinfo"}:
            return True
        if cls and _NOISE_CLASS_OR_ID_RE.search(cls):
            return True
        if el_id and _NOISE_CLASS_OR_ID_RE.search(el_id):
            return True
        return False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        attrs_dict = {k.lower(): (v or "") for k, v in attrs}
        paired = tag not in _VOID_TAGS
        if self._skip_depth:
            self._skip_depth += int(paired)
            return
        if tag in _SKIP_TAGS or self._is_noise_element(tag, attrs_dict):
            self._skip_depth = int(paired)
            return

        if tag == "meta":
            name = (attrs_dict.get("name") or attrs_dict.get("property") or "").lower()
            content = attrs_dict.get("content", "").strip()
            if content:
                if name in {"og:title", "twitter:title"} and not self.meta_title:
                    self.meta_title = content
                elif name in {"author", "article:author"}:
                    if content not in self.authors:
                        self.authors.append(content)
                elif name in {"description", "og:description", "twitter:description"} and not self.description:
                    self.description = content
                elif name in {"article:published_time", "pubdate", "publishdate", "date"} and not self.published_date:
                    m = re.match(r"(\d{4}-\d{2}-\d{2})", content)
                    if m:
                        self.published_date = m.group(1)
            return

        if tag == "title":
            self._in_title = True
            return

        if self.target_container_id and paired:
            if not self._in_target and attrs_dict.get("id") == self.target_container_id:
                self._in_target = True
                self._target_depth = 1
                return
            if self._in_target:
                self._target_depth += 1

        if tag == "main" and not self.target_container_id:
            self._in_main = True
        if tag == "article" and not self.target_container_id and "card" not in attrs_dict.get("class", "").split():
            self._article_found = True
            self._in_article = True
            self._article_depth = 1
            return
        elif self._in_article and paired:
            self._article_depth += 1

        if not self._in_target:
            return

        if tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            level = int(tag[1])
            if tag == "h1":
                self._in_h1 = True
            self._emit(f"\n\n{'#' * level} ")
        elif tag == "p":
            prefix = "> " * self._blockquote_depth if self._blockquote_depth else ""
            self._emit(f"\n\n{prefix}")
        elif tag == "br":
            self._emit("\n")
        elif tag == "blockquote":
            self._blockquote_depth += 1
            self._emit("\n\n> ")
        elif tag == "pre":
            self._in_pre = True
            self._code_lang = ""
            self._pre_buf = []
        elif tag == "code":
            if self._in_pre:
                cls = attrs_dict.get("class", "")
                m = re.search(r"language-([a-zA-Z0-9_+-]+)", cls)
                if m:
                    self._code_lang = m.group(1)
            else:
                self._in_code = True
                self._emit("`")
        elif tag in {"ul", "ol"}:
            self._list_stack.append(tag)
            self._emit("\n")
        elif tag == "li":
            indent = "  " * max(0, len(self._list_stack) - 1)
            bullet = "1. " if (self._list_stack and self._list_stack[-1] == "ol") else "- "
            self._emit(f"\n{indent}{bullet}")
        elif tag == "a":
            href = attrs_dict.get("href", "").strip()
            abs_href = urljoin(self.base_url, href) if href and not href.startswith("#") else href
            self._link_stack.append((abs_href, []))
        elif tag in {"strong", "b"}:
            self._emit("**")
        elif tag in {"em", "i"}:
            self._emit("*")
        elif tag == "img":
            raw_src = (
                attrs_dict.get("data-src")
                or attrs_dict.get("data-original")
                or attrs_dict.get("src")
                or ""
            ).strip()
            if raw_src and not raw_src.startswith("data:"):
                abs_src = urljoin(self.base_url, raw_src)
                alt = attrs_dict.get("alt", "").strip()
                self._emit(f"\n\n![{alt}]({abs_src})\n\n")
                if abs_src not in self._seen_img_urls:
                    self._seen_img_urls.add(abs_src)
                    self.images.append(ImageAsset(url=abs_src, alt=alt))

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        # HTMLParser also synthesizes end tags for XHTML-style <img/> etc.
        if tag in _VOID_TAGS:
            return
        if self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if tag == "title":
            self._in_title = False
            return

        if self.target_container_id and self._in_target:
            self._target_depth -= 1
            if self._target_depth <= 0:
                self._in_target = False
                return

        if tag == "main":
            self._in_main = False
        if self._in_article:
            self._article_depth -= 1
            if tag == "article" or self._article_depth <= 0:
                self._in_article = False

        if not self._in_target:
            return

        if tag == "h1":
            self._in_h1 = False
            self._emit("\n")
        elif tag in {"h2", "h3", "h4", "h5", "h6"}:
            self._emit("\n")
        elif tag == "blockquote":
            self._blockquote_depth = max(0, self._blockquote_depth - 1)
            self._emit("\n")
        elif tag == "pre":
            code_text = "".join(self._pre_buf).strip("\n")
            lang = self._code_lang
            self._in_pre = False
            self._code_lang = ""
            self._pre_buf = []
            self._emit(f"\n\n```{lang}\n{code_text}\n```\n\n")
        elif tag == "code":
            if not self._in_pre and self._in_code:
                self._in_code = False
                self._emit("`")
        elif tag in {"ul", "ol"}:
            if self._list_stack:
                self._list_stack.pop()
            self._emit("\n")
        elif tag == "a":
            if self._link_stack:
                href, text_parts = self._link_stack.pop()
                label = " ".join("".join(text_parts).split()).strip()
                if href and label:
                    self._emit(f"[{label}]({href})")
                elif label:
                    self._emit(label)
        elif tag in {"strong", "b"}:
            self._emit("**")
        elif tag in {"em", "i"}:
            self._emit("*")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            if not self.meta_title:
                self.meta_title += data
            return
        if self._skip_depth > 0 or not self._in_target:
            return
        if self._in_pre:
            self._pre_buf.append(data)
            return
        if self._in_h1:
            self.h1_title += data
        cleaned = re.sub(r"[ \t\r\n]+", " ", data)
        if cleaned.strip():
            self._emit(cleaned)
        elif cleaned == " " and self._link_stack:
            self._emit(" ")

    def result_markdown(self) -> str:
        raw = "".join(self._article_chunks or self._main_chunks or self._all_chunks)
        lines = [line.rstrip() for line in raw.splitlines()]
        collapsed = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
        return collapsed

    def resolved_title(self) -> str:
        if self.h1_title.strip():
            return " ".join(self.h1_title.split())
        if self.meta_title.strip():
            title = " ".join(self.meta_title.split())
            for sep in (" | ", " - ", " — "):
                if sep in title:
                    title = title.split(sep, 1)[0].strip()
                    break
            return title
        return "Untitled Article"


def extract_ordinary_webpage(url: str, raw_html: str) -> ExtractedDocument:
    parser = _CleanMarkdownHTMLParser(base_url=url)
    parser.feed(raw_html)
    body = parser.result_markdown()
    # Headings and menu links alone cannot substantiate a supplied summary.
    prose = re.sub(r"^#{1,6}[ \t]+.*$", "", body, flags=re.MULTILINE)
    prose = re.sub(r"!?\[[^\]\n]*\]\([^\n)]*\)", "", prose)
    readable = any(char.isalnum() for char in prose)
    blocked_reason = None if readable else "empty_or_navigation_only"
    if (url.startswith("https://deepmind.google/research/publications/")
            and "## Authors" in body and "## Venue" in body
            and not any(c.isalnum() for c in body.partition("## Abstract")[2].partition("## Authors")[0])):
        blocked_reason = "publication_missing_abstract"
    title = parser.resolved_title()
    authors = [f"[[{a}]]" if not a.startswith("[[") else a for a in parser.authors]
    return ExtractedDocument(
        title=title,
        source_url=url,
        body_markdown=body,
        authors=authors,
        published_date=parser.published_date,
        description=parser.description,
        images=[asset for asset in parser.images if f"]({asset.url})" in body],
        source_type="webpage",
        blocked_reason=blocked_reason,
    )


def generate_grounded_chinese_summary(
    title: str,
    body_markdown: str,
    *,
    description: str | None = None,
    max_sentences: int = 3,
) -> str:
    """Builds a concise grounded summary directly from extracted body sentences (fallback when Agent doesn't supply one)."""
    # Strip fenced code blocks and image embeds to extract factual prose sentences
    prose = re.sub(r"```[\s\S]*?```", "", body_markdown)
    prose = re.sub(r"!\[\[[^\]]+\]\]", "", prose)
    prose = re.sub(r"!\[[^\]]*\]\([^)]+\)", "", prose)
    prose = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", prose)
    prose = re.sub(r"^#{1,6}\s+.*$", "", prose, flags=re.MULTILINE)
    prose = re.sub(r"^>\s*", "", prose, flags=re.MULTILINE)
    prose = re.sub(r"^[-*]\s+", "", prose, flags=re.MULTILINE)

    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", prose) if len(p.strip()) >= 12]
    sentences: list[str] = []
    for para in paragraphs:
        if re.fullmatch(r"@[a-zA-Z0-9_]+", para):
            continue
        parts = re.split(r"(?<=[。！？!?])\s*|(?<=\.)\s+", para)
        for part in parts:
            s = " ".join(part.split()).strip()
            if len(s) >= 10:
                sentences.append(s)

    if not sentences:
        short = next((line.strip() for line in prose.splitlines()
                      if line.strip() and not line.strip().startswith("@")), "")
        if short:
            return f"**原文摘录**\n\n{short}"
        if description:
            return html.unescape(description).strip()
        return f"文章《{title}》正文较短，建议直接查看原文。"

    # Prefer sentences containing numbers, evidence, or core claims while preserving order
    evidence_re = re.compile(r"(\d+%|实验|对照|评测|实测|基准|结论|发现|案例|清单|发布|上线|benchmark|result)", re.IGNORECASE)
    selected: list[str] = []
    # Always include the opening substantive sentence
    selected.append(sentences[0])
    for s in sentences[1:]:
        if len(selected) >= max_sentences:
            break
        if evidence_re.search(s) and s not in selected:
            selected.append(s)
    for s in sentences[1:]:
        if len(selected) >= max_sentences:
            break
        if s not in selected:
            selected.append(s)

    excerpts = selected[:max_sentences]
    if not excerpts:
        return ""
    summary = f"**原文摘录**\n\n{excerpts[0]}"
    if len(excerpts) > 1:
        summary += "\n\n" + "\n".join(f"- {sentence}" for sentence in excerpts[1:])
    return summary
