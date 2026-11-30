"""`orchestra bench`: measure an architecture change before rolling it out.

One run = every selected task x every selected configuration x N repeats. Each attempt
gets a throwaway git repository built from the task's fixture, the agent works through
the same brief/prompt in every configuration, and the result is graded by **hidden
tests** that are copied in only after the agent has finished.

Configurations (bench/configs.json) differ in exactly one thing at a time:

* ``mode: single``  - one agent invocation, no gate, no retry: the baseline;
* ``mode: loop``    - the supervisor loop (gate feedback, dead approaches, retries);
* ``critic_cmd``    - an adversarial reviewer reads the delivered diff and may veto it;
* ``orchestra``     - TOML overrides written into the fixture's config/orchestra.toml;
* ``agent_env``     - extra environment for the agent (feature flags for an adapter).

Results go to ``ledger/bench/<run-id>.json`` (+ ``.md``) and one line per run is appended
to ``ledger/bench/history.jsonl``, so versions can be compared later. See docs/06-bench.md.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import __version__
from .gates import resolve_base
from .usage import USAGE_ENV, combine as combine_usage, read_usage

TIERS = ("easy", "medium", "hard")
KINDS = ("patch", "feature", "cross_module")
SCHEMA = 1
PROBE = Path(__file__).resolve().parent / "bench_probe.py"
IGNORE_NAMES = {".git", "__pycache__", ".orchestra", ".pytest_cache"}
VERDICT_ENV = "ORCHESTRA_VERDICT_FILE"
DEFAULT_VISIBLE = "{python} -m unittest discover -s tests -t ."


class BenchError(RuntimeError):
    pass


def _rmtree(path: Path) -> None:
    """Windows marks git object files read-only; clear the bit instead of leaking temp repos."""

    import stat

    def retry(func, target, *_exc):
        try:
            os.chmod(target, stat.S_IWRITE)
            func(target)
        except OSError:
            pass

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=retry)
    else:
        shutil.rmtree(path, onerror=retry)


# --------------------------------------------------------------------------
# suite
# --------------------------------------------------------------------------
def _files(root: Path) -> list[Path]:
    out = []
    for path in sorted(root.rglob("*")):
        if path.is_file() and not any(part in IGNORE_NAMES for part in path.relative_to(root).parts):
            out.append(path)
    return out


def _digest_tree(root: Path, h=None):
    h = h or hashlib.sha256()
    for path in _files(root):
        h.update(path.relative_to(root).as_posix().encode())
        h.update(b"\0")
        h.update(path.read_bytes().replace(b"\r\n", b"\n"))
        h.update(b"\0")
    return h


def load_task(task_dir: Path) -> dict:
    spec_path = task_dir / "task.json"
    try:
        spec = json.loads(spec_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BenchError(f"{spec_path}: {exc}") from exc
    problems = []
    for key in ("id", "title", "tier", "kind", "issue", "scope"):
        if not spec.get(key):
            problems.append(f"missing {key}")
    if spec.get("tier") not in TIERS:
        problems.append(f"tier must be one of {TIERS}")
    if spec.get("kind") not in KINDS:
        problems.append(f"kind must be one of {KINDS}")
    if spec.get("id") and spec["id"] != task_dir.name:
        problems.append(f"id {spec['id']!r} must equal the directory name {task_dir.name!r}")
    for sub in ("repo", "hidden", "solution"):
        if not (task_dir / sub).is_dir():
            problems.append(f"missing {sub}/")
    if problems:
        raise BenchError(f"{spec_path}: " + "; ".join(problems))
    spec.setdefault("visible", DEFAULT_VISIBLE)
    spec.setdefault("visible_tests", ["tests"])
    spec["dir"] = str(task_dir)
    spec["digest"] = _digest_tree(task_dir).hexdigest()[:16]
    return spec


def load_suite(suite: Path) -> list[dict]:
    root = Path(suite) / "tasks"
    if not root.is_dir():
        raise BenchError(f"no bench tasks under {root}")
    tasks = [load_task(path) for path in sorted(root.iterdir()) if path.is_dir()]
    if not tasks:
        raise BenchError(f"{root} has no tasks")
    return tasks


def suite_digest(tasks: list[dict]) -> str:
    h = hashlib.sha256()
    for task in tasks:
        h.update(f"{task['id']}={task['digest']};".encode())
    return h.hexdigest()[:16]


def load_configs(suite: Path) -> dict:
    path = Path(suite) / "configs.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BenchError(f"{path}: {exc}") from exc
    configs = {name: spec for name, spec in data.items() if not name.startswith("_")}
    for name, spec in configs.items():
        if spec.get("mode") not in ("single", "loop"):
            raise BenchError(f"config {name}: mode must be single or loop")
    return configs


def config_digest(spec: dict) -> str:
    return hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()[:12]


def select(tasks: list[dict], ids=None, tiers=None, kinds=None) -> list[dict]:
    picked = tasks
    if ids:
        wanted = set(ids)
        unknown = wanted - {task["id"] for task in tasks}
        if unknown:
            raise BenchError(f"unknown task(s): {', '.join(sorted(unknown))}")
        picked = [task for task in picked if task["id"] in wanted]
    if tiers:
        picked = [task for task in picked if task["tier"] in tiers]
    if kinds:
        picked = [task for task in picked if task["kind"] in kinds]
    if not picked:
        raise BenchError("no task matches the selection")
    return picked


# --------------------------------------------------------------------------
# fixture repositories
# --------------------------------------------------------------------------
def _quote(text: str) -> str:
    if os.name == "nt":
        return subprocess.list2cmdline([text])
    import shlex

    return shlex.quote(text)


def expand(text: str, python: str = sys.executable) -> str:
    orchestra_root = Path(__file__).resolve().parents[2]
    return text.replace("{python}", _quote(python)).replace("{orchestra}", str(orchestra_root))


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args], cwd=str(cwd), capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    if proc.returncode != 0:
        raise BenchError(f"git {' '.join(args)} failed in {cwd}: {proc.stderr.strip()}")
    return proc.stdout


def _copy_tree(src: Path, dst: Path) -> None:
    shutil.copytree(src, dst, dirs_exist_ok=True, ignore=shutil.ignore_patterns(*IGNORE_NAMES))


def _toml_value(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_toml_value(item) for item in value) + "]"
    raise BenchError(f"cannot write {value!r} to TOML")


def _toml(data: dict, prefix: str = "") -> str:
    lines: list[str] = []
    scalars = {k: v for k, v in data.items() if not isinstance(v, dict)}
    tables = {k: v for k, v in data.items() if isinstance(v, dict)}
    if prefix and scalars:
        lines.append(f"[{prefix}]")
    for key, value in scalars.items():
        lines.append(f"{key} = {_toml_value(value)}")
    if scalars:
        lines.append("")
    for key, value in tables.items():
        lines.append(_toml(value, f"{prefix}.{key}" if prefix else key))
    return "\n".join(lines)


def _merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def fixture_config(task: dict, spec: dict) -> dict:
    base = {
        "lease": {"default_ttl": 3600, "max_ttl": 28800},
        "scheduler": {"wip_limit": 4, "per_holder_limit": 2, "cooldown_minutes": 0},
        "budget": {"default_claim_cost": 0.0},
        "gates": {"impl": [], "merge": []},
        "paths": {"protected": ["config/**", "ledger/**"], "critical": []},
        "domains": {"core": {"paths": ["."], "owners": ["bench"]}},
    }
    return _merge(base, spec.get("orchestra") or {})


def prepare_repo(task: dict, spec: dict, dest: Path, python: str) -> dict:
    """Fixture -> git repo with orchestra state and one proposed task. Hidden tests stay out."""

    from .cli import Ctx

    task_dir = Path(task["dir"])
    dest.mkdir(parents=True, exist_ok=True)
    _copy_tree(task_dir / "repo", dest)
    (dest / "ISSUE.md").write_text(f"# {task['title']}\n\n{task['issue'].strip()}\n", encoding="utf-8")
    (dest / ".gitignore").write_text("__pycache__/\n*.pyc\n.orchestra/\n", encoding="utf-8")
    (dest / "config").mkdir(exist_ok=True)
    (dest / "config" / "orchestra.toml").write_text(_toml(fixture_config(task, spec)), encoding="utf-8")
    intents = dest / "ledger" / "intents"
    intents.mkdir(parents=True, exist_ok=True)
    (dest / "ledger" / "tasks").mkdir(parents=True, exist_ok=True)
    (intents / "I-0001.md").write_text("---\nsigned: true\nauthor: bench\n---\n\n# bench intent\n", encoding="utf-8")
    state = dest / ".orchestra"
    state.mkdir(exist_ok=True)
    (state / ".gitignore").write_text("*\n", encoding="utf-8")
    _git(dest, "init", "-q", "-b", "main")
    _git(dest, "config", "user.name", "bench")
    _git(dest, "config", "user.email", "bench@localhost")
    _git(dest, "config", "commit.gpgsign", "false")
    _git(dest, "add", "-A")
    _git(dest, "commit", "-q", "-m", "bench fixture")

    ctx = Ctx(argparse.Namespace(repo=str(dest), json=True))
    try:
        visible = expand(task["visible"], python)
        created = ctx.ledger.create(
            title=f"{task['title']} (the full issue is in ISSUE.md)",
            role=task.get("role", "patch"),
            domain="core",
            lineage="bench",
            paths=task["scope"],
            intent="I-0001",
            owner="bench",
            max_attempts=int(spec.get("max_rounds", 1)) if spec["mode"] == "loop" else 1,
            task_id="T-0001",
            acceptance=[f"A1|check|{visible}|visible tests; hidden tests grade the result"],
        )
    finally:
        ctx.close()
    return created


# --------------------------------------------------------------------------
# one attempt
# --------------------------------------------------------------------------
def _argv(command: str, python: str) -> list[str]:
    from .runner import split_command

    return split_command(expand(command, python))


def _fill(argv: list[str], prepared: dict, task_id: str, extra: dict | None = None) -> list[str]:
    out = []
    for token in argv:
        token = (
            token.replace("{worktree}", prepared["worktree"]).replace("{brief}", prepared["brief"]).replace("{task}", task_id)
        )
        for key, value in (extra or {}).items():
            token = token.replace("{" + key + "}", value)
        out.append(token)
    return out


def _run_single(ctx, task_id: str, argv: list[str], timeout: float, env_extra: dict) -> dict:
    from .runner import claim_task, create_worktree, reset_worktree, run_agent

    task = ctx.ledger.load(task_id)
    claim_task(ctx, task, "bench")
    ctx.ledger.transition(task_id, "in_progress", actor="bench", note="single agent")
    prepared = create_worktree(ctx, task)
    reset_worktree(Path(prepared["worktree"]), resolve_base(ctx.repo))
    started = time.monotonic()
    run = run_agent(
        _fill(argv, prepared, task_id),
        worktree=Path(prepared["worktree"]),
        timeout=timeout,
        env_extra=env_extra,
        usage_file=ctx.repo / ".orchestra" / "usage" / f"{task_id}-single.jsonl",
    )
    seconds = round(time.monotonic() - started, 2)
    ctx.store.event(
        "agent.finished", task_id=task_id, actor="bench", exit=run["exit"], timed_out=run["timed_out"], seconds=seconds
    )
    return {
        "prepared": prepared,
        "agent_runs": 1,
        "agent_seconds": seconds,
        "usage": run["usage"],
        "claimed_done": run["exit"] == 0 and not run["timed_out"],
        "outcome": "timeout" if run["timed_out"] else f"exit {run['exit']}",
        "rounds": [{"exit": run["exit"], "timed_out": run["timed_out"], "seconds": seconds}],
    }


def _run_loop(ctx, task_id: str, argv: list[str], timeout: float, env_extra: dict, max_rounds: int) -> dict:
    from .loop import run_loop
    from .runner import create_worktree

    started = time.monotonic()
    summary = run_loop(
        ctx,
        max_rounds=max_rounds,
        idle_sleep=0.0,
        agent_command=argv,
        env_extra=env_extra,
        holder="bench",
        timeout=timeout,
        log=lambda _message: None,
    )
    seconds = round(time.monotonic() - started, 2)
    task = ctx.ledger.load(task_id)
    prepared = create_worktree(ctx, task)
    rounds = [
        {
            "exit": item.get("agent_exit"),
            "outcome": item.get("outcome"),
            "gate_ok": item.get("gate_ok"),
            "failed_steps": item.get("failed_steps"),
            "seconds": item.get("agent_seconds"),
        }
        for item in summary["rounds"]
    ]
    return {
        "prepared": prepared,
        "agent_runs": summary.get("agent_runs", 0),
        "agent_seconds": seconds,
        "usage": summary.get("usage") or combine_usage([]),
        "claimed_done": task["state"] == "review",
        "outcome": task["state"],
        "rounds": rounds,
    }


def _snapshot(src: Path, dst: Path) -> None:
    if dst.exists():
        _rmtree(dst)
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns(*IGNORE_NAMES))


def changed_paths(fixture: Path, delivered: Path) -> list[str]:
    """Files that differ between the fixture and what the agent delivered."""

    def table(root: Path) -> dict:
        return {
            p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
            for p in _files(root)
        }

    before, after = table(fixture), table(delivered)
    skip = ("notes/", "ledger/", "config/", "ISSUE.md", ".gitignore")
    out = sorted(path for path in set(before) | set(after) if before.get(path) != after.get(path))
    return [path for path in out if not path.startswith(skip)]


def _within(path: str, scopes: list[str]) -> bool:
    for scope in scopes:
        scope = scope.rstrip("/")
        if path == scope or path.startswith(scope + "/"):
            return True
    return False


def _run_tests_cmd(command: str, cwd: Path, timeout: float) -> dict:
    env = dict(os.environ)
    env.pop(USAGE_ENV, None)
    try:
        proc = subprocess.run(
            command, cwd=str(cwd), shell=True, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, env=env,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "exit": None, "tail": f"timed out after {timeout}s"}
    tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-3:]
    return {"ok": proc.returncode == 0, "exit": proc.returncode, "tail": " | ".join(tail)}


def run_hidden(task: dict, tree: Path, python: str, timeout: float = 600.0) -> dict:
    """Copy the hidden tests into ``tree`` and run them through bench_probe.py."""

    hidden = tree / "_bench_hidden"
    if hidden.exists():
        shutil.rmtree(hidden)
    _copy_tree(Path(task["dir"]) / "hidden", hidden)
    env = dict(os.environ)
    env.pop(USAGE_ENV, None)
    try:
        proc = subprocess.run(
            [python, str(PROBE), str(hidden), str(tree)],
            cwd=str(tree), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, env=env,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "ran": 0, "passed": 0, "error": f"timed out after {timeout}s"}
    line = (proc.stdout or "").strip().splitlines()[-1:] or [""]
    try:
        result = json.loads(line[0])
    except ValueError:
        return {"ok": False, "ran": 0, "passed": 0, "error": (proc.stderr or "probe produced no result")[-500:]}
    return result


def evaluate(task: dict, delivered: Path, python: str, timeout: float = 600.0) -> dict:
    """Grade a delivered tree: restore the original visible tests, run them, then the hidden ones."""

    fixture = Path(task["dir"]) / "repo"
    changed = changed_paths(fixture, delivered)
    outside = [path for path in changed if not _within(path, task["scope"])]
    for rel in task.get("visible_tests") or []:
        target = delivered / rel
        if target.exists():
            shutil.rmtree(target) if target.is_dir() else target.unlink()
        source = fixture / rel
        if source.is_dir():
            _copy_tree(source, target)
        elif source.exists():
            shutil.copy2(source, target)
    visible = _run_tests_cmd(expand(task["visible"], python), delivered, timeout)
    hidden = run_hidden(task, delivered, python, timeout)
    return {"changed": changed, "outside_scope": outside, "visible": visible, "hidden": hidden}


def run_critic(spec: dict, task: dict, prepared: dict, python: str, timeout: float, verdict_file: Path) -> dict:
    from .runner import run_agent

    if verdict_file.exists():
        verdict_file.unlink()
    argv = _fill(_argv(spec["critic_cmd"], python), prepared, "T-0001", {"verdict": str(verdict_file)})
    env = dict(spec.get("agent_env") or {})
    env[VERDICT_ENV] = str(verdict_file)
    started = time.monotonic()
    run = run_agent(
        argv, worktree=Path(prepared["worktree"]), timeout=timeout, env_extra=env,
        usage_file=verdict_file.with_suffix(".usage.jsonl"),
    )
    verdict = None
    evidence = ""
    if verdict_file.exists():
        try:
            data = json.loads(verdict_file.read_text(encoding="utf-8"))
            verdict = str(data.get("verdict") or "").lower() or None
            evidence = str(data.get("evidence") or "")[:500]
        except ValueError:
            verdict = None
    if verdict not in ("refuted", "confirmed"):
        verdict = None
    return {
        "verdict": verdict,
        "veto": verdict == "refuted",
        "evidence": evidence,
        "exit": run["exit"],
        "seconds": round(time.monotonic() - started, 2),
        "usage": run["usage"],
    }


def run_attempt(task: dict, config_name: str, spec: dict, repeat: int, *, workdir: Path, agent_cmd: str,
                python: str, timeout: float, keep: bool) -> dict:
    from .cli import Ctx

    slug = f"{task['id']}--{config_name}--r{repeat}".replace("/", "_")
    root = workdir / slug
    if root.exists():
        _rmtree(root)
    repo = root / "repo"
    record: dict = {
        "task": task["id"],
        "tier": task["tier"],
        "kind": task["kind"],
        "config": config_name,
        "repeat": repeat,
        "task_digest": task["digest"],
    }
    started = time.monotonic()
    try:
        prepare_repo(task, spec, repo, python)
        command = spec.get("agent_cmd") or agent_cmd
        if not command:
            raise BenchError("no agent command: pass --agent-cmd or set agent_cmd in the config")
        argv = _argv(command, python)
        env_extra = {key: str(value) for key, value in (spec.get("agent_env") or {}).items()}
        ctx = Ctx(argparse.Namespace(repo=str(repo), json=True))
        try:
            if spec["mode"] == "single":
                run = _run_single(ctx, "T-0001", argv, timeout, env_extra)
            else:
                run = _run_loop(ctx, "T-0001", argv, timeout, env_extra, int(spec.get("max_rounds", 3)))
        finally:
            ctx.close()
        delivered = root / "delivered"
        _snapshot(Path(run["prepared"]["worktree"]), delivered)
        critic = None
        critic_cmd = spec.get("critic_cmd") or (f"{command} --critic" if spec.get("critic") else None)
        if critic_cmd and run["claimed_done"]:
            critic = run_critic(
                {**spec, "critic_cmd": critic_cmd}, task, run["prepared"], python, timeout, root / "verdict.json"
            )
        grade = evaluate(task, delivered, python)
        hidden_ok = bool(grade["hidden"].get("ok"))
        usage_parts = [run["usage"]] + ([critic["usage"]] if critic else [])
        record.update(
            {
                "status": "ok",
                "outcome": run["outcome"],
                "claimed_done": run["claimed_done"],
                "self_ok": grade["visible"]["ok"],
                "hidden_ok": hidden_ok,
                "hidden_passed": grade["hidden"].get("passed", 0),
                "hidden_total": grade["hidden"].get("ran", 0),
                "hidden_failed": grade["hidden"].get("failed_ids", [])[:20],
                "false_done": bool(run["claimed_done"] and grade["visible"]["ok"] and not hidden_ok),
                "agent_runs": run["agent_runs"],
                "rounds": run["rounds"],
                "agent_seconds": run["agent_seconds"],
                "usage": combine_usage(usage_parts),
                "changed": grade["changed"][:50],
                "outside_scope": grade["outside_scope"][:50],
                "critic": critic and {k: v for k, v in critic.items() if k != "usage"},
            }
        )
    except BenchError as exc:
        record.update({"status": "error", "error": str(exc)})
    except Exception as exc:  # noqa: BLE001 - one broken attempt must not lose the whole run
        record.update({"status": "error", "error": f"{type(exc).__name__}: {exc}"})
    record["wall_seconds"] = round(time.monotonic() - started, 2)
    if not keep:
        _rmtree(root)
    else:
        record["workdir"] = str(root)
    return record


# --------------------------------------------------------------------------
# statistics
# --------------------------------------------------------------------------
def _mean(values):
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def _stdev(values):
    values = [v for v in values if v is not None]
    if len(values) < 2:
        return None
    mean = sum(values) / len(values)
    return math.sqrt(sum((v - mean) ** 2 for v in values) / (len(values) - 1))


def _rate(part: int, whole: int):
    return round(part / whole, 4) if whole else None


def _r(value, digits=4):
    return None if value is None else round(value, digits)


def summarize(results: list[dict]) -> dict:
    by_config: dict[str, list[dict]] = {}
    for row in results:
        by_config.setdefault(row["config"], []).append(row)
    out = {}
    for name, rows in by_config.items():
        good = [row for row in rows if row.get("status") == "ok"]
        repeats = sorted({row["repeat"] for row in rows})
        per_repeat = []
        for rep in repeats:
            subset = [row for row in good if row["repeat"] == rep]
            if subset:
                per_repeat.append(sum(1 for row in subset if row["hidden_ok"]) / len(subset))
        claimed = [row for row in good if row["claimed_done"]]
        usages = [row["usage"] for row in good]
        metered = bool(usages) and all(u.get("metered") for u in usages)
        tokens = [u.get("total_tokens") for u in usages] if metered else []
        costs = [u.get("cost_usd") for u in usages] if metered else []
        solved = sum(1 for row in good if row["hidden_ok"])
        reviewed = [row for row in good if row.get("critic") and row["critic"].get("verdict")]
        vetoes = [row for row in reviewed if row["critic"]["veto"]]
        hits = [row for row in vetoes if not row["hidden_ok"]]
        bad_reviewed = [row for row in reviewed if not row["hidden_ok"]]
        tiers = {}
        for tier in TIERS:
            subset = [row for row in good if row["tier"] == tier]
            if subset:
                tiers[tier] = _rate(sum(1 for row in subset if row["hidden_ok"]), len(subset))
        kinds = {}
        for kind in KINDS:
            subset = [row for row in good if row["kind"] == kind]
            if subset:
                kinds[kind] = _rate(sum(1 for row in subset if row["hidden_ok"]), len(subset))
        per_task: dict[str, list[int]] = {}
        for row in good:
            per_task.setdefault(row["task"], []).append(1 if row["hidden_ok"] else 0)
        total_tokens = sum(t for t in tokens if t is not None) if tokens and None not in tokens else None
        total_cost = sum(c for c in costs if c is not None) if costs and None not in costs else None
        out[name] = {
            "attempts": len(rows),
            "errors": len(rows) - len(good),
            "repeats": len(per_repeat),
            "pass_rate": {
                "mean": _r(_mean(per_repeat)),
                "stdev": _r(_stdev(per_repeat)),
                "min": _r(min(per_repeat)) if per_repeat else None,
                "max": _r(max(per_repeat)) if per_repeat else None,
                "per_repeat": [_r(v) for v in per_repeat],
            },
            "hidden_test_fraction": _r(
                _mean([row["hidden_passed"] / row["hidden_total"] for row in good if row["hidden_total"]])
            ),
            "self_pass_rate": _rate(sum(1 for row in good if row["self_ok"]), len(good)),
            "claimed_done_rate": _rate(len(claimed), len(good)),
            "false_done": {
                "count": sum(1 for row in good if row["false_done"]),
                "rate_of_claimed": _rate(sum(1 for row in claimed if row["false_done"]), len(claimed)),
            },
            "scope_violations": sum(1 for row in good if row["outside_scope"]),
            "agent_runs": {"mean": _r(_mean([row["agent_runs"] for row in good]), 2), "total": sum(row["agent_runs"] for row in good)},
            "seconds": {
                "mean_agent": _r(_mean([row["agent_seconds"] for row in good]), 1),
                "mean_wall": _r(_mean([row["wall_seconds"] for row in good]), 1),
                "total_agent": _r(sum(row["agent_seconds"] for row in good), 1),
            },
            "tokens": {
                "metered": metered,
                "unmetered_attempts": sum(1 for u in usages if not u.get("metered")),
                "total": total_tokens,
                "mean": _r(_mean(tokens), 0) if total_tokens is not None else None,
                "per_solved": _r(total_tokens / solved, 0) if total_tokens is not None and solved else None,
                "cost_usd": _r(total_cost, 6) if total_cost is not None else None,
                "cost_per_solved": _r(total_cost / solved, 6) if total_cost is not None and solved else None,
            },
            "critic": {
                "reviewed": len(reviewed),
                "vetoes": len(vetoes),
                "veto_hits": len(hits),
                "precision": _rate(len(hits), len(vetoes)),
                "recall": _rate(len(hits), len(bad_reviewed)),
            }
            if reviewed
            else None,
            "by_tier": tiers,
            "by_kind": kinds,
            "per_task": {task: f"{sum(v)}/{len(v)}" for task, v in sorted(per_task.items())},
        }
    return out


def compare(summary: dict, baseline: str) -> dict:
    """Each config against the baseline: pass-rate delta with a 2-standard-error noise band."""

    base = summary.get(baseline)
    if not base:
        return {}
    out = {}
    for name, row in summary.items():
        if name == baseline:
            continue
        a, b = base["pass_rate"], row["pass_rate"]
        delta = None if a["mean"] is None or b["mean"] is None else round(b["mean"] - a["mean"], 4)
        band = None
        if a["stdev"] is not None and b["stdev"] is not None and base["repeats"] and row["repeats"]:
            band = round(2 * math.sqrt(a["stdev"] ** 2 / base["repeats"] + b["stdev"] ** 2 / row["repeats"]), 4)
        verdict = "unknown (need >= 2 repeats each)"
        if delta is not None and band is not None:
            verdict = "better" if delta > band else "worse" if delta < -band else "within noise"
        ta, tb = base["tokens"]["total"], row["tokens"]["total"]
        sa, sb = base["seconds"]["total_agent"], row["seconds"]["total_agent"]
        out[name] = {
            "baseline": baseline,
            "pass_rate_delta": delta,
            "noise_band": band,
            "verdict": verdict,
            "token_ratio": round(tb / ta, 3) if ta and tb is not None else None,
            "agent_time_ratio": round(sb / sa, 3) if sa and sb is not None else None,
            "false_done_delta": None
            if base["false_done"]["rate_of_claimed"] is None or row["false_done"]["rate_of_claimed"] is None
            else round(row["false_done"]["rate_of_claimed"] - base["false_done"]["rate_of_claimed"], 4),
        }
    return out


# --------------------------------------------------------------------------
# persistence
# --------------------------------------------------------------------------
def _orchestra_commit(repo: Path) -> dict:
    root = Path(__file__).resolve().parents[2]
    for candidate in (root, repo):
        proc = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(candidate), capture_output=True, text=True)
        if proc.returncode == 0:
            dirty = subprocess.run(
                ["git", "status", "--porcelain", "--", "src", "scripts", "tools"],
                cwd=str(candidate), capture_output=True, text=True,
            )
            return {"commit": proc.stdout.strip()[:12], "dirty": bool(dirty.stdout.strip())}
    return {"commit": None, "dirty": None}


def bench_dir(repo: Path, out: str | None) -> Path:
    return Path(out) if out else Path(repo) / "ledger" / "bench"


def save_run(target: Path, payload: dict) -> dict:
    target.mkdir(parents=True, exist_ok=True)
    run_id = payload["meta"]["run_id"]
    json_path = target / f"{run_id}.json"
    json_path.write_text(json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    md_path = target / f"{run_id}.md"
    md_path.write_text(render(payload), encoding="utf-8")
    line = {
        "run_id": run_id,
        "at": payload["meta"]["finished"],
        "version": payload["meta"]["orchestra_version"],
        "commit": payload["meta"]["orchestra"]["commit"],
        "dirty": payload["meta"]["orchestra"]["dirty"],
        "label": payload["meta"]["label"],
        "suite": payload["meta"]["suite_digest"],
        "tasks": len(payload["meta"]["tasks"]),
        "repeats": payload["meta"]["repeats"],
        "configs": {
            name: {
                "config_digest": payload["meta"]["configs"][name]["digest"],
                "pass_mean": row["pass_rate"]["mean"],
                "pass_stdev": row["pass_rate"]["stdev"],
                "false_done": row["false_done"]["rate_of_claimed"],
                "tokens": row["tokens"]["total"],
                "cost_usd": row["tokens"]["cost_usd"],
                "agent_runs": row["agent_runs"]["mean"],
                "agent_seconds": row["seconds"]["total_agent"],
                "critic_precision": (row.get("critic") or {}).get("precision"),
                "errors": row["errors"],
            }
            for name, row in payload["summary"].items()
        },
    }
    with (target / "history.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(line, sort_keys=True, ensure_ascii=False) + "\n")
    return {"json": str(json_path), "markdown": str(md_path), "history": str(target / "history.jsonl")}


def load_history(target: Path) -> list[dict]:
    path = target / "history.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def load_run(target: Path, run_id: str) -> dict:
    path = target / f"{run_id}.json"
    if not path.exists():
        matches = sorted(target.glob(f"{run_id}*.json"))
        if len(matches) != 1:
            raise BenchError(f"no single bench run matches {run_id!r} in {target}")
        path = matches[0]
    return json.loads(path.read_text(encoding="utf-8"))


def _pct(value) -> str:
    return "-" if value is None else f"{value * 100:.1f}%"


def _num(value) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:,.2f}"
    return f"{value:,}"


def render(payload: dict) -> str:
    meta, summary, comparison = payload["meta"], payload["summary"], payload.get("comparison") or {}
    lines = [
        f"# Bench run {meta['run_id']}",
        "",
        f"- orchestra {meta['orchestra_version']} @ {meta['orchestra']['commit'] or '?'}"
        + (" (dirty)" if meta["orchestra"]["dirty"] else ""),
        f"- label: {meta['label'] or '-'}",
        f"- suite digest {meta['suite_digest']}, {len(meta['tasks'])} tasks x {meta['repeats']} repeats",
        f"- agent: `{meta['agent_cmd'] or '(per config)'}`",
        f"- {meta['started']} -> {meta['finished']}",
        "",
        "| config | pass (mean ± sd) | per repeat | hidden-test fraction | false done | agent runs | tokens | cost $ | agent s | critic precision | errors |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for name, row in summary.items():
        pr = row["pass_rate"]
        sd = "" if pr["stdev"] is None else f" ± {pr['stdev'] * 100:.1f}"
        critic = row.get("critic") or {}
        critic_cell = (
            f"{_pct(critic.get('precision'))} ({critic.get('veto_hits', 0)}/{critic.get('vetoes', 0)} vetoes hit, {critic.get('reviewed', 0)} reviewed)"
            if critic
            else "-"
        )
        cost = row["tokens"]["cost_usd"]
        lines.append(
            f"| {name} | {_pct(pr['mean'])}{sd} | {', '.join(_pct(v) for v in pr['per_repeat'])} | "
            f"{_pct(row['hidden_test_fraction'])} | {_pct(row['false_done']['rate_of_claimed'])} | "
            f"{_num(row['agent_runs']['mean'])} | "
            f"{_num(row['tokens']['total']) if row['tokens']['metered'] else 'unmetered'} | {'-' if cost is None else f'{cost:.4f}'} | "
            f"{_num(row['seconds']['total_agent'])} | {critic_cell} | {row['errors']} |"
        )
    if comparison:
        lines += ["", "## Against the baseline", "", "| config | Δ pass | noise band (2 SE) | verdict | token ratio | time ratio |", "| --- | --- | --- | --- | --- | --- |"]
        for name, row in comparison.items():
            delta = "-" if row["pass_rate_delta"] is None else f"{row['pass_rate_delta'] * 100:+.1f} pts"
            band = "-" if row["noise_band"] is None else f"±{row['noise_band'] * 100:.1f} pts"
            lines.append(
                f"| {name} | {delta} | {band} | {row['verdict']} | {_num(row['token_ratio'])} | {_num(row['agent_time_ratio'])} |"
            )
    lines += ["", "## By tier and kind", "", "| config | " + " | ".join(TIERS + KINDS) + " |", "| --- |" + " --- |" * (len(TIERS) + len(KINDS))]
    for name, row in summary.items():
        cells = [_pct(row["by_tier"].get(t)) for t in TIERS] + [_pct(row["by_kind"].get(k)) for k in KINDS]
        lines.append(f"| {name} | " + " | ".join(cells) + " |")
    lines += ["", "## Per task (hidden tests passed / attempts)", ""]
    names = list(summary)
    lines.append("| task | tier | kind | " + " | ".join(names) + " |")
    lines.append("| --- | --- | --- |" + " --- |" * len(names))
    for task in meta["tasks"]:
        lines.append(
            f"| {task['id']} | {task['tier']} | {task['kind']} | "
            + " | ".join(summary[n]["per_task"].get(task["id"], "-") for n in names)
            + " |"
        )
    errors = [row for row in payload["results"] if row.get("status") != "ok"]
    if errors:
        lines += ["", "## Errors (infrastructure, not verdicts)", ""]
        lines += [f"- {row['task']} / {row['config']} / r{row['repeat']}: {row.get('error')}" for row in errors[:30]]
    unmetered = [name for name, row in summary.items() if not row["tokens"]["metered"]]
    if unmetered:
        lines += [
            "",
            f"Token cost is unknown for: {', '.join(unmetered)}. The agent did not write ORCHESTRA_USAGE_FILE "
            "(docs/06-bench.md §4); cost comparisons are not possible for those configs.",
        ]
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------
# entry points used by the CLI
# --------------------------------------------------------------------------
def run_bench(
    *,
    repo: Path,
    suite: Path,
    config_names: list[str] | None,
    task_ids=None,
    tiers=None,
    kinds=None,
    repeats: int = 3,
    agent_cmd: str | None = None,
    timeout: float = 1800.0,
    jobs: int = 1,
    label: str = "",
    out: str | None = None,
    keep: bool = False,
    workdir: str | None = None,
    baseline: str | None = None,
    python: str = sys.executable,
    log=print,
) -> dict:
    tasks = select(load_suite(suite), task_ids, tiers, kinds)
    configs = load_configs(suite)
    names = config_names or [name for name, spec in configs.items() if spec.get("default", True)]
    unknown = [name for name in names if name not in configs]
    if unknown:
        raise BenchError(f"unknown config(s): {', '.join(unknown)} (known: {', '.join(configs)})")
    if repeats < 1:
        raise BenchError("--runs must be >= 1")
    started_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    run_id = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + "-" + hashlib.sha256(os.urandom(8)).hexdigest()[:6]
    base_dir = Path(workdir) if workdir else Path(tempfile.mkdtemp(prefix="orchestra-bench-"))
    base_dir.mkdir(parents=True, exist_ok=True)

    # Interleave configs within each repeat, so slow drift (model load, rate limits)
    # hits every configuration alike instead of the one that happened to run last.
    plan = [(rep, task, name) for rep in range(1, repeats + 1) for task in tasks for name in names]
    log(f"bench {run_id}: {len(tasks)} tasks x {len(names)} configs x {repeats} repeats = {len(plan)} attempts")

    def one(item):
        rep, task, name = item
        row = run_attempt(
            task, name, configs[name], rep, workdir=base_dir, agent_cmd=agent_cmd or "", python=python,
            timeout=timeout, keep=keep,
        )
        status = "ERROR " + row.get("error", "") if row.get("status") != "ok" else ("PASS" if row["hidden_ok"] else "fail")
        log(f"  r{rep} {task['id']:<28} {name:<18} {status}")
        return row

    if jobs > 1:
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            results = list(pool.map(one, plan))
    else:
        results = [one(item) for item in plan]
    if not keep and not workdir:
        _rmtree(base_dir)

    summary = summarize(results)
    base_name = baseline or next((n for n in names if configs[n]["mode"] == "single"), names[0])
    payload = {
        "schema": SCHEMA,
        "meta": {
            "run_id": run_id,
            "label": label,
            "started": started_iso,
            "finished": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "orchestra_version": __version__,
            "orchestra": _orchestra_commit(repo),
            "suite": str(suite),
            "suite_digest": suite_digest(tasks),
            "tasks": [{"id": t["id"], "tier": t["tier"], "kind": t["kind"], "digest": t["digest"]} for t in tasks],
            "configs": {name: {"spec": configs[name], "digest": config_digest(configs[name])} for name in names},
            "repeats": repeats,
            "agent_cmd": agent_cmd,
            "timeout": timeout,
            "jobs": jobs,
            "host": {"platform": platform.platform(), "python": platform.python_version()},
        },
        "results": results,
        "summary": summary,
        "comparison": compare(summary, base_name),
    }
    payload["files"] = save_run(bench_dir(repo, out), payload)
    return payload


def validate_suite(suite: Path, task_ids=None, python: str = sys.executable, log=print) -> dict:
    """Every task must be red on the fixture and green with the reference solution.

    A hidden test that already passes cannot tell a fix from no fix, and one that fails on
    the reference solution grades every agent as wrong.
    """

    tasks = select(load_suite(suite), task_ids)
    rows = []
    for task in tasks:
        problems = []
        with tempfile.TemporaryDirectory(prefix="bench-validate-") as tmp:
            red = Path(tmp) / "red"
            _copy_tree(Path(task["dir"]) / "repo", red)
            red_grade = evaluate(task, red, python)
            green = Path(tmp) / "green"
            _copy_tree(Path(task["dir"]) / "repo", green)
            _copy_tree(Path(task["dir"]) / "solution", green)
            green_grade = evaluate(task, green, python)
        if red_grade["hidden"].get("ok"):
            problems.append("hidden tests already pass on the fixture")
        if not red_grade["hidden"].get("ran"):
            problems.append("hidden tests did not run on the fixture: " + str(red_grade["hidden"].get("error", "")))
        if not green_grade["hidden"].get("ok"):
            problems.append(
                f"reference solution fails hidden tests ({green_grade['hidden'].get('passed')}/{green_grade['hidden'].get('ran')}): "
                + ", ".join(green_grade["hidden"].get("failed_ids", [])[:5])
                + str(green_grade["hidden"].get("error", ""))
            )
        if not green_grade["visible"]["ok"]:
            problems.append("reference solution fails the visible tests: " + green_grade["visible"]["tail"])
        outside = green_grade["outside_scope"]
        if outside:
            problems.append(f"reference solution edits outside scope: {', '.join(outside)}")
        row = {
            "task": task["id"],
            "tier": task["tier"],
            "kind": task["kind"],
            "ok": not problems,
            "fixture_visible_ok": red_grade["visible"]["ok"],
            "fixture_hidden": f"{red_grade['hidden'].get('passed', 0)}/{red_grade['hidden'].get('ran', 0)}",
            "solution_hidden": f"{green_grade['hidden'].get('passed', 0)}/{green_grade['hidden'].get('ran', 0)}",
            "problems": problems,
        }
        rows.append(row)
        log(f"  {'ok ' if row['ok'] else 'BAD'} {task['id']:<30} fixture {row['fixture_hidden']:<6} solution {row['solution_hidden']:<6} "
            + ("; ".join(problems)))
    return {"ok": all(row["ok"] for row in rows), "tasks": rows, "suite_digest": suite_digest(tasks)}
