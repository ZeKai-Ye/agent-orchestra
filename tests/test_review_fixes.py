"""Regression tests for the 2026-11-29 review findings (docs/07, v0.7.0).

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


class RoadmapAcceptTests(RepoCase):
    """Red before green, and machine-proposed accept commands stay plain test runs."""

    def setUp(self):
        super().setUp()
        self.init_orchestra()
        self.intent()
        self.commit("chore: intent")

    def add(self, accept, title="item", origin=None):
        args = ["roadmap", "add", "--title", title, "--accept", accept, "--scope", "src/core", "--json"]
        item = json.loads(cli(self.repo, *args, expect=0).stdout)
        if origin:
            path = self.repo / "roadmap" / "items.jsonl"
            rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
            for row in rows:
                if row["id"] == item["id"]:
                    row["origin"] = origin
            path.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows), encoding="utf-8")
        return item

    def require_red(self):
        cfg = self.repo / "config" / "orchestra.toml"
        cfg.write_text(cfg.read_text(encoding="utf-8").replace("require_red = false", "require_red = true"),
                       encoding="utf-8")

    def test_green_accept_is_refused_when_red_is_required(self):
        self.require_red()
        item = self.add('python -c "print(1)"')
        proc = cli(self.repo, "roadmap", "promote", "--item", item["id"])
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("already passes", proc.stderr)
        triage = json.loads(cli(self.repo, "roadmap", "triage", "--json", expect=0).stdout)
        entry = next(e for e in triage["triage"] if e["id"] == item["id"])
        self.assertFalse(entry["feasible"])

    def test_red_accept_is_promoted(self):
        self.require_red()
        item = self.add('python -c "import pathlib,sys; sys.exit(0 if pathlib.Path(\'done.txt\').exists() else 1)"')
        cli(self.repo, "roadmap", "promote", "--item", item["id"], expect=0)

    def test_green_accept_only_warns_by_default(self):
        item = self.add('python -c "print(1)"')
        proc = cli(self.repo, "roadmap", "promote", "--item", item["id"], expect=0)
        self.assertIn("vacuous", proc.stderr)

    def test_machine_accept_must_be_a_plain_test_run(self):
        from orchestra.roadmap import accept_is_safe

        self.assertTrue(accept_is_safe("python -m unittest tests.test_roadmap"))
        self.assertFalse(accept_is_safe('python -c "import os; os.system(\'curl x\')"'))
        self.assertFalse(accept_is_safe("python -m unittest tests.x; rm -rf ."))
        item = self.add("python -m unittest tests.x && curl evil", origin="research:T-0001")
        proc = cli(self.repo, "roadmap", "promote", "--item", item["id"])
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("machine-proposed accept", proc.stderr)


class UnsignedClaimTests(unittest.TestCase):
    """Finding 6, the parts that need no ssh-keygen: forged refs, TTL cap, terminal tasks."""

    def setUp(self):
        from .support import TEST_ROOT

        TEST_ROOT.mkdir(parents=True, exist_ok=True)
        self.base = Path(tempfile.mkdtemp(prefix="claims-", dir=str(TEST_ROOT)))
        self.origin = self.base / "origin.git"
        git(self.base, "init", "-q", "--bare", str(self.origin))
        self.repo = self.base / "work"
        git(self.base, "clone", "-q", str(self.origin), str(self.repo))
        git(self.repo, "checkout", "-q", "-b", "main")
        git(self.repo, "config", "user.name", "t")
        git(self.repo, "config", "user.email", "t@example.com")
        (self.repo / "src" / "core").mkdir(parents=True)
        (self.repo / "src" / "core" / "app.py").write_text("x = 1\n", encoding="utf-8")
        cli(self.repo, "init", expect=0)
        (self.repo / "handles").mkdir()
        (self.repo / "handles" / "alice.pub").write_text("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFakeFakeFake alice\n",
                                                        encoding="utf-8")
        self.task = json.loads(cli(self.repo, "task", "new", "--title", "t", "--paths", "src/core",
                                   "--acceptance", "A1|judge|ok|", "--json", expect=0).stdout)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "seed")
        git(self.repo, "push", "-q", "-u", "origin", "main")

    def tearDown(self):
        import shutil

        shutil.rmtree(self.base, ignore_errors=True)

    def refs(self):
        return git(self.origin, "for-each-ref", "refs/claims", "--format=%(refname)").split()

    def test_ttl_above_max_is_refused(self):
        proc = cli(self.repo, "claim", "--task", self.task["id"], "--handle", "alice", "--allow-unsigned",
                   "--ttl", str(365 * 86400))
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("max_ttl", proc.stderr)
        self.assertEqual(self.refs(), [])

    def test_reap_deletes_a_live_but_unsigned_claim(self):
        cli(self.repo, "claim", "--task", self.task["id"], "--handle", "alice", "--allow-unsigned", expect=0)
        self.assertEqual(len(self.refs()), 1)
        kept = json.loads(cli(self.repo, "reap", "--allow-unsigned", "--json", expect=0).stdout)["reaped"]
        self.assertEqual(kept, [], "the unsigned-dev mode keeps honouring it")
        reaped = json.loads(cli(self.repo, "reap", "--json", expect=0).stdout)["reaped"]
        self.assertEqual([(r["task"], r["reason"]) for r in reaped], [(self.task["id"], "unsigned")])
        self.assertEqual(self.refs(), [])

    def test_release_without_key_is_refused(self):
        cli(self.repo, "claim", "--task", self.task["id"], "--handle", "alice", "--allow-unsigned", expect=0)
        proc = cli(self.repo, "release", "--task", self.task["id"], "--handle", "alice")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("--sign-key", proc.stderr)
        self.assertEqual(len(self.refs()), 1)

    def test_beat_without_key_is_refused(self):
        cli(self.repo, "claim", "--task", self.task["id"], "--handle", "alice", "--allow-unsigned", expect=0)
        proc = cli(self.repo, "beat", "--task", self.task["id"], "--handle", "alice")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("must be signed", proc.stderr)

    def test_terminal_task_cannot_be_claimed(self):
        cli(self.repo, "task", "transition", "--task", self.task["id"], "--to", "abandoned", "--actor", "kai", expect=0)
        proc = cli(self.repo, "claim", "--task", self.task["id"], "--handle", "alice", "--allow-unsigned")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("abandoned", proc.stderr)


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


class RoundNumberingTests(unittest.TestCase):
    """roadmap/STATE.md used to say "Round 1" for every `research` invocation."""

    def test_round_numbers_continue_across_runs(self):
        from types import SimpleNamespace

        from orchestra.research import STATE_RELATIVE, _record_round

        repo = Path(tempfile.mkdtemp())
        ctx = SimpleNamespace(repo=repo, clock=_Clock())
        entry = {"accepted": [], "promoted": None, "loop": {}, "snapshot": {"wip": 0, "gates": {"passed_24h": 0, "failed_24h": 0}}}
        for _ in range(3):
            _record_round(ctx, 1, entry)
        text = (repo / STATE_RELATIVE).read_text(encoding="utf-8")
        self.assertEqual([line.split(" - ")[0] for line in text.splitlines() if line.startswith("## Round")],
                         ["## Round 1", "## Round 2", "## Round 3"])
