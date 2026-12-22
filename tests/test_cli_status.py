# Copyright 2026 ntwest
"""Tests for the status command, including free resets and Codex usage credits."""

from __future__ import annotations

import json
import os
import sys
import threading
from datetime import timedelta
from subprocess import Popen
from time import monotonic
from typing import TYPE_CHECKING, cast

import pytest

from agent_practice_quota_select import limits, refresh
from agent_practice_quota_select.cli import main
from tests import conftest as cf
from tests.cli_support import run_json
from tests.conftest import NOW, Recorder, as_object_dict, fresh_all, pick, score_skips, setup_profiles

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture(autouse=True)
def isolated_commands(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep CLI tests independent of the installed Agent Quota command and its state."""
    monkeypatch.setenv("PATH", str(tmp_path))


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
    code, data = run_json(["status", "--cache", str(tmp_path), "--no-refresh", "--json"], capsys)
    assert (code, data["winner"], data["fallback_chain"]) == (0, "claude", ["claude", "codex"])
    assert as_object_dict(data["override"]) == {"active": False, "agent": None, "model": None, "reason": None}
    assert score_skips(data) == {"claude": None, "codex": None, "grok": "no limits", "agy": "no limits"}
    empty = tmp_path / "empty"
    empty.mkdir()
    code, empty_data = run_json(["status", "--cache", str(empty), "--no-refresh", "--json"], capsys)
    assert (code, empty_data["winner"], empty_data["fallback_chain"]) == (0, None, [])
    cf.install_override_command(tmp_path, '{"active":true,"agent":"codex","model":"gpt-6.2-sol"}')
    run = Recorder()
    code, ov_data = run_json(["status", "--cache", str(tmp_path), "--json"], capsys, run)
    assert (code, ov_data["winner"], ov_data["fallback_chain"]) == (0, "codex", ["codex"])
    assert run.calls == ov_data["scores"] == []
    assert as_object_dict(ov_data["override"])["active"] is True


def test_status_shows_codex_free_reset(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Status text and JSON report Codex free resets and the boosted score."""
    fresh_all(tmp_path)
    path = tmp_path / "codex-limits.json"
    data = as_object_dict(cast("object", json.loads(path.read_text(encoding="utf-8"))))
    expires = NOW + timedelta(hours=10)
    data["resetCredits"] = {"available": 1, "nextExpiresAt": expires.isoformat()}
    path.write_text(json.dumps(data), encoding="utf-8")
    assert main(["status", "--cache", str(tmp_path), "--no-refresh"], run=Recorder(), clock=lambda: NOW) == 0
    assert " ".join(capsys.readouterr().out.splitlines()[1].split()) == "codex 95% 153.9h 10.62 1 free reset(s)"
    code, out = run_json(["status", "--cache", str(tmp_path), "--no-refresh", "--json"], capsys)
    rows = {str(as_object_dict(r)["agent"]): as_object_dict(r) for r in cast("list[object]", out["scores"])}
    assert (code, out["winner"], rows["codex"]["reset_credits"]) == (0, "codex", 1)
    assert rows["codex"]["reset_credits_expire_at"] == expires.isoformat()


@pytest.mark.parametrize(
    "mode", ["bucket", "zero", "unlimited", "unknown", "none", "other", "clash", "bad", "error", "timeout", "launcher"]
)
def test_status_codex_usage_credits_preserve_weekly_headroom(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], mode: str
) -> None:
    """Drive the actual stdio exchange and compare quota output and picks."""
    launcher = mode == "launcher"
    if launcher and os.name == "nt":
        pytest.skip("POSIX process groups")
    stalled = mode in {"timeout", "launcher"}
    cache, profiles = setup_profiles(tmp_path)
    fresh_all(cache)
    path = cf.write_limits(cache, "codex", used=1, resets=NOW + timedelta(days=1), fetched=NOW)
    quota = as_object_dict(cast("object", json.loads(path.read_text(encoding="utf-8"))))
    quota["resetCredits"] = {"available": 1, "nextExpiresAt": (NOW + timedelta(hours=1)).isoformat()}
    path.write_text(json.dumps(quota), encoding="utf-8")
    monkeypatch.setattr(limits, "default_usage_dirs", lambda: limits.DefaultUsageDirs(cache))
    _, baseline = run_json(["status", "--json"], capsys)
    assert baseline.pop("usage_credits") is None
    baseline_pick = pick(cache, profiles, "tmp-cleanup", Recorder(), capsys)
    balance = {"bucket": "1.25", "zero": "0"}.get(mode)
    display = balance or (mode if mode in {"unlimited", "unknown"} else None)
    snapshot = {"hasCredits": True, "unlimited": mode == "unlimited", "balance": balance}
    legacy = {**snapshot, "balance": "0"} if mode == "bucket" else snapshot
    result: dict[str, object] = {"rateLimits": {"credits": legacy, **({"limitId": "other"} if mode == "other" else {})}}
    if mode in {"bucket", "none", "clash"}:
        bucket = {"credits": None if mode == "none" else snapshot}
        result["rateLimitsByLimitId"] = {"codex": {**bucket, "limitId": "other" if mode == "clash" else "codex"}}
    reply = {"id": 2, "error": {"code": -32601}} if mode == "error" else {"id": 2, "result": result}
    script = (
        "import json, signal, subprocess, sys, time\n"
        "if sys.argv[1:]:\n    sys.exit(subprocess.call([sys.executable, '-I', '-c', sys.argv[1]]))\n"
        + ("signal.signal(signal.SIGTERM, signal.SIG_IGN)\n" if launcher else "")
        + "read = lambda: json.loads(sys.stdin.readline())\nassert read()['method'] == 'initialize'\n"
        'print(\'{"id":1,"result":{}}\', flush=True)\n'
        "assert read()['method'] == 'initialized'\nassert read() == {'method': 'account/rateLimits/read', 'id': 2}\n"
        'print(\'{"method":"notification"}\', \'{"id":9,"result":{}}\', sep=\'\\n\', flush=True)\n'
        f"print({('{' if stalled or mode == 'bad' else json.dumps(reply))!r}, end={('' if stalled else chr(10))!r}, flush=True)\n"
        "time.sleep(5)\n"
    )
    children: list[Popen[bytes]] = []

    def spawn(cmd: list[str], *, stdin: int, stdout: int, stderr: int, start_new_session: bool = False) -> Popen[bytes]:
        assert cmd == [sys.executable, "app-server"]
        command = [sys.executable, "-I", "-c", script, *([script] if launcher else [])]
        children.append(Popen(command, stdin=stdin, stdout=stdout, stderr=stderr, start_new_session=start_new_session))
        return children[-1]

    codex = {"codex.exe" if os.name == "nt" else "codex": sys.executable}
    monkeypatch.setattr(refresh.shutil, "which", codex.get)
    monkeypatch.setattr(refresh.subprocess, "Popen", spawn)
    threads, start = threading.enumerate(), monotonic()
    code, actual = run_json(["status", "--json"], capsys)
    child = children[-1]
    assert child.returncode is not None
    assert monotonic() - start < (3 if stalled else 2)
    assert set(threading.enumerate()) <= set(threads)
    assert all(pipe is not None and pipe.closed for pipe in (child.stdin, child.stdout))
    assert actual.pop("usage_credits") == (snapshot if display is not None else None)
    assert (code, actual, pick(cache, profiles, "tmp-cleanup", Recorder(), capsys)) == (0, baseline, baseline_pick)
    if display is not None:
        assert main(["status"], run=Recorder(), clock=lambda: NOW) == 0
        assert f"Codex usage credits: {display}\n" in capsys.readouterr().out
        assert children[-1].returncode is not None


def test_status_codex_usage_credits_read_eligibility(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Only unoverridden status on default paths with refresh enabled reads credits."""
    base = limits.DefaultUsageDirs(tmp_path)
    monkeypatch.setattr(limits, "default_usage_dirs", lambda: base)
    monkeypatch.setattr(refresh, "read_usage_credits", lambda: pytest.fail("unexpected credits request"))
    for args in (["--no-refresh"], ["--cache", str(tmp_path)]):
        assert run_json(["status", "--json", *args], capsys)[1]["usage_credits"] is None
    assert main(["status"], run=Recorder(), clock=lambda: NOW, usage_dirs=base) == 0
    assert "Codex usage credits" not in capsys.readouterr().out
    cf.install_override_command(tmp_path, '{"active":true,"agent":"codex"}')
    assert main(["status"], run=Recorder(), clock=lambda: NOW) == 0
    assert capsys.readouterr().out == "temporary quota override: codex\n"
