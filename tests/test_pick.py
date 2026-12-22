# Copyright 2026 ntwest
"""Tests for pick_agent when the caller supplies a fallback model, strength tier, or exclusions."""

from __future__ import annotations

import json
from datetime import timedelta
from typing import TYPE_CHECKING, cast

import agent_practice_quota_select as pkg
from agent_practice_quota_select.cli import DEFAULT_PROFILES
from agent_practice_quota_select.limits import DefaultUsageDirs
from agent_practice_quota_select.pick import fallback_chain, pick_agent, pick_override
from agent_practice_quota_select.profiles import (
    EffortMap,
    ModelChoice,
    StrengthMap,
    Task,
    load_efforts,
    load_profiles,
    load_strengths,
)
from agent_practice_quota_select.refresh import QuotaOverride
from agent_practice_quota_select.score import Score
from tests.conftest import NOW, Recorder, as_object_dict, fresh_all, score_skips, write_limits

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

    from agent_practice_quota_select.limits import Agent


def test_pick_agent_default_choice_fallback(tmp_path: Path) -> None:
    """pick_agent merges fallback model and effort when the task omits them."""
    fresh_all(tmp_path)
    result = pick_agent(
        _task(),
        DefaultUsageDirs(tmp_path),
        NOW,
        Recorder(),
        default_choice=lambda _a: ModelChoice("claude-opus-5-5", "medium"),
    )
    assert (result["agent"], result["model"], result["effort"]) == ("claude", "claude-opus-5-5", "medium")


def _task(models: dict[Agent, ModelChoice] | None = None, agents: tuple[Agent, ...] = ("claude", "codex")) -> Task:
    return Task("custom", agents, 3.0, models or {}, None, None, sandbox=False)


def _cache_env(monkeypatch: pytest.MonkeyPatch, agent: str, path: Path) -> None:
    monkeypatch.setenv(f"{agent.upper()}_MODELS_CACHE", str(path))


def _slugs(path: Path, slugs: tuple[str, ...]) -> Path:
    path.write_text(json.dumps({"models": [{"slug": slug} for slug in slugs]}), encoding="utf-8")
    return path


def test_strength_upgrades_model_and_effort_reads_the_native_map(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A strength tier uses the newest same-family slug, and effort uses the map's native string."""
    fresh_all(tmp_path)
    _cache_env(monkeypatch, "claude", _slugs(tmp_path / "claude.json", ("claude-opus-5-6", "claude-haiku-5-5")))
    sm = cast("StrengthMap", {"frontier": {"claude": "claude-opus-5-5"}})
    em = cast("EffortMap", {"high": {"claude": "max"}})
    res = pick_agent(
        _task(),
        DefaultUsageDirs(tmp_path),
        NOW,
        Recorder(),
        strength="frontier",
        effort="high",
        strengths=sm,
        efforts=em,
    )
    assert (res["agent"], res["model"], res["effort"]) == ("claude", "claude-opus-5-6", "max")


def test_task_pins_win_over_strength_and_effort(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An explicit task model and effort stay in place when strength and effort are also set."""
    fresh_all(tmp_path)
    _cache_env(monkeypatch, "claude", _slugs(tmp_path / "claude.json", ("claude-opus-5-6",)))
    task = _task({"claude": ModelChoice("claude-sonnet-5-5", "low")})
    res = pick_agent(
        task,
        DefaultUsageDirs(tmp_path),
        NOW,
        Recorder(),
        default_choice=lambda _a: ModelChoice("claude-haiku-5-5", "xhigh"),
        strength="frontier",
        effort="high",
        strengths=cast("StrengthMap", {"frontier": {"claude": "claude-opus-5-5"}}),
        efforts=cast("EffortMap", {"high": {"claude": "max"}}),
    )
    assert (res["model"], res["effort"]) == ("claude-sonnet-5-5", "low")


def test_tier_model_wins_over_default_choice_and_stale_cache_does_not_downgrade(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The tier fills only unset fields, and an older cache slug does not replace a newer default."""
    fresh_all(tmp_path)
    dirs = DefaultUsageDirs(tmp_path)
    _cache_env(monkeypatch, "claude", _slugs(tmp_path / "newer.json", ("claude-opus-5-6",)))
    upgraded = pick_agent(
        _task(),
        dirs,
        NOW,
        Recorder(),
        default_choice=lambda _a: ModelChoice("claude-haiku-5-5", "low"),
        strength="frontier",
        strengths=cast("StrengthMap", {"frontier": {"claude": "claude-opus-5-5"}}),
    )
    _cache_env(monkeypatch, "claude", _slugs(tmp_path / "stale.json", ("claude-opus-5-5",)))
    kept = pick_agent(
        _task(),
        dirs,
        NOW,
        Recorder(),
        strength="frontier",
        strengths=cast("StrengthMap", {"frontier": {"claude": "claude-opus-5-9"}}),
    )
    _cache_env(monkeypatch, "claude", tmp_path / "missing.json")
    fb = pick_agent(
        _task(),
        dirs,
        NOW,
        Recorder(),
        strength="frontier",
        strengths=cast("StrengthMap", {"frontier": {"claude": "claude-opus-5-5"}}),
    )
    assert (upgraded["model"], upgraded["effort"], kept["model"], fb["model"]) == (
        "claude-opus-5-6",
        "low",
        "claude-opus-5-9",
        "claude-opus-5-5",
    )


def test_override_model_wins_and_task_effort_wins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An override model replaces the model; a task effort stays ahead of --effort."""
    _cache_env(monkeypatch, "agy", tmp_path / "missing.json")
    sm = cast("StrengthMap", {"frontier": {"agy": "gemini-4-neon-high"}})
    pinned = pick_override(
        _task({"agy": ModelChoice("gemini-4-neon-high", "medium")}),
        QuotaOverride("agy", "pinned-model"),
        strength="frontier",
        effort="xhigh",
        strengths=sm,
        efforts=cast("EffortMap", {"xhigh": {"agy": "max"}}),
    )
    filled = pick_override(
        _task({"agy": ModelChoice("gemini-4-neon-high", None)}),
        QuotaOverride("agy", None),
        strength="frontier",
        effort="high",
        strengths=sm,
        efforts=cast("EffortMap", {"high": {"agy": "xhigh"}}),
    )
    assert (pinned["agent"], pinned["model"], pinned["effort"]) == ("agy", "pinned-model", "medium")
    assert (filled["model"], filled["effort"]) == ("gemini-4-neon-high", "xhigh")


def test_shipped_frontier_and_research_agy_are_neon(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Frontier coding and the research task both use Neon for agy."""
    _cache_env(monkeypatch, "agy", tmp_path / "missing.json")
    assert load_strengths(DEFAULT_PROFILES)["frontier"]["agy"] == "gemini-4-neon-high"
    research = load_profiles(DEFAULT_PROFILES)["research"]
    assert research.models["agy"] == ModelChoice("gemini-4-neon-high", None)
    res = pick_override(
        research,
        QuotaOverride("agy", None),
        strength="frontier",
        effort="high",
        strengths=load_strengths(DEFAULT_PROFILES),
        efforts=load_efforts(DEFAULT_PROFILES),
    )
    assert (res["model"], res["effort"]) == ("gemini-4-neon-high", "high")


def test_requested_effort_missing_for_grok_is_not_forced_high(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A requested effort with no grok map entry stays unset instead of becoming high."""
    write_limits(tmp_path, "grok", used=0.1, resets=NOW + timedelta(hours=2), fetched=NOW, label="Weekly")
    _cache_env(monkeypatch, "grok", tmp_path / "missing.json")
    task = _task(agents=("grok",))
    sm = cast("StrengthMap", {"balanced": {"grok": "grok-4.7"}})
    missing = pick_agent(
        task,
        DefaultUsageDirs(tmp_path),
        NOW,
        Recorder(),
        strength="balanced",
        effort="low",
        strengths=sm,
        efforts=cast("EffortMap", {"low": {"claude": "low"}}),
    )
    plain = pick_agent(task, DefaultUsageDirs(tmp_path), NOW, Recorder(), strength="balanced", strengths=sm)
    assert (missing["model"], missing["effort"], plain["effort"]) == ("grok-4.7", None, "high")
    assert plain["flags"] == ["--always-approve", "-m", "grok-4.7", "--reasoning-effort", "high"]


def test_pick_agent_exclude_preserves_tiers_and_skips_collector(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Excluding top agents picks the next-best with strength/effort intact and never refreshes excluded agents."""
    fresh_all(tmp_path)
    (tmp_path / "claude-limits.json").unlink()
    for a in ("claude", "codex", "grok", "agy"):
        _cache_env(monkeypatch, a, tmp_path / f"missing-{a}.json")
    task = _task(agents=("claude", "codex", "grok"))
    sm, em = load_strengths(DEFAULT_PROFILES), load_efforts(DEFAULT_PROFILES)
    run = Recorder()
    res = pick_agent(
        task,
        DefaultUsageDirs(tmp_path),
        NOW,
        run,
        strength="max",
        effort="xhigh",
        strengths=sm,
        efforts=em,
        exclude=("claude",),
    )
    assert run.calls == []
    assert (res["agent"], res["model"], res["effort"]) == ("grok", "grok-4.7", "xhigh")
    assert res["flags"] == ["--always-approve", "-m", "grok-4.7", "--reasoning-effort", "xhigh"]
    assert score_skips(res) == {"claude": "excluded", "codex": None, "grok": None}
    next_res = pick_agent(
        task,
        DefaultUsageDirs(tmp_path),
        NOW,
        Recorder(),
        strength="frontier",
        effort="high",
        strengths=sm,
        efforts=em,
        exclude=("claude", "grok"),
    )
    assert (next_res["agent"], next_res["model"], next_res["effort"]) == ("codex", "gpt-6.3-astra", "high")
    assert score_skips(next_res) == {"claude": "excluded", "codex": None, "grok": "excluded"}
    none_res = pick_agent(task, DefaultUsageDirs(tmp_path), NOW, Recorder(), exclude=("claude", "codex", "grok"))
    assert none_res["agent"] is None
    assert none_res["reason"] == "no agent qualifies: claude: excluded; codex: excluded; grok: excluded"


def test_fallback_chain_orders_eligible_agents_deterministically() -> None:
    """fallback_chain sorts eligible selectable agents by descending score and drops skipped/non-selectable ones."""
    scores = [
        Score("claude", 10.0, 5.0, 2.0, None),
        Score("codex", 90.0, 10.0, 9.0, None),
        Score("grok", 50.0, 10.0, 5.0, None),
        Score("agy", None, None, None, "no limits"),
        Score("copilot", 99.0, 1.0, 99.0, None),
    ]
    assert fallback_chain(scores) == ["codex", "grok", "claude"]


def test_public_exports_keep_the_previous_names() -> None:
    """Deriving ``__all__`` still exports the same public names."""
    names = (
        "AGENTS CLAUDE_DENY_FLAGS COLLECTOR_TIMEOUT_SECONDS COLLECTORS DEFAULT_MIN_LEFT_PCT EFFORTS FALLBACK_UPDATER "
        "MODEL_FLAGS OWN_FOLDER_FLAGS PERMISSIONS PERMISSION_FLAGS PRIMARY_SESSION_TITLES PRIMARY_WEEKLY_TITLES "
        "QUOTA_AGENTS SELECTABLE_AGENTS SHORT_WINDOW SHORT_WINDOW_MAX_USED STALE_AFTER STRENGTHS UPDATER_CMD "
        "WEEKLY_LABELS YOLO_FLAGS Agent AgentLimits DefaultUsageDirs Effort EffortMap Limit ModelChoice Permissions "
        "ProfileError QuotaAgent Score SelectableAgent Strength StrengthMap Task UsageDirs agent_flags as_quota_agent "
        "as_selectable_agent choose default_usage_dirs ensure_fresh load_efforts load_limits load_profiles "
        "load_strengths pick_agent resolve_codex_frontier_model run_collector score_agent score_all"
    )
    assert set(pkg.__all__) == set(names.split())


def test_pick_uses_free_resets_only_before_expiry(tmp_path: Path) -> None:
    """A sub-hour credit wins until it expires; only a file fetched before that is read again."""
    fresh_all(tmp_path)
    path = tmp_path / "codex-limits.json"
    data = as_object_dict(cast("object", json.loads(path.read_text(encoding="utf-8"))))
    for fetched_ago, expires_in, winner, calls in (
        (0, 15, "codex", []),
        (0, 0, "claude", []),
        (5, -10, "claude", []),
        (15, -10, "claude", ["codex"]),
    ):
        data["fetchedAtMs"] = (NOW - timedelta(minutes=fetched_ago)).timestamp() * 1000
        data["resetCredits"] = {"available": 1, "nextExpiresAt": (NOW + timedelta(minutes=expires_in)).isoformat()}
        path.write_text(json.dumps(data), encoding="utf-8")
        run = Recorder()
        result = pick_agent(_task(), DefaultUsageDirs(tmp_path), NOW, run)
        assert (result["agent"], run.calls) == (winner, calls)
        rows = [as_object_dict(row) for row in cast("list[object]", result["scores"])]
        codex = next(row for row in rows if row["agent"] == "codex")
        assert codex.get("reset_credits", 0) == int(expires_in > 0)
