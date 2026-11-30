"""Token metering: how much one agent round cost (limitation O1).

The orchestrator cannot see inside a CLI agent, so metering is a file contract:

* before a round the runner sets ``ORCHESTRA_USAGE_FILE`` to a path outside the worktree;
* the agent (or its adapter, e.g. ``scripts/agent_run.py``) appends one JSON object per
  model call or per agent run, with any of the fields below;
* after the round the runner sums the file and records it on ``agent.finished``.

An agent that writes nothing is **unmetered**, which is recorded as ``metered: false``
and ``None`` totals, never as zero: a benchmark that silently counts an unmetered run
as free would make the most expensive configuration look the cheapest.

Line format (all fields optional; unknown fields are ignored)::

    {"input_tokens": 1200, "output_tokens": 340, "cache_read_tokens": 9000,
     "cache_write_tokens": 0, "cost_usd": 0.021, "model": "...", "source": "claude-json"}

A line ``{"metered": false, "reason": "..."}`` is an explicit "this agent cannot report".
"""

from __future__ import annotations

import json
from pathlib import Path

USAGE_ENV = "ORCHESTRA_USAGE_FILE"
TOKEN_FIELDS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")


def empty() -> dict:
    return {
        "metered": False,
        "calls": 0,
        **{name: None for name in TOKEN_FIELDS},
        "total_tokens": None,
        "cost_usd": None,
        "models": [],
        "reason": "no usage reported",
    }


def _num(value) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value
    return None


def read_usage(path: Path | str | None) -> dict:
    """Sum a usage JSONL file. Missing file or no token fields -> unmetered."""

    result = empty()
    if not path:
        return result
    file = Path(path)
    if not file.exists():
        return result
    totals = {name: 0 for name in TOKEN_FIELDS}
    cost = 0.0
    have_cost = False
    have_tokens = False
    models: list[str] = []
    calls = 0
    reasons: list[str] = []
    for line in file.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            reasons.append("malformed usage line")
            continue
        if not isinstance(row, dict):
            continue
        if row.get("metered") is False:
            reasons.append(str(row.get("reason") or "agent reported it cannot meter"))
            continue
        seen = False
        for name in TOKEN_FIELDS:
            value = _num(row.get(name))
            if value is not None:
                totals[name] += int(value)
                seen = True
        value = _num(row.get("cost_usd"))
        if value is not None:
            cost += float(value)
            have_cost = True
            seen = True
        if seen:
            calls += 1
            have_tokens = have_tokens or any(_num(row.get(name)) is not None for name in TOKEN_FIELDS)
        model = row.get("model")
        if isinstance(model, str) and model and model not in models:
            models.append(model)
    if not have_tokens and not have_cost:
        result["reason"] = "; ".join(sorted(set(reasons))) or "usage file had no token fields"
        result["models"] = models
        return result
    result.update(totals if have_tokens else {})
    result.update(
        {
            "metered": True,
            "calls": calls,
            "total_tokens": sum(totals.values()) if have_tokens else None,
            "cost_usd": round(cost, 6) if have_cost else None,
            "models": models,
            "reason": None,
        }
    )
    return result


def combine(parts: list[dict]) -> dict:
    """Sum several rounds. One unmetered round makes the whole sum unmetered."""

    if not parts:
        return empty()
    if not all(part.get("metered") for part in parts):
        out = empty()
        missing = sum(1 for part in parts if not part.get("metered"))
        out["reason"] = f"{missing} of {len(parts)} round(s) unmetered"
        out["calls"] = sum(int(part.get("calls") or 0) for part in parts)
        return out
    out = {"metered": True, "calls": sum(int(p.get("calls") or 0) for p in parts), "reason": None}
    for name in TOKEN_FIELDS + ("total_tokens",):
        values = [p.get(name) for p in parts]
        out[name] = None if any(v is None for v in values) else sum(values)
    costs = [p.get("cost_usd") for p in parts]
    out["cost_usd"] = None if any(c is None for c in costs) else round(sum(costs), 6)
    models: list[str] = []
    for part in parts:
        for model in part.get("models") or []:
            if model not in models:
                models.append(model)
    out["models"] = models
    return out


def compact(usage: dict) -> dict:
    """The fields worth putting on an event."""

    return {
        "metered": bool(usage.get("metered")),
        "tokens": usage.get("total_tokens"),
        "input_tokens": usage.get("input_tokens"),
        "output_tokens": usage.get("output_tokens"),
        "cost_usd": usage.get("cost_usd"),
    }


def append(path: Path | str, row: dict) -> None:
    file = Path(path)
    file.parent.mkdir(parents=True, exist_ok=True)
    with file.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n")
