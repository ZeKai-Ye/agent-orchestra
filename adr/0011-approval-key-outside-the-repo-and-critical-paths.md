# 0011. The approval key lives outside the repository; trust roots are T2

- Status: accepted (amends 0003)
- Date: 2026-11-29

## Context

ADR 0003 made a human "yes" a verifiable token instead of a matter of trust. The 2026-11-29 review
found two ways around it that needed no forgery of the HMAC itself:

1. The key defaulted to `<repo>/.orchestra/approval.key`. Agents work in
   `<repo>/.orchestra/worktrees/<task>` as the same OS user, so the key was `../../approval.key` away.
2. Nothing in this repository was ever classified T2. An agent whose lease covered `src/orchestra`
   could change the gate or the risk rules, and `orchestra merge` would fast-forward it as T0.

## Decision

- The default key path is per user: `~/.agent-orchestra/keys/<sha256(repo path)[:16]>.key`.
  `ORCHESTRA_APPROVAL_KEY_FILE` still overrides it, but any path inside the repository is refused,
  and a legacy in-repo key is refused with instructions to move and rotate it.
- `config/orchestra.toml` and `handles/**` are always T2 (`policy.BUILTIN_CRITICAL`); a repo adds its
  own trust-deciding code under `[paths] critical`. Because the config is itself critical, an agent
  cannot remove entries from that list without a human token.

## Rejected options

| Option | Why not |
| --- | --- |
| Keep the key in the repo, rely on `.gitignore` | Ignored is not unreadable; the worker is the reader |
| Ed25519 / hardware signing now | Right direction (docs/04 §3), but needs either a dependency or the ssh-keygen path; the location fix stands on its own |
| Make every `src/` change T2 | Turns the human into a rubber stamp; only code that grades other code needs it |

## Consequences

- Existing installations must move the key and should rotate it (`approval keygen --force`).
- Self-hosting rounds that touch the gate now stop at the gate with exit 4 until a human signs.
- This does **not** stop a same-user worker from editing `state.db` or `ledger/` directly. That
  needs OS-level isolation (docs/04 §4.1) and is still open.

## Falsification

Reopen if: a worker process can read the key under the default configuration; or a change to a path
in `critical_patterns()` is ever classified below T2.
