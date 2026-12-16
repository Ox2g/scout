"""Enumerate public research indexes for scout-clip without downloading article bodies."""
import json
import re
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
