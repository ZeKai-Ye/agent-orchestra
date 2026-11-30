import unittest
from semverlite import compare


class CompareTest(unittest.TestCase):
    def test_core(self):
        self.assertEqual(compare("1.2.3", "1.10.0"), -1)
        self.assertEqual(compare("2.0.0", "2.0.0"), 0)

    def test_prerelease_lower(self):
        self.assertEqual(compare("1.0.0-alpha", "1.0.0"), -1)
