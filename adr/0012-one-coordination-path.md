# ADR 0012: one coordination path - remove git claims, autonomous rounds and split mode

Status: accepted (2026-11-30, k). Supersedes ADR 0009 and ADR 0010.

## Context

The project premise is several agent-heavy developers working asynchronously, each approving
their own agents' results, with no conflicts between developers (docs/01 §1). By 2026-11-30 the
code carried three mechanisms that no longer served it:

- **Git claims** (`refs/claims/<task>`, `coord_git.py`, `claim/beat/release/reap`, `join.txt`,
  ADR 0010). One ref per task cannot make "check that nobody overlaps my paths, then reserve"
  atomic; it was designed for one maintainer plus outside contributors, not peer developers;
  and next to `refs/orchestra/board` it made a second source of truth for who holds what.
- **Autonomous rounds** (`roadmap.py`, `research.py`, `critic.py`, roles `research`/`critic`,
  ADR 0009). Used in one dogfooding session on 2026-11-24 and left a stale queue. It answers
  "how does one person let the machine schedule work", which is not the premise, and k chose
  improving model-agent information exchange over adding roles.
- **Split mode** of the board (contract/child split and signed grants). In the pre-registered
  selection it lost to `issue` (docs/05 §5.1) and its grant path merges lines no domain owner
  reviewed, which makes it ineligible against the baseline (docs/05 §5.2).

## Decision

Delete all three, with their CLI commands, tests and docs. Cross-developer coordination has one
path: the board (`refs/orchestra/board`) with cross-domain issues and stacking. The benchmark's
critic configuration (`agent_run.py --critic`, `bench.run_critic`) stays: it measures veto
precision and does not depend on the removed roles. The stale `release/agent-orchestra-0.5.1/`
package is deleted as well.

`bench multidev` results for `none`, `ghflow`, `issue` and `stack` were checked to be identical
before and after the removal (10 seeds, every summary field). Recorded runs that include `split`
stay in `ledger/bench/` but can no longer be re-run.

## Rejected options

- Keep them behind flags: every kept mode has to be documented, tested and reasoned about by
  the next reader; none of them had a user.
- Keep git claims for outside contributors: if that need appears, the board can admit outside
  handles the same way it admits developers.

## Falsification

Reopen if real use shows a need the board cannot cover: contributors who cannot push to one
shared ref, or a per-domain review that issue + stack makes unacceptably large (docs/05 §6,
human experiment).
