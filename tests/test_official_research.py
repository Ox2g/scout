import json
import unittest
from urllib.parse import parse_qs, urlsplit

from scripts.ops import official_research as research


class OfficialResearchTests(unittest.TestCase):
    def test_workbuddy_package_runs_from_scout_root(self):
        import os
        import subprocess
        import tempfile
        from pathlib import Path

        root = Path(__file__).resolve().parents[1]
        skill = (root / "skills/scout-official-research/SKILL.md").read_text()
        self.assertIn('PYTHONPATH="$PWD" python3 "$SKILL_DIR/scripts/official_research.py"', skill)
        with tempfile.TemporaryDirectory() as tmp:
            import sys
            import shutil
            script = Path(tmp) / "scripts/official_research.py"
            script.parent.mkdir()
            shutil.copyfile(root / "scripts/ops/official_research.py", script)
            result = subprocess.run([sys.executable, "-B", str(script), "--help"], cwd=root,
                                    env={**os.environ, "PYTHONPATH": str(root)},
                                    capture_output=True, text=True, check=True)
            self.assertIn("--source", result.stdout)

    def test_skill_documents_actual_command_and_clip_dependency(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        skill = (root / "skills/scout-official-research/SKILL.md").read_text()
        self.assertTrue(skill.startswith("---\nname: scout-official-research\ndescription:"))
        for term in [*research.GROUPS, "-m scripts.ops.official_research", "scout-clip",
                     "check-url", "--html-file", "--summary", "errors", "--vault", "--db"]:
            self.assertIn(term, skill)

    def test_google_outbound_and_rejected_link_do_not_hide_later_posts(self):
        urls = ["https://developers.googleblog.com/en/post/", "https://example.org/external",
                "https://deepmind.google/blog/later/"]
        report = research.collect({"blog": lambda: urls}, lambda u: False)
        self.assertEqual([r["url"] for r in report["missing"]], urls[::2])
        self.assertTrue(report["errors"])

    def test_queue_clip_then_rerun_skips_only_existing_files(self):
        import io
        import tempfile
        from contextlib import redirect_stdout
        from pathlib import Path
        from unittest.mock import patch
        from core.cli import main as cli

        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            root = Path(tmp)
            options = ["--vault", tmp, "--db", str(root / "test.db")]
            queue = root / "queue.json"
            url = "https://openai.com/index/example/"
            def discover():
                with patch.object(research, "sources", return_value={"openai": lambda: [url, url]}):
                    self.assertEqual(research.main(options + ["--output", str(queue)]), 0)
                result = json.loads(queue.read_text())
                queue.unlink()
                return result
            self.assertEqual(discover()["missing"][0]["url"], url)
            html = root / "page.html"
            html.write_text("<article><h1>研究示例</h1><p>" + "实验发现本文的读取方法可以复现。" * 12 + "</p></article>")
            self.assertEqual(cli(options + ["--log-dir", str(root / "logs"), "clip", url,
                                            "--html-file", str(html), "--summary", "实验可复现。"]), 0)
            self.assertEqual(discover()["missing"], [])
            article, = root.rglob("*.md")
            self.assertIn("实验可复现", article.read_text())
            article.unlink()
            self.assertEqual(len(discover()["missing"]), 1)

    def test_partial_report_and_dedup_invariants(self):
        from itertools import permutations
        links = ["https://openai.com/index/a/", "https://openai.com/index/a?utm_source=x",
                 "https://openai.com/index/b"]
        for order in permutations(links):
            report = research.collect({"one": lambda: order, "two": lambda: order,
                                       "bad": lambda: ["https://example.org/x"]}, lambda u: False)
            self.assertEqual(len(report["missing"]), 2)
            self.assertEqual(list(report["errors"]), ["bad"])
            self.assertTrue(all(r["sources"] == ["one", "two"] for r in report["missing"]))

    def test_lookup_failure_is_never_queued(self):
        def broken(url):
            raise OSError("index unavailable")
        report = research.collect({"source": lambda: ["https://openai.com/index/a/"]}, broken)
        self.assertTrue(report["errors"])
        self.assertEqual(report["missing"], [])

    def test_source_selection(self):
        self.assertEqual(len(research.sources(["anthropic"], None)), 9)
        self.assertEqual(len(research.sources(["deepmind", "gemini"], None)), 5)

    def test_broken_claude_sitemap_does_not_stop_research(self):
        name = "anthropic/claude-dev"
        reader = research.sources(["anthropic"], lambda url: "<urlset>")[name]
        report = research.collect({name: reader, "other": lambda: ["https://openai.com/index/a"]},
                                  lambda url: False)
        self.assertEqual(list(report["errors"]), [name])
        self.assertEqual(report["unique"], 1)

    def test_claude_blog_in_anthropic(self):
        from itertools import permutations
        name = "anthropic/claude-dev"
        article = "https://claude.dev/blog/rethinking-claude-code-best-practices/"
        for order in permutations([article, article, "https://claude.dev/terminal/",
                                   "https://openai.com/blog/example/", "https://claude.dev/blog/"]):
            entries = "".join(f"<url><loc>{url}</loc></url>" for url in order)
            xml = f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{entries}</urlset>'
            fetch = {"https://claude.dev/sitemap.xml": xml}.__getitem__
            reader = research.sources(["anthropic"], fetch)[name]
            report = research.collect({name: reader}, lambda url: False)
            self.assertEqual(report["errors"], {})
            self.assertEqual(report["missing"], [{"url": article, "sources": [name]}])

    def test_deepmind_pagination_ignores_footer_and_follows_outbound_cards(self):
        def fetch(url):
            last = url.endswith("/2/")
            link = "/blog/end/" if last else "https://blog.google/post/"
            nxt = "#" if last else "/blog/page/2/"
            return (f'<main><a href="{link}" class=card__overlay-link></a>'
                    f'<a aria-label="Next page" href="{nxt}"></a></main><a href="/blog/footer/">')
        self.assertEqual(list(research.deepmind(fetch, "blog")), [
            "https://blog.google/post/", "https://deepmind.google/blog/end/"])
        with self.assertRaises(ValueError):
            list(research.deepmind(lambda u: fetch("first"), "blog"))

    def test_gemini_cursor_and_cards(self):
        def fetch(url):
            if "/api/" not in url:
                return '<uni-latest-news-feed tag-slugs=\'[{"slug":"topic"}]\'>'
            last = "cursor=2" in url
            return json.dumps({"meta": {"total_count": 2}, "next_page": None if last else "/api/v2/latest?cursor=2",
                               "results": [{"url": "/b/" if last else "/a/"}]})
        self.assertEqual(list(research.gemini(fetch, "models")),
                         ["https://blog.google/a/", "https://blog.google/b/"])
        self.assertEqual(list(research.deepmind(lambda u: "<main><a href=/models/model-cards/gemini-a/></main>",
                                                "models/model-cards")),
                         ["https://deepmind.google/models/model-cards/gemini-a/"])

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
