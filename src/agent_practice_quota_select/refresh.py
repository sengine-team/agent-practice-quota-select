# Copyright 2026 ntwest
"""Read quota state from Agent Quota and refresh stale collector files."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
from contextlib import suppress
from dataclasses import dataclass
from queue import Empty, Queue
from threading import Thread
from time import monotonic, sleep
from typing import TYPE_CHECKING, TypedDict, cast

from agent_practice_quota_select.limits import QUOTA_AGENTS, as_selectable_agent, load_limits
from agent_practice_quota_select.score import score_agent

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from datetime import datetime
    from pathlib import Path
    from typing import IO

    from agent_practice_quota_select.limits import AgentLimits, QuotaAgent, SelectableAgent

UPDATER_CMD = "omarchy-agent-usage-update"
FALLBACK_UPDATER = "/usr/bin/omarchy-agent-usage-update"

COLLECTORS: Mapping[QuotaAgent, tuple[str, ...]] = {
    agent: (FALLBACK_UPDATER, "--force", "--limits-only", agent) for agent in QUOTA_AGENTS
}
COLLECTOR_TIMEOUT_SECONDS = 30
INSPECT_TIMEOUT_SECONDS = 5
_REFRESH_REASONS = frozenset({"stale", "no limits"})


@dataclass(frozen=True)
class QuotaOverride:
    """The provider and optional model from an active override."""

    agent: SelectableAgent
    model: str | None

    @property
    def reason(self) -> str:
        """Describe the selection without scoring the task."""
        return f"temporary quota override: {f'{self.agent} {self.model}' if self.model is not None else self.agent}"


def _parse_override(raw: object) -> QuotaOverride | None:
    if not isinstance(raw, dict):
        return None
    fields = cast("dict[object, object]", raw)
    agent, model = as_selectable_agent(fields.get("agent")), fields.get("model")
    if fields.get("active") is not True or agent is None or (model is not None and not isinstance(model, str)):
        return None
    return QuotaOverride(agent, model)


def _run_override(command: str, cache: Path | None) -> subprocess.CompletedProcess[str]:
    """Run agent-quota override show. Windows batch shims go through cmd.exe."""
    argv = [command, "override", "show", "--json", "--no-refresh"]
    if cache is not None:
        argv.extend(("--cache", str(cache)))
    # CreateProcess cannot run a .cmd file, so pass one command line and let cmd see the quotes once.
    run_args: list[str] | str = argv
    if os.name == "nt" and command.lower().endswith((".cmd", ".bat")):
        system_root = os.environ.get("SYSTEMROOT", r"C:\Windows")
        comspec = os.environ.get("COMSPEC", system_root + r"\System32\cmd.exe")
        run_args = f'{comspec} /d /s /c "{subprocess.list2cmdline(argv)}"'
    return subprocess.run(run_args, check=True, capture_output=True, text=True, timeout=INSPECT_TIMEOUT_SECONDS)


def inspect_override(cache: Path | None) -> QuotaOverride | None:
    """Read the effective override without running Agent Quota's collectors."""
    command = shutil.which("agent-quota")
    if command is None:
        return None
    try:
        result = _run_override(command, cache)
        return _parse_override(cast("object", json.loads(result.stdout)))
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def run_collector(agent: QuotaAgent) -> None:
    """Run ``agent``'s collector; raises ``OSError`` or ``TimeoutExpired`` when it cannot finish."""
    argv = (shutil.which(UPDATER_CMD) or FALLBACK_UPDATER, *COLLECTORS[agent][1:])
    subprocess.run(argv, timeout=COLLECTOR_TIMEOUT_SECONDS, check=False, capture_output=True)


def ensure_fresh(
    agent: QuotaAgent,
    cache_dir: Path,
    now: datetime,
    run: Callable[[QuotaAgent], None],
    *,
    usage_dir: Path | None = None,
) -> AgentLimits | None:
    """Load limits, running the collector once when the file is stale, missing or older than a passed reset."""
    limits = load_limits(cache_dir, agent, usage_dir=usage_dir)
    expiry = limits.reset_credits.expires_at if limits is not None and limits.reset_credits is not None else None
    passed = limits is not None and expiry is not None and limits.fetched_at < expiry <= now
    if not passed and score_agent(limits, agent, now, 0.0).skipped not in _REFRESH_REASONS:
        return limits
    try:
        run(agent)
    except (OSError, subprocess.SubprocessError):
        return limits
    return load_limits(cache_dir, agent, usage_dir=usage_dir)


class UsageCredits(TypedDict):
    """Informational balance reported by Codex."""

    hasCredits: bool
    unlimited: bool
    balance: str | None


def _object(raw: object) -> dict[str, object]:
    return cast("dict[str, object]", raw) if isinstance(raw, dict) else {}


def _usage_credits(raw: object) -> UsageCredits | None:
    result = _object(raw)
    buckets = _object(result.get("rateLimitsByLimitId"))
    bucket = _object(buckets.get("codex") if "codex" in buckets else result.get("rateLimits"))
    if bucket.get("limitId") not in (None, "codex"):
        return None
    snapshot = _object(bucket.get("credits"))
    has_credits, unlimited, balance = snapshot.get("hasCredits"), snapshot.get("unlimited"), snapshot.get("balance")
    if isinstance(has_credits, bool) and isinstance(unlimited, bool) and (balance is None or isinstance(balance, str)):
        return {"hasCredits": has_credits, "unlimited": unlimited, "balance": balance}
    return None


def _app_reply(stdout: IO[bytes], request_id: int) -> object:
    while line := stdout.readline(1 << 20):
        message = _object(cast("object", json.loads(line)))
        if type(message.get("id")) is int and message["id"] == request_id:
            return None if "error" in message else message["result"]
    raise ValueError


def _exchange_credits(child: subprocess.Popen[bytes], reply: Queue[UsageCredits | None]) -> None:
    snapshot = None
    # The worker owns the pipes so closing them cannot block the caller.
    if child.stdin is not None and child.stdout is not None:
        with suppress(OSError, ValueError, KeyError, RecursionError), child.stdin as stdin, child.stdout as stdout:
            stdin.write(
                b'{"id":1,"method":"initialize","params":{"clientInfo":{"name":"quota-select","version":"0.1"}}}\n'
            )
            stdin.flush()
            if isinstance(_app_reply(stdout, 1), dict):
                stdin.write(b'{"method":"initialized"}\n{"id":2,"method":"account/rateLimits/read"}\n')
                stdin.flush()
                snapshot = _usage_credits(_app_reply(stdout, 2))
    reply.put(snapshot)


def _stop_app_server(child: subprocess.Popen[bytes]) -> None:
    if os.name == "nt":
        with suppress(subprocess.TimeoutExpired):
            child.terminate()
            child.wait(timeout=0.1)
            return
        child.kill()
    else:
        # Keep the launcher unreaped until both group signals have been sent.
        with suppress(ProcessLookupError):
            os.killpg(child.pid, signal.SIGTERM)
            sleep(0.1)
            os.killpg(child.pid, signal.SIGKILL)
    child.wait(timeout=0.1)


def read_usage_credits() -> UsageCredits | None:
    """Read Codex usage credits via a bounded stdio exchange."""
    # On Windows, start the native executable so cleanup can reap the server directly.
    command = shutil.which("codex.exe" if os.name == "nt" else "codex")
    if command is None:
        return None
    deadline = monotonic() + 2
    reply: Queue[UsageCredits | None] = Queue()
    try:
        child = subprocess.Popen(
            [command, "app-server"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=os.name != "nt",
        )
        worker = Thread(target=_exchange_credits, args=(child, reply), daemon=True)
        worker.start()
        try:
            return reply.get(timeout=max(0, deadline - monotonic()))
        finally:
            try:
                _stop_app_server(child)
            finally:
                worker.join(timeout=0.1)
    except (Empty, OSError, subprocess.SubprocessError):
        return None
