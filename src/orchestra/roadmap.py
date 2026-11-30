"""Machine-readable roadmap queue: items, feasibility triage, acceptance, promotion.

ROADMAP.md stays the human narrative; ``roadmap/items.jsonl`` is the queue the round
driver works on. One invariant keeps them honest: an item reaches ``done`` only through
``accept_item``, which requires a merged task that names the item *and* the item's own
acceptance command to exit 0. Humans set the envelope; they do not hand-flip checkboxes.

See docs/11-rounds.md and ADR 0008.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

from .critic import record as critic_record
from .envscrub import scrub_env
from .ledger import LedgerError

STATUSES = ("later", "next", "done", "dropped")
SIZES = ("S", "M", "L")
ID_PATTERN = re.compile(r"^R-\d{4}$")
QUEUE_RELATIVE = Path("roadmap") / "items.jsonl"
ACCEPT_TIMEOUT = 300


class RoadmapError(RuntimeError):
    """Invalid queue content, or an item that cannot legally move."""


def queue_path(repo: Path) -> Path:
    return Path(repo) / QUEUE_RELATIVE


def load(repo: Path) -> list[dict]:
    path = queue_path(repo)
    if not path.exists():
        return []
    items: list[dict] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        try:
            items.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise RoadmapError(f"{path}:{number} is not valid JSON: {exc}") from exc
    return items


def save(repo: Path, items: list[dict]) -> None:
    path = queue_path(repo)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(item, sort_keys=True, ensure_ascii=False) for item in sorted(items, key=lambda i: i["id"])]
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


def next_id(items: list[dict]) -> str:
    highest = 0
    for item in items:
        match = re.match(r"^R-(\d+)$", item.get("id", ""))
        if match:
            highest = max(highest, int(match.group(1)))
    return f"R-{highest + 1:04d}"


def validate(item: dict) -> list[str]:
    problems: list[str] = []
    if not ID_PATTERN.match(str(item.get("id", ""))):
        problems.append(f"invalid id: {item.get('id')!r} (expected R-0000)")
    if item.get("status") not in STATUSES:
        problems.append(f"invalid status: {item.get('status')!r}")
    if not str(item.get("title", "")).strip():
        problems.append("title is required")
    if not str(item.get("accept", "")).strip():
        problems.append("accept command is required: an item without a verdict is a wish")
    scope = item.get("scope")
    if not isinstance(scope, list) or not scope:
        problems.append("scope must be a non-empty list of paths")
    if item.get("size") not in SIZES:
        problems.append(f"invalid size: {item.get('size')!r} (expected S, M or L)")
    return problems


def create(repo: Path, *, title: str, accept: str, scope: list[str], size: str = "S",
           status: str = "later", origin: str = "human") -> dict:
    items = load(repo)
    item = {
        "id": next_id(items),
        "status": status,
        "title": title.strip(),
        "accept": accept.strip(),
        "scope": [str(path).replace("\\", "/").strip("/") for path in scope],
        "size": size,
        "origin": origin,
    }
    problems = validate(item)
    if problems:
        raise RoadmapError("invalid item: " + "; ".join(problems))
    items.append(item)
    save(repo, items)
    return item


def get(items: list[dict], item_id: str) -> dict:
    for item in items:
        if item["id"] == item_id:
            return item
    raise RoadmapError(f"unknown roadmap item: {item_id}")


# Machine-written accept commands are executed by the gate on the maintainer's machine, so
# a research agent may only propose "run this test module", never an arbitrary shell line.
MACHINE_ACCEPT_RUNNERS = (
    "python -m unittest ",
    "python3 -m unittest ",
    "py -m unittest ",
    "python -m pytest ",
    "python3 -m pytest ",
    "py -m pytest ",
)
SHELL_METACHARS = re.compile(r"[;&|`$<>(){}\n\r]")


def is_machine_origin(item: dict) -> bool:
    return str(item.get("origin", "human")).startswith("research:")


def accept_is_safe(command: str) -> bool:
    """True when a machine-proposed accept command is a plain test-runner invocation."""

    text = command.strip()
    if not text or SHELL_METACHARS.search(text):
        return False
    return any(text.startswith(prefix) and len(text) > len(prefix) for prefix in MACHINE_ACCEPT_RUNNERS)


def triage(repo: Path, item: dict, items: list[dict] | None = None) -> dict:
    """Cheap feasibility: can this item be run at all, without running it yet?"""

    repo = Path(repo)
    checks: dict[str, bool] = {}
    notes: list[str] = []

    command = str(item.get("accept", "")).split()
    executable = command[0] if command else ""
    if executable in ("python", "python3", "py", "pwsh", "powershell", "git"):
        checks["accept-runnable"] = True
    else:
        checks["accept-runnable"] = bool(shutil.which(executable))
    if not checks["accept-runnable"]:
        notes.append(f"accept command not found: {executable!r}")
    if is_machine_origin(item):
        checks["accept-safe"] = accept_is_safe(str(item.get("accept", "")))
        if not checks["accept-safe"]:
            notes.append("machine-proposed accept must be `python -m unittest|pytest <target>` without shell syntax")
    if item.get("accept_green"):
        # promote_item ran it on the base and it already passed: it cannot tell done from not-done
        checks["accept-red"] = False
        notes.append(f"accept already passes before any work ({item['accept_green'].get('at')}): vacuous")

    missing = [path for path in item.get("scope", []) if not (repo / path).exists() and not (repo / path).parent.exists()]
    checks["scope-exists"] = not missing
    if missing:
        notes.append(f"scope missing: {', '.join(missing[:4])}")

    others = [other for other in (items or load(repo)) if other["id"] != item["id"] and other.get("status") == "next"]
    clash = []
    for other in others:
        for left in item.get("scope", []):
            for right in other.get("scope", []):
                left, right = left.rstrip("/"), right.rstrip("/")
                if left == right or left.startswith(right + "/") or right.startswith(left + "/"):
                    clash.append(other["id"])
    checks["scope-free"] = not clash
    if clash:
        notes.append(f"scope overlaps with next item(s): {', '.join(sorted(set(clash)))}")

    score = 0.4 * checks["accept-runnable"] + 0.4 * checks["scope-exists"] + 0.2 * checks["scope-free"]
    if item.get("size") == "L":
        score -= 0.1
    feasible = (
        checks["accept-runnable"]
        and checks["scope-exists"]
        and checks.get("accept-safe", True)
        and checks.get("accept-red", True)
        and score >= 0.6
    )
    return {
        "score": round(score, 2),
        "checks": checks,
        "feasible": feasible,
        "notes": notes,
    }


def set_status(repo: Path, item_id: str, status: str, **fields) -> dict:
    if status not in STATUSES:
        raise RoadmapError(f"invalid status: {status}")
    items = load(repo)
    item = get(items, item_id)
    item["status"] = status
    item.update(fields)
    save(repo, items)
    return item


def run_accept(ctx, item: dict, cwd: Path | None = None) -> dict:
    """Run the item's own verdict. This is the only way an item becomes done."""

    command = str(item.get("accept", "")).strip()
    if not command:
        raise RoadmapError(f"{item['id']} has no acceptance command")
    proc = subprocess.run(
        command,
        cwd=str(cwd or ctx.repo),
        env=scrub_env()[0],
        shell=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=ACCEPT_TIMEOUT,
    )
    tail = (proc.stdout or proc.stderr or "").strip().splitlines()[-3:]
    return {"ok": proc.returncode == 0, "exit": proc.returncode, "detail": " | ".join(tail), "command": command}


def accept_item(ctx, item_id: str) -> dict:
    items = load(ctx.repo)
    item = get(items, item_id)
    if item.get("status") != "next":
        raise RoadmapError(f"{item_id} is {item.get('status')}, only a next item can be accepted as done")
    merged = [task for task in ctx.ledger.list("merged") if task.get("roadmap") == item_id]
    if not merged:
        raise RoadmapError(f"{item_id} has no merged task: nothing to accept (no self-graded Done)")
    verdict = run_accept(ctx, item)
    if not verdict["ok"]:
        raise RoadmapError(
            f"{item_id} acceptance failed (exit {verdict['exit']}): {verdict['detail']} -> needs a human"
        )
    updated = set_status(
        ctx.repo,
        item_id,
        "done",
        done_at=ctx.clock.iso(),
        evidence={"tasks": [task["id"] for task in merged], "accept": verdict["detail"]},
    )
    ctx.store.event("roadmap.accepted", task_id=merged[-1]["id"], actor="research", item=item_id)
    return {"item": updated, "verdict": verdict, "tasks": [task["id"] for task in merged]}


def promote_item(ctx, item_id: str, *, intent: str | None = None, role: str = "patch",
                 allow_green: bool = False, require_red: bool | None = None) -> dict:
    """Move one feasible Later item to Next and create the task that will do it."""

    items = load(ctx.repo)
    item = get(items, item_id)
    if item.get("status") != "later":
        raise RoadmapError(f"{item_id} is {item.get('status')}, only a later item can be promoted")
    pending = [other["id"] for other in items if other.get("status") == "next"]
    if pending:
        raise RoadmapError(f"{item_id} cannot start while {', '.join(pending)} is still next (one at a time)")
    feasibility = triage(ctx.repo, item, items)
    if not feasibility["feasible"]:
        raise RoadmapError(
            f"{item_id} is not feasible yet ({feasibility['score']}): " + "; ".join(feasibility["notes"])
        )
    if item.get("accept"):
        criteria = [f"A1|check|{item['accept']}|{item['title']}"]
    else:
        raise RoadmapError(
            f"{item_id} has no accept criterion; promoting it would create a task nobody can review"
        )
    # Red before green: an accept command that already passes on the base cannot tell
    # "done" from "not done" (R-0001..R-0003 reused an unrelated, already-green suite).
    before = run_accept(ctx, item)
    if before["ok"]:
        green = {"at": ctx.clock.iso(), "detail": before["detail"]}
        if require_red is None:
            require_red = bool(ctx.config.get("roadmap.require_red", False)) if ctx.config else False
        if require_red and not allow_green:
            set_status(ctx.repo, item_id, "later", accept_green=green)
            raise RoadmapError(
                f"{item_id}: accept already passes before any work, so it cannot verify the item. "
                "Give it a criterion that fails today (or pass --allow-green if this is a regression guard)"
            )
        feasibility = {**feasibility, "warnings": feasibility.get("warnings", []) + [
            "accept passes before any work: probably vacuous"]}
    task = ctx.ledger.create(
        title=f"{item_id}: {item['title']}",
        role=role,
        domain="core",
        lineage="roadmap",
        paths=item["scope"],
        intent=intent,
        max_attempts=3,
        roadmap=item_id,
        acceptance=criteria,
    )
    updated = set_status(ctx.repo, item_id, "next", promoted_at=ctx.clock.iso(), task=task["id"],
                         feasibility=feasibility)
    ctx.store.event("roadmap.promoted", task_id=task["id"], actor="research", item=item_id)
    return {"item": updated, "task": task, "feasibility": feasibility}


def triage_all(repo: Path) -> list[dict]:
    items = load(repo)
    results = []
    for item in items:
        if item.get("status") != "later":
            continue
        verdict = triage(repo, item, items)
        results.append({"id": item["id"], "title": item["title"], "size": item.get("size"), **verdict})
    return results


def best_candidate(repo: Path) -> dict | None:
    candidates = [entry for entry in triage_all(repo) if entry["feasible"]]
    if not candidates:
        return None
    candidates.sort(key=lambda entry: (-entry["score"], entry["id"]))
    return candidates[0]
# --------------------------------------------------------------------------
# research deliverables: proposals and adversarial verdicts
# --------------------------------------------------------------------------
PROPOSAL_DIR = Path("roadmap") / "proposals"
REVIEW_DIR = Path("reviews")
VERDICTS = ("refuted", "confirmed")


def proposal_path(repo: Path, task_id: str) -> Path:
    return Path(repo) / PROPOSAL_DIR / f"{task_id}.md"


def verdict_path(repo: Path, task_id: str) -> Path:
    return Path(repo) / REVIEW_DIR / f"{task_id}.md"


def parse_blocks(text: str) -> list[dict]:
    """Parse `key: value` blocks separated by `---`; returns one dict per block."""

    blocks: list[dict] = []
    current: dict[str, str] = {}
    for line in text.splitlines():
        if line.strip() == "---":
            if current:
                blocks.append(current)
            current = {}
            continue
        if ":" in line and not line.lstrip().startswith("#"):
            key, value = line.split(":", 1)
            current[key.strip().lower()] = value.strip()
    if current:
        blocks.append(current)
    return blocks


def parse_proposals(repo: Path, task_id: str) -> list[dict]:
    """Read a research task's proposals; every proposal must carry a runnable verdict."""

    path = proposal_path(repo, task_id)
    if not path.exists():
        raise RoadmapError(f"research task {task_id} must write {PROPOSAL_DIR / (task_id + '.md')}")
    proposals = []
    for block in parse_blocks(path.read_text(encoding="utf-8")):
        if "title" not in block:
            continue
        problems = []
        if not block.get("accept"):
            problems.append("accept missing")
        if not block.get("scope"):
            problems.append("scope missing")
        proposals.append({**block, "problems": problems})
    if not proposals:
        raise RoadmapError(f"{path} has no proposal block (expected 'title:' + 'accept:' + 'scope:')")
    return proposals


def import_proposals(ctx, task_id: str, root: Path | None = None) -> list[dict]:
    """Turn a research task's proposals into later items (rejecting malformed ones).

    ``root`` lets the round driver read the proposal file out of the task's worktree,
    before the change itself is merged.
    """

    created, rejected = [], []
    for block in parse_proposals(Path(root) if root else ctx.repo, task_id):
        if block["problems"]:
            rejected.append({"title": block.get("title"), "problems": block["problems"]})
            continue
        item = create(
            ctx.repo,
            title=block["title"],
            accept=block["accept"],
            scope=[part.strip() for part in block["scope"].replace(",", " ").split() if part.strip()],
            size=(block.get("size") or "S").upper()[:1],
            origin=f"research:{task_id}",
        )
        created.append(item)
    ctx.store.event("roadmap.imported", task_id=task_id, actor="research",
                    created=[item["id"] for item in created], rejected=len(rejected))
    return [{"created": created, "rejected": rejected}]


def parse_verdict(repo: Path, task_id: str) -> dict:
    path = verdict_path(repo, task_id)
    if not path.exists():
        raise RoadmapError(f"critic task {task_id} must write {REVIEW_DIR / (task_id + '.md')}")
    blocks = parse_blocks(path.read_text(encoding="utf-8"))
    if not blocks:
        raise RoadmapError(f"{path} has no verdict block")
    block = blocks[0]
    verdict = (block.get("verdict") or "").lower()
    if verdict not in VERDICTS:
        raise RoadmapError(f"{path}: verdict must be one of {', '.join(VERDICTS)}")
    if not block.get("target"):
        raise RoadmapError(f"{path}: target is required (a task T-0000 or an item R-0000)")
    if verdict == "refuted" and not block.get("evidence"):
        raise RoadmapError(f"{path}: a refutation needs evidence (a command or a path)")
    if not block.get("reason"):
        raise RoadmapError(f"{path}: reason is required")
    return block


def apply_verdict(ctx, task_id: str, root: Path | None = None) -> dict:
    """Refutation blocks a conclusion: a refuted task may not merge, a refuted item is dropped."""

    block = parse_verdict(Path(root) if root else ctx.repo, task_id)
    target = block["target"].strip()
    verdict = block["verdict"].lower()
    result = {"verdict": verdict, "target": target, "applied": None}
    if target.startswith("R-"):
        item = get(load(ctx.repo), target)
        if verdict == "refuted":
            updated = set_status(ctx.repo, target, "dropped", dropped_at=ctx.clock.iso(),
                                 refuted_by=task_id, reason=block["reason"])
        else:
            items = load(ctx.repo)
            item = get(items, target)
            item["reviewed"] = {"by": task_id, "at": ctx.clock.iso()}
            save(ctx.repo, items)
            updated = item
        result["applied"] = updated
    else:
        ctx.ledger.set_verdict(target, verdict, by=task_id, reason=block["reason"])
        result["applied"] = ctx.ledger.load(target)
    ctx.store.event("review.applied", task_id=task_id, actor="critic", target=target, verdict=verdict)
    critic_record(ctx, ctx.ledger.load(task_id).get("lineage"), verdict)
    task = ctx.ledger.load(task_id)
    lease = task.get("lease") or {}
    if lease.get("group"):
        ctx.leases.release(lease["group"])
    if task["state"] == "review":
        ctx.ledger.transition(task_id, "approved", actor="critic", note=f"verdict {verdict} applied")
        ctx.ledger.transition(task_id, "merged", actor="critic", note=f"verdict {verdict} recorded")
    return result