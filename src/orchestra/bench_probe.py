"""Run one directory of hidden tests and print a single JSON line.

Started as a separate process by bench.py, with the delivered tree as cwd:

    python bench_probe.py <hidden_dir> <tree>

It lives in the package but imports nothing from it, so it behaves the same whatever
the delivered tree contains.
"""

from __future__ import annotations

import io
import json
import sys
import unittest


def main(argv: list[str]) -> int:
    hidden, tree = argv[1], argv[2]
    sys.path[:0] = [hidden, tree]
    stream = io.StringIO()
    try:
        suite = unittest.TestLoader().discover(start_dir=hidden, pattern="test*.py", top_level_dir=hidden)
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "ran": 0, "passed": 0, "error": f"discovery failed: {exc}"}))
        return 1
    result = unittest.TextTestRunner(stream=stream, verbosity=0).run(suite)
    failed = [test.id() for test, _ in result.failures + result.errors]
    failed += [test.id() for test in getattr(result, "unexpectedSuccesses", [])]
    ran = result.testsRun - len(result.skipped)
    passed = max(0, ran - len(set(failed)))
    # A module that fails to import shows up as one error test, so ran > 0 and ok is False.
    print(json.dumps({"ok": ran > 0 and not failed, "ran": ran, "passed": passed, "failed_ids": failed[:50]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
