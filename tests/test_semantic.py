import unittest


class SemanticTest(unittest.TestCase):
    def test_format_needs_context(self):
        from core.facets import classify
        for title, summary, expected in [
            ("Deep Reinforcement Learning", "曾推出一种方法", None),
            ("量化也能 Vibe Coding，Skill 插件全解析", "量化研究", "教程"),
            ("Nano Banana 3 brings new image tools", "", "工具发布"),
        ]:
            names, _ = classify(title, summary, "", [])
            self.assertEqual(set(names) & {"研究", "工具发布", "教程"}, {expected} if expected else set())

    def test_margin_and_order(self):
        from core import facets
        self.assertTrue(hasattr(facets, "rank"))
        self.assertEqual(facets.rank({"甲": .7, "乙": .1}), ["甲"])
        self.assertEqual(facets.rank({"甲": .05}), [])
        self.assertEqual(facets.rank({"甲": .4, "乙": .39}), ["甲", "乙"])
