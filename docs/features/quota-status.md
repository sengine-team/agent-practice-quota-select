---
Kind: feature
Status: active
Last verified: 2026-12-12
Actors: [human, llm]
Surfaces: [cli]
---

# Inspect quota status

## Agent Index

- **Kind:** feature
- **Status:** active
- **Last verified:** 2026-12-12
- **Read when:** reading scores, skip reasons or a temporary override.

## Sub-features

- `feat.status` (`human`, `llm` / `cli`) shows scores and skip reasons for all four selectable agents.
- `feat.override-status` (`human`, `llm` / `cli`) shows the active provider and optional model.

## How to get to it

Run `agent-practice-quota-select status` (or `status --json` for deterministic JSON with `override`, `scores`, `fallback_chain`, and `winner`). Run `agent-practice-quota-select doctor` (or `doctor --json`) to verify installed CLIs, local model caches, `profiles.toml` validity, and the runnable fallback chain. To inspect a single directory of saved records, add `--cache DIR --no-refresh`.

## Driving it

1. Supply fresh Claude and Codex records. Leave Grok and Agy absent. With the override inactive, expect exit 0 and four rows in order: Claude, Codex, Grok and Agy.
2. Read each row as provider, percent left, hours to reset, score and optional skip reason. With 50% left and one hour to reset, Claude’s row shows `50%  1.0h  50.00`. Missing records show `no limits`.
3. Supply an active Codex override for model `override-model`. Expect exit 0 and one line, `temporary quota override: codex override-model`.

## Gotchas

Status takes no task name. It scores every selectable agent using the default minimum quota. A skipped agent still gets a row when scoring runs.

An override without a model prints the provider alone after the override prefix.
