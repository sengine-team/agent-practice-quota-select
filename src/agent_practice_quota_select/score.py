# Copyright 2026 ntwest
"""Score each agent by how much quota is about to expire."""

from __future__ import annotations

from dataclasses import dataclass, replace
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
PRIMARY_WEEKLY_TITLES: tuple[str | None, ...] = (None, "Weekly")
PRIMARY_SESSION_TITLES: tuple[str | None, ...] = (None, "Session")
RESET_CREDIT_MIN_FACTOR = 2.0


@dataclass(frozen=True)
class Score:
    """Result for one agent; ``skipped`` holds the reason when it is not eligible."""

    agent: QuotaAgent
    left_pct: float | None
    hours: float | None
    value: float | None
    skipped: str | None
    resets_at: datetime | None = None
    reset_credits: int = 0
    reset_credits_expire_at: datetime | None = None


def _skip(
    agent: QuotaAgent,
    reason: str,
    left_pct: float | None = None,
    hours: float | None = None,
    resets: datetime | None = None,
) -> Score:
    return Score(agent, left_pct, hours, None, reason, resets)


def _weekly(limits: AgentLimits) -> Limit | None:
    return next(
        (lim for lim in limits.limits if lim.title in PRIMARY_WEEKLY_TITLES and lim.label in WEEKLY_LABELS), None
    )


def _short_window_reason(limits: AgentLimits, weekly: Limit, now: datetime) -> str | None:
    for limit in limits.limits:
        if limit.title not in PRIMARY_SESSION_TITLES or limit is weekly or limit.label in WEEKLY_LABELS:
            continue
        if limit.resets_at < now:
            return "stale"
        if limit.resets_at - now < SHORT_WINDOW and limit.used >= SHORT_WINDOW_MAX_USED:
            return f"short window {limit.label} {limit.used * 100:.0f}% used"
    return None


def _with_reset_credits(score: Score, limits: AgentLimits, now: datetime) -> Score:
    rc = limits.reset_credits if score.agent == limits.agent == "codex" else None
    if rc is None or (rc.expires_at is not None and rc.expires_at <= now):
        return score
    value = score.value
    if value is not None and score.hours is not None:
        credit_hours = score.hours
        if rc.expires_at is not None:
            credit_hours = max((rc.expires_at - now).total_seconds() / 3600.0, 1.0)
        value = max(value + rc.available * 100.0 / credit_hours, value * RESET_CREDIT_MIN_FACTOR)
    return replace(score, value=value, reset_credits=rc.available, reset_credits_expire_at=rc.expires_at)


def _score_windows(limits: AgentLimits, agent: QuotaAgent, now: datetime, min_left_pct: float) -> Score:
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
    return Score(agent, left_pct, hours, left_pct / hours, None, weekly.resets_at)


def score_agent(limits: AgentLimits | None, agent: QuotaAgent, now: datetime, min_left_pct: float) -> Score:
    """Score eligible agents by expiring quota and report available Codex resets."""
    if limits is None:
        return _skip(agent, "no limits")
    return _with_reset_credits(_score_windows(limits, agent, now, min_left_pct), limits, now)


def choose(scores: Sequence[Score]) -> Score | None:
    """Return the unskipped score with the highest value, or None."""
    eligible = [s for s in scores if s.skipped is None and s.value is not None]
    return max(eligible, key=lambda s: s.value or 0.0, default=None)
