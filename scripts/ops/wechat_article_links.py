#!/usr/bin/env python3
"""Recover WeChat Official Account article links that WeChat's built-in browser loaded recently.

WeChat renders article tabs inside its own Chromium ("radium") browser. That view exposes no
accessibility tree and its History database is encrypted, so the only reliable local evidence of
which articles were opened is the browser cache plus the plaintext "Share Data" sqlite file that
holds each article's title and account name. This script joins the two, optionally keeps only the
articles whose titles are still visible in the tab strip, and prints the result. It never writes
into the WeChat container: "Share Data" is copied to a temporary directory and removed afterwards.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import shutil
import sqlite3
import struct
import sys
import tempfile
import zlib
from collections.abc import Iterator
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

DEFAULT_PROFILES_ROOT = (
    Path.home()
    / "Library/Containers/com.tencent.xinWeChat/Data/Documents/app_data/radium/web/profiles"
)

CACHE_HEADER = struct.Struct("<QIIII")
CACHE_MAGIC = 0xFCFB6D1BA7725C30
SHORT_PATH_RE = re.compile(r"^/s/([A-Za-z0-9_-]{6,})$")
ELLIPSES = ("…", "...")
PUNCTUATION = "“”\"\u2018\u2019「」『』（）()【】[]{}<>《》·、,，.。!！?？:：;；-—_ ，"


@dataclass(frozen=True)
class ArticleLink:
    canonical_url: str
    short_url: str = ""
    title: str = ""
    account: str = ""
    first_seen: float = 0.0
    last_seen: float = 0.0


def canonical_url(url: str) -> str | None:
    """Collapse tracking parameters to the stable biz/mid/idx/sn article key."""
    if not url:
        return None
    candidate = url.replace("&amp;", "&").strip()
    try:
        parts = urlsplit(candidate)
    except ValueError:
        return None
    if parts.scheme not in {"http", "https"} or parts.netloc != "mp.weixin.qq.com":
        return None
    short = SHORT_PATH_RE.match(parts.path)
    if short:
        return f"https://mp.weixin.qq.com/s/{short.group(1)}"
    if parts.path.rstrip("/") != "/s":
        return None
    query = parse_qs(parts.query, keep_blank_values=True)
    if any(len(query.get(k, [])) > 1 for k in ("__biz", "mid", "idx", "sn")):
        return None
    biz = (query.get("__biz") or [""])[0]
    mid = (query.get("mid") or [""])[0]
    sn = (query.get("sn") or [""])[0]
    idx = query.get("idx", ["1"])[0]
    if not (re.fullmatch(r"[A-Za-z0-9_-]+={0,2}", biz)
            and re.fullmatch(r"[0-9]+", mid) and re.fullmatch(r"[0-9]+", idx)
            and re.fullmatch(r"[a-zA-Z0-9_-]+", sn)):
        return None
    return f"https://mp.weixin.qq.com/s?__biz={biz}&mid={mid}&idx={idx}&sn={sn}"


def discover_profiles(profiles_root: Path) -> list[Path]:
    """Return account browser profiles that actually carry a Chromium cache."""
    if not profiles_root.is_dir():
        return []
    found = [
        path
        for path in profiles_root.iterdir()
        if path.is_dir() and path.name.startswith("multitab") and (path / "Cache" / "Cache_Data").is_dir()
    ]
    return sorted(found)


def _cache_entries(profile: Path) -> list[Path]:
    cache_dir = profile / "Cache" / "Cache_Data"
    try:
        return [entry for entry in cache_dir.glob("*_0") if not entry.is_symlink() and entry.is_file()]
    except OSError:
        return []


class _PageHead(HTMLParser):
    """Only the two identity fields in the bounded HTML prefix are relevant."""

    def __init__(self) -> None:
        super().__init__()
        self.fields: dict[str, str] = {}
        self.finished = False

    def handle_starttag(self, tag, attrs):
        if tag == "body":
            self.finished = True
        if tag == "meta" and not self.finished:
            attributes = dict(attrs)
            name = attributes.get("property")
            if name in {"og:url", "og:title"}:
                self.fields.setdefault(name, (attributes.get("content") or "").strip())

    def handle_endtag(self, tag):
        if tag == "head":
            self.finished = True


def _page_identity(prefix: bytes) -> dict[str, str]:
    if prefix.startswith(b"\x1f\x8b"):
        prefix = zlib.decompressobj(31).decompress(prefix, 65536)
    parser = _PageHead()
    parser.feed(prefix.decode("utf-8", "replace"))
    return parser.fields


def scan_cache(profile: Path, since_ts: float) -> Iterator[tuple[str, float, dict[str, str]]]:
    """Yield request identity, write time and bounded page metadata."""
    for entry in _cache_entries(profile):
        try:
            stamp = entry.stat().st_mtime
            if stamp < since_ts:
                continue
            with entry.open("rb") as stream:
                header = stream.read(CACHE_HEADER.size)
                magic, version, length, _, _ = CACHE_HEADER.unpack(header)
                if magic != CACHE_MAGIC or version != 5 or not 0 < length <= 16384:
                    continue
                key = stream.read(length)
                if len(key) != length or not key.startswith(b"1/0/https://mp.weixin.qq.com/s"):
                    continue
                canonical = canonical_url(key[4:].decode("utf-8"))
                if canonical:
                    yield canonical, stamp, _page_identity(stream.read(65536))
        except (OSError, ValueError, struct.error, zlib.error):
            continue


def load_share_index(profile: Path) -> dict[str, dict[str, str]]:
    """Read title/account metadata keyed by canonical url, from a throwaway copy of Share Data."""
    source = profile / "Share Data"
    if not source.is_file():
        return {}
    index: dict[str, dict[str, str]] = {}
    tmpdir = Path(tempfile.mkdtemp(prefix="scout-wechat-share-"))
    rows: list[tuple] = []
    try:
        copy = tmpdir / "share.db"
        shutil.copy2(source, copy)
        with sqlite3.connect(copy) as conn:
            rows = conn.execute(
                "SELECT url, real_url, author, share_data FROM share_data_table"
            ).fetchall()
    except (OSError, sqlite3.DatabaseError):
        return {}
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    targets: dict[str, set[str]] = {}
    for url, real_url, author, blob in rows:
        payload: dict[str, object] = {}
        if blob:
            try:
                raw = blob.decode("utf-8", "replace") if isinstance(blob, bytes) else str(blob)
                decoded = json.loads(raw)
                if isinstance(decoded, dict):
                    payload = decoded
            except (ValueError, UnicodeDecodeError):
                payload = {}
        keys = [key for value in (real_url, url) if (key := canonical_url(str(value or "")))]
        if not keys or (len(set(keys)) > 1 and len({"/s/" in key for key in keys}) == 1):
            continue
        meta = {
            "title": str(payload.get("title") or "").strip(),
            "account": str(payload.get("brandName") or author or "").strip(),
            "short_url": next((key for key in keys if "/s/" in key), ""),
            "canonical": next((key for key in keys if "/s?" in key), keys[0]),
        }
        if meta["short_url"] and meta["canonical"] != meta["short_url"]:
            targets.setdefault(meta["short_url"], set()).add(meta["canonical"])
        for key in keys:
            existing = index.get(key)
            if existing is None:
                index[key] = meta
            else:
                index[key] = {
                    "canonical": next((u for u in (existing["canonical"], meta["canonical"]) if "/s?" in u), key),
                    "short_url": existing["short_url"] or meta["short_url"],
                    "title": existing["title"] or meta["title"],
                    "account": existing["account"] or meta["account"],
                }
    for short, articles in targets.items():
        if len(articles) > 1:
            index.pop(short, None)
            for article in articles:
                if index[article]["short_url"] == short:
                    index[article]["short_url"] = ""
    return index


def collect(profiles_root: Path, since_ts: float, profile_name: str | None = None) -> list[ArticleLink]:
    """Return deduplicated recent articles, newest first."""
    profiles = [profiles_root / profile_name] if profile_name else discover_profiles(profiles_root)
    merged: dict[str, ArticleLink] = {}
    for profile in profiles:
        if not profile.is_dir():
            continue
        share = load_share_index(profile)
        for request_url, stamp, head in scan_cache(profile, since_ts):
            meta = share.get(request_url, {})
            canonical = meta.get("canonical", request_url)
            title = meta.get("title", "")
            if "og:url" in head:
                page_url = canonical_url(head["og:url"])
                if page_url not in {canonical, request_url, meta.get("short_url")} or not page_url:
                    continue
                page_title = head.get("og:title", "")
                if title and page_title and _normalize_label(title) != _normalize_label(page_title):
                    continue
                title = title or page_title
            existing = merged.get(canonical)
            if existing is None:
                merged[canonical] = ArticleLink(
                    canonical_url=canonical,
                    short_url=meta.get("short_url", ""),
                    title=title,
                    account=meta.get("account", ""),
                    first_seen=stamp,
                    last_seen=stamp,
                )
                continue
            merged[canonical] = ArticleLink(
                canonical_url=canonical,
                short_url=existing.short_url or meta.get("short_url", ""),
                title=existing.title or title,
                account=existing.account or meta.get("account", ""),
                first_seen=min(existing.first_seen, stamp),
                last_seen=max(existing.last_seen, stamp),
            )
    return sorted(merged.values(), key=lambda link: link.last_seen, reverse=True)


def _normalize_label(text: str) -> str:
    label = (text or "").strip()
    while label:
        stripped = False
        for suffix in ELLIPSES:
            if label.endswith(suffix):
                label = label[: -len(suffix)].rstrip()
                stripped = True
                break
        if not stripped:
            break
    label = label.casefold()
    while label and label[0] in PUNCTUATION:
        label = label[1:]
    while label and label[-1] in PUNCTUATION:
        label = label[:-1]
    return label


@dataclass
class TabMatch:
    label: str
    candidates: list[ArticleLink]
    duplicate_of: int | None = None

    @property
    def status(self) -> str:
        if not self.candidates:
            return "missing"
        return "confirmed" if len(self.candidates) == 1 else "ambiguous"


@dataclass
class TabReport:
    tabs: list[TabMatch]
    confirmed: list[ArticleLink]
    dropped: list[ArticleLink]


def filter_by_tab_labels(links: list[ArticleLink], labels: list[str]) -> TabReport:
    """A prefix can identify candidates, never their order or multiplicity."""
    normalized = [(_normalize_label(link.title), link) for link in links]
    tabs: list[TabMatch] = []
    confirmed: list[ArticleLink] = []
    first_tab: dict[str, int] = {}
    considered: set[str] = set()
    for position, raw in enumerate(labels, 1):
        key = _normalize_label(raw)
        truncated = raw.rstrip().endswith(ELLIPSES)
        matches = [
            link for title, link in normalized
            if key and (title.startswith(key) if truncated else title == key)
        ]
        matches.sort(key=lambda link: (link.title, link.canonical_url))
        considered.update(link.canonical_url for link in matches)
        tab = TabMatch(raw, matches)
        if tab.status == "confirmed":
            url = matches[0].canonical_url
            tab.duplicate_of = first_tab.get(url)
            if tab.duplicate_of is None:
                first_tab[url] = position
                confirmed.append(matches[0])
        tabs.append(tab)
    return TabReport(tabs, confirmed, [link for link in links if link.canonical_url not in considered])


def _local(stamp: float) -> dt.datetime:
    return dt.datetime.fromtimestamp(stamp, tz=dt.timezone.utc).astimezone()


def _iso(stamp: float) -> str:
    return _local(stamp).isoformat(timespec="seconds")


def _cell(text: str) -> str:
    return " ".join(text.splitlines()).replace("|", "\\|")


def format_markdown(links: list[ArticleLink]) -> str:
    if not links:
        return "无可自动处理的文章。"
    lines = [
        "| # | 公众号 | 标题 | 文章链接 | 查重短链 | 最近加载 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for position, link in enumerate(links, start=1):
        account = _cell(link.account) or "未知公众号"
        title = _cell(link.title)
        moment = _local(link.last_seen).strftime("%H:%M:%S")
        lines.append(f"| {position} | {account} | {title} | {link.canonical_url} | {link.short_url} | {moment} |")
    return "\n".join(lines)


def _tab_markdown(report: TabReport) -> str:
    lines = ["| 标签 | 可见标题 | 状态 | 匹配标题或待核对候选 |", "| --- | --- | --- | --- |"]
    for i, tab in enumerate(report.tabs, 1):
        status = {"confirmed": "唯一匹配", "ambiguous": "歧义", "missing": "未匹配"}[tab.status]
        if tab.duplicate_of:
            status = f"重复 #{tab.duplicate_of}"
        names = " / ".join(f"{_cell(link.account)} · {_cell(link.title)}" for link in tab.candidates)
        lines.append(f"| {i} | {_cell(tab.label)} | {status} | {names} |")
    return "\n".join(lines)


def _article_json(link: ArticleLink) -> dict[str, str]:
    return {
        "account": link.account,
        "title": link.title,
        "url": link.canonical_url,
        "short_url": link.short_url,
        "first_seen": _iso(link.first_seen),
        "last_seen": _iso(link.last_seen),
    }


def _read_labels(path: Path) -> list[str]:
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise SystemExit(f"读取标签标题文件失败：{path}（{exc}）")
    return [line.strip() for line in raw.splitlines() if line.strip()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="List Official Account articles recently opened in WeChat's built-in browser."
    )
    parser.add_argument("--profiles-root", type=Path, default=DEFAULT_PROFILES_ROOT)
    parser.add_argument("--profile", help="Profile directory name; default scans every multitab profile")
    parser.add_argument("--since-minutes", type=float, default=30.0)
    parser.add_argument("--since", help="ISO 8601 lower bound; overrides --since-minutes")
    parser.add_argument("--format", choices=("json", "md", "report"), default="json")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument(
        "--tab-titles",
        action="append",
        help="A title as shown in the tab strip; repeat for every open tab",
    )
    parser.add_argument("--tab-titles-file", type=Path, help="One visible tab title per line")
    args = parser.parse_args(argv)

    if not args.profiles_root.is_dir():
        print(f"未找到微信浏览器目录：{args.profiles_root}", file=sys.stderr)
        return 2
    if args.since:
        try:
            parsed = dt.datetime.fromisoformat(args.since)
        except ValueError:
            print(f"--since 需要 ISO 8601 时间，例如 2026-12-14T10:20:00：{args.since}", file=sys.stderr)
            return 2
        since_ts = (parsed if parsed.tzinfo else parsed.astimezone()).timestamp()
    else:
        since_ts = dt.datetime.now(tz=dt.timezone.utc).timestamp() - args.since_minutes * 60

    labels = [*(args.tab_titles or [])]
    if args.tab_titles_file:
        labels.extend(_read_labels(args.tab_titles_file))
    if not any(_normalize_label(label) for label in labels):
        print("请提供有效的标签标题，未读取缓存。", file=sys.stderr)
        return 2

    links = collect(args.profiles_root, since_ts, args.profile)
    report = filter_by_tab_labels(links, labels)
    links = report.confirmed
    if report.dropped:
        print(f"已排除 {len(report.dropped)} 篇未匹配标签的文章。", file=sys.stderr)
    for position, tab in enumerate(report.tabs, 1):
        if tab.status == "ambiguous":
            print(f"标签 {position}「{tab.label}」有多个候选，未自动选择。", file=sys.stderr)
        if tab.status == "missing":
            print(f"标签 {position}「{tab.label}」未匹配，需核对标题或时间窗。", file=sys.stderr)

    if args.limit and args.limit > 0:
        links = links[: args.limit]

    if args.format == "md":
        print(_tab_markdown(report))
        print("\n## 已确认文章（去重）\n")
        print(format_markdown(links))
        return 0
    confirmed = [_article_json(link) for link in links]
    if args.format == "report":
        payload = {
            "tabs": [
                {"label": tab.label, "status": tab.status, "duplicate_of": tab.duplicate_of,
                 "candidates": [_article_json(link) for link in tab.candidates]}
                for tab in report.tabs
            ],
            "confirmed": confirmed,
        }
    else:
        payload = confirmed
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
