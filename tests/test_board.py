"""docs/17: the cross-machine coordination board, both cross-domain policies.

Scenario ids (S-a ...) refer to docs/17 §5.1 and §7.1.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

from orchestra import board as B

from .support import TEST_ROOT

HAVE_SSH = shutil.which("ssh-keygen") is not None
NOW = 1_700_000_000.0

DOMAINS = {
    "billing": {"paths": ["src/billing"], "owners": ["alice"]},
    "notify": {"paths": ["src/notify"], "owners": ["bob"]},
    "shared": {"paths": ["src/shared"], "owners": ["carol"]},
}
INTERFACES = ("src/shared/events.py",)


def policy(mode: str) -> B.Policy:
    return B.Policy(domains={k: {"paths": v["paths"], "owners": v["owners"]} for k, v in DOMAINS.items()},
                    interfaces=INTERFACES, mode=mode)


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.issue = policy("issue")
        self.split = policy("split")

    def new(self, data, pol, paths, author="alice", kind="task", title="t"):
        return B.create_task(data, pol, title=title, paths=paths, author=author, now=NOW, kind=kind)

    # -- shared rules -----------------------------------------------------------
    def test_sa_overlapping_paths_of_different_tasks_conflict(self):
        data = B.new_board()
        a = self.new(data, self.issue, ["src/billing/cart.py"])
        b = self.new(data, self.issue, ["src/billing"], author="alice")
        B.claim(data, self.issue, a["id"], "alice", NOW)
        with self.assertRaises(B.BoardConflict) as ctx:
            B.claim(data, self.issue, b["id"], "dave", NOW + 1)
        self.assertTrue(ctx.exception.reason.startswith("held_by:"))

    def test_sb_ids_come_from_the_board(self):
        data = B.new_board()
        ids = [self.new(data, self.issue, ["src/billing"])["id"] for _ in range(3)]
        self.assertEqual(ids, ["T-0001", "T-0002", "T-0003"])

    def test_sh_expired_reservation_is_reaped(self):
        data = B.new_board()
        a = self.new(data, self.issue, ["src/billing"])
        B.claim(data, self.issue, a["id"], "alice", NOW)
        later = NOW + self.issue.task_ttl + 1
        self.assertEqual([r["task"] for r in B.reap(data, later)], [a["id"]])
        self.assertEqual(data["tasks"][a["id"]]["state"], "open")
        B.claim(data, self.issue, a["id"], "bob", later)

    def test_author_always_signs_and_foreign_domain_needs_its_owner(self):
        data = B.new_board()
        t = self.new(data, self.issue, ["src/billing", "src/notify"], kind="issue")
        needs = B.required_approvals(data, self.issue, t["id"], ["src/billing/a.py", "src/notify/b.py"], "alice")
        self.assertEqual([n["why"] for n in needs], ["author", "owner"])
        self.assertEqual(needs[1]["any_of"], ["bob"])

    # -- issue mode -----------------------------------------------------------------
    def test_si_issue_blocks_overlapping_new_claims(self):
        data = B.new_board()
        issue = self.new(data, self.issue, ["src/billing/cart.py", "src/notify/mail.py"], kind="issue")
        B.claim(data, self.issue, issue["id"], "alice", NOW)
        other = self.new(data, self.issue, ["src/notify/mail.py"], author="bob")
        with self.assertRaises(B.BoardConflict) as ctx:
            B.claim(data, self.issue, other["id"], "bob", NOW + 1)
        self.assertEqual(ctx.exception.reason, f"blocked_by:{issue['id']}")

    def test_sj_issue_does_not_block_the_rest_of_the_domain(self):
        data = B.new_board()
        issue = self.new(data, self.issue, ["src/billing/cart.py", "src/notify/mail.py"], kind="issue")
        B.claim(data, self.issue, issue["id"], "alice", NOW)
        other = self.new(data, self.issue, ["src/notify/sms.py"], author="bob")
        B.claim(data, self.issue, other["id"], "bob", NOW + 1)

    def test_sk_issue_drains_in_flight_work(self):
        data = B.new_board()
        busy = self.new(data, self.issue, ["src/notify/mail.py"], author="bob")
        B.claim(data, self.issue, busy["id"], "bob", NOW)
        issue = self.new(data, self.issue, ["src/billing/cart.py", "src/notify/mail.py"], kind="issue")
        res = B.claim(data, self.issue, issue["id"], "alice", NOW + 10)
        self.assertEqual(res["state"], "pending")
        late = self.new(data, self.issue, ["src/notify/mail.py"], author="bob")
        with self.assertRaises(B.BoardConflict):
            B.claim(data, self.issue, late["id"], "bob", NOW + 11)
        B.release(data, busy["id"], "bob", NOW + 20, done=True)
        self.assertEqual(B.issue_state(data, issue["id"], NOW + 21), "active")

    def test_sl_one_blocking_issue_per_domain(self):
        data = B.new_board()
        first = self.new(data, self.issue, ["src/billing/a.py", "src/notify/a.py"], kind="issue")
        second = self.new(data, self.issue, ["src/billing/b.py", "src/notify/b.py"], kind="issue")
        B.claim(data, self.issue, first["id"], "alice", NOW)
        with self.assertRaises(B.BoardConflict) as ctx:
            B.claim(data, self.issue, second["id"], "bob", NOW)
        self.assertTrue(ctx.exception.reason.startswith("domain_has_issue"))

    def test_sm_abandoned_issue_expires_and_unblocks(self):
        data = B.new_board()
        issue = self.new(data, self.issue, ["src/billing/a.py", "src/notify/a.py"], kind="issue")
        B.claim(data, self.issue, issue["id"], "alice", NOW)
        later = NOW + self.issue.issue_ttl + 1
        B.reap(data, later)
        other = self.new(data, self.issue, ["src/notify/a.py"], author="bob")
        B.claim(data, self.issue, other["id"], "bob", later)

    def test_issue_heartbeat_cannot_exceed_max_block(self):
        data = B.new_board()
        issue = self.new(data, self.issue, ["src/billing/a.py", "src/notify/a.py"], kind="issue")
        B.claim(data, self.issue, issue["id"], "alice", NOW)
        t = NOW
        while t < NOW + self.issue.issue_max_block - 60:
            t += self.issue.issue_ttl / 2
            try:
                B.beat(data, issue["id"], "alice", t)
            except B.BoardConflict:
                break
        self.assertLessEqual(data["reservations"][issue["id"]]["expires_at"], NOW + self.issue.issue_max_block)

    def test_cross_domain_plain_task_is_refused_in_issue_mode(self):
        data = B.new_board()
        t = self.new(data, self.issue, ["src/billing", "src/notify"])
        with self.assertRaises(B.BoardRefused) as ctx:
            B.claim(data, self.issue, t["id"], "alice", NOW)
        self.assertEqual(ctx.exception.reason, "cross_domain")

    def test_sn_issue_merge_needs_every_touched_owner(self):
        data = B.new_board()
        issue = self.new(data, self.issue, ["src/billing/a.py", "src/notify/a.py"], kind="issue")
        B.claim(data, self.issue, issue["id"], "alice", NOW)
        data["approvals"][issue["id"]] = [{"signer": "alice", "subject": "p1", "signature": "x", "at": NOW}]
        verdict = B.check_merge(data, self.issue, issue["id"], ["src/billing/a.py", "src/notify/a.py"], "alice", "p1")
        self.assertFalse(verdict["ok"])
        data["approvals"][issue["id"]].append({"signer": "bob", "subject": "p1", "signature": "x", "at": NOW})
        self.assertTrue(B.check_merge(data, self.issue, issue["id"], ["src/billing/a.py", "src/notify/a.py"], "alice", "p1")["ok"])
        # an approval of another patch does not count
        self.assertFalse(B.check_merge(data, self.issue, issue["id"], ["src/billing/a.py", "src/notify/a.py"], "alice", "p2")["ok"])

    # -- stack (issue mode, policy.stack) ---------------------------------------------
    def stack_policy(self):
        import dataclasses
        return dataclasses.replace(policy("issue"), stack=True)

    def test_st_work_stacks_on_a_gated_issue_and_merges_after_it(self):
        pol = self.stack_policy()
        data = B.new_board()
        issue = self.new(data, pol, ["src/billing/cart.py", "src/notify/mail.py"], kind="issue")
        B.claim(data, pol, issue["id"], "alice", NOW)
        other = self.new(data, pol, ["src/notify/mail.py"], author="bob")
        with self.assertRaises(B.BoardConflict):          # not gated yet: still blocked
            B.claim(data, pol, other["id"], "bob", NOW + 1)
        B.mark_gated(data, issue["id"], "alice", "p1", NOW + 2)
        res = B.claim(data, pol, other["id"], "bob", NOW + 3)
        self.assertEqual(res["stacked_on"], [issue["id"]])
        data["approvals"][other["id"]] = [{"signer": "bob", "subject": "q1", "signature": "x", "at": NOW}]
        verdict = B.check_merge(data, pol, other["id"], ["src/notify/mail.py"], "bob", "q1")
        self.assertFalse(verdict["ok"])
        self.assertEqual(verdict["missing"][-1]["why"], f"stacked_on:{issue['id']}")
        B.release(data, issue["id"], "alice", NOW + 4, done=True)
        self.assertTrue(B.check_merge(data, pol, other["id"], ["src/notify/mail.py"], "bob", "q1")["ok"])

    def test_st_reopened_issue_blocks_again(self):
        pol = self.stack_policy()
        data = B.new_board()
        issue = self.new(data, pol, ["src/billing/cart.py", "src/notify/mail.py"], kind="issue")
        B.claim(data, pol, issue["id"], "alice", NOW)
        B.mark_gated(data, issue["id"], "alice", "p1", NOW + 1)
        B.mark_gated(data, issue["id"], "alice", None, NOW + 2)
        other = self.new(data, pol, ["src/notify/mail.py"], author="bob")
        with self.assertRaises(B.BoardConflict):
            B.claim(data, pol, other["id"], "bob", NOW + 3)

    def test_st_without_the_option_gated_issues_still_block(self):
        data = B.new_board()
        issue = self.new(data, self.issue, ["src/billing/cart.py", "src/notify/mail.py"], kind="issue")
        B.claim(data, self.issue, issue["id"], "alice", NOW)
        B.mark_gated(data, issue["id"], "alice", "p1", NOW + 1)
        other = self.new(data, self.issue, ["src/notify/mail.py"], author="bob")
        with self.assertRaises(B.BoardConflict):
            B.claim(data, self.issue, other["id"], "bob", NOW + 2)

    def test_st_second_issue_in_a_domain_may_stack_on_a_gated_one(self):
        pol = self.stack_policy()
        data = B.new_board()
        first = self.new(data, pol, ["src/billing/a.py", "src/notify/a.py"], kind="issue")
        B.claim(data, pol, first["id"], "alice", NOW)
        second = self.new(data, pol, ["src/billing/b.py", "src/shared/b.py"], kind="issue", author="carol")
        with self.assertRaises(B.BoardConflict):
            B.claim(data, pol, second["id"], "carol", NOW + 1)
        B.mark_gated(data, first["id"], "alice", "p1", NOW + 2)
        self.assertEqual(B.claim(data, pol, second["id"], "carol", NOW + 3)["stacked_on"], [first["id"]])

    # -- split mode -----------------------------------------------------------------
    def test_split_children_are_reserved_atomically(self):
        data = B.new_board()
        parent = self.new(data, self.split, ["src/shared/events.py", "src/billing/a.py", "src/notify/a.py"])
        kids = B.split(data, self.split, parent["id"], [
            {"title": "contract", "paths": ["src/shared/events.py"], "contract": True},
            {"title": "billing", "paths": ["src/billing/a.py"]},
            {"title": "notify", "paths": ["src/notify/a.py"]},
        ], "alice", NOW)
        self.assertEqual([k["kind"] for k in kids], ["contract", "child", "child"])
        self.assertEqual(kids[1]["deps"], [kids[0]["id"]])
        other = self.new(data, self.split, ["src/notify/a.py"], author="bob")
        with self.assertRaises(B.BoardConflict):
            B.claim(data, self.split, other["id"], "bob", NOW + 1)
        with self.assertRaises(B.BoardConflict):     # children wait for the contract
            B.claim(data, self.split, kids[2]["id"], "bob", NOW + 1)
        B.claim(data, self.split, kids[0]["id"], "carol", NOW + 1)
        B.release(data, kids[0]["id"], "carol", NOW + 2, done=True)
        B.claim(data, self.split, kids[2]["id"], "bob", NOW + 3)

    def test_split_fails_whole_when_one_child_is_taken(self):
        data = B.new_board()
        busy = self.new(data, self.split, ["src/notify/a.py"], author="bob")
        B.claim(data, self.split, busy["id"], "bob", NOW)
        parent = self.new(data, self.split, ["src/billing/a.py", "src/notify/a.py"])
        with self.assertRaises(B.BoardConflict):
            B.split(data, self.split, parent["id"], [
                {"title": "billing", "paths": ["src/billing/a.py"]},
                {"title": "notify", "paths": ["src/notify/a.py"]},
            ], "alice", NOW + 1)
        self.assertEqual(len(data["tasks"]), 2, "no child was created")
        self.assertNotIn("T-0003", data["reservations"])

    def test_split_rejects_interface_files_outside_a_contract(self):
        data = B.new_board()
        parent = self.new(data, self.split, ["src/shared/events.py", "src/billing/a.py"])
        with self.assertRaises(B.BoardRefused) as ctx:
            B.split(data, self.split, parent["id"], [
                {"title": "x", "paths": ["src/shared/events.py"]},
                {"title": "y", "paths": ["src/billing/a.py"]},
            ], "alice", NOW)
        self.assertEqual(ctx.exception.reason, "interface_in_child")

    def test_cross_domain_claim_needs_a_grant_in_split_mode(self):
        data = B.new_board()
        t = self.new(data, self.split, ["src/billing/a.py", "src/notify/a.py"])
        with self.assertRaises(B.BoardRefused) as ctx:
            B.claim(data, self.split, t["id"], "alice", NOW)
        self.assertEqual(ctx.exception.reason, "needs_grant:notify")
        data["grants"]["G-0001"] = {"id": "G-0001", **B.grant_payload(t["id"], "alice", "notify", ["src/notify/a.py"], 3, NOW + 100),
                                    "signer": "bob", "signature": "x", "used": False}
        res = B.claim(data, self.split, t["id"], "alice", NOW)
        self.assertEqual(res["grants"], ["G-0001"])
        self.assertTrue(data["grants"]["G-0001"]["used"])
        within = B.check_merge(data, self.split, t["id"], ["src/billing/a.py", "src/notify/a.py"], "alice", "p")
        self.assertEqual([n["why"] for n in within["needs"]], ["author"])

    def test_diff_beyond_the_grant_needs_the_owner(self):
        data = B.new_board()
        t = self.new(data, self.split, ["src/billing/a.py", "src/notify"])
        data["grants"]["G-0001"] = {"id": "G-0001", **B.grant_payload(t["id"], "alice", "notify", ["src/notify"], 1, NOW + 100),
                                    "signer": "bob", "signature": "x", "used": False}
        B.claim(data, self.split, t["id"], "alice", NOW)
        verdict = B.check_merge(data, self.split, t["id"], ["src/billing/a.py", "src/notify/a.py", "src/notify/b.py"], "alice", "p")
        self.assertEqual([n["why"] for n in verdict["needs"]], ["author", "owner"])

    def test_used_grant_cannot_be_reused(self):
        data = B.new_board()
        t = self.new(data, self.split, ["src/billing/a.py", "src/notify/a.py"])
        data["grants"]["G-0001"] = {"id": "G-0001", **B.grant_payload(t["id"], "alice", "notify", ["src/notify/a.py"], 3, NOW + 100),
                                    "signer": "bob", "signature": "x", "used": False}
        B.claim(data, self.split, t["id"], "alice", NOW)
        B.release(data, t["id"], "alice", NOW + 1, done=False)
        with self.assertRaises(B.BoardRefused):
            B.claim(data, self.split, t["id"], "alice", NOW + 2)


def _git(cwd, *args):
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull}
    subprocess.run(["git", *args], cwd=str(cwd), check=True, capture_output=True, env=env)


class BoardGitTests(unittest.TestCase):
    """Two clones and a bare origin: the CAS is real."""

    def setUp(self):
        TEST_ROOT.mkdir(parents=True, exist_ok=True)
        self.base = Path(tempfile.mkdtemp(prefix="board-", dir=str(TEST_ROOT)))
        self.origin = self.base / "origin.git"
        _git(self.base, "init", "-q", "--bare", str(self.origin))
        self.clones = []
        for name in ("alice", "bob"):
            path = self.base / name
            _git(self.base, "clone", "-q", str(self.origin), str(path))
            self.clones.append(path)
        self.pol = policy("issue")

    def tearDown(self):
        shutil.rmtree(self.base, ignore_errors=True)

    def test_sa_race_on_overlapping_paths_has_one_winner(self):
        a, b = (B.Board(p) for p in self.clones)
        ids = a.transact(lambda d: [B.create_task(d, self.pol, title=t, paths=p, author="alice", now=NOW)["id"]
                                    for t, p in (("x", ["src/billing"]), ("y", ["src/billing/cart.py"]))])
        results = {}

        def run(board, task, holder):
            try:
                board.transact(lambda d: B.claim(d, self.pol, task, holder, NOW))
                results[holder] = "ok"
            except B.BoardConflict:
                results[holder] = "conflict"

        threads = [threading.Thread(target=run, args=(a, ids[0], "alice")),
                   threading.Thread(target=run, args=(b, ids[1], "bob"))]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(results.values()), ["conflict", "ok"], results)
        self.assertEqual(len(a.read()["reservations"]), 1)

    def test_sb_concurrent_task_creation_never_reuses_an_id(self):
        boards = [B.Board(p) for p in self.clones]
        made: list[str] = []
        lock = threading.Lock()

        def run(board, n):
            for _ in range(n):
                tid = board.transact(lambda d: B.create_task(d, self.pol, title="t", paths=["src/notify"],
                                                             author="x", now=NOW)["id"])
                with lock:
                    made.append(tid)

        threads = [threading.Thread(target=run, args=(bd, 4)) for bd in boards]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(made), 8)
        self.assertEqual(len(set(made)), 8, made)

    def test_sc_every_clone_sees_the_same_state(self):
        a, b = (B.Board(p) for p in self.clones)
        tid = a.transact(lambda d: B.create_task(d, self.pol, title="t", paths=["src/notify"], author="a", now=NOW)["id"])
        a.transact(lambda d: B.claim(d, self.pol, tid, "alice", NOW))
        a.transact(lambda d: B.release(d, tid, "alice", NOW + 1, done=True))
        self.assertEqual(b.read()["tasks"][tid]["state"], "done")


@unittest.skipUnless(HAVE_SSH, "needs ssh-keygen")
class SignatureTests(unittest.TestCase):
    def setUp(self):
        TEST_ROOT.mkdir(parents=True, exist_ok=True)
        self.base = Path(tempfile.mkdtemp(prefix="sig-", dir=str(TEST_ROOT)))
        (self.base / "handles").mkdir()
        self.keys = {}
        for name in ("alice", "bob"):
            key = self.base / f"{name}_key"
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", name, "-f", str(key)], check=True)
            shutil.copy(str(key) + ".pub", self.base / "handles" / f"{name}.pub")
            self.keys[name] = key

    def tearDown(self):
        shutil.rmtree(self.base, ignore_errors=True)

    def test_sd_approval_verifies_anywhere_and_names_its_signer(self):
        payload = B.canonical(B.approval_payload("T-0001", "patch1", "alice"))
        sig = B.ssh_sign(self.keys["alice"], B.APPROVAL_NS, payload)
        self.assertTrue(B.ssh_verify(self.base, "alice", B.APPROVAL_NS, payload, sig))
        self.assertFalse(B.ssh_verify(self.base, "bob", B.APPROVAL_NS, payload, sig), "cannot pass as bob")
        other = B.canonical(B.approval_payload("T-0001", "patch2", "alice"))
        self.assertFalse(B.ssh_verify(self.base, "alice", B.APPROVAL_NS, other, sig), "bound to the patch")

    def test_se_approval_by_a_non_owner_does_not_unlock_a_foreign_domain(self):
        pol = policy("issue")
        data = B.new_board()
        t = B.create_task(data, pol, title="t", paths=["src/billing/a.py", "src/notify/a.py"], author="alice", now=NOW, kind="issue")
        for signer in ("alice",):
            payload = B.canonical(B.approval_payload(t["id"], "p", signer))
            B.add_approval(data, self.base, task=t["id"], subject="p", signer=signer,
                           signature=B.ssh_sign(self.keys[signer], B.APPROVAL_NS, payload), now=NOW)
        self.assertFalse(B.check_merge(data, pol, t["id"], ["src/billing/a.py", "src/notify/a.py"], "alice", "p")["ok"])
        with self.assertRaises(B.BoardRefused):   # alice cannot sign as bob
            B.add_approval(data, self.base, task=t["id"], subject="p", signer="bob",
                           signature=B.ssh_sign(self.keys["alice"], B.APPROVAL_NS,
                                                B.canonical(B.approval_payload(t["id"], "p", "bob"))), now=NOW)

    def test_grant_must_be_signed_by_an_owner(self):
        pol = policy("split")
        data = B.new_board()
        t = B.create_task(data, pol, title="t", paths=["src/billing/a.py", "src/notify/a.py"], author="alice", now=NOW)
        payload = B.grant_payload(t["id"], "alice", "notify", ["src/notify/a.py"], 3, NOW + 100)
        with self.assertRaises(B.BoardRefused):
            B.add_grant(data, pol, self.base, payload=payload, signer="alice",
                        signature=B.ssh_sign(self.keys["alice"], B.GRANT_NS, B.canonical(payload)))
        B.add_grant(data, pol, self.base, payload=payload, signer="bob",
                    signature=B.ssh_sign(self.keys["bob"], B.GRANT_NS, B.canonical(payload)))
        B.claim(data, pol, t["id"], "alice", NOW)


if __name__ == "__main__":
    unittest.main()
