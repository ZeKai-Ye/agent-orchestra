"""Command line surface of the orchestrator.

Exit codes are part of the contract (agents and CI branch on them):
0 pass, 1 refused/failed, 2 usage, 3 lease conflict, 4 needs human approval.
"""

from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
from pathlib import Path

from . import __version__
from .clock import clock_from_env
from . import coord_git
from .coord_git import ClaimConflict as GitClaimConflict, CoordError as GitCoordError
from .handles import HandleError
from . import handles as handle_registry
from .critic import pair as pair_critic, status as critic_status
from .gates import GateError, changed_files, diff_text, git, merge_base, resolve_base, run_gate
from .leases import LeaseConflict, LeaseError, LeaseManager
from .ledger import DEAD_REASONS, LedgerError, StateError, TaskLedger
from .loop import run_loop
from .research import run_research
from .policy import (
    AdmissionError,
    ApprovalError,
    PolicyError,
    classify,
    generate_key,
    issue,
    load_config,
    read_key,
    verify,
    write_default_config,
)
from .roadmap import (
    RoadmapError,
    apply_verdict,
    import_proposals,
    accept_item,
    create as roadmap_create,
    load as roadmap_load,
    promote_item,
    triage_all,
    validate as roadmap_validate,
)
from .store import Store
from .bench import BenchError
from .runner import append_snapshot, claim_task, create_worktree, metrics_snapshot, return_task, split_command

OK, FAIL, USAGE, CONFLICT, NEEDS_APPROVAL, ADMISSION, FAULT = 0, 1, 2, 3, 4, 5, 6


def _print(args, payload: dict, text: str | None = None) -> None:
    if getattr(args, "json", False):
        print(json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False))
    elif text:
        print(text)


class Ctx:
    def __init__(self, args) -> None:
        self.args = args
        self.repo = Path(args.repo or ".").resolve()
        self.clock = clock_from_env()
        self.config = load_config(self.repo) if self.repo.exists() else None
        self._store: Store | None = None
        self._ledger: TaskLedger | None = None
        self._leases: LeaseManager | None = None

    @property
    def store(self) -> Store:
        if self._store is None:
            self._store = Store(self.repo / ".orchestra" / "state.db", self.clock)
        return self._store

    @property
    def ledger(self) -> TaskLedger:
        if self._ledger is None:
            self._ledger = TaskLedger(self.repo, self.clock)
        return self._ledger

    @property
    def leases(self) -> LeaseManager:
        if self._leases is None:
            key = None
            try:
                key = read_key(self.repo)
            except ApprovalError:
                key = None
            self._leases = LeaseManager(self.store, self.clock, self.config, key)
        return self._leases

    def close(self) -> None:
        if self._store is not None:
            self._store.close()


# --------------------------------------------------------------------------
# init / status / worktree
# --------------------------------------------------------------------------
def cmd_init(ctx: Ctx) -> int:
    repo = ctx.repo
    repo.mkdir(parents=True, exist_ok=True)
    ctx.ledger.ensure_layout()
    config = write_default_config(repo, force=ctx.args.force)
    state_dir = repo / ".orchestra"
    state_dir.mkdir(parents=True, exist_ok=True)
    ignore = state_dir / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n", encoding="utf-8")
    _print(ctx.args, {"repo": str(repo), "config": str(config)}, f"initialised {repo}\nconfig: {config}")
    return OK


def cmd_status(ctx: Ctx) -> int:
    payload = metrics_snapshot(ctx)
    payload["recent_events"] = ctx.store.recent_events(10)
    if getattr(ctx.args, "append", False) or getattr(ctx.args, "out", None):
        target = Path(ctx.args.out) if ctx.args.out else None
        compact = {key: value for key, value in payload.items() if key != "recent_events"}
        payload["snapshot"] = str(append_snapshot(ctx, compact, target))
    text = (
        f"tasks={payload['tasks']['total']} wip={payload['wip']}/{payload['wip_limit']} "
        f"leases={payload['leases']['active']} "
        f"gates={payload['gates']['passed_24h']}pass/{payload['gates']['failed_24h']}fail"
    )
    _print(ctx.args, payload, text)
    return OK

def cmd_worktree_create(ctx: Ctx) -> int:
    task = ctx.ledger.load(ctx.args.task)
    prepared = create_worktree(ctx, task)
    _print(
        ctx.args,
        {"worktree": prepared["worktree"], "branch": prepared["branch"], "brief": prepared["brief"]},
        prepared["worktree"],
    )
    return OK

# --------------------------------------------------------------------------
# tasks
# --------------------------------------------------------------------------

def cmd_task_new(ctx: Ctx) -> int:
    args = ctx.args
    if not args.acceptance and not args.no_acceptance:
        raise LedgerError(
            "task new needs at least one --acceptance criterion, or --no-acceptance to declare "
            "there is none. Quality cannot be accepted against a standard nobody wrote down."
        )
    task = ctx.ledger.create(
        title=args.title,
        role=args.role,
        domain=args.domain,
        lineage=args.lineage,
        paths=args.paths,
        intent=args.intent,
        owner=args.owner,
        max_attempts=args.max_attempts,
        deps=args.dep or (),
        failure_signature=args.failure_signature,
        task_id=args.id,
        roadmap=args.roadmap,
        target=args.target,
        acceptance=args.acceptance or (),
    )
    _print(
        args,
        task,
        f"{task['id']}\t{task['role']}\t{','.join(task['paths'])}\tcriteria={len(task.get('acceptance') or [])}",
    )
    return OK


def cmd_task_list(ctx: Ctx) -> int:
    tasks = ctx.ledger.list(ctx.args.state)
    rows = [f"{t['id']}\t{t['state']}\t{t['role']}\t{t['lineage']}\t{','.join(t['paths'])}" for t in tasks]
    _print(ctx.args, {"tasks": tasks}, "\n".join(rows) or "(no tasks)")
    return OK


def cmd_task_show(ctx: Ctx) -> int:
    task = ctx.ledger.load(ctx.args.task)
    _print(ctx.args, task, json.dumps(task, indent=2, sort_keys=True, ensure_ascii=False))
    return OK


def cmd_task_claim(ctx: Ctx) -> int:
    args = ctx.args
    task = ctx.ledger.load(args.task)
    result = claim_task(
        ctx,
        task,
        args.holder,
        mode=args.mode,
        ttl=args.ttl,
        token=args.token,
        cost=args.cost,
    )
    if result["duplicates"]:
        print(f"warning: same fingerprint already active: {', '.join(result['duplicates'])}", file=sys.stderr)
    _print(args, result, result["lease"]["group"])
    return OK

def cmd_task_transition(ctx: Ctx) -> int:
    args = ctx.args
    before = ctx.ledger.load(args.task)
    group = ((before.get("lease") or {}).get("group")) if args.to in ("merged", "abandoned") else None
    task = ctx.ledger.transition(args.task, args.to, actor=args.actor, note=args.note)
    if group:
        ctx.leases.release(group)
    _print(args, task, f"{task['id']} -> {task['state']}")
    return OK


def cmd_task_attempt(ctx: Ctx) -> int:
    args = ctx.args
    task = ctx.ledger.bump_attempt(args.task, args.actor, args.note)
    _print(args, task, f"{task['id']} attempts {task['attempt']['used']}/{task['attempt']['max']}")
    return OK


def cmd_task_heartbeat(ctx: Ctx) -> int:
    args = ctx.args
    task = ctx.ledger.load(args.task)
    lease = task.get("lease") or {}
    if not lease.get("group"):
        raise LedgerError(f"{task['id']} holds no lease")
    renewed = ctx.leases.renew(lease["group"], args.ttl, args.holder)
    lease["expires_at"] = renewed["expires_at"]
    ctx.ledger.set_lease(task["id"], lease)
    _print(args, renewed, f"{task['id']} lease {renewed['group']} until {renewed['expires_at']}")
    return OK


# --------------------------------------------------------------------------
# leases
# --------------------------------------------------------------------------
def cmd_lease_acquire(ctx: Ctx) -> int:
    args = ctx.args
    lease = ctx.leases.acquire(
        task_id=args.task,
        holder=args.holder,
        paths=args.paths or [""],
        mode=args.mode,
        ttl=args.ttl,
        token=args.token,
    )
    _print(args, lease, json.dumps(lease, sort_keys=True))
    return OK


def cmd_lease_renew(ctx: Ctx) -> int:
    args = ctx.args
    renewed = ctx.leases.renew(args.group, args.ttl, args.holder)
    _print(args, renewed, json.dumps(renewed, sort_keys=True))
    return OK


def cmd_lease_release(ctx: Ctx) -> int:
    args = ctx.args
    count = ctx.leases.release(args.group)
    _print(args, {"group": args.group, "released": count}, f"released {count} scope(s) of {args.group}")
    return OK if count else FAIL


def cmd_lease_reap(ctx: Ctx) -> int:
    args = ctx.args
    reclaimed = ctx.leases.reap(ctx.ledger)
    _print(args, {"reclaimed": reclaimed}, f"reclaimed {len(reclaimed)} task(s): {', '.join(reclaimed) or '-'}")
    return OK


def cmd_lease_list(ctx: Ctx) -> int:
    entries = ctx.leases.active()
    rows = [
        f"{e['group']}\t{e['task']}\t{e['holder']}\t{e['mode']}\t{int(e['expires_at'])}\t{','.join(e['paths'])}"
        for e in entries
    ]
    _print(ctx.args, {"leases": entries}, "\n".join(rows) or "(no active leases)")
    return OK


def cmd_lease_snapshot(ctx: Ctx) -> int:
    target = Path(ctx.args.out) if ctx.args.out else ctx.repo / "ledger" / "leases.snapshot.jsonl"
    path = ctx.leases.snapshot(target)
    _print(ctx.args, {"snapshot": str(path)}, str(path))
    return OK


# --------------------------------------------------------------------------
# risk / gate / approval
# --------------------------------------------------------------------------
def cmd_risk_classify(ctx: Ctx) -> int:
    base = resolve_base(ctx.repo, ctx.args.base)
    fork = merge_base(ctx.repo, base)
    changes = changed_files(ctx.repo, fork)
    body = diff_text(ctx.repo, fork)
    result = classify(changes, body, ctx.config.risk_rules(), protected=ctx.config.protected_patterns(), critical=ctx.config.critical_patterns())
    payload = result.as_dict()
    payload["base"] = base
    _print(ctx.args, payload, f"{result.cls}\t{','.join(result.signals) or '-'}\t{result.digest}")
    return OK


def _task_worktree(ctx: Ctx, task_id: str, explicit) -> Path | None:
    """Gate the task's own worktree when it has one.

    Without this, `gate run` from the main checkout judged whatever the maintainer had
    lying around there (see the T-0012 gate result in the 2026-11-29 review).
    """

    if explicit:
        return Path(explicit)
    candidate = ctx.repo / ".orchestra" / "worktrees" / task_id
    return candidate if (candidate / ".git").exists() else None


def cmd_gate_run(ctx: Ctx) -> int:
    args = ctx.args
    token = args.token
    if args.token_file:
        token = Path(args.token_file).read_text(encoding="utf-8").strip()
    result = run_gate(
        repo=ctx.repo,
        task_id=args.task,
        stage=args.stage,
        ledger=ctx.ledger,
        store=ctx.store,
        clock=ctx.clock,
        config=ctx.config,
        base=args.base,
        token=token,
        out_dir=Path(args.out_dir) if args.out_dir else None,
        worktree=_task_worktree(ctx, args.task, args.worktree),
    )
    lines = [f"{'PASS' if step['ok'] else 'FAIL'}\t{step['name']}\t{step['detail']}" for step in result["steps"]]
    _print(args, result, "\n".join(lines) + f"\n=> {'PASS' if result['ok'] else 'FAIL'} risk={result['risk'].get('class', '-')}")
    if result["ok"]:
        return OK
    return NEEDS_APPROVAL if result["requires_approval"] else FAIL


def cmd_approval_keygen(ctx: Ctx) -> int:
    path = generate_key(ctx.repo, force=ctx.args.force)
    _print(ctx.args, {"key": str(path)}, str(path))
    return OK


def cmd_approval_issue(ctx: Ctx) -> int:
    args = ctx.args
    payload = issue(
        read_key(ctx.repo),
        kind=args.kind,
        by=args.by,
        clock=ctx.clock,
        ttl=args.ttl,
        subject=args.subject,
        prediction=args.prediction,
        rollback=args.rollback,
        approval_id=args.id,
    )
    if args.out:
        Path(args.out).write_text(json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    _print(args, payload, payload["token"])
    return OK


def cmd_approval_verify(ctx: Ctx) -> int:
    args = ctx.args
    token = args.token
    if args.token_file:
        raw = Path(args.token_file).read_text(encoding="utf-8").strip()
        if raw.startswith("{"):
            raw = json.loads(raw)["token"]
        token = raw
    payload = verify(
        read_key(ctx.repo),
        token,
        clock=ctx.clock,
        store=ctx.store,
        subject=args.subject,
        kinds=(args.kind,) if args.kind else None,
    )
    _print(args, payload, f"valid: {payload['approval_id']} by {payload['by']} until {payload['expires_at']}")
    return OK


# --------------------------------------------------------------------------
# budget / trend
# --------------------------------------------------------------------------
def cmd_budget_set(ctx: Ctx) -> int:
    args = ctx.args
    ctx.store.budget_set(args.scope, args.ceiling)
    state = {row["scope"]: row for row in ctx.store.budget_state()}
    _print(args, state, f"{args.scope}\tceiling={args.ceiling}")
    return OK


def cmd_budget_list(ctx: Ctx) -> int:
    rows = ctx.store.budget_state()
    lines = []
    for row in rows:
        ceiling = "-" if row["ceiling"] is None else f"{row['ceiling']:.2f}"
        lines.append(f"{row['scope']}\t{row['spent']:.2f}/{ceiling}")
    _print(ctx.args, {"budget": rows}, "\n".join(lines) or "(no envelopes registered)")
    return OK


def _metric(row: dict, dotted: str):
    node: object = row
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def cmd_trend(ctx: Ctx) -> int:
    args = ctx.args
    target = Path(args.out) if args.out else ctx.repo / ".orchestra" / "metrics" / "snapshots.jsonl"
    if not target.exists():
        raise LedgerError(f"no metric snapshots at {target}; run `status --append` first")
    rows = [json.loads(line) for line in target.read_text(encoding="utf-8").splitlines() if line.strip()]
    if args.last:
        rows = rows[-args.last :]
    if not rows:
        raise LedgerError("snapshot file is empty")
    first, last = rows[0], rows[-1]
    keys = [
        "tasks.total",
        "wip",
        "leases.active",
        "leases.expired_24h",
        "gates.passed_24h",
        "gates.failed_24h",
    ]
    series = []
    for key in keys:
        start, end = _metric(first, key), _metric(last, key)
        delta = (end - start) if isinstance(start, (int, float)) and isinstance(end, (int, float)) else None
        series.append({"metric": key, "first": start, "last": end, "delta": delta})
    hours = None
    if isinstance(first.get("at"), (int, float)) and isinstance(last.get("at"), (int, float)):
        hours = round((last["at"] - first["at"]) / 3600, 2)
    payload = {
        "snapshots": len(rows),
        "from": first.get("iso"),
        "to": last.get("iso"),
        "hours": hours,
        "series": series,
    }
    text = "\n".join(
        [f"{len(rows)} snapshots over {hours}h"] + [f"{item['metric']:<22} {item['first']} -> {item['last']}  delta={item['delta']}" for item in series]
    )
    _print(args, payload, text)
    return OK


# --------------------------------------------------------------------------
# parser
# --------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="orchestra", description="Coordination control plane for many CLI agents")
    parser.add_argument("--repo", default=None, help="managed repository (default: .)")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--version", action="version", version=f"orchestra {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    def add(name: str, handler, help_text: str) -> argparse.ArgumentParser:
        node = sub.add_parser(name, help=help_text)
        node.add_argument("--repo", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
        node.set_defaults(handler=handler)
        return node

    node = add("init", cmd_init, "create ledger layout and default config")
    node.add_argument("--force", action="store_true", help="overwrite config")

    status_node = add("status", cmd_status, "metrics snapshot (WIP, leases, gates, budget)")
    status_node.add_argument("--append", action="store_true", help="append the snapshot to the metrics JSONL")
    status_node.add_argument("--out", default=None, help="JSONL path (default: .orchestra/metrics/snapshots.jsonl)")

    trend = add("trend", cmd_trend, "read the metrics JSONL and report first/last deltas")
    trend.add_argument("--last", type=int, default=50)
    trend.add_argument("--out", default=None)

    report_parser = add("report", cmd_report, "write one session report you can hand to a reviewer")
    report_parser.add_argument("--since", default=None, help="ISO timestamp (UTC) or an hour count")
    report_parser.add_argument("--hours", type=float, default=None)
    report_parser.add_argument("--all", action="store_true", help="ignore the window, use the whole event log")
    report_parser.add_argument("--out", default=None, help="output path (default reports/<utc>-session.md)")
    report_parser.add_argument("--limit", type=int, default=20000)

    worktree = add("worktree", lambda ctx: USAGE, "worktree helpers")
    worktree_sub = worktree.add_subparsers(dest="sub", required=True)
    wt_create = worktree_sub.add_parser("create", help="git worktree + task brief for an agent")
    wt_create.add_argument("--task", required=True)
    wt_create.add_argument("--base", default=None)
    wt_create.set_defaults(handler=cmd_worktree_create)

    task = add("task", lambda ctx: USAGE, "task ledger")
    task_sub = task.add_subparsers(dest="sub", required=True)

    p = task_sub.add_parser("new", help="create a task book")
    p.add_argument("--title", required=True)
    p.add_argument("--role", default="patch")
    p.add_argument("--domain", default="core")
    p.add_argument("--lineage", default="local")
    p.add_argument("--paths", nargs="+", required=True)
    p.add_argument("--intent", default=None)
    p.add_argument("--owner", default="")
    p.add_argument("--max-attempts", type=int, default=3)
    p.add_argument("--dep", nargs="*", default=None)
    p.add_argument("--failure-signature", default="")
    p.add_argument("--roadmap", default=None)
    p.add_argument("--target", default=None, help="the task or roadmap item this task is about")
    p.add_argument("--id", default=None)
    p.add_argument(
        "--acceptance",
        action="append",
        default=None,
        metavar="ID|CLASS|CRITERION[|NOTE]",
        help="acceptance criterion, repeatable. class=check (a command decides) or judge "
        "(a person or critic decides from evidence). A bare string means 'check <command>'.",
    )
    p.add_argument(
        "--no-acceptance",
        action="store_true",
        help="declare that this task has no acceptance criteria (not recommended)",
    )
    p.set_defaults(handler=cmd_task_new)

    p = task_sub.add_parser("list", help="list task books")
    p.add_argument("--state", default=None)
    p.set_defaults(handler=cmd_task_list)

    p = task_sub.add_parser("show", help="print one task book")
    p.add_argument("--task", required=True)
    p.set_defaults(handler=cmd_task_show)

    p = task_sub.add_parser("claim", help="claim a task: lease + state transition")
    p.add_argument("--task", required=True)
    p.add_argument("--holder", required=True)
    p.add_argument("--mode", default="write", choices=["read", "write", "module", "repo"])
    p.add_argument("--ttl", type=int, default=None)
    p.add_argument("--token", default=None)
    p.add_argument("--cost", type=float, default=None, help="override the cost charged to the envelopes")
    p.set_defaults(handler=cmd_task_claim)

    p = task_sub.add_parser("transition", help="move a task through the state machine")
    p.add_argument("--task", required=True)
    p.add_argument("--to", required=True)
    p.add_argument("--actor", default="cli")
    p.add_argument("--note", default="")
    p.set_defaults(handler=cmd_task_transition)

    p = task_sub.add_parser("attempt", help="record a failed attempt")
    p.add_argument("--task", required=True)
    p.add_argument("--actor", default="cli")
    p.add_argument("--note", default="")
    p.set_defaults(handler=cmd_task_attempt)

    p = task_sub.add_parser("return", help="hand a task back: dead approach, cooldown, requeue")
    p.add_argument("--task", required=True)
    p.add_argument("--holder", required=True)
    p.add_argument("--reason", required=True, choices=list(DEAD_REASONS))
    p.add_argument("--note", default="")
    p.set_defaults(handler=cmd_task_return)

    p = task_sub.add_parser("dead", help="record an approach that died, for the next claimant")
    p.add_argument("--task", required=True)
    p.add_argument("--reason", required=True, choices=list(DEAD_REASONS))
    p.add_argument("--note", default="")
    p.add_argument("--actor", default="cli")
    p.set_defaults(handler=cmd_task_dead)

    p = task_sub.add_parser("status", help="what happened to my task? (yours / suspended-for-you / reassignable / held-by)")
    p.add_argument("--task", required=True)
    p.add_argument("--holder", required=True)
    p.set_defaults(handler=cmd_task_status)

    p = task_sub.add_parser("resume", help="resume a task after a disconnect (same holder, inside the grace window)")
    p.add_argument("--task", required=True)
    p.add_argument("--holder", required=True)
    p.add_argument("--mode", default="write", choices=["read", "write", "module", "repo"])
    p.add_argument("--ttl", type=int, default=None)
    p.set_defaults(handler=cmd_task_resume)

    p = task_sub.add_parser("heartbeat", help="renew the lease of a claimed task")
    p.add_argument("--task", required=True)
    p.add_argument("--holder", default=None)
    p.add_argument("--ttl", type=int, default=None)
    p.set_defaults(handler=cmd_task_heartbeat)

    lease = add("lease", lambda ctx: USAGE, "path leases")
    lease_sub = lease.add_subparsers(dest="sub", required=True)

    p = lease_sub.add_parser("acquire", help="take a lease on paths")
    p.add_argument("--task", required=True)
    p.add_argument("--holder", required=True)
    p.add_argument("--paths", nargs="*", default=None)
    p.add_argument("--mode", default="write", choices=["read", "write", "module", "repo"])
    p.add_argument("--ttl", type=int, default=None)
    p.add_argument("--token", default=None)
    p.set_defaults(handler=cmd_lease_acquire)

    p = lease_sub.add_parser("renew", help="extend a lease")
    p.add_argument("--group", required=True)
    p.add_argument("--holder", default=None)
    p.add_argument("--ttl", type=int, default=None)
    p.set_defaults(handler=cmd_lease_renew)

    p = lease_sub.add_parser("release", help="release a lease group")
    p.add_argument("--group", required=True)
    p.set_defaults(handler=cmd_lease_release)

    p = lease_sub.add_parser("reap", help="expire stale leases and requeue tasks")
    p.set_defaults(handler=cmd_lease_reap)

    p = lease_sub.add_parser("list", help="list active leases")
    p.set_defaults(handler=cmd_lease_list)

    p = lease_sub.add_parser("snapshot", help="export leases for audit")
    p.add_argument("--out", default=None)
    p.set_defaults(handler=cmd_lease_snapshot)

    budget = add("budget", lambda ctx: USAGE, "cost envelopes (admission control)")
    budget_sub = budget.add_subparsers(dest="sub", required=True)

    p = budget_sub.add_parser("set", help="register or clear the ceiling of a scope")
    p.add_argument("--scope", required=True, help="intent:<id> or lineage:<name>")
    p.add_argument("--ceiling", type=float, required=True)
    p.set_defaults(handler=cmd_budget_set)

    p = budget_sub.add_parser("list", help="show envelopes and spend")
    p.set_defaults(handler=cmd_budget_list)

    risk = add("risk", lambda ctx: USAGE, "risk classification")
    risk_sub = risk.add_subparsers(dest="sub", required=True)
    p = risk_sub.add_parser("classify", help="classify the current diff")
    p.add_argument("--base", default=None)
    p.set_defaults(handler=cmd_risk_classify)

    gate = add("gate", lambda ctx: USAGE, "mechanical gates")
    gate_sub = gate.add_subparsers(dest="sub", required=True)
    p = gate_sub.add_parser("run", help="run the mechanical gate for a task")
    p.add_argument("--task", required=True)
    p.add_argument("--stage", default="impl", choices=["impl", "merge"])
    p.add_argument("--base", default=None)
    p.add_argument("--token", default=None)
    p.add_argument("--token-file", default=None)
    p.add_argument("--out-dir", default=None)
    p.add_argument("--worktree", default=None, help="diff this worktree while the ledger stays in --repo")
    p.set_defaults(handler=cmd_gate_run)

    roadmap = add("roadmap", lambda ctx: USAGE, "the machine queue behind ROADMAP.md")
    roadmap_sub = roadmap.add_subparsers(dest="sub", required=True)

    p = roadmap_sub.add_parser("import", help="turn a research task's proposals into later items")
    p.add_argument("--task", required=True)
    p.add_argument("--from", dest="source", default=None, help="read the proposal file from this tree (e.g. a worktree)")
    p.set_defaults(handler=cmd_roadmap_import)

    p = roadmap_sub.add_parser("list", help="list items")
    p.add_argument("--status", default=None, choices=["later", "next", "done", "dropped"])
    p.set_defaults(handler=cmd_roadmap_list)

    p = roadmap_sub.add_parser("check", help="validate the queue (one next item, ids, shapes)")
    p.set_defaults(handler=cmd_roadmap_check)

    p = roadmap_sub.add_parser("add", help="append an item")
    p.add_argument("--title", required=True)
    p.add_argument("--accept", required=True, help="the command that decides it is done")
    p.add_argument("--scope", nargs="+", required=True)
    p.add_argument("--size", default="S", choices=["S", "M", "L"])
    p.add_argument("--status", default="later", choices=["later", "next", "done", "dropped"])
    p.add_argument("--origin", default="human")
    p.set_defaults(handler=cmd_roadmap_add)

    p = roadmap_sub.add_parser("triage", help="cheap feasibility on every later item")
    p.set_defaults(handler=cmd_roadmap_triage)

    p = roadmap_sub.add_parser("accept", help="mark an item done (needs a merged task + its acceptance command)")
    p.add_argument("--item", required=True)
    p.set_defaults(handler=cmd_roadmap_accept)

    p = roadmap_sub.add_parser("promote", help="move one feasible later item to next and create its task")
    p.add_argument("--item", required=True)
    p.add_argument("--intent", default=None)
    p.add_argument("--role", default="patch")
    p.add_argument("--allow-green", action="store_true",
                   help="promote even though accept already passes on the base (a regression guard)")
    p.set_defaults(handler=cmd_roadmap_promote)

    critic = add("critic", lambda ctx: USAGE, "adversarial reviewers")
    critic_sub = critic.add_subparsers(dest="sub", required=True)

    p = critic_sub.add_parser("pair", help="create one critic task for a task or item")
    p.add_argument("--target", required=True, help="T-0000 or R-0000")
    p.add_argument("--size", default="S", choices=["S", "M", "L"])
    p.add_argument("--intent", default=None)
    p.add_argument("--title", default=None)
    p.set_defaults(handler=cmd_critic_pair)

    p = critic_sub.add_parser("status", help="pool, confirm streaks and open critic tasks")
    p.set_defaults(handler=cmd_critic_status)

    handle = add("handle", lambda ctx: USAGE, "handle registry (one SSH key per handle)")
    handle_sub = handle.add_subparsers(dest="sub", required=True)
    p = handle_sub.add_parser("add", help="register a handle's public key")
    p.add_argument("--handle", required=True)
    p.add_argument("--key", required=True, help="path to an OpenSSH public key file")
    p.set_defaults(handler=cmd_handle_add)
    p = handle_sub.add_parser("list", help="list registered handles")
    p.set_defaults(handler=cmd_handle_list)

    claim = add("claim", cmd_claim, "take a git-native claim on a task (refs/claims/<task>)")
    claim.add_argument("--task", required=True)
    claim.add_argument("--handle", required=True)
    claim.add_argument("--ttl", type=int, default=None)
    claim.add_argument("--base", default=None)
    claim.add_argument("--sign-key", default=None, help="private key used to sign the claim commit")
    claim.add_argument("--allow-unsigned", action="store_true")

    beat = add("beat", cmd_beat, "renew a claim")
    beat.add_argument("--task", required=True)
    beat.add_argument("--handle", required=True)
    beat.add_argument("--ttl", type=int, default=None)
    beat.add_argument("--sign-key", default=None)

    release = add("release", cmd_release, "release a claim (optionally with a reason)")
    release.add_argument("--task", required=True)
    release.add_argument("--handle", required=True)
    release.add_argument("--reason", default=None, choices=list(DEAD_REASONS))
    release.add_argument("--note", default="")
    release.add_argument("--sign-key", default=None, help="proves you hold the handle's key")
    release.add_argument("--allow-unsigned", action="store_true")
    beat.add_argument("--allow-unsigned", action="store_true")

    reap = add("reap", cmd_reap, "delete expired (and forged) claims (run from a scheduled job)")
    reap.add_argument("--dry-run", action="store_true")
    reap.add_argument("--allow-unsigned", action="store_true", help="do not delete unsigned claims")

    merge = add("merge", cmd_merge, "poll one task: gate it and fast-forward T0 work")
    merge.add_argument("--task", required=True)
    merge.add_argument("--dry-run", action="store_true")
    merge.add_argument("--allow-risk", action="store_true", help="merge T1/T2 as well (humans only)")
    merge.add_argument("--allow-unsigned", action="store_true", help="honour unsigned claims (local dev)")
    merge.add_argument("--by", default=None, help="the human accepting a T1/T2 merge (required with --allow-risk)")
    review = add("review", cmd_review, "apply a critic task's verdict (a refutation blocks a conclusion)")
    review.add_argument("--task", required=True)
    review.add_argument("--from", dest="source", default=None)

    research = add("research", cmd_research, "one round: accept, triage, promote, work (honours rounds/budget/hours)")
    research.add_argument("--rounds", type=int, default=1)
    research.add_argument("--budget", type=float, default=None, help="round budget; 1 unit per round")
    research.add_argument("--hours", type=float, default=None, help="wall-clock budget for the whole run")
    research.add_argument("--intent", default=None)
    research.add_argument("--agent-cmd", default=None)
    research.add_argument("--agent-env", nargs="*", default=None)
    research.add_argument("--holder", default="research")
    research.add_argument("--idle-sleep", type=float, default=0.0)
    research.add_argument("--stop-file", default=None)
    approval = add("approval", lambda ctx: USAGE, "human approval tokens")
    approval_sub = approval.add_subparsers(dest="sub", required=True)

    p = approval_sub.add_parser("keygen", help="create the local signing key")
    p.add_argument("--force", action="store_true")
    p.set_defaults(handler=cmd_approval_keygen)

    p = approval_sub.add_parser("issue", help="sign an approval (humans only)")
    p.add_argument("--kind", required=True, choices=["repo_lease", "merge", "irreversible"])
    p.add_argument("--by", required=True)
    p.add_argument("--ttl", type=int, default=3600)
    p.add_argument("--subject", default="")
    p.add_argument("--prediction", required=True)
    p.add_argument("--rollback", required=True)
    p.add_argument("--id", default=None)
    p.add_argument("--out", default=None)
    p.set_defaults(handler=cmd_approval_issue)

    p = approval_sub.add_parser("verify", help="verify an approval token")
    p.add_argument("--token", default=None)
    p.add_argument("--token-file", default=None)
    p.add_argument("--subject", default="")
    p.add_argument("--kind", default=None)
    p.set_defaults(handler=cmd_approval_verify)

    loop = add("loop", cmd_loop, "supervisor: claim, run an agent, gate, review, repeat")
    loop.add_argument("--domain", default=None)
    loop.add_argument("--max-rounds", type=int, default=1)
    loop.add_argument("--once", action="store_true", help="one round and exit (cron-friendly)")
    loop.add_argument("--idle-sleep", type=float, default=5.0)
    loop.add_argument("--stop-file", default=None)
    loop.add_argument("--agent-cmd", default=None, help='e.g. "{python} my_agent.py {brief}"')
    loop.add_argument("--agent-env", nargs="*", default=None, help="KEY=VALUE pairs passed to the agent")
    loop.add_argument("--holder", default="loop")
    loop.add_argument("--timeout", type=float, default=1800.0)
    loop.add_argument("--heartbeat", type=float, default=0.0, help="lease renewal interval in seconds (0 = auto: ttl/3, at most 60)")

    stop = add("stop", cmd_stop, "write the kill-switch file so a loop stops after this round")
    stop.add_argument("--file", default=None)
    stop.add_argument("--by", default="human")

    resume = add("resume", cmd_resume, "remove the kill-switch file")
    resume.add_argument("--file", default=None)

    bench = add("bench", lambda ctx: USAGE, "benchmark configurations against hidden tests (docs/16-bench.md)")
    bench_sub = bench.add_subparsers(dest="sub", required=True)

    def bench_common(node, tasks: bool = True) -> None:
        node.add_argument("--suite", default=None, help="suite directory (default: <repo>/bench)")
        if tasks:
            node.add_argument("--task", action="append", default=None, help="only this task (repeatable)")

    p = bench_sub.add_parser("run", help="run tasks x configs x repeats and record the result")
    bench_common(p)
    p.add_argument("--config", action="append", default=None, help="config name from configs.json (repeatable)")
    p.add_argument("--tier", action="append", default=None, choices=["easy", "medium", "hard"])
    p.add_argument("--kind", action="append", default=None, choices=["patch", "feature", "cross_module"])
    p.add_argument("--runs", type=int, default=3, help="repeats per task and config (>= 3 to see variance)")
    p.add_argument("--agent-cmd", default=None, help='e.g. "{python} {orchestra}/scripts/agent_run.py {brief} --agent claude -m sonnet"')
    p.add_argument("--timeout", type=float, default=1800.0, help="seconds per agent invocation")
    p.add_argument("--jobs", type=int, default=1, help="attempts in parallel")
    p.add_argument("--label", default="", help="what changed in this run, e.g. 'handoff.json on'")
    p.add_argument("--baseline", default=None, help="config the others are compared to (default: first single-mode config)")
    p.add_argument("--out", default=None, help="results directory (default: <repo>/ledger/bench)")
    p.add_argument("--workdir", default=None, help="where attempt repos are built (default: a temp dir)")
    p.add_argument("--keep", action="store_true", help="keep attempt repos for inspection")
    p.set_defaults(handler=cmd_bench_run)

    p = bench_sub.add_parser("validate", help="check every task is red on the fixture and green with its solution")
    bench_common(p)
    p.set_defaults(handler=cmd_bench_validate)

    p = bench_sub.add_parser("list", help="list tasks and configs")
    bench_common(p, tasks=False)
    p.set_defaults(handler=cmd_bench_list)

    p = bench_sub.add_parser("history", help="one line per recorded run, oldest first")
    p.add_argument("--out", default=None)
    p.add_argument("--last", type=int, default=20)
    p.add_argument("--config", default=None, help="only this config")
    p.set_defaults(handler=cmd_bench_history)

    p = bench_sub.add_parser("compare", help="compare two recorded runs config by config")
    p.add_argument("before")
    p.add_argument("after")
    p.add_argument("--out", default=None)
    p.set_defaults(handler=cmd_bench_compare)

    p = bench_sub.add_parser("multidev", help="several developers sharing a trunk: compare cross-domain policies (docs/17)")
    p.add_argument("action", choices=["run", "validate"])
    p.add_argument("--scenarios", default=None, help="scenario directory (default: <repo>/bench/multidev)")
    p.add_argument("--scenario", action="append", default=None, help="only this scenario (repeatable)")
    p.add_argument("--mode", action="append", default=None, choices=["none", "ghflow", "issue", "stack", "split"])
    p.add_argument("--seeds", type=int, default=10)
    p.add_argument("--resolve-error", type=float, default=None,
                   help="probability that a rework resolves someone else's change wrongly (default 0.3)")
    p.add_argument("--git-board", action="store_true", help="route the board through a real bare origin and clones")
    p.add_argument("--label", default="")
    p.add_argument("--out", default=None, help="results directory (default: <repo>/ledger/bench)")
    p.set_defaults(handler=cmd_bench_multidev)

    # -- cross-machine board (docs/17) ------------------------------------------
    board = add("board", lambda ctx: USAGE, "cross-machine coordination board on refs/orchestra/board (docs/17)")
    board_sub = board.add_subparsers(dest="sub", required=True)

    def board_common(node) -> None:
        node.add_argument("--remote", default="origin")
        node.add_argument("--mode", default=None, choices=["issue", "split"], help="override [coordination] cross_domain")

    p = board_sub.add_parser("show", help="print the board (tasks, live reservations, grants)")
    board_common(p)
    p.set_defaults(handler=cmd_board_show)
    p = board_sub.add_parser("new", help="create a task (or, with --issue, a cross-domain issue) with a board-wide id")
    board_common(p)
    p.add_argument("--title", required=True)
    p.add_argument("--paths", nargs="+", required=True)
    p.add_argument("--author", required=True)
    p.add_argument("--issue", action="store_true", help="publish as a cross-domain issue (issue mode)")
    p.add_argument("--reason", default="")
    p.set_defaults(handler=cmd_board_new)
    p = board_sub.add_parser("claim", help="reserve a task's paths (exit 3 on conflict)")
    board_common(p)
    p.add_argument("--task", required=True)
    p.add_argument("--holder", required=True)
    p.set_defaults(handler=cmd_board_claim)
    for name, help_text in (("beat", "renew a reservation"), ("release", "release a reservation")):
        p = board_sub.add_parser(name, help=help_text)
        board_common(p)
        p.add_argument("--task", required=True)
        p.add_argument("--holder", required=True)
        if name == "release":
            p.add_argument("--done", action="store_true", help="the task merged")
        p.set_defaults(handler=cmd_board_beat if name == "beat" else cmd_board_release)
    p = board_sub.add_parser("gate", help="mark an issue's change as gated (others may stack on it), or --reopen it")
    board_common(p)
    p.add_argument("--task", required=True)
    p.add_argument("--holder", required=True)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--subject", help="the gated change's patch-id (git patch-id --stable)")
    g.add_argument("--reopen", action="store_true", help="the change is being reworked: stop accepting stacked work")
    p.set_defaults(handler=cmd_board_gate)
    p = board_sub.add_parser("reap", help="drop expired reservations")
    board_common(p)
    p.set_defaults(handler=cmd_board_reap)
    p = board_sub.add_parser("split", help="split a cross-domain task: contract + one child per domain (split mode)")
    board_common(p)
    p.add_argument("--task", required=True)
    p.add_argument("--author", required=True)
    p.add_argument("--child", action="append", required=True,
                   help='"title|path,path[|contract]" (repeatable)')
    p.set_defaults(handler=cmd_board_split)
    p = board_sub.add_parser("grant", help="as a domain owner, let someone change some of your files for one task (split mode)")
    board_common(p)
    p.add_argument("--task", required=True)
    p.add_argument("--grantee", required=True)
    p.add_argument("--domain", required=True)
    p.add_argument("--paths", nargs="+", required=True)
    p.add_argument("--max-files", type=int, default=None)
    p.add_argument("--signer", required=True)
    p.add_argument("--sign-key", required=True)
    p.set_defaults(handler=cmd_board_grant)
    p = board_sub.add_parser("approve", help="sign your approval of a change (bound to its patch-id)")
    board_common(p)
    p.add_argument("--task", required=True)
    p.add_argument("--signer", required=True)
    p.add_argument("--sign-key", required=True)
    p.add_argument("--base", default="main")
    p.add_argument("--head", required=True)
    p.set_defaults(handler=cmd_board_approve)
    p = board_sub.add_parser("check-merge", help="who still has to sign before this change may merge (exit 4 if anyone)")
    board_common(p)
    p.add_argument("--task", required=True)
    p.add_argument("--author", required=True)
    p.add_argument("--base", default="main")
    p.add_argument("--head", required=True)
    p.set_defaults(handler=cmd_board_check_merge)

    return parser


def _extract(argv: list[str], name: str) -> tuple[str | None, list[str]]:
    """Accept global options anywhere (``orchestra task new --repo X ...``)."""

    value: str | None = None
    rest: list[str] = []
    index = 0
    while index < len(argv):
        item = argv[index]
        if item == name and index + 1 < len(argv):
            value = argv[index + 1]
            index += 2
            continue
        if item.startswith(name + "="):
            value = item.split("=", 1)[1]
            index += 1
            continue
        rest.append(item)
        index += 1
    return value, rest


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    raw = list(sys.argv[1:] if argv is None else argv)
    wants_json = "--json" in raw
    raw = [item for item in raw if item != "--json"]
    repo, raw = _extract(raw, "--repo")
    args = parser.parse_args(raw)
    args.repo = repo
    args.json = wants_json
    ctx = Ctx(args)
    try:
        return int(args.handler(ctx))
    except GitClaimConflict as exc:
        print(f"claim conflict: {exc}", file=sys.stderr)
        return CONFLICT
    except (GitCoordError, HandleError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return FAIL
    except AdmissionError as exc:
        detail = f" {json.dumps(exc.detail, sort_keys=True, ensure_ascii=False)}" if exc.detail else ""
        print(f"admission refused: {exc}{detail}", file=sys.stderr)
        return ADMISSION
    except LeaseConflict as exc:
        print(f"lease conflict: {exc}", file=sys.stderr)
        return CONFLICT
    except ApprovalError as exc:
        print(f"approval refused: {exc}", file=sys.stderr)
        return NEEDS_APPROVAL
    except (GateError, OSError) as exc:
        print(f"infrastructure fault (not a verdict): {exc}", file=sys.stderr)
        return FAULT
    except (LedgerError, StateError, LeaseError, PolicyError, RoadmapError, BenchError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return FAIL
    except subprocess.CalledProcessError as exc:  # pragma: no cover - defensive
        print(f"command failed: {exc}", file=sys.stderr)
        return FAIL
    finally:
        ctx.close()



# --------------------------------------------------------------------------
# return / dead / loop / stop
# --------------------------------------------------------------------------
def cmd_task_return(ctx: Ctx) -> int:
    args = ctx.args
    task = return_task(ctx, args.task, args.holder, args.reason, note=args.note)
    _print(args, task, f"{task['id']} -> {task['state']} ({args.reason})")
    return OK


def cmd_task_dead(ctx: Ctx) -> int:
    args = ctx.args
    task = ctx.ledger.add_dead(args.task, args.reason, args.note, actor=args.actor)
    _print(args, task, f"{task['id']} dead: {args.reason} ({len(task.get('dead', []))} recorded)")
    return OK


def _agent_env(items) -> dict:
    env: dict[str, str] = {}
    for item in items or []:
        if "=" not in item:
            raise LedgerError(f"--agent-env expects KEY=VALUE, got {item!r}")
        key, value = item.split("=", 1)
        env[key] = value
    return env


def cmd_loop(ctx: Ctx) -> int:
    args = ctx.args
    command = split_command(args.agent_cmd) if args.agent_cmd else None
    summary = run_loop(
        ctx,
        domain=args.domain,
        max_rounds=1 if args.once else args.max_rounds,
        idle_sleep=args.idle_sleep,
        stop_file=Path(args.stop_file) if args.stop_file else None,
        agent_command=command,
        env_extra=_agent_env(args.agent_env),
        holder=args.holder,
        timeout=args.timeout,
        heartbeat=args.heartbeat,
        log=(lambda message: None) if args.json else print,
    )
    text = (
        f"rounds={summary['rounds_done']} review={summary['review']} "
        f"failed={summary['failed']} idle={summary['idle']}"
    )
    if summary.get("lease_lost"):
        text += f" lease_lost={summary['lease_lost']}"
    if summary["stopped_reason"]:
        text += f" stopped={summary['stopped_reason']}"
    _print(args, summary, text)
    return OK


def cmd_stop(ctx: Ctx) -> int:
    path = Path(ctx.args.file) if ctx.args.file else ctx.repo / ".orchestra" / "STOP"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"stopped at {ctx.clock.iso()} by {ctx.args.by}\n", encoding="utf-8")
    _print(ctx.args, {"stop_file": str(path)}, str(path))
    return OK


def cmd_resume(ctx: Ctx) -> int:
    path = Path(ctx.args.file) if ctx.args.file else ctx.repo / ".orchestra" / "STOP"
    removed = path.exists()
    if removed:
        path.unlink()
    _print(ctx.args, {"stop_file": str(path), "removed": removed}, f"{path} removed" if removed else "no stop file")
    return OK


# --------------------------------------------------------------------------
# bench
# --------------------------------------------------------------------------
def _suite(ctx: Ctx) -> Path:
    return Path(ctx.args.suite) if getattr(ctx.args, "suite", None) else ctx.repo / "bench"


def cmd_bench_run(ctx: Ctx) -> int:
    from .bench import run_bench

    args = ctx.args
    payload = run_bench(
        repo=ctx.repo,
        suite=_suite(ctx),
        config_names=args.config,
        task_ids=args.task,
        tiers=args.tier,
        kinds=args.kind,
        repeats=args.runs,
        agent_cmd=args.agent_cmd,
        timeout=args.timeout,
        jobs=args.jobs,
        label=args.label,
        out=args.out,
        keep=args.keep,
        workdir=args.workdir,
        baseline=args.baseline,
        log=(lambda message: None) if args.json else print,
    )
    if args.json:
        _print(args, {k: payload[k] for k in ("meta", "summary", "comparison", "files")})
    else:
        from .bench import render

        print(render(payload))
        print(f"recorded: {payload['files']['json']}")
    errors = sum(row["errors"] for row in payload["summary"].values())
    return FAULT if errors and errors == len(payload["results"]) else OK


def cmd_bench_multidev(ctx: Ctx) -> int:
    import datetime
    import tempfile

    from . import multidev

    args = ctx.args
    root = Path(args.scenarios) if args.scenarios else ctx.repo / "bench" / "multidev"
    scenarios = multidev.load_scenarios(root, args.scenario)
    if not scenarios:
        raise BenchError(f"no scenarios in {root}")
    workdir = Path(tempfile.mkdtemp(prefix="orchestra-multidev-"))
    try:
        tester = multidev.Tester(workdir)
        if args.action == "validate":
            report = {sc["id"]: multidev.validate(sc, tester) for sc in scenarios}
            bad = {k: v for k, v in report.items() if v}
            text = "\n".join(f"{k}: {'ok' if not v else '; '.join(v)}" for k, v in report.items())
            _print(args, {"scenarios": report, "digest": multidev.scenario_digest(scenarios)},
                   text + f"\nsuite {multidev.scenario_digest(scenarios)}")
            return OK if not bad else FAIL
        modes = args.mode or list(multidev.MODES)
        done = [0]
        total = len(scenarios) * len(modes) * args.seeds

        def progress(res):
            done[0] += 1
            if not args.json and done[0] % 20 == 0:
                print(f"  {done[0]}/{total} runs", file=sys.stderr)

        extra = {} if args.resolve_error is None else {"resolve_error": args.resolve_error}
        result = multidev.run_experiment(scenarios, modes, args.seeds, workdir, git_board=args.git_board,
                                         progress=progress, **extra)
    finally:
        import shutil

        shutil.rmtree(workdir, ignore_errors=True)
    when = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    run_id = "multidev-" + when.replace(":", "").replace("-", "")
    meta = {"run_id": run_id, "when": when, "version": __version__, "label": args.label,
            "scenarios": len(scenarios), "digest": multidev.scenario_digest(scenarios), "seeds": args.seeds,
            "modes": modes, "git_board": args.git_board,
            "resolve_error": multidev.RESOLVE_ERROR if args.resolve_error is None else args.resolve_error,
            "constants": {k: getattr(multidev, k) for k in ("TICK", "LIMIT_HOURS", "MAX_REWORK", "REWORK_FACTOR",
                                                              "MIN_REVIEW_MINUTES", "MINUTES_PER_LINE",
                                                              "GRANT_MINUTES_BASE", "GRANT_MINUTES_PER_FILE")}}
    out = Path(args.out) if args.out else ctx.repo / "ledger" / "bench"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{run_id}.json").write_text(json.dumps({"meta": meta, **result}, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    markdown = multidev.render_markdown(result, meta)
    (out / f"{run_id}.md").write_text(markdown, encoding="utf-8")
    with (out / "history.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"run_id": run_id, "kind": "multidev", "when": when, "label": args.label,
                                 "digest": meta["digest"], "decision": result["summary"]["decision"],
                                 "versus_baseline": {m: v["beats"] for m, v in (result["summary"]["versus_baseline"] or {}).items()}}) + "\n")
    if args.json:
        _print(args, {"meta": meta, "summary": result["summary"], "files": [str(out / f"{run_id}.json")]})
    else:
        print(markdown)
        print(f"recorded: {out / (run_id + '.json')}")
    return OK


# --------------------------------------------------------------------------
# board (docs/17)
# --------------------------------------------------------------------------
def _board(ctx: Ctx):
    from . import board as B

    if ctx.config is None:
        raise PolicyError(f"no config/orchestra.toml under {ctx.repo}")
    return B, B.Board(ctx.repo, remote=ctx.args.remote), B.Policy.from_config(ctx.config, ctx.args.mode)


def _board_call(ctx: Ctx, fn, text) -> int:
    B, board, _ = _board(ctx)
    try:
        result = board.transact(fn, message=f"board {ctx.args.sub}")
    except B.BoardConflict as exc:
        _print(ctx.args, {"ok": False, "reason": exc.reason, "detail": exc.detail}, None)
        print(f"board conflict ({exc.reason}): {exc}", file=sys.stderr)
        return CONFLICT
    except B.BoardRefused as exc:
        _print(ctx.args, {"ok": False, "reason": exc.reason, "detail": exc.detail}, None)
        print(f"refused ({exc.reason}): {exc}", file=sys.stderr)
        return FAIL
    except B.BoardError as exc:
        print(f"infrastructure fault (not a verdict): {exc}", file=sys.stderr)
        return FAULT
    _print(ctx.args, result if isinstance(result, dict) else {"result": result}, text(result))
    return OK


def cmd_board_show(ctx: Ctx) -> int:
    B, board, _ = _board(ctx)
    data = board.read()
    now = ctx.clock.now()
    live = B.live_reservations(data, now)
    lines = [f"{t['id']}\t{t['state']}\t{t['kind']}\t{','.join(t['domains'])}\t{t['title']}" for t in data["tasks"].values()]
    lines += [f"reserved {k}\t{v.get('holder') or '-'}\t{v['kind']}"
              + (f"\t{B.issue_state(data, k, now)}" if v["kind"] == "issue" else "") + f"\t{' '.join(v['paths'])}"
              for k, v in live.items()]
    _print(ctx.args, {**data, "live": live}, "\n".join(lines) or "(empty board)")
    return OK


def cmd_board_new(ctx: Ctx) -> int:
    B, _, policy = _board(ctx)
    a = ctx.args
    return _board_call(ctx, lambda d: B.create_task(d, policy, title=a.title, paths=a.paths, author=a.author,
                                                     now=ctx.clock.now(), kind="issue" if a.issue else "task",
                                                     reason=a.reason),
                       lambda t: f"{t['id']} {t['kind']} {','.join(t['domains'])}")


def cmd_board_claim(ctx: Ctx) -> int:
    B, _, policy = _board(ctx)
    a = ctx.args
    return _board_call(ctx, lambda d: B.claim(d, policy, a.task, a.holder, ctx.clock.now()),
                       lambda r: f"{a.task} reserved by {a.holder} ({r.get('state', 'active')})")


def cmd_board_beat(ctx: Ctx) -> int:
    B, _, _ = _board(ctx)
    a = ctx.args
    return _board_call(ctx, lambda d: B.beat(d, a.task, a.holder, ctx.clock.now()),
                       lambda r: f"{a.task} renewed until {r['expires_at']:.0f}")


def cmd_board_release(ctx: Ctx) -> int:
    B, _, _ = _board(ctx)
    a = ctx.args
    return _board_call(ctx, lambda d: B.release(d, a.task, a.holder, ctx.clock.now(), done=a.done),
                       lambda t: f"{t['id']} -> {t['state']}")


def cmd_board_gate(ctx: Ctx) -> int:
    B, _, _ = _board(ctx)
    a = ctx.args
    subject = None if a.reopen else a.subject
    return _board_call(ctx, lambda d: B.mark_gated(d, a.task, a.holder, subject, ctx.clock.now()),
                       lambda r: f"{a.task} {'gated at ' + subject if subject else 'reopened'}")


def cmd_board_reap(ctx: Ctx) -> int:
    B, _, _ = _board(ctx)
    return _board_call(ctx, lambda d: {"reaped": B.reap(d, ctx.clock.now())},
                       lambda r: "\n".join(f"{x['task']}\t{x['holder']}\t{x['reason']}" for x in r["reaped"]) or "(nothing expired)")


def cmd_board_split(ctx: Ctx) -> int:
    B, _, policy = _board(ctx)
    a = ctx.args
    children = []
    for spec in a.child:
        parts = spec.split("|")
        if len(parts) < 2:
            raise PolicyError(f"--child {spec!r}: expected 'title|path,path[|contract]'")
        children.append({"title": parts[0], "paths": [p for p in parts[1].split(",") if p],
                         "contract": len(parts) > 2 and parts[2] == "contract"})
    return _board_call(ctx, lambda d: {"children": B.split(d, policy, a.task, children, a.author, ctx.clock.now())},
                       lambda r: "\n".join(f"{c['id']}\t{c['kind']}\t{','.join(c['domains'])}\tdeps={','.join(c['deps'])}" for c in r["children"]))


def cmd_board_grant(ctx: Ctx) -> int:
    B, _, policy = _board(ctx)
    a = ctx.args
    payload = B.grant_payload(a.task, a.grantee, a.domain, a.paths,
                              a.max_files if a.max_files is not None else policy.grant_max_files,
                              ctx.clock.now() + policy.grant_ttl)
    signature = B.ssh_sign(a.sign_key, B.GRANT_NS, B.canonical(payload))
    return _board_call(ctx, lambda d: B.add_grant(d, policy, ctx.repo, payload=payload, signer=a.signer, signature=signature),
                       lambda g: f"{g['id']}: {a.grantee} may change {' '.join(g['paths'])} for {a.task}")


def cmd_board_approve(ctx: Ctx) -> int:
    B, _, _ = _board(ctx)
    a = ctx.args
    subject = B.patch_subject(ctx.repo, a.base, a.head)
    signature = B.ssh_sign(a.sign_key, B.APPROVAL_NS, B.canonical(B.approval_payload(a.task, subject, a.signer)))
    return _board_call(ctx, lambda d: B.add_approval(d, ctx.repo, task=a.task, subject=subject, signer=a.signer,
                                                      signature=signature, now=ctx.clock.now()),
                       lambda e: f"{a.task} approved by {a.signer} (patch {subject[:12]})")


def cmd_board_check_merge(ctx: Ctx) -> int:
    B, board, policy = _board(ctx)
    a = ctx.args
    subject = B.patch_subject(ctx.repo, a.base, a.head)
    files = [f for f in git(ctx.repo, "diff", "--name-only", f"{a.base}..{a.head}").splitlines() if f]
    verdict = B.check_merge(board.read(), policy, a.task, files, a.author, subject)
    text = "ok: every required signature is present" if verdict["ok"] else "missing: " + "; ".join(
        f"{n.get('domain') or 'author'} needs one of {', '.join(n['any_of'])}" for n in verdict["missing"])
    _print(a, {**verdict, "subject": subject, "files": files}, text)
    return OK if verdict["ok"] else NEEDS_APPROVAL


def cmd_bench_validate(ctx: Ctx) -> int:
    from .bench import validate_suite

    result = validate_suite(_suite(ctx), ctx.args.task, log=(lambda message: None) if ctx.args.json else print)
    bad = [row["task"] for row in result["tasks"] if not row["ok"]]
    _print(ctx.args, result, f"{len(result['tasks']) - len(bad)}/{len(result['tasks'])} tasks valid, suite {result['suite_digest']}")
    return OK if not bad else FAIL


def cmd_bench_list(ctx: Ctx) -> int:
    from .bench import load_configs, load_suite, suite_digest

    tasks = load_suite(_suite(ctx))
    configs = load_configs(_suite(ctx))
    rows = [f"{t['id']:<32} {t['tier']:<7} {t['kind']:<13} {t['title']}" for t in tasks]
    rows.append("")
    rows += [f"config {name:<20} mode={spec['mode']} {spec.get('description', '')}" for name, spec in configs.items()]
    payload = {
        "suite_digest": suite_digest(tasks),
        "tasks": [{k: t[k] for k in ("id", "tier", "kind", "title", "scope", "digest")} for t in tasks],
        "configs": configs,
    }
    _print(ctx.args, payload, "\n".join(rows))
    return OK


def cmd_bench_history(ctx: Ctx) -> int:
    from .bench import bench_dir, load_history

    rows = load_history(bench_dir(ctx.repo, ctx.args.out))
    if ctx.args.last:
        rows = rows[-ctx.args.last :]
    lines = []
    for row in rows:
        for name, item in row["configs"].items():
            if ctx.args.config and name != ctx.args.config:
                continue
            mean = "-" if item["pass_mean"] is None else f"{item['pass_mean'] * 100:.1f}%"
            sd = "" if item["pass_stdev"] is None else f"±{item['pass_stdev'] * 100:.1f}"
            lines.append(
                f"{row['run_id']}  v{row['version']}@{row['commit'] or '?'}{'*' if row.get('dirty') else ''}  "
                f"suite={row['suite']}  {name:<18} pass={mean}{sd}  tokens={item['tokens'] if item['tokens'] is not None else 'unmetered'}  "
                f"runs/task={item['agent_runs']}  {row.get('label') or ''}"
            )
    _print(ctx.args, {"runs": rows}, "\n".join(lines) or "(no bench runs recorded)")
    return OK


def cmd_bench_compare(ctx: Ctx) -> int:
    from .bench import bench_dir, load_run

    target = bench_dir(ctx.repo, ctx.args.out)
    before, after = load_run(target, ctx.args.before), load_run(target, ctx.args.after)
    warnings = []
    if before["meta"]["suite_digest"] != after["meta"]["suite_digest"]:
        warnings.append("task suites differ: the two runs did not grade the same tasks")
    rows = {}
    for name in sorted(set(before["summary"]) & set(after["summary"])):
        a, b = before["summary"][name], after["summary"][name]
        if before["meta"]["configs"][name]["digest"] != after["meta"]["configs"][name]["digest"]:
            warnings.append(f"config {name} changed between the runs")
        ma, mb = a["pass_rate"]["mean"], b["pass_rate"]["mean"]
        rows[name] = {
            "pass_before": ma,
            "pass_after": mb,
            "delta": None if ma is None or mb is None else round(mb - ma, 4),
            "stdev_before": a["pass_rate"]["stdev"],
            "stdev_after": b["pass_rate"]["stdev"],
            "tokens_before": a["tokens"]["total"],
            "tokens_after": b["tokens"]["total"],
            "false_done_before": a["false_done"]["rate_of_claimed"],
            "false_done_after": b["false_done"]["rate_of_claimed"],
        }
    lines = [f"{before['meta']['run_id']} -> {after['meta']['run_id']}"] + [f"warning: {w}" for w in warnings]
    for name, row in rows.items():
        delta = "-" if row["delta"] is None else f"{row['delta'] * 100:+.1f} pts"
        lines.append(f"{name:<18} pass {row['pass_before']} -> {row['pass_after']} ({delta})  tokens {row['tokens_before']} -> {row['tokens_after']}")
    _print(ctx.args, {"configs": rows, "warnings": warnings}, "\n".join(lines))
    return OK


# --------------------------------------------------------------------------
# roadmap queue / research rounds
# --------------------------------------------------------------------------
def cmd_roadmap_list(ctx: Ctx) -> int:
    items = roadmap_load(ctx.repo)
    if ctx.args.status:
        items = [item for item in items if item.get("status") == ctx.args.status]
    rows = [
        f"{item['id']}\t{item.get('status')}\t{item.get('size')}\t{item.get('title')}\t[{','.join(item.get('scope', []))}]"
        for item in items
    ]
    _print(ctx.args, {"items": items}, "\n".join(rows) or "(empty queue)")
    return OK


def cmd_roadmap_check(ctx: Ctx) -> int:
    items = roadmap_load(ctx.repo)
    problems: list[str] = []
    seen: set[str] = set()
    for item in items:
        problems += [f"{item.get('id')}: {problem}" for problem in roadmap_validate(item)]
        if item.get("id") in seen:
            problems.append(f"duplicate id {item.get('id')}")
        seen.add(item.get("id"))
    pending = [item["id"] for item in items if item.get("status") == "next"]
    if len(pending) > 1:
        problems.append(f"more than one next item: {', '.join(pending)}")
    _print(ctx.args, {"items": len(items), "problems": problems}, "ok" if not problems else "\n".join(problems))
    if problems:
        raise RoadmapError(f"{len(problems)} queue problem(s)")
    return OK


def cmd_roadmap_add(ctx: Ctx) -> int:
    args = ctx.args
    item = roadmap_create(
        ctx.repo,
        title=args.title,
        accept=args.accept,
        scope=args.scope,
        size=args.size,
        status=args.status,
        origin=args.origin,
    )
    _print(args, item, f"{item['id']}\t{item['status']}\t{item['title']}")
    return OK


def cmd_roadmap_triage(ctx: Ctx) -> int:
    results = triage_all(ctx.repo)
    rows = [
        f"{entry['id']}\t{entry['score']}\t{'feasible' if entry['feasible'] else 'blocked'}\t{entry['title']}"
        for entry in results
    ]
    _print(ctx.args, {"triage": results}, "\n".join(rows) or "(no later items)")
    return OK


def cmd_roadmap_accept(ctx: Ctx) -> int:
    result = accept_item(ctx, ctx.args.item)
    _print(ctx.args, result, f"{result['item']['id']} accepted as done ({', '.join(result['tasks'])})")
    return OK


def cmd_roadmap_promote(ctx: Ctx) -> int:
    args = ctx.args
    result = promote_item(ctx, args.item, intent=args.intent, role=args.role, allow_green=args.allow_green)
    for warning in (result.get("feasibility") or {}).get("warnings", []):
        print(f"warning: {warning}", file=sys.stderr)
    _print(args, result, f"{args.item} -> next, task {result['task']['id']}")
    return OK


def cmd_research(ctx: Ctx) -> int:
    args = ctx.args
    command = split_command(args.agent_cmd) if args.agent_cmd else None
    summary = run_research(
        ctx,
        rounds=args.rounds,
        budget=args.budget,
        hours=args.hours,
        intent=args.intent,
        agent_command=command,
        env_extra=_agent_env(args.agent_env),
        holder=args.holder,
        stop_file=Path(args.stop_file) if args.stop_file else None,
        idle_sleep=args.idle_sleep,
        log=(lambda message: None) if args.json else print,
    )
    text = (
        f"rounds={len(summary['rounds'])} done={summary['done'] or '-'} "
        f"promoted={summary['promoted'] or '-'} elapsed={summary['elapsed']}s"
    )
    if summary["stopped_reason"]:
        text += f" stopped={summary['stopped_reason']}"
    _print(args, summary, text)
    return FAIL if summary["needs_human"] else OK


def cmd_roadmap_import(ctx: Ctx) -> int:
    args = ctx.args
    result = import_proposals(ctx, args.task, root=args.source)[0]
    created, rejected = result["created"], result["rejected"]
    text = f"imported {len(created)} item(s), rejected {len(rejected)}"
    if created:
        text += ": " + ", ".join(item["id"] for item in created)
    _print(args, result, text)
    return OK if created else FAIL


def cmd_review(ctx: Ctx) -> int:
    args = ctx.args
    result = apply_verdict(ctx, args.task, root=args.source)
    applied = result["applied"]
    text = f"{result['verdict']} applied to {result['target']}"
    if isinstance(applied, dict) and "status" in applied:
        text += f" -> {applied['status']}"
    _print(args, result, text)
    return OK


def cmd_critic_pair(ctx: Ctx) -> int:
    args = ctx.args
    result = pair_critic(ctx, target=args.target, size=args.size, intent=args.intent, title=args.title)
    if result.get("paired"):
        _print(args, result, f"critic {result['task']['id']} -> {args.target} ({result['holder']})")
        return OK
    _print(args, result, f"no critic paired: {result.get('reason')}")
    return FAIL


def cmd_critic_status(ctx: Ctx) -> int:
    payload = critic_status(ctx)
    rows = [f"{row['holder']}\tstreak={row['confirm_streak']}\tlast={row['last_verdict']}" for row in payload["pool"]]
    rows += [f"open\t{entry['task']}\t{entry['target']}\t{entry['state']}" for entry in payload["open_critics"]]
    _print(ctx.args, payload, "\n".join(rows) or "(no critics)")
    return OK


# --------------------------------------------------------------------------
# git-native coordination: claim / beat / release / reap / merge / handle
# --------------------------------------------------------------------------
def _claim_record(ctx, task_id: str, handle: str, ttl: int, base: str | None) -> dict:
    task = ctx.ledger.load(task_id)
    now = ctx.clock.now()
    return {
        "task": task_id,
        "handle": handle,
        "paths": task["paths"],
        "base": base or "main",
        "started_at": int(now),
        "expires_at": int(now + ttl),
        "ttl": int(ttl),
    }


def cmd_handle_add(ctx: Ctx) -> int:
    args = ctx.args
    key = Path(args.key).read_text(encoding="utf-8") if Path(args.key).exists() else args.key
    path = handle_registry.register(ctx.repo, args.handle, key)
    _print(args, {"handle": args.handle, "key": str(path)}, str(path))
    return OK


def cmd_handle_list(ctx: Ctx) -> int:
    items = handle_registry.list_handles(ctx.repo)
    _print(ctx.args, {"handles": items}, "\n".join(items) or "(no handles registered)")
    return OK


TERMINAL_FOR_CLAIMS = ("merged", "abandoned", "quarantined", "escalated")


def _claim_ttl(ctx: Ctx, requested) -> int:
    ttl = int(requested or (ctx.config.lease_ttl() if ctx.config else coord_git.DEFAULT_TTL))
    cap = ctx.config.max_ttl() if ctx.config else 28800
    if ttl <= 0 or ttl > cap:
        raise LedgerError(f"ttl {ttl}s is outside 1..{cap}s (lease.max_ttl)")
    return ttl


def cmd_claim(ctx: Ctx) -> int:
    args = ctx.args
    verify = not args.allow_unsigned
    if not handle_registry.exists(ctx.repo, args.handle):
        raise LedgerError(f"handle {args.handle!r} is not registered: add handles/{args.handle}.pub first")
    if args.sign_key is None and verify:
        raise LedgerError("a claim must be signed: pass --sign-key <private key> (or --allow-unsigned for local dev)")
    task = ctx.ledger.load(args.task)
    if task["state"] in TERMINAL_FOR_CLAIMS:
        raise LedgerError(f"{args.task} is {task['state']}: it cannot be claimed")
    ttl = _claim_ttl(ctx, args.ttl)
    claims = coord_git.fetch_claims(ctx.repo)
    if args.task in claims:
        record = coord_git.read_claim(ctx.repo, args.task, claims[args.task])
        raise coord_git.ClaimConflict(
            f"{args.task} is claimed by {record.get('handle')} until {record.get('expires_at')}"
        )
    # Count only claims really signed by this handle: forged ones must not lock a handle out.
    mine = [t for t, sha in claims.items()
            if coord_git.read_claim(ctx.repo, t, sha).get("handle") == args.handle
            and (not verify or coord_git.is_verified(ctx.repo, t, sha))]
    limit = ctx.config.per_holder_limit() if ctx.config else 2
    if limit > 0 and len(mine) >= limit:
        raise AdmissionError(f"{args.handle} already holds {len(mine)} claim(s) (limit {limit})",
                            {"reason": "holder_limit", "held": len(mine), "limit": limit})
    record = _claim_record(ctx, args.task, args.handle, ttl, args.base)
    sha = coord_git.claim_commit(ctx.repo, record, args.sign_key)
    if args.sign_key:
        coord_git.verify_claim(ctx.repo, sha, args.handle)  # before the push, not after
    coord_git.push_claim(ctx.repo, args.task, sha)
    payload = {**record, "claim_ref": coord_git.claim_ref(args.task), "claim_sha": sha}
    _print(args, payload, f"{args.task} claimed by {args.handle} until {record['expires_at']} ({sha[:12]})")
    return OK


def cmd_beat(ctx: Ctx) -> int:
    args = ctx.args
    verify = not args.allow_unsigned
    if verify and not args.sign_key:
        raise LedgerError("beat must be signed: pass --sign-key (only the holder can renew)")
    claims = coord_git.fetch_claims(ctx.repo)
    if args.task not in claims:
        raise coord_git.CoordError(f"{args.task} has no claim (it may have been settled or reaped)")
    old_sha = claims[args.task]
    record = coord_git.load_claim(ctx.repo, args.task, old_sha, verify=verify)
    if record.get("handle") != args.handle:
        raise coord_git.ClaimConflict(f"{args.task} is held by {record.get('handle')}, not {args.handle}")
    if coord_git.is_expired(record, ctx.clock.now()):
        raise coord_git.ClaimConflict(f"{args.task}: the claim expired at {record.get('expires_at')}; claim it again")
    ttl = _claim_ttl(ctx, args.ttl or record.get("ttl"))
    record["expires_at"] = int(ctx.clock.now() + ttl)
    record["ttl"] = ttl
    record["renewals"] = int(record.get("renewals", 0)) + 1
    new_sha = coord_git.claim_commit(ctx.repo, record, args.sign_key)
    if verify:
        coord_git.verify_claim(ctx.repo, new_sha, args.handle)
    coord_git.push_claim(ctx.repo, args.task, new_sha, force_lease=old_sha)
    _print(args, {**record, "claim_sha": new_sha}, f"{args.task} renewed until {record['expires_at']}")
    return OK


def cmd_release(ctx: Ctx) -> int:
    args = ctx.args
    verify = not args.allow_unsigned
    claims = coord_git.fetch_claims(ctx.repo)
    if args.task not in claims:
        _print(args, {"task": args.task, "released": False}, f"{args.task} had no claim")
        return OK
    sha = claims[args.task]
    record = coord_git.read_claim(ctx.repo, args.task, sha)
    if record.get("handle") != args.handle:
        raise coord_git.ClaimConflict(f"{args.task} is held by {record.get('handle')}, not {args.handle}")
    if verify:
        coord_git.prove_handle(ctx.repo, args.handle, args.sign_key)
    coord_git.delete_claim(ctx.repo, args.task, sha)
    if args.reason:
        try:
            ctx.ledger.add_dead(args.task, args.reason, args.note, actor=args.handle)
        except Exception:  # noqa: BLE001 - an unknown task must not block the release
            pass
    _print(args, {"task": args.task, "released": True, "reason": args.reason}, f"{args.task} released")
    return OK


def cmd_reap(ctx: Ctx) -> int:
    args = ctx.args
    reaped = coord_git.reap(ctx.repo, ctx.clock.now(), dry_run=args.dry_run, verify=not args.allow_unsigned)
    text = "\n".join(f"{item['task']}\t{item['handle']}\t{item.get('reason', '')}" for item in reaped) or "(nothing expired)"
    _print(args, {"reaped": reaped, "dry_run": args.dry_run}, text)
    return OK


def cmd_merge(ctx: Ctx) -> int:
    args = ctx.args
    task = ctx.ledger.load(args.task)
    if task["state"] not in ("review", "approved"):
        raise LedgerError(f"{args.task} is {task['state']}: only review/approved can be merged")
    claims = coord_git.fetch_claims(ctx.repo)
    if args.task in claims:
        record = coord_git.read_claim(ctx.repo, args.task, claims[args.task])
        forged = not args.allow_unsigned and not coord_git.is_verified(ctx.repo, args.task, claims[args.task])
        if forged:
            print(f"warning: ignoring {args.task}'s claim: not signed by {record.get('handle')!r}", file=sys.stderr)
        elif not coord_git.is_expired(record, ctx.clock.now()):
            raise coord_git.ClaimConflict(
                f"{args.task} is still claimed by {record.get('handle')} until {record.get('expires_at')}"
            )
    branch = f"agent/{task['lineage']}/{task['id']}"
    # Pin the commit once: the gate judges exactly this sha and exactly this sha is merged.
    # Before v0.7.0 the merge worktree was created once and never moved, so a re-run gated
    # the old commit and then fast-forwarded the branch's newer, ungated tip.
    sha = git(ctx.repo, "rev-parse", "--verify", f"{branch}^{{commit}}").strip()
    worktree = ctx.repo / ".orchestra" / "merge" / task["id"]
    if not worktree.exists():
        git(ctx.repo, "worktree", "add", "--detach", str(worktree), sha)
    else:
        git(worktree, "checkout", "-q", "--detach", "--force", sha)
        git(worktree, "clean", "-fdq")
    gate = run_gate(
        repo=ctx.repo, task_id=args.task, stage="merge", ledger=ctx.ledger,
        store=ctx.store, clock=ctx.clock, config=ctx.config, worktree=worktree,
    )
    failed = [step["name"] for step in gate["steps"] if not step["ok"]]
    risk = (gate.get("risk") or {}).get("class")
    if not gate["ok"]:
        _print(args, {"ok": False, "failed": failed, "risk": risk}, f"refused: {', '.join(failed)}")
        return FAIL
    if risk != "T0" and not args.allow_risk:
        _print(args, {"ok": False, "risk": risk}, f"refused: risk {risk} needs review/approval, not auto-merge")
        return NEEDS_APPROVAL
    if risk != "T0" and not args.by:
        raise LedgerError("--allow-risk needs --by <human>: a merge above T0 must name who accepted the risk")
    if args.dry_run:
        _print(args, {"ok": True, "risk": risk, "dry_run": True, "sha": sha}, f"would merge {sha[:12]} (risk {risk})")
        return OK
    git(ctx.repo, "merge", "--ff-only", sha)
    who = args.by or "merge"
    note = f"ff-merged {branch}@{sha[:12]}" + (f"; {risk} accepted by {args.by} via --allow-risk" if risk != "T0" else "")
    if task["state"] == "review":
        ctx.ledger.transition(args.task, "approved", actor=who, note=f"gate passed, {risk}")
    ctx.ledger.transition(args.task, "merged", actor=who, note=note)
    ctx.store.event("task.merged", task_id=args.task, actor=who, sha=sha, risk=risk, allow_risk=bool(args.allow_risk))
    _print(args, {"ok": True, "risk": risk, "branch": branch, "sha": sha}, f"merged {sha[:12]} (risk {risk})")
    return OK


def cmd_task_status(ctx: Ctx) -> int:
    args = ctx.args
    task = ctx.ledger.load(args.task)
    holder = args.holder
    lease = task.get("lease") or {}
    info = ctx.ledger.suspension(task) or {}
    until = int(info.get("until", 0))
    if task["state"] == "suspended":
        if info.get("holder") == holder:
            verdict = "suspended-for-you" if until > int(ctx.clock.now()) else "reassignable"
        else:
            verdict = "suspended-for-other"
    elif task["state"] in ("claimed", "in_progress", "review"):
        verdict = "yours" if lease.get("holder") == holder else f"held-by:{lease.get('holder')}"
    elif task["state"] == "proposed":
        verdict = "available"
    else:
        verdict = f"terminal:{task['state']}"
    payload = {
        "task": task["id"],
        "state": task["state"],
        "verdict": verdict,
        "holder": holder,
        "lease_holder": lease.get("holder"),
        "suspension": info or None,
        "attempt": task["attempt"],
    }
    _print(args, payload, f"{task['id']}\t{verdict}\tattempt {task['attempt']['used']}/{task['attempt']['max']}")
    return OK


def cmd_task_resume(ctx: Ctx) -> int:
    args = ctx.args
    task = ctx.ledger.load(args.task)
    if task["state"] != "suspended":
        raise StateError(f"{task['id']} is {task['state']}: nothing to resume")
    lease = ctx.leases.acquire(
        task_id=task["id"],
        holder=args.holder,
        paths=task["paths"],
        mode=args.mode,
        ttl=args.ttl,
        lineage=task["lineage"],
    )
    try:
        moved = ctx.ledger.resume(args.task, args.holder)
        ctx.ledger.set_lease(args.task, lease)
    except BaseException:
        ctx.leases.release(lease["group"])
        raise
    _print(args, {"task": moved["id"], "state": moved["state"], "lease": lease},
           f"{moved['id']} resumed by {args.holder} (attempt {moved['attempt']['used']}/{moved['attempt']['max']})")
    return OK



def _report_since(ctx: Ctx, args) -> float:
    """--since accepts an ISO timestamp or an hour count; default is the last day."""

    from datetime import datetime, timezone

    now = ctx.clock.now()
    if getattr(args, "all", False):
        return 0.0
    if args.hours:
        return now - float(args.hours) * 3600.0
    if args.since:
        text = str(args.since).strip()
        try:
            return now - float(text) * 3600.0
        except ValueError:
            pass
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError as exc:
            raise LedgerError(f"--since is neither an hour count nor an ISO timestamp: {text}") from exc
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    return now - 24 * 3600.0


def cmd_report(ctx: Ctx) -> int:
    from datetime import datetime, timezone

    from . import report as report_module

    args = ctx.args
    now = ctx.clock.now()
    since = _report_since(ctx, args)
    facts = report_module.collect(ctx, since=since, until=now, limit=args.limit)
    if args.out:
        out = Path(args.out)
    else:
        stamp = datetime.fromtimestamp(now, timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        out = report_module.REPORT_DIR / f"{stamp}-session.md"
    if not out.is_absolute():
        out = ctx.repo / out
    report_module.write(facts, out)
    shown = out.relative_to(ctx.repo) if out.is_relative_to(ctx.repo) else out
    if args.json:
        print(
            json.dumps(
                {
                    "path": str(shown),
                    "since": facts["since"],
                    "until": facts["until"],
                    "counts": facts["counts"],
                    "signals": report_module.signals(facts),
                },
                indent=2,
                ensure_ascii=False,
            )
        )
    else:
        print(shown)
    return 0

if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
