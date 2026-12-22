# Copyright 2026 ntwest
"""Tests for refreshing a stale or missing limit file."""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING

from agent_practice_quota_select.refresh import ensure_fresh
from tests.conftest import NOW, OLD, Recorder, fresh_all, write_limits

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_quota_select.limits import QuotaAgent


def test_stale_file_runs_collector_once(tmp_path: Path) -> None:
    """Only the stale agent's collector runs, and only once."""
    fresh_all(tmp_path)
    write_limits(tmp_path, "grok", used=0.35, resets=NOW + timedelta(hours=91.9), fetched=OLD, label="Weekly")
    run = Recorder()
    for agent in ("claude", "codex", "grok"):
        ensure_fresh(agent, tmp_path, NOW, run)
    assert run.calls == ["grok"]


def test_ensure_fresh_reloads_after_collector(tmp_path: Path) -> None:
    """A collector that rewrites the file makes the reloaded limits current."""
    write_limits(tmp_path, "grok", used=0.35, resets=NOW + timedelta(hours=9), fetched=OLD, label="Weekly")

    def run(agent: QuotaAgent) -> None:
        write_limits(tmp_path, agent, used=0.2, resets=NOW + timedelta(hours=9), fetched=NOW, label="Weekly")

    limits = ensure_fresh("grok", tmp_path, NOW, run)
    assert limits is not None
    assert limits.fetched_at == NOW


def test_missing_file_runs_collector(tmp_path: Path) -> None:
    """A missing file triggers one collector run and returns None if nothing appears."""
    run = Recorder()
    assert ensure_fresh("claude", tmp_path, NOW, run) is None
    assert run.calls == ["claude"]
