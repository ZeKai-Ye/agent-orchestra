import unittest
from types import SimpleNamespace
from tmpl import render


class HiddenRender(unittest.TestCase):
    def test_escape(self):
        self.assertEqual(render("{{literal}} {x}", {"x": 1}), "{literal} 1")

    def test_dotted(self):
        self.assertEqual(render("{user.name}", {"user": {"name": "Bo"}}), "Bo")
        self.assertEqual(render("{user.name}", {"user": SimpleNamespace(name="Cy")}), "Cy")

    def test_missing_names_key(self):
        with self.assertRaises(KeyError) as caught:
            render("{user.email}", {"user": {"name": "Bo"}})
        self.assertIn("email", str(caught.exception))

    def test_no_format_spec(self):
        with self.assertRaises((ValueError, KeyError)):
            render("{x!r}", {"x": 1})

    def test_unbalanced(self):
        for bad in ["{x", "x}", "{ {x}"]:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    render(bad, {"x": 1})

    def test_str_conversion(self):
        self.assertEqual(render("{n}/{f}", {"n": 3, "f": None}), "3/None")
