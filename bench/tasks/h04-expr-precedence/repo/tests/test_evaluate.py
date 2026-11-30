import unittest
from calc import evaluate


class EvalTest(unittest.TestCase):
    def test_left_to_right(self):
        self.assertEqual(evaluate("1 + 2 + 3"), 6)

    def test_precedence(self):
        self.assertEqual(evaluate("2 + 3 * 4"), 14)
