# Copyright 2026 ntwest
"""Tests for task profiles, strength/effort tables, and launch flags."""

from __future__ import annotations

import json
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
    resolve_codex_frontier_model,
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


def _frontier_profiles(directory: Path, codex_model: str) -> Path:
    path = directory / "profiles.toml"
    path.write_text(f'[strength.frontier]\ncodex = "{codex_model}"\n', encoding="utf-8")
    return path


def _models_cache(directory: Path, slugs: tuple[str, ...]) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "models_cache.json"
    path.write_text(json.dumps({"models": [{"slug": slug} for slug in slugs]}), encoding="utf-8")
    return path


def test_codex_frontier_uses_highest_astra_in_cache(tmp_path: Path) -> None:
    """A cache listing gpt-6, gpt-6.2 and gpt-6.3 astra selects gpt-6.3-astra."""
    profiles = _frontier_profiles(tmp_path, "gpt-6.0-astra")
    cache = _models_cache(
        tmp_path / "cache",
        ("gpt-6-astra", "gpt-6.2-sol", "gpt-6.9-astra-preview", "gpt-6.2-astra", "gpt-6.3-astra"),
    )
    assert resolve_codex_frontier_model(profiles, cache_path=cache) == "gpt-6.3-astra"


def test_stale_cache_does_not_downgrade_profiles_default(tmp_path: Path) -> None:
    """A cache that only lists gpt-6.2-astra keeps a newer profiles.toml default of gpt-6.3-astra."""
    profiles = _frontier_profiles(tmp_path, "gpt-6.3-astra")
    cache = _models_cache(tmp_path / "cache", ("gpt-6.2-astra", "gpt-6.2-sol"))
    assert resolve_codex_frontier_model(profiles, cache_path=cache) == "gpt-6.3-astra"


def test_astra_versions_sort_as_numeric_tuples(tmp_path: Path) -> None:
    """gpt-6.10-astra outranks gpt-6.9-astra, and gpt-6.2-astra outranks gpt-6-astra."""
    profiles = _frontier_profiles(tmp_path, "gpt-6.9-astra")
    cache = _models_cache(tmp_path / "cache", ("gpt-6.9-astra", "gpt-6-astra", "gpt-6.10-astra", "gpt-6.2-astra"))
    assert resolve_codex_frontier_model(profiles, cache_path=cache) == "gpt-6.10-astra"


def test_codex_frontier_falls_back_when_cache_is_unusable(tmp_path: Path) -> None:
    """A missing, corrupt, or astra-free cache keeps the profiles.toml frontier model."""
    profiles = _frontier_profiles(tmp_path, "gpt-6.3-astra")
    assert resolve_codex_frontier_model(profiles, cache_path=tmp_path / "missing.json") == "gpt-6.3-astra"
    corrupt = tmp_path / "corrupt.json"
    corrupt.write_text("{", encoding="utf-8")
    assert resolve_codex_frontier_model(profiles, cache_path=corrupt) == "gpt-6.3-astra"
    unreadable = tmp_path / "not-a-file"
    unreadable.mkdir()
    assert resolve_codex_frontier_model(profiles, cache_path=unreadable) == "gpt-6.3-astra"
    no_astra = _models_cache(tmp_path / "other", ("gpt-6.2-sol",))
    assert resolve_codex_frontier_model(profiles, cache_path=no_astra) == "gpt-6.3-astra"
    shipped = resolve_codex_frontier_model(DEFAULT_PROFILES, cache_path=tmp_path / "absent.json")
    assert shipped == "gpt-6.3-astra"


def test_explicit_model_pin_is_not_replaced(tmp_path: Path) -> None:
    """An explicit model pin is returned unchanged, even when the cache has a newer astra slug."""
    cache = _models_cache(tmp_path / "cache", ("gpt-6.4-astra",))
    pinned = resolve_codex_frontier_model(
        tmp_path / "absent.toml",
        cache_path=cache,
        pinned_model="gpt-6.2-sol",
    )
    assert pinned == "gpt-6.2-sol"


def test_models_cache_path_is_overridable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """CODEX_MODELS_CACHE selects the cache, and an explicit path argument wins over that variable."""
    profiles = _frontier_profiles(tmp_path, "gpt-6-astra")
    from_env = _models_cache(tmp_path / "env", ("gpt-6.2-astra",))
    from_arg = _models_cache(tmp_path / "arg", ("gpt-6.3-astra",))
    monkeypatch.setenv("CODEX_MODELS_CACHE", str(from_env))
    assert resolve_codex_frontier_model(profiles) == "gpt-6.2-astra"
    assert resolve_codex_frontier_model(profiles, cache_path=from_arg) == "gpt-6.3-astra"


def test_sandbox_false_on_one_agent(tmp_path: Path) -> None:
    """A per-agent sandbox flag is read."""
    path = tmp_path / "p.toml"
    path.write_text(
        '[tasks.x]\nagents = ["codex"]\nsandbox = true\nmodels.codex = { model = "m", sandbox = false }\n',
        encoding="utf-8",
    )
    agent: Agent = "codex"
    assert load_profiles(path)["x"].models[agent].sandbox is False
