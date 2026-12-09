# Copyright 2026 ntwest
"""Refresh stale limit files by running the collectors."""

from __future__ import annotations

import shutil
import subprocess
from typing import TYPE_CHECKING

from agent_practice_quota_select.limits import load_limits
from agent_practice_quota_select.score import score_agent

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from datetime import datetime
    from pathlib import Path

    from agent_practice_quota_select.limits import AgentLimits, QuotaAgent

UPDATER_CMD = "omarchy-agent-usage-update"
FALLBACK_UPDATER = "/usr/bin/omarchy-agent-usage-update"

COLLECTORS: Mapping[QuotaAgent, tuple[str, ...]] = {
    "claude": (FALLBACK_UPDATER, "--force", "--limits-only", "claude"),
    "codex": (FALLBACK_UPDATER, "--force", "--limits-only", "codex"),
    "grok": (FALLBACK_UPDATER, "--force", "--limits-only", "grok"),
    "agy": (FALLBACK_UPDATER, "--force", "--limits-only", "agy"),
    "copilot": (FALLBACK_UPDATER, "--force", "--limits-only", "copilot"),
}
COLLECTOR_TIMEOUT_SECONDS = 30
_REFRESH_REASONS = frozenset({"stale", "no limits"})


def _collector_argv(agent: QuotaAgent) -> tuple[str, ...]:
    base = COLLECTORS[agent]
    resolved = shutil.which(UPDATER_CMD)
    if resolved is not None and base[0] == FALLBACK_UPDATER:
        return (resolved, *base[1:])
    return base


def run_collector(agent: QuotaAgent) -> None:
    """Run ``agent``'s collector; raises ``OSError`` or ``TimeoutExpired`` when it cannot finish."""
    subprocess.run(
        _collector_argv(agent),
        timeout=COLLECTOR_TIMEOUT_SECONDS,
        check=False,
        capture_output=True,
    )


def ensure_fresh(
    agent: QuotaAgent,
    cache_dir: Path,
    now: datetime,
    run: Callable[[QuotaAgent], None],
    *,
    usage_dir: Path | None = None,
) -> AgentLimits | None:
    """Load the limits, running the collector once first when the file is stale or missing.

    A missing collector, a timeout or a collector that changes nothing leaves the
    old file in place, which then scores as stale or as having no limits.
    """
    limits = load_limits(cache_dir, agent, usage_dir=usage_dir)
    if score_agent(limits, agent, now, 0.0).skipped not in _REFRESH_REASONS:
        return limits
    try:
        run(agent)
    except (OSError, subprocess.SubprocessError):
        return limits
    return load_limits(cache_dir, agent, usage_dir=usage_dir)
