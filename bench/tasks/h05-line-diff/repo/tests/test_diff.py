import unittest
from linediff import diff


class DiffTest(unittest.TestCase):
    def test_identical(self):
        self.assertEqual(diff(["a", "b"], ["a", "b"]), [("=", "a"), ("=", "b")])

    def test_change(self):
        self.assertEqual(diff(["a", "b", "c"], ["a", "x", "c"]), [("=", "a"), ("-", "b"), ("+", "x"), ("=", "c")])
