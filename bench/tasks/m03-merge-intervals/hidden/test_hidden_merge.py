import unittest
from spans import merge


class HiddenMerge(unittest.TestCase):
    def test_unsorted(self):
        self.assertEqual(merge([(5, 6), (1, 2), (2, 4)]), [(1, 4), (5, 6)])

    def test_contained(self):
        self.assertEqual(merge([(1, 10), (2, 3), (4, 5)]), [(1, 10)])

    def test_no_mutation(self):
        data = [(3, 4), (1, 2)]
        merge(data)
        self.assertEqual(data, [(3, 4), (1, 2)])

    def test_empty_and_point(self):
        self.assertEqual(merge([]), [])
        self.assertEqual(merge([(2, 2), (2, 2)]), [(2, 2)])

    def test_invalid(self):
        with self.assertRaises(ValueError):
            merge([(3, 1)])
