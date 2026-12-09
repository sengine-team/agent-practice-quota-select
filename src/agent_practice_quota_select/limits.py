# Copyright 2026 ntwest
"""Read the usage limit files the collectors write."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, Protocol, cast, get_args

# Quota-capable agents tracked by limits/score/refresh (includes copilot for optional auto_pool).
QuotaAgent = Literal["claude", "codex", "grok", "agy", "copilot"]
QUOTA_AGENTS: tuple[QuotaAgent, ...] = get_args(QuotaAgent)

# Active task-profiled agents.
SelectableAgent = Literal["claude", "codex", "grok", "agy"]
SELECTABLE_AGENTS: tuple[SelectableAgent, ...] = get_args(SelectableAgent)

# All recognized task agents.
Agent = Literal["claude", "codex", "grok", "agy"]
AGENTS: tuple[Agent, ...] = get_args(Agent)


class UsageDirs(Protocol):
    """Where the limit files are: the collector cache and Omarchy's usage folder."""

    @property
    def cache_dir(self) -> Path:
        """The folder of ``<agent>-limits.json`` files."""
        ...

    @property
    def usage_dir(self) -> Path | None:
        """Omarchy's per-agent usage folder, read when the cache has no file."""
        ...


@dataclass(frozen=True)
class DefaultUsageDirs:
    """Default concrete implementation of ``UsageDirs``."""

    cache_dir: Path
    usage_dir: Path | None = None


def default_usage_dirs(home: Path | None = None) -> DefaultUsageDirs:
    """Return the default Omarchy collector cache and usage state directories."""
    base = Path.home() if home is None else home
    return DefaultUsageDirs(
        cache_dir=base / ".cache" / "omarchy" / "agent-usage",
        usage_dir=base / ".local" / "state" / "omarchy" / "agents" / "usage",
    )


def as_quota_agent(value: object) -> QuotaAgent | None:
    """Return ``value`` narrowed to ``QuotaAgent``, or None when not quota-capable."""
    for agent in QUOTA_AGENTS:
        if value == agent:
            return agent
    return None


def as_selectable_agent(value: object) -> SelectableAgent | None:
    """Return ``value`` narrowed to ``SelectableAgent``, or None when not selectable."""
    for agent in SELECTABLE_AGENTS:
        if value == agent:
            return agent
    return None


@dataclass(frozen=True)
class Limit:
    """One usage window; ``used`` is a 0-1 fraction."""

    label: str
    used: float
    resets_at: datetime
    title: str | None


@dataclass(frozen=True)
class AgentLimits:
    """All windows for one agent at the time they were fetched."""

    agent: QuotaAgent
    fetched_at: datetime
    limits: tuple[Limit, ...]


def _decode(text: str) -> object:
    """Decode JSON as ``object`` so callers must narrow it."""
    return cast("object", json.loads(text))


def _as_dict(value: object) -> dict[object, object] | None:
    if isinstance(value, dict):
        return cast("dict[object, object]", value)
    return None


def _as_list(value: object) -> list[object] | None:
    if isinstance(value, list):
        return cast("list[object]", value)
    return None


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    # json.loads accepts NaN and Infinity; a non-finite number makes the file invalid.
    return number if math.isfinite(number) else None


def _parse_limit(raw: object) -> Limit | None:
    fields = _as_dict(raw)
    if fields is None:
        return None
    label = fields.get("label")
    resets = fields.get("resetsAt")
    title = fields.get("title")
    used = _number(fields.get("percent"))
    if not isinstance(label, str) or not isinstance(resets, str) or used is None:
        return None
    if title is not None and not isinstance(title, str):
        return None
    try:
        resets_at = datetime.fromisoformat(resets)
    except ValueError:
        return None
    if resets_at.tzinfo is None:
        resets_at = resets_at.replace(tzinfo=UTC)
    return Limit(label=label, used=used, resets_at=resets_at, title=title)


def _parse_entitlement_limit(fields: dict[object, object]) -> Limit | None:
    """Synthesize a monthly allowance limit from Copilot's cache format (entitlement/used/resetsAt)."""
    entitlement = _number(fields.get("entitlement"))
    used = _number(fields.get("used"))
    resets = fields.get("resetsAt")
    if entitlement is None or entitlement <= 0 or used is None or not isinstance(resets, str):
        return None
    try:
        resets_at = datetime.fromisoformat(resets)
    except ValueError:
        return None
    if resets_at.tzinfo is None:
        resets_at = resets_at.replace(tzinfo=UTC)
    return Limit(label="Monthly allowance", used=used / entitlement, resets_at=resets_at, title=None)


def _parse_file(text: str, agent: QuotaAgent) -> AgentLimits | None:
    fields = _as_dict(_decode(text))
    if fields is None:
        return None
    # Cache files use fetchedAtMs; Omarchy usage state records (~/.local/state/omarchy/agents/usage/<agent>.json)
    # use limitsFetchedAt. Accept either.
    fetched_ms = _number(fields.get("fetchedAtMs"))
    if fetched_ms is None:
        fetched_ms = _number(fields.get("limitsFetchedAt"))
    raw_limits = _as_list(fields.get("limits"))
    if fetched_ms is None or raw_limits is None:
        return None
    if raw_limits:
        parsed = [_parse_limit(item) for item in raw_limits]
        limits = tuple(limit for limit in parsed if limit is not None)
        if not limits or len(limits) != len(parsed):
            return None
    else:
        synthesized = _parse_entitlement_limit(fields)
        if synthesized is None:
            return None
        limits = (synthesized,)
    fetched_at = datetime.fromtimestamp(fetched_ms / 1000, tz=UTC)
    return AgentLimits(agent=agent, fetched_at=fetched_at, limits=limits)


def _load_file(path: Path, agent: QuotaAgent) -> AgentLimits | None:
    try:
        return _parse_file(path.read_text(encoding="utf-8"), agent)
    except (OSError, ValueError, OverflowError):
        return None


def load_limits(cache_dir: Path, agent: QuotaAgent, *, usage_dir: Path | None = None) -> AgentLimits | None:
    """Load the newest valid limits file for ``agent``; None when there is none.

    Omarchy 4.5 collectors write one ``<agent>-limits-<hash>.json`` per signed-in
    account in ``cache_dir``, and the display record ``<agent>.json`` in ``usage_dir``.
    Older collectors wrote ``<agent>-limits.json``. All present files are read and
    the one fetched most recently wins.
    """
    paths = [cache_dir / f"{agent}-limits.json", *sorted(cache_dir.glob(f"{agent}-limits-*.json"))]
    if usage_dir is not None:
        paths.append(usage_dir / f"{agent}.json")
    loaded = [limits for path in paths if (limits := _load_file(path, agent)) is not None]
    return max(loaded, key=lambda limits: limits.fetched_at, default=None)
