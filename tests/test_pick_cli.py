# Copyright 2026 ntwest
"""Tests for refresh, pick_agent, and the CLI pick/status commands, with no real collectors."""

from __future__ import annotations

import json
import shlex
import subprocess
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, cast

import pytest

from agent_practice_quota_select.cli import DEFAULT_PROFILES, main
from agent_practice_quota_select.limits import DefaultUsageDirs
from agent_practice_quota_select.pick import pick_agent
from agent_practice_quota_select.profiles import ModelChoice, Task
from agent_practice_quota_select.refresh import ensure_fresh
from tests.conftest import write_limits

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_quota_select.limits import QuotaAgent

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


@pytest.fixture(autouse=True)
def isolated_commands(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep CLI tests independent of the installed Agent Quota command and its state."""
    monkeypatch.setenv("PATH", str(tmp_path))


def _install_override_command(tmp_path: Path, payload: str) -> None:
    command = tmp_path / "agent-quota"
    script = f"#!/bin/sh\nprintf '%s\\n' \"$@\" > \"$0.args\"\nprintf '%s\\n' {shlex.quote(payload)}\n"
    command.write_text(script, encoding="utf-8")
    command.chmod(0o755)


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


def _fresh_all(cache: Path) -> None:
    write_limits(cache, "claude", used=0.89, resets=NOW + timedelta(hours=4.82), fetched=NOW)
    write_limits(cache, "codex", used=0.05, resets=NOW + timedelta(hours=153.9), fetched=NOW)
    write_limits(cache, "grok", used=0.35, resets=NOW + timedelta(hours=91.9), fetched=NOW, label="Weekly")


def _setup(tmp_path: Path) -> tuple[Path, Path]:
    cache = tmp_path / "cache"
    cache.mkdir()
    profiles = tmp_path / "profiles.toml"
    profiles.write_text(PROFILES, encoding="utf-8")
    return cache, profiles


def _as_object_dict(value: object) -> dict[str, object]:
    assert isinstance(value, dict)
    return {str(k): v for k, v in cast("dict[object, object]", value).items()}


def _pick(
    cache: Path,
    profiles: Path,
    task: str,
    run: Recorder,
    capsys: pytest.CaptureFixture[str],
) -> tuple[int, dict[str, object]]:
    code = main(
        ["pick", "--task", task, "--profiles", str(profiles), "--cache", str(cache)],
        run=run,
        clock=lambda: NOW,
    )
    return code, _as_object_dict(cast("object", json.loads(capsys.readouterr().out)))


def _scores(result: dict[str, object]) -> dict[str, object]:
    rows = result["scores"]
    assert isinstance(rows, list)
    out: dict[str, object] = {}
    for row in cast("list[object]", rows):
        fields = _as_object_dict(row)
        out[str(fields["agent"])] = fields["skipped"]
    return out


def test_stale_file_runs_collector_once(tmp_path: Path) -> None:
    """Only the stale agent's collector runs, and only once."""
    _fresh_all(tmp_path)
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


def test_pick_json_shape(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """The pick JSON carries the fields downstream callers read."""
    cache, profiles = _setup(tmp_path)
    _fresh_all(cache)
    code, result = _pick(cache, profiles, "tmp-cleanup", Recorder(), capsys)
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
    assert isinstance(result["reason"], str)
    assert _scores(result) == {"claude": None, "codex": None, "grok": None}


def test_pick_notification_flags_only_yolo(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A task with no models gets just the yolo flag, and null cwd, prompt and model."""
    cache, profiles = _setup(tmp_path)
    _fresh_all(cache)
    code, result = _pick(cache, profiles, "notification", Recorder(), capsys)
    assert code == 0
    assert result["flags"] == ["--dangerously-skip-permissions"]
    assert result["model"] is None
    assert result["cwd"] is None
    assert result["prompt"] is None
    assert result["sandbox"] is False


def test_pick_no_agent_exits_3(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """With no limit files at all, pick exits 3 and reports every reason."""
    cache, profiles = _setup(tmp_path)
    code, result = _pick(cache, profiles, "tmp-cleanup", Recorder(), capsys)
    assert code == 3
    assert result["agent"] is None
    assert _scores(result) == {"claude": "no limits", "codex": "no limits", "grok": "no limits"}
    assert isinstance(result["reason"], str)


def test_pick_respects_task_agents(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A task limited to codex picks codex even when claude scores higher."""
    cache, profiles = _setup(tmp_path)
    _fresh_all(cache)
    code, result = _pick(cache, profiles, "codex-only", Recorder(), capsys)
    assert code == 0
    assert result["agent"] == "codex"
    assert result["flags"] == ["--yolo"]
    assert list(_scores(result)) == ["codex"]


def test_active_override_precedes_task_scoring(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """An explicit provider and model win before quota eligibility or task scoring."""
    cache, profiles = _setup(tmp_path)
    _install_override_command(tmp_path, '{"active":true,"agent":"codex","model":"gpt-6.2-sol"}')
    run = Recorder()
    code, result = _pick(cache, profiles, "tmp-cleanup", run, capsys)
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
    cache, profiles = _setup(tmp_path)
    _fresh_all(cache)
    _install_override_command(tmp_path, '{"active":true,"agent":"claude"}')
    code, result = _pick(cache, profiles, "codex-only", Recorder(), capsys)
    assert (code, result["agent"], result["model"]) == (0, "claude", None)


@pytest.mark.parametrize("override", [False, True])
def test_build_pick_grok_uses_explicit_model_and_effort(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], *, override: bool
) -> None:
    """Grok build picks carry the same launch pair with or without a legacy override."""
    if override:
        _install_override_command(tmp_path, '{"active":true,"agent":"grok","model":"grok-4.7"}')
    else:
        write_limits(tmp_path, "grok", used=0.1, resets=NOW + timedelta(hours=2), fetched=NOW, label="Weekly")
    code, result = _pick(tmp_path, DEFAULT_PROFILES, "build", Recorder(), capsys)
    assert (code, result["agent"], result["model"], result["effort"]) == (0, "grok", "grok-4.7", "high")
    assert result["flags"] == ["--always-approve", "-m", "grok-4.7", "--effort", "high"]


@pytest.mark.parametrize("reason", ["expired", "exhausted"])
def test_inactive_override_uses_task_scoring(tmp_path: Path, capsys: pytest.CaptureFixture[str], reason: str) -> None:
    """Agent Quota's expiry or exhaustion result restores the normal selection."""
    cache, profiles = _setup(tmp_path)
    _fresh_all(cache)
    _install_override_command(tmp_path, json.dumps({"active": False, "agent": "codex", "reason": reason}))
    code, result = _pick(cache, profiles, "tmp-cleanup", Recorder(), capsys)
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
    cache, profiles = _setup(tmp_path)
    _fresh_all(cache)
    write_limits(cache, "claude", used=0.89, resets=NOW + timedelta(hours=4.82), fetched=OLD)
    run = Recorder(error)
    code, result = _pick(cache, profiles, "tmp-cleanup", run, capsys)
    assert code == 0
    assert run.calls == ["claude"]
    assert _scores(result)["claude"] == "stale"
    assert result["agent"] == "grok"


def test_collector_leaves_file_stale(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A collector that succeeds without updating the file still scores stale."""
    cache, profiles = _setup(tmp_path)
    _fresh_all(cache)
    write_limits(cache, "codex", used=0.05, resets=NOW + timedelta(hours=153.9), fetched=OLD)
    run = Recorder()
    code, result = _pick(cache, profiles, "tmp-cleanup", run, capsys)
    assert code == 0
    assert run.calls == ["codex"]
    assert _scores(result)["codex"] == "stale"


def test_no_refresh_skips_collector(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """--no-refresh scores existing files without running any collector."""
    cache, profiles = _setup(tmp_path)
    _fresh_all(cache)
    write_limits(cache, "claude", used=0.89, resets=NOW + timedelta(hours=4.82), fetched=OLD)
    run = Recorder()
    code = main(
        ["pick", "--task", "tmp-cleanup", "--profiles", str(profiles), "--cache", str(cache), "--no-refresh"],
        run=run,
        clock=lambda: NOW,
    )
    result = _as_object_dict(cast("object", json.loads(capsys.readouterr().out)))
    assert code == 0
    assert run.calls == []
    assert _scores(result)["claude"] == "stale"
    assert result["agent"] == "grok"


def test_unsandboxed_agent_reported(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Sandbox is false when the chosen agent's model entry says it failed the check."""
    cache, profiles = _setup(tmp_path)
    profiles.write_text(
        PROFILES.replace(
            'models.claude = { model = "claude-sonnet-5-5" }', 'models.claude = { model = "m", sandbox = false }'
        ),
        encoding="utf-8",
    )
    _fresh_all(cache)
    _, result = _pick(cache, profiles, "tmp-cleanup", Recorder(), capsys)
    assert result["agent"] == "claude"
    assert result["sandbox"] is False


def test_unknown_task_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """An unknown task name is a usage error, not a pick failure."""
    cache, profiles = _setup(tmp_path)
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
    _fresh_all(cache)
    xdg = tmp_path / "xdg"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))

    code = main(["pick", "--task", "build", "--cache", str(cache), "--no-refresh"], run=Recorder(), clock=lambda: NOW)
    assert code == 0
    bundled = _as_object_dict(cast("object", json.loads(capsys.readouterr().out)))
    assert bundled["agent"] == "claude"
    assert bundled["kind"] == "claude"
    assert bundled["model"] is None

    override_dir = xdg / "agent-practice-quota-select"
    override_dir.mkdir(parents=True)
    (override_dir / "profiles.toml").write_text('[tasks.build]\nagents = ["codex"]\n', encoding="utf-8")
    code = main(["pick", "--task", "build", "--cache", str(cache), "--no-refresh"], run=Recorder(), clock=lambda: NOW)
    assert code == 0
    overridden = _as_object_dict(cast("object", json.loads(capsys.readouterr().out)))
    assert overridden["agent"] == "codex"


def test_pick_agent_default_choice_fallback(tmp_path: Path) -> None:
    """pick_agent merges fallback model and effort when the task omits them."""
    _fresh_all(tmp_path)
    task = Task(
        name="custom",
        agents=("claude", "codex"),
        min_left_pct=3.0,
        models={},
        prompt=None,
        cwd=None,
        sandbox=False,
    )
    result = pick_agent(
        task,
        DefaultUsageDirs(cache_dir=tmp_path),
        NOW,
        Recorder(),
        default_choice=lambda _agent: ModelChoice("claude-opus-5-5", "medium"),
    )
    assert result["agent"] == "claude"
    assert result["model"] == "claude-opus-5-5"
    assert result["effort"] == "medium"


def test_status_lines(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Status prints one line per selectable agent (claude, codex, grok, agy) with its score or skip reason."""
    _fresh_all(tmp_path)
    (tmp_path / "grok-limits.json").unlink()
    code = main(["status", "--cache", str(tmp_path)], run=Recorder(), clock=lambda: NOW)
    lines = capsys.readouterr().out.splitlines()
    assert code == 0
    assert len(lines) == 4
    assert lines[0].split() == ["claude", "11%", "4.8h", "2.28"]
    assert lines[1].split() == ["codex", "95%", "153.9h", "0.62"]
    assert lines[2].split() == ["grok", "-%", "-h", "-", "no", "limits"]
    assert lines[3].split() == ["agy", "-%", "-h", "-", "no", "limits"]
