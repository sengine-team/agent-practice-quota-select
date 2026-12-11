# Copyright 2026 ntwest
"""Task profiles and strength-tier model maps: which agents may run, with which models and flags."""

from __future__ import annotations

import json
import os
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal, cast, get_args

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
    "default": {
        "claude": (),
        "codex": (),
        "grok": (),
        "agy": (),
    },
    "auto": {
        "claude": ("--permission-mode", "auto"),
        "codex": ("-s", "workspace-write", "-a", "on-request"),
        "grok": ("--permission-mode", "auto"),
        "agy": ("--mode", "auto"),
    },
    "yolo": {
        "claude": ("--dangerously-skip-permissions",),
        "codex": ("--yolo",),
        "grok": ("--always-approve",),
        "agy": ("--dangerously-skip-permissions",),
    },
}
MODEL_FLAGS: Mapping[Agent, str] = {
    "claude": "--model",
    "codex": "-m",
    "grok": "-m",
    "agy": "--model",
}
# Added only for a task that starts in its own launch folder, which no one has trusted yet and which
# holds nothing but the launch's own files. Grok trusts that folder, so its hooks run there;
# Codex runs its enabled hooks without the hook-review prompt. Claude and agy have no such flag.
OWN_FOLDER_FLAGS: Mapping[Agent, tuple[str, ...]] = {
    "claude": (),
    "codex": ("--dangerously-bypass-hook-trust",),
    "grok": ("--trust",),
    "agy": (),
}
# Claude without a working sandbox may not run rm, mv or find. Other agents have no deny flag,
# so a failing agent is removed from the task's agents instead.
CLAUDE_DENY_FLAGS = ("--disallowedTools", "Bash(rm:*)", "Bash(mv:*)", "Bash(find:*)")
DEFAULT_MIN_LEFT_PCT = 3.0
CODEX_MODELS_CACHE_ENV = "CODEX_MODELS_CACHE"
_ASTRA_SLUG = re.compile(r"^gpt-(\d+(?:\.\d+)*)-astra$")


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
    """One named task and the agents that may run it.

    ``launch_dir_cwd`` starts the agent in the launch's own folder, ``<state>/launch-<ts>/``,
    instead of a fixed ``cwd``.
    """

    name: str
    agents: tuple[Agent, ...]
    min_left_pct: float
    models: Mapping[Agent, ModelChoice]
    prompt: Path | None
    cwd: Path | None
    sandbox: bool
    launch_dir_cwd: bool = False


def agent_flags(
    agent: Agent,
    choice: ModelChoice,
    *,
    own_folder: bool = False,
    permissions: Permissions = "yolo",
) -> list[str]:
    """Return launch flags for ``agent``.

    They are the permission flags (defaulting to yolo for task launches), then ``OWN_FOLDER_FLAGS``
    when ``own_folder``, then model and effort, then Claude's deny rules when unsandboxed.
    """
    flags = list(PERMISSION_FLAGS[permissions][agent])
    if own_folder:
        flags += OWN_FOLDER_FLAGS[agent]
    if choice.model is not None:
        flags += [MODEL_FLAGS[agent], choice.model]
    if choice.effort is not None:
        if agent == "codex":
            flags += ["-c", f"model_reasoning_effort={choice.effort}"]
        else:
            flags += ["--effort", choice.effort]
    if agent == "claude" and not choice.sandbox:
        flags += CLAUDE_DENY_FLAGS
    return flags


def _table(value: object, where: str) -> dict[str, object]:
    if not isinstance(value, dict):
        msg = f"{where} must be a table"
        raise ProfileError(msg)
    return cast("dict[str, object]", value)


def _opt_str(table: Mapping[str, object], key: str, where: str) -> str | None:
    value = table.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        msg = f"{where}.{key} must be a string"
        raise ProfileError(msg)
    return value


def _opt_bool(table: Mapping[str, object], key: str, where: str, *, default: bool) -> bool:
    value = table.get(key, default)
    if not isinstance(value, bool):
        msg = f"{where}.{key} must be true or false"
        raise ProfileError(msg)
    return value


def _agent(name: object, where: str) -> Agent:
    for agent in AGENTS:
        if name == agent:
            return agent
    msg = f"{where}: unknown agent {name!r}"
    raise ProfileError(msg)


def _selectable_agent(name: object, where: str) -> SelectableAgent:
    for agent in SELECTABLE_AGENTS:
        if name == agent:
            return agent
    msg = f"{where}: unknown selectable agent {name!r}"
    raise ProfileError(msg)


def _strength(name: object, where: str) -> Strength:
    for tier in STRENGTHS:
        if name == tier:
            return tier
    msg = f"{where}: unknown strength {name!r}"
    raise ProfileError(msg)


def _parse_agents(raw: object, where: str) -> tuple[Agent, ...]:
    if not isinstance(raw, list) or not raw:
        msg = f"{where}.agents must be a non-empty list"
        raise ProfileError(msg)
    items = cast("list[object]", raw)
    return tuple(_agent(item, f"{where}.agents") for item in items)


def _parse_models(raw: object, where: str) -> dict[Agent, ModelChoice]:
    models: dict[Agent, ModelChoice] = {}
    if raw is None:
        return models
    for name, value in _table(raw, f"{where}.models").items():
        agent = _agent(name, f"{where}.models")
        entry = _table(value, f"{where}.models.{name}")
        models[agent] = ModelChoice(
            model=_opt_str(entry, "model", f"{where}.models.{name}"),
            effort=_opt_str(entry, "effort", f"{where}.models.{name}"),
            sandbox=_opt_bool(entry, "sandbox", f"{where}.models.{name}", default=True),
        )
    return models


def _parse_task(name: str, raw: object, base: Path) -> Task:
    where = f"tasks.{name}"
    table = _table(raw, where)
    agents = _parse_agents(table.get("agents"), where)
    min_left = table.get("min_left_pct", DEFAULT_MIN_LEFT_PCT)
    if isinstance(min_left, bool) or not isinstance(min_left, (int, float)):
        msg = f"{where}.min_left_pct must be a number"
        raise ProfileError(msg)
    prompt = _opt_str(table, "prompt", where)
    cwd = _opt_str(table, "cwd", where)
    launch_dir_cwd = _opt_bool(table, "launch_dir_cwd", where, default=False)
    if launch_dir_cwd and cwd is not None:
        msg = f"{where}: set cwd or launch_dir_cwd, not both"
        raise ProfileError(msg)
    return Task(
        name=name,
        agents=agents,
        min_left_pct=float(min_left),
        models=_parse_models(table.get("models"), where),
        prompt=(base / prompt).resolve() if prompt is not None else None,
        cwd=(base / cwd).resolve() if cwd is not None else None,
        sandbox=_opt_bool(table, "sandbox", where, default=False),
        launch_dir_cwd=launch_dir_cwd,
    )


def _read_profiles_doc(path: Path) -> dict[str, object]:
    try:
        text = path.read_text(encoding="utf-8")
        parsed: object = tomllib.loads(text)
    except (OSError, tomllib.TOMLDecodeError) as error:
        msg = f"cannot read profiles {path}: {error}"
        raise ProfileError(msg) from error
    return _table(parsed, "profiles")


def load_profiles(path: Path) -> dict[str, Task]:
    """Load tasks from ``path``; ``prompt`` and ``cwd`` resolve relative to it and need not exist."""
    doc = _read_profiles_doc(path)
    tasks = _table(doc.get("tasks"), "tasks")
    base = path.resolve().parent
    return {name: _parse_task(name, raw, base) for name, raw in tasks.items()}


def _effort(name: object, where: str) -> Effort:
    for level in EFFORTS:
        if name == level:
            return level
    msg = f"{where}: unknown effort {name!r}"
    raise ProfileError(msg)


def load_strengths(path: Path) -> StrengthMap:
    """Load ``[strength.<tier>]`` model maps from ``path``; returns empty dict when absent."""
    doc = _read_profiles_doc(path)
    raw_strength = doc.get("strength")
    if raw_strength is None:
        return {}
    out: StrengthMap = {}
    for tier_name, tier_raw in _table(raw_strength, "strength").items():
        tier = _strength(tier_name, "strength")
        tier_table = _table(tier_raw, f"strength.{tier_name}")
        mapping: dict[SelectableAgent, str] = {}
        for agent_name, model_raw in tier_table.items():
            agent = _selectable_agent(agent_name, f"strength.{tier_name}")
            if not isinstance(model_raw, str) or not model_raw:
                msg = f"strength.{tier_name}.{agent_name} must be a non-empty string"
                raise ProfileError(msg)
            mapping[agent] = model_raw
        out[tier] = mapping
    return out


def load_efforts(path: Path) -> EffortMap:
    """Load ``[effort.<level>]`` per-agent effort maps from ``path``; returns empty dict when absent."""
    doc = _read_profiles_doc(path)
    raw_effort = doc.get("effort")
    if raw_effort is None:
        return {}
    out: EffortMap = {}
    for level_name, level_raw in _table(raw_effort, "effort").items():
        level = _effort(level_name, "effort")
        level_table = _table(level_raw, f"effort.{level_name}")
        mapping: dict[SelectableAgent, str] = {}
        for agent_name, value_raw in level_table.items():
            agent = _selectable_agent(agent_name, f"effort.{level_name}")
            if not isinstance(value_raw, str) or not value_raw:
                msg = f"effort.{level_name}.{agent_name} must be a non-empty string"
                raise ProfileError(msg)
            mapping[agent] = value_raw
        out[level] = mapping
    return out


def codex_models_cache_path(cache_path: Path | None = None) -> Path:
    """Return the Codex models cache: ``cache_path``, else ``CODEX_MODELS_CACHE``, else the home file."""
    if cache_path is not None:
        return cache_path
    override = os.environ.get(CODEX_MODELS_CACHE_ENV, "")
    if override:
        return Path(override)
    return Path.home() / ".codex" / "models_cache.json"


def _parse_cache_slugs(text: str) -> list[str] | None:
    """Return model slugs from cache JSON, or None when the text is not that document."""
    try:
        parsed = cast("object", json.loads(text))
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict):
        return None
    models = cast("dict[str, object]", parsed).get("models")
    if not isinstance(models, list):
        return None
    slugs: list[str] = []
    for item in cast("list[object]", models):
        if not isinstance(item, dict):
            continue
        slug = cast("dict[str, object]", item).get("slug")
        if isinstance(slug, str):
            slugs.append(slug)
    return slugs


def _slugs_from_cache(path: Path) -> list[str] | None:
    """Return model slugs, or None when the cache is missing or unreadable."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    return _parse_cache_slugs(text)


def _highest_astra_slug(slugs: list[str]) -> str | None:
    best_slug = ""
    best_version: tuple[int, ...] = ()
    found = False
    for slug in slugs:
        match = _ASTRA_SLUG.fullmatch(slug)
        if match is None:
            continue
        version = tuple(int(part) for part in match.group(1).split("."))
        if not found or version > best_version:
            found = True
            best_version = version
            best_slug = slug
    return best_slug if found else None


def resolve_codex_frontier_model(
    profiles: Path,
    *,
    cache_path: Path | None = None,
    pinned_model: str | None = None,
) -> str:
    """Return the Codex frontier slug for ``profiles``.

    An explicit ``pinned_model`` is returned unchanged. Otherwise the higher
    ``gpt-<version>-astra`` slug of the models cache and ``strength.frontier.codex`` wins.
    The profiles value remains when that cache is missing, unreadable, or has no astra slugs.
    """
    if pinned_model:
        return pinned_model
    configured = load_strengths(profiles).get("frontier", {}).get("codex")
    if not configured:
        msg = "strength.frontier.codex is missing"
        raise ProfileError(msg)
    slugs = _slugs_from_cache(codex_models_cache_path(cache_path))
    if slugs is None:
        return configured
    return _highest_astra_slug([configured, *slugs]) or configured
