# Copyright 2026 ntwest
"""Score each agent by how much quota is about to expire."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    from agent_practice_quota_select.limits import AgentLimits, Limit, QuotaAgent

STALE_AFTER = timedelta(minutes=30)
SHORT_WINDOW = timedelta(hours=24)
SHORT_WINDOW_MAX_USED = 0.9
WEEKLY_LABELS = ("Weekly (7-day)", "Weekly", "Monthly allowance")
# Primary quota windows: Claude/Grok omit title (None), while agy emits "Weekly" and "Session".
# Model-specific or 3P sub-limits ("Fable Weekly", "Claude/GPT Weekly", etc.) use other titles and are ignored.
PRIMARY_WEEKLY_TITLES: tuple[str | None, ...] = (None, "Weekly")
PRIMARY_SESSION_TITLES: tuple[str | None, ...] = (None, "Session")


@dataclass(frozen=True)
class Score:
    """Result for one agent; ``skipped`` holds the reason when it is not eligible."""

    agent: QuotaAgent
    left_pct: float | None
    hours: float | None
    value: float | None
    skipped: str | None
    resets_at: datetime | None = None


def _skip(
    agent: QuotaAgent,
    reason: str,
    left_pct: float | None = None,
    hours: float | None = None,
    resets_at: datetime | None = None,
) -> Score:
    return Score(agent=agent, left_pct=left_pct, hours=hours, value=None, skipped=reason, resets_at=resets_at)


def _weekly(limits: AgentLimits) -> Limit | None:
    for limit in limits.limits:
        if limit.title in PRIMARY_WEEKLY_TITLES and limit.label in WEEKLY_LABELS:
            return limit
    return None


def _short_window_reason(limits: AgentLimits, weekly: Limit, now: datetime) -> str | None:
    for limit in limits.limits:
        if limit.title not in PRIMARY_SESSION_TITLES or limit is weekly or limit.label in WEEKLY_LABELS:
            continue
        if limit.resets_at < now:
            return "stale"
        if limit.resets_at - now < SHORT_WINDOW and limit.used >= SHORT_WINDOW_MAX_USED:
            return f"short window {limit.label} {limit.used * 100:.0f}% used"
    return None


def score_agent(limits: AgentLimits | None, agent: QuotaAgent, now: datetime, min_left_pct: float) -> Score:
    """Score ``agent``: percent left divided by hours to reset, at least one hour."""
    if limits is None:
        return _skip(agent, "no limits")
    weekly = _weekly(limits)
    if now - limits.fetched_at > STALE_AFTER or (weekly is not None and weekly.resets_at < now):
        return _skip(agent, "stale")
    if weekly is None:
        return _skip(agent, "no weekly limit")
    left_pct = (1.0 - weekly.used) * 100.0
    hours = max((weekly.resets_at - now).total_seconds() / 3600.0, 1.0)
    if left_pct < min_left_pct:
        return _skip(agent, f"below {min_left_pct:g}% left", left_pct, hours, weekly.resets_at)
    reason = _short_window_reason(limits, weekly, now)
    if reason is not None:
        return _skip(agent, reason, left_pct, hours, weekly.resets_at)
    return Score(
        agent=agent,
        left_pct=left_pct,
        hours=hours,
        value=left_pct / hours,
        skipped=None,
        resets_at=weekly.resets_at,
    )


def choose(scores: Sequence[Score]) -> Score | None:
    """Return the unskipped score with the highest value, or None."""
    eligible = [score for score in scores if score.skipped is None and score.value is not None]
    if not eligible:
        return None
    return max(eligible, key=lambda score: score.value or 0.0)
