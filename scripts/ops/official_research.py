"""Enumerate public research indexes for scout-clip without downloading article bodies."""
import json
import re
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
