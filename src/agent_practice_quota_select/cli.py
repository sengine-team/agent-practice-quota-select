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

from agent_practice_quota_select import doctor, limits, pick, profiles, refresh

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from agent_practice_quota_select.limits import QuotaAgent, SelectableAgent, UsageDirs
    from agent_practice_quota_select.profiles import Effort, Strength, Task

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
        xdg = os.environ.get("XDG_CONFIG_HOME")
        config_dir = (Path(xdg) if xdg else Path.home() / ".config") / "agent-practice-quota-select"
    override = config_dir / "profiles.toml"
    return override if override.is_file() else DEFAULT_PROFILES


class _Args(argparse.Namespace):
    """Typed view of the parsed command line."""

    command: str = ""
    task: str | None = None
    profiles: Path | None = None
    cache: Path | None = None
    no_refresh: bool = False
    strength: str | None = None
    effort: str | None = None
    exclude: list[str] | None = None
    as_json: bool = False


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agent-practice-quota-select")
    sub = parser.add_subparsers(dest="command", required=True)
    p_pick = sub.add_parser("pick", help="print the agent that has the most quota about to expire")
    p_pick.add_argument("--task", required=True)
    p_pick.add_argument("--profiles", type=Path, default=None)
    p_pick.add_argument("--strength", choices=profiles.STRENGTHS)
    p_pick.add_argument("--effort", choices=profiles.EFFORTS)
    p_pick.add_argument("--exclude", action="append", choices=limits.SELECTABLE_AGENTS, help="exclude an agent")
    p_status = sub.add_parser("status", help="print the active override or one score line per agent")
    p_doctor = sub.add_parser("doctor", help="verify installed CLIs, model caches, profiles, and fallback chain")
    p_doctor.add_argument("--profiles", type=Path, default=None)
    p_doctor.add_argument("--task", default=None)
    for cmd in (p_pick, p_status, p_doctor):
        cmd.add_argument("--cache", type=Path, default=None)
        cmd.add_argument("--no-refresh", action="store_true", help="skip refreshing stale limit collectors")
    for cmd in (p_status, p_doctor):
        cmd.add_argument("--json", dest="as_json", action="store_true", help="emit deterministic JSON output")
    return parser


def _usage_and_run(
    args: _Args, run: Callable[[QuotaAgent], None], base: UsageDirs | None
) -> tuple[UsageDirs, Callable[[QuotaAgent], None]]:
    resolved = (
        limits.DefaultUsageDirs(args.cache, None) if args.cache is not None else (base or limits.default_usage_dirs())
    )
    return resolved, (_noop_collector if args.no_refresh else run)


def _load_task(profiles_path: Path, task_name: str) -> Task | None:
    try:
        tasks = profiles.load_profiles(profiles_path)
    except profiles.ProfileError as error:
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
    profiles_path = args.profiles or default_profiles_path()
    task = _load_task(profiles_path, args.task or "")
    if task is None:
        return EXIT_BAD_PROFILES
    resolved, collector = _usage_and_run(args, run, base)
    excluded = cast("tuple[SelectableAgent, ...]", tuple(dict.fromkeys(args.exclude or ())))
    override = refresh.inspect_override(args.cache)
    override = None if override is not None and override.agent in excluded else override
    s, e = cast("Strength | None", args.strength), cast("Effort | None", args.effort)
    try:
        sm = profiles.load_strengths(profiles_path) if s is not None else None
        em = profiles.load_efforts(profiles_path) if e is not None else None
    except profiles.ProfileError as error:
        sys.stderr.write(f"agent-practice-quota-select: {error}\n")
        return EXIT_BAD_PROFILES
    if override is not None:
        result: Mapping[str, object] = pick.pick_override(
            task, override, strength=s, effort=e, strengths=sm, efforts=em
        )
    else:
        result = pick.pick_agent(
            task, resolved, now, collector, strength=s, effort=e, strengths=sm, efforts=em, exclude=excluded
        )
    sys.stdout.write(json.dumps(result) + "\n")
    return 0 if result["agent"] is not None else EXIT_NO_AGENT


def _cmd_status(args: _Args, run: Callable[[QuotaAgent], None], now: datetime, base: UsageDirs | None) -> int:
    override = refresh.inspect_override(args.cache)
    scores: list[pick.Score] = []
    snapshot = None
    if override is None:
        resolved, collector = _usage_and_run(args, run, base)
        scores = pick.score_all(limits.SELECTABLE_AGENTS, resolved, now, profiles.DEFAULT_MIN_LEFT_PCT, collector)
        if not args.no_refresh and args.cache is None and base is None:
            snapshot = refresh.read_usage_credits()
    if args.as_json:
        sys.stdout.write(json.dumps({**doctor.status_payload(override, scores), "usage_credits": snapshot}) + "\n")
        return 0
    if override is not None:
        sys.stdout.write(override.reason + "\n")
        return 0
    for s in scores:
        line = f"{s.agent:<7} {_fmt(s.left_pct, '.0f')}%  {_fmt(s.hours, '.1f')}h  {_fmt(s.value, '.2f')}  {s.skipped or ''}"
        if s.reset_credits:
            line += f"  {s.reset_credits} free reset(s)"
        sys.stdout.write(line.rstrip() + "\n")
    if snapshot is not None:
        balance = "unlimited" if snapshot["unlimited"] else snapshot["balance"]
        sys.stdout.write(f"Codex usage credits: {balance if balance is not None else 'unknown'}\n")
    return 0


def _cmd_doctor(args: _Args, run: Callable[[QuotaAgent], None], now: datetime, base: UsageDirs | None) -> int:
    resolved, collector = _usage_and_run(args, run, base)
    prof = args.profiles or default_profiles_path()
    ctx = doctor.DoctorContext(prof, resolved, now, collector, refresh.inspect_override(args.cache), args.task)
    ok, data, text = doctor.run_doctor(ctx)
    sys.stdout.write(json.dumps(data) + "\n" if args.as_json else text)
    return 0 if ok else 1


def main(
    argv: Sequence[str] | None = None,
    *,
    run: Callable[[QuotaAgent], None] = refresh.run_collector,
    clock: Callable[[], datetime] = _now,
    usage_dirs: UsageDirs | None = None,
) -> int:
    """Run the command line; ``run``, ``clock`` and ``usage_dirs`` are injectable seams."""
    args = _build_parser().parse_args(list(sys.argv[1:] if argv is None else argv), namespace=_Args())
    if args.command == "pick":
        return _cmd_pick(args, run, clock(), usage_dirs)
    if args.command == "doctor":
        return _cmd_doctor(args, run, clock(), usage_dirs)
    return _cmd_status(args, run, clock(), usage_dirs)


if __name__ == "__main__":
    sys.exit(main())
