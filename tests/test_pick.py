# Copyright 2026 ntwest
"""Tests for pick_agent when the caller supplies a fallback model."""

from __future__ import annotations

from typing import TYPE_CHECKING

from agent_practice_quota_select.limits import DefaultUsageDirs
from agent_practice_quota_select.pick import pick_agent
from agent_practice_quota_select.profiles import ModelChoice, Task
from tests.conftest import NOW, Recorder, fresh_all

if TYPE_CHECKING:
    from pathlib import Path


def test_pick_agent_default_choice_fallback(tmp_path: Path) -> None:
    """pick_agent merges fallback model and effort when the task omits them."""
    fresh_all(tmp_path)
    task = Task(
        name="custom",
        agents=("claude", "codex"),
        min_left_pct=3.0,
        models={},
        prompt=None,
        cwd=None,
        sandbox=False,
    )
    result = pick_agent(
        task,
        DefaultUsageDirs(cache_dir=tmp_path),
        NOW,
        Recorder(),
        default_choice=lambda _agent: ModelChoice("claude-opus-5-5", "medium"),
    )
    assert result["agent"] == "claude"
    assert result["model"] == "claude-opus-5-5"
    assert result["effort"] == "medium"
