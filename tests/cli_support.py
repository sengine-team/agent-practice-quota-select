# Copyright 2026 ntwest
"""Helpers shared by the command-line tests."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, cast

from agent_practice_quota_select.cli import main
from tests.conftest import NOW, Recorder, as_object_dict

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def hide_model_caches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Point every model cache at a missing file."""
    missing = tmp_path / "missing-models.json"
    for name in ("CLAUDE_MODELS_CACHE", "CODEX_MODELS_CACHE", "GROK_MODELS_CACHE", "AGY_MODELS_CACHE"):
        monkeypatch.setenv(name, str(missing))


def run_json(
    argv: list[str], capsys: pytest.CaptureFixture[str], run: Recorder | None = None
) -> tuple[int, dict[str, object]]:
    """Run ``main`` and parse its JSON output."""
    code = main(argv, run=run or Recorder(), clock=lambda: NOW)
    return code, as_object_dict(cast("object", json.loads(capsys.readouterr().out)))
