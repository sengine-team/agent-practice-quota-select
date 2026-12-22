---
Kind: feature
Status: active
Last verified: 2026-12-11
Actors: [human, llm]
Surfaces: [library]
---

# Pick an agent from Python

## Agent Index

- **Kind:** feature
- **Status:** active
- **Last verified:** 2026-12-11
- **Read when:** integrating the picker with caller-supplied quota data.

## Sub-features

- `feat.python-choice` (`human`, `llm` / `library`) returns the winning provider and launch settings.
- `feat.python-empty` (`human`, `llm` / `library`) returns the reasons every candidate was skipped.

## How to get to it

Import `pick_agent` from `agent_practice_quota_select.pick`. Load a task from a profiles file with `load_profiles(path)[name]`. Pass the task, usage directories, a timezone-aware time and a collector callback.

## Driving it

1. Point `DefaultUsageDirs(cache_dir=cache, usage_dir=None)` at fresh Claude and Codex records. Give each 50% remaining and resets in one and eight hours, respectively.
2. Call `pick_agent(task, paths, now, run=lambda agent: None)`. For a task listing both, the dictionary names Claude and includes two score rows.
3. Repeat with an empty directory. The dictionary contains `agent=None`, two skipped rows and a reason. Read the result directly in Python.

## Gotchas

The library scores the supplied task independently of CLI override state. An omitted collector callback allows the picker to run the system collector for missing or stale data.

Pass `default_choice` to supply a fallback model and effort. Each value set by the task takes precedence over its fallback.

Pass `strength`, `effort`, `strengths`, and `efforts` to fill what the task left unset. The strength model is the autodetected slug for that tier. For Grok, every bundled strength tier starts at `grok-4.7`, and autodetection keeps the newest unsuffixed `grok-*` cache slug. Effort is the native string from the effort map. A tier value wins over `default_choice` for the field it sets. `pick_override` takes the same keywords. An override model then replaces the model and keeps the effort.
