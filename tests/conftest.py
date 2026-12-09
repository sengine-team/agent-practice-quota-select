# Copyright 2026 ntwest
"""Shared helpers for agent-practice-quota-select tests."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import datetime
    from pathlib import Path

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
