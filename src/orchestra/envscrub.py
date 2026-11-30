"""Strip credentials from the environment of anything that runs agent-written code.

Used for the agent process *and* for gate commands: a gate runs the tests the agent just
wrote, so an unscrubbed gate is a way around an unscrubbed agent (2026-11-29 review, #4).
This is hygiene, not a sandbox: a worker running as the same OS user can still read files
that user can read. See docs/04 section "trust boundary".
"""

from __future__ import annotations

import os

SECRET_MARKERS = (
    "TOKEN",
    "SECRET",
    "PASSWORD",
    "PASSWD",
    "CREDENTIAL",
    "APPROVAL_KEY",
    "PRIVATE_KEY",
    "API_KEY",
    "AWS_",
    "AZURE_",
    "GOOGLE_APPLICATION_CREDENTIALS",
    "GH_",
    "GITHUB_",
    "GITLAB_",
    "ANTHROPIC_",
    "OPENAI_",
    "SSH_AUTH_SOCK",
    "GIT_ASKPASS",
    "SSH_ASKPASS",
)


def is_secret(name: str) -> bool:
    upper = name.upper()
    return upper.endswith("_KEY") or any(marker in upper for marker in SECRET_MARKERS)


def scrub_env(env: dict | None = None) -> tuple[dict, list[str]]:
    """Return (kept, removed_names). Never hand credentials to a worker or a gate."""

    source = dict(os.environ if env is None else env)
    kept: dict[str, str] = {}
    removed: list[str] = []
    for key, value in source.items():
        if is_secret(key):
            removed.append(key)
            continue
        kept[key] = value
    return kept, sorted(removed)
