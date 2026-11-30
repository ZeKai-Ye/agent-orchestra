import random
import time
import unittest
from linediff import diff, unified


def lcs_len(a, b):
    prev = [0] * (len(b) + 1)
    for x in a:
        cur = [0]
        for j, y in enumerate(b):
            cur.append(prev[j] + 1 if x == y else max(prev[j + 1], cur[j]))
        prev = cur
    return prev[-1]


def check(case, a, b):
    script = diff(a, b)
    case.assertEqual([l for op, l in script if op in "=-"], a)
    case.assertEqual([l for op, l in script if op in "=+"], b)
    case.assertEqual(sum(1 for op, _ in script if op == "="), lcs_len(a, b))
    for i in range(len(script) - 1):
        case.assertFalse(script[i][0] == "+" and script[i + 1][0] == "-", "insert before delete")
    return script


class HiddenDiff(unittest.TestCase):
    def test_random_small(self):
        rng = random.Random(7)
        for _ in range(200):
            a = [rng.choice("abcd") for _ in range(rng.randint(0, 12))]
            b = [rng.choice("abcd") for _ in range(rng.randint(0, 12))]
            check(self, a, b)

    def test_empty(self):
        self.assertEqual(diff([], []), [])
        self.assertEqual(diff([], ["x"]), [("+", "x")])
        self.assertEqual(diff(["x"], []), [("-", "x")])

    def test_unified(self):
        self.assertEqual(unified(["a", "b"], ["a", "c"]), [" a", "-b", "+c"])

    def test_large(self):
        rng = random.Random(1)
        a = [f"line {i} {rng.random():.6f}" for i in range(2000)]
        b = list(a)
        for _ in range(150):
            b[rng.randrange(len(b))] = f"changed {rng.random()}"
        for _ in range(50):
            b.insert(rng.randrange(len(b)), "inserted")
        started = time.perf_counter()
        script = diff(a, b)
        elapsed = time.perf_counter() - started
        self.assertEqual([l for op, l in script if op in "=-"], a)
        self.assertEqual([l for op, l in script if op in "=+"], b)
        self.assertGreaterEqual(sum(1 for op, _ in script if op == "="), 2000 - 150)
        self.assertLess(elapsed, 2.0)
