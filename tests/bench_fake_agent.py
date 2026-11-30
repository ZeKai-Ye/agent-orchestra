#!/usr/bin/env python3
"""Deterministic stand-in agent for the bench tests (not a model).

FAKE_MODE:
  oracle  copy $FAKE_SOLUTION into the worktree (always right)
  flaky   attempt 1 writes a broken edit; once the brief lists a dead approach, act as oracle
  noop    change nothing and exit 0 (claims done without doing anything)
With --critic it writes a verdict ($FAKE_VERDICT, default confirmed) instead of editing.
Every call reports usage, unless FAKE_UNMETERED=1.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path


def usage(tokens: int) -> None:
    target = os.environ.get("ORCHESTRA_USAGE_FILE")
    if not target or os.environ.get("FAKE_UNMETERED") == "1":
        return
    with open(target, "a", encoding="utf-8") as handle:
        handle.write(json.dumps({"input_tokens": tokens, "output_tokens": tokens // 10, "cost_usd": tokens / 1e6}) + "\n")


def main() -> int:
    brief = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    if "--critic" in sys.argv:
        Path(os.environ["ORCHESTRA_VERDICT_FILE"]).write_text(
            json.dumps({"verdict": os.environ.get("FAKE_VERDICT", "confirmed"), "evidence": "fake"}), encoding="utf-8"
        )
        usage(50)
        return 0
    mode = os.environ.get("FAKE_MODE", "oracle")
    usage(1000)
    if mode == "noop":
        return 0
    if mode == "flaky" and not brief.get("dead_approaches"):
        for scope in brief["lease_paths"]:
            target = Path(scope)
            if target.is_dir():
                for path in target.rglob("*.py"):
                    if path.name != "__init__.py":
                        path.write_text("raise ImportError('broken attempt')\n", encoding="utf-8")
                        return 0
        return 0
    shutil.copytree(os.environ["FAKE_SOLUTION"], ".", dirs_exist_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
