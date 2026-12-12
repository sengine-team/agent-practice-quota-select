# Copyright 2026 ntwest
"""Choose the agent for a task: the one with the most quota about to expire."""

from __future__ import annotations

from typing import TYPE_CHECKING

from agent_practice_quota_select.limits import as_selectable_agent
from agent_practice_quota_select.profiles import ModelChoice, agent_flags, resolve_configured_model
from agent_practice_quota_select.refresh import ensure_fresh, run_collector
from agent_practice_quota_select.score import Score, choose, score_agent

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from datetime import datetime

    from agent_practice_quota_select.limits import Agent, QuotaAgent, SelectableAgent, UsageDirs
    from agent_practice_quota_select.profiles import Effort, EffortMap, Strength, StrengthMap, Task
    from agent_practice_quota_select.refresh import QuotaOverride


def score_all(
    agents: Sequence[QuotaAgent],
    paths: UsageDirs,
    now: datetime,
    min_left_pct: float,
    run: Callable[[QuotaAgent], None],
) -> list[Score]:
    """Score each of ``agents`` from a fresh limit file."""
    return [
        score_agent(ensure_fresh(a, paths.cache_dir, now, run, usage_dir=paths.usage_dir), a, now, min_left_pct)
        for a in agents
    ]


def _score_json(score: Score) -> dict[str, object]:
    return {
        "agent": score.agent,
        "left_pct": score.left_pct,
        "hours": score.hours,
        "value": score.value,
        "skipped": score.skipped,
    }


def _no_agent_reason(scores: Sequence[Score]) -> str:
    return "no agent qualifies: " + "; ".join(f"{s.agent}: {s.skipped}" for s in scores)


def _merge_choice(task_choice: ModelChoice, fallback: ModelChoice | None) -> ModelChoice:
    if fallback is None:
        return task_choice
    return ModelChoice(
        model=task_choice.model if task_choice.model is not None else fallback.model,
        effort=task_choice.effort if task_choice.effort is not None else fallback.effort,
        sandbox=task_choice.sandbox,
    )


def _with_tier(
    agent: SelectableAgent,
    task_choice: ModelChoice,
    fallback: ModelChoice | None,
    strength: Strength | None,
    effort: Effort | None,
    strengths: StrengthMap | None,
    efforts: EffortMap | None,
) -> ModelChoice:
    """Fill unset model and effort from the strength tier; task fields stay pinned."""
    if strength is None and effort is None:
        return _merge_choice(task_choice, fallback)
    configured = None if strength is None or strengths is None else strengths.get(strength, {}).get(agent)
    model = None if configured is None else resolve_configured_model(agent, configured)
    native = None if effort is None or efforts is None else efforts.get(effort, {}).get(agent)
    tier = ModelChoice(model, native)
    base = tier if fallback is None else _merge_choice(tier, fallback)
    return _merge_choice(task_choice, base)


def _pick_result(
    task: Task,
    agent: SelectableAgent,
    choice: ModelChoice,
    scores: list[object],
    reason: str,
    *,
    effort_requested: bool = False,
) -> dict[str, object]:
    if agent == "grok" and choice.model == "grok-4.7" and choice.effort is None and not effort_requested:
        choice = ModelChoice(choice.model, "high", choice.sandbox)
    return {
        "agent": agent,
        "kind": agent,
        "flags": agent_flags(agent, choice, own_folder=task.launch_dir_cwd),
        "model": choice.model,
        "effort": choice.effort,
        "task": task.name,
        "cwd": str(task.cwd) if task.cwd is not None else None,
        "prompt": str(task.prompt) if task.prompt is not None else None,
        "sandbox": task.sandbox and choice.sandbox,
        "scores": scores,
        "reason": reason,
    }


def pick_override(
    task: Task,
    override: QuotaOverride,
    *,
    strength: Strength | None = None,
    effort: Effort | None = None,
    strengths: StrengthMap | None = None,
    efforts: EffortMap | None = None,
) -> dict[str, object]:
    """Apply an active override while retaining the task's launch settings."""
    task_choice = task.models.get(override.agent, ModelChoice(None, None))
    choice = _with_tier(override.agent, task_choice, None, strength, effort, strengths, efforts)
    if override.model is not None:
        choice = ModelChoice(override.model, choice.effort, choice.sandbox)
    return _pick_result(task, override.agent, choice, [], override.reason, effort_requested=effort is not None)


def pick_agent(
    task: Task,
    paths: UsageDirs,
    now: datetime,
    run: Callable[[QuotaAgent], None] = run_collector,
    *,
    default_choice: Callable[[Agent], ModelChoice] | None = None,
    strength: Strength | None = None,
    effort: Effort | None = None,
    strengths: StrengthMap | None = None,
    efforts: EffortMap | None = None,
) -> dict[str, object]:
    """Choose an agent for ``task`` and return the pick JSON object; ``agent`` is None when none qualifies."""
    scores = score_all(task.agents, paths, now, task.min_left_pct, run)
    chosen = choose(scores)
    score_rows: list[object] = [_score_json(s) for s in scores]
    chosen_agent = as_selectable_agent(chosen.agent) if chosen is not None else None
    if chosen is None or chosen_agent is None:
        return {"agent": None, "scores": score_rows, "reason": _no_agent_reason(scores)}
    task_choice = task.models.get(chosen_agent, ModelChoice(None, None))
    fallback = default_choice(chosen_agent) if default_choice is not None else None
    choice = _with_tier(chosen_agent, task_choice, fallback, strength, effort, strengths, efforts)
    reason = (
        f"{chosen.agent}: {chosen.left_pct or 0.0:.0f}% left, "
        f"{chosen.hours or 0.0:.1f}h to reset, score {chosen.value or 0.0:.2f}"
    )
    return _pick_result(task, chosen_agent, choice, score_rows, reason, effort_requested=effort is not None)
