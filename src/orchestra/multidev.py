"""Multi-developer bench: several developers, each with agents, sharing one trunk (docs/17 §7.3).

The question it answers: with the same work arriving the same way, which cross-domain
policy (``issue`` or ``split``, see ``board.py``) leaves a correct trunk at the lowest cost
in blocking, review time and agent time? ``none`` is today's behaviour (no cross-machine
coordination, author-only approval) and is reported for reference. ``ghflow`` is the
baseline to beat (docs/17 §10): GitHub flow with CODEOWNERS and a merge queue - no claims,
every touched domain's owner reviews the whole PR, the queue retests on the latest trunk.
``stack`` is issue mode plus building on a gated issue and per-domain partial review.

This is a discrete-time simulation, deliberately honest about what it is:

* The *policy* is the real code: every claim, issue, split, grant, release and merge
  check goes through the pure functions in ``board.py`` (the same ones the git-backed
  board runs). ``--git-board`` routes them through a real bare origin and per-developer
  clones instead of an in-memory dict, to show the two give the same result.
* The *agents* are scripted. A unit of work writes pre-authored file contents
  (``writes``), picking the variant that matches what was on trunk when it started -
  so an agent that started before an interface change writes code against the old
  interface, exactly the stale-context failure that produces logical conflicts.
* The *tests* are real: every gate runs the scenario's visible tests on the candidate
  trunk, and the score is the hidden tests run on the final trunk.
* The *humans* are a model: each developer is online for a window of the day and reviews
  FIFO; review time is proportional to the diff size (k, 2026-11-29: assume a review takes
  time proportional to the amount of work). Grants cost a short fixed review.

What the numbers can and cannot say is in docs/17 §7.3 and docs/00 (E7-E9).
"""

from __future__ import annotations

import difflib
import hashlib
import json
import math
import os
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from . import board as B
from .paths import is_within, normalize

TICK = 0.25                  # hours
T0 = 1_700_000_000.0         # board epoch for simulated hour 0
LIMIT_HOURS = 7 * 24
MAX_REWORK = 3
REWORK_FACTOR = 0.5          # a rework (rebase + fix) costs half the original work
MIN_REVIEW_MINUTES = 2.0
MINUTES_PER_LINE = 0.5
GRANT_MINUTES_BASE = 2.0
GRANT_MINUTES_PER_FILE = 1.0
# Probability that an agent's rework after someone else's change resolves it wrongly: it keeps
# its own side (re-applies what it wrote against the old trunk). An assumption, not a measurement;
# 0 reproduces the earlier "rework always succeeds" model. See docs/17 §10.
RESOLVE_ERROR = 0.3
MODES = ("none", "ghflow", "issue", "stack", "split")
ISSUE_MODES = ("issue", "stack")   # stack = issue + building on a gated issue (docs/17 §10.4)
UNCOORDINATED = ("none", "ghflow")   # no shared board: plain git, conflicts found at gate / merge


# --------------------------------------------------------------------------
# scenario
# --------------------------------------------------------------------------
def load_scenarios(root: Path, only: list[str] | None = None) -> list[dict]:
    out = []
    for path in sorted(Path(root).glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if only and data["id"] not in only:
            continue
        out.append(data)
    if only and len(out) != len(set(only)):
        missing = set(only) - {s["id"] for s in out}
        raise ValueError(f"unknown scenario(s): {sorted(missing)}")
    return out


def scenario_digest(scenarios: list[dict]) -> str:
    text = json.dumps(scenarios, sort_keys=True).encode("utf-8")
    return "sha256:" + hashlib.sha256(text).hexdigest()[:16]


def is_cross(scenario: dict, item: dict) -> bool:
    pol = _policy(scenario, "issue")
    doms = [d for d in pol.domains_for(item.get("needs") or item["scope"]) if d != B.UNOWNED]
    return len(doms) > 1


def _policy(scenario: dict, mode: str) -> B.Policy:
    coordination = {**B.DEFAULT_COORDINATION, **scenario.get("coordination", {})}
    return B.Policy(
        domains={k: {"paths": [normalize(p) for p in v["paths"]], "owners": list(v["owners"])}
                 for k, v in scenario["domains"].items()},
        interfaces=tuple(scenario.get("interfaces", [])),
        mode=mode if mode in B.MODES else "issue",
        stack=mode == "stack",
        task_ttl=int(coordination["task_ttl"]), issue_ttl=int(coordination["issue_ttl"]),
        issue_max_block=int(coordination["issue_max_block"]), grant_ttl=int(coordination["grant_ttl"]),
        grant_max_files=int(coordination["grant_max_files"]),
    )


# --------------------------------------------------------------------------
# test runner (cached by content)
# --------------------------------------------------------------------------
class Tester:
    def __init__(self, workdir: Path) -> None:
        self.workdir = Path(workdir)
        self.cache: dict[str, bool] = {}
        self.runs = 0

    def _materialise(self, files: dict) -> Path:
        target = Path(tempfile.mkdtemp(prefix="md-", dir=str(self.workdir)))
        for rel, content in files.items():
            path = target / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        return target

    def run(self, files: dict, module: str | None = None) -> bool:
        key = hashlib.sha256(json.dumps([sorted(files.items()), module]).encode()).hexdigest()
        if key in self.cache:
            return self.cache[key]
        target = self._materialise(files)
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH",)}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        args = [sys.executable, "-m", "unittest"]
        args += ["-q", module] if module else ["discover", "-q", "-s", "tests", "-t", "."]
        try:
            proc = subprocess.run(args, cwd=str(target), env=env, capture_output=True, timeout=120)
            # 5 = "no tests ran" (Python 3.12+): a scenario without visible tests is not a failure
            ok = proc.returncode == 0 or (module is None and proc.returncode == 5)
        except subprocess.TimeoutExpired:
            ok = False
        shutil.rmtree(target, ignore_errors=True)
        self.runs += 1
        self.cache[key] = ok
        return ok


# --------------------------------------------------------------------------
# simulation state
# --------------------------------------------------------------------------
@dataclass
class Unit:
    uid: str                 # board task id (or local id in mode none)
    item: str
    dev: str
    paths: list
    hours: float
    kind: str                # task | issue | contract | child | granted
    created: float
    variant: str | None = None
    discover_after: float | None = None
    state: str = "ready"     # ready | pending | working | approving | wait_grants | merged | failed | replaced
    remaining: float = 0.0
    snapshot: dict = field(default_factory=dict)
    writes: dict = field(default_factory=dict)
    attempts: int = 0
    blocked_hours: float = 0.0
    subject: str = ""
    diff_lines: int = 0
    needs: list = field(default_factory=list)
    requested: set = field(default_factory=set)
    approved: set = field(default_factory=set)
    gated_trunk: str = ""
    final: bool = True       # merging it counts towards the item
    grants_pending: int = 0
    stacked_on: dict = field(default_factory=dict)   # issue uid -> its subject this unit built on
    stacked_history: list = field(default_factory=list)
    first_view: tuple | None = None   # what was merged when the agent first started
    stale: bool = False      # this attempt resolves against first_view (a wrong conflict resolution)


@dataclass
class Review:
    dev: str
    minutes: float
    unit: str
    subject: str
    kind: str                # approval | grant
    signer: str
    payload: dict | None = None


class Sim:
    def __init__(self, scenario: dict, mode: str, seed: int, tester: Tester, *,
                 git_board_dir: Path | None = None, jitter: bool = True, limit: float = LIMIT_HOURS,
                 resolve_error: float = RESOLVE_ERROR, partial_review: bool | None = None) -> None:
        self.limit = limit
        # docs/17 §10.4: part of the improved mode, switchable on its own for measuring
        self.partial_review = (mode == "stack") if partial_review is None else partial_review
        self.resolve_error = resolve_error
        self.err_rng = random.Random(f"resolve:{scenario['id']}:{seed}")
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        self.sc = scenario
        self.mode = mode
        self.seed = seed
        self.rng = random.Random(f"{scenario['id']}:{seed}")
        self.tester = tester
        self.policy = _policy(scenario, mode)
        self.items = {}
        for raw in scenario["items"]:
            item = dict(raw)
            item.setdefault("needs", item["scope"])
            if jitter:
                item["at"] = max(0.0, float(item["at"]) + self.rng.uniform(-1.0, 1.0))
                item["hours"] = round(float(item["hours"]) * self.rng.uniform(0.75, 1.5) / TICK) * TICK or TICK
            item["at"] = math.floor(float(item["at"]) / TICK) * TICK
            self.items[item["id"]] = item
        self.devs = {}
        for name, spec in scenario["developers"].items():
            start, end = spec["online"]
            shift = self.rng.choice([-1, 0, 1]) if jitter else 0
            self.devs[name] = {"online": ((start + shift) % 24, (end + shift) % 24), "agents": int(spec.get("agents", 2))}
        self.trunk = dict(scenario["files"])
        self.versions = {p: 0 for p in self.trunk}
        self.trunk_rev = 0
        self.merged_items: set[str] = set()
        self.merged_paths: dict[str, set] = {}
        self.failed_items: set[str] = set()
        self.units: dict[str, Unit] = {}
        self.order: list[str] = []
        self.started_items: set[str] = set()
        self.queues: dict[str, list[Review]] = {d: [] for d in self.devs}
        self.split_waits: list = []
        self.now = 0.0
        self.local_seq = 0
        self.m = {
            "blocked_unit_hours": 0.0, "blocked_by_issue_hours": 0.0, "blocked_by_reservation_hours": 0.0,
            "blocked_by_dependency_hours": 0.0, "reservations_lost": 0, "widened": 0,
            "reworks": 0, "text_conflicts": 0, "gate_failures": 0, "merge_conflicts": 0,
            "signatures": 0, "review_minutes": 0.0, "wasted_review_minutes": 0.0, "grant_minutes": 0.0,
            "grants": 0, "unreviewed_foreign_lines": 0, "agent_hours": 0.0, "discovery_hours": 0.0,
            "issues": 0, "splits": 0, "approval_wait_hours": 0.0, "board_ops": 0, "board_retries": 0,
            "stacked": 0, "restacks": 0,
        }
        self.item_stats = {i: {"merged_at": None, "blocked": 0.0, "reworks": 0} for i in self.items}
        self.git_board = None
        self.data = B.new_board()
        if git_board_dir is not None:
            self.git_board = _GitBoardFarm(git_board_dir, list(self.devs))

    # -- board access ---------------------------------------------------------
    def tx(self, dev: str, fn):
        self.m["board_ops"] += 1
        if self.git_board is None:
            work = json.loads(json.dumps(self.data))
            result = fn(work)
            self.data = work
            return result
        board = self.git_board.board(dev)
        result = board.transact(fn)
        self.m["board_retries"] += board.last_attempts - 1
        return result

    def board_now(self) -> float:
        return T0 + self.now * 3600.0

    def read_board(self, dev: str) -> dict:
        return self.data if self.git_board is None else self.git_board.board(dev).read()

    # -- humans ---------------------------------------------------------------
    def online(self, dev: str) -> bool:
        start, end = self.devs[dev]["online"]
        hour = self.now % 24
        return start <= hour < end if start < end else (hour >= start or hour < end)

    def humans_work(self) -> None:
        for dev, queue in self.queues.items():
            if not queue or not self.online(dev):
                continue
            budget = TICK * 60.0
            while queue and budget > 0:
                head = queue[0]
                spend = min(budget, head.minutes)
                head.minutes -= spend
                budget -= spend
                if head.minutes > 1e-9:
                    break
                queue.pop(0)
                self.finish_review(head)

    def finish_review(self, review: Review) -> None:
        unit = self.units.get(review.unit)
        if unit is None:
            return
        if review.kind == "grant":
            payload = review.payload
            self.tx(review.signer, lambda d: d["grants"].__setitem__(
                f"G-{len(d['grants']) + 1:04d}",
                {**payload, "id": f"G-{len(d['grants']) + 1:04d}", "signer": review.signer, "signature": "sim", "used": False}))
            self.m["grants"] += 1
            unit.grants_pending -= 1
            if unit.grants_pending == 0 and unit.state == "wait_grants":
                unit.state = "ready"
            return
        if unit.state != "approving" or unit.subject != review.subject:
            return
        self.tx(review.signer, lambda d: d["approvals"].setdefault(unit.uid, []).append(
            {"signer": review.signer, "subject": review.subject, "signature": "sim", "at": self.board_now()}))
        self.m["signatures"] += 1
        unit.approved.add(review.signer)

    # -- work ---------------------------------------------------------------
    def resolve_writes(self, unit: Unit) -> dict:
        specs = self.sc["writes"].get(unit.item, {})
        merged_items, merged_paths = (self.merged_items, self.merged_paths)
        if unit.stale and unit.first_view is not None:
            merged_items, merged_paths = unit.first_view
        if unit.stacked_on:
            # built on top of gated issues: their changes are visible as if merged
            merged_items = set(merged_items) | {self.units[u].item for u in unit.stacked_on}
            merged_paths = {k: set(v) for k, v in merged_paths.items()}
            for u in unit.stacked_on:
                merged_paths.setdefault(self.units[u].item, set()).update(self.units[u].writes)
        out = {}
        for path, spec in specs.items():
            if not any(is_within(path, p) for p in unit.paths):
                continue
            if isinstance(spec, str):
                out[path] = spec
                continue
            best, best_score = spec.get("default"), (-1, -1)
            for key, content in spec.items():
                if key == "default":
                    score = (0, 0)
                else:
                    variant, _, cond = key.partition("@") if not key.startswith("@") else ("", "@", key[1:])
                    variant = variant.lstrip("#")
                    if variant and variant != unit.variant:
                        continue
                    conds = [c for c in cond.split("+") if c]
                    # "@X": X's change is visible to this agent - X merged completely, or X already
                    # rewrote this very file (an agent sees the file it edits, not the whole plan)
                    if any(c not in merged_items and path not in merged_paths.get(c, set()) for c in conds):
                        continue
                    score = (1 if variant else 0, len(conds))
                if score > best_score:
                    best, best_score = content, score
            if best is None:
                continue
            out[path] = best
        return out

    def new_unit(self, item: dict, *, dev: str, paths: list, hours: float, kind: str, uid: str,
                 variant: str | None = None, discover_after: float | None = None) -> Unit:
        unit = Unit(uid=uid, item=item["id"], dev=dev, paths=sorted(paths), hours=hours, kind=kind,
                    created=self.now, variant=variant, discover_after=discover_after)
        self.units[uid] = unit
        self.order.append(uid)
        return unit

    def arrive(self) -> None:
        for item in self.items.values():
            if item["id"] in self.started_items or item["at"] > self.now + 1e-9:
                continue
            self.started_items.add(item["id"])
            cross_needed = sorted(set(item["needs"])) != sorted(set(item["scope"]))
            if self.mode in UNCOORDINATED:
                self.local_seq += 1
                self.new_unit(item, dev=item["dev"], paths=item["needs"], hours=item["hours"], kind="task",
                              uid=f"L-{self.local_seq:04d}")
                continue
            task = self.tx(item["dev"], lambda d: B.create_task(
                d, self.policy, title=item["title"], paths=item["scope"], author=item["dev"], now=self.board_now()))
            self.new_unit(item, dev=item["dev"], paths=item["scope"], hours=item["hours"], kind="task",
                          uid=task["id"], discover_after=float(item.get("discover_after", 0.5)) if cross_needed else None)

    def try_start(self, unit: Unit) -> bool:
        if self.mode in UNCOORDINATED:
            for other in self.units.values():
                if other is not unit and other.dev == unit.dev and other.state in ("working", "approving") \
                        and any(B._paths_overlap(unit.paths, other.paths)):
                    return False
            return True
        try:
            res = self.tx(unit.dev, lambda d: B.claim(d, self.policy, unit.uid, unit.dev, self.board_now()))
        except B.BoardConflict as exc:
            if exc.reason.startswith("blocked_by") or exc.reason.startswith("domain_has_issue"):
                self.m["blocked_by_issue_hours"] += TICK
            elif exc.reason.startswith("held_by"):
                self.m["blocked_by_reservation_hours"] += TICK
            elif exc.reason.startswith("waits_for"):
                self.m["blocked_by_dependency_hours"] += TICK
            return False
        if res.get("state") == "pending":
            unit.state = "pending"
            return False
        unit.stacked_on = {u: self.units[u].subject for u in res.get("stacked_on", [])}
        if unit.stacked_on:
            self.m["stacked"] += 1
            unit.stacked_history.extend(u for u in unit.stacked_on if u not in unit.stacked_history)
        return True

    def begin(self, unit: Unit, *, rework: bool = False) -> None:
        unit.state = "working"
        if unit.first_view is None:
            unit.first_view = (set(self.merged_items), {k: set(v) for k, v in self.merged_paths.items()})
        unit.stale = rework and self.err_rng.random() < self.resolve_error
        unit.snapshot = dict(self.versions)
        unit.writes = self.resolve_writes(unit)
        if unit.discover_after is not None and not rework:
            unit.remaining = max(TICK, unit.discover_after)
        else:
            unit.remaining = max(TICK, unit.hours * (REWORK_FACTOR if rework else 1.0))

    def busy_agents(self, dev: str) -> int:
        return sum(1 for u in self.units.values() if u.dev == dev and u.state == "working")

    def schedule(self) -> None:
        self.attempt_splits()
        for uid in list(self.order):
            unit = self.units[uid]
            if unit.state == "pending":
                if B.issue_state(self.read_board(unit.dev), unit.uid, self.board_now()) == "active":
                    unit.state = "ready_claimed"
                else:
                    unit.blocked_hours += TICK
                    self.m["blocked_unit_hours"] += TICK
                    self.m["blocked_by_reservation_hours"] += TICK
                    self.item_stats[unit.item]["blocked"] += TICK
                    continue
            if unit.state not in ("ready", "ready_claimed"):
                continue
            if self.busy_agents(unit.dev) >= self.devs[unit.dev]["agents"]:
                continue
            if unit.state == "ready_claimed" or self.try_start(unit):
                resume = getattr(unit, "resume", False)
                unit.resume = False
                self.begin(unit, rework=resume)
            elif unit.state == "ready":
                unit.blocked_hours += TICK
                self.m["blocked_unit_hours"] += TICK
                self.item_stats[unit.item]["blocked"] += TICK

    def progress(self) -> None:
        for uid in list(self.order):
            unit = self.units[uid]
            if unit.state != "working":
                continue
            unit.remaining -= TICK
            self.m["agent_hours"] += TICK
            if unit.remaining > 1e-9:
                continue
            if unit.discover_after is not None and unit.kind == "task" and self.mode not in UNCOORDINATED:
                self.m["discovery_hours"] += unit.discover_after
                self.discovered(unit)
            else:
                self.gate(unit)

    # -- cross-domain discovery -------------------------------------------------
    def discovered(self, unit: Unit) -> None:
        item = self.items[unit.item]
        now = self.board_now()
        self.tx(unit.dev, lambda d: B.drop(d, unit.uid, unit.dev, now, reason="cross_domain"))
        unit.state = "replaced"
        if self.mode in ISSUE_MODES:
            task = self.tx(unit.dev, lambda d: B.create_task(
                d, self.policy, title=item["title"] + " (issue)", paths=item["needs"], author=unit.dev,
                now=now, kind="issue", reason="needs_cross_domain"))
            self.m["issues"] += 1
            self.new_unit(item, dev=unit.dev, paths=item["needs"], hours=item["hours"], kind="issue", uid=task["id"])
            return
        own = {d for d, spec in self.policy.domains.items() if unit.dev in spec["owners"]}
        foreign = [p for p in item["needs"] if self.policy.domain_of(p) not in own | {B.UNOWNED}]
        needs_split = any(self.policy.is_interface(p) for p in item["needs"]) or len(foreign) > self.policy.grant_max_files
        parent = self.tx(unit.dev, lambda d: B.create_task(
            d, self.policy, title=item["title"], paths=item["needs"], author=unit.dev, now=now))
        if needs_split:
            if not item.get("split"):
                raise ValueError(f"{self.sc['id']}/{item['id']}: needs a split plan")
            self.split_waits.append((unit, item, parent))
            self.attempt_splits()
            return
        self.request_grants(unit, item, parent, foreign)

    def attempt_splits(self) -> None:
        """A split reserves every child at once; if any child path is held, wait and retry."""

        for entry in list(self.split_waits):
            unit, item, parent = entry
            plan = item["split"]
            now = self.board_now()
            try:
                kids = self.tx(unit.dev, lambda d: B.split(d, self.policy, parent["id"], [
                    {"title": c["key"], "paths": c["paths"], "contract": bool(c.get("contract"))} for c in plan],
                    unit.dev, now))
            except B.BoardConflict:
                self.m["blocked_unit_hours"] += TICK
                self.m["blocked_by_reservation_hours"] += TICK
                self.item_stats[item["id"]]["blocked"] += TICK
                continue
            self.split_waits.remove(entry)
            self.m["splits"] += 1
            by_paths = {tuple(sorted(normalize(p) for p in c["paths"])): c for c in plan}
            for kid in kids:
                spec = by_paths[tuple(kid["paths"])]
                domain = kid["domains"][0]
                owners = self.policy.owners(domain)
                dev = unit.dev if unit.dev in owners or not owners else owners[0]
                scale = float(item["hours"]) / max(1e-9, float(self.sc_item(item["id"])["hours"]))
                hours = max(TICK, round(float(spec.get("hours", item["hours"])) * scale / TICK) * TICK)
                self.new_unit(item, dev=dev, paths=kid["paths"], hours=hours, kind=kid["kind"], uid=kid["id"],
                              variant=spec.get("variant"))

    def request_grants(self, unit: Unit, item: dict, parent: dict, foreign: list) -> None:
        now = self.board_now()
        granted = self.new_unit(item, dev=unit.dev, paths=item["needs"], hours=item["hours"], kind="granted",
                                uid=parent["id"])
        by_domain: dict[str, list[str]] = {}
        for path in foreign:
            by_domain.setdefault(self.policy.domain_of(path), []).append(path)
        granted.state = "wait_grants"
        granted.grants_pending = len(by_domain)
        for domain, files in sorted(by_domain.items()):
            signer = self.policy.owners(domain)[0]
            payload = B.grant_payload(parent["id"], unit.dev, domain, files, self.policy.grant_max_files,
                                      now + self.policy.grant_ttl)
            minutes = GRANT_MINUTES_BASE + GRANT_MINUTES_PER_FILE * len(files)
            self.m["grant_minutes"] += minutes
            self.queues[signer].append(Review(dev=signer, minutes=minutes, unit=granted.uid, subject="",
                                              kind="grant", signer=signer, payload=payload))

    def sc_item(self, item_id: str) -> dict:
        return next(i for i in self.sc["items"] if i["id"] == item_id)

    # -- gate, approvals, merge ------------------------------------------------
    def base_of(self, unit: Unit | None) -> dict:
        files = dict(self.trunk)
        if unit is not None:
            for u in unit.stacked_on:
                files.update(self.units[u].writes)
        return files

    def candidate(self, writes: dict, unit: Unit | None = None) -> dict:
        files = self.base_of(unit)
        files.update(writes)
        return files

    def conflicts(self, unit: Unit) -> bool:
        return any(self.versions.get(p, 0) != unit.snapshot.get(p, 0) for p in unit.writes)

    def reopen_issue(self, unit: Unit) -> None:
        """An issue's change is no longer the one others built on: unmark it, rebase the stack."""

        if self.mode != "stack" or unit.kind != "issue":
            return
        try:
            self.tx(unit.dev, lambda d: B.mark_gated(d, unit.uid, unit.dev, None, self.board_now()))
        except (B.BoardConflict, B.BoardRefused):
            pass
        for other in self.units.values():
            if unit.uid in other.stacked_on and other.state in ("working", "approving", "pending", "ready_claimed"):
                self.m["restacks"] += 1
                if other.state == "approving":
                    self.m["wasted_review_minutes"] += len(other.approved) * max(
                        MIN_REVIEW_MINUTES, other.diff_lines * MINUTES_PER_LINE)
                self.tx(other.dev, lambda d: B.release(d, other.uid, other.dev, self.board_now(), done=False))
                other.resume = other.state in ("working", "approving")
                other.state = "ready"
                other.stacked_on = {}
                other.requested.clear()
                other.approved.clear()

    def rework(self, unit: Unit, reason: str) -> None:
        self.reopen_issue(unit)
        self.m["reworks"] += 1
        self.item_stats[unit.item]["reworks"] += 1
        unit.attempts += 1
        if unit.attempts > MAX_REWORK:
            unit.state = "failed"
            self.failed_items.add(unit.item)
            if self.mode not in UNCOORDINATED:
                self.tx(unit.dev, lambda d: B.release(d, unit.uid, unit.dev, self.board_now(), done=False))
            return
        unit.requested.clear()
        unit.approved.clear()
        self.begin(unit, rework=True)

    def widen_for_followups(self, unit: Unit) -> None:
        """A failing gate that names files from another, already merged item: take them on.

        Models what a real agent does when the tests point at a new consumer it did not know
        about (e.g. a hook written against the old interface): widen its scope to fix it.
        """

        for follow in self.items[unit.item].get("followups", []):
            if follow["after"] not in self.merged_items:
                continue
            extra = [p for p in follow["paths"] if p not in unit.paths]
            if not extra:
                continue
            if unit.kind in ("contract", "child"):
                mine = {d for d in self.policy.domains_for(unit.paths) if d != B.UNOWNED}
                if not mine & set(self.policy.domains_for(extra)):
                    continue
            if self.mode not in UNCOORDINATED:
                try:
                    self.tx(unit.dev, lambda d: B.widen(d, self.policy, unit.uid, unit.dev, extra, self.board_now()))
                except (B.BoardConflict, B.BoardRefused):
                    continue
            unit.paths = sorted(set(unit.paths) | set(extra))
            self.m["widened"] += 1

    def diff_lines(self, writes: dict, unit: Unit | None = None) -> int:
        total = 0
        base = self.base_of(unit)
        for path, new in writes.items():
            old = base.get(path, "")
            for line in difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=0):
                if line.startswith(("+", "-")) and not line.startswith(("+++", "---")):
                    total += 1
        return total

    def gate(self, unit: Unit) -> None:
        if self.conflicts(unit):
            self.m["text_conflicts"] += 1
            self.rework(unit, "text_conflict")
            return
        if not self.tester.run(self.candidate(unit.writes, unit)):
            self.m["gate_failures"] += 1
            self.widen_for_followups(unit)
            self.rework(unit, "gate")
            return
        unit.subject = hashlib.sha256(json.dumps(sorted(unit.writes.items())).encode()).hexdigest()[:16]
        unit.diff_lines = self.diff_lines(unit.writes, unit)
        unit.gated_trunk = self.trunk_digest()
        unit.state = "approving"
        unit.approval_since = self.now
        if self.mode == "stack" and unit.kind == "issue":
            try:
                self.tx(unit.dev, lambda d: B.mark_gated(d, unit.uid, unit.dev, unit.subject, self.board_now()))
            except B.BoardConflict:
                pass        # the reservation already expired: reap() returns it to the queue
        if self.mode == "none":
            unit.needs = [{"any_of": [unit.dev], "why": "author", "files": list(unit.writes)}]
            foreign = [p for p in unit.writes if self.policy.owners(self.policy.domain_of(p))
                       and unit.dev not in self.policy.owners(self.policy.domain_of(p))]
            if foreign:
                self.m["unreviewed_foreign_lines"] += self.diff_lines({p: unit.writes[p] for p in foreign})
        elif self.mode == "ghflow":
            # CODEOWNERS with "require review from code owners": the author, plus one owner of
            # every owned domain the diff touches; each reviews the whole PR
            unit.needs = [{"any_of": [unit.dev], "why": "author", "files": list(unit.writes)}]
            by_domain: dict[str, list] = {}
            for path in unit.writes:
                by_domain.setdefault(self.policy.domain_of(path), []).append(path)
            for domain, files in sorted(by_domain.items()):
                owners = self.policy.owners(domain) if domain != B.UNOWNED else []
                if owners and unit.dev not in owners:
                    unit.needs.append({"any_of": list(owners), "why": f"codeowner:{domain}", "files": files})
        else:
            data = self.read_board(unit.dev)
            unit.needs = B.required_approvals(data, self.policy, unit.uid, list(unit.writes), unit.dev)
            covered = set()
            for need in unit.needs:
                covered.update(need.get("files", []))
            foreign_granted = [p for p in unit.writes if p not in covered
                               and self.policy.domain_of(p) not in {d for d, s in self.policy.domains.items() if unit.dev in s["owners"]}
                               and self.policy.owners(self.policy.domain_of(p))]
            if foreign_granted:
                self.m["unreviewed_foreign_lines"] += self.diff_lines({p: unit.writes[p] for p in foreign_granted})
        minutes = max(MIN_REVIEW_MINUTES, unit.diff_lines * MINUTES_PER_LINE)
        for need in unit.needs:
            signer = unit.dev if unit.dev in need["any_of"] else need["any_of"][0]
            if signer in unit.requested:
                continue
            unit.requested.add(signer)
            if self.partial_review and signer != unit.dev and need.get("files"):
                # the owner signs (and reads) only the part of the patch inside their domain
                minutes = max(MIN_REVIEW_MINUTES, self.diff_lines(
                    {f: unit.writes[f] for f in need["files"] if f in unit.writes}, unit) * MINUTES_PER_LINE)
            else:
                minutes = max(MIN_REVIEW_MINUTES, unit.diff_lines * MINUTES_PER_LINE)
            self.m["review_minutes"] += minutes
            self.queues[signer].append(Review(dev=signer, minutes=minutes, unit=unit.uid, subject=unit.subject,
                                              kind="approval", signer=signer))

    def trunk_digest(self) -> str:
        return hashlib.sha256(json.dumps(sorted(self.versions.items())).encode()).hexdigest()

    def try_merge(self) -> None:
        for uid in list(self.order):
            unit = self.units[uid]
            if unit.state != "approving":
                continue
            satisfied = all(set(n["any_of"]) & unit.approved for n in unit.needs)
            if not satisfied or unit.stacked_on:
                continue
            if self.conflicts(unit):
                self.m["merge_conflicts"] += 1
                self.m["wasted_review_minutes"] += max(MIN_REVIEW_MINUTES, unit.diff_lines * MINUTES_PER_LINE) * len(unit.requested)
                self.rework(unit, "merge_conflict")
                continue
            if self.trunk_digest() != unit.gated_trunk and not self.tester.run(self.candidate(unit.writes, unit)):
                self.m["gate_failures"] += 1
                self.widen_for_followups(unit)
                self.m["wasted_review_minutes"] += max(MIN_REVIEW_MINUTES, unit.diff_lines * MINUTES_PER_LINE) * len(unit.requested)
                self.rework(unit, "gate_at_merge")
                continue
            if self.mode not in UNCOORDINATED:
                verdict = B.check_merge(self.read_board(unit.dev), self.policy, unit.uid, list(unit.writes),
                                        unit.dev, unit.subject)
                if not verdict["ok"]:
                    continue
            self.m["approval_wait_hours"] += self.now - getattr(unit, "approval_since", self.now)
            for path, content in unit.writes.items():
                self.trunk[path] = content
                self.versions[path] = self.versions.get(path, 0) + 1
                self.merged_paths.setdefault(unit.item, set()).add(path)
            self.trunk_rev += 1
            unit.state = "merged"
            for other in self.units.values():
                if unit.uid in other.stacked_on:
                    # the base it built on is now trunk: those files' versions are expected
                    for path in unit.writes:
                        if path in other.snapshot or path in other.writes:
                            other.snapshot[path] = self.versions[path]
                    del other.stacked_on[unit.uid]
            if self.mode not in UNCOORDINATED:
                self.tx(unit.dev, lambda d: B.release(d, unit.uid, unit.dev, self.board_now(), done=True))
            self.check_item(unit.item)

    def check_item(self, item_id: str) -> None:
        live = [u for u in self.units.values() if u.item == item_id and u.state not in ("replaced",)]
        if live and all(u.state == "merged" for u in live):
            self.merged_items.add(item_id)
            self.item_stats[item_id]["merged_at"] = self.now

    def heartbeat(self) -> None:
        if self.mode in UNCOORDINATED:
            return
        for unit in self.units.values():
            if unit.state in ("working", "approving", "pending", "ready_claimed"):
                try:
                    self.tx(unit.dev, lambda d: B.beat(d, unit.uid, unit.dev, self.board_now()))
                except B.BoardConflict:
                    pass

    def reap(self) -> None:
        if self.mode in UNCOORDINATED:
            return
        reaped = self.tx(next(iter(self.devs)), lambda d: B.reap(d, self.board_now()))
        for entry in reaped:
            unit = self.units.get(entry["task"])
            if unit and unit.state in ("pending", "ready_claimed", "working", "approving"):
                # Lost the reservation (TTL or an issue's maximum block time): claim again through
                # normal scheduling, then rebase what was done (approvals given so far are void).
                self.m["reservations_lost"] += 1
                if unit.kind == "issue" and self.mode == "stack":
                    for other in self.units.values():
                        if unit.uid in other.stacked_on and other.state in ("working", "approving", "pending", "ready_claimed"):
                            self.m["restacks"] += 1
                            try:
                                self.tx(other.dev, lambda d: B.release(d, other.uid, other.dev, self.board_now(), done=False))
                            except B.BoardConflict:
                                pass
                            other.resume = other.state in ("working", "approving")
                            other.state = "ready"
                            other.stacked_on = {}
                            other.requested.clear()
                            other.approved.clear()
                if unit.state == "approving":
                    self.m["wasted_review_minutes"] += sum(1 for _ in unit.approved) * max(
                        MIN_REVIEW_MINUTES, unit.diff_lines * MINUTES_PER_LINE)
                unit.resume = unit.state in ("working", "approving")
                unit.state = "ready"
                unit.requested.clear()
                unit.approved.clear()

    # -- run ------------------------------------------------------------------------
    def done(self) -> bool:
        return all(i in self.merged_items or i in self.failed_items for i in self.items)

    def run(self) -> dict:
        step = 0
        while self.now < self.limit and not self.done():
            self.arrive()
            self.progress()
            self.try_merge()
            self.humans_work()
            self.try_merge()
            self.schedule()
            if step % 4 == 0:
                self.heartbeat()
                self.reap()
            self.now += TICK
            step += 1
        return self.result()

    def result(self) -> dict:
        final = dict(self.trunk)
        items = {}
        for item_id, item in self.items.items():
            hidden = self.sc["hidden"].get(item_id)
            ok = False
            if hidden:
                files = dict(final)
                files[f"tests/test_hidden_{item_id.lower()}.py"] = hidden
                ok = self.tester.run(files, module=f"tests.test_hidden_{item_id.lower()}")
            merged_at = self.item_stats[item_id]["merged_at"]
            items[item_id] = {
                "cross": is_cross(self.sc, item), "merged": item_id in self.merged_items,
                "hidden_pass": ok, "lead_h": None if merged_at is None else merged_at - item["at"],
                "blocked_h": self.item_stats[item_id]["blocked"], "reworks": self.item_stats[item_id]["reworks"],
            }
        visible_ok = self.tester.run(final)
        merges = sum(1 for u in self.units.values() if u.state == "merged")
        return {
            "scenario": self.sc["id"], "mode": self.mode, "seed": self.seed,
            "makespan_h": self.now, "visible_ok_at_end": visible_ok, "items": items,
            "merges": merges, **{k: (round(v, 3) if isinstance(v, float) else v) for k, v in self.m.items()},
        }


class _GitBoardFarm:
    """One bare origin plus one clone per developer: each developer writes through its own clone."""

    def __init__(self, root: Path, devs: list[str]) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull}
        origin = self.root / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True, env=env)
        self.boards = {}
        for dev in devs:
            clone = self.root / dev
            subprocess.run(["git", "clone", "-q", str(origin), str(clone)], check=True, capture_output=True, env=env)
            self.boards[dev] = B.Board(clone)

    def board(self, dev: str) -> B.Board:
        return self.boards[dev]


# --------------------------------------------------------------------------
# validation and the experiment
# --------------------------------------------------------------------------
def validate(scenario: dict, tester: Tester) -> list[str]:
    """Hidden tests red on the base, green after a serial, conflict-free run; split plans valid."""

    problems = []
    for item_id, code in scenario["hidden"].items():
        files = dict(scenario["files"])
        files[f"tests/test_hidden_{item_id.lower()}.py"] = code
        if tester.run(files, module=f"tests.test_hidden_{item_id.lower()}"):
            problems.append(f"{item_id}: hidden test already passes on the base")
    if not tester.run(scenario["files"]):
        problems.append("visible tests fail on the base")
    serial = dict(scenario)
    serial["developers"] = {d: {**s, "online": [0, 24] if s["online"][0] != s["online"][1] else s["online"], "agents": 1}
                            for d, s in scenario["developers"].items()}
    spaced = []
    for n, item in enumerate(scenario["items"]):
        spaced.append({**item, "at": n * 30})
    serial["items"] = spaced
    for mode in MODES:
        res = Sim(serial, mode, 0, tester, jitter=False, limit=30 * len(spaced) + 60, resolve_error=0.0).run()
        bad = [i for i, r in res["items"].items() if not r["hidden_pass"]]
        if bad:
            problems.append(f"serial run in mode {mode}: hidden tests fail for {bad}")
    for item in scenario["items"]:
        if item.get("needs") and sorted(item["needs"]) != sorted(item["scope"]) and is_cross(scenario, item):
            pol = _policy(scenario, "split")
            if any(pol.is_interface(p) for p in item["needs"]) and not item.get("split"):
                problems.append(f"{item['id']}: touches an interface but has no split plan")
    return problems


def run_experiment(scenarios: list[dict], modes: list[str], seeds: int, workdir: Path, *,
                   git_board: bool = False, progress=None, **sim_kwargs) -> dict:
    tester = Tester(workdir)
    runs = []
    for seed in range(seeds):
        for sc in scenarios:
            for mode in modes:
                farm = Path(tempfile.mkdtemp(prefix="farm-", dir=str(workdir))) if git_board else None
                res = Sim(sc, mode, seed, tester, git_board_dir=farm, **sim_kwargs).run()
                if farm:
                    shutil.rmtree(farm, ignore_errors=True)
                runs.append(res)
                if progress:
                    progress(res)
    return {"runs": runs, "summary": summarise(runs, modes, seeds), "test_runs": tester.runs}


def control_scenario(run: dict) -> bool:
    """A scenario with only single-domain items: unrelated work, the rule-3 control."""

    return all(not it["cross"] for it in run["items"].values())


def _per_seed(runs: list[dict], mode: str, seed: int) -> dict:
    mine = [r for r in runs if r["mode"] == mode and r["seed"] == seed]
    control = [it for r in mine if control_scenario(r) for it in r["items"].values()]
    control_leads = [it["lead_h"] for it in control if it["lead_h"] is not None]
    cross = [it for r in mine for it in r["items"].values() if it["cross"]]
    single = [it for r in mine for it in r["items"].values() if not it["cross"]]
    leads_single = [it["lead_h"] for it in single if it["lead_h"] is not None]
    leads_cross = [it["lead_h"] for it in cross if it["lead_h"] is not None]
    merges = sum(r["merges"] for r in mine) or 1
    return {
        "cross_pass": sum(it["hidden_pass"] for it in cross) / max(1, len(cross)),
        "single_pass": sum(it["hidden_pass"] for it in single) / max(1, len(single)),
        "all_pass": sum(it["hidden_pass"] for it in cross + single) / max(1, len(cross + single)),
        "single_lead_h": statistics.mean(leads_single) if leads_single else None,
        "lead_h": statistics.mean(leads_single + leads_cross) if leads_single + leads_cross else None,
        "control_pass": sum(it["hidden_pass"] for it in control) / max(1, len(control)) if control else None,
        "control_lead_h": statistics.mean(control_leads) if control_leads else None,
        "blocked_by_issue_hours": sum(r["blocked_by_issue_hours"] for r in mine),
        "blocked_by_reservation_hours": sum(r["blocked_by_reservation_hours"] for r in mine),
        "blocked_by_dependency_hours": sum(r["blocked_by_dependency_hours"] for r in mine),
        "cross_lead_h": statistics.mean(leads_cross) if leads_cross else None,
        "blocked_unit_hours": sum(r["blocked_unit_hours"] for r in mine),
        "review_minutes": sum(r["review_minutes"] + r["grant_minutes"] for r in mine),
        "wasted_review_minutes": sum(r["wasted_review_minutes"] for r in mine),
        "signatures_per_merge": sum(r["signatures"] + r["grants"] for r in mine) / merges,
        "agent_hours": sum(r["agent_hours"] for r in mine),
        "makespan_h": statistics.mean(r["makespan_h"] for r in mine),
        "reworks": sum(r["reworks"] for r in mine),
        "text_conflicts": sum(r["text_conflicts"] for r in mine),
        "gate_failures": sum(r["gate_failures"] for r in mine),
        "merge_conflicts": sum(r["merge_conflicts"] for r in mine),
        "broken_after_merge": sum(1 for it in cross + single if it["merged"] and not it["hidden_pass"]),
        "not_merged": sum(1 for it in cross + single if not it["merged"]),
        "unreviewed_foreign_lines": sum(r["unreviewed_foreign_lines"] for r in mine),
        "visible_ok_at_end": sum(1 for r in mine if r["visible_ok_at_end"]) / max(1, len(mine)),
    }


def _stats(values: list) -> dict:
    values = [v for v in values if v is not None]
    if not values:
        return {"mean": None, "sd": None, "n": 0}
    return {"mean": statistics.mean(values), "sd": statistics.stdev(values) if len(values) > 1 else 0.0,
            "n": len(values), "min": min(values), "max": max(values)}


def summarise(runs: list[dict], modes: list[str], seeds: int) -> dict:
    per_mode = {}
    for mode in modes:
        seeds_rows = [_per_seed(runs, mode, s) for s in range(seeds)]
        per_mode[mode] = {key: _stats([row[key] for row in seeds_rows]) for key in seeds_rows[0]}
    decision = decide(per_mode) if {"issue", "split"} <= set(modes) else None
    versus = {m: versus_baseline(per_mode, m) for m in modes if m != BASELINE} if BASELINE in modes else None
    return {"per_mode": per_mode, "decision": decision, "versus_baseline": versus}


def noise_band(a: dict, b: dict) -> float:
    if not a["n"] or not b["n"]:
        return float("inf")
    return 2 * math.sqrt((a["sd"] ** 2) / a["n"] + (b["sd"] ** 2) / b["n"])


def decide(per_mode: dict) -> dict:
    """The rule fixed in docs/17 §7.3 before any result was seen."""

    issue, split = per_mode["issue"], per_mode["split"]
    notes = []
    excluded = set()
    base = per_mode.get("none")
    if base:
        # rule 3: unrelated (control-scenario) work must not get worse than with no coordination
        for name, row in (("issue", issue), ("split", split)):
            for key, worse_if in (("control_pass", -1), ("control_lead_h", +1)):
                if row[key]["mean"] is None or base[key]["mean"] is None:
                    continue
                diff = row[key]["mean"] - base[key]["mean"]
                if diff * worse_if > noise_band(row[key], base[key]) + 1e-9:
                    notes.append(f"rule 3: {name} makes unrelated work worse ({key} {diff:+.3f}); fix before choosing")
                    excluded.add(name)
    if excluded:
        return {"winner": None, "why": "rule 3 excluded " + ", ".join(sorted(excluded)), "notes": notes}
    main_diff = issue["cross_pass"]["mean"] - split["cross_pass"]["mean"]
    band = noise_band(issue["cross_pass"], split["cross_pass"])
    if abs(main_diff) > band:
        winner = "issue" if main_diff > 0 else "split"
        why = f"rule 1: cross-domain hidden pass differs by {main_diff:+.3f} (noise band {band:.3f})"
    else:
        ib, sb = issue["blocked_unit_hours"]["mean"], split["blocked_unit_hours"]["mean"]
        if sb > 0 and ib > 2 * sb:
            winner = "split"
            why = (f"rule 2: within noise ({main_diff:+.3f}, band {band:.3f}) but issue blocks "
                   f"{ib:.1f} unit-hours vs split {sb:.1f} (> 2x)")
        else:
            winner = "issue"
            why = (f"rule 2: within noise ({main_diff:+.3f}, band {band:.3f}); issue's blocking "
                   f"{ib:.1f} unit-hours is not more than 2x split's {sb:.1f}, so the simpler one")
    return {"winner": winner, "why": why, "notes": notes}


BASELINE = "ghflow"
# docs/17 §10.2, fixed before the first ghflow run: (metric, +1 if higher is better)
BEAT_METRICS = (("all_pass", +1), ("lead_h", -1), ("review_minutes", -1))


def versus_baseline(per_mode: dict, mode: str) -> dict:
    """Beats the baseline: no metric worse beyond noise, at least one better beyond noise.

    Eligible only if every merged line in an owned domain was reviewed by that domain's owner
    (premise P2): ``none`` merges other domains' code on the author's word alone.
    """

    base, cand = per_mode[BASELINE], per_mode[mode]
    eligible = (cand["unreviewed_foreign_lines"]["mean"] or 0) == 0
    rows, better, worse = [], [], []
    for key, sign in BEAT_METRICS:
        a, b = cand[key], base[key]
        if a["mean"] is None or b["mean"] is None:
            continue
        diff = a["mean"] - b["mean"]
        band = noise_band(a, b)
        verdict = "better" if diff * sign > band + 1e-9 else "worse" if -diff * sign > band + 1e-9 else "same"
        (better if verdict == "better" else worse if verdict == "worse" else []).append(key)
        rows.append({"metric": key, "diff": diff, "band": band, "verdict": verdict})
    return {"beats": eligible and bool(better) and not worse, "eligible": eligible,
            "better": better, "worse": worse, "rows": rows}


def render_markdown(result: dict, meta: dict) -> str:
    per = result["summary"]["per_mode"]
    modes = list(per)
    rows = [
        ("跨 domain 隐藏测试通过率（主指标）", "cross_pass", "{:.3f}"),
        ("单 domain 隐藏测试通过率（对照）", "single_pass", "{:.3f}"),
        ("全部条目通过率", "all_pass", "{:.3f}"),
        ("全部条目交付时长（小时）", "lead_h", "{:.1f}"),
        ("被阻塞的单元·小时", "blocked_unit_hours", "{:.1f}"),
        ("  其中被 issue 阻塞", "blocked_by_issue_hours", "{:.1f}"),
        ("  其中被别人的预留阻塞", "blocked_by_reservation_hours", "{:.1f}"),
        ("  其中等依赖（拆分的契约）", "blocked_by_dependency_hours", "{:.1f}"),
        ("跨 domain 条目交付时长（小时）", "cross_lead_h", "{:.1f}"),
        ("单 domain 条目交付时长（小时）", "single_lead_h", "{:.1f}"),
        ("对照场景（纯单 domain）通过率", "control_pass", "{:.3f}"),
        ("对照场景（纯单 domain）交付时长（小时）", "control_lead_h", "{:.1f}"),
        ("人工审核分钟（含授权）", "review_minutes", "{:.0f}"),
        ("白费的审核分钟", "wasted_review_minutes", "{:.0f}"),
        ("每次合并的签名数", "signatures_per_merge", "{:.2f}"),
        ("agent 小时（token 代理）", "agent_hours", "{:.1f}"),
        ("返工次数", "reworks", "{:.1f}"),
        ("文本冲突（在门禁时发现）", "text_conflicts", "{:.1f}"),
        ("门禁失败", "gate_failures", "{:.1f}"),
        ("合并时冲突", "merge_conflicts", "{:.1f}"),
        ("合并后才坏（隐藏测试失败）", "broken_after_merge", "{:.1f}"),
        ("到时限仍未合并", "not_merged", "{:.1f}"),
        ("未经该 domain owner 审过的改动行", "unreviewed_foreign_lines", "{:.1f}"),
        ("结束时可见测试为绿的比例", "visible_ok_at_end", "{:.2f}"),
    ]
    lines = [f"# 多开发者基准：{meta.get('label') or meta['run_id']}", ""]
    lines.append(f"- run：`{meta['run_id']}`，{meta['when']}，orchestra {meta['version']}")
    lines.append(f"- 场景：{meta['scenarios']} 个（摘要 `{meta['digest']}`），种子 {meta['seeds']} 个，模式 {', '.join(modes)}")
    lines.append(f"- agent 为脚本化（预写的改动 + 按开工时主干选版本），测试为真实运行；人按在线时段排队审核，审核时间 ∝ 改动行数")
    lines.append(f"- 返工时解错别人改动（保留自己旧版本）的概率：{meta.get('resolve_error', RESOLVE_ERROR)}")
    lines.append("- 模式：none = 不协调、只有作者审；ghflow = GitHub flow + CODEOWNERS + 合并队列（baseline）；issue；stack = issue + 叠加在已过门禁的 issue 上 + owner 只审自己 domain 的部分；split")
    lines.append("")
    lines.append("每格是种子间的均值 ± 标准差（每个种子把所有场景加总或平均）。")
    lines.append("")
    lines.append("| 指标 | " + " | ".join(modes) + " |")
    lines.append("| --- | " + " | ".join("---" for _ in modes) + " |")
    for label, key, fmt in rows:
        cells = []
        for mode in modes:
            s = per[mode][key]
            if s["mean"] is None:
                cells.append("–")
            else:
                cells.append(fmt.format(s["mean"]) + " ± " + fmt.format(s["sd"]))
        lines.append(f"| {label} | " + " | ".join(cells) + " |")
    decision = result["summary"].get("decision")
    if decision:
        lines += ["", "## 按事先定好的规则（docs/17 §7.3）", "", f"**选择：{decision['winner'] or '暂不选（规则 3）'}**", "", f"- {decision['why']}"]
        for note in decision["notes"]:
            lines.append(f"- {note}")
    versus = result["summary"].get("versus_baseline")
    if versus:
        lines += ["", f"## 对 baseline（{BASELINE}）：不得有指标变差超出噪声，至少一项变好超出噪声（docs/17 §10.2）", "",
                  "| 模式 | 结论 | " + " | ".join(k for k, _ in BEAT_METRICS) + " |",
                  "| --- | --- | " + " | ".join("---" for _ in BEAT_METRICS) + " |"]
        for mode, v in versus.items():
            cells = [f"{r['diff']:+.3f} (±{r['band']:.3f}) {r['verdict']}" for r in v["rows"]]
            verdict = "**超过**" if v["beats"] else "未超过" if v["eligible"] else "不参评（有未经 owner 审的改动）"
            lines.append(f"| {mode} | {verdict} | " + " | ".join(cells) + " |")
    lines += ["", "## 每个场景（所有种子的均值）", "", "| 场景 | 模式 | 跨 domain 通过 | 阻塞单元·时 | 审核分钟 | agent 小时 | 返工 |", "| --- | --- | --- | --- | --- | --- | --- |"]
    by = {}
    for r in result["runs"]:
        by.setdefault((r["scenario"], r["mode"]), []).append(r)
    for (sc, mode), rs in sorted(by.items()):
        cross = [it for r in rs for it in r["items"].values() if it["cross"]]
        cp = sum(it["hidden_pass"] for it in cross) / max(1, len(cross)) if cross else float("nan")
        lines.append(f"| {sc} | {mode} | {cp:.2f} | {statistics.mean(r['blocked_unit_hours'] for r in rs):.1f} | "
                     f"{statistics.mean(r['review_minutes'] + r['grant_minutes'] for r in rs):.0f} | "
                     f"{statistics.mean(r['agent_hours'] for r in rs):.1f} | {statistics.mean(r['reworks'] for r in rs):.1f} |")
    return "\n".join(lines) + "\n"
