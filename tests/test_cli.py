# Copyright 2026 ntwest
"""Tests for the pick and status commands, including collector and override wiring."""

from __future__ import annotations

import json
import subprocess
from datetime import timedelta
from typing import TYPE_CHECKING, cast

import pytest

from agent_practice_quota_select.cli import DEFAULT_PROFILES, main
from tests.conftest import (
    NOW,
    OLD,
    PROFILES,
    Recorder,
    as_object_dict,
    fresh_all,
    install_override_command,
    pick,
    score_skips,
    setup_profiles,
    write_limits,
)

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture(autouse=True)
def isolated_commands(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep CLI tests independent of the installed Agent Quota command and its state."""
    monkeypatch.setenv("PATH", str(tmp_path))


def test_pick_json_shape(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """The pick JSON carries the fields downstream callers read."""
    cache, profiles = setup_profiles(tmp_path)
    fresh_all(cache)
    code, result = pick(cache, profiles, "tmp-cleanup", Recorder(), capsys)
    assert code == 0
    assert result["agent"] == "claude"
    assert result["kind"] == "claude"
    assert result["flags"] == ["--dangerously-skip-permissions", "--model", "claude-sonnet-5-5"]
    assert result["model"] == "claude-sonnet-5-5"
    assert result["effort"] is None
    assert result["task"] == "tmp-cleanup"
    assert result["cwd"] == str(tmp_path)
    assert result["prompt"] == str(tmp_path / "prompts" / "tmp-cleanup.md")
    assert result["sandbox"] is True
    assert result["reason"] == "claude: 11% left, 4.8h to reset, score 2.28"
    assert score_skips(result) == {"claude": None, "codex": None, "grok": None}


def test_pick_notification_flags_only_yolo(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A task with no models gets just the yolo flag, and null cwd, prompt and model."""
    cache, profiles = setup_profiles(tmp_path)
    fresh_all(cache)
    code, result = pick(cache, profiles, "notification", Recorder(), capsys)
    assert code == 0
    assert result["flags"] == ["--dangerously-skip-permissions"]
    assert result["model"] is None
    assert result["cwd"] is None
    assert result["prompt"] is None
    assert result["sandbox"] is False


def test_pick_no_agent_exits_3(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """With no limit files at all, pick exits 3 and reports every reason."""
    cache, profiles = setup_profiles(tmp_path)
    code, result = pick(cache, profiles, "tmp-cleanup", Recorder(), capsys)
    assert code == 3
    assert result["agent"] is None
    assert score_skips(result) == {"claude": "no limits", "codex": "no limits", "grok": "no limits"}
    assert result["reason"] == "no agent qualifies: claude: no limits; codex: no limits; grok: no limits"


def test_pick_respects_task_agents(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A task limited to codex picks codex even when claude scores higher."""
    cache, profiles = setup_profiles(tmp_path)
    fresh_all(cache)
    code, result = pick(cache, profiles, "codex-only", Recorder(), capsys)
    assert code == 0
    assert result["agent"] == "codex"
    assert result["flags"] == ["--yolo"]
    assert list(score_skips(result)) == ["codex"]


def test_active_override_precedes_task_scoring(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """An explicit provider and model win before quota eligibility or task scoring."""
    cache, profiles = setup_profiles(tmp_path)
    install_override_command(tmp_path, '{"active":true,"agent":"codex","model":"gpt-6.2-sol"}')
    run = Recorder()
    code, result = pick(cache, profiles, "tmp-cleanup", run, capsys)
    assert code == 0
    assert result["agent"] == result["kind"] == "codex"
    assert result["model"] == "gpt-6.2-sol"
    assert result["flags"] == ["--yolo", "-m", "gpt-6.2-sol", "-c", "model_reasoning_effort=low"]
    assert result["prompt"] == str(tmp_path / "prompts" / "tmp-cleanup.md")
    assert result["sandbox"] is True
    assert result["scores"] == []
    argv = (tmp_path / "agent-quota.args").read_text(encoding="utf-8").splitlines()
    assert argv == ["override", "show", "--json", "--no-refresh", "--cache", str(cache)]
    assert main(["status", "--cache", str(cache)], run=run, clock=lambda: NOW) == 0
    assert capsys.readouterr().out == "temporary quota override: codex gpt-6.2-sol\n"
    assert run.calls == []


def test_provider_only_override_can_pick_outside_profile(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """An active provider can win even when the task restricts normal scoring to another agent."""
    cache, profiles = setup_profiles(tmp_path)
    fresh_all(cache)
    install_override_command(tmp_path, '{"active":true,"agent":"claude"}')
    code, result = pick(cache, profiles, "codex-only", Recorder(), capsys)
    assert (code, result["agent"], result["model"]) == (0, "claude", None)


@pytest.mark.parametrize("override", [False, True])
def test_build_pick_grok_uses_explicit_model_and_effort(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    *,
    override: bool,
) -> None:
    """Grok build picks carry the same launch pair with or without a legacy override."""
    if override:
        install_override_command(tmp_path, '{"active":true,"agent":"grok","model":"grok-4.7"}')
    else:
        write_limits(tmp_path, "grok", used=0.1, resets=NOW + timedelta(hours=2), fetched=NOW, label="Weekly")
    code, result = pick(tmp_path, DEFAULT_PROFILES, "build", Recorder(), capsys)
    assert (code, result["agent"], result["model"], result["effort"]) == (0, "grok", "grok-4.7", "high")
    assert result["flags"] == ["--always-approve", "-m", "grok-4.7", "--effort", "high"]


@pytest.mark.parametrize("reason", ["expired", "exhausted"])
def test_inactive_override_uses_task_scoring(tmp_path: Path, capsys: pytest.CaptureFixture[str], reason: str) -> None:
    """Agent Quota's expiry or exhaustion result restores the normal selection."""
    cache, profiles = setup_profiles(tmp_path)
    fresh_all(cache)
    install_override_command(tmp_path, json.dumps({"active": False, "agent": "codex", "reason": reason}))
    code, result = pick(cache, profiles, "tmp-cleanup", Recorder(), capsys)
    assert code == 0
    assert result["agent"] == "claude"


@pytest.mark.parametrize(
    "error",
    [FileNotFoundError("collector"), subprocess.TimeoutExpired("collector", 30)],
    ids=["missing", "timeout"],
)
def test_failing_collector_scores_stale(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    error: Exception,
) -> None:
    """A collector that is missing or times out leaves the old file, scored stale."""
    cache, profiles = setup_profiles(tmp_path)
    fresh_all(cache)
    write_limits(cache, "claude", used=0.89, resets=NOW + timedelta(hours=4.82), fetched=OLD)
    run = Recorder(error)
    code, result = pick(cache, profiles, "tmp-cleanup", run, capsys)
    assert code == 0
    assert run.calls == ["claude"]
    assert score_skips(result)["claude"] == "stale"
    assert result["agent"] == "grok"


def test_collector_leaves_file_stale(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A collector that succeeds without updating the file still scores stale."""
    cache, profiles = setup_profiles(tmp_path)
    fresh_all(cache)
    write_limits(cache, "codex", used=0.05, resets=NOW + timedelta(hours=153.9), fetched=OLD)
    run = Recorder()
    code, result = pick(cache, profiles, "tmp-cleanup", run, capsys)
    assert code == 0
    assert run.calls == ["codex"]
    assert score_skips(result)["codex"] == "stale"


def test_no_refresh_skips_collector(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """--no-refresh scores existing files without running any collector."""
    cache, profiles = setup_profiles(tmp_path)
    fresh_all(cache)
    write_limits(cache, "claude", used=0.89, resets=NOW + timedelta(hours=4.82), fetched=OLD)
    run = Recorder()
    code = main(
        ["pick", "--task", "tmp-cleanup", "--profiles", str(profiles), "--cache", str(cache), "--no-refresh"],
        run=run,
        clock=lambda: NOW,
    )
    result = as_object_dict(cast("object", json.loads(capsys.readouterr().out)))
    assert code == 0
    assert run.calls == []
    assert score_skips(result)["claude"] == "stale"
    assert result["agent"] == "grok"


def test_unsandboxed_agent_reported(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Sandbox is false when the chosen agent's model entry says it failed the check."""
    cache, profiles = setup_profiles(tmp_path)
    profiles.write_text(
        PROFILES.replace(
            'models.claude = { model = "claude-sonnet-5-5" }',
            'models.claude = { model = "m", sandbox = false }',
        ),
        encoding="utf-8",
    )
    fresh_all(cache)
    _, result = pick(cache, profiles, "tmp-cleanup", Recorder(), capsys)
    assert result["agent"] == "claude"
    assert result["sandbox"] is False


def test_unknown_task_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """An unknown task name is a usage error, not a pick failure."""
    cache, profiles = setup_profiles(tmp_path)
    code = main(["pick", "--task", "nope", "--profiles", str(profiles), "--cache", str(cache)], run=Recorder())
    assert code == 2
    assert "unknown task" in capsys.readouterr().err


def test_pick_uses_bundled_profiles_and_xdg_override(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Without --profiles, pick uses XDG override if present and falls back to bundled profiles."""
    cache = tmp_path / "cache"
    cache.mkdir()
    fresh_all(cache)
    xdg = tmp_path / "xdg"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))

    code = main(["pick", "--task", "build", "--cache", str(cache), "--no-refresh"], run=Recorder(), clock=lambda: NOW)
    assert code == 0
    bundled = as_object_dict(cast("object", json.loads(capsys.readouterr().out)))
    assert bundled["agent"] == "claude"
    assert bundled["kind"] == "claude"
    assert bundled["model"] is None

    override_dir = xdg / "agent-practice-quota-select"
    override_dir.mkdir(parents=True)
    (override_dir / "profiles.toml").write_text('[tasks.build]\nagents = ["codex"]\n', encoding="utf-8")
    code = main(["pick", "--task", "build", "--cache", str(cache), "--no-refresh"], run=Recorder(), clock=lambda: NOW)
    assert code == 0
    overridden = as_object_dict(cast("object", json.loads(capsys.readouterr().out)))
    assert overridden["agent"] == "codex"


def test_status_lines(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Status prints one line per selectable agent (claude, codex, grok, agy) with its score or skip reason."""
    fresh_all(tmp_path)
    (tmp_path / "grok-limits.json").unlink()
    code = main(["status", "--cache", str(tmp_path)], run=Recorder(), clock=lambda: NOW)
    lines = capsys.readouterr().out.splitlines()
    assert code == 0
    assert len(lines) == 4
    assert lines[0].split() == ["claude", "11%", "4.8h", "2.28"]
    assert lines[1].split() == ["codex", "95%", "153.9h", "0.62"]
    assert lines[2].split() == ["grok", "-%", "-h", "-", "no", "limits"]
    assert lines[3].split() == ["agy", "-%", "-h", "-", "no", "limits"]


def _hide_model_caches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    missing = tmp_path / "missing-models.json"
    for name in ("CLAUDE_MODELS_CACHE", "CODEX_MODELS_CACHE", "GROK_MODELS_CACHE", "AGY_MODELS_CACHE"):
        monkeypatch.setenv(name, str(missing))


def test_pick_strength_and_effort_fill_an_unpinned_task(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """--strength and --effort fill the winner when the task leaves model and effort unset."""
    cache = tmp_path / "cache"
    cache.mkdir()
    fresh_all(cache)
    _hide_model_caches(tmp_path, monkeypatch)
    code = main(
        [
            "pick",
            "--task",
            "notification",
            "--profiles",
            str(DEFAULT_PROFILES),
            "--cache",
            str(cache),
            "--no-refresh",
            "--strength",
            "frontier",
            "--effort",
            "high",
        ],
        run=Recorder(),
        clock=lambda: NOW,
    )
    result = as_object_dict(cast("object", json.loads(capsys.readouterr().out)))
    assert code == 0
    assert result["agent"] == "claude"
    assert result["model"] == "claude-fable-5-2"
    assert result["effort"] == "high"
    assert result["flags"] == ["--dangerously-skip-permissions", "--model", "claude-fable-5-2", "--effort", "high"]


def test_pick_strength_does_not_replace_a_task_model(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A task model pin survives --strength frontier; unset effort still takes --effort."""
    cache = tmp_path / "cache"
    cache.mkdir()
    fresh_all(cache)
    _hide_model_caches(tmp_path, monkeypatch)
    code = main(
        [
            "pick",
            "--task",
            "knowledge-review",
            "--profiles",
            str(DEFAULT_PROFILES),
            "--cache",
            str(cache),
            "--no-refresh",
            "--strength",
            "frontier",
            "--effort",
            "low",
        ],
        run=Recorder(),
        clock=lambda: NOW,
    )
    result = as_object_dict(cast("object", json.loads(capsys.readouterr().out)))
    assert code == 0
    assert result["model"] == "claude-opus-5-5"
    assert result["effort"] == "low"


def test_research_agy_pin_survives_frontier_strength(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The research Neon pin stays when an override selects agy and frontier is requested."""
    cache = tmp_path / "cache"
    cache.mkdir()
    install_override_command(tmp_path, '{"active":true,"agent":"agy"}')
    _hide_model_caches(tmp_path, monkeypatch)
    code = main(
        [
            "pick",
            "--task",
            "research",
            "--profiles",
            str(DEFAULT_PROFILES),
            "--cache",
            str(cache),
            "--no-refresh",
            "--strength",
            "frontier",
            "--effort",
            "high",
        ],
        run=Recorder(),
        clock=lambda: NOW,
    )
    result = as_object_dict(cast("object", json.loads(capsys.readouterr().out)))
    assert code == 0
    assert result["agent"] == "agy"
    assert result["model"] == "gemini-4-neon-high"
    assert result["effort"] == "high"
    assert result["scores"] == []


def test_pick_rejects_unknown_strength() -> None:
    """An unknown strength is rejected before profiles are read."""
    with pytest.raises(SystemExit) as caught:
        main(["pick", "--task", "build", "--strength", "ultra"])
    assert caught.value.code == 2


@pytest.mark.parametrize(
    ("flag", "table", "value"),
    [
        ("--effort", "[effort.low]\nclaude = 1\n", "low"),
        ("--strength", "[strength.fast]\nclaude = 1\n", "fast"),
    ],
)
def test_bad_strength_or_effort_table_exits_2(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    flag: str,
    table: str,
    value: str,
) -> None:
    """A bad strength or effort table is a profiles error, exit 2, with no traceback."""
    profiles = tmp_path / "profiles.toml"
    profiles.write_text(f'[tasks.notification]\nagents = ["claude"]\n{table}', encoding="utf-8")
    code = main(
        [
            "pick",
            "--task",
            "notification",
            "--profiles",
            str(profiles),
            "--cache",
            str(tmp_path),
            "--no-refresh",
            flag,
            value,
        ],
        run=Recorder(),
        clock=lambda: NOW,
    )
    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    assert captured.err.startswith("agent-practice-quota-select:")
    assert "Traceback" not in captured.err
