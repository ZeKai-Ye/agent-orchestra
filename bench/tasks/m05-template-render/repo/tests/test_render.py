import unittest
from tmpl import render


class RenderTest(unittest.TestCase):
    def test_simple(self):
        self.assertEqual(render("Hi {name}", {"name": "Ann"}), "Hi Ann")

    def test_missing(self):
        with self.assertRaises(KeyError):
            render("Hi {name}", {})
