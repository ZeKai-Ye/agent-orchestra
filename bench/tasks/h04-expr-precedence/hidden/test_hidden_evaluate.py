import unittest
from calc import evaluate


class HiddenEval(unittest.TestCase):
    def test_cases(self):
        cases = {
            "(2 + 3) * 4": 20, "10 - 4 - 3": 3, "2 * (3 + (4 - 1))": 12, "-3 + 5": 2,
            "-(2 + 3)": -5, "--2": 2, "+4": 4, "2 ** 3 ** 2": 512, "-2 ** 2": -4,
            "(-2) ** 2": 4, "8 / 2 / 2": 2.0, "1 / 4": 0.25, ".5 * 4": 2.0, "3*-2": -6,
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                result = evaluate(text)
                self.assertEqual(result, expected)
                self.assertIs(type(result), type(expected))

    def test_zero(self):
        with self.assertRaises(ZeroDivisionError):
            evaluate("1 / (2 - 2)")

    def test_syntax(self):
        for bad in ["", "1 +", "(1 + 2", "1 + 2)", "2 3", "1 ** ", "abc", "1..2", "()"]:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    evaluate(bad)
