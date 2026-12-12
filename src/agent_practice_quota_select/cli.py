# Copyright 2026 ntwest
"""Command line entry point for ``agent-practice-quota-select``."""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, cast

from agent_practice_quota_select.limits import (
    SELECTABLE_AGENTS,
    DefaultUsageDirs,
    QuotaAgent,
    UsageDirs,
    default_usage_dirs,
)
from agent_practice_quota_select.pick import pick_agent, pick_override, score_all
from agent_practice_quota_select.profiles import (
    DEFAULT_MIN_LEFT_PCT,
    EFFORTS,
    STRENGTHS,
    ProfileError,
    Task,
    load_efforts,
    load_profiles,
    load_strengths,
)
from agent_practice_quota_select.refresh import inspect_override, run_collector

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from agent_practice_quota_select.profiles import Effort, Strength

DEFAULT_PROFILES = Path(__file__).resolve().parent / "profiles.toml"
EXIT_NO_AGENT = 3
EXIT_BAD_PROFILES = 2


def _now() -> datetime:
    return datetime.now(UTC)


def _noop_collector(_agent: QuotaAgent) -> None:
    return


def default_profiles_path(config_dir: Path | None = None) -> Path:
    """Return the user override profiles path if present, else the bundled profiles file."""
    if config_dir is None:
        xdg_config = os.environ.get("XDG_CONFIG_HOME")
        base = Path(xdg_config) if xdg_config else Path.home() / ".config"
        config_dir = base / "agent-practice-quota-select"
    override = config_dir / "profiles.toml"
    return override if override.is_file() else DEFAULT_PROFILES


class _Args(argparse.Namespace):
    """Typed view of the parsed command line."""

    command: str = ""
    task: str = ""
    profiles: Path | None = None
    cache: Path | None = None
    no_refresh: bool = False
    strength: str | None = None
    effort: str | None = None


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agent-practice-quota-select")
    sub = parser.add_subparsers(dest="command", required=True)
    pick = sub.add_parser("pick", help="print the agent that has the most quota about to expire")
    pick.add_argument("--task", required=True)
    pick.add_argument("--profiles", type=Path, default=None)
    pick.add_argument("--cache", type=Path, default=None)
    pick.add_argument("--strength", choices=STRENGTHS)
    pick.add_argument("--effort", choices=EFFORTS)
    pick.add_argument("--no-refresh", action="store_true", help="skip refreshing stale limit collectors")
    status = sub.add_parser("status", help="print the active override or one score line per agent")
    status.add_argument("--cache", type=Path, default=None)
    status.add_argument("--no-refresh", action="store_true", help="skip refreshing stale limit collectors")
    return parser


def _resolve_usage_dirs(cache: Path | None, base: UsageDirs | None) -> UsageDirs:
    if cache is not None:
        return DefaultUsageDirs(cache_dir=cache, usage_dir=None)
    return base if base is not None else default_usage_dirs()


def _load_task(profiles_path: Path, task_name: str) -> Task | None:
    try:
        tasks = load_profiles(profiles_path)
    except ProfileError as error:
        sys.stderr.write(f"agent-practice-quota-select: {error}\n")
        return None
    task = tasks.get(task_name)
    if task is None:
        sys.stderr.write(
            f"agent-practice-quota-select: unknown task {task_name!r}; known: {', '.join(sorted(tasks))}\n"
        )
    return task


def _fmt(value: float | None, spec: str) -> str:
    return "-" if value is None else format(value, spec)


def _cmd_pick(args: _Args, run: Callable[[QuotaAgent], None], now: datetime, base: UsageDirs | None) -> int:
    profiles_path = args.profiles if args.profiles is not None else default_profiles_path()
    task = _load_task(profiles_path, args.task)
    if task is None:
        return EXIT_BAD_PROFILES
    resolved = _resolve_usage_dirs(args.cache, base)
    collector = _noop_collector if args.no_refresh else run
    override = inspect_override(args.cache)
    strength = cast("Strength | None", args.strength)
    effort = cast("Effort | None", args.effort)
    try:
        strengths = load_strengths(profiles_path) if strength is not None else None
        efforts = load_efforts(profiles_path) if effort is not None else None
    except ProfileError as error:
        sys.stderr.write(f"agent-practice-quota-select: {error}\n")
        return EXIT_BAD_PROFILES
    result: Mapping[str, object] = (
        pick_override(task, override, strength=strength, effort=effort, strengths=strengths, efforts=efforts)
        if override is not None
        else pick_agent(
            task, resolved, now, collector, strength=strength, effort=effort, strengths=strengths, efforts=efforts
        )
    )
    sys.stdout.write(json.dumps(result) + "\n")
    return 0 if result["agent"] is not None else EXIT_NO_AGENT


def _cmd_status(args: _Args, run: Callable[[QuotaAgent], None], now: datetime, base: UsageDirs | None) -> int:
    override = inspect_override(args.cache)
    if override is not None:
        sys.stdout.write(override.reason + "\n")
        return 0
    resolved = _resolve_usage_dirs(args.cache, base)
    collector = _noop_collector if args.no_refresh else run
    scores = score_all(SELECTABLE_AGENTS, resolved, now, DEFAULT_MIN_LEFT_PCT, collector)
    for score in scores:
        sys.stdout.write(
            f"{score.agent:<7} {_fmt(score.left_pct, '.0f')}%  {_fmt(score.hours, '.1f')}h  "
            f"{_fmt(score.value, '.2f')}  {score.skipped or ''}".rstrip()
            + "\n",
        )
    return 0


def main(
    argv: Sequence[str] | None = None,
    *,
    run: Callable[[QuotaAgent], None] = run_collector,
    clock: Callable[[], datetime] = _now,
    usage_dirs: UsageDirs | None = None,
) -> int:
    """Run the command line; ``run``, ``clock`` and ``usage_dirs`` are injectable seams."""
    words = list(sys.argv[1:] if argv is None else argv)
    args = _build_parser().parse_args(words, namespace=_Args())
    if args.command == "pick":
        return _cmd_pick(args, run, clock(), usage_dirs)
    return _cmd_status(args, run, clock(), usage_dirs)


if __name__ == "__main__":
    sys.exit(main())
