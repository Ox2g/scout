"""Enumerate public research indexes for scout-clip without downloading article bodies."""
import json
import re
import argparse
from xml.etree import ElementTree
from pathlib import Path
from core.config import load_config
from core.clipper import is_clipped
import sqlite3
import subprocess
from functools import partial

from core.frontmatter import normalize_url
from html.parser import HTMLParser
from urllib.parse import urlencode, urljoin, urlsplit


def flight(html):
    return "".join(json.loads(raw)[1] for raw in re.findall(
        r"self\.__next_f\.push\((\[1,.*?\])\)</script>", html))


def field(data, key):
    marker = json.dumps(key) + ":"
    if marker not in data:
        raise ValueError(f"missing {key}")
    return json.JSONDecoder().raw_decode(data.split(marker, 1)[1].lstrip())[0]


def openai(fetch):
    base = "https://openai.com/"
    queries = []
    for path in ("research/index/", "news/research/"):
        data = flight(fetch(base + path))
        query = field(data, "dynamicPageLists")[0]["pageQueries"]
        total = field(data, "initialResults")[0]["total"]
        if (query, total) in queries:
            continue
        queries.append((query, total))
        seen = set()
        while len(seen) < total:
            params = urlencode(dict(locale="en-US", pageQueries=json.dumps(query, separators=(",", ":")),
                                    limit=50, skip=len(seen), sort="new", groupedTags="", search=""))
            page = json.loads(fetch(base + "backend/articles/?" + params))
            if page["skip"] != len(seen) or page["total"] != total or not page["items"]:
                raise ValueError("inconsistent OpenAI pagination")
            for item in page["items"]:
                if item["id"] in seen:
                    raise ValueError("repeated OpenAI ID")
                seen.add(item["id"])
                yield item.get("externalUrl") or base + item["slug"].strip("/") + "/"
        if not total or len(seen) != total:
            raise ValueError("inconsistent OpenAI count")


def anthropic(fetch, path):
    base = "https://www.anthropic.com/"
    data = flight(fetch(base + path))
    total = field(data, "articleCount")
    page = field(data, "initialPage")
    door = "research" if path == "research" else "team-" + path.split("/")[-1]
    seen = set()
    number = 1
    while True:
        if not page["posts"]:
            raise ValueError("empty Anthropic page")
        for item in page["posts"]:
            if item["_id"] in seen or len(seen) >= total:
                raise ValueError("inconsistent Anthropic pagination")
            seen.add(item["_id"])
            href = item.get("linkedUrl") or f'{item["articleType"]}/{item["slug"]["current"]}'
            yield urljoin(base, href)
        if not page["hasNextPage"]:
            break
        number += 1
        page = json.loads(fetch(f"{base}listing/{door}/default/{number}"))
    if len(seen) != total:
        raise ValueError("incomplete Anthropic index")


def claude_blog(fetch):
    root = ElementTree.fromstring(fetch("https://claude.dev/sitemap.xml"))
    for loc in root.findall("{*}url/{*}loc"):
        url = (loc.text or "").strip()
        if re.fullmatch(r"https://claude\.dev/blog/[a-zA-Z0-9_-]+/?", url):
            yield url


def deepseek(fetch):
    base = "https://www.deepseek.com"
    html = fetch(base + "/news/")
    posts = field(flight(html), "posts")
    scripts = re.findall(r'src="(/_next/static/chunks/app/[^"/]+/news/page-[\w-]+\.js)"', html)
    if not posts or not scripts:
        raise ValueError("missing DeepSeek news or research section")
    for post in posts:
        yield f'{base}/news/{post["slug"]}/'
    script = fetch(base + scripts[0])
    papers = re.findall(r'\{date:"[^"]+",title:"(?:[^"\\]|\\.)*",href:"([^"]+)"\}', script)
    if not papers or len(papers) != script.count("{date:"):
        raise ValueError("incomplete DeepSeek research index")
    yield from papers


class GoogleIndex(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.main = False
        self.links = []
        self.tags = []
        self.next_page = None
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "uni-latest-news-feed":
            self.tags = [t["slug"] for t in json.loads(a["tag-slugs"])]
        if tag == "main":
            self.main = True
        if self.main and tag == "a" and a.get("href"):
            if a.get("aria-label") == "Next page":
                self.next_page = a["href"]
            elif ({"list-group__link", "card__overlay-link"} & set(a.get("class", "").split())
                  or "/models/model-cards/gemini-" in a["href"]):
                self.links.append(a["href"])

    def handle_endtag(self, tag):
        if tag == "main":
            self.main = False


def deepmind(fetch, path):
    base = "https://deepmind.google"
    url = f"{base}/{path}/"
    number = 1
    while True:
        page = GoogleIndex(fetch(url))
        cards = path == "models/model-cards"
        links = [urljoin(base, link) for link in page.links
                 if not cards or "/models/model-cards/gemini-" in link]
        if not links:
            raise ValueError("empty DeepMind listing")
        yield from links
        if cards or page.next_page == "#":
            return
        number += 1
        if page.next_page != f"/{path}/page/{number}/":
            raise ValueError("missing or unexpected DeepMind pagination")
        url = base + page.next_page


def gemini(fetch, path):
    base = "https://blog.google"
    tags = GoogleIndex(fetch(f"{base}/{path}/")).tags
    if not tags:
        raise ValueError("missing Gemini tags")
    params = urlencode(dict(site_id=2, tags=",".join(tags), paginate=50, cursor=1))
    url = base + "/api/v2/latest/?" + params
    seen = set()
    total = None
    while url:
        page = json.loads(fetch(url))
        if total is None:
            total = page["meta"]["total_count"]
        if not page["results"] or page["meta"]["total_count"] != total:
            raise ValueError("inconsistent Gemini page")
        for row in page["results"]:
            link = urljoin(base, row["url"])
            if link in seen or len(seen) >= total:
                raise ValueError("repeated Gemini page")
            seen.add(link)
            yield link
        nxt = page["next_page"]
        if nxt and not nxt.startswith("/api/v2/latest?"):
            raise ValueError("unexpected Gemini pagination")
        url = base + nxt if nxt else None
    if len(seen) != total:
        raise ValueError("incomplete Gemini index")


GROUPS = ("anthropic", "openai", "deepmind", "gemini", "deepseek")
HOSTS = {"www.anthropic.com", "institute.anthropic.com", "claude.dev", "openai.com",
         "developers.googleblog.com", "antigravity.google", "research.google", "cloud.google.com",
         "deploymentsafety.openai.com", "blog.google", "deepmind.google",
         "www.deepseek.com", "arxiv.org", "github.com"}


def fetch_index(url):
    return subprocess.check_output([
        "curl", "-q", "--proto", "=https", "--compressed", "-fsSL", "--max-redirs", "4",
        "--max-time", "45", "--retry", "2", "--retry-max-time", "90", "--", url,
    ], encoding="utf-8")


def sources(groups, fetch):
    result = {}
    for group in groups:
        if group in ("openai", "deepseek"):
            result[group] = partial(openai if group == "openai" else deepseek, fetch)
            continue
        if group == "anthropic":
            result["anthropic/claude-dev"] = partial(claude_blog, fetch)
            reader = anthropic
            paths = ["research", "engineering", "science"] + [
                "research/team/" + team for team in
                ("alignment", "economics", "frontier-red-team", "interpretability", "societal-impacts")]
        elif group == "gemini":
            reader = gemini
            paths = ["innovation-and-ai/models-and-research/gemini-models",
                     "products-and-platforms/products/gemini"]
            result["gemini/cards"] = partial(deepmind, fetch, "models/model-cards")
        else:
            reader = deepmind
            paths = ["research/publications", "blog"]
        for path in paths:
            result[group + "/" + path.split("/")[-1]] = partial(reader, fetch, path)
    return result


def collect(readers, clipped):
    rows = {}
    errors = {}
    counts = {}
    for name, read in readers.items():
        counts[name] = 0
        try:
            for url in read():
                parts = urlsplit(url)
                key = normalize_url(url)
                if not key or parts.scheme != "https" or parts.netloc not in HOSTS or parts.path in ("", "/"):
                    errors[name] = f"unexpected article host/path: {parts.hostname}"
                    continue
                row = rows.setdefault(key, {"url": url, "sources": []})
                if name not in row["sources"]:
                    row["sources"].append(name)
                counts[name] += 1
            if not counts[name] and name not in errors:
                raise ValueError("empty listing")
        except (ValueError, KeyError, IndexError, TypeError, AttributeError, OSError,
                ElementTree.ParseError, subprocess.CalledProcessError) as exc:
            errors[name] = str(exc)
    missing = []
    existing = 0
    for row in rows.values():
        try:
            if clipped(row["url"]):
                existing += 1
            else:
                missing.append(row)
        except (OSError, ValueError, sqlite3.Error) as exc:
            errors[row["url"]] = str(exc)
    return {"counts": counts, "unique": len(rows), "existing": existing,
            "missing": missing, "errors": errors}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", choices=GROUPS, action="append")
    parser.add_argument("--vault")
    parser.add_argument("--db")
    parser.add_argument("--output", type=Path, help="New local JSON queue, never overwrite")
    args = parser.parse_args(argv)
    if bool(args.vault) != bool(args.db):
        parser.error("provide --vault and --db together")
    cfg = load_config(vault_root=args.vault, db_path=args.db)
    readers = sources(args.source or GROUPS, fetch_index)
    result = collect(readers, partial(is_clipped, cfg.db_path, cfg.vault_root))
    result["missing_count"] = len(result["missing"])
    if args.output:
        with args.output.open("x", encoding="utf-8") as out:
            json.dump(result, out, ensure_ascii=False, indent=2)
        del result["missing"]
    print(json.dumps(result, ensure_ascii=False))
    return 2 if result["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
