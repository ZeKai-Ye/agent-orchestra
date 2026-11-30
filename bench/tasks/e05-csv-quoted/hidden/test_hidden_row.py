import unittest
from csvlite.row import split_row


class HiddenRow(unittest.TestCase):
    def test_escaped_quote(self):
        self.assertEqual(split_row('"say ""hi""",x'), ['say "hi"', "x"])

    def test_empty_fields(self):
        self.assertEqual(split_row("a,,b"), ["a", "", "b"])
        self.assertEqual(split_row(",a,"), ["", "a", ""])
        self.assertEqual(split_row(""), [""])
        self.assertEqual(split_row('""'), [""])

    def test_quoted_empty_and_comma_only(self):
        self.assertEqual(split_row('"",","'), ["", ","])
