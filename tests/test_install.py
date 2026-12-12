# Copyright 2026 ntwest
"""Tests for the CLI-only install.sh contract.

Host flags are accepted and do not register a plugin. A missing host command is not an error.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
INSTALL = ROOT / "install.sh"
NOTICE = "CLI-only, no host plugin"
TOOL_NAME = "agent-practice-quota-select"
HOSTS = ("claude", "codex", "grok", "agy")

UV_STUB = """#!/bin/sh
set -eu
printf '%s\\n' "$@" >> "$UV_LOG"
if [ "${UV_EXIT:-0}" != 0 ]; then
    fail_cmd=${UV_FAIL_CMD:-}
    if [ -z "$fail_cmd" ] || [ "$2" = "$fail_cmd" ]; then
        exit "$UV_EXIT"
    fi
fi
if [ "$1" = tool ] && [ "$2" = uninstall ]; then
    name=$3
    found=0
    if [ -n "${UV_TOOL_LIST:-}" ]; then
        saved_ifs=$IFS
        IFS='
'
        for line in $UV_TOOL_LIST; do
            case $line in
            "$name" | "$name "*) found=1 ;;
            esac
        done
        IFS=$saved_ifs
    fi
    if [ "$found" -eq 0 ]; then
        printf 'error: `%s` is not installed\\n' "$name" >&2
        exit 2
    fi
fi
"""

HOST_STUB = """#!/bin/sh
printf '%s\\n' "$0" "$@" >> "$HOST_LOG"
exit 99
"""


@dataclass(frozen=True)
class InstallResult:
    """One install.sh run and the logs its stubs wrote."""

    completed: subprocess.CompletedProcess[str]
    uv_log: Path
    host_log: Path
    home: Path


@dataclass(frozen=True)
class RunSpec:
    """Overrides for one stubbed install.sh run."""

    with_uv: bool = True
    with_hosts: bool = True
    program: Path | None = None
    extra_env: dict[str, str] | None = None
    cwd: Path | None = None
    interpreter: tuple[str, ...] = ()


def _write_executable(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _log_lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines() if path.is_file() else []


def _run(tmp_path: Path, args: list[str], spec: RunSpec | None = None) -> InstallResult:
    """Run install.sh with stubbed uv and host commands under a private home."""
    options = spec if spec is not None else RunSpec()
    home = tmp_path / "home"
    bindir = tmp_path / "bin"
    home.mkdir(parents=True, exist_ok=True)
    bindir.mkdir(parents=True, exist_ok=True)
    uv_log = tmp_path / "uv.log"
    host_log = tmp_path / "hosts.log"
    if options.with_uv:
        _write_executable(bindir / "uv", UV_STUB)
    if options.with_hosts:
        for host in HOSTS:
            _write_executable(bindir / host, HOST_STUB)
    env = {
        "PATH": str(bindir),
        "HOME": str(home),
        "TMPDIR": str(tmp_path),
        "LANG": "C.UTF-8",
        "UV_LOG": str(uv_log),
        "HOST_LOG": str(host_log),
        "UV_TOOL_DIR": str(tmp_path / "uv-tools"),
        "UV_TOOL_BIN_DIR": str(tmp_path / "uv-bin"),
        "UV_CACHE_DIR": str(tmp_path / "uv-cache"),
        "XDG_DATA_HOME": str(tmp_path / "xdg-data"),
        "XDG_CONFIG_HOME": str(tmp_path / "xdg-config"),
        "XDG_STATE_HOME": str(tmp_path / "xdg-state"),
        "XDG_CACHE_HOME": str(tmp_path / "xdg-cache"),
    }
    if options.extra_env is not None:
        env.update(options.extra_env)
    script = options.program if options.program is not None else INSTALL
    argv = [str(script), *args]
    if options.interpreter:
        argv = [*options.interpreter, *argv]
    completed = subprocess.run(
        argv,
        cwd=options.cwd if options.cwd is not None else ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    return InstallResult(completed=completed, uv_log=uv_log, host_log=host_log, home=home)


def _assert_cli_only(result: InstallResult, *, editable: bool = False) -> None:
    assert result.completed.returncode == 0
    assert NOTICE in result.completed.stdout
    assert _log_lines(result.host_log) == []
    expected = ["tool", "install", "--reinstall", *(["--editable"] if editable else []), str(ROOT)]
    assert _log_lines(result.uv_log) == expected


def test_install_sh_is_executable() -> None:
    """The shared contract requires an executable install.sh."""
    mode = INSTALL.stat().st_mode
    assert mode & stat.S_IXUSR


@pytest.mark.parametrize(
    "args",
    [
        (),
        ("--host", "auto"),
        ("--host", "all"),
        ("--host", "none"),
        ("--cli-only",),
        ("--host", "claude,codex"),
        ("--host", "grok", "--host", "agy"),
        ("--host=claude",),
    ],
)
def test_host_flags_install_the_cli_only(tmp_path: Path, args: tuple[str, ...]) -> None:
    """Every accepted host selection installs the CLI and leaves host tools untouched."""
    result = _run(tmp_path, list(args))
    _assert_cli_only(result)


def test_editable_is_passed_to_uv(tmp_path: Path) -> None:
    """--editable adds uv's editable install flag and still skips host tools."""
    result = _run(tmp_path, ["--editable"])
    _assert_cli_only(result, editable=True)


def test_host_all_succeeds_when_no_host_is_installed(tmp_path: Path) -> None:
    """A CLI-only repo does not fail --host all when claude, codex, grok, and agy are absent."""
    result = _run(tmp_path, ["--host", "all"], RunSpec(with_hosts=False))
    _assert_cli_only(result)


def test_dry_run_prints_the_install_and_mutates_nothing(tmp_path: Path) -> None:
    """--dry-run prints the uv command and does not call uv or create host state."""
    result = _run(tmp_path, ["--dry-run", "--editable"])
    assert result.completed.returncode == 0
    assert NOTICE in result.completed.stdout
    assert "uv" in result.completed.stdout
    assert "--reinstall" in result.completed.stdout
    assert "--editable" in result.completed.stdout
    assert str(ROOT) in result.completed.stdout
    assert _log_lines(result.uv_log) == []
    assert _log_lines(result.host_log) == []
    assert list(result.home.iterdir()) == []
    for name in ("xdg-data", "xdg-config", "xdg-state", "uv-tools", "uv-bin"):
        assert not (tmp_path / name).exists()


def test_dry_run_does_not_require_uv(tmp_path: Path) -> None:
    """Planning an install does not require uv to be on PATH."""
    result = _run(tmp_path, ["--dry-run"], RunSpec(with_uv=False, with_hosts=False))
    assert result.completed.returncode == 0
    assert NOTICE in result.completed.stdout
    assert "--reinstall" in result.completed.stdout
    assert _log_lines(result.uv_log) == []


def test_dry_run_uninstall_prints_uninstall_without_calling_uv(tmp_path: Path) -> None:
    """--dry-run --uninstall prints the uninstall command and calls nothing."""
    result = _run(tmp_path, ["--dry-run", "--uninstall"])
    assert result.completed.returncode == 0
    assert NOTICE in result.completed.stdout
    assert "uninstall" in result.completed.stdout
    assert TOOL_NAME in result.completed.stdout
    assert _log_lines(result.uv_log) == []
    assert _log_lines(result.host_log) == []


def test_missing_uv_exits_1(tmp_path: Path) -> None:
    """A real install without uv is a prerequisite failure."""
    result = _run(tmp_path, [], RunSpec(with_uv=False, with_hosts=False))
    assert result.completed.returncode == 1
    assert "uv is required" in result.completed.stderr
    assert NOTICE not in result.completed.stdout
    assert _log_lines(result.uv_log) == []


def test_uv_failure_exits_1(tmp_path: Path) -> None:
    """A non-zero uv install status becomes the contract's runtime exit code."""
    result = _run(tmp_path, ["--editable"], RunSpec(extra_env={"UV_EXIT": "2", "UV_FAIL_CMD": "install"}))
    assert result.completed.returncode == 1
    assert _log_lines(result.uv_log) == ["tool", "install", "--reinstall", "--editable", str(ROOT)]
    assert _log_lines(result.host_log) == []


@pytest.mark.parametrize(
    "args",
    [
        ("--host",),
        ("--host", "firefox"),
        ("--host", "all,claude"),
        ("--host", "none,codex"),
        ("--host", "auto", "--host", "all"),
        ("--host", "claude,"),
        ("--bogus",),
        ("--skip-cli",),
        ("extra",),
        ("auto",),
        ("--editable", "--uninstall"),
    ],
)
def test_invalid_arguments_exit_2(tmp_path: Path, args: tuple[str, ...]) -> None:
    """Usage errors exit 2 and do not call uv or a host tool."""
    result = _run(tmp_path, list(args))
    assert result.completed.returncode == 2
    assert NOTICE not in result.completed.stdout
    assert _log_lines(result.uv_log) == []
    assert _log_lines(result.host_log) == []


def test_help_exits_0_without_installing(tmp_path: Path) -> None:
    """--help explains the contract and does not install."""
    result = _run(tmp_path, ["--help"])
    assert result.completed.returncode == 0
    assert "Usage:" in result.completed.stdout
    assert NOTICE in result.completed.stdout
    assert _log_lines(result.uv_log) == []


def test_uninstall_is_idempotent_when_the_tool_is_absent(tmp_path: Path) -> None:
    """Removing this tool succeeds when only some other tool is installed."""
    listing = "other-tool v1.0.0\n- other-tool\n"
    spec = RunSpec(extra_env={"UV_TOOL_LIST": listing})
    first = _run(tmp_path / "first", ["--uninstall"], spec)
    second = _run(tmp_path / "second", ["--uninstall"], spec)
    for result in (first, second):
        assert result.completed.returncode == 0
        assert NOTICE in result.completed.stdout
        assert f"{TOOL_NAME} is not installed" in result.completed.stdout
        assert _log_lines(result.uv_log) == ["tool", "uninstall", TOOL_NAME]
        assert _log_lines(result.host_log) == []
    blank = _run(tmp_path / "blank", ["--uninstall"])
    assert blank.completed.returncode == 0
    assert f"{TOOL_NAME} is not installed" in blank.completed.stdout
    assert _log_lines(blank.uv_log) == ["tool", "uninstall", TOOL_NAME]


def test_uninstall_command_failure_exits_1(tmp_path: Path) -> None:
    """A failing uv tool uninstall is a runtime error and does not call a host."""
    listing = f"{TOOL_NAME} v0.1.0\n- {TOOL_NAME}\n"
    result = _run(
        tmp_path,
        ["--uninstall"],
        RunSpec(extra_env={"UV_EXIT": "2", "UV_FAIL_CMD": "uninstall", "UV_TOOL_LIST": listing}),
    )
    assert result.completed.returncode == 1
    assert _log_lines(result.uv_log) == ["tool", "uninstall", TOOL_NAME]
    assert _log_lines(result.host_log) == []
    assert "is not installed" not in result.completed.stdout


def test_uninstall_removes_only_this_tool(tmp_path: Path) -> None:
    """Uninstall asks uv to remove this tool and does not call host tools."""
    listing = f"{TOOL_NAME} v0.1.0\n- {TOOL_NAME}\n"
    result = _run(tmp_path, ["--uninstall"], RunSpec(extra_env={"UV_TOOL_LIST": listing}))
    assert result.completed.returncode == 0
    assert NOTICE in result.completed.stdout
    assert _log_lines(result.uv_log) == ["tool", "uninstall", TOOL_NAME]
    assert _log_lines(result.host_log) == []


def test_second_install_repeats_reinstall(tmp_path: Path) -> None:
    """A second run asks uv to reinstall again instead of registering a host twice."""
    first = _run(tmp_path / "first", [])
    second = _run(tmp_path / "second", [])
    _assert_cli_only(first)
    _assert_cli_only(second)


def test_install_uses_the_script_directory_not_the_cwd(tmp_path: Path) -> None:
    """Re-running from another directory still installs the checkout that holds install.sh."""
    result = _run(tmp_path, [], RunSpec(cwd=tmp_path))
    _assert_cli_only(result)


def test_each_checkout_path_is_passed_to_uv(tmp_path: Path) -> None:
    """Two copies install their own directories, which is the path-change case for this CLI."""
    paths: list[str] = []
    for name in ("checkout-a", "checkout-b"):
        checkout = tmp_path / name
        checkout.mkdir()
        program = checkout / "install.sh"
        program.write_bytes(INSTALL.read_bytes())
        program.chmod(program.stat().st_mode | stat.S_IXUSR)
        result = _run(tmp_path / name, [], RunSpec(program=program))
        assert result.completed.returncode == 0
        assert NOTICE in result.completed.stdout
        logged = _log_lines(result.uv_log)
        assert logged[-1] == str(checkout.resolve())
        paths.append(logged[-1])
        assert _log_lines(result.host_log) == []
    assert paths[0] != paths[1]


def test_positional_host_is_a_deprecated_alias(tmp_path: Path) -> None:
    """A bare claude|codex|grok|agy argument selects that host and still installs only the CLI."""
    result = _run(tmp_path, ["codex"])
    _assert_cli_only(result)
    assert "deprecated" in result.completed.stderr
    assert "--host" in result.completed.stderr


def _required_posix_shells() -> list[tuple[str, ...]]:
    """Dash plus busybox ash, or dash plus /bin/sh on macOS. Both are required."""
    dash = shutil.which("dash")
    assert dash is not None, "dash is required to run install.sh"
    if sys.platform == "darwin":
        return [(dash,), ("/bin/sh",)]
    busybox = shutil.which("busybox")
    assert busybox is not None, "busybox is required to run install.sh"
    return [(dash,), (busybox, "ash")]


def _posix_shell_id(shell: tuple[str, ...]) -> str:
    return "busybox-ash" if shell[-1:] == ("ash",) else ("macos-sh" if Path(shell[0]).name == "sh" else "dash")


@pytest.mark.parametrize("interpreter", _required_posix_shells(), ids=_posix_shell_id)
def test_posix_shell_covers_install_uninstall_and_usage(tmp_path: Path, interpreter: tuple[str, ...]) -> None:
    """Dash and busybox ash, or macOS /bin/sh, run install, uninstall, usage errors, and uv failures."""
    spec = RunSpec(interpreter=interpreter)
    dry = _run(tmp_path / "dry", ["--dry-run", "--editable"], spec)
    assert dry.completed.returncode == 0, dry.completed.stderr
    assert NOTICE in dry.completed.stdout
    assert "--reinstall" in dry.completed.stdout
    assert "--editable" in dry.completed.stdout
    assert str(ROOT) in dry.completed.stdout
    assert _log_lines(dry.uv_log) == []

    missing = _run(tmp_path / "missing", [], RunSpec(interpreter=interpreter, with_uv=False, with_hosts=False))
    assert missing.completed.returncode == 1
    assert "uv is required" in missing.completed.stderr

    usage = _run(tmp_path / "usage", ["--bogus"], spec)
    assert usage.completed.returncode == 2
    assert _log_lines(usage.uv_log) == []

    blank = _run(tmp_path / "blank", ["--host", "claude\n\ncodex"], spec)
    assert blank.completed.returncode == 2
    assert "empty host" in blank.completed.stderr
    assert _log_lines(blank.uv_log) == []

    only_newline = _run(tmp_path / "only-newline", ["--host", "\n"], spec)
    assert only_newline.completed.returncode == 2
    assert "empty host" in only_newline.completed.stderr
    assert _log_lines(only_newline.uv_log) == []

    trailing = _run(tmp_path / "trailing", ["--host", "claude\n"], spec)
    assert trailing.completed.returncode == 2
    assert "empty host" in trailing.completed.stderr
    assert _log_lines(trailing.uv_log) == []

    absent = _run(tmp_path / "absent", ["--uninstall"], spec)
    assert absent.completed.returncode == 0
    assert f"{TOOL_NAME} is not installed" in absent.completed.stdout
    assert _log_lines(absent.uv_log) == ["tool", "uninstall", TOOL_NAME]

    failed = _run(
        tmp_path / "failed",
        ["--editable"],
        RunSpec(interpreter=interpreter, extra_env={"UV_EXIT": "2", "UV_FAIL_CMD": "install"}),
    )
    assert failed.completed.returncode == 1
    assert _log_lines(failed.uv_log) == ["tool", "install", "--reinstall", "--editable", str(ROOT)]


def test_just_install_delegates_to_install_sh(tmp_path: Path) -> None:
    """The just install recipe forwards its arguments to ./install.sh."""
    just = shutil.which("just")
    assert just is not None
    home = tmp_path / "home"
    bindir = tmp_path / "bin"
    home.mkdir()
    bindir.mkdir()
    _write_executable(bindir / "uv", UV_STUB)
    for host in HOSTS:
        _write_executable(bindir / host, HOST_STUB)
    uv_log = tmp_path / "uv.log"
    host_log = tmp_path / "hosts.log"
    env = {
        "PATH": os.pathsep.join([str(bindir), str(Path(just).parent), "/usr/bin", "/bin"]),
        "HOME": str(home),
        "TMPDIR": str(tmp_path),
        "LANG": "C.UTF-8",
        "UV_LOG": str(uv_log),
        "HOST_LOG": str(host_log),
    }
    completed = subprocess.run(
        [just, "install", "--dry-run", "--editable"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert completed.returncode == 0, completed.stderr
    assert NOTICE in completed.stdout
    assert "--editable" in completed.stdout
    assert "--reinstall" in completed.stdout
    assert _log_lines(uv_log) == []
    assert _log_lines(host_log) == []
