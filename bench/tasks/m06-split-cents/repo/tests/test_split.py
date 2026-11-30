import unittest
from money import split


class SplitTest(unittest.TestCase):
    def test_even(self):
        self.assertEqual(split(100, 4), [25, 25, 25, 25])

    def test_remainder(self):
        self.assertEqual(sum(split(100, 3)), 100)
