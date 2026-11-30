# Roadmap

The order is deliberate: coordination first, throughput second, governance only once there is data
to govern. Anything not on this page is not planned; see "Not doing" before proposing it.

Legend: `done` shipped and tested, `next` agreed and unblocked, `later` agreed but blocked on data.

What the project cannot do today is listed in [docs/00-limitations.md](docs/00-limitations.md); each item
below names the limitation it removes.

## Done -> M1 coordination kernel (v0.1.0)

- [x] Task ledger, one file per task, atomic writes, state machine with whitelisted edges
- [x] Signed-intent requirement for `merged`
- [x] Path leases in SQLite: modes, overlap detection, ordered acquisition, TTL, reaping
- [x] Risk classification T0/T1/T2 from the diff
- [x] Approval tokens bound to the diff digest, single-use, expiring
- [x] Mechanical gates + diff scope guard, one implementation for local and CI

## Done -> M2 admission, resilience, evidence (v0.2.0)

- [x] Budget pre-charge on `task claim` (exit `5` with a machine-readable reason, lease released)
- [x] Per-task file locks, so concurrent writers cannot lose an update
- [x] Chaos test: a killed holder is reaped after its TTL and the task requeues
- [x] `status --append` JSONL snapshots and `trend`
- [x] `gate run --worktree` and `tools/agent_adapter.py`

## Done -> M2.5 supervisor loop (v0.3.0)

- [x] `orchestra loop`: reap, claim, worktree, reset, agent, gate, review, snapshot
- [x] `orchestra stop` / `resume`: kill switch honoured before every round
- [x] `dead_approaches` on the task, rendered into the brief (adopted from docs/09)
- [x] Per-holder cap and cooldown; `holder_limit` / `cooldown` admission reasons
- [x] Exit code `6` for infrastructure faults, never charged to the attempt budget
- [x] Dogfooding run on this repository: one scope rejection, one clean pass, merged (docs/10)

## Done -> M3.5 autonomous rounds (v0.4.0)

- [x] `roadmap/items.jsonl` as the machine queue, `ROADMAP.md` stays the narrative
- [x] `roadmap accept` requires a merged task plus the item's own verdict (no self-graded Done)
- [x] Mechanical feasibility triage and one-at-a-time promotion
- [x] `orchestra research --rounds/--budget/--hours` composing accept, triage, promote, work, record
- [x] `role=research` proposals and `role=critic` verdicts; a refutation blocks the conclusion
- [x] Critics are paired automatically, with `confirmed`-streak rotation (v0.4.2)

## Done -> review fixes (v0.7.0)

- [x] Expired leases cannot be renewed; scope and risk diff against the merge-base
- [x] Approval key outside the repository; gate commands run with a scrubbed environment
- [x] Critical paths always T2; git claims verified on every read; merge gates the exact sha
- [x] WIP admission critical section; acceptance commands must fail on the base first (`require_red`)

## Done -> M3.6 outside contributors (v0.5.0)

- [x] Claims as git refs (`refs/claims/<task>`), CAS by push, `--force-with-lease` renewal, TTL reaping
- [x] Handle registry with SSH commit signatures; unsigned or wrong-key claims refused
- [x] `orchestra merge` polling: live claim refuses, T0 only, T1/T2 need review
- [x] `join.txt` / `join.json` for outside agents
- [ ] CI re-runs the gate on pull requests (today: local gate + maintainer re-run) — limitation O7
- [ ] Per-handle rate limits over time (today: only concurrent claim count) — limitation O6
- [ ] Server-side protection for `refs/claims/*` (pre-receive hook) — limitation S8

## Next -> isolation (no code in the control plane)

- [ ] A documented container setup: agent as its own OS user, only its worktree mounted read-write,
      no network by default, the control plane and approval key outside the container — limitations S1–S4
- [ ] Signed intents (token or commit signature) instead of `signed: true` front-matter — limitation S6

## Next -> M3 sharded CI and two-level integration

- [ ] Evaluate `funador/claude-code-merge-queue` and `uber/submitqueue` before writing a merge queue
      (docs/06 section 2; `R-0001` in `roadmap/items.jsonl`); record the comparison as an ADR either way — limitation T1
- [ ] `affected` computation from the dependency graph, with a graph self-check: an incremental
      build can silently skip tests (docs/06 item 6)
- [ ] Module integration branches merged into trunk in batches; speculative verification of a batch
- [ ] Metrics: verification duration and failure rate per shard, conflict count per batch size
- [ ] Loop: priority ordering (a `--priority-domain` flag) once there is more than one queue
- [ ] Loop: `merge` automation behind a signed token (today the loop stops at `review`)

## Next -> measure before changing the architecture

- [x] `orchestra bench`: fixed suite, hidden tests, single-agent baseline vs loop, >= 3 repeats, history in `ledger/bench/`
- [x] Token metering file protocol (`ORCHESTRA_USAGE_FILE`) — limitation O1 (recording)
- [ ] Verify `claude`/`codex` usage parsing against the real CLIs; wire `opencode` — limitation O1, A1
- [ ] First recorded baseline run with a real agent (19 tasks x baseline/orchestra x 3)
- [ ] Each proposed improvement (handoff.json, critic counterexample evidence, `require_red` default,
      interface ownership) behind its own bench config, measured one at a time
- [ ] Critic veto that returns the task (today the bench only records veto precision) — limitation E5

## Next -> multiple developers (docs/17)

- [x] Coordination board `refs/orchestra/board`: board-wide ids, cross-task path locks, owner-signed grants and approvals — gaps G1, G2, G4, G5
- [x] Cross-domain claiming: `issue` vs `split`, compared with `bench multidev`; rule picked `issue` (docs/17 §9)
- [ ] Wire the board into `loop`/`runner` and make `orchestra merge` require `board check-merge` — limitation D7
- [ ] Run `bench multidev` with real agents so the main metric can separate the modes — limitation E7
- [ ] Small human experiment (2–3 people) on review minutes and multi-owner sign-off — limitation E8, docs/17 §5.4
- [x] Baseline GitHub flow + CODEOWNERS + merge queue in `bench multidev`; `issue` + stacking + per-owner partial review (`stack`) beats it (docs/17 §10)
- [ ] Measure the real rework failure rate with real agents to replace the assumed `RESOLVE_ERROR = 0.3`

## Later -> M4..M7

| Milestone | Content | Blocked on |
| --- | --- | --- |
| M4 contract layer | `contracts/<domain>/vN/`, consumer registry, producer runs all consumer tests | M3 metrics baseline |
| M5 heterogeneous review | per-criterion verdicts, input-surface isolation, dissent-rate tracking, sampled re-review, Ed25519 approvals (C4, O2, S5) | M4 |
| M6 debt ratchet + refactor licence | ratio metrics, earned headroom, sampled mutation score, competing refactor proposals | M5 |
| M7 research arm + reverse gates | RFC flow, isolated namespace, auto-revert, lineage freeze (C10) | M6 |

## Backlog -> still open from the pequalnp case (docs/09)

- Constrained decomposition: one proposal splits a parent into 2-4 child tasks with disjoint paths,
   all inside the parent lease; the parent closes only after the children merge.
- `needs_human` gate level: soft violations queue for a person instead of failing outright.
- `events --format md|atom --out`: publish the record (state changes plus the graveyard of dead ends).

## Housekeeping

- [ ] Repackage or delete `release/agent-orchestra-0.5.1/` (predates the v0.7.0 security fixes) — limitation P1
- [ ] Clean up the self-hosted queue: `R-0001` is `later` but points at task `T-0010` — limitation P2
- [ ] Close the files behind the `ResourceWarning: unclosed file` messages in the test suite — limitation P3

## Not doing

- A capability-scoring engine used for authorisation. Risk radius decides permissions, not identity.
- Free-form multi-agent chat as shared memory. The repository is the only shared medium.
- Direct commits to trunk. Every merge goes through the gate and carries `Task-Id`.
- Automating irreversible actions. They require a human-signed token, always.
- Re-implementing the agent loop, sandbox, or model routing. Those are somebody else's product
  (`docs/06` section 8).