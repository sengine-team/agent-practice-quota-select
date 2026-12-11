---
kind: process
status: active
last_verified: 2026-12-11
---

# Quota selection features

## Agent Index

- **Kind:** process
- **Status:** active
- **Read when:** choosing a CLI or Python entry point for quota selection.

## Coverage

The install script, both CLI commands, and the Python task picker passed all twelve checks with disposable inputs on 2026-12-11.

The [package reference](../../README.md#python-library-api) lists the lower-level profile, limit, scoring and refresh helpers.

Live collector refresh is unrun because it has an external side effect.

| Feature | What you can do | Actors | Surfaces |
| --- | --- | --- | --- |
| [Install](install.md) | Install, plan, or remove the command without registering a host plugin. | human, llm | cli |
| [Task pick](task-pick.md) | Get a launch configuration or handle an unsuccessful pick. | human, llm | cli |
| [Quota status](quota-status.md) | Inspect quota scores or see which override is active. | human, llm | cli |
| [Python pick](python-pick.md) | Select an agent directly from a task and quota records. | human, llm | library |

Run the [verification skill](../../.agents/skills/verify-app/SKILL.md) to reproduce these results.
