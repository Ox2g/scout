"""Tests for the WeChat built-in browser link extractor (scripts/ops/wechat_article_links.py)."""

import gzip
import io
import json
import os
import sqlite3
import struct
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from itertools import permutations
from pathlib import Path

from scripts.ops.wechat_article_links import (
    ArticleLink,
    canonical_url,
    collect,
    discover_profiles,
    filter_by_tab_labels,
    format_markdown,
    main,
)

LONG_A = (
    "https://mp.weixin.qq.com/s?__biz=MzA0MDAwMDAwMA==&mid=2650000001&idx=1"
    "&sn=aaa111&scene=334&ascene=7&devicetype=UnifiedPCMac&key=zzz"
)
LONG_A_OTHER = (
    "https://mp.weixin.qq.com/s?__biz=MzA0MDAwMDAwMA==&mid=2650000001&idx=1"
    "&sn=aaa111&chksm=deadbeef"
)
LONG_B = "https://mp.weixin.qq.com/s?__biz=MzA1&mid=2650000002&idx=2&sn=bbb222"
SHORT_C = "https://mp.weixin.qq.com/s/AbCdEf123456"


def _touch(path: Path, payload: bytes, age_seconds: float, body: bytes = b"") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    key = b"1/0/" + payload
    path.write_bytes(struct.pack("<QIIII", 0xFCFB6D1BA7725C30, 5, len(key), 0, 0) + key + body)
    stamp = time.time() - age_seconds
    os.utime(path, (stamp, stamp))


def _share_db(profile: Path, rows: list[tuple[str, str, str, dict]]) -> None:
    profile.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(profile / "Share Data")
    conn.execute(
        "CREATE TABLE share_data_table ( id INTEGER PRIMARY KEY, url TEXT, real_url TEXT,"
        " author TEXT, share_data BLOB, enable_menu_item INTEGER NOT NULL DEFAULT 0)"
    )
    for url, real_url, author, payload in rows:
        conn.execute(
            "INSERT INTO share_data_table (url, real_url, author, share_data) VALUES (?,?,?,?)",
            (url, real_url, author, json.dumps(payload, ensure_ascii=False).encode()),
        )
    conn.commit()
    conn.close()


def _link(title: str, account: str, order: int) -> ArticleLink:
    return ArticleLink(
        canonical_url=f"https://mp.weixin.qq.com/s/test{order}",
        short_url="",
        title=title,
        account=account,
        first_seen=float(order),
        last_seen=float(order),
    )


def _profile(root: Path, name: str = "multitab_demo") -> Path:
    profile = root / name
    (profile / "Cache" / "Cache_Data").mkdir(parents=True, exist_ok=True)
    return profile


class TestCanonicalUrl(unittest.TestCase):
    def test_validate_identity_and_ignore_parameter_order(self) -> None:
        base = "https://mp.weixin.qq.com/s?"
        for params in permutations(["__biz=A%3D%3D", "mid=1", "idx=2", "sn=abc", "key=ignore"]):
            self.assertEqual(canonical_url(base + "&".join(params)), base + "__biz=A==&mid=1&idx=2&sn=abc")
        for tail in ("", "&sn=abc%26key%3Dother", "&sn=a&sn=b", "&sn=x&idx=hello"):
            self.assertIsNone(canonical_url(base + "__biz=A&mid=1" + tail))
        self.assertEqual(canonical_url(SHORT_C + "?scene=2"), SHORT_C)

    def test_tracking_parameters_collapse_to_stable_article_key(self) -> None:
        self.assertEqual(canonical_url(LONG_A), canonical_url(LONG_A_OTHER))
        canonical = canonical_url(LONG_A)
        self.assertEqual(
            canonical,
            "https://mp.weixin.qq.com/s?__biz=MzA0MDAwMDAwMA==&mid=2650000001&idx=1&sn=aaa111",
        )

    def test_short_link_is_kept_and_non_article_urls_are_rejected(self) -> None:
        self.assertEqual(canonical_url(SHORT_C), SHORT_C)
        self.assertIsNone(canonical_url("https://mp.weixin.qq.com/mp/profile_ext?action=home"))
        self.assertIsNone(canonical_url("https://example.org/s?__biz=a&mid=1&sn=b"))


class TestCollect(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_only_article_request_keys_are_eligible(self) -> None:
        profile = _profile(self.root)
        cache = profile / "Cache" / "Cache_Data"
        _touch(cache / "ref_0", b"https://example.org/", 1, b'"' + LONG_A.encode() + b'"')
        _touch(cache / "nested_0", b"https://example.org/?next=" + LONG_B.encode(), 1)
        _touch(cache / "real_0", SHORT_C.encode(), 2, b'"' + LONG_B.encode() + b'"')
        (cache / "broken_0").write_bytes(b"invalid " + LONG_A.encode())
        self.assertEqual([link.canonical_url for link in collect(self.root, 0)], [SHORT_C])

    def test_cli_requires_usable_labels_before_scanning(self) -> None:
        profile = _profile(self.root)
        _touch(profile / "Cache" / "Cache_Data" / "real_0", SHORT_C.encode(), 1)
        labels = self.root / "labels"
        labels.write_text("\n  \n", encoding="utf-8")
        for args in ([], ["--tab-titles-file", str(labels)], ["--tab-titles", "…"]):
            with self.subTest(args=args), redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()):
                self.assertEqual(main(["--profiles-root", str(self.root), *args]), 2)
                self.assertEqual(out.getvalue(), "")

    def test_reports_separate_tab_evidence_from_actionable_urls(self) -> None:
        profile = _profile(self.root)
        cache = profile / "Cache" / "Cache_Data"
        _touch(cache / "one_0", LONG_A.encode(), 1)
        _touch(cache / "two_0", LONG_B.encode(), 3)
        _share_db(profile, [(SHORT_C, LONG_A, "作者", {"title":"基于甲"}),
                            (LONG_B, LONG_B, "作者", {"title":"基于乙"})])
        args = ["--profiles-root", str(self.root)]
        for name in ["基于…", "基于甲", "缺失…", "基于甲"]:
            args.extend(["--tab-titles", name])
        def run(fmt):
            with redirect_stdout(io.StringIO()) as output, redirect_stderr(io.StringIO()):
                self.assertEqual(main([*args, "--format", fmt]), 0)
                return output.getvalue()
        self.assertEqual([x["url"] for x in json.loads(run("json"))], [canonical_url(LONG_A)])
        md = run("md")
        for value in ("歧义", "未匹配", "重复 #2", "基于乙", SHORT_C):
            self.assertIn(value, md)
        report = json.loads(run("report"))
        self.assertEqual(report["confirmed"], json.loads(run("json")))
        self.assertEqual([r["status"] for r in report["tabs"]], ["ambiguous", "confirmed", "missing", "confirmed"])
        self.assertEqual(report["tabs"][3]["duplicate_of"], 2)
        self.assertEqual(len(report["tabs"][0]["candidates"]), 2)

    def test_only_recent_entries_are_used_and_duplicates_merge(self) -> None:
        profile = _profile(self.root)
        cache = profile / "Cache" / "Cache_Data"
        _touch(cache / "new1_0", LONG_A.encode(), age_seconds=60)
        _touch(cache / "new2_0", LONG_A_OTHER.encode(), age_seconds=120)
        _touch(cache / "new3_0", LONG_B.encode(), age_seconds=30)
        _touch(cache / "old_0", SHORT_C.encode(), age_seconds=30 * 86400)

        links = collect(self.root, since_ts=time.time() - 600)

        self.assertEqual(len(links), 2)
        self.assertEqual([link.canonical_url for link in links], [canonical_url(LONG_B), canonical_url(LONG_A)])
        self.assertLess(links[1].first_seen, links[1].last_seen)

    def test_share_metadata_supplies_title_and_account(self) -> None:
        profile = _profile(self.root)
        _touch(profile / "Cache" / "Cache_Data" / "a_0", LONG_A.encode(), age_seconds=10)
        _share_db(
            profile,
            [(  "https://mp.weixin.qq.com/s/ShortA",
                LONG_A_OTHER,
                "智猩猩AI",
                {"title": "3万星清华开放式多Agent交互课堂", "brandName": "智猩猩AI"},
            )],
        )

        links = collect(self.root, since_ts=time.time() - 600)

        self.assertEqual(len(links), 1)
        self.assertEqual(links[0].title, "3万星清华开放式多Agent交互课堂")
        self.assertEqual(links[0].account, "智猩猩AI")
        self.assertEqual(links[0].short_url, "https://mp.weixin.qq.com/s/ShortA")

    def test_short_link_article_matches_share_row_by_url(self) -> None:
        profile = _profile(self.root)
        _touch(profile / "Cache" / "Cache_Data" / "c_0", SHORT_C.encode(), age_seconds=10)
        _share_db(profile, [(SHORT_C, SHORT_C, "Datawhale", {"title": "具身智能教程", "brandName": "Datawhale"})])

        links = collect(self.root, since_ts=time.time() - 600)

        self.assertEqual(len(links), 1)
        self.assertEqual(links[0].title, "具身智能教程")

    def test_share_aliases_merge_even_when_short_link_was_loaded_last(self) -> None:
        profile = _profile(self.root)
        cache = profile / "Cache" / "Cache_Data"
        _touch(cache / "a_0", LONG_A.encode(), 5)
        _touch(cache / "b_0", SHORT_C.encode(), 1)
        _share_db(profile, [(SHORT_C + "?scene=2", LONG_A_OTHER, "作者", {"title": "文章"})])
        links = collect(self.root, 0)
        self.assertEqual([(l.canonical_url, l.short_url) for l in links], [(canonical_url(LONG_A), SHORT_C)])
        self.assertLess(links[0].first_seen, links[0].last_seen)

    def test_partial_share_rows_cannot_hide_a_known_alias(self) -> None:
        profile = _profile(self.root)
        cache = profile / "Cache" / "Cache_Data"
        _touch(cache / "long_0", LONG_A.encode(), 3)
        _touch(cache / "short_0", SHORT_C.encode(), 2)
        _share_db(profile, [(SHORT_C, SHORT_C, "作者", {"title":"标题"}),
                            (LONG_A, LONG_A, "作者", {"title":"标题"}),
                            (SHORT_C, LONG_A, "作者", {"title":"标题"})])
        self.assertEqual([(link.canonical_url, link.short_url) for link in collect(self.root, 0)],
                         [(canonical_url(LONG_A), SHORT_C)])

    def test_two_different_long_urls_cannot_be_share_aliases(self) -> None:
        profile = _profile(self.root)
        _touch(profile / "Cache" / "Cache_Data" / "one_0", LONG_B.encode(), 1)
        _share_db(profile, [(LONG_B, LONG_A, "作者", {"title":"未经核对"})])
        self.assertEqual([(link.canonical_url, link.title) for link in collect(self.root, 0)], [(LONG_B, "")])

    def test_conflicting_share_mapping_cannot_identify_a_short_request(self) -> None:
        profile = _profile(self.root)
        _touch(profile / "Cache" / "Cache_Data" / "one_0", SHORT_C.encode(), 1)
        _share_db(profile, [(SHORT_C, LONG_A, "作者", {"title":"甲"}),
                            (SHORT_C, LONG_B, "作者", {"title":"乙"})])
        self.assertFalse(any(link.title for link in collect(self.root, 0)))

    def test_without_share_data_title_stays_empty(self) -> None:
        profile = _profile(self.root)
        _touch(profile / "Cache" / "Cache_Data" / "b_0", LONG_B.encode(), age_seconds=10)

        links = collect(self.root, since_ts=time.time() - 600)

        self.assertEqual(len(links), 1)
        self.assertEqual(links[0].title, "")
        self.assertEqual(links[0].short_url, "")

    def test_verified_gzip_head_supplies_missing_title_only_for_its_own_request(self) -> None:
        profile = _profile(self.root)
        cache = profile / "Cache" / "Cache_Data"
        head = f'<head><meta property="og:title" content="A &amp; B"><meta property="og:url" content="{LONG_A_OTHER}"></head>'
        _touch(cache / "one_0", LONG_A.encode(), 3, gzip.compress(head.encode()))
        _touch(cache / "two_0", LONG_B.encode(), 2, head.encode())
        _share_db(profile, [(LONG_B, LONG_B, "作者", {"title":"另一篇"})])
        self.assertEqual([link.title for link in collect(self.root, 0)], ["A & B"])

    def test_conflicting_title_is_not_a_confirmed_article(self) -> None:
        profile = _profile(self.root)
        body = f'<head><meta property="og:title" content="不同"><meta property="og:url" content="{LONG_A}"></head>'
        _touch(profile / "Cache" / "Cache_Data" / "one_0", LONG_A.encode(), 1, body.encode())
        _share_db(profile, [(SHORT_C, LONG_A, "作者", {"title": "原题"})])
        self.assertEqual(collect(self.root, 0), [])

    def test_profile_data_is_left_untouched(self) -> None:
        profile = _profile(self.root)
        _touch(profile / "Cache" / "Cache_Data" / "a_0", LONG_A.encode(), age_seconds=10)
        _share_db(profile, [(SHORT_C, SHORT_C, "x", {"title": "t"})])
        before = sorted(p.name for p in profile.rglob("*"))

        collect(self.root, since_ts=time.time() - 600)

        self.assertEqual(sorted(p.name for p in profile.rglob("*")), before)

    def test_discover_profiles_skips_directories_without_cache(self) -> None:
        _profile(self.root, "multitab_one")
        (self.root / "webview_two").mkdir()
        (self.root / "multitab_empty").mkdir()

        names = [path.name for path in discover_profiles(self.root)]

        self.assertEqual(names, ["multitab_one"])


class TestMarkdown(unittest.TestCase):
    def test_markdown_lists_account_title_and_link(self) -> None:
        link = ArticleLink(
            canonical_url=LONG_A,
            short_url="https://mp.weixin.qq.com/s/ShortA",
            title="标题|带竖线",
            account="智猩猩AI",
            first_seen=time.time(),
            last_seen=time.time(),
        )
        text = format_markdown([link])
        self.assertIn("智猩猩AI", text)
        self.assertIn("标题\\|带竖线", text)
        self.assertIn(LONG_A, text)


class TestTabFilter(unittest.TestCase):
    """Only articles that are still visible in the browser tab strip may be collected."""

    def test_articles_matching_visible_tabs_survive_and_closed_tabs_are_dropped(self) -> None:
        links = [
            _link("淘宝闪购本体平台：让人与 AI Agent 共用一份实时可信的业务知识", "阿里技术", 5),
            _link("如何为 RCA Agent 构建高质量评测集？——来自真实故障的实践与取舍", "阿里技术", 4),
            _link("成年人学钢琴：每天必练基本功 + 极简练法", "琴音观心", 3),
            _link("Anthropic新作：挖出了AI Teams落地的最大瓶颈", "PaperAgent", 2),
            _link("Anthropic聊Agent记忆:记忆靠“做梦整理“", "ChallengeHub", 1),
        ]

        report = filter_by_tab_labels(links, ["淘宝…", "如何…", "Anth…", "Anth…"])
        self.assertEqual(report.confirmed, links[:2])
        self.assertEqual([tab.status for tab in report.tabs], ["confirmed", "confirmed", "ambiguous", "ambiguous"])
        self.assertEqual(report.dropped, [links[2]])

    def test_tab_without_cached_article_is_reported(self) -> None:
        link = _link("首个成体系的具身智能中文教程开源了！", "Datawhale", 1)

        report = filter_by_tab_labels([link], ["首个…", "基于…"])
        self.assertEqual(report.confirmed, [link])
        self.assertEqual(report.tabs[1].status, "missing")
        self.assertEqual(report.dropped, [])

    def test_single_character_tab_label_still_matches(self) -> None:
        link = _link("“笑死，谷歌亲自教你怎么蒸馏 Gemini”", "InfoQ", 1)

        self.assertEqual(filter_by_tab_labels([link], ["笑…"]).confirmed, [link])

    def test_ambiguous_prefix_never_authorizes_a_candidate_even_for_repeated_tabs(self) -> None:
        links = [
            _link("基于本体的AI数据研发落地：淘宝行业经营分析实战", "大淘宝技术", 2),
            _link("基于 LLM Wiki、OKF 与 Git 的Agent知识库", "千问AI平台", 1),
        ]

        for count in (1, 2, 3):
            report = filter_by_tab_labels(links, ["基于…"] * count)
            self.assertEqual(report.confirmed, [])
            self.assertEqual([tab.status for tab in report.tabs], ["ambiguous"] * count)
            self.assertCountEqual(report.tabs[0].candidates, links)

    def test_cache_order_cannot_change_tab_order_or_repeat_mapping(self) -> None:
        a, b, c = [_link(title, "作者", i) for i, title in enumerate(["完整标题", "完整标题续", "其他文章"])]
        for order in permutations([a, b, c]):
            report = filter_by_tab_labels(list(order), ["其…", "完整标题", "其他文章", "完整…"])
            self.assertEqual(report.confirmed, [c, a])
            self.assertEqual([tab.duplicate_of for tab in report.tabs], [None, None, 1, None])
            self.assertEqual(report.tabs[3].status, "ambiguous")


if __name__ == "__main__":
    unittest.main()
