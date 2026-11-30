import unittest
from timeparse.duration import parse_duration


class HiddenDuration(unittest.TestCase):
    def test_forms(self):
        self.assertEqual(parse_duration("2h"), 7200)
        self.assertEqual(parse_duration("90s"), 90)
        self.assertEqual(parse_duration("1h2m3s"), 3723)
        self.assertEqual(parse_duration("0m"), 0)

    def test_invalid(self):
        for bad in ["", "5x", "m", "1m2h", "h1", "1h 2m", "-1h"]:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    parse_duration(bad)
