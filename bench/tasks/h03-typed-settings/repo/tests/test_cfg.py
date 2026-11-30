import unittest
from appcfg.config import Settings, load
from appcfg.server import bind_address


class CfgTest(unittest.TestCase):
    def test_defaults(self):
        settings = load({})
        self.assertIsInstance(settings, Settings)
        self.assertEqual(bind_address(settings), "127.0.0.1:8000")

    def test_strip(self):
        self.assertEqual(load({"APP_PORT": " 8080 "}).port, 8080)
