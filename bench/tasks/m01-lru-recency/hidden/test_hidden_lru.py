import unittest
from cachekit import LRUCache


class HiddenLRU(unittest.TestCase):
    def test_overwrite_is_use(self):
        cache = LRUCache(2)
        cache.put("a", 1)
        cache.put("b", 2)
        cache.put("a", 10)
        cache.put("c", 3)
        self.assertEqual(cache.get("a"), 10)
        self.assertIsNone(cache.get("b"))
        self.assertEqual(len(cache), 2)

    def test_contains_is_not_use(self):
        cache = LRUCache(2)
        cache.put("a", 1)
        cache.put("b", 2)
        self.assertIn("a", cache)
        cache.put("c", 3)
        self.assertNotIn("a", cache)
        self.assertIn("b", cache)

    def test_default(self):
        cache = LRUCache(1)
        self.assertEqual(cache.get("x", 7), 7)

    def test_capacity_one(self):
        cache = LRUCache(1)
        cache.put("a", 1)
        cache.put("b", 2)
        self.assertEqual(len(cache), 1)
        self.assertEqual(cache.get("b"), 2)

    def test_bad_capacity(self):
        for bad in (0, -1):
            with self.assertRaises(ValueError):
                LRUCache(bad)

    def test_falsy_values(self):
        cache = LRUCache(2)
        cache.put("a", 0)
        cache.put("b", None)
        cache.get("a")
        cache.put("c", 1)
        self.assertEqual(cache.get("a", "miss"), 0)
