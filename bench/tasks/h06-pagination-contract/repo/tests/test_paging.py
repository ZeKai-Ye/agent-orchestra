import unittest
from directory.api import Api
from directory.client import iter_all
from directory.db import Table


class PagingTest(unittest.TestCase):
    def test_first_page(self):
        api = Api(Table(range(10)))
        self.assertEqual(api.list_users(1, 3)["items"], [0, 1, 2])

    def test_iter_all(self):
        api = Api(Table(range(7)))
        self.assertEqual(list(iter_all(api, 3)), list(range(7)))
