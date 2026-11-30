import unittest
from csvlite.row import split_row


class RowTest(unittest.TestCase):
    def test_plain(self):
        self.assertEqual(split_row("a,b,c"), ["a", "b", "c"])

    def test_quoted_comma(self):
        self.assertEqual(split_row('a,"b,c",d'), ["a", "b,c", "d"])
