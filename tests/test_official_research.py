import json
import unittest
from urllib.parse import parse_qs, urlsplit

from scripts.ops import official_research as research


class OfficialResearchTests(unittest.TestCase):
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
