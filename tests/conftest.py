# Copyright 2026 ntwest
"""Shared helpers for agent-practice-quota-select tests."""

from __future__ import annotations

import json
import os
import shlex
import sys
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, cast

from agent_practice_quota_select.cli import main

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    import pytest

    from agent_practice_quota_select.limits import QuotaAgent


def write_limits(
    cache_dir: Path,
    agent: QuotaAgent,
    *,
    used: float,
    resets: datetime,
    fetched: datetime,
    label: str = "Weekly (7-day)",
    title: str | None = None,
    extra: Sequence[Mapping[str, object]] = (),
) -> Path:
    """Write ``<agent>-limits.json`` in the shape the collectors write; ``used`` is a 0-1 fraction."""
    entry: dict[str, object] = {"label": label, "percent": used, "resetsAt": resets.isoformat()}
    if title is not None:
        entry["title"] = title
    limits = [entry, *extra]
    path = cache_dir / f"{agent}-limits.json"
    path.write_text(json.dumps({"fetchedAtMs": int(fetched.timestamp() * 1000), "limits": limits}), encoding="utf-8")
    return path


NOW = datetime(2026, 11, 5, 3, 11, tzinfo=UTC)
OLD = NOW - timedelta(hours=2)
PROFILES = """\
[tasks.notification]
agents = ["claude", "codex", "grok"]
min_left_pct = 3

[tasks.tmp-cleanup]
agents = ["claude", "codex", "grok"]
min_left_pct = 3
prompt = "prompts/tmp-cleanup.md"
cwd = "."
sandbox = true
models.claude = { model = "claude-sonnet-5-5" }
models.codex = { model = "gpt-6.1-sol", effort = "low" }
models.grok = { model = "grok-4.7" }

[tasks.codex-only]
agents = ["codex"]
"""


class Recorder:
    """A fake collector that records calls and can rewrite files or fail."""

    def __init__(self, error: Exception | None = None) -> None:
        """Record calls; raise ``error`` from each call when given."""
        self.calls: list[QuotaAgent] = []
        self.error: Exception | None = error

    def __call__(self, agent: QuotaAgent) -> None:
        """Record the call, then fail if an error was set."""
        self.calls.append(agent)
        if self.error is not None:
            raise self.error


def fresh_all(cache: Path) -> None:
    """Write fresh Claude, Codex and Grok weekly windows used by the pick cases."""
    write_limits(cache, "claude", used=0.89, resets=NOW + timedelta(hours=4.82), fetched=NOW)
    write_limits(cache, "codex", used=0.05, resets=NOW + timedelta(hours=153.9), fetched=NOW)
    write_limits(cache, "grok", used=0.35, resets=NOW + timedelta(hours=91.9), fetched=NOW, label="Weekly")


def setup_profiles(tmp_path: Path) -> tuple[Path, Path]:
    """Create an empty cache directory and the shared task file."""
    cache = tmp_path / "cache"
    cache.mkdir()
    profiles = tmp_path / "profiles.toml"
    profiles.write_text(PROFILES, encoding="utf-8")
    return cache, profiles


def as_object_dict(value: object) -> dict[str, object]:
    """Narrow a JSON object to a string-keyed dict."""
    assert isinstance(value, dict)
    return {str(key): item for key, item in cast("dict[object, object]", value).items()}


def pick(
    cache: Path,
    profiles: Path,
    task: str,
    run: Recorder,
    capsys: pytest.CaptureFixture[str],
) -> tuple[int, dict[str, object]]:
    """Run ``pick`` through ``main`` and return the exit code plus parsed JSON."""
    code = main(
        ["pick", "--task", task, "--profiles", str(profiles), "--cache", str(cache)],
        run=run,
        clock=lambda: NOW,
    )
    return code, as_object_dict(cast("object", json.loads(capsys.readouterr().out)))


def score_skips(result: dict[str, object]) -> dict[str, object]:
    """Map each score row's agent to its skip reason."""
    rows = result["scores"]
    assert isinstance(rows, list)
    out: dict[str, object] = {}
    for row in cast("list[object]", rows):
        fields = as_object_dict(row)
        out[str(fields["agent"])] = fields["skipped"]
    return out


def install_override_command(tmp_path: Path, payload: str) -> None:
    """Install a stub ``agent-quota`` that prints ``payload`` and records its arguments."""
    command = tmp_path / "agent-quota"
    script = f"#!/bin/sh\nprintf '%s\\n' \"$@\" > \"$0.args\"\nprintf '%s\\n' {shlex.quote(payload)}\n"
    command.write_text(script, encoding="utf-8")
    command.chmod(0o755)
    if os.name != "nt":
        return
    # Windows CreateProcess ignores a shebang. A .cmd shim is what shutil.which finds.
    helper = tmp_path / "_agent_quota_stub.py"
    helper.write_text(
        "import pathlib, sys\n"
        "pathlib.Path(__file__).with_name('agent-quota.args').write_text("
        "'\\n'.join(sys.argv[1:]) + ('\\n' if len(sys.argv) > 1 else ''), encoding='utf-8')\n"
        f"sys.stdout.write({payload!r} + '\\n')\n",
        encoding="utf-8",
    )
    launcher = tmp_path / "agent-quota.cmd"
    launcher.write_text(f'@echo off\r\n"{sys.executable}" "{helper}" %*\r\n', encoding="utf-8")
