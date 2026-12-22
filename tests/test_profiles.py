# Copyright 2026 ntwest
"""Tests for task profiles, strength/effort tables, and launch flags."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from agent_practice_quota_select import profiles as prof
from agent_practice_quota_select.cli import DEFAULT_PROFILES
from agent_practice_quota_select.profiles import ModelChoice, ProfileError, agent_flags

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_quota_select.limits import Agent


@pytest.mark.parametrize(
    ("agent", "model", "effort", "perms", "expected"),
    [
        (
            "claude",
            "claude-sonnet-5-5",
            None,
            "yolo",
            ["--dangerously-skip-permissions", "--model", "claude-sonnet-5-5"],
        ),
        ("codex", "gpt-6.1-sol", "low", "yolo", ["--yolo", "-m", "gpt-6.1-sol", "-c", "model_reasoning_effort=low"]),
        ("codex", None, None, "yolo", ["--yolo"]),
        ("grok", "grok-4.7", None, "yolo", ["--always-approve", "-m", "grok-4.7"]),
        ("grok", "grok-4.7", "high", "yolo", ["--always-approve", "-m", "grok-4.7", "--reasoning-effort", "high"]),
        ("grok", "grok-4.7", "xhigh", "yolo", ["--always-approve", "-m", "grok-4.7", "--reasoning-effort", "xhigh"]),
        (
            "agy",
            "gemini-4-neon-medium",
            "low",
            "yolo",
            ["--dangerously-skip-permissions", "--model", "gemini-4-neon-medium", "--effort", "low"],
        ),
        (
            "claude",
            "claude-sonnet-5-5",
            "high",
            "plan",
            ["--permission-mode", "plan", "--model", "claude-sonnet-5-5", "--effort", "high"],
        ),
        ("codex", None, None, "auto", ["-s", "workspace-write", "-a", "on-request"]),
        ("grok", None, None, "default", []),
    ],
)
def test_flags_per_agent(
    agent: Agent, model: str | None, effort: str | None, perms: prof.Permissions, expected: list[str]
) -> None:
    """Each agent emits its permission, model, and unified native effort flags."""
    assert agent_flags(agent, ModelChoice(model, effort), permissions=perms) == expected
    assert prof.EFFORT_FLAGS["grok"] == "--reasoning-effort"


def test_own_folder_flags_trust_only_the_launch_folder() -> None:
    """A task in its own launch folder adds Grok's --trust and Codex's hook-trust bypass, and nothing for Claude."""
    grok = agent_flags("grok", ModelChoice("grok-4.7", None), own_folder=True)
    assert grok == ["--always-approve", "--trust", "-m", "grok-4.7"]
    codex = agent_flags("codex", ModelChoice(None, None), own_folder=True)
    assert codex == ["--yolo", "--dangerously-bypass-hook-trust"]
    assert agent_flags("claude", ModelChoice(None, None), own_folder=True) == ["--dangerously-skip-permissions"]


def test_shipped_profiles_load() -> None:
    """The bundled profiles.toml loads default tasks, strengths, and efforts."""
    tasks = prof.load_profiles(DEFAULT_PROFILES)
    for expected in ("oversee", "build", "investigate", "review", "notification", "knowledge-review", "research"):
        assert tasks[expected].min_left_pct == (2 if expected == "oversee" else 3)
        assert tasks[expected].agents == ("claude", "codex", "grok", "agy")
        assert (choice := tasks[expected].models.get("grok")) is None or choice.model == "grok-4.7"
    knowledge = tasks["knowledge-review"]
    assert knowledge.models["claude"] == ModelChoice("claude-opus-5-5", None)
    assert knowledge.models["codex"] == ModelChoice("gpt-6.2-sol", "medium")
    assert knowledge.models["grok"] == ModelChoice("grok-4.7", None)
    assert knowledge.models["agy"] == ModelChoice("gemini-4-neon-high", None)
    assert tasks["build"].models["grok"] == ModelChoice("grok-4.7", None)

    strengths = prof.load_strengths(DEFAULT_PROFILES)
    assert (strengths["frontier"]["codex"], strengths["balanced"]["agy"]) == ("gpt-6.3-astra", "gemini-4-neon-medium")
    assert {strengths[tier]["grok"] for tier in prof.STRENGTHS} == {"grok-4.7"}

    efforts = prof.load_efforts(DEFAULT_PROFILES)
    assert (efforts["high"]["claude"], efforts["xhigh"]["codex"]) == ("high", "xhigh")


@pytest.mark.parametrize(
    "content",
    [
        '[tasks.t]\nagents = ["claude"]\ncwd = "."\nlaunch_dir_cwd = true\n',
        '[tasks.x]\nagents = ["gemini"]\n',
        '[tasks.x]\nagents = ["claude"]\nmodels.gemini = { model = "m" }\n',
    ],
)
def test_invalid_profile_rejected(tmp_path: Path, content: str) -> None:
    """Conflicting cwd flags or unknown agent names raise ProfileError."""
    path = tmp_path / "p.toml"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ProfileError):
        prof.load_profiles(path)


def test_missing_file_rejected(tmp_path: Path) -> None:
    """A missing profiles file raises ProfileError."""
    with pytest.raises(ProfileError):
        prof.load_profiles(tmp_path / "nope.toml")


def _models_cache(directory: Path, slugs: tuple[str, ...], *, as_dict: bool = False) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    models = {slug: {"present": "1"} for slug in slugs} if as_dict else [{"slug": slug} for slug in slugs]
    path = directory / "models_cache.json"
    path.write_text(json.dumps({"models": models}), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("agent", "configured", "slugs", "expected"),
    [
        ("codex", "gpt-6.2-sol", ("gpt-6.3-astra", "gpt-6.3-sol", "gpt-6.9-sol-preview"), "gpt-6.3-sol"),
        ("codex", "gpt-6.3-astra", ("gpt-6.2-astra", "gpt-6.2-sol"), "gpt-6.3-astra"),
        ("codex", "gpt-6.9-luna", ("gpt-6.10-luna", "gpt-6.9-luna"), "gpt-6.10-luna"),
        ("claude", "claude-sonnet-5-5", ("claude-opus-5-9", "claude-sonnet-5-6"), "claude-sonnet-5-6"),
        ("claude", "claude-opus-5-5", ("claude-opus-5-4",), "claude-opus-5-5"),
        ("claude", "claude-haiku-5-9", ("claude-haiku-5-10", "claude-haiku-5-9"), "claude-haiku-5-10"),
        ("agy", "gemini-4-neon-medium", ("gemini-4.5-neon-medium", "gemini-5-carbon-high"), "gemini-4.5-neon-medium"),
        ("agy", "gemini-4-carbon-high", ("gemini-3-carbon-high", "gemini-5-flash"), "gemini-4-carbon-high"),
        ("grok", "grok-4.7", ("grok-4.6", "grok-4.8", "grok-4.8-build-fast", "gpt-6.3-astra"), "grok-4.8"),
        ("grok", "grok-4.7", ("grok-4.6", "grok-4.7-build-fast", "grok-4.8-build-fast"), "grok-4.7"),
    ],
)
def test_same_family_rank(tmp_path: Path, agent: str, configured: str, slugs: tuple[str, ...], expected: str) -> None:
    """A cache upgrades only the configured family, and a stale lower version does not win."""
    cache = _models_cache(tmp_path / agent, slugs, as_dict=agent == "grok")
    assert prof.resolve_configured_model(agent, configured, cache_path=cache) == expected


def test_cache_fallback_pin_and_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A missing or unreadable cache keeps the configured slug, and an explicit pin is returned unchanged."""
    configured = "claude-haiku-5-5"
    (tmp_path / "corrupt.json").write_text("{", encoding="utf-8")
    (tmp_path / "not-a-file").mkdir()
    for name in ("missing.json", "corrupt.json", "not-a-file"):
        assert prof.resolve_configured_model("claude", configured, cache_path=tmp_path / name) == configured
    cache = _models_cache(tmp_path / "cache", ("gpt-6.4-astra",))
    pinned = prof.resolve_codex_frontier_model(tmp_path / "absent.toml", cache_path=cache, pinned_model="gpt-6.2-sol")
    assert pinned == "gpt-6.2-sol"
    monkeypatch.setenv("CLAUDE_MODELS_CACHE", str(_models_cache(tmp_path / "env", ("claude-haiku-5-6",))))
    assert prof.resolve_configured_model("claude", configured) == "claude-haiku-5-6"
    arg = _models_cache(tmp_path / "arg", ("claude-haiku-5-7",))
    assert prof.resolve_configured_model("claude", configured, cache_path=arg) == "claude-haiku-5-7"


def test_strength_map_and_codex_frontier(tmp_path: Path) -> None:
    """Each strength tier keeps its own family max, and a pin replaces that agent."""
    newer = _models_cache(tmp_path / "newer", ("gpt-6.4-astra", "gpt-6.2-sol"))
    assert prof.resolve_codex_frontier_model(DEFAULT_PROFILES, cache_path=newer) == "gpt-6.4-astra"
    stale = _models_cache(tmp_path / "stale", ("gpt-6.2-astra",))
    assert prof.resolve_codex_frontier_model(DEFAULT_PROFILES, cache_path=stale) == "gpt-6.3-astra"
    caches = {
        "codex": _models_cache(tmp_path / "codex", ("gpt-6.4-terra", "gpt-6.4-astra", "gpt-6.1-sol")),
        "claude": tmp_path / "no-claude.json",
        "grok": _models_cache(tmp_path / "grok", ("grok-4.8",), as_dict=True),
        "agy": tmp_path / "no-agy.json",
    }
    resolved = prof.resolve_strength_models(
        prof.load_strengths(DEFAULT_PROFILES), caches=caches, pins={"agy": "kept-pin"}
    )
    assert resolved["fast"]["codex"] == "gpt-6.4-terra"
    assert {resolved[tier]["grok"] for tier in prof.STRENGTHS} == {"grok-4.8"}
    assert resolved["fast"]["claude"] == "claude-haiku-5-5"
    assert resolved["frontier"]["agy"] == "kept-pin"
    stale_grok = _models_cache(tmp_path / "stale-grok", ("grok-4.6", "grok-4.8-build-fast"), as_dict=True)
    kept = prof.resolve_strength_models(prof.load_strengths(DEFAULT_PROFILES), caches={"grok": stale_grok})
    assert {kept[tier]["grok"] for tier in prof.STRENGTHS} == {"grok-4.7"}


def test_inspect_model_cache_reports_ok_missing_and_invalid(tmp_path: Path) -> None:
    """inspect_model_cache distinguishes valid caches, missing files, and unreadable/corrupt ones."""
    valid = _models_cache(tmp_path / "ok", ("gpt-6.3-astra", "gpt-6.2-sol"))
    corrupt = tmp_path / "bad.json"
    corrupt.write_text("{", encoding="utf-8")
    folder = tmp_path / "dir"
    folder.mkdir()
    missing = tmp_path / "absent.json"
    got = [prof.inspect_model_cache("codex", path) for path in (valid, missing, corrupt, folder)]
    assert got == [(valid, "ok", 2), (missing, "missing", 0), (corrupt, "invalid", 0), (folder, "invalid", 0)]


def test_sandbox_false_on_one_agent(tmp_path: Path) -> None:
    """A per-agent sandbox flag is read."""
    path = tmp_path / "p.toml"
    path.write_text(
        '[tasks.x]\nagents = ["codex"]\nsandbox = true\nmodels.codex = { model = "m", sandbox = false }\n',
        encoding="utf-8",
    )
    agent: Agent = "codex"
    assert prof.load_profiles(path)["x"].models[agent].sandbox is False
