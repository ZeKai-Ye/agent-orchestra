import unittest
from textkit.slug import slugify


class HiddenSlug(unittest.TestCase):
    def test_accents(self):
        self.assertEqual(slugify("Crème Brûlée"), "creme-brulee")
        self.assertEqual(slugify("Ångström"), "angstrom")

    def test_edges(self):
        self.assertEqual(slugify("  --Hello,   World!--  "), "hello-world")
        self.assertEqual(slugify("!!!"), "")
        self.assertEqual(slugify(""), "")

    def test_digits_kept(self):
        self.assertEqual(slugify("Top 10 Tips"), "top-10-tips")
