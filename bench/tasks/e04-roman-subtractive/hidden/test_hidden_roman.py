import unittest
from numerals.roman import to_roman


class HiddenRoman(unittest.TestCase):
    def test_known(self):
        cases = {9: "IX", 14: "XIV", 40: "XL", 90: "XC", 400: "CD", 944: "CMXLIV", 1994: "MCMXCIV", 3999: "MMMCMXCIX"}
        for number, expected in cases.items():
            with self.subTest(number=number):
                self.assertEqual(to_roman(number), expected)

    def test_range(self):
        for bad in (0, -5, 4000, 2.5):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    to_roman(bad)
