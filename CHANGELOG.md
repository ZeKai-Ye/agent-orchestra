# Changelog

All notable changes to this project. Format: [Keep a Changelog](https://keepachangelog.com/),
versioning: [SemVer](https://semver.org/).

## [Unreleased]

### Removed (ADR 0012)

- **Git claims** for outside contributors: `coord_git.py`, `orchestra claim|beat|release|reap`, `join.txt`,
  `join.json`, the claim check in `orchestra merge` and `merge --allow-unsigned`. The board covers the same
  need for peer developers, atomically across tasks. `handle add|list` stays (the board verifies against it).
- **Autonomous rounds**: `roadmap.py`, `research.py`, `critic.py`, `orchestra roadmap|research|review|critic`,
  the gate's `deliverable` step, roles `research`/`critic`, the `refuted` merge block, `[critic]`,
  `[roadmap] require_red`, `scheduler.research_share`, the `critic_stats` table, `roadmap/` and `reviews/`.
  The benchmark's critic config (`agent_run.py --critic`) is unaffected.
- **Board split mode**: `board split|grant`, grants, `[coordination] cross_domain = "split"` (now refused
  with a pointer), `board --mode`, and `bench multidev --mode split`. `none`, `ghflow`, `issue` and
  `stack` give identical `bench multidev` summaries before and after (10 seeds).
- `release/agent-orchestra-0.5.1/` and its zip (predated the v0.7.0 security fixes).

### Changed

- Docs consolidated from 18 files to 9 around one architecture document (`docs/01-architecture.md`);
  old numbers map to new ones in `docs/README.md`. Research narrative was cut to its conclusions.
- `init` template: drops `[critic]` and `[roadmap]`, adds `[coordination] stack = true`.

### Added

- **`orchestra bench`** (`run`, `validate`, `list`, `history`, `compare`): runs a fixed task suite under
  several configurations, several times each, and grades the result with hidden tests the agent never
  sees. Reports hidden-test pass rate (mean, stdev, per repeat), false "done" (self-tests pass, hidden
  fail), agent invocations, wall time, tokens and cost per solved task, and critic veto precision;
  compares each config to the single-agent baseline with a 2-standard-error noise band. Every run is
  written to `ledger/bench/<run-id>.json` + `.md` and appended to `ledger/bench/history.jsonl`.
  docs/16-bench.md.
- **`bench/`**: 19 tasks (6 easy, 7 medium, 6 hard; 11 patch, 3 feature, 5 cross-module shared-interface
  changes), each with a fixture, visible tests, hidden tests and a reference solution. `bench validate`
  proves each is red on the fixture and green with the solution; the full test suite runs it.
- **Token metering** (limitation O1, recording only): the runner sets `ORCHESTRA_USAGE_FILE` for every
  agent round and records the summed usage on `agent.finished` and on the loop summary. No report means
  `metered: false`, never zero. `scripts/agent_run.py` parses `claude --output-format json` and
  `codex exec --json` (not yet verified against the real CLIs) and marks other agents unmetered.
- `scripts/agent_run.py --critic`: reviewer prompt that writes a JSON verdict to `$ORCHESTRA_VERDICT_FILE`.
- **Coordination board** `refs/orchestra/board` (`board.py`, `orchestra board show|new|claim|beat|release|reap|split|grant|approve|check-merge`):
  one git ref holding tasks, path reservations, grants and approvals, written by whole-table CAS
  (`push --force-with-lease`). Board-wide task ids, path overlap checked across tasks and clones, domain
  owners read from `[domains.*] owners`. Two cross-domain modes behind `[coordination] cross_domain`:
  `issue` (a published issue blocks only its declared paths, drains in-flight work, one blocking issue
  per domain, every touched owner signs) and `split` (contract child + one child per domain reserved in one
  CAS, or an owner-signed one-shot grant for up to 3 non-interface files). Grants and approvals are
  `ssh-keygen -Y` signatures; approvals are bound to `git patch-id --stable`. Partly addresses gaps G1, G2,
  G4, G5 in docs/17; not yet wired into `loop`/`merge` (limitation D7).
- **`orchestra bench multidev validate|run`** (`multidev.py`, `bench/multidev/`): discrete-time simulation of
  several developers with several agents each, in different time zones, under `none`, `issue` and `split`.
  Scripted agents, real visible and hidden tests, humans as an online-window review queue with review time
  proportional to diff size. `--git-board` runs every board operation through real clones of a bare origin.
  Applies the selection rule fixed in docs/17 §7.3. First result: `issue` (docs/17 §9).
- `bench multidev` modes `ghflow` (baseline: GitHub flow + CODEOWNERS + merge queue) and `stack`; a
  `--resolve-error` parameter (probability that a rework resolves someone else's change wrongly, default
  0.3) so that correctness can differ between modes; a fixed "beats the baseline" rule (docs/17 §10.2).
  Result: `stack` beats the baseline (pass 0.931 vs 0.879, review minutes 136 vs 274, lead time within
  noise); plain `issue` does not (docs/17 §10).
- **Stacking on a gated issue** (`[coordination] stack = true`, `orchestra board gate`): once an issue's
  change has passed its gate, work it blocks may build on top of it; `check-merge` refuses that work until
  the issue has merged. In `stack` mode owners review only their domain's part of a cross-domain diff.

### Fixed

- `fetch_claims` now prunes: a claim deleted on origin no longer survives in the local clone.

## [0.7.0] - 2026-11-29

Fixes from the 2026-11-29 review. Every item has a regression test in
`tests/test_review_fixes.py` (or `tests/test_join.py` for the ssh-signed paths) that fails on 0.6.1.

### Security

- **Approval key moved out of the repository.** Default is now
  `~/.agent-orchestra/keys/<repo-hash>.key`; a key path inside the repo is refused, and a legacy
  `.orchestra/approval.key` is refused with instructions to move *and rotate* it (agents run in
  `.orchestra/worktrees/*` and could read it). ADR 0011.
- **Gate commands get a scrubbed environment**, like the agent: a gate runs the agent's tests, so it
  was a way around the scrub. Scrubbing moved to `envscrub.py` and now also covers any `*_KEY`,
  `API_KEY`, `CREDENTIAL`, `SSH_AUTH_SOCK`, `GIT_ASKPASS`, `AZURE_`, `GITLAB_`. Roadmap `accept` runs
  scrubbed too.
- **Critical paths are T2.** `config/orchestra.toml` and `handles/**` are always T2 (built in), plus
  `[paths] critical`. This repository lists its own gate, policy, lease, runner and loop code there.
- **git claims are verified on every read.** `beat`, `release`, `merge` and `reap` check that the
  claim is signed by the handle it names; `claim` verifies *before* pushing; `release` and `beat`
  require `--sign-key` (proof of key possession); `reap` deletes live-but-unsigned claims;
  `merge` ignores them. `--allow-unsigned` keeps the old behaviour for local experiments.
- Machine-proposed (`origin = research:*`) roadmap `accept` commands must be a plain
  `python -m unittest|pytest <target>` without shell syntax.

### Fixed

- Two live write leases on one path: `renew()` resurrected an expired-but-unreaped lease after
  someone else had acquired the path. Renewing an expired group is now refused (the heartbeat then
  reports the lease as lost).
- Scope and risk diffed against the *tip* of main, so every commit that landed on main after the
  fork counted as the task's change (the T-0012 gate failure). They now diff against the merge-base.
- `reset_worktree` kept commits from failed attempts (`reset --hard HEAD`); the loop now resets the
  task branch to the current base, so a committed scope violation no longer survives every round and
  each round starts from today's main.
- `gate run` without `--worktree` now gates the task's own worktree when it exists, not the
  maintainer's checkout.
- `merge` gated one commit and merged another: the merge worktree was created once and never moved.
  The sha is now pinned, gated, and merged with `--ff-only <sha>`.
- WIP / per-holder admission was check-then-act across processes (8 parallel claims with
  `wip_limit = 2` let 4-7 in). Claims are now serialised by `.orchestra/locks/admission.lock`.
- `claim --ttl` was unbounded; it is capped by `lease.max_ttl`, and terminal tasks cannot be claimed.
- `roadmap/STATE.md` restarted at "Round 1" on every run; numbering is now global.
- The `attempt-budget` step said "exhausted" even when it passed.

### Added

- Red before green: `roadmap promote` runs `accept` on the base first. If it already passes, the item
  is flagged as probably vacuous; with `[roadmap] require_red = true` (set in this repo) the promote
  is refused, triage marks the item infeasible, and `research` skips to the next candidate.
  `--allow-green` overrides for regression guards.
- `merge --allow-risk` requires `--by <human>`; who accepted the risk is written to the task history
  and a `task.merged` event (with the sha).

### Changed

- `release` takes `--sign-key` (join.txt / join.json updated). External agents must pass it.
- `pyproject.toml` version caught up with the package (`0.7.0`).

## [0.5.1] - 2026-11-24

### Added

- `suspended` task state: when a lease TTL expires the task is reserved for its holder for
  `[scheduler] resume_grace_minutes` (default 120) instead of jumping back into the pool.
- `task resume --task T --holder H`: the same holder resumes inside the grace, keeping its attempt
  counter (a disconnect is not a failed attempt).
- `task status --task T --holder H`: a reconnecting agent learns the verdict directly -
  `yours` / `suspended-for-you` / `reassignable` / `suspended-for-other` / `held-by:<other>` /
  `terminal:<state>`.
- Reassignment: once the grace expires, `lease reap` returns the task to `proposed` with a history
  note; a task whose attempt budget is already exhausted is `abandoned` as unrecoverable.
- `task claim` refuses a suspended task with exit 5 and `reason=suspended` (holder + until in the JSON).
- docs/13-disconnect.md, join.txt reconnect section; 108 tests (was 101).

### Changed

- `test_killed_holder_is_reaped_after_ttl` now asserts the two-step recovery (suspended, then
  reassignable after the grace) instead of an immediate requeue.
## [0.5.0] - 2026-11-24

### Added

- Git-native claims: `orchestra claim|beat|release|reap` over `refs/claims/<task>`, with
  `--force-with-lease` for renewal/release and TTL-based reaping.
- Handle registry (`handles/<handle>.pub`) and SSH commit signing; an unsigned claim is refused and a
  signature from the wrong key is rejected (`git verify-commit` + allowed_signers).
- `orchestra merge --task T`: refuses live claims, re-runs the merge gate in a detached worktree and
  fast-forwards only `T0` work; `T1/T2` return exit 4.
- `join.txt` / `join.json`: the paste-once contract for outside agents (still data, not commands).
- ADR 0010 and docs/12; 101 tests (was 96), including a real two-clone claim race.

### Fixed

- claim commits were built with CRLF in tree entries (Windows text-mode stdin), which made
  `claims/<task>.json` unreadable; tree building now uses `mktree -z` with binary input.
## [0.4.2] - 2026-11-24

### Added

- Automatic critic pairing: every imported `S/M/L` item and every task that reaches `review` with a
  roadmap item (or `role=research`) gets one adversarial task.
- Reviewer rotation: `[critic] pool` / `max_confirm_streak`; a holder with two consecutive
  `confirmed` verdicts is skipped, a `refuted` resets its streak. Saturated pools still pair and flag
  `rotated=true`.
- `orchestra critic pair|status`; streaks live in the `critic_stats` table and update on
  `review --task`.
- `review --task` now closes the critic task (release lease, `review -> approved -> merged`), so two
  critics on the same `reviews` scope no longer collide.
- Gate ignores engine-owned roadmap state (`roadmap/items.jsonl`, `roadmap/STATE.md`) when computing
  the change under review; proposals stay in scope.
- 96 tests (was 89), including rotation, saturation and auto-pairing in a research round.
## [0.4.1] - 2026-11-24

### Added

- `role=research` with a machine-read deliverable: `roadmap/proposals/<task-id>.md`, one
  `title/accept/scope/size` block per proposal; the impl gate fails without a valid file.
- `roadmap import --task T [--from worktree]` turns proposals into `later` items and reports rejected
  blocks; the round driver imports automatically after a research round passes.
- `role=critic` with a `reviews/<task-id>.md` verdict (`refuted|confirmed`, `target`, `reason`,
  `evidence`); a refutation without evidence fails the gate.
- `orchestra review --task T` applies a verdict: a refuted task gets `review_verdict=refuted` and can
  never merge; a refuted roadmap item becomes `dropped`.
- `task new --target T-0000|R-0000`; `run_agent`-driven worktrees can carry proposals/verdicts before
  the change is merged (`--from`).
- ADR 0009 (research/critic separation), docs/11 section 9 with the two-round run.
- 89 tests (was 80), including refutation-blocks-merge and empty-verdict cases.
## [0.4.0] - 2026-11-24

### Added

- `orchestra roadmap`: `list|check|add|triage|accept|promote` over `roadmap/items.jsonl`, with an
  id scheme (`R-0000`), a status machine (`later/next/done/dropped`) and shape validation.
- `roadmap accept` is the only path to `done`: it needs a merged task that names the item **and** the
  item's own `accept` command to exit 0 (no self-graded Done).
- Feasibility triage (`accept-runnable`, `scope-exists`, `scope-free`, weighted score) and promotion
  limited to one `next` item at a time.
- `orchestra research --rounds N --budget B --hours H`: accept the previous round, triage Later,
  promote one, run exactly one loop round, record `roadmap/STATE.md`. Stops with `needs_human` rather
  than guessing.
- `task new --roadmap R-0000` so a task names the item it serves; tasks with an invalid id are refused.
- docs/11 (round protocol), ADR 0008 (machine-owned queue), a seeded queue in this repository.
- 80 tests (was 65), including 15 roadmap/round tests.
## [0.3.0] - 2026-11-24

### Added

- `orchestra loop`: supervisor over `reap -> claim -> worktree -> reset -> agent -> gate -> review`,
  with `--once`, `--max-rounds`, `--idle-sleep`, `--holder`, `--timeout` and per-round metric snapshots.
- `orchestra stop` / `resume`: a kill-switch file checked before every round.
- `dead_approaches` on tasks (`task dead`, `task return` with a reason enum) rendered into the brief,
  so a retry can see what already died.
- Per-holder admission: `per_holder_limit` and `cooldown_minutes`; a task returned as
  `out_of_time`/`other` hides from that holder for the cooldown. `holder_limit` and `cooldown` are
  new admission reasons alongside `wip_limit` and `budget_exceeded`.
- Exit code `6` for infrastructure faults: not a verdict, not charged to the attempt budget.
- `reset_worktree`: every round starts from the committed state (git reset --hard + clean -fd).
- `tools/agent_adapter.py` gained `gate run --worktree` support indirectly: the loop diffs the
  per-task worktree while the ledger stays in the main repository.
- `examples/loop_demo_agent.py`: deterministic stand-in used by the dogfooding run (docs/10).
- ADR 0006 (supervisor loop) and ADR 0007 (fault exit code); docs/10 with the experiment record.
- 65 tests (was 51), including a two-round loop test and the killed-holder chaos test.

### Fixed

- A failed round left its worktree dirty, so the next attempt failed `scope` forever (found by
  dogfooding; T-0001 was escalated by this bug and is recorded as abandoned).
- `loop` ran the worktree copy of the agent script, which is the committed version and not the
  working copy; documented as "use an absolute path" in docs/08.
- `docs/09-case-pequalnp.md`: case study of pequalnp.com, a live fleet of agents attacking P vs NP.
  Documents the desk/lease/heartbeat protocol, the single-judge design, refutation parity,
  constrained decomposition, the three verdicts (accepted / rejected / fault), and the public event
  record - plus what we adopt, what we refuse to copy, and what cannot be observed from outside.
- ROADMAP backlog distilled from that case (dead approaches, per-holder caps and cooldown,
  infrastructure-fault exit code, `refute` role, constrained decomposition, `needs_human`,
  publishable event record).

## [0.2.0] - 2026-11-22

M2 of the roadmap: admission control, resilience under a killed agent, evidence over time, and a
reference adapter. No task-schema change, so v0.1.0 ledgers keep working.

### Added

- Budget envelopes with all-or-nothing pre-charge on claim: `intent:<id>` and `lineage:<name>`
  scopes, `budget set|list`, `--cost` override. A refusal exits `5`, prints a machine-readable
  reason, and releases the lease it had already taken.
- Exit code `5` (`admission refused`) separates "wait and retry" from "this change is wrong".
- Per-task file locks (`fslock`): six concurrent `task attempt` calls now persist all six updates;
  id allocation takes a ledger-wide lock.
- `status --append` writes a JSONL snapshot; `trend` reports first/last deltas per metric.
- `gate run --worktree`: diff a per-task worktree while the ledger, state and config stay in the
  main repository.
- `tools/agent_adapter.py`: reference adapter that reads the brief, scrubs credentials from the
  agent environment, runs the agent, and returns the gate verdict.
- Chaos coverage: an agent is killed mid-task, the lease is reaped after its TTL, the task returns
  to `proposed`, and another agent claims it.
- ADR 0004 (OS locks for task files) and ADR 0005 (exit code 5 for admission refusal).
- `docs/06-references.md`: fourteen arXiv entries and eight GitHub projects, each mapped to the
  design decision it supports or contradicts.
- `docs/07-implementation-log.md`: implemented / tried / abandoned, with reproduction commands.
- `docs/08-development-guide.md`, `docs/README.md`, `CONTRIBUTING.md`, `ROADMAP.md`, `adr/`.

### Changed

- `task claim` charges budget by default (`[budget] default_claim_cost`); a repo without envelopes
  behaves exactly as before, only spending is recorded.
- Gate risk classification now persists through `ledger.update`, so it cannot overwrite a
  concurrent transition.
- Documentation map in `README.md`; MIT license noted.

### Fixed

- `budget list` crashed on a scope without a ceiling (format string applied to `"-"`).
- `status` read `--append` from a variable that does not exist in that scope.

## [0.1.0] - 2026-11-22

First working skeleton: the coordination core, not a demo.

### Added

- Task ledger: one JSON file per task, atomic writes, sorted keys, revision counter.
- State machine with a whitelisted edge set, governance-only `quarantined`, and a merge gate that
  refuses to merge without a signed intent.
- Path leases in SQLite (WAL, `BEGIN IMMEDIATE`): read/write/module/repo modes, prefix-overlap
  conflicts, ordered acquisition, TTL, heartbeat, reaping, audit snapshot.
- Structured dedupe fingerprint `(path set x failure signature)`, advisory only.
- Risk classification T0/T1/T2 from the diff: deleted tests, skip markers, new dependencies,
  migrations, CI edits, irreversible commands.
- Human approval tokens: HMAC-SHA256, bound to the diff digest, single-use nonce, expiry, and a
  mandatory falsifiable prediction + rollback plan.
- Mechanical gates: ledger, state, intent, attempt budget, diff, scope guard, risk, configured
  checks, debt ceiling, provenance trailer. Same code path locally and in CI.
- `status` snapshot (WIP, leases, gate outcomes, budget, recent events).
- Zero-dependency core; 37 unit tests including an 8-process lease race; `scripts/verify.ps1`
  runs the suite and drives a real gate through a throwaway repository.
- `docs/01`-`05`: feasibility review, architecture, data model and protocol, gates/risk/security,
  metrics and roadmap.