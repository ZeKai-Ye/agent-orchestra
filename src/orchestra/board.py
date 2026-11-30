"""Cross-machine coordination board: one git ref, compare-and-swap on the whole table.

Why one ref (docs/17 §2.2, G1): per-task claim refs (`refs/claims/<task>`, ADR 0010) are
created independently, so "check that no other claim overlaps my paths, then push mine" is
not atomic - two developers pushing two different refs both succeed. Here every
reservation, the task-id counter, cross-domain grants and approvals live in one commit
on `refs/orchestra/board`. A change is: fetch -> apply a pure function to the JSON ->
commit with the old tip as parent -> `push --force-with-lease=<ref>:<old>`. If someone
else moved the ref, the push fails and the whole function is re-applied to the new state.

The pure functions (``claim``, ``split``, ``check_merge`` ...) take and mutate a plain
dict, so policy is unit-testable without git. ``Board.transact`` is the only git code.

Cross-domain work has two interchangeable policies (``[coordination] cross_domain``):

* ``issue`` - a cross-domain task is published as an issue. Claiming it blocks only the
  paths it declares; tasks already holding overlapping paths are drained (the issue is
  ``pending`` until they finish), new overlapping claims are refused. One blocking issue
  per domain, a short TTL and a hard maximum block time. Every touched domain's owner
  signs the merge.
* ``split`` - a cross-domain task cannot be claimed as one. Either it is split into a
  contract child (interface files only) plus one child per domain, all reserved in one
  CAS, or each foreign domain's owner signs a one-shot grant up front; within the grant
  the author's own signature is enough.

Signatures are OpenSSH (`ssh-keygen -Y sign/verify`) against `handles/<name>.pub`, so an
approval made on one machine verifies on every other (G4), and a name cannot be claimed
without its private key.
"""

from __future__ import annotations

import copy
import json
import os
import random
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

from .paths import is_within, matches_any, normalize, normalize_many, overlaps

BOARD_REF = "refs/orchestra/board"
BOARD_FILE = "board.json"
UNOWNED = "_unowned"
MODES = ("issue", "split")

DEFAULT_COORDINATION = {
    "cross_domain": "issue",
    "task_ttl": 4 * 3600,
    "issue_ttl": 2 * 3600,
    "issue_max_block": 24 * 3600,
    "grant_ttl": 24 * 3600,
    "grant_max_files": 3,
    # issue mode: work blocked by an issue whose change is finished and under review may build
    # on top of it (a stacked change) instead of waiting for the merge (docs/17 §10.4)
    "stack": False,
}


class BoardError(RuntimeError):
    """The board could not be read or written."""


class BoardConflict(BoardError):
    """Somebody else holds overlapping paths (exit code 3)."""

    def __init__(self, message: str, reason: str = "conflict", detail: dict | None = None) -> None:
        super().__init__(message)
        self.reason = reason
        self.detail = detail or {}


class BoardRefused(BoardError):
    """The policy forbids this action (exit code 1)."""

    def __init__(self, message: str, reason: str = "refused", detail: dict | None = None) -> None:
        super().__init__(message)
        self.reason = reason
        self.detail = detail or {}


# --------------------------------------------------------------------------
# policy inputs
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class Policy:
    domains: dict            # name -> {"paths": [...], "owners": [...]}
    interfaces: tuple        # path patterns or prefixes that are shared contracts
    mode: str = "issue"
    task_ttl: int = DEFAULT_COORDINATION["task_ttl"]
    issue_ttl: int = DEFAULT_COORDINATION["issue_ttl"]
    issue_max_block: int = DEFAULT_COORDINATION["issue_max_block"]
    grant_ttl: int = DEFAULT_COORDINATION["grant_ttl"]
    grant_max_files: int = DEFAULT_COORDINATION["grant_max_files"]
    stack: bool = False

    @classmethod
    def from_config(cls, config, mode: str | None = None) -> "Policy":
        coordination = {**DEFAULT_COORDINATION, **(config.get("coordination", {}) or {})}
        domains = {}
        for name, spec in (config.domains() or {}).items():
            if isinstance(spec, dict):
                domains[name] = {
                    "paths": normalize_many(spec.get("paths", [])),
                    "owners": [str(o) for o in spec.get("owners", [])],
                }
        interfaces = tuple(str(p) for p in (config.get("interfaces.paths", []) or []))
        chosen = mode or str(coordination["cross_domain"])
        if chosen not in MODES:
            raise BoardRefused(f"[coordination] cross_domain must be one of {MODES}, not {chosen!r}")
        return cls(
            domains=domains, interfaces=interfaces, mode=chosen,
            task_ttl=int(coordination["task_ttl"]), issue_ttl=int(coordination["issue_ttl"]),
            issue_max_block=int(coordination["issue_max_block"]), grant_ttl=int(coordination["grant_ttl"]),
            grant_max_files=int(coordination["grant_max_files"]),
            stack=bool(coordination.get("stack", False)),
        )

    def domain_of(self, path: str) -> str:
        """Longest matching domain prefix; paths outside every domain are ``_unowned``."""

        best, best_len = UNOWNED, -1
        for name, spec in self.domains.items():
            for scope in spec["paths"]:
                if (is_within(path, scope) or is_within(scope, path)) and len(scope) > best_len:
                    best, best_len = name, len(scope)
        return best

    def domains_for(self, paths: Iterable[str]) -> list[str]:
        found = set()
        for path in paths:
            norm = normalize(path)
            hits = [name for name, spec in self.domains.items()
                    if any(overlaps(norm, scope) for scope in spec["paths"])]
            found.update(hits or [UNOWNED])
        return sorted(found)

    def owners(self, domain: str) -> list[str]:
        return list(self.domains.get(domain, {}).get("owners", []))

    def is_interface(self, path: str) -> bool:
        norm = normalize(path)
        return any(is_within(norm, normalize(p)) for p in self.interfaces) or matches_any(norm, self.interfaces)


# --------------------------------------------------------------------------
# the table
# --------------------------------------------------------------------------
def new_board() -> dict:
    return {"version": 1, "next_id": 1, "tasks": {}, "reservations": {}, "grants": {}, "approvals": {}}


def _paths_overlap(a: Iterable[str], b: Iterable[str]) -> list[tuple[str, str]]:
    return [(x, y) for x in a for y in b if overlaps(x, y)]


def live_reservations(data: dict, now: float) -> dict:
    """Reservations whose TTL (and, for issues, maximum block time) has not passed."""

    out = {}
    for task_id, res in data["reservations"].items():
        if float(res.get("expires_at", 0)) <= now:
            continue
        if res.get("kind") == "issue" and float(res.get("max_until", float("inf"))) <= now:
            continue
        out[task_id] = res
    return out


def issue_state(data: dict, task_id: str, now: float) -> str:
    """``active`` once no earlier, overlapping non-issue reservation is still live."""

    live = live_reservations(data, now)
    res = live.get(task_id)
    if res is None:
        return "none"
    for other_id, other in live.items():
        if other_id == task_id or other.get("kind") == "issue":
            continue
        if float(other.get("since", 0)) <= float(res.get("since", 0)) and _paths_overlap(res["paths"], other["paths"]):
            return "pending"
    return "active"


def create_task(data: dict, policy: Policy, *, title: str, paths: list[str], author: str, now: float,
                kind: str = "task", deps: list[str] | None = None, parent: str | None = None,
                reason: str = "") -> dict:
    """Allocate a board-wide id (G2: ids can no longer collide across clones)."""

    norm = normalize_many(paths)
    if not norm:
        raise BoardRefused("a task needs at least one path")
    if kind == "issue" and policy.mode != "issue":
        raise BoardRefused("issues are only used when [coordination] cross_domain = 'issue'", "mode")
    domains = policy.domains_for(norm)
    task_id = f"T-{int(data['next_id']):04d}"
    data["next_id"] = int(data["next_id"]) + 1
    task = {
        "id": task_id, "title": title, "paths": norm, "domains": domains, "kind": kind,
        "state": "open", "author": author, "created_at": now, "deps": list(deps or []),
        "parent": parent, "children": [], "reason": reason,
    }
    data["tasks"][task_id] = task
    return task


def _task(data: dict, task_id: str) -> dict:
    task = data["tasks"].get(task_id)
    if task is None:
        raise BoardRefused(f"no task {task_id} on the board", "unknown_task")
    return task


def _check_overlaps(data: dict, task: dict, now: float, *, as_issue: bool,
                    stacked: list | None = None) -> str:
    """Return the initial state for a new reservation, or raise on conflict.

    With ``stacked`` (a list, policy.stack), an overlapping issue whose change is gated - finished,
    frozen by its patch-id and waiting for approval - does not block: the task builds on top of
    it and is appended to ``stacked``; it may not merge before that issue has.
    """

    state = "active"
    for other_id, other in live_reservations(data, now).items():
        if other_id == task["id"]:
            continue
        hits = _paths_overlap(task["paths"], other["paths"])
        if not hits:
            continue
        if other.get("kind") == "issue" and stacked is not None and other.get("gated"):
            if other_id not in stacked:
                stacked.append(other_id)
            continue
        if other.get("kind") == "issue":
            raise BoardConflict(
                f"{task['id']}: {hits[0][0]} is blocked by issue {other_id} (held by {other.get('holder')})",
                f"blocked_by:{other_id}", {"blocker": other_id, "paths": hits},
            )
        if as_issue:
            state = "pending"        # drain: the issue waits for in-flight work, it does not interrupt it
            continue
        holder = other.get("holder") or f"reserved for split of {other.get('parent')}"
        raise BoardConflict(
            f"{task['id']}: {hits[0][0]} overlaps {other_id} ({holder})",
            f"held_by:{other_id}", {"holder": other.get("holder"), "task": other_id, "paths": hits},
        )
    return state


def _valid_grants(data: dict, task: dict, holder: str, domain: str, now: float) -> list[dict]:
    out = []
    for grant in data["grants"].values():
        if (grant["task"] == task["id"] and grant["grantee"] == holder and grant["domain"] == domain
                and not grant.get("used") and float(grant["expires_at"]) > now):
            out.append(grant)
    return out


def claim(data: dict, policy: Policy, task_id: str, holder: str, now: float) -> dict:
    """Reserve a task's paths for ``holder``. Raises BoardConflict / BoardRefused."""

    task = _task(data, task_id)
    if task["state"] not in ("open",):
        raise BoardRefused(f"{task_id} is {task['state']}", "state")
    for dep in task.get("deps", []):
        if _task(data, dep)["state"] != "done":
            raise BoardConflict(f"{task_id} waits for {dep}", f"waits_for:{dep}", {"dep": dep})
    live = live_reservations(data, now)
    existing = live.get(task_id)
    if existing and existing.get("holder") not in (None, holder):
        raise BoardConflict(f"{task_id} is held by {existing['holder']}", f"held_by:{task_id}")

    cross = [d for d in task["domains"] if d != UNOWNED]
    used_grants: list[str] = []
    stacked: list | None = [] if policy.mode == "issue" and policy.stack else None
    if task["kind"] == "issue":
        for other_id, other in live.items():
            if other_id != task_id and other.get("kind") == "issue" and set(other.get("domains", [])) & set(task["domains"]):
                if stacked is not None and other.get("gated"):
                    stacked.append(other_id)
                    continue
                raise BoardConflict(
                    f"{task_id}: domain {sorted(set(other['domains']) & set(task['domains']))[0]} already has "
                    f"blocking issue {other_id}", f"domain_has_issue:{other_id}", {"issue": other_id},
                )
    elif len(cross) > 1 and task["kind"] == "task":
        if policy.mode == "issue":
            raise BoardRefused(
                f"{task_id} spans domains {cross}: publish it as an issue (kind=issue) instead",
                "cross_domain", {"domains": cross},
            )
        # split mode: every domain the holder does not own needs an unused grant covering its paths
        for domain in cross:
            if holder in policy.owners(domain):
                continue
            mine = [p for p in task["paths"] if policy.domain_of(p) == domain]
            grants = [g for g in _valid_grants(data, task, holder, domain, now)
                      if all(any(is_within(p, gp) for gp in g["paths"]) for p in mine)]
            if not grants:
                raise BoardRefused(
                    f"{task_id} spans domains {cross}: split it, or get a grant from an owner of {domain} "
                    f"({', '.join(policy.owners(domain)) or 'no owner'})", f"needs_grant:{domain}",
                    {"domain": domain, "owners": policy.owners(domain)},
                )
            used_grants.append(grants[0]["id"])

    as_issue = task["kind"] == "issue"
    if existing and existing.get("holder") is None:
        state = "active"            # pre-reserved by a split: the paths are already ours
    else:
        state = _check_overlaps(data, task, now, as_issue=as_issue, stacked=stacked)
    ttl = policy.issue_ttl if as_issue else policy.task_ttl
    res = {
        "task": task_id, "holder": holder, "paths": task["paths"], "domains": task["domains"],
        "kind": "issue" if as_issue else "task", "since": now, "expires_at": now + ttl, "ttl": ttl,
        "grants": used_grants,
    }
    if stacked:
        res["stacked_on"] = sorted(stacked)
    if as_issue:
        res["max_until"] = now + policy.issue_max_block
    data["reservations"][task_id] = res
    for gid in used_grants:
        data["grants"][gid]["used"] = True
    task["state"] = "claimed"
    task["holder"] = holder
    return {**res, "state": state if as_issue else "active"}


def mark_gated(data: dict, task_id: str, holder: str, subject: str | None, now: float) -> dict:
    """An issue's change passed its gate (``subject`` = its patch-id), or was reopened (None).

    Only a gated issue can be stacked on. Reopening it does not move work already stacked on it:
    that work's base changed, so it must rebase (and ``check_merge`` keeps refusing it until the
    issue merges).
    """

    res = live_reservations(data, now).get(task_id)
    if res is None or res.get("holder") != holder:
        raise BoardConflict(f"{task_id} is not held by {holder}", "not_holder")
    if res.get("kind") != "issue":
        raise BoardRefused(f"{task_id} is not an issue", "not_issue")
    if subject:
        res["gated"] = subject
    else:
        res.pop("gated", None)
    return res


def beat(data: dict, task_id: str, holder: str, now: float) -> dict:
    res = live_reservations(data, now).get(task_id)
    if res is None or res.get("holder") != holder:
        raise BoardConflict(f"{task_id} is not held by {holder} (expired or reassigned)", "not_holder")
    res["expires_at"] = now + int(res.get("ttl", DEFAULT_COORDINATION["task_ttl"]))
    if "max_until" in res:
        res["expires_at"] = min(res["expires_at"], res["max_until"])
    return res


def release(data: dict, task_id: str, holder: str, now: float, *, done: bool) -> dict:
    task = _task(data, task_id)
    res = data["reservations"].get(task_id)
    if res is not None and res.get("holder") not in (holder, None):
        raise BoardConflict(f"{task_id} is held by {res.get('holder')}, not {holder}", "not_holder")
    data["reservations"].pop(task_id, None)
    task["state"] = "done" if done else "open"
    task.pop("holder", None)
    if done and task.get("parent"):
        parent = data["tasks"].get(task["parent"])
        if parent and all(data["tasks"][c]["state"] == "done" for c in parent.get("children", [])):
            parent["state"] = "done"
    return task


def widen(data: dict, policy: Policy, task_id: str, holder: str, paths: list[str], now: float) -> dict:
    """Add paths to a held task (the work turned out to need them).

    The new paths must be free. An issue may widen into any domain; any other task may only
    widen inside the domains it already has (otherwise it is cross-domain work: an issue,
    a split or a grant).
    """

    task = _task(data, task_id)
    res = live_reservations(data, now).get(task_id)
    if res is None or res.get("holder") != holder:
        raise BoardConflict(f"{task_id} is not held by {holder}", "not_holder")
    added = [p for p in normalize_many(paths) if not any(is_within(p, q) for q in task["paths"])]
    if not added:
        return res
    new_domains = sorted(set(task["domains"]) | set(policy.domains_for(added)))
    if task["kind"] != "issue" and [d for d in new_domains if d != UNOWNED] != [d for d in task["domains"] if d != UNOWNED]:
        raise BoardRefused(f"{task_id}: widening into {new_domains} makes it cross-domain", "cross_domain")
    _check_overlaps(data, {"id": task_id, "paths": added}, now, as_issue=False)
    task["paths"] = normalize_many(task["paths"] + added)
    task["domains"] = new_domains
    res["paths"] = task["paths"]
    res["domains"] = new_domains
    return res


def drop(data: dict, task_id: str, holder: str, now: float, *, reason: str) -> dict:
    """Withdraw a task (e.g. replaced by an issue or a wider, granted task)."""

    task = _task(data, task_id)
    res = data["reservations"].get(task_id)
    if res is not None and res.get("holder") not in (holder, None):
        raise BoardConflict(f"{task_id} is held by {res.get('holder')}, not {holder}", "not_holder")
    data["reservations"].pop(task_id, None)
    task["state"] = "dropped"
    task["reason"] = reason
    task.pop("holder", None)
    return task


def reap(data: dict, now: float) -> list[dict]:
    """Drop expired reservations; their tasks return to ``open`` (split pre-reservations stay)."""

    reaped = []
    live = live_reservations(data, now)
    for task_id, res in list(data["reservations"].items()):
        if task_id in live:
            continue
        reason = "max_block" if res.get("kind") == "issue" and float(res.get("max_until", 1e30)) <= now else "expired"
        del data["reservations"][task_id]
        task = data["tasks"].get(task_id)
        if task and task["state"] == "claimed":
            task["state"] = "open"
            task.pop("holder", None)
        reaped.append({"task": task_id, "holder": res.get("holder"), "reason": reason})
    return reaped


def split(data: dict, policy: Policy, parent_id: str, children: list[dict], author: str, now: float) -> list[dict]:
    """Split a cross-domain task into contract + per-domain children, reserved all at once.

    ``children``: ``[{"title", "paths", "contract": bool}]``. Rules: each child lies in one
    domain; children are disjoint; every parent path is covered; interface files appear
    only in contract children; non-contract children depend on all contract children.
    """

    if policy.mode != "split":
        raise BoardRefused("split is only used when [coordination] cross_domain = 'split'", "mode")
    parent = _task(data, parent_id)
    if parent["state"] != "open":
        raise BoardRefused(f"{parent_id} is {parent['state']}", "state")
    specs = []
    for child in children:
        paths = normalize_many(child["paths"])
        # files outside every domain (shared tests, docs) do not count as a second domain
        domains = [d for d in policy.domains_for(paths) if d != UNOWNED] or [UNOWNED]
        if len(domains) != 1:
            raise BoardRefused(f"child {child.get('title')!r} spans {domains}: each child stays in one domain", "child_domains")
        contract = bool(child.get("contract"))
        for path in paths:
            if policy.is_interface(path) and not contract:
                raise BoardRefused(f"{path} is an interface file: only a contract child may change it", "interface_in_child")
        specs.append({"title": child["title"], "paths": paths, "contract": contract, "domain": domains[0]})
    for i, a in enumerate(specs):
        for b in specs[i + 1:]:
            if _paths_overlap(a["paths"], b["paths"]):
                raise BoardRefused(f"children {a['title']!r} and {b['title']!r} overlap", "children_overlap")
    for path in parent["paths"]:
        if not any(overlaps(path, p) for spec in specs for p in spec["paths"]):
            raise BoardRefused(f"{path} of {parent_id} is not covered by any child", "uncovered")

    # check every child's paths against live reservations before writing anything
    probe = {"id": "(split)", "paths": [p for spec in specs for p in spec["paths"]]}
    _check_overlaps(data, probe, now, as_issue=False)

    created = []
    contract_ids: list[str] = []
    for spec in sorted(specs, key=lambda s: not s["contract"]):
        deps = [] if spec["contract"] else list(contract_ids)
        child = create_task(data, policy, title=spec["title"], paths=spec["paths"], author=author, now=now,
                            kind="contract" if spec["contract"] else "child", deps=deps, parent=parent_id)
        if spec["contract"]:
            contract_ids.append(child["id"])
        data["reservations"][child["id"]] = {
            "task": child["id"], "holder": None, "paths": child["paths"], "domains": child["domains"],
            "kind": "split", "parent": parent_id, "since": now,
            "expires_at": now + policy.issue_max_block, "ttl": policy.issue_max_block,
        }
        created.append(child)
    parent["state"] = "split"
    parent["children"] = [c["id"] for c in created]
    return created


# --------------------------------------------------------------------------
# signatures: grants and approvals
# --------------------------------------------------------------------------
GRANT_NS = "orchestra-grant"
APPROVAL_NS = "orchestra-approval"


def canonical(payload: dict) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def ssh_sign(key_path: str | Path, namespace: str, data: bytes) -> str:
    proc = subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", str(key_path), "-n", namespace],
                          input=data, capture_output=True)
    if proc.returncode != 0:
        raise BoardError(f"ssh-keygen sign failed: {proc.stderr.decode(errors='replace')[:200]}")
    return proc.stdout.decode()


def ssh_verify(repo: Path, signer: str, namespace: str, data: bytes, signature: str) -> bool:
    key = Path(repo) / "handles" / f"{signer}.pub"
    if not key.exists() or not signature:
        return False
    with tempfile.TemporaryDirectory() as tmp:
        allowed = Path(tmp) / "allowed"
        allowed.write_text(f"{signer} {key.read_text(encoding='utf-8').strip()}\n", encoding="utf-8")
        sig = Path(tmp) / "sig"
        sig.write_text(signature, encoding="utf-8")
        proc = subprocess.run(
            ["ssh-keygen", "-Y", "verify", "-f", str(allowed), "-I", signer, "-n", namespace, "-s", str(sig)],
            input=data, capture_output=True,
        )
    return proc.returncode == 0


def grant_payload(task: str, grantee: str, domain: str, paths: list[str], max_files: int, expires_at: float) -> dict:
    return {"task": task, "grantee": grantee, "domain": domain, "paths": normalize_many(paths),
            "max_files": int(max_files), "expires_at": float(expires_at)}


def add_grant(data: dict, policy: Policy, repo: Path, *, payload: dict, signer: str, signature: str) -> dict:
    if policy.mode != "split":
        raise BoardRefused("grants are only used when [coordination] cross_domain = 'split'", "mode")
    if signer not in policy.owners(payload["domain"]):
        raise BoardRefused(f"{signer} does not own {payload['domain']}", "not_owner")
    if not ssh_verify(repo, signer, GRANT_NS, canonical(payload), signature):
        raise BoardRefused(f"grant signature does not verify for {signer}", "bad_signature")
    if any(policy.is_interface(p) for p in payload["paths"]):
        raise BoardRefused("a grant cannot cover interface files: split the task instead", "interface_in_grant")
    gid = f"G-{len(data['grants']) + 1:04d}"
    grant = {**payload, "id": gid, "signer": signer, "signature": signature, "used": False}
    data["grants"][gid] = grant
    return grant


def approval_payload(task: str, subject: str, signer: str) -> dict:
    return {"task": task, "subject": subject, "signer": signer}


def add_approval(data: dict, repo: Path, *, task: str, subject: str, signer: str, signature: str, now: float) -> dict:
    if not ssh_verify(repo, signer, APPROVAL_NS, canonical(approval_payload(task, subject, signer)), signature):
        raise BoardRefused(f"approval signature does not verify for {signer}", "bad_signature")
    entry = {"signer": signer, "subject": subject, "signature": signature, "at": now}
    data["approvals"].setdefault(task, []).append(entry)
    return entry


def required_approvals(data: dict, policy: Policy, task_id: str, diff_files: list[str], author: str) -> list[dict]:
    """Who must sign before ``task_id`` merges: one entry per requirement.

    The author always signs their own result. Each touched domain the author does not own
    needs one of its owners - unless (split mode) a grant the author used covers those
    files, stays within ``max_files`` and touches no interface file.
    """

    task = _task(data, task_id)
    res = data["reservations"].get(task_id, {})
    used = [data["grants"][g] for g in res.get("grants", []) if g in data["grants"]]
    needs = [{"domain": None, "any_of": [author], "why": "author"}]
    by_domain: dict[str, list[str]] = {}
    for path in normalize_many(diff_files):
        by_domain.setdefault(policy.domain_of(path), []).append(path)
    for domain, files in sorted(by_domain.items()):
        owners = policy.owners(domain)
        if not owners or author in owners:
            continue
        if policy.mode == "split":
            covering = [g for g in used if g["domain"] == domain
                        and all(any(is_within(f, gp) for gp in g["paths"]) for f in files)
                        and len(files) <= int(g["max_files"])
                        and not any(policy.is_interface(f) for f in files)]
            if covering:
                continue
        needs.append({"domain": domain, "any_of": owners, "why": "owner", "files": files})
    del task
    return needs


def check_merge(data: dict, policy: Policy, task_id: str, diff_files: list[str], author: str, subject: str) -> dict:
    needs = required_approvals(data, policy, task_id, diff_files, author)
    signed = {a["signer"] for a in data["approvals"].get(task_id, []) if a["subject"] == subject}
    missing = [n for n in needs if not set(n["any_of"]) & signed]
    res = data["reservations"].get(task_id, {})
    under = [i for i in res.get("stacked_on", []) if data["tasks"].get(i, {}).get("state") != "done"]
    for issue in under:
        missing.append({"domain": None, "any_of": [], "why": f"stacked_on:{issue}"})
    return {"ok": not missing, "needs": needs, "missing": missing, "signed": sorted(signed)}


# --------------------------------------------------------------------------
# git transport
# --------------------------------------------------------------------------
def _git(repo: Path, *args: str, data: bytes | None = None, check: bool = True) -> subprocess.CompletedProcess:
    proc = subprocess.run(["git", *args], cwd=str(repo), input=data, capture_output=True)
    if check and proc.returncode != 0:
        raise BoardError(f"git {' '.join(args)}: {proc.stderr.decode(errors='replace').strip()[:300]}")
    return proc


class Board:
    """The board as seen from one clone. ``transact`` is optimistic: retry on a moved ref."""

    def __init__(self, repo: Path, remote: str = "origin", retries: int = 20) -> None:
        self.repo = Path(repo)
        self.remote = remote
        self.retries = retries
        self.last_attempts = 0
        self.total_retries = 0

    def fetch(self) -> tuple[str | None, dict]:
        proc = _git(self.repo, "fetch", "--quiet", self.remote, f"+{BOARD_REF}:{BOARD_REF}", check=False)
        if proc.returncode != 0:
            err = proc.stderr.decode(errors="replace")
            if "couldn't find remote ref" in err or "could not find remote ref" in err.lower():
                _git(self.repo, "update-ref", "-d", BOARD_REF, check=False)
                return None, new_board()
            raise BoardError(f"cannot fetch {BOARD_REF}: {err.strip()[:300]}")
        sha = _git(self.repo, "rev-parse", BOARD_REF).stdout.decode().strip()
        body = _git(self.repo, "show", f"{sha}:{BOARD_FILE}").stdout.decode("utf-8")
        return sha, json.loads(body)

    def read(self) -> dict:
        return self.fetch()[1]

    def _commit(self, data: dict, parent: str | None, message: str) -> str:
        body = (json.dumps(data, sort_keys=True, indent=1) + "\n").encode("utf-8")
        blob = _git(self.repo, "hash-object", "-w", "--stdin", data=body).stdout.decode().strip()
        tree = _git(self.repo, "mktree", "-z", data=f"100644 blob {blob}\t{BOARD_FILE}".encode() + b"\0").stdout.decode().strip()
        # A nonce keeps two writers' commits distinct even when they compute the same table in the
        # same second: identical commits would hash to the same sha, and pushing a sha the remote
        # already has "succeeds" - both writers would believe they won.
        nonce = os.urandom(8).hex()
        args = ["-c", "commit.gpgsign=false", "-c", "user.name=orchestra", "-c", "user.email=orchestra@localhost",
                "commit-tree", tree, "-m", f"{message}\n\nwriter-nonce: {nonce}"]
        if parent:
            args += ["-p", parent]
        return _git(self.repo, *args).stdout.decode().strip()

    def transact(self, mutator: Callable[[dict], object], message: str = "board update"):
        """Apply ``mutator`` to the latest board and publish it atomically."""

        for attempt in range(1, self.retries + 1):
            old, data = self.fetch()
            work = copy.deepcopy(data)
            result = mutator(work)          # BoardConflict / BoardRefused propagate: no retry
            new = self._commit(work, old, message)
            lease = f"--force-with-lease={BOARD_REF}:{old or ''}"
            proc = _git(self.repo, "push", "--quiet", "--porcelain", lease, self.remote, f"{new}:{BOARD_REF}", check=False)
            if proc.returncode == 0:
                self.last_attempts = attempt
                self.total_retries += attempt - 1
                _git(self.repo, "update-ref", BOARD_REF, new, check=False)
                return result
            time.sleep(random.uniform(0.005, 0.03) * attempt)
        raise BoardError(f"{BOARD_REF} kept moving: gave up after {self.retries} attempts")


def patch_subject(repo: Path, base: str, head: str) -> str:
    """Stable id of a change: survives a rebase that does not alter the patch (docs/17 R4)."""

    diff = _git(Path(repo), "diff", f"{base}..{head}").stdout
    proc = subprocess.run(["git", "patch-id", "--stable"], cwd=str(repo), input=diff, capture_output=True)
    out = proc.stdout.decode().split()
    return out[0] if out else "empty"


def env_flag(name: str) -> bool:
    return os.environ.get(name, "").lower() in ("1", "true", "yes")
