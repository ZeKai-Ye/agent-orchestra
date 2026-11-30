"""Regression tests for the 2026-11-29 review findings (docs/08 §5, v0.7.0).

Each test names the finding it pins down, so a future refactor that reopens one fails loudly.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from .support import RepoCase, cli, git  # noqa: F401 - support also puts src/ on sys.path

from orchestra.leases import LeaseError, LeaseManager
from orchestra.store import Store


class _Clock:
    def __init__(self, t: float = 1000.0) -> None:
        self.t = t

    def now(self) -> float:
        return self.t

    def iso(self) -> str:
        return "1970-01-01T00:00:00Z"


class LeaseResurrectionTests(unittest.TestCase):
    """Finding 1: an expired-but-unreaped lease must never be renewed back to life."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.clock = _Clock()
        self.store = Store(self.tmp / "s.db", self.clock)
        self.leases = LeaseManager(self.store, self.clock)

    def live_holders(self, path: str = "src/core") -> list[str]:
        return sorted(
            group["holder"]
            for group in self.leases.active()
            if not group["expired"] and path in group["paths"]
        )

    def test_renew_after_expiry_is_refused_even_before_reap(self):
        alice = self.leases.acquire(task_id="T-1", holder="alice", paths=["src/core"], ttl=60)
        self.clock.t += 61
        with self.assertRaises(LeaseError):
            self.leases.renew(alice["group"], holder="alice")

    def test_no_two_live_write_leases_after_late_heartbeat(self):
        alice = self.leases.acquire(task_id="T-1", holder="alice", paths=["src/core"], ttl=60)
        self.clock.t += 61
        self.leases.acquire(task_id="T-2", holder="bob", paths=["src/core"], ttl=60)
        with self.assertRaises(LeaseError):
            self.leases.renew(alice["group"], holder="alice")
        self.clock.t += 1
        self.assertEqual(self.live_holders(), ["bob"])

    def test_renew_before_expiry_still_works(self):
        alice = self.leases.acquire(task_id="T-1", holder="alice", paths=["src/core"], ttl=60)
        self.clock.t += 30
        renewed = self.leases.renew(alice["group"], holder="alice")
        self.assertEqual(renewed["expires_at"], int(self.clock.t + 60))


class GateCase(RepoCase):
    def prepare(self, paths=("src/core",)) -> dict:
        self.init_orchestra()
        self.intent()
        self.commit("chore: intent")
        task = self.make_task(paths=list(paths))
        cli(self.repo, "task", "claim", "--task", task["id"], "--holder", "agent-1", expect=0)
        cli(self.repo, "task", "transition", "--task", task["id"], "--to", "in_progress", "--actor", "agent-1", expect=0)
        return task

    def gate(self, task, stage="impl", expect=None, extra=None):
        args = ["gate", "run", "--task", task["id"], "--stage", stage, "--json", *(extra or [])]
        return json.loads(cli(self.repo, *args, expect=expect).stdout)


class MergeBaseScopeTests(GateCase):
    """Finding 2: commits that land on main after the fork are not the task's changes."""

    def test_main_moving_on_does_not_fail_the_scope_gate(self):
        task = self.prepare()
        self.branch(f"agent/lineage-a/{task['id']}")
        self.write("src/core/app.py", "def add(a, b):\n    return b + a\n")
        self.commit(f"fix: commute\n\nTask-Id: {task['id']}")
        git(self.repo, "checkout", "-q", "main")
        self.write("docs/unrelated.md", "maintainer work on main\n")
        self.commit("docs: unrelated")
        git(self.repo, "checkout", "-q", f"agent/lineage-a/{task['id']}")
        payload = self.gate(task)
        scope = next(s for s in payload["steps"] if s["name"] == "scope")
        self.assertTrue(scope["ok"], scope)
        self.assertEqual(payload["risk"]["changed_files"], 1)

    def test_real_escape_is_still_caught(self):
        task = self.prepare()
        self.branch(f"agent/lineage-a/{task['id']}")
        self.write("src/other.py", "x = 1\n")
        self.commit(f"feat: escape\n\nTask-Id: {task['id']}")
        payload = self.gate(task, expect=1)
        scope = next(s for s in payload["steps"] if s["name"] == "scope")
        self.assertFalse(scope["ok"])
        self.assertIn("src/other.py", scope["outside"])


class WorktreeResetTests(GateCase):
    """Finding 2b: a committed scope violation must not survive into the next round."""

    def test_reset_to_base_drops_commits_of_a_failed_attempt(self):
        from orchestra.runner import reset_worktree

        task = self.prepare()
        worktree = self.tmp / "wt"
        git(self.repo, "worktree", "add", "-q", "-b", f"agent/lineage-a/{task['id']}", str(worktree), "main")
        (worktree / "src" / "escape.py").write_text("x = 1\n", encoding="utf-8")
        git(worktree, "add", "-A")
        git(worktree, "commit", "--no-gpg-sign", "-qm", "bad attempt")
        git(self.repo, "checkout", "-q", "main")
        self.write("docs/newer.md", "main moved on\n")
        self.commit("docs: newer")

        reset_worktree(worktree)  # old behaviour: keeps the bad commit
        self.assertTrue((worktree / "src" / "escape.py").exists())
        reset_worktree(worktree, "main")
        self.assertFalse((worktree / "src" / "escape.py").exists())
        self.assertTrue((worktree / "docs" / "newer.md").exists(), "next round starts from today's main")

    def test_gate_run_uses_the_task_worktree_by_default(self):
        task = self.prepare()
        worktree = self.repo / ".orchestra" / "worktrees" / task["id"]
        git(self.repo, "worktree", "add", "-q", "-b", f"agent/lineage-a/{task['id']}", str(worktree), "main")
        (worktree / "src" / "core" / "app.py").write_text("def add(a, b):\n    return b + a\n", encoding="utf-8")
        # Uncommitted maintainer noise in the main checkout must not be judged.
        self.write("README.md", "maintainer scratch\n")
        payload = self.gate(task)
        scope = next(s for s in payload["steps"] if s["name"] == "scope")
        self.assertTrue(scope["ok"], scope)


class ApprovalKeyLocationTests(RepoCase):
    """Finding 3: the HMAC key must not be readable from an agent worktree."""

    def test_key_inside_the_repo_is_refused(self):
        self.init_orchestra()
        inside = self.repo / ".orchestra" / "approval.key"
        proc = cli(self.repo, "approval", "keygen", env_extra={"ORCHESTRA_APPROVAL_KEY_FILE": str(inside)})
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("inside the repository", proc.stderr + proc.stdout)
        self.assertFalse(inside.exists())

    def test_legacy_key_is_not_used(self):
        self.init_orchestra()
        legacy = self.repo / ".orchestra" / "approval.key"
        legacy.parent.mkdir(parents=True, exist_ok=True)
        legacy.write_text("00" * 32 + "\n", encoding="utf-8")
        proc = cli(self.repo, "approval", "issue", "--kind", "merge", "--by", "kai", "--subject", "sha256:x",
                   "--prediction", "p", "--rollback", "r")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("legacy key", proc.stderr + proc.stdout)

    def test_default_key_path_is_outside_the_repo(self):
        import os

        from orchestra.policy import KEY_ENV, key_path

        saved = os.environ.pop(KEY_ENV, None)
        try:
            path = key_path(self.repo)
        finally:
            if saved is not None:
                os.environ[KEY_ENV] = saved
        self.assertNotIn(str(self.repo.resolve()), str(path.resolve()))


class GateEnvironmentTests(GateCase):
    """Finding 4: gate commands run agent-written code, so they get a scrubbed environment."""

    def test_gate_command_does_not_see_credentials(self):
        task = self.prepare()
        self.branch(f"agent/lineage-a/{task['id']}")
        probe = self.repo / "src" / "core" / "probe.py"
        probe.write_text(
            "import os, sys\n"
            "leaked = [k for k in ('ANTHROPIC_API_KEY', 'GITHUB_TOKEN', 'DEEPSEEK_API_KEY') if k in os.environ]\n"
            "sys.exit(1 if leaked else 0)\n",
            encoding="utf-8",
        )
        self.commit(f"test: probe\n\nTask-Id: {task['id']}")
        cfg = self.repo / "config" / "orchestra.toml"
        cfg.write_text(cfg.read_text(encoding="utf-8").replace("impl = []", 'impl = ["python src/core/probe.py"]'),
                       encoding="utf-8")
        payload = json.loads(cli(
            self.repo, "gate", "run", "--task", task["id"], "--stage", "impl", "--json",
            env_extra={"ANTHROPIC_API_KEY": "sk-x", "GITHUB_TOKEN": "ghp-x", "DEEPSEEK_API_KEY": "d"},
        ).stdout)
        step = next(s for s in payload["steps"] if s["name"].startswith("check: python src/core/probe.py"))
        self.assertTrue(step["ok"], step)

    def test_scrub_covers_generic_api_keys(self):
        from orchestra.envscrub import scrub_env

        kept, removed = scrub_env({"DEEPSEEK_API_KEY": "1", "SSH_AUTH_SOCK": "/s", "PATH": "/bin", "HOME": "/h"})
        self.assertEqual(sorted(kept), ["HOME", "PATH"])
        self.assertEqual(removed, ["DEEPSEEK_API_KEY", "SSH_AUTH_SOCK"])


class CriticalPathTests(unittest.TestCase):
    """Finding 5: changing the gate, the policy or a trust root is T2, never auto-merged."""

    def classify(self, path, critical=None):
        from orchestra.policy import BUILTIN_CRITICAL, classify

        return classify([("M", path)], "", [], protected=(), critical=critical or BUILTIN_CRITICAL)

    def test_builtin_trust_roots_are_t2(self):
        self.assertEqual(self.classify("config/orchestra.toml").cls, "T2")
        self.assertEqual(self.classify("handles/mallory.pub").cls, "T2")

    def test_configured_critical_paths_are_t2(self):
        self.assertEqual(self.classify("src/orchestra/gates.py", ["src/orchestra/gates.py"]).cls, "T2")
        self.assertEqual(self.classify("src/core/app.py").cls, "T0")

    def test_config_cannot_drop_the_builtins(self):
        from orchestra.policy import Config

        config = Config({"paths": {"critical": []}})
        patterns = config.critical_patterns()
        self.assertIn("config/orchestra.toml", patterns)
        self.assertIn("handles/**", patterns)


class MergePinsTheGatedCommitTests(GateCase):
    """Finding 7: the commit that passed the merge gate is the commit that is merged."""

    def commit_only(self, message, *paths):
        git(self.repo, "add", "--", *paths)
        git(self.repo, "commit", "--no-gpg-sign", "-q", "-m", message)

    def prepare(self, paths=("src/core",)):
        task = super().prepare(paths)
        self.commit("chore: ledger")
        return task

    def setUp(self):
        super().setUp()
        origin = self.tmp / "origin.git"
        git(self.tmp, "init", "-q", "--bare", str(origin))
        git(self.repo, "remote", "add", "origin", str(origin))

    def test_newer_ungated_commit_is_not_merged(self):
        task = self.prepare()
        branch = f"agent/lineage-a/{task['id']}"
        self.branch(branch)
        self.write("src/core/app.py", "def add(a, b):\n    return b + a\n")
        self.commit_only(f"fix: commute\n\nTask-Id: {task['id']}", "src/core/app.py")
        git(self.repo, "checkout", "-q", "main")
        cli(self.repo, "task", "transition", "--task", task["id"], "--to", "review", "--actor", "agent-1", expect=0)
        cli(self.repo, "merge", "--task", task["id"], "--dry-run", expect=0)  # creates the merge worktree

        git(self.repo, "checkout", "-q", branch)
        self.write("src/escape.py", "boom = True\n")
        self.commit_only(f"feat: escape\n\nTask-Id: {task['id']}", "src/escape.py")
        git(self.repo, "checkout", "-q", "main")
        before = git(self.repo, "rev-parse", "main").strip()

        proc = cli(self.repo, "merge", "--task", task["id"], "--json")
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("scope", json.loads(proc.stdout)["failed"])
        self.assertEqual(git(self.repo, "rev-parse", "main").strip(), before, "main must not move")

    def test_allow_risk_requires_a_named_human(self):
        task = self.prepare(paths=("src/core", "config"))
        branch = f"agent/lineage-a/{task['id']}"
        self.branch(branch)
        self.write("src/core/app.py", "def add(a, b):\n    return b + a\n")
        self.write("config/extra.toml", "x = 1\n")  # protected -> T1
        self.commit_only(f"fix: commute\n\nTask-Id: {task['id']}", "src/core/app.py", "config/extra.toml")
        git(self.repo, "checkout", "-q", "main")
        cli(self.repo, "task", "transition", "--task", task["id"], "--to", "review", "--actor", "agent-1", expect=0)
        proc = cli(self.repo, "merge", "--task", task["id"], "--allow-risk")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("--by", proc.stderr)
        cli(self.repo, "merge", "--task", task["id"], "--allow-risk", "--by", "kai", expect=0)
        stored = json.loads(cli(self.repo, "task", "show", "--task", task["id"], "--json").stdout)
        self.assertEqual(stored["state"], "merged")
        self.assertIn("accepted by kai", stored["history"][-1]["note"])


class AtomicAdmissionTests(RepoCase):
    """P1: WIP is checked and taken in one critical section across processes."""

    def test_parallel_claims_never_exceed_the_wip_limit(self):
        import os
        import subprocess

        from .support import NOW, PY, SRC

        self.init_orchestra()
        self.intent()
        cfg = self.repo / "config" / "orchestra.toml"
        cfg.write_text(cfg.read_text(encoding="utf-8").replace("wip_limit = 16", "wip_limit = 2"), encoding="utf-8")
        tasks = [self.make_task(paths=[f"src/p{i}"], title=f"t{i}") for i in range(8)]
        env = os.environ.copy()
        env["PYTHONPATH"] = str(SRC)
        env["ORCHESTRA_NOW"] = str(NOW)
        procs = [
            subprocess.Popen(
                [PY, "-m", "orchestra.cli", "--repo", str(self.repo), "task", "claim", "--task", task["id"],
                 "--holder", f"agent-{i}"],
                env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
            for i, task in enumerate(tasks)
        ]
        codes = [proc.wait() for proc in procs]
        for proc in procs:
            proc.stdout.close()
            proc.stderr.close()
        self.assertEqual(codes.count(0), 2, codes)
        self.assertEqual(codes.count(5), 6, codes)
