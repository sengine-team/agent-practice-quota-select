# Copyright 2026 ntwest
"""Tests for the pick, status, and doctor commands, including exclude, override, and collector wiring."""

from __future__ import annotations

import json
import os
import subprocess
from datetime import timedelta
from typing import TYPE_CHECKING, cast

import pytest

from agent_practice_quota_select.cli import DEFAULT_PROFILES, main
from tests import conftest as cf
from tests.conftest import NOW, Recorder, as_object_dict, fresh_all, pick, score_skips, setup_profiles

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture(autouse=True)
def isolated_commands(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep CLI tests independent of the installed Agent Quota command and its state."""
    monkeypatch.setenv("PATH", str(tmp_path))


def _hide_model_caches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    missing = tmp_path / "missing-models.json"
    for name in ("CLAUDE_MODELS_CACHE", "CODEX_MODELS_CACHE", "GROK_MODELS_CACHE", "AGY_MODELS_CACHE"):
        monkeypatch.setenv(name, str(missing))


def _install_stub(tmp_path: Path, *names: str) -> None:
    for name in names:
        cmd = tmp_path / name
        cmd.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        cmd.chmod(0o755)
        if os.name == "nt":
            (tmp_path / f"{name}.cmd").write_text("@echo off\r\nexit /b 0\r\n", encoding="utf-8")


def _run_json(
    argv: list[str], capsys: pytest.CaptureFixture[str], run: Recorder | None = None
) -> tuple[int, dict[str, object]]:
    code = main(argv, run=run or Recorder(), clock=lambda: NOW)
    return code, as_object_dict(cast("object", json.loads(capsys.readouterr().out)))


def test_pick_json_shape(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """The pick JSON carries the fields downstream callers read."""
    cache, profiles = setup_profiles(tmp_path)
    fresh_all(cache)
    code, res = pick(cache, profiles, "tmp-cleanup", Recorder(), capsys)
    assert code == 0
    assert (res["agent"], res["kind"], res["model"], res["effort"]) == ("claude", "claude", "claude-sonnet-5-5", None)
    assert res["flags"] == ["--dangerously-skip-permissions", "--model", "claude-sonnet-5-5"]
    assert (res["task"], res["cwd"], res["prompt"], res["sandbox"]) == (
        "tmp-cleanup",
        str(tmp_path),
        str(tmp_path / "prompts" / "tmp-cleanup.md"),
        True,
    )
    assert res["reason"] == "claude: 11% left, 4.8h to reset, score 2.28"
    assert score_skips(res) == {"claude": None, "codex": None, "grok": None}


def test_pick_notification_flags_only_yolo(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A task with no models gets just the yolo flag, and null cwd, prompt and model."""
    cache, profiles = setup_profiles(tmp_path)
    fresh_all(cache)
    code, res = pick(cache, profiles, "notification", Recorder(), capsys)
    assert (code, res["flags"], res["model"], res["cwd"], res["prompt"], res["sandbox"]) == (
        0,
        ["--dangerously-skip-permissions"],
        None,
        None,
        None,
        False,
    )


def test_pick_no_agent_exits_3(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """With no limit files at all, pick exits 3 and reports every reason."""
    cache, profiles = setup_profiles(tmp_path)
    code, res = pick(cache, profiles, "tmp-cleanup", Recorder(), capsys)
    assert (code, res["agent"]) == (3, None)
    assert score_skips(res) == {"claude": "no limits", "codex": "no limits", "grok": "no limits"}
    assert res["reason"] == "no agent qualifies: claude: no limits; codex: no limits; grok: no limits"


def test_pick_respects_task_agents(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A task limited to codex picks codex even when claude scores higher."""
    cache, profiles = setup_profiles(tmp_path)
    fresh_all(cache)
    code, res = pick(cache, profiles, "codex-only", Recorder(), capsys)
    assert (code, res["agent"], res["flags"], list(score_skips(res))) == (0, "codex", ["--yolo"], ["codex"])


def test_active_override_precedes_task_scoring(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """An explicit provider and model win before quota eligibility or task scoring."""
    cache, profiles = setup_profiles(tmp_path)
    cf.install_override_command(tmp_path, '{"active":true,"agent":"codex","model":"gpt-6.2-sol"}')
    run = Recorder()
    code, res = pick(cache, profiles, "tmp-cleanup", run, capsys)
    assert (code, res["agent"], res["kind"], res["model"], res["sandbox"], res["scores"]) == (
        0,
        "codex",
        "codex",
        "gpt-6.2-sol",
        True,
        [],
    )
    assert res["flags"] == ["--yolo", "-m", "gpt-6.2-sol", "-c", "model_reasoning_effort=low"]
    assert res["prompt"] == str(tmp_path / "prompts" / "tmp-cleanup.md")
    argv = (tmp_path / "agent-quota.args").read_text(encoding="utf-8").splitlines()
    assert argv == ["override", "show", "--json", "--no-refresh", "--cache", str(cache)]
    assert main(["status", "--cache", str(cache)], run=run, clock=lambda: NOW) == 0
    assert capsys.readouterr().out == "temporary quota override: codex gpt-6.2-sol\n"
    assert run.calls == []


def test_provider_only_override_can_pick_outside_profile(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """An active provider can win even when the task restricts normal scoring to another agent."""
    cache, profiles = setup_profiles(tmp_path)
    fresh_all(cache)
    cf.install_override_command(tmp_path, '{"active":true,"agent":"claude"}')
    code, res = pick(cache, profiles, "codex-only", Recorder(), capsys)
    assert (code, res["agent"], res["model"]) == (0, "claude", None)


@pytest.mark.parametrize("override", [False, True])
def test_build_pick_grok_uses_explicit_model_and_effort(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], *, override: bool
) -> None:
    """Grok build picks emit unified --reasoning-effort with or without a legacy override."""
    if override:
        cf.install_override_command(tmp_path, '{"active":true,"agent":"grok","model":"grok-4.7"}')
    else:
        cf.write_limits(tmp_path, "grok", used=0.1, resets=NOW + timedelta(hours=2), fetched=NOW, label="Weekly")
    code, res = pick(tmp_path, DEFAULT_PROFILES, "build", Recorder(), capsys)
    assert (code, res["agent"], res["model"], res["effort"]) == (0, "grok", "grok-4.7", "high")
    assert res["flags"] == ["--always-approve", "-m", "grok-4.7", "--reasoning-effort", "high"]


@pytest.mark.parametrize("reason", ["expired", "exhausted"])
def test_inactive_override_uses_task_scoring(tmp_path: Path, capsys: pytest.CaptureFixture[str], reason: str) -> None:
    """Agent Quota's expiry or exhaustion result restores the normal selection."""
    cache, profiles = setup_profiles(tmp_path)
    fresh_all(cache)
    cf.install_override_command(tmp_path, json.dumps({"active": False, "agent": "codex", "reason": reason}))
    code, res = pick(cache, profiles, "tmp-cleanup", Recorder(), capsys)
    assert (code, res["agent"]) == (0, "claude")


@pytest.mark.parametrize(
    "error", [FileNotFoundError("collector"), subprocess.TimeoutExpired("collector", 30)], ids=["missing", "timeout"]
)
def test_failing_collector_scores_stale(tmp_path: Path, capsys: pytest.CaptureFixture[str], error: Exception) -> None:
    """A collector that is missing or times out leaves the old file, scored stale."""
    cache, profiles = setup_profiles(tmp_path)
    fresh_all(cache)
    cf.write_limits(cache, "claude", used=0.89, resets=NOW + timedelta(hours=4.82), fetched=cf.OLD)
    run = Recorder(error)
    code, res = pick(cache, profiles, "tmp-cleanup", run, capsys)
    assert (code, run.calls, score_skips(res)["claude"], res["agent"]) == (0, ["claude"], "stale", "grok")


def test_collector_leaves_file_stale(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A collector that succeeds without updating the file still scores stale."""
    cache, profiles = setup_profiles(tmp_path)
    fresh_all(cache)
    cf.write_limits(cache, "codex", used=0.05, resets=NOW + timedelta(hours=153.9), fetched=cf.OLD)
    run = Recorder()
    code, res = pick(cache, profiles, "tmp-cleanup", run, capsys)
    assert (code, run.calls, score_skips(res)["codex"]) == (0, ["codex"], "stale")


def test_no_refresh_skips_collector(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """--no-refresh scores existing files without running any collector."""
    cache, profiles = setup_profiles(tmp_path)
    fresh_all(cache)
    cf.write_limits(cache, "claude", used=0.89, resets=NOW + timedelta(hours=4.82), fetched=cf.OLD)
    run = Recorder()
    code, res = _run_json(
        ["pick", "--task", "tmp-cleanup", "--profiles", str(profiles), "--cache", str(cache), "--no-refresh"],
        capsys,
        run,
    )
    assert (code, run.calls, score_skips(res)["claude"], res["agent"]) == (0, [], "stale", "grok")


def test_unsandboxed_agent_reported(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Sandbox is false when the chosen agent's model entry says it failed the check."""
    cache, profiles = setup_profiles(tmp_path)
    profiles.write_text(
        cf.PROFILES.replace(
            'models.claude = { model = "claude-sonnet-5-5" }', 'models.claude = { model = "m", sandbox = false }'
        ),
        encoding="utf-8",
    )
    fresh_all(cache)
    _, res = pick(cache, profiles, "tmp-cleanup", Recorder(), capsys)
    assert (res["agent"], res["sandbox"]) == ("claude", False)


def test_unknown_task_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """An unknown task name is a usage error, not a pick failure."""
    cache, profiles = setup_profiles(tmp_path)
    code = main(["pick", "--task", "nope", "--profiles", str(profiles), "--cache", str(cache)], run=Recorder())
    assert code == 2
    assert "unknown task" in capsys.readouterr().err


def test_pick_uses_bundled_profiles_and_xdg_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Without --profiles, pick uses XDG override if present and falls back to bundled profiles."""
    cache = tmp_path / "cache"
    cache.mkdir()
    fresh_all(cache)
    xdg = tmp_path / "xdg"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))
    code, bundled = _run_json(["pick", "--task", "build", "--cache", str(cache), "--no-refresh"], capsys)
    assert (code, bundled["agent"], bundled["kind"], bundled["model"]) == (0, "claude", "claude", None)
    override_dir = xdg / "agent-practice-quota-select"
    override_dir.mkdir(parents=True)
    (override_dir / "profiles.toml").write_text('[tasks.build]\nagents = ["codex"]\n', encoding="utf-8")
    code, overridden = _run_json(["pick", "--task", "build", "--cache", str(cache), "--no-refresh"], capsys)
    assert (code, overridden["agent"]) == (0, "codex")


def test_status_lines_and_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Status prints human lines or deterministic JSON with override, scores, fallback_chain, and winner."""
    fresh_all(tmp_path)
    (tmp_path / "grok-limits.json").unlink()
    assert main(["status", "--cache", str(tmp_path)], run=Recorder(), clock=lambda: NOW) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 4
    assert lines[0].split() == ["claude", "11%", "4.8h", "2.28"]
    assert lines[1].split() == ["codex", "95%", "153.9h", "0.62"]
    assert lines[2].split() == ["grok", "-%", "-h", "-", "no", "limits"]
    assert lines[3].split() == ["agy", "-%", "-h", "-", "no", "limits"]
    code, data = _run_json(["status", "--cache", str(tmp_path), "--no-refresh", "--json"], capsys)
    assert (code, data["winner"], data["fallback_chain"]) == (0, "claude", ["claude", "codex"])
    assert as_object_dict(data["override"]) == {"active": False, "agent": None, "model": None, "reason": None}
    assert score_skips(data) == {"claude": None, "codex": None, "grok": "no limits", "agy": "no limits"}
    empty = tmp_path / "empty"
    empty.mkdir()
    code, empty_data = _run_json(["status", "--cache", str(empty), "--no-refresh", "--json"], capsys)
    assert (code, empty_data["winner"], empty_data["fallback_chain"]) == (0, None, [])
    cf.install_override_command(tmp_path, '{"active":true,"agent":"codex","model":"gpt-6.2-sol"}')
    run = Recorder()
    code, ov_data = _run_json(["status", "--cache", str(tmp_path), "--json"], capsys, run)
    assert (code, run.calls, ov_data["winner"], ov_data["fallback_chain"], ov_data["scores"]) == (
        0,
        [],
        "codex",
        ["codex"],
        [],
    )
    assert as_object_dict(ov_data["override"])["active"] is True


def test_pick_strength_effort_and_pins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """--strength and --effort fill unset fields without replacing task or override pins."""
    cache = tmp_path / "cache"
    cache.mkdir()
    fresh_all(cache)
    _hide_model_caches(tmp_path, monkeypatch)
    base = ["pick", "--profiles", str(DEFAULT_PROFILES), "--cache", str(cache), "--no-refresh"]
    code, res = _run_json([*base, "--task", "notification", "--strength", "frontier", "--effort", "high"], capsys)
    assert (code, res["agent"], res["model"], res["effort"]) == (0, "claude", "claude-fable-5-2", "high")
    assert res["flags"] == ["--dangerously-skip-permissions", "--model", "claude-fable-5-2", "--effort", "high"]
    code, pinned = _run_json([*base, "--task", "knowledge-review", "--strength", "frontier", "--effort", "low"], capsys)
    assert (code, pinned["model"], pinned["effort"]) == (0, "claude-opus-5-5", "low")
    cf.install_override_command(tmp_path, '{"active":true,"agent":"agy"}')
    code, agy = _run_json([*base, "--task", "research", "--strength", "frontier", "--effort", "high"], capsys)
    assert (code, agy["agent"], agy["model"], agy["effort"], agy["scores"]) == (
        0,
        "agy",
        "gemini-4-neon-high",
        "high",
        [],
    )


def test_pick_exclude_repeatable_preserves_tiers_and_handles_overrides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """--exclude is repeatable, preserves --strength/--effort tiers, and skips an excluded override."""
    cache = tmp_path / "cache"
    cache.mkdir()
    fresh_all(cache)
    _hide_model_caches(tmp_path, monkeypatch)
    base = [
        "pick",
        "--task",
        "notification",
        "--profiles",
        str(DEFAULT_PROFILES),
        "--cache",
        str(cache),
        "--no-refresh",
    ]
    code, second = _run_json([*base, "--exclude", "claude", "--strength", "frontier", "--effort", "xhigh"], capsys)
    assert (code, second["agent"], second["model"], second["effort"]) == (0, "grok", "grok-4.7", "xhigh")
    assert second["flags"] == ["--always-approve", "-m", "grok-4.7", "--reasoning-effort", "xhigh"]
    code, third = _run_json(
        [*base, "--exclude", "claude", "--exclude", "grok", "--strength", "max", "--effort", "medium"], capsys
    )
    assert (code, third["agent"], third["model"], third["effort"]) == (0, "codex", "gpt-6.2-sol", "medium")
    assert third["flags"] == ["--yolo", "-m", "gpt-6.2-sol", "-c", "model_reasoning_effort=medium"]
    cf.install_override_command(tmp_path, '{"active":true,"agent":"codex","model":"gpt-6.2-sol"}')
    code, kept = _run_json([*base, "--exclude", "claude", "--effort", "low"], capsys)
    assert (code, kept["agent"], kept["model"], kept["effort"]) == (0, "codex", "gpt-6.2-sol", "low")
    code, bypassed = _run_json([*base, "--exclude", "codex", "--strength", "frontier", "--effort", "high"], capsys)
    assert (code, bypassed["agent"], bypassed["model"], bypassed["effort"]) == (0, "claude", "claude-fable-5-2", "high")
    code, none = _run_json(
        [*base, "--exclude", "claude", "--exclude", "codex", "--exclude", "grok", "--exclude", "agy"], capsys
    )
    assert (code, none["agent"]) == (3, None)
    assert score_skips(none) == {"claude": "excluded", "codex": "excluded", "grok": "excluded", "agy": "excluded"}


@pytest.mark.parametrize("bad_args", [["--strength", "ultra"], ["--exclude", "bogus"]])
def test_pick_rejects_unknown_choice(bad_args: list[str]) -> None:
    """Unknown strength or exclude choices exit 2 before reading profiles."""
    with pytest.raises(SystemExit) as caught:
        main(["pick", "--task", "build", *bad_args])
    assert caught.value.code == 2


@pytest.mark.parametrize(
    ("flag", "table", "value"),
    [("--effort", "[effort.low]\nclaude = 1\n", "low"), ("--strength", "[strength.fast]\nclaude = 1\n", "fast")],
)
def test_bad_strength_or_effort_table_exits_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], flag: str, table: str, value: str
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
    assert (code, captured.out) == (2, "")
    assert captured.err.startswith("agent-practice-quota-select:")
    assert "Traceback" not in captured.err


def test_doctor_healthy_and_failure_modes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Doctor checks CLIs, model caches, profiles.toml validity, and fallback chain in text and JSON."""
    cache = tmp_path / "cache"
    cache.mkdir()
    fresh_all(cache)
    _hide_model_caches(tmp_path, monkeypatch)
    good_cache = tmp_path / "claude-models.json"
    good_cache.write_text(json.dumps({"models": [{"slug": "claude-opus-5-5"}]}), encoding="utf-8")
    monkeypatch.setenv("CLAUDE_MODELS_CACHE", str(good_cache))
    base = ["doctor", "--profiles", str(DEFAULT_PROFILES), "--cache", str(cache), "--no-refresh"]
    code, no_cli = _run_json([*base, "--json"], capsys)
    assert (code, no_cli["ok"]) == (1, False)
    _install_stub(tmp_path, "claude", "grok")
    code, ok_data = _run_json([*base, "--json"], capsys)
    assert (code, ok_data["ok"]) == (0, True)
    assert as_object_dict(ok_data["profiles"])["ok"] is True
    assert as_object_dict(as_object_dict(ok_data["clis"])["claude"])["installed"] is True
    assert as_object_dict(as_object_dict(ok_data["model_caches"])["claude"])["status"] == "ok"
    assert as_object_dict(as_object_dict(ok_data["model_caches"])["codex"])["status"] == "missing"
    fb = as_object_dict(ok_data["fallback_chain"])
    assert (fb["chain"], fb["runnable_chain"]) == (["claude", "grok", "codex"], ["claude", "grok"])
    assert main(base, run=Recorder(), clock=lambda: NOW) == 0
    text = capsys.readouterr().out
    assert "profiles: ok" in text
    assert "fallback: claude -> grok -> codex (runnable: claude -> grok)" in text
    assert "status: ok" in text
    good_cache.write_text("{", encoding="utf-8")
    code, bad_cache = _run_json([*base, "--json"], capsys)
    assert (code, bad_cache["ok"], as_object_dict(as_object_dict(bad_cache["model_caches"])["claude"])["status"]) == (
        1,
        False,
        "invalid",
    )
    good_cache.write_text(json.dumps({"models": [{"slug": "claude-opus-5-5"}]}), encoding="utf-8")
    code, bad_task = _run_json([*base, "--task", "missing", "--json"], capsys)
    assert (code, bad_task["ok"], as_object_dict(bad_task["profiles"])["ok"]) == (1, False, False)
    assert as_object_dict(bad_task["fallback_chain"])["ok"] is False
    bad_prof = tmp_path / "broken.toml"
    bad_prof.write_text("not = [valid", encoding="utf-8")
    code, bad_p = _run_json(
        ["doctor", "--profiles", str(bad_prof), "--cache", str(cache), "--no-refresh", "--json"], capsys
    )
    assert (code, bad_p["ok"], as_object_dict(bad_p["profiles"])["ok"]) == (1, False, False)
    empty = tmp_path / "empty"
    empty.mkdir()
    code, no_fb = _run_json(
        ["doctor", "--profiles", str(DEFAULT_PROFILES), "--cache", str(empty), "--no-refresh", "--json"], capsys
    )
    assert (code, no_fb["ok"]) == (1, False)
    cf.install_override_command(tmp_path, '{"active":true,"agent":"grok","model":"grok-4.7"}')
    code, ov = _run_json(
        ["doctor", "--profiles", str(DEFAULT_PROFILES), "--cache", str(empty), "--no-refresh", "--json"], capsys
    )
    assert (code, ov["ok"], as_object_dict(ov["fallback_chain"])["runnable_chain"]) == (0, True, ["grok"])
