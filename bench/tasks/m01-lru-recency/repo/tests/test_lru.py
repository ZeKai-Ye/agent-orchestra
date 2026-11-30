import unittest
from cachekit import LRUCache


class LRUTest(unittest.TestCase):
    def test_capacity(self):
        cache = LRUCache(2)
        for key in "abc":
            cache.put(key, key.upper())
        self.assertEqual(len(cache), 2)
        self.assertIsNone(cache.get("a"))

    def test_get_protects(self):
        cache = LRUCache(2)
        cache.put("a", 1)
        cache.put("b", 2)
        cache.get("a")
        cache.put("c", 3)
        self.assertEqual(cache.get("a"), 1)
        self.assertIsNone(cache.get("b"))
