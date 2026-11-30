import unittest
from stats import median


class HiddenMedian(unittest.TestCase):
    def test_even(self):
        self.assertEqual(median([1, 2, 3, 4]), 2.5)
        self.assertEqual(median([4, 1, 3, 2]), 2.5)

    def test_no_mutation(self):
        data = [3, 1, 2]
        median(data)
        self.assertEqual(data, [3, 1, 2])

    def test_empty(self):
        with self.assertRaises(ValueError):
            median([])

    def test_tuple_and_floats(self):
        self.assertAlmostEqual(median((0.5, 0.1, 0.3)), 0.3)
