# Copyright 2026 ntwest
"""Read the usage limit files the collectors write."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, Protocol, cast, get_args

# QuotaAgent includes copilot. SelectableAgent and Agent are the task profiles.
QuotaAgent = Literal["claude", "codex", "grok", "agy", "copilot"]
QUOTA_AGENTS: tuple[QuotaAgent, ...] = get_args(QuotaAgent)

SelectableAgent = Literal["claude", "codex", "grok", "agy"]
SELECTABLE_AGENTS: tuple[SelectableAgent, ...] = get_args(SelectableAgent)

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
    return DefaultUsageDirs(base / ".cache/omarchy/agent-usage", base / ".local/state/omarchy/agents/usage")


def as_quota_agent(value: object) -> QuotaAgent | None:
    """Return ``value`` narrowed to ``QuotaAgent``, or None when not quota-capable."""
    return next((agent for agent in QUOTA_AGENTS if value == agent), None)


def as_selectable_agent(value: object) -> SelectableAgent | None:
    """Return ``value`` narrowed to ``SelectableAgent``, or None when not selectable."""
    return next((agent for agent in SELECTABLE_AGENTS if value == agent), None)


@dataclass(frozen=True)
class Limit:
    """One usage window; ``used`` is a 0-1 fraction."""

    label: str
    used: float
    resets_at: datetime
    title: str | None


@dataclass(frozen=True)
class ResetCredits:
    """Free weekly resets: each one restores the weekly window to 0% used."""

    available: int
    expires_at: datetime | None


@dataclass(frozen=True)
class AgentLimits:
    """All windows for one agent at the time they were fetched."""

    agent: QuotaAgent
    fetched_at: datetime
    limits: tuple[Limit, ...]
    reset_credits: ResetCredits | None = None


def _as_dict(value: object) -> dict[object, object] | None:
    return cast("dict[object, object]", value) if isinstance(value, dict) else None


def _as_list(value: object) -> list[object] | None:
    return cast("list[object]", value) if isinstance(value, list) else None


def _parse_ts(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _parse_limit(raw: object) -> Limit | None:
    fields = _as_dict(raw) or {}
    label, title = fields.get("label"), fields.get("title")
    used, resets_at = _number(fields.get("percent")), _parse_ts(fields.get("resetsAt"))
    if not isinstance(label, str) or resets_at is None or used is None:
        return None
    if title is not None and not isinstance(title, str):
        return None
    return Limit(label, used, resets_at, title)


def _parse_entitlement_limit(fields: dict[object, object]) -> Limit | None:
    ent = _number(fields.get("entitlement"))
    used, resets_at = _number(fields.get("used")), _parse_ts(fields.get("resetsAt"))
    if ent is None or ent <= 0 or used is None or resets_at is None:
        return None
    return Limit("Monthly allowance", used / ent, resets_at, None)


_MAX_EXACT_COUNT = 2**53 - 1


def _parse_reset_credits(raw: object) -> ResetCredits | None:
    fields = _as_dict(raw) or {}
    available = fields.get("available")
    if isinstance(available, bool) or not isinstance(available, (int, float)):
        return None
    if not 1 <= available <= _MAX_EXACT_COUNT or not available.is_integer():
        return None
    expires_at = _parse_ts(fields.get("nextExpiresAt"))
    if expires_at is None and fields.get("nextExpiresAt", "") != "":
        return None
    return ResetCredits(int(available), expires_at)


def _parse_file(text: str, agent: QuotaAgent) -> AgentLimits | None:
    fields = _as_dict(cast("object", json.loads(text)))
    if fields is None:
        return None
    fetched_ms = _number(fields.get("fetchedAtMs"))
    fetched_ms = _number(fields.get("limitsFetchedAt")) if fetched_ms is None else fetched_ms
    raw_limits = _as_list(fields.get("limits"))
    if fetched_ms is None or raw_limits is None:
        return None
    if raw_limits:
        parsed = [_parse_limit(item) for item in raw_limits]
        limits = tuple(limit for limit in parsed if limit is not None)
        if not limits or len(limits) != len(parsed):
            return None
    else:
        synth = _parse_entitlement_limit(fields)
        if synth is None:
            return None
        limits = (synth,)
    reset_credits = _parse_reset_credits(fields.get("resetCredits")) if agent == "codex" else None
    return AgentLimits(agent, datetime.fromtimestamp(fetched_ms / 1000, tz=UTC), limits, reset_credits)


def _load_file(path: Path, agent: QuotaAgent) -> AgentLimits | None:
    try:
        return _parse_file(path.read_text(encoding="utf-8"), agent)
    except (OSError, ValueError, OverflowError):
        return None


def load_limits(cache_dir: Path, agent: QuotaAgent, *, usage_dir: Path | None = None) -> AgentLimits | None:
    """Load the newest valid limits file for ``agent``, or None when none exist."""
    paths = [cache_dir / f"{agent}-limits.json", *sorted(cache_dir.glob(f"{agent}-limits-*.json"))]
    if usage_dir is not None:
        paths.append(usage_dir / f"{agent}.json")
    loaded = [limits for path in paths if (limits := _load_file(path, agent)) is not None]
    return max(loaded, key=lambda limits: limits.fetched_at, default=None)
