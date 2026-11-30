import unittest
from money import split


class HiddenSplit(unittest.TestCase):
    def test_order_and_spread(self):
        self.assertEqual(split(100, 3), [34, 33, 33])
        self.assertEqual(split(5, 3), [2, 2, 1])
        self.assertEqual(split(2, 5), [1, 1, 0, 0, 0])

    def test_types(self):
        for value in split(1001, 7):
            self.assertIsInstance(value, int)
        self.assertEqual(sum(split(10 ** 12 + 7, 9)), 10 ** 12 + 7)

    def test_negative(self):
        self.assertEqual(split(-5, 2), [-3, -2])
        self.assertEqual(sum(split(-100, 3)), -100)

    def test_invalid(self):
        for args in [(100, 0), (100, -1), (10.5, 2)]:
            with self.subTest(args=args):
                with self.assertRaises(ValueError):
                    split(*args)
