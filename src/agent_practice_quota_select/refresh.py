# Copyright 2026 ntwest
"""Read quota state from Agent Quota and refresh stale collector files."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from agent_practice_quota_select.limits import as_selectable_agent, load_limits
from agent_practice_quota_select.score import score_agent

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from datetime import datetime
    from pathlib import Path

    from agent_practice_quota_select.limits import AgentLimits, QuotaAgent, SelectableAgent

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
INSPECT_TIMEOUT_SECONDS = 5
_REFRESH_REASONS = frozenset({"stale", "no limits"})


@dataclass(frozen=True)
class QuotaOverride:
    """The provider and optional model from an active override."""

    agent: SelectableAgent
    model: str | None

    @property
    def reason(self) -> str:
        """Describe the selection without scoring the task."""
        target = f"{self.agent} {self.model}" if self.model is not None else self.agent
        return f"temporary quota override: {target}"


def _parse_override(raw: object) -> QuotaOverride | None:
    if not isinstance(raw, dict):
        return None
    fields = cast("dict[object, object]", raw)
    if fields.get("active") is not True:
        return None
    agent = as_selectable_agent(fields.get("agent"))
    model = fields.get("model")
    if agent is None or (model is not None and not isinstance(model, str)):
        return None
    return QuotaOverride(agent, model)


def _run_override(command: str, cache: Path | None) -> subprocess.CompletedProcess[str]:
    """Run agent-quota override show. Windows batch shims go through cmd.exe."""
    argv = [command, "override", "show", "--json", "--no-refresh"]
    if cache is not None:
        argv.extend(("--cache", str(cache)))
    # CreateProcess cannot run a .cmd file, so pass one command line and let cmd see the quotes once.
    run_args: list[str] | str = argv
    if os.name == "nt" and command.lower().endswith((".cmd", ".bat")):
        system_root = os.environ.get("SYSTEMROOT", r"C:\Windows")
        comspec = os.environ.get("COMSPEC", system_root + r"\System32\cmd.exe")
        run_args = f'{comspec} /d /s /c "{subprocess.list2cmdline(argv)}"'
    return subprocess.run(run_args, check=True, capture_output=True, text=True, timeout=INSPECT_TIMEOUT_SECONDS)


def inspect_override(cache: Path | None) -> QuotaOverride | None:
    """Read the effective override without running Agent Quota's collectors."""
    command = shutil.which("agent-quota")
    if command is None:
        return None
    try:
        result = _run_override(command, cache)
        return _parse_override(cast("object", json.loads(result.stdout)))
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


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
    """Load limits, running the collector once when the file is stale or missing."""
    limits = load_limits(cache_dir, agent, usage_dir=usage_dir)
    if score_agent(limits, agent, now, 0.0).skipped not in _REFRESH_REASONS:
        return limits
    try:
        run(agent)
    except (OSError, subprocess.SubprocessError):
        return limits
    return load_limits(cache_dir, agent, usage_dir=usage_dir)
