import unittest
from stats import median


class MedianTest(unittest.TestCase):
    def test_odd_sorted(self):
        self.assertEqual(median([1, 2, 3]), 2)

    def test_unsorted(self):
        self.assertEqual(median([3, 1, 2]), 2)
