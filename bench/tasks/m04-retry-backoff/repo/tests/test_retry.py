import unittest
from resilience import retry


class RetryTest(unittest.TestCase):
    def test_eventual_success(self):
        calls = []

        def flaky():
            calls.append(1)
            if len(calls) < 2:
                raise OSError("boom")
            return "ok"

        self.assertEqual(retry(flaky, attempts=3, sleep=lambda s: None), "ok")
        self.assertEqual(len(calls), 2)

    def test_delays_exist(self):
        from resilience.retry import delays
        self.assertEqual(delays(4, 1.0), [1.0, 2.0, 4.0])
