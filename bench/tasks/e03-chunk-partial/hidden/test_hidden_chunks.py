import unittest
from listkit import chunked


class HiddenChunks(unittest.TestCase):
    def test_bigger_than_input(self):
        self.assertEqual(chunked([1, 2], 5), [[1, 2]])

    def test_empty(self):
        self.assertEqual(chunked([], 3), [])

    def test_generator(self):
        self.assertEqual(chunked((x for x in range(5)), 3), [[0, 1, 2], [3, 4]])

    def test_bad_size(self):
        for size in (0, -1):
            with self.assertRaises(ValueError):
                chunked([1], size)
