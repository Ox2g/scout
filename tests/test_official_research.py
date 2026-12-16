import json
import unittest
from urllib.parse import parse_qs, urlsplit

from scripts.ops import official_research as research


class OfficialResearchTests(unittest.TestCase):
    def test_anthropic_includes_direct_links_and_later_pages(self):
        html = flight({"articleCount": 2, "initialPage": {"posts": [
            {"_id": "a", "linkedUrl": "/institute/a"}], "hasNextPage": True}})
        def fetch(url):
            if "/listing/" in url:
                self.assertTrue(url.endswith("/listing/team-science/default/2"))
                return json.dumps({"posts": [{"_id": "b", "articleType": "news",
                                              "slug": {"current": "b"}}], "hasNextPage": False})
            return html
        self.assertEqual(list(research.anthropic(fetch, "science")), [
            "https://www.anthropic.com/institute/a", "https://www.anthropic.com/news/b"])
        with self.assertRaises(ValueError):
            list(research.anthropic(lambda u: html.replace("true", "false"), "science"))

    def test_deepseek_uses_full_research_array_and_news(self):
        html = flight({"posts": [{"slug": "release"}]}) + '<script src="/_next/static/chunks/app/%5Blocale%5D/news/page-123.js"></script>'
        js = 'g=[{date:"2025",title:"A",href:"https://arxiv.org/abs/a"}]'
        self.assertEqual(list(research.deepseek(lambda u: js if u.endswith(".js") else html)),
                         ["https://www.deepseek.com/news/release/", "https://arxiv.org/abs/a"])

    def test_shared_openai_query_keeps_external_cards(self):
        def fetch(url):
            if "/backend/" in url:
                self.assertEqual(parse_qs(urlsplit(url).query)["skip"], ["0"])
                return json.dumps({"skip": 0, "total": 2, "items": [
                    {"id": "a", "slug": "index/a"},
                    {"id": "b", "externalUrl": "https://deploymentsafety.openai.com/b"},
                ]})
            return flight({"dynamicPageLists": [{"pageQueries": [{"categories": ["release"]}]}],
                           "initialResults": [{"total": 2}]})

        self.assertEqual(list(research.openai(fetch)), [
            "https://openai.com/index/a/", "https://deploymentsafety.openai.com/b"])

    def test_openai_missing_page_is_not_success(self):
        html = flight({"dynamicPageLists": [{"pageQueries": [{"categories": ["release"]}]}],
                       "initialResults": [{"total": 1}]})
        with self.assertRaises(ValueError):
            list(research.openai(lambda url: '{"skip":0,"total":1,"items":[]}' if "/backend/" in url else html))


def flight(obj):
    return "<script>self.__next_f.push(" + json.dumps([1, json.dumps(obj, separators=(",", ":"))]) + ")</script>"
