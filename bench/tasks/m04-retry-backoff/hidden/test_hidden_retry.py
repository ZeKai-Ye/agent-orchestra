import unittest
from resilience import retry
from resilience.retry import delays


class HiddenRetry(unittest.TestCase):
    def test_cap(self):
        self.assertEqual(delays(5, 1.0, factor=3.0, max_delay=5.0), [1.0, 3.0, 5.0, 5.0])
        self.assertEqual(delays(1, 1.0), [])

    def test_no_sleep_after_last(self):
        slept = []

        def always():
            raise ValueError("nope")

        with self.assertRaises(ValueError):
            retry(always, attempts=3, base=0.5, sleep=slept.append)
        self.assertEqual(slept, [0.5, 1.0])

    def test_last_exception_reraised(self):
        errors = iter([KeyError("first"), OSError("second")])

        def fn():
            raise next(errors)

        with self.assertRaises(OSError):
            retry(fn, attempts=2, sleep=lambda s: None)

    def test_retry_on_filter(self):
        calls = []

        def fn():
            calls.append(1)
            raise TypeError("fatal")

        with self.assertRaises(TypeError):
            retry(fn, attempts=5, retry_on=(OSError,), sleep=lambda s: None)
        self.assertEqual(len(calls), 1)

    def test_bad_attempts(self):
        with self.assertRaises(ValueError):
            retry(lambda: 1, attempts=0)
