import unittest
from textkit.slug import slugify


class SlugTest(unittest.TestCase):
    def test_basic(self):
        self.assertEqual(slugify("Hello World"), "hello-world")

    def test_accent(self):
        self.assertEqual(slugify("Café au lait"), "cafe-au-lait")
