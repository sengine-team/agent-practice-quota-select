# Copyright 2026 ntwest
"""Tests for reading limit files and UsageDirs."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

from agent_practice_quota_select.limits import (
    DefaultUsageDirs,
    UsageDirs,
    as_quota_agent,
    as_selectable_agent,
    default_usage_dirs,
    load_limits,
)
from tests.conftest import write_limits

if TYPE_CHECKING:
    from pathlib import Path

NOW = datetime(2026, 11, 5, 3, 11, tzinfo=UTC)


def test_load_limits_reads_real_shape(tmp_path: Path) -> None:
    """A collector-shaped file loads with fraction used and aware datetimes."""
    write_limits(tmp_path, "claude", used=0.89, resets=NOW + timedelta(hours=5), fetched=NOW, title="T")
    loaded = load_limits(tmp_path, "claude")
    assert loaded is not None
    assert loaded.agent == "claude"
    assert loaded.fetched_at == NOW
    assert loaded.limits[0].used == 0.89
    assert loaded.limits[0].resets_at == NOW + timedelta(hours=5)
    assert loaded.limits[0].title == "T"


def test_load_limits_missing_empty_invalid(tmp_path: Path) -> None:
    """Missing, empty and malformed files all give None."""
    assert load_limits(tmp_path, "codex") is None
    path = tmp_path / "codex-limits.json"
    path.write_text("", encoding="utf-8")
    assert load_limits(tmp_path, "codex") is None
    path.write_text("{", encoding="utf-8")
    assert load_limits(tmp_path, "codex") is None
    path.write_text('{"fetchedAtMs": 1, "limits": [{"label": 3}]}', encoding="utf-8")
    assert load_limits(tmp_path, "codex") is None


@pytest.mark.parametrize("bad", ["NaN", "Infinity", "-Infinity"])
def test_load_limits_rejects_non_finite_numbers(tmp_path: Path, bad: str) -> None:
    """A NaN or infinite percent or fetch time makes the whole file invalid."""
    path = tmp_path / "claude-limits.json"
    resets = (NOW + timedelta(hours=5)).isoformat()
    path.write_text(
        f'{{"fetchedAtMs": 1, "limits": [{{"label": "Weekly (7-day)", "percent": {bad}, "resetsAt": "{resets}"}}]}}',
        encoding="utf-8",
    )
    assert load_limits(tmp_path, "claude") is None
    path.write_text(
        f'{{"fetchedAtMs": {bad}, "limits": [{{"label": "Weekly (7-day)", "percent": 0.5, "resetsAt": "{resets}"}}]}}',
        encoding="utf-8",
    )
    assert load_limits(tmp_path, "claude") is None


def test_default_usage_dirs_satisfies_protocol(tmp_path: Path) -> None:
    """DefaultUsageDirs points at the Omarchy cache and usage folders."""
    dirs: UsageDirs = default_usage_dirs(tmp_path)
    assert isinstance(dirs, DefaultUsageDirs)
    assert dirs.cache_dir == tmp_path / ".cache" / "omarchy" / "agent-usage"
    assert dirs.usage_dir == tmp_path / ".local" / "state" / "omarchy" / "agents" / "usage"


def test_agent_narrowing_helpers() -> None:
    """QuotaAgent includes copilot while SelectableAgent does not."""
    assert as_quota_agent("copilot") == "copilot"
    assert as_quota_agent("unknown") is None
    assert as_selectable_agent("agy") == "agy"
    assert as_selectable_agent("copilot") is None


def _rename_to_account(path: Path, digest: str) -> Path:
    """Move a written limits file to the per-account name Omarchy 4.5 collectors use."""
    target = path.with_name(f"{path.stem}-{digest}.json")
    path.rename(target)
    return target


def test_load_limits_reads_per_account_file(tmp_path: Path) -> None:
    """Omarchy 4.5 writes ``<agent>-limits-<hash>.json``; that file loads on its own."""
    path = write_limits(tmp_path, "grok", used=0.4, resets=NOW + timedelta(hours=5), fetched=NOW)
    _rename_to_account(path, "b5148b1005388579")
    loaded = load_limits(tmp_path, "grok")
    assert loaded is not None
    assert loaded.limits[0].used == 0.4


def test_load_limits_prefers_newest_fetch(tmp_path: Path) -> None:
    """With the old file and per-account files present, the newest valid fetch wins."""
    hours = timedelta(hours=5)
    newest = write_limits(tmp_path, "claude", used=0.9, resets=NOW + hours, fetched=NOW)
    _rename_to_account(newest, "newest")
    older = write_limits(tmp_path, "claude", used=0.1, resets=NOW + hours, fetched=NOW - timedelta(hours=3))
    _rename_to_account(older, "older")
    write_limits(tmp_path, "claude", used=0.2, resets=NOW + hours, fetched=NOW - timedelta(hours=1))
    loaded = load_limits(tmp_path, "claude")
    assert loaded is not None
    assert loaded.fetched_at == NOW
    assert loaded.limits[0].used == 0.9


def test_load_limits_skips_invalid_per_account_file(tmp_path: Path) -> None:
    """An invalid per-account file does not hide a valid one."""
    (tmp_path / "codex-limits-broken.json").write_text("{", encoding="utf-8")
    good = write_limits(tmp_path, "codex", used=0.3, resets=NOW + timedelta(hours=5), fetched=NOW)
    _rename_to_account(good, "good")
    loaded = load_limits(tmp_path, "codex")
    assert loaded is not None
    assert loaded.limits[0].used == 0.3


def test_load_limits_ignores_other_kinds(tmp_path: Path) -> None:
    """Other per-account caches beside the limits, such as credits, are not limits."""
    path = write_limits(tmp_path, "codex", used=0.3, resets=NOW + timedelta(hours=5), fetched=NOW)
    path.rename(tmp_path / "codex-credits-abc.json")
    assert load_limits(tmp_path, "codex") is None


def test_load_limits_falls_back_to_usage_state_dir(tmp_path: Path) -> None:
    """When cache_dir has no file, load_limits reads usage_dir/<agent>.json (limitsFetchedAt)."""
    cache_dir = tmp_path / "cache"
    usage_dir = tmp_path / "usage"
    cache_dir.mkdir()
    usage_dir.mkdir()
    payload = {
        "limitsFetchedAt": int(NOW.timestamp() * 1000),
        "limits": [
            {
                "label": "Weekly",
                "title": "Weekly",
                "percent": 0.25,
                "resetsAt": (NOW + timedelta(hours=15)).isoformat(),
            }
        ],
    }
    (usage_dir / "agy.json").write_text(json.dumps(payload), encoding="utf-8")
    loaded = load_limits(cache_dir, "agy", usage_dir=usage_dir)
    assert loaded is not None
    assert loaded.agent == "agy"
    assert loaded.limits[0].used == 0.25


def test_load_limits_synthesizes_copilot_entitlement(tmp_path: Path) -> None:
    """Copilot's empty limits array with entitlement/used synthesizes a Monthly allowance limit."""
    resets = NOW + timedelta(days=10)
    payload: dict[str, object] = {
        "fetchedAtMs": int(NOW.timestamp() * 1000),
        "limits": [],
        "entitlement": 300,
        "used": 75,
        "resetsAt": resets.isoformat(),
    }
    (tmp_path / "copilot-limits.json").write_text(json.dumps(payload), encoding="utf-8")
    loaded = load_limits(tmp_path, "copilot")
    assert loaded is not None
    assert len(loaded.limits) == 1
    assert loaded.limits[0].label == "Monthly allowance"
    assert loaded.limits[0].used == pytest.approx(0.25)
    assert loaded.limits[0].resets_at == resets
