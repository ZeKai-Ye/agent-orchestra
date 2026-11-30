import unittest
from semverlite import compare

ORDER = [
    "1.0.0-alpha", "1.0.0-alpha.1", "1.0.0-alpha.beta", "1.0.0-beta",
    "1.0.0-beta.2", "1.0.0-beta.11", "1.0.0-rc.1", "1.0.0",
]


class HiddenCompare(unittest.TestCase):
    def test_spec_order(self):
        for i, left in enumerate(ORDER):
            for j, right in enumerate(ORDER):
                with self.subTest(left=left, right=right):
                    self.assertEqual(compare(left, right), (i > j) - (i < j))

    def test_build_ignored(self):
        self.assertEqual(compare("1.0.0+build.1", "1.0.0+build.2"), 0)
        self.assertEqual(compare("1.0.0-rc.1+x", "1.0.0-rc.1"), 0)

    def test_malformed(self):
        for bad in ["1.0", "1.0.0.0", "a.b.c", "", "1.0.0-"]:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    compare(bad, "1.0.0")
