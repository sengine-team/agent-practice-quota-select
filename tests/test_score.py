# Copyright 2026 ntwest
"""Tests for scoring agents by expiring quota."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, cast

import pytest

from agent_practice_quota_select.limits import AGENTS, load_limits
from agent_practice_quota_select.score import Score, choose, score_agent
from tests.conftest import write_limits

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from agent_practice_quota_select.limits import Agent

NOW = datetime(2026, 11, 5, 3, 11, tzinfo=UTC)


def _score(tmp_path: Path) -> Score:
    return score_agent(load_limits(tmp_path, "claude"), "claude", NOW, 3.0)


def _write_agy(
    cache_dir: Path,
    *,
    weekly_used: float,
    session_used: float,
    weekly_hours: float,
    extra: Sequence[Mapping[str, object]] = (),
) -> Path:
    session = {
        "label": "5-hour",
        "title": "Session",
        "percent": session_used,
        "resetsAt": (NOW + timedelta(hours=2.0)).isoformat(),
    }
    return write_limits(
        cache_dir,
        "agy",
        used=weekly_used,
        resets=NOW + timedelta(hours=weekly_hours),
        fetched=NOW,
        label="Weekly",
        title="Weekly",
        extra=[session, *extra],
    )


def test_score_matches_design_table(tmp_path: Path) -> None:
    """The three-agent example from the design table."""
    # 4.82h: the design table rounds this to 4.8h; 11 / 4.82 = 2.28
    write_limits(tmp_path, "claude", used=0.89, resets=NOW + timedelta(hours=4.82), fetched=NOW)
    write_limits(tmp_path, "codex", used=0.05, resets=NOW + timedelta(hours=153.9), fetched=NOW)
    write_limits(tmp_path, "grok", used=0.35, resets=NOW + timedelta(hours=91.9), fetched=NOW, label="Weekly")
    scores = [score_agent(load_limits(tmp_path, a), a, NOW, 3.0) for a in ("claude", "codex", "grok")]
    assert [round(s.value or 0, 2) for s in scores] == [2.28, 0.62, 0.71]
    chosen = choose(scores)
    assert chosen is not None
    assert chosen.agent == "claude"


def test_hours_floor_is_one(tmp_path: Path) -> None:
    """Under an hour to reset counts as one hour."""
    write_limits(tmp_path, "claude", used=0.9, resets=NOW + timedelta(hours=0.2), fetched=NOW)
    score = _score(tmp_path)
    assert score.value is not None
    assert round(score.value, 6) == 10.0
    assert score.hours == 1.0


def test_below_min_left_is_skipped(tmp_path: Path) -> None:
    """Under the minimum percent left the agent is skipped."""
    write_limits(tmp_path, "claude", used=0.98, resets=NOW + timedelta(hours=50), fetched=NOW)
    score = _score(tmp_path)
    assert score.skipped == "below 3% left"
    assert score.value is None


def test_titled_limit_ignored(tmp_path: Path) -> None:
    """A model-specific limit does not change the score."""
    resets = NOW + timedelta(hours=50)
    write_limits(tmp_path, "claude", used=0.5, resets=resets, fetched=NOW)
    base = _score(tmp_path)
    extra = [{"label": "Fable Weekly", "title": "Fable Weekly", "percent": 0.99, "resetsAt": resets.isoformat()}]
    write_limits(tmp_path, "claude", used=0.5, resets=resets, fetched=NOW, extra=extra)
    assert _score(tmp_path) == base


def test_short_window_90_used_skips(tmp_path: Path) -> None:
    """A nearly used 5-hour window skips the agent."""
    resets = NOW + timedelta(hours=50)
    extra = [{"label": "5-hour", "percent": 0.9, "resetsAt": (NOW + timedelta(hours=2)).isoformat()}]
    write_limits(tmp_path, "claude", used=0.1, resets=resets, fetched=NOW, extra=extra)
    assert _score(tmp_path).skipped == "short window 5-hour 90% used"


def test_agy_cache_limits_score_with_weekly_and_session_titles(tmp_path: Path) -> None:
    """Agy's primary Weekly and Session limits have explicit titles and score normally."""
    _write_agy(tmp_path, weekly_used=0.10, session_used=0.05, weekly_hours=10.0)
    loaded = load_limits(tmp_path, "agy")
    assert loaded is not None
    score = score_agent(loaded, "agy", NOW, 3.0)
    assert score.skipped is None
    assert (score.left_pct, score.hours, score.value) == (pytest.approx(90.0), pytest.approx(10.0), pytest.approx(9.0))
    assert score.resets_at == NOW + timedelta(hours=10.0)


def test_agy_short_window_90_percent_skips(tmp_path: Path) -> None:
    """Agy's 5-hour Session window >= 90% used disqualifies agy."""
    _write_agy(tmp_path, weekly_used=0.10, session_used=0.92, weekly_hours=10.0)
    score = score_agent(load_limits(tmp_path, "agy"), "agy", NOW, 3.0)
    assert score.value is None
    assert score.skipped is not None
    assert "short window" in score.skipped


def test_agy_ignores_3p_sublimits(tmp_path: Path) -> None:
    """Agy's Claude/GPT 3P sub-limits do not count as primary Weekly or Session windows."""
    extra: list[dict[str, object]] = [
        {
            "label": "Claude/GPT Session",
            "title": "Claude/GPT Session",
            "percent": 0.99,
            "resetsAt": (NOW + timedelta(hours=1.0)).isoformat(),
        },
        {
            "label": "Claude/GPT Weekly",
            "title": "Claude/GPT Weekly",
            "percent": 0.99,
            "resetsAt": (NOW + timedelta(hours=12.0)).isoformat(),
        },
    ]
    _write_agy(tmp_path, weekly_used=0.20, session_used=0.10, weekly_hours=20.0, extra=extra)
    score = score_agent(load_limits(tmp_path, "agy"), "agy", NOW, 3.0)
    assert score.skipped is None
    assert score.left_pct == pytest.approx(80.0)


def test_stale_file_marked(tmp_path: Path) -> None:
    """A file fetched over 30 minutes ago is stale."""
    write_limits(tmp_path, "claude", used=0.1, resets=NOW + timedelta(hours=50), fetched=NOW - timedelta(minutes=31))
    assert _score(tmp_path).skipped == "stale"


def test_past_reset_marked_stale(tmp_path: Path) -> None:
    """A reset time in the past is stale."""
    write_limits(tmp_path, "claude", used=0.1, resets=NOW - timedelta(hours=1), fetched=NOW)
    assert _score(tmp_path).skipped == "stale"


def test_no_weekly_limit(tmp_path: Path) -> None:
    """Without an untitled weekly entry the agent is skipped."""
    write_limits(tmp_path, "claude", used=0.1, resets=NOW + timedelta(hours=50), fetched=NOW, label="5-hour")
    assert _score(tmp_path).skipped == "no weekly limit"


def test_corrupt_file_skipped(tmp_path: Path) -> None:
    """A corrupt file loads as None and scores as no limits."""
    (tmp_path / "claude-limits.json").write_text("{", encoding="utf-8")
    assert load_limits(tmp_path, "claude") is None
    assert _score(tmp_path).skipped == "no limits"


def test_choose_none_when_all_skipped() -> None:
    """With every agent skipped nothing is chosen."""
    skipped = [Score(a, None, None, None, "no limits") for a in AGENTS]
    assert choose(skipped) is None


def _write_credits(
    cache_dir: Path,
    reset_credits: Mapping[str, object] | None,
    *,
    used: float = 0.5,
    agent: Agent = "codex",
    extra: Sequence[Mapping[str, object]] = (),
) -> None:
    path = write_limits(cache_dir, agent, used=used, resets=NOW + timedelta(hours=100.0), fetched=NOW, extra=extra)
    data = cast("dict[str, object]", json.loads(path.read_text(encoding="utf-8")))
    if reset_credits is not None:
        data["resetCredits"] = reset_credits
    path.write_text(json.dumps(data), encoding="utf-8")


def _codex(tmp_path: Path) -> Score:
    return score_agent(load_limits(tmp_path, "codex"), "codex", NOW, 3.0)


def _expiry(hours: float) -> str:
    return (NOW + timedelta(hours=hours)).isoformat()


# The same table is in the tests of agent-quota and agent-practice-quota-select, so both score alike.
# Columns: hours to the weekly reset, the collector's record, the score with 50% left, usable resets.
RESET_CASES: list[tuple[float, object, float, int]] = [
    (100, None, 0.5, 0),
    (100, {"available": 1, "nextExpiresAt": _expiry(10)}, 10.5, 1),
    (100, {"available": 1, "nextExpiresAt": _expiry(100)}, 1.5, 1),
    (100, {"available": 1, "nextExpiresAt": _expiry(10_000)}, 1.0, 1),
    (100, {"available": 1, "nextExpiresAt": _expiry(0.25)}, 100.5, 1),
    (100, {"available": 1, "nextExpiresAt": _expiry(0)}, 0.5, 0),
    (100, {"available": 1, "nextExpiresAt": _expiry(-1)}, 0.5, 0),
    (100, {"available": 1, "nextExpiresAt": ""}, 1.5, 1),
    (100, {"available": 1}, 1.5, 1),
    (0.2, {"available": 1, "nextExpiresAt": ""}, 150.0, 1),
    (100, {"available": 2, "nextExpiresAt": _expiry(10)}, 20.5, 2),
    (100, {"available": 3, "nextExpiresAt": _expiry(10_000)}, 1.0, 3),
    (100, {"available": 3, "nextExpiresAt": _expiry(-1)}, 0.5, 0),
    (100, {"available": 2, "nextExpiresAt": ""}, 2.5, 2),
    (100, {"available": 1, "nextExpiresAt": "2026-11-05T13:11:00"}, 10.5, 1),
    *((100.0, {"available": 1, "nextExpiresAt": bad}, 0.5, 0) for bad in ("invalid", None, 3)),
    *((100.0, {"available": bad}, 0.5, 0) for bad in (0, True, 1.25, 2**53, 10**308, 10**400)),
    (100, {"x": 1}, 0.5, 0),
]


@pytest.mark.parametrize(("weekly_hours", "record", "score", "resets"), RESET_CASES)
def test_reset_credit_table(tmp_path: Path, weekly_hours: float, record: object, score: float, resets: int) -> None:
    """Every usable reset raises the score as the table says, and an unusable one leaves it alone."""
    path = write_limits(tmp_path, "codex", used=0.5, resets=NOW + timedelta(hours=weekly_hours), fetched=NOW)
    data = cast("dict[str, object]", json.loads(path.read_text(encoding="utf-8")))
    path.write_text(json.dumps({**data, "resetCredits": record}), encoding="utf-8")
    s = score_agent(load_limits(tmp_path, "codex"), "codex", NOW, 3.0)
    assert (s.value, s.reset_credits) == (score, resets)


@pytest.mark.parametrize(
    ("used", "session_used", "reason"),
    [(0.99, 0.1, "below 3% left"), (0.5, 0.9, "short window 5-hour 90% used")],
)
def test_free_reset_is_reported_without_bypassing_skip(
    tmp_path: Path, used: float, session_used: float, reason: str
) -> None:
    """Available resets remain visible when either quota gate skips Codex."""
    expires = NOW + timedelta(hours=10)
    session = {"label": "5-hour", "percent": session_used, "resetsAt": expires.isoformat()}
    _write_credits(tmp_path, {"available": 1, "nextExpiresAt": expires.isoformat()}, used=used, extra=[session])
    s = _codex(tmp_path)
    assert (s.skipped, s.value, s.reset_credits, s.reset_credits_expire_at) == (reason, None, 1, expires)


def test_free_resets_are_ignored_for_other_providers(tmp_path: Path) -> None:
    """A non-Codex cache cannot supply free reset credits."""
    _write_credits(tmp_path, {"available": 1}, agent="claude")
    limits = load_limits(tmp_path, "claude")
    assert limits is not None
    assert limits.reset_credits is None
    assert _score(tmp_path).value == 0.5
