"""Round-trip-safe Obsidian YAML frontmatter parser, serializer, and URL/image helpers."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import SplitResult, parse_qsl, urlencode, urlsplit, urlunsplit

TRACKING_QUERY_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "fbclid",
    "gclid",
}
X_HOSTS = {"x.com", "www.x.com", "mobile.x.com", "twitter.com", "www.twitter.com", "mobile.twitter.com"}
X_SHARE_PARAMS = {"s", "t", "ref_src", "ref_url"}

INVALID_FILENAME_CHARS_RE = re.compile(r'[\\/:*?"<>|\[\]#^|]')
MULTISPACE_RE = re.compile(r"\s+")
WIKILINK_IMAGE_RE = re.compile(r"!\[\[([^\]]+)\]\]")
MARKDOWN_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(([^)]+)\)")


@dataclass
class ParsedMarkdown:
    has_frontmatter: bool
    frontmatter_valid: bool
    fields: dict[str, Any] = field(default_factory=dict)
    raw_frontmatter_lines: list[str] = field(default_factory=list)
    body: str = ""
    error: str | None = None


def split_http_url(url: str | None) -> SplitResult | None:
    if not url or not url.strip():
        return None
    try:
        parts = urlsplit(url.strip())
        if (
            parts.scheme not in {"http", "https"}
            or not parts.hostname
            or parts.username is not None
            or any(ch.isspace() or ch == "\\" for ch in parts.netloc)
            or parts.port == 0
        ):
            return None
    except ValueError:
        return None
    return parts


def normalize_url(url: str | None) -> str | None:
    parts = split_http_url(url)
    if parts is None:
        return None
    netloc = parts.netloc.lower()
    tracking_params = TRACKING_QUERY_PARAMS
    if parts.hostname in X_HOSTS:
        netloc = "x.com" if parts.port is None else f"x.com:{parts.port}"
        if any(segment in parts.path.split("/") for segment in ("status", "article", "articles")):
            tracking_params = tracking_params | X_SHARE_PARAMS

    path = parts.path.rstrip("/") or "/"
    filtered_q = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if k.lower() not in tracking_params
    ]
    filtered_q.sort(key=lambda item: item[0])
    query = urlencode(filtered_q)
    return urlunsplit((parts.scheme, netloc, path, query, ""))


def detect_source_type(url: str | None) -> str:
    parts = split_http_url(url)
    if parts is None:
        return "unknown"
    host = parts.hostname
    path = parts.path.lower()
    if host == "mp.weixin.qq.com":
        return "wechat"
    if host in X_HOSTS:
        if "/article/" in path or "/i/articles/" in path:
            return "x_article"
        return "x_status"
    return "webpage"


def sanitize_filename_stem(title: str, max_length: int = 80) -> str:
    cleaned = INVALID_FILENAME_CHARS_RE.sub(" ", title or "")
    cleaned = MULTISPACE_RE.sub(" ", cleaned).strip().strip(".")
    if not cleaned:
        cleaned = "Untitled Clipping"
    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length].rstrip(" .")
    return cleaned


def stable_url_suffix(normalized_url: str, length: int = 6) -> str:
    return hashlib.sha1(normalized_url.encode("utf-8")).hexdigest()[:length]


def _unquote_yaml_scalar(value: str) -> Any:
    text = value.strip()
    if text == "" or text.lower() in {"null", "~"}:
        return None
    if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        return (
            text[1:-1]
            .replace('\\"', '"')
            .replace("\\n", "\n")
            .replace("\\\\", "\\")
        )
    if len(text) >= 2 and text[0] == "'" and text[-1] == "'":
        return text[1:-1].replace("''", "'")
    if text.startswith("[") and text.endswith("]"):
        inner = text[1:-1].strip()
        if not inner:
            return []
        return [_unquote_yaml_scalar(item) for item in inner.split(",") if item.strip()]
    return text


def _quote_yaml_scalar(value: Any) -> str:
    if value is None:
        return ""
    text = str(value)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return text
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def parse_markdown_document(text: str) -> ParsedMarkdown:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return ParsedMarkdown(has_frontmatter=False, frontmatter_valid=True, fields={}, body=text)

    end_idx = None
    for i in range(1, len(lines)):
        if lines[i].rstrip() == "---":
            end_idx = i
            break

    if end_idx is None:
        return ParsedMarkdown(
            has_frontmatter=True,
            frontmatter_valid=False,
            fields={},
            body=text,
            error="unterminated YAML frontmatter",
        )

    fm_lines = lines[1:end_idx]
    body_lines = lines[end_idx + 1 :]
    body = "\n".join(body_lines)
    if body.startswith("\n"):
        body = body[1:]

    fields: dict[str, Any] = {}
    idx = 0
    while idx < len(fm_lines):
        line = fm_lines[idx]
        if not line.strip() or line.lstrip().startswith("#"):
            idx += 1
            continue
        if line[0].isspace():
            return ParsedMarkdown(
                has_frontmatter=True,
                frontmatter_valid=False,
                fields={},
                raw_frontmatter_lines=fm_lines,
                body=body,
                error=f"unexpected indentation at frontmatter line {idx + 1}",
            )
        if ":" not in line:
            return ParsedMarkdown(
                has_frontmatter=True,
                frontmatter_valid=False,
                fields={},
                raw_frontmatter_lines=fm_lines,
                body=body,
                error=f"malformed YAML line {idx + 1}: {line}",
            )
        key, rest = line.split(":", 1)
        key = key.strip()
        rest_stripped = rest.strip()
        idx += 1

        if rest_stripped in {"|", "|-", ">", ">-"}:
            block_lines: list[str] = []
            while idx < len(fm_lines):
                nxt = fm_lines[idx]
                if nxt.startswith("  ") or nxt.startswith("\t") or nxt.strip() == "":
                    if nxt.startswith("  "):
                        block_lines.append(nxt[2:])
                    elif nxt.startswith("\t"):
                        block_lines.append(nxt[1:])
                    else:
                        block_lines.append("")
                    idx += 1
                else:
                    break
            while block_lines and block_lines[-1] == "":
                block_lines.pop()
            if rest_stripped.startswith(">"):
                fields[key] = " ".join(part.strip() for part in block_lines if part.strip())
            else:
                fields[key] = "\n".join(block_lines)
        elif rest_stripped == "":
            # Could be null/empty or a block list
            items: list[Any] = []
            saw_list = False
            while idx < len(fm_lines):
                nxt = fm_lines[idx]
                if not nxt.strip():
                    idx += 1
                    continue
                m = re.match(r"^\s+-\s*(.*)$", nxt)
                if m:
                    saw_list = True
                    val = _unquote_yaml_scalar(m.group(1))
                    if val is not None and str(val) != "":
                        items.append(val)
                    idx += 1
                elif nxt.startswith(" ") or nxt.startswith("\t"):
                    # Indented non-list metadata; preserve raw line without failing
                    idx += 1
                else:
                    break
            fields[key] = items if saw_list else None
        else:
            fields[key] = _unquote_yaml_scalar(rest_stripped)

    return ParsedMarkdown(
        has_frontmatter=True,
        frontmatter_valid=True,
        fields=fields,
        raw_frontmatter_lines=fm_lines,
        body=body,
    )


def format_frontmatter_field(key: str, value: Any) -> list[str]:
    if value is None:
        return [f"{key}:"]
    if isinstance(value, list):
        if not value:
            return [f"{key}:"]
        lines = [f"{key}:"]
        for item in value:
            if key == "tags":
                item_str = str(item)
                if any(ch in item_str for ch in (":", "#", "[", "]", "{", "}", ",")) or item_str.strip() != item_str:
                    lines.append(f"  - {_quote_yaml_scalar(item_str)}")
                else:
                    lines.append(f"  - {item_str}")
            else:
                lines.append(f"  - {_quote_yaml_scalar(item)}")
        return lines
    if key == "summary":
        text = str(value).strip()
        if not text:
            return [f"{key}:"]
        lines = [f"{key}: |-"]
        for sline in text.splitlines():
            lines.append(f"  {sline}")
        return lines
    return [f"{key}: {_quote_yaml_scalar(value)}"]


def render_markdown_document(fields: dict[str, Any], body: str, key_order: list[str] | None = None) -> str:
    canonical_order = key_order or [
        "title",
        "source",
        "author",
        "published",
        "created",
        "description",
        "tags",
        "summary",
    ]
    emitted: set[str] = set()
    fm_lines: list[str] = ["---"]
    for key in canonical_order:
        if key in fields:
            fm_lines.extend(format_frontmatter_field(key, fields[key]))
            emitted.add(key)
    for key, val in fields.items():
        if key not in emitted:
            fm_lines.extend(format_frontmatter_field(key, val))
    fm_lines.append("---")
    clean_body = body.lstrip("\n")
    return "\n".join(fm_lines) + "\n\n" + clean_body + ("" if clean_body.endswith("\n") else "\n")


def update_frontmatter_preserving_unknown(original_text: str, updates: dict[str, Any]) -> str:
    """Updates selected frontmatter fields while preserving body, memo, and all unknown YAML keys."""
    parsed = parse_markdown_document(original_text)
    if not parsed.frontmatter_valid:
        raise ValueError(f"cannot update malformed frontmatter: {parsed.error}")
    if not updates:
        return original_text
    if not parsed.has_frontmatter:
        return render_markdown_document(updates, "") + original_text

    lines = original_text.splitlines(keepends=True)
    end = len(parsed.raw_frontmatter_lines) + 1
    newline = "\r\n" if lines[0].endswith("\r\n") else "\n"
    result = [lines[0]]
    pending = dict(updates)
    index = 1
    while index < end:
        line = lines[index]
        key, colon, _ = line.partition(":")
        index += 1
        if not colon or line[0].isspace() or line.startswith("#") or key.strip() not in updates:
            result.append(line)
            continue
        key = key.strip()
        if key in pending:
            result.extend(entry + newline for entry in format_frontmatter_field(key, pending.pop(key)))
        while index < end:
            continuation = lines[index]
            if continuation.lstrip().startswith("#") or not continuation.strip():
                result.append(continuation)
            elif not continuation[0].isspace():
                break
            index += 1
    for key, value in pending.items():
        result.extend(entry + newline for entry in format_frontmatter_field(key, value))
    return "".join(result + lines[end:])


def resolve_local_image_embed(
    vault_root: Path,
    article_relative_path: str,
    embed_target: str,
) -> tuple[Path | None, str | None]:
    """Resolves Obsidian ![[...]] image targets within vault_root safely."""
    target = embed_target.split("|", 1)[0].strip()
    if not target:
        return None, "empty_embed"
    vault_resolved = vault_root.resolve()

    if "/" in target:
        candidate = (vault_resolved / target).resolve()
        try:
            candidate.relative_to(vault_resolved)
        except ValueError:
            return None, "path_outside_vault"
        if candidate.is_file():
            return candidate, None
        return None, "file_not_found"

    # Short filename embed: resolve from sibling _resources/<stem>/<filename>
    article_path = Path(article_relative_path)
    stem = article_path.stem
    sibling_candidate = (vault_resolved / article_path.parent / "_resources" / stem / target).resolve()
    try:
        sibling_candidate.relative_to(vault_resolved)
    except ValueError:
        return None, "path_outside_vault"
    if sibling_candidate.is_file():
        return sibling_candidate, None
    return None, "short_embed_not_found"


def extract_image_references(body: str) -> dict[str, list[str]]:
    wikilinks = [m.group(1).split("|", 1)[0].strip() for m in WIKILINK_IMAGE_RE.finditer(body)]
    markdown_imgs = [m.group(2).strip() for m in MARKDOWN_IMAGE_RE.finditer(body)]
    return {"wikilinks": wikilinks, "markdown": markdown_imgs}
