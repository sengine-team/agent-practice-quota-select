# Copyright 2026 ntwest
"""Diagnostics for installed CLIs, local model caches, profiles, and fallback chain."""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from agent_practice_quota_select import limits, pick, profiles, refresh

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from datetime import datetime

    from agent_practice_quota_select.limits import QuotaAgent, SelectableAgent, UsageDirs
    from agent_practice_quota_select.profiles import Task
    from agent_practice_quota_select.refresh import QuotaOverride
    from agent_practice_quota_select.score import Score

_DOCTOR_CLIS: tuple[str, ...] = (*limits.SELECTABLE_AGENTS, "agent-quota", refresh.UPDATER_CMD)


@dataclass(frozen=True)
class DoctorContext:
    """Inputs for ``run_doctor``."""

    profiles_path: Path
    usage_dirs: UsageDirs
    now: datetime
    run: Callable[[QuotaAgent], None]
    override: QuotaOverride | None = None
    task_name: str | None = None


def override_payload(override: QuotaOverride | None) -> dict[str, object]:
    """Return a deterministic JSON object describing override state."""
    if override is None:
        return {"active": False, "agent": None, "model": None, "reason": None}
    return {"active": True, "agent": override.agent, "model": override.model, "reason": override.reason}


def status_payload(override: QuotaOverride | None, scores: Sequence[Score]) -> dict[str, object]:
    """Build deterministic JSON output for ``status --json``."""
    chain: list[SelectableAgent] = [override.agent] if override is not None else pick.fallback_chain(scores)
    rows = [] if override is not None else [pick.score_row(s, include_resets_at=True) for s in scores]
    winner = chain[0] if chain else None
    return {"override": override_payload(override), "scores": rows, "fallback_chain": chain, "winner": winner}


def _find_cli(name: str) -> str | None:
    found = shutil.which(name)
    if found is None and name == refresh.UPDATER_CMD and Path(refresh.FALLBACK_UPDATER).is_file():
        return refresh.FALLBACK_UPDATER if os.access(refresh.FALLBACK_UPDATER, os.X_OK) else None
    return found


def _check_profiles(path: Path, task_name: str | None) -> tuple[dict[str, object], Task | None, str]:
    tasks: dict[str, Task] = {}
    s_list, e_list = list[str](), list[str]()
    err: str | None = None
    try:
        tasks = profiles.load_profiles(path)
        s_list, e_list = sorted(profiles.load_strengths(path)), sorted(profiles.load_efforts(path))
    except profiles.ProfileError as error:
        err = str(error)
    task = tasks.get(task_name) if err is None and task_name is not None else None
    if err is None and task_name is not None and task is None:
        err = f"unknown task {task_name!r}"
    t_list = sorted(tasks)
    info: dict[str, object] = {"ok": err is None, "path": str(path), "tasks": t_list, "strengths": s_list}
    info["efforts"], info["error"] = e_list, err
    ok_s = f"ok ({path}; {len(t_list)} tasks, {len(s_list)} strengths, {len(e_list)} efforts)"
    return info, task, ok_s if err is None else f"error ({err})"


def _fallback_info(
    ctx: DoctorContext, task: Task | None, clis: Mapping[str, str | None]
) -> tuple[list[SelectableAgent], list[SelectableAgent], list[Score]]:
    if ctx.task_name is not None and task is None:
        return [], [], []
    if ctx.override is not None:
        chain: list[SelectableAgent] = [ctx.override.agent]
        scores: list[Score] = []
    else:
        cands = task.agents if task is not None else limits.SELECTABLE_AGENTS
        min_left = task.min_left_pct if task is not None else profiles.DEFAULT_MIN_LEFT_PCT
        scores = pick.score_all(cands, ctx.usage_dirs, ctx.now, min_left, ctx.run)
        chain = pick.fallback_chain(scores)
    return chain, [agent for agent in chain if clis.get(agent) is not None], scores


def _format_text(
    prof_line: str, clis: Mapping[str, str | None], caches: Mapping[str, tuple[Path, str, int]], chains: Sequence[str]
) -> str:
    cli_s = " ".join(f"{n}={'ok' if p is not None else 'missing'}" for n, p in clis.items())
    cache_s = " ".join(f"{a}={st}({n})" if st == "ok" else f"{a}={st}" for a, (_, st, n) in caches.items())
    head = f"profiles: {prof_line}\nclis: {cli_s}\ncaches: {cache_s}"
    return f"{head}\nfallback: {chains[0]} (runnable: {chains[1]})\nstatus: {chains[2]}\n"


def run_doctor(ctx: DoctorContext) -> tuple[bool, dict[str, object], str]:
    """Verify installed CLIs, local model caches, profiles validity, and fallback chain."""
    prof_info, task, prof_line = _check_profiles(ctx.profiles_path, ctx.task_name)
    clis = {name: _find_cli(name) for name in _DOCTOR_CLIS}
    caches = {agent: profiles.inspect_model_cache(agent) for agent in limits.SELECTABLE_AGENTS}
    chain, runnable, scores = _fallback_info(ctx, task, clis)
    clis_ok = any(clis[a] is not None for a in limits.SELECTABLE_AGENTS)
    ok = bool(prof_info["ok"]) and clis_ok and all(st != "invalid" for _, st, _ in caches.values()) and bool(runnable)
    rows = [pick.score_row(s, include_resets_at=True) for s in scores]
    fb: dict[str, object] = {"ok": bool(runnable), "override": override_payload(ctx.override), "chain": chain}
    fb["runnable_chain"], fb["scores"] = runnable, rows
    cli_m = {n: {"installed": p is not None, "path": p} for n, p in clis.items()}
    cache_m = {a: {"status": st, "path": str(p), "slug_count": n} for a, (p, st, n) in caches.items()}
    data: dict[str, object] = {"ok": ok, "profiles": prof_info, "clis": cli_m, "model_caches": cache_m}
    data["fallback_chain"] = fb
    ch = (" -> ".join(chain) or "none", " -> ".join(runnable) or "none", "ok" if ok else "fail")
    return ok, data, _format_text(prof_line, clis, caches, ch)
