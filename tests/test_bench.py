"""orchestra bench: suite integrity, the run pipeline, metering and the persisted history."""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.support import TEST_ROOT, cli

from orchestra import bench
from orchestra.usage import combine, read_usage

ROOT = Path(__file__).resolve().parents[1]
SUITE = ROOT / "bench"
FAKE = Path(__file__).resolve().parent / "bench_fake_agent.py"
TASK = "e03-chunk-partial"


class BenchCase(unittest.TestCase):
    def setUp(self) -> None:
        TEST_ROOT.mkdir(parents=True, exist_ok=True)
        self.tmp = Path(tempfile.mkdtemp(prefix="bench-", dir=str(TEST_ROOT)))
        self.repo = self.tmp / "results"
        self.repo.mkdir()

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_bench(self, *configs, mode="oracle", runs=1, extra_env=None, task=TASK, expect=0):
        env = {
            "FAKE_MODE": mode,
            "FAKE_SOLUTION": str(SUITE / "tasks" / task / "solution"),
            "ORCHESTRA_NOW": "",
        }
        env.update(extra_env or {})
        args = ["bench", "run", "--suite", SUITE, "--task", task, "--runs", str(runs),
                "--agent-cmd", f"{{python}} {FAKE} {{brief}}", "--json"]
        for name in configs:
            args += ["--config", name]
        proc = cli(self.repo, *args, now=None, env_extra=env)
        self.assertEqual(proc.returncode, expect, proc.stderr + proc.stdout[-2000:])
        return json.loads(proc.stdout)


class SuiteIntegrity(unittest.TestCase):
    def test_every_task_is_red_then_green(self):
        result = bench.validate_suite(SUITE, log=lambda message: None)
        bad = {row["task"]: row["problems"] for row in result["tasks"] if not row["ok"]}
        self.assertEqual(bad, {})

    def test_suite_shape(self):
        tasks = bench.load_suite(SUITE)
        self.assertGreaterEqual(len(tasks), 15)
        self.assertLessEqual(len(tasks), 30)
        kinds = {task["kind"] for task in tasks}
        tiers = {task["tier"] for task in tasks}
        self.assertEqual(tiers, set(bench.TIERS))
        self.assertGreaterEqual(sum(1 for t in tasks if t["kind"] == "cross_module"), 4)
        self.assertIn("patch", kinds)
        for task in tasks:
            self.assertFalse((Path(task["dir"]) / "repo" / "_bench_hidden").exists())
            for scope in task["scope"]:
                self.assertFalse(scope.startswith("tests"), f"{task['id']}: tests must stay outside the scope")


class RunPipeline(BenchCase):
    def test_loop_recovers_where_single_agent_fails(self):
        payload = self.run_bench("baseline", "orchestra", mode="flaky", runs=2)
        summary = payload["summary"]
        self.assertEqual(summary["baseline"]["pass_rate"]["mean"], 0.0)
        self.assertEqual(summary["orchestra"]["pass_rate"]["mean"], 1.0)
        self.assertEqual(summary["orchestra"]["agent_runs"]["mean"], 2.0)
        self.assertEqual(summary["orchestra"]["pass_rate"]["per_repeat"], [1.0, 1.0])
        self.assertTrue(summary["orchestra"]["tokens"]["metered"])
        self.assertEqual(summary["orchestra"]["tokens"]["total"], 2 * 2 * 1100)
        self.assertEqual(payload["comparison"]["orchestra"]["token_ratio"], 2.0)
        self.assertEqual(payload["comparison"]["orchestra"]["verdict"], "better")

    def test_results_are_persisted_and_comparable(self):
        first = self.run_bench("baseline", mode="noop")
        second = self.run_bench("baseline", mode="oracle")
        target = self.repo / "ledger" / "bench"
        history = [json.loads(line) for line in (target / "history.jsonl").read_text().splitlines()]
        self.assertEqual([row["run_id"] for row in history], [first["meta"]["run_id"], second["meta"]["run_id"]])
        self.assertEqual(history[1]["configs"]["baseline"]["pass_mean"], 1.0)
        self.assertTrue((target / f"{first['meta']['run_id']}.md").exists())
        proc = cli(self.repo, "bench", "compare", first["meta"]["run_id"], second["meta"]["run_id"], "--json", now=None)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["configs"]["baseline"]["delta"], 1.0)
        proc = cli(self.repo, "bench", "history", now=None)
        self.assertIn("baseline", proc.stdout)

    def test_false_done_is_detected(self):
        # Passes the visible tests (partial chunk) but not the hidden ones (size <= 0).
        overfit = self.tmp / "overfit" / "listkit"
        overfit.mkdir(parents=True)
        (overfit / "chunks.py").write_text(
            "def chunked(items, size):\n"
            "    items = list(items)\n"
            "    return [items[i:i + size] for i in range(0, len(items), size)]\n",
            encoding="utf-8",
        )
        payload = self.run_bench("baseline", mode="oracle", extra_env={"FAKE_SOLUTION": str(overfit.parent)})
        row = payload["summary"]["baseline"]
        self.assertEqual(row["self_pass_rate"], 1.0)
        self.assertEqual(row["pass_rate"]["mean"], 0.0)
        self.assertEqual(row["false_done"]["count"], 1)
        self.assertEqual(row["false_done"]["rate_of_claimed"], 1.0)

    def test_noop_agent_claims_done_but_fails_its_own_tests(self):
        row = self.run_bench("baseline", mode="noop")["summary"]["baseline"]
        self.assertEqual((row["claimed_done_rate"], row["self_pass_rate"], row["false_done"]["count"]), (1.0, 0.0, 0))

    def test_unmetered_agent_is_not_free(self):
        payload = self.run_bench("baseline", mode="oracle", extra_env={"FAKE_UNMETERED": "1"})
        tokens = payload["summary"]["baseline"]["tokens"]
        self.assertFalse(tokens["metered"])
        self.assertIsNone(tokens["total"])
        self.assertEqual(tokens["unmetered_attempts"], 1)

    def test_critic_veto_precision(self):
        payload = self.run_bench("orchestra+critic", mode="oracle", extra_env={"FAKE_VERDICT": "refuted"})
        critic = payload["summary"]["orchestra+critic"]["critic"]
        # the delivered work is correct, so the veto is a false alarm
        self.assertEqual((critic["reviewed"], critic["vetoes"], critic["veto_hits"]), (1, 1, 0))
        self.assertEqual(critic["precision"], 0.0)

    def test_hidden_tests_are_invisible_to_the_agent(self):
        spy = self.tmp / "spy.txt"
        agent = self.tmp / "spy_agent.py"
        agent.write_text(
            "import pathlib\n"
            "# cwd is <workdir>/<attempt>/repo/.orchestra/worktrees/T-0001: search the whole attempt\n"
            "hits = [str(p) for p in pathlib.Path.cwd().parents[3].rglob('test_hidden_*')]\n"
            f"pathlib.Path({str(spy)!r}).write_text('\\n'.join(hits))\n",
            encoding="utf-8",
        )
        proc = cli(
            self.repo, "bench", "run", "--suite", SUITE, "--task", TASK, "--runs", "1", "--config", "baseline",
            "--agent-cmd", f"{{python}} {agent}", "--workdir", self.tmp / "work", "--json", now=None,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(spy.read_text(), "")


class Metering(unittest.TestCase):
    def test_read_usage(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "u.jsonl"
            self.assertFalse(read_usage(path)["metered"])
            path.write_text('{"metered": false, "reason": "x"}\n', encoding="utf-8")
            self.assertFalse(read_usage(path)["metered"])
            path.write_text(
                '{"input_tokens": 10, "output_tokens": 2, "cost_usd": 0.5}\n{"input_tokens": 5, "model": "m"}\nnot json\n',
                encoding="utf-8",
            )
            usage = read_usage(path)
            self.assertTrue(usage["metered"])
            self.assertEqual((usage["input_tokens"], usage["output_tokens"], usage["total_tokens"]), (15, 2, 17))
            self.assertEqual(usage["cost_usd"], 0.5)
            self.assertEqual(usage["models"], ["m"])

    def test_one_unmetered_round_poisons_the_sum(self):
        metered = {"metered": True, "calls": 1, "total_tokens": 10, "input_tokens": 10, "output_tokens": 0,
                   "cache_read_tokens": 0, "cache_write_tokens": 0, "cost_usd": 0.1, "models": []}
        self.assertEqual(combine([metered, metered])["total_tokens"], 20)
        self.assertFalse(combine([metered, {"metered": False}])["metered"])

    def test_loop_records_usage_on_agent_finished(self):
        # covered end to end by RunPipeline; here only the agent adapter contract
        import importlib.util

        spec = importlib.util.spec_from_file_location("agent_run", ROOT / "scripts" / "agent_run.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        row, text = module.claude_usage(json.dumps({
            "result": "done", "total_cost_usd": 0.12,
            "usage": {"input_tokens": 7, "output_tokens": 3, "cache_read_input_tokens": 100, "cache_creation_input_tokens": 5},
        }))
        self.assertEqual((row["input_tokens"], row["cache_read_tokens"], row["cost_usd"]), (7, 100, 0.12))
        self.assertEqual(text, "done")
        row, _ = module.codex_usage('{"type":"turn.completed","usage":{"input_tokens":4,"cached_input_tokens":1,"output_tokens":2}}\n')
        self.assertEqual((row["input_tokens"], row["output_tokens"]), (4, 2))


class Statistics(unittest.TestCase):
    def rows(self, config, outcomes):
        out = []
        for repeat, results in enumerate(outcomes, start=1):
            for index, ok in enumerate(results):
                out.append({
                    "config": config, "repeat": repeat, "task": f"t{index}", "tier": "easy", "kind": "patch",
                    "status": "ok", "hidden_ok": ok, "hidden_passed": int(ok), "hidden_total": 1, "self_ok": True,
                    "claimed_done": True, "false_done": not ok, "outside_scope": [], "agent_runs": 1,
                    "agent_seconds": 1.0, "wall_seconds": 1.0, "critic": None,
                    "usage": {"metered": True, "total_tokens": 100, "cost_usd": 0.01},
                })
        return out

    def test_mean_stdev_and_noise(self):
        results = self.rows("a", [[1, 0], [1, 0], [1, 0]]) + self.rows("b", [[1, 1], [1, 0], [0, 1]])
        summary = bench.summarize(results)
        self.assertEqual(summary["a"]["pass_rate"]["mean"], 0.5)
        self.assertEqual(summary["a"]["pass_rate"]["stdev"], 0.0)
        self.assertAlmostEqual(summary["b"]["pass_rate"]["mean"], 0.6667, places=3)
        self.assertEqual(summary["a"]["false_done"]["rate_of_claimed"], 0.5)
        self.assertEqual(summary["a"]["tokens"]["per_solved"], 200)
        verdict = bench.compare(summary, "a")["b"]
        self.assertEqual(verdict["verdict"], "within noise")


if __name__ == "__main__":
    unittest.main()
