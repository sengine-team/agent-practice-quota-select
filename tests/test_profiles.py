# Copyright 2026 ntwest
"""Tests for task profiles, strength/effort tables, and launch flags."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from agent_practice_quota_select.cli import DEFAULT_PROFILES
from agent_practice_quota_select.profiles import (
    ModelChoice,
    ProfileError,
    agent_flags,
    load_efforts,
    load_profiles,
    load_strengths,
)

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_quota_select.limits import Agent


def test_flags_per_agent() -> None:
    """Each agent gets its yolo flag first, then its own model flags."""
    assert agent_flags("claude", ModelChoice("claude-sonnet-5-5", None)) == [
        "--dangerously-skip-permissions",
        "--model",
        "claude-sonnet-5-5",
    ]
    assert agent_flags("codex", ModelChoice("gpt-6.1-sol", "low")) == [
        "--yolo",
        "-m",
        "gpt-6.1-sol",
        "-c",
        "model_reasoning_effort=low",
    ]
    assert agent_flags("grok", ModelChoice("grok-4.7", None)) == ["--always-approve", "-m", "grok-4.7"]
    assert agent_flags("codex", ModelChoice(None, None)) == ["--yolo"]


def test_agent_flags_for_agy_effort_and_permissions() -> None:
    """agent_flags emits --model, --effort, and non-yolo permission flags cleanly."""
    assert agent_flags("agy", ModelChoice("gemini-4-neon-medium", "low")) == [
        "--dangerously-skip-permissions",
        "--model",
        "gemini-4-neon-medium",
        "--effort",
        "low",
    ]
    assert agent_flags("claude", ModelChoice("claude-sonnet-5-5", "high"), permissions="plan") == [
        "--permission-mode",
        "plan",
        "--model",
        "claude-sonnet-5-5",
        "--effort",
        "high",
    ]
    assert agent_flags("codex", ModelChoice(None, None), permissions="auto") == [
        "-s",
        "workspace-write",
        "-a",
        "on-request",
    ]
    assert agent_flags("grok", ModelChoice(None, None), permissions="default") == []


def test_own_folder_flags_trust_only_the_launch_folder() -> None:
    """A task in its own launch folder adds Grok's --trust and Codex's hook-trust bypass, and nothing for Claude."""
    grok = agent_flags("grok", ModelChoice("grok-4.7", None), own_folder=True)
    assert grok == ["--always-approve", "--trust", "-m", "grok-4.7"]
    codex = agent_flags("codex", ModelChoice(None, None), own_folder=True)
    assert codex == ["--yolo", "--dangerously-bypass-hook-trust"]
    assert agent_flags("claude", ModelChoice(None, None), own_folder=True) == ["--dangerously-skip-permissions"]


def test_shipped_profiles_load() -> None:
    """The bundled profiles.toml loads default tasks, strengths, and efforts."""
    tasks = load_profiles(DEFAULT_PROFILES)
    for expected in ("oversee", "build", "investigate", "review", "notification", "knowledge-review"):
        assert expected in tasks
        assert tasks[expected].agents == ("claude", "codex", "grok", "agy")
    knowledge = tasks["knowledge-review"]
    assert knowledge.models["claude"] == ModelChoice("claude-opus-5-5", None)
    assert knowledge.models["codex"] == ModelChoice("gpt-6.2-sol", "medium")
    assert knowledge.models["agy"] == ModelChoice("gemini-4-neon-high", None)

    strengths = load_strengths(DEFAULT_PROFILES)
    assert strengths["frontier"]["codex"] == "gpt-6.3-astra"
    assert strengths["balanced"]["agy"] == "gemini-4-neon-medium"

    efforts = load_efforts(DEFAULT_PROFILES)
    assert efforts["high"]["claude"] == "high"
    assert efforts["xhigh"]["codex"] == "xhigh"


def test_cwd_and_launch_dir_cwd_conflict(tmp_path: Path) -> None:
    """A task may name a cwd or start in its launch folder, not both."""
    path = tmp_path / "profiles.toml"
    path.write_text('[tasks.t]\nagents = ["claude"]\ncwd = "."\nlaunch_dir_cwd = true\n', encoding="utf-8")
    with pytest.raises(ProfileError, match="not both"):
        load_profiles(path)


def test_unknown_agent_rejected(tmp_path: Path) -> None:
    """An agent name outside claude, codex, grok and agy is an error."""
    path = tmp_path / "p.toml"
    path.write_text('[tasks.x]\nagents = ["gemini"]\n', encoding="utf-8")
    with pytest.raises(ProfileError):
        load_profiles(path)


def test_unknown_model_agent_rejected(tmp_path: Path) -> None:
    """A models entry for an unknown agent is an error."""
    path = tmp_path / "p.toml"
    path.write_text('[tasks.x]\nagents = ["claude"]\nmodels.gemini = { model = "m" }\n', encoding="utf-8")
    with pytest.raises(ProfileError):
        load_profiles(path)


def test_missing_file_rejected(tmp_path: Path) -> None:
    """A missing profiles file raises ProfileError."""
    with pytest.raises(ProfileError):
        load_profiles(tmp_path / "nope.toml")


def test_sandbox_false_on_one_agent(tmp_path: Path) -> None:
    """A per-agent sandbox flag is read."""
    path = tmp_path / "p.toml"
    path.write_text(
        '[tasks.x]\nagents = ["codex"]\nsandbox = true\nmodels.codex = { model = "m", sandbox = false }\n',
        encoding="utf-8",
    )
    agent: Agent = "codex"
    assert load_profiles(path)["x"].models[agent].sandbox is False
