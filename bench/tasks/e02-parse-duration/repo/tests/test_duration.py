import unittest
from timeparse.duration import parse_duration


class DurationTest(unittest.TestCase):
    def test_hours_minutes(self):
        self.assertEqual(parse_duration("1h30m"), 5400)

    def test_minutes_only(self):
        self.assertEqual(parse_duration("45m"), 2700)
