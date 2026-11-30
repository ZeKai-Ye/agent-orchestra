import unittest
from directory.api import Api
from directory.client import iter_all
from directory.db import Table


class HiddenPaging(unittest.TestCase):
    def test_sizes(self):
        for size in (0, 1, 2, 3, 5, 6, 9, 10):
            for per_page in (1, 3, 5):
                with self.subTest(size=size, per_page=per_page):
                    api = Api(Table(range(size)))
                    self.assertEqual(list(iter_all(api, per_page)), list(range(size)))
                    pages = -(-size // per_page)
                    self.assertLessEqual(len(api.calls), max(1, pages) + 1)
                    self.assertEqual(api.calls[0], 1)

    def test_next(self):
        api = Api(Table(range(6)))
        self.assertEqual(api.list_users(1, 3)["next"], 2)
        self.assertIsNone(api.list_users(2, 3)["next"])
        self.assertEqual(api.list_users(2, 3)["items"], [3, 4, 5])
        self.assertEqual(api.list_users(3, 3), {"items": [], "next": None})

    def test_invalid(self):
        api = Api(Table(range(3)))
        for page, per_page in ((0, 3), (-1, 3), (1, 0)):
            with self.subTest(page=page, per_page=per_page):
                with self.assertRaises(ValueError):
                    api.list_users(page, per_page)
