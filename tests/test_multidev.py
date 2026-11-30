"""The multi-developer simulation: scenarios are sound, runs are deterministic, the git board agrees."""

import tempfile
import unittest
from pathlib import Path

from orchestra import multidev as M

ROOT = Path(__file__).resolve().parents[1]
SCENARIOS = ROOT / "bench" / "multidev"


class MultidevTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.tester = M.Tester(Path(cls.tmp.name))
        cls.scenarios = {s["id"]: s for s in M.load_scenarios(SCENARIOS)}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_every_scenario_validates(self):
        # hidden red on the base, visible green, serial run green in every mode
        for sc in self.scenarios.values():
            with self.subTest(scenario=sc["id"]):
                self.assertEqual(M.validate(sc, self.tester), [])

    def test_same_seed_same_result(self):
        sc = self.scenarios["md01-cents"]
        a = M.Sim(sc, "issue", 3, self.tester).run()
        b = M.Sim(sc, "issue", 3, self.tester).run()
        self.assertEqual(a, b)

    def test_none_mode_conflicts_and_coordinated_modes_do_not(self):
        sc = self.scenarios["md06-wide"]
        none = M.Sim(sc, "none", 0, self.tester).run()
        for mode in ("issue", "stack", "split"):
            res = M.Sim(sc, mode, 0, self.tester).run()
            self.assertEqual(res["merge_conflicts"], 0, mode)
        self.assertGreater(none["merge_conflicts"] + none["text_conflicts"], 0)

    def test_stacked_work_never_merges_before_its_issue(self):
        sc = self.scenarios["md06-wide"]
        sim = M.Sim(sc, "stack", 0, self.tester)
        merged_order = []
        original = sim.check_item

        def spy(item_id):
            original(item_id)
            if item_id in sim.merged_items and item_id not in merged_order:
                merged_order.append(item_id)
        sim.check_item = spy
        res = sim.run()
        self.assertGreater(res["stacked"], 0)
        checked = 0
        for u in sim.units.values():
            for parent in u.stacked_history:
                if u.item in merged_order and sim.units[parent].state == "merged":
                    self.assertLess(merged_order.index(sim.units[parent].item), merged_order.index(u.item))
                    checked += 1
        self.assertGreater(checked, 0)

    def test_ghflow_needs_the_code_owner_of_every_touched_domain(self):
        sc = self.scenarios["md01-cents"]
        res = M.Sim(sc, "ghflow", 0, self.tester).run()
        none = M.Sim(sc, "none", 0, self.tester).run()
        self.assertGreater(res["signatures"], none["signatures"])
        self.assertEqual(res["unreviewed_foreign_lines"], 0)
        self.assertGreater(none["unreviewed_foreign_lines"], 0)

    def test_resolve_error_zero_reproduces_the_always_correct_rework(self):
        sc = self.scenarios["md06-wide"]
        a = M.Sim(sc, "ghflow", 2, self.tester, resolve_error=0.0).run()
        self.assertEqual(a["items"]["W1"]["hidden_pass"], True)

    def test_git_board_matches_in_memory_board(self):
        sc = self.scenarios["md03-helper"]
        for mode in ("issue", "stack", "split"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as farm:
                mem = M.Sim(sc, mode, 1, self.tester).run()
                git = M.Sim(sc, mode, 1, self.tester, git_board_dir=Path(farm)).run()
                self.assertEqual({k: v for k, v in mem.items() if not k.startswith("board_")},
                                 {k: v for k, v in git.items() if not k.startswith("board_")})


if __name__ == "__main__":
    unittest.main()
