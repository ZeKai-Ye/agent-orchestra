# Roadmap

What is planned, in order. Shipped work is in [CHANGELOG.md](CHANGELOG.md); the architecture it builds
on is [docs/01-architecture.md](docs/01-architecture.md); what it cannot do yet is
[docs/00-limitations.md](docs/00-limitations.md). Each item names the limitation it removes.

Principle: measure before changing the architecture. Every improvement gets its own benchmark
configuration and is measured one variable at a time (docs/06).

## Next -> wire the cross-developer layer in

- [ ] `loop`/`runner` take a board reservation before the local lease; local `task new` uses board ids — limitations D6, D7
- [ ] `orchestra merge` requires `board check-merge` (author + every touched domain's owner) — D7
- [ ] Server-side protection for `refs/orchestra/board` (pre-receive hook or a restricted writer) — D8

## Next -> real-agent baselines

- [ ] Verify `claude`/`codex` usage parsing against the real CLIs; wire `opencode` — O1, A1
- [ ] `bench`: 19 tasks x baseline/orchestra x 3 with a real agent, recorded in `ledger/bench/` — E2
- [ ] `bench multidev`: `ghflow` vs `stack` with real agents; replace the assumed `RESOLVE_ERROR = 0.3`
      with the measured rework failure rate — E7
- [ ] Small human experiment (2–3 people, one domain each, one week): review minutes, approval latency,
      conflict rework, "signed without understanding the other side" — E8, docs/05 §6

## Next -> isolation (no code in the control plane)

- [ ] A documented container setup: agent as its own OS user, only its worktree mounted read-write,
      no network by default, control plane and keys outside the container — S1–S4
- [ ] T2 tokens and intents signed with the same SSH identities as board approvals — S5, S6

## Later -> each behind its own bench config

| Item | Removes | Blocked on |
| --- | --- | --- |
| Interface ownership: `[interfaces.*] paths/owner/consumers`, consumer tests in the merge gate | C9, G8 | real-agent baseline |
| Merge queue with speculative verification of stacked branches; evaluate `uber/submitqueue` and `funador/claude-code-merge-queue` first | T1 | wiring |
| Review package bound to the patch-id (what changed, evidence per criterion, interfaces touched) | C4, E8 | human experiment |
| Critic veto that returns the task (today the bench only records precision) | E5 | real-agent baseline |
| `require_red` for `task new`: an acceptance command must fail on the base first | C5 | — |
| Priority ordering in the loop | T4 | more than one queue |
| Ratio debt metrics, reverse gates (auto-revert, lineage freeze) | C7, C10 | merge history to learn from |

## Housekeeping

- [ ] Close the files behind the `ResourceWarning: unclosed file` messages in the test suite — P3

## Not doing

- More agent roles or sub-agent layers. Measured gains are small and costly (arXiv 2611.33893); the effort
  goes into the information exchange between control plane and agent.
- A capability-scoring engine used for authorisation. Risk radius decides permissions, not identity.
- Free-form multi-agent chat as shared memory. The repository is the only shared medium.
- Direct commits to trunk, or automating irreversible actions. They require a signature, always.
- Re-implementing the agent loop, sandbox or model routing.
