import unittest
from appcfg.config import Settings, load
from appcfg.server import bind_address
from appcfg.worker import pool_size


class HiddenCfg(unittest.TestCase):
    def test_frozen(self):
        settings = load({})
        with self.assertRaises(Exception):
            settings.port = 1

    def test_types(self):
        settings = load({"APP_HOST": " 0.0.0.0 ", "APP_PORT": "9000", "APP_WORKERS": "4", "APP_DEBUG": "Yes"})
        self.assertEqual(settings, Settings(host="0.0.0.0", port=9000, workers=4, debug=True))
        self.assertEqual(bind_address(settings), "0.0.0.0:9000")

    def test_pool(self):
        self.assertEqual(pool_size(load({"APP_WORKERS": "5"})), 5)
        self.assertEqual(pool_size(load({"APP_WORKERS": "5", "APP_DEBUG": "on"})), 1)
        self.assertEqual(pool_size(load({"APP_DEBUG": "off"})), 2)

    def test_invalid(self):
        cases = [
            ({"APP_PORT": "0"}, "APP_PORT"),
            ({"APP_PORT": "70000"}, "APP_PORT"),
            ({"APP_PORT": "http"}, "APP_PORT"),
            ({"APP_WORKERS": "0"}, "APP_WORKERS"),
            ({"APP_DEBUG": "maybe"}, "APP_DEBUG"),
            ({"APP_COLOR": "red"}, "APP_COLOR"),
        ]
        for env, name in cases:
            with self.subTest(env=env):
                with self.assertRaises(ValueError) as caught:
                    load(env)
                self.assertIn(name, str(caught.exception))

    def test_non_app_keys_ignored(self):
        self.assertEqual(load({"PATH": "/bin"}), Settings())
