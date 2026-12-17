import unittest


class SemanticTest(unittest.TestCase):
    def test_margin_and_order(self):
        from core import facets
        self.assertTrue(hasattr(facets, "rank"))
        self.assertEqual(facets.rank({"甲": .7, "乙": .1}), ["甲"])
        self.assertEqual(facets.rank({"甲": .05}), [])
        self.assertEqual(facets.rank({"甲": .4, "乙": .39}), ["甲", "乙"])
