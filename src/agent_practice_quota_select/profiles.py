# Copyright 2026 ntwest
"""Task profiles and strength-tier model maps: which agents may run, with which models and flags."""

from __future__ import annotations

import json
import os
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal, NoReturn, cast, get_args

from agent_practice_quota_select.limits import AGENTS, SELECTABLE_AGENTS

if TYPE_CHECKING:
    from collections.abc import Mapping

    from agent_practice_quota_select.limits import Agent, SelectableAgent

Strength = Literal["fast", "balanced", "max", "frontier"]
STRENGTHS: tuple[Strength, ...] = get_args(Strength)

Effort = Literal["low", "medium", "high", "xhigh"]
EFFORTS: tuple[Effort, ...] = get_args(Effort)

Permissions = Literal["plan", "default", "auto", "yolo"]
PERMISSIONS: tuple[Permissions, ...] = get_args(Permissions)

type StrengthMap = dict[Strength, dict[SelectableAgent, str]]
type EffortMap = dict[Effort, dict[SelectableAgent, str]]

YOLO_FLAGS: Mapping[Agent, str] = {
    "claude": "--dangerously-skip-permissions",
    "codex": "--yolo",
    "grok": "--always-approve",
    "agy": "--dangerously-skip-permissions",
}
PERMISSION_FLAGS: Mapping[Permissions, Mapping[Agent, tuple[str, ...]]] = {
    "plan": {
        "claude": ("--permission-mode", "plan"),
        "codex": ("-s", "read-only"),
        "grok": ("--permission-mode", "plan"),
        "agy": ("--mode", "plan"),
    },
    "default": dict.fromkeys(AGENTS, ()),
    "auto": {
        "claude": ("--permission-mode", "auto"),
        "codex": ("-s", "workspace-write", "-a", "on-request"),
        "grok": ("--permission-mode", "auto"),
        "agy": ("--mode", "auto"),
    },
    "yolo": {agent: (flag,) for agent, flag in YOLO_FLAGS.items()},
}
MODEL_FLAGS: Mapping[Agent, str] = {"claude": "--model", "codex": "-m", "grok": "-m", "agy": "--model"}
EFFORT_FLAGS: Mapping[Agent, str] = {
    "claude": "--effort",
    "codex": "-c",
    "grok": "--reasoning-effort",
    "agy": "--effort",
}
OWN_FOLDER_FLAGS: Mapping[Agent, tuple[str, ...]] = {
    "claude": (),
    "codex": ("--dangerously-bypass-hook-trust",),
    "grok": ("--trust",),
    "agy": (),
}
CLAUDE_DENY_FLAGS = ("--disallowedTools", "Bash(rm:*)", "Bash(mv:*)", "Bash(find:*)")
DEFAULT_MIN_LEFT_PCT = 3.0
_MODEL_CACHE: dict[str, tuple[str, str, re.Pattern[str]]] = {
    "codex": ("CODEX_MODELS_CACHE", ".codex", re.compile(r"^gpt-(\d+(?:\.\d+)*)-([a-z]+)$")),
    "claude": ("CLAUDE_MODELS_CACHE", ".claude", re.compile(r"^claude-([a-z]+)-(\d+(?:-\d+)*)$")),
    "grok": ("GROK_MODELS_CACHE", ".grok", re.compile(r"^grok-(\d+(?:\.\d+)*)(?:-([a-z0-9]+(?:-[a-z0-9]+)*))?$")),
    "agy": ("AGY_MODELS_CACHE", ".gemini", re.compile(r"^gemini-(\d+(?:[.-]\d+)*)-([a-z]+(?:-[a-z]+)*)$")),
}


class ProfileError(ValueError):
    """The profiles file is missing, unreadable or invalid."""


@dataclass(frozen=True)
class ModelChoice:
    """Model settings for one agent; ``sandbox`` False marks it as failing the sandbox check."""

    model: str | None
    effort: str | None
    sandbox: bool = True


@dataclass(frozen=True)
class Task:
    """One named task; ``launch_dir_cwd`` starts in the launch folder instead of a fixed ``cwd``."""

    name: str
    agents: tuple[Agent, ...]
    min_left_pct: float
    models: Mapping[Agent, ModelChoice]
    prompt: Path | None
    cwd: Path | None
    sandbox: bool
    launch_dir_cwd: bool = False


def agent_flags(
    agent: Agent, choice: ModelChoice, *, own_folder: bool = False, permissions: Permissions = "yolo"
) -> list[str]:
    """Return permission flags, then own-folder, model, and effort flags, then Claude deny rules when unsandboxed."""
    flags = list(PERMISSION_FLAGS[permissions][agent])
    if own_folder:
        flags += OWN_FOLDER_FLAGS[agent]
    if choice.model is not None:
        flags += [MODEL_FLAGS[agent], choice.model]
    if choice.effort is not None:
        if agent == "codex":
            flags += ["-c", f"model_reasoning_effort={choice.effort}"]
        else:
            flags += [EFFORT_FLAGS[agent], choice.effort]
    if agent == "claude" and not choice.sandbox:
        flags += CLAUDE_DENY_FLAGS
    return flags


def _fail(msg: str) -> NoReturn:
    raise ProfileError(msg)


def _table(value: object, where: str) -> dict[str, object]:
    if not isinstance(value, dict):
        _fail(f"{where} must be a table")
    return cast("dict[str, object]", value)


def _opt_str(table: Mapping[str, object], key: str, where: str) -> str | None:
    value = table.get(key)
    if value is not None and not isinstance(value, str):
        _fail(f"{where}.{key} must be a string")
    return value


def _opt_bool(table: Mapping[str, object], key: str, where: str, *, default: bool) -> bool:
    value = table.get(key, default)
    if not isinstance(value, bool):
        _fail(f"{where}.{key} must be true or false")
    return value


def _named[Choice](name: object, options: tuple[Choice, ...], where: str, kind: str) -> Choice:
    for option in options:
        if name == option:
            return option
    _fail(f"{where}: unknown {kind} {name!r}")


def _parse_agents(raw: object, where: str) -> tuple[Agent, ...]:
    if not isinstance(raw, list) or not raw:
        _fail(f"{where}.agents must be a non-empty list")
    return tuple(cast("Agent", _named(item, AGENTS, f"{where}.agents", "agent")) for item in cast("list[object]", raw))


def _parse_models(raw: object, where: str) -> dict[Agent, ModelChoice]:
    if raw is None:
        return {}
    models: dict[Agent, ModelChoice] = {}
    for name, value in _table(raw, f"{where}.models").items():
        agent, loc = cast("Agent", _named(name, AGENTS, f"{where}.models", "agent")), f"{where}.models.{name}"
        entry = _table(value, loc)
        models[agent] = ModelChoice(
            _opt_str(entry, "model", loc),
            _opt_str(entry, "effort", loc),
            _opt_bool(entry, "sandbox", loc, default=True),
        )
    return models


def _parse_task(name: str, raw: object, base: Path) -> Task:
    where = f"tasks.{name}"
    table = _table(raw, where)
    min_left = table.get("min_left_pct", DEFAULT_MIN_LEFT_PCT)
    if isinstance(min_left, bool) or not isinstance(min_left, (int, float)):
        _fail(f"{where}.min_left_pct must be a number")
    prompt, cwd = _opt_str(table, "prompt", where), _opt_str(table, "cwd", where)
    launch_dir_cwd = _opt_bool(table, "launch_dir_cwd", where, default=False)
    if launch_dir_cwd and cwd is not None:
        _fail(f"{where}: set cwd or launch_dir_cwd, not both")
    return Task(
        name=name,
        agents=_parse_agents(table.get("agents"), where),
        min_left_pct=float(min_left),
        models=_parse_models(table.get("models"), where),
        prompt=(base / prompt).resolve() if prompt is not None else None,
        cwd=(base / cwd).resolve() if cwd is not None else None,
        sandbox=_opt_bool(table, "sandbox", where, default=False),
        launch_dir_cwd=launch_dir_cwd,
    )


def _read_profiles_doc(path: Path) -> dict[str, object]:
    try:
        parsed: object = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, tomllib.TOMLDecodeError) as error:
        msg = f"cannot read profiles {path}: {error}"
        raise ProfileError(msg) from error
    return _table(parsed, "profiles")


def load_profiles(path: Path) -> dict[str, Task]:
    """Load tasks from ``path``; ``prompt`` and ``cwd`` resolve relative to it and need not exist."""
    tasks = _table(_read_profiles_doc(path).get("tasks"), "tasks")
    base = path.resolve().parent
    return {name: _parse_task(name, raw, base) for name, raw in tasks.items()}


def _load_tier_map[Key: str](path: Path, section: str, keys: tuple[Key, ...]) -> dict[Key, dict[SelectableAgent, str]]:
    raw = _read_profiles_doc(path).get(section)
    if raw is None:
        return {}
    out: dict[Key, dict[SelectableAgent, str]] = {}
    for key_name, tier_raw in _table(raw, section).items():
        key = _named(key_name, keys, section, section)
        mapping: dict[SelectableAgent, str] = {}
        for agent_name, val in _table(tier_raw, f"{section}.{key_name}").items():
            agent = cast("SelectableAgent", _named(agent_name, SELECTABLE_AGENTS, f"{section}.{key_name}", "agent"))
            if not isinstance(val, str) or not val:
                _fail(f"{section}.{key_name}.{agent_name} must be a non-empty string")
            mapping[agent] = val
        out[key] = mapping
    return out


def load_strengths(path: Path) -> StrengthMap:
    """Load ``[strength.<tier>]`` model maps from ``path``; returns empty dict when absent."""
    return _load_tier_map(path, "strength", STRENGTHS)


def load_efforts(path: Path) -> EffortMap:
    """Load ``[effort.<level>]`` per-agent effort maps from ``path``; returns empty dict when absent."""
    return _load_tier_map(path, "effort", EFFORTS)


def _cache_path(agent: str, cache_path: Path | None) -> Path:
    if cache_path is not None:
        return cache_path
    spec = _MODEL_CACHE.get(agent)
    override = os.environ.get(spec[0], "") if spec is not None else ""
    directory = spec[1] if spec is not None else f".{agent}"
    return Path(override) if override else Path.home() / directory / "models_cache.json"


def _parse_cache_slugs(text: str) -> list[str] | None:
    try:
        parsed = cast("object", json.loads(text))
    except json.JSONDecodeError:
        return None
    models = cast("dict[str, object]", parsed).get("models") if isinstance(parsed, dict) else None
    if isinstance(models, dict):
        return list(cast("dict[str, object]", models))
    if not isinstance(models, list):
        return None
    return [
        slug
        for item in cast("list[object]", models)
        if isinstance(item, dict) and isinstance(slug := cast("dict[str, object]", item).get("slug"), str)
    ]


def _slugs_from_cache(path: Path) -> list[str] | None:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    return _parse_cache_slugs(text)


def _rank(agent: str, slug: str) -> tuple[str, tuple[int, ...]] | None:
    spec = _MODEL_CACHE.get(agent)
    match = None if spec is None else spec[2].fullmatch(slug)
    if match is None:
        return None
    version_text, family = (
        (match.group(2) or "", match.group(1)) if agent == "claude" else (match.group(1), match.group(2) or "")
    )
    return family, tuple(int(part) for part in re.split(r"[.-]", version_text))


def _best_slug(agent: str, configured: str, slugs: list[str]) -> str:
    base = _rank(agent, configured)
    if base is None:
        return configured
    ranked = [(found[1], slug) for slug in slugs if (found := _rank(agent, slug)) is not None and found[0] == base[0]]
    return max([(base[1], configured), *ranked], key=lambda item: item[0])[1]


def inspect_model_cache(
    agent: str, cache_path: Path | None = None
) -> tuple[Path, Literal["ok", "missing", "invalid"], int]:
    """Return the model cache path, status (``ok``, ``missing``, or ``invalid``), and slug count."""
    path = _cache_path(agent, cache_path)
    if not path.exists() and not path.is_symlink():
        return path, "missing", 0
    slugs = _slugs_from_cache(path)
    return (path, "invalid", 0) if slugs is None else (path, "ok", len(slugs))


def resolve_configured_model(
    agent: str, configured: str, cache_path: Path | None = None, *, pinned_model: str | None = None
) -> str:
    """Return the pin, or the higher same-family slug of the local cache and ``configured``."""
    if pinned_model:
        return pinned_model
    slugs = _slugs_from_cache(_cache_path(agent, cache_path))
    return configured if slugs is None else _best_slug(agent, configured, slugs)


def resolve_strength_models(
    strengths: StrengthMap, *, caches: Mapping[str, Path] | None = None, pins: Mapping[str, str] | None = None
) -> StrengthMap:
    """Raise each strength model to the newest same-family slug in that agent's cache."""
    paths, pinned = caches or {}, pins or {}
    return {
        t: {a: resolve_configured_model(a, m, paths.get(a), pinned_model=pinned.get(a)) for a, m in ms.items()}
        for t, ms in strengths.items()
    }


def resolve_codex_frontier_model(
    profiles: Path, *, cache_path: Path | None = None, pinned_model: str | None = None
) -> str:
    """Return the higher Codex frontier slug of the cache and ``strength.frontier.codex``."""
    if pinned_model:
        return pinned_model
    configured = load_strengths(profiles).get("frontier", {}).get("codex")
    if not configured:
        _fail("strength.frontier.codex is missing")
    return resolve_configured_model("codex", configured, cache_path=cache_path)
