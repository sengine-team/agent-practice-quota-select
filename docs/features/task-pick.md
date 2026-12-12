---
Kind: feature
Status: active
Last verified: 2026-12-11
Actors: [human, llm]
Surfaces: [cli]
---

# Pick an agent for a task

## Agent Index

- **Kind:** feature
- **Status:** active
- **Last verified:** 2026-12-11
- **Read when:** choosing a provider or handling pick exit codes.

## Sub-features

- `feat.rank` (`human`, `llm` / `cli`) ranks the task’s eligible agents.
- `feat.override` (`human`, `llm` / `cli`) applies an active temporary override.
- `feat.bad-task` (`human`, `llm` / `cli`) reports a profile or task error.
- `feat.empty` (`human`, `llm` / `cli`) explains why every candidate was skipped.

## How to get to it

Run `agent-practice-quota-select pick --task NAME`. Use `--profiles FILE` to choose a task file. Otherwise the CLI checks the user configuration directory before loading the bundled profiles. Optional `--strength` is `fast`, `balanced`, `max`, or `frontier`. Optional `--effort` is `low`, `medium`, `high`, or `xhigh`.

## Driving it

1. Give Claude and Codex fresh weekly records with 50% left and resets in one and eight hours, respectively. Pick a task listing both. Expect exit 0 and JSON naming Claude, with one score per agent.
2. Activate a Codex model override and repeat with an empty cache. Expect exit 0, Codex, the override model, the task’s effort and prompt, and an empty `scores` list.
3. Request an unknown task while the override is active. Expect exit 2, an error on stderr and empty stdout. An unreadable profile also returns 2.
4. With the override inactive, pass `--cache DIR --no-refresh` for an empty directory. Expect exit 3. JSON on stdout contains `"agent": null` and a skip reason for each candidate.
5. Point `CLAUDE_MODELS_CACHE`, `CODEX_MODELS_CACHE`, `GROK_MODELS_CACHE`, and `AGY_MODELS_CACHE` at a missing file. Pick `notification` with `--strength frontier --effort high`. Expect exit 0, Claude, model `claude-fable-5-2`, and effort `high`.
6. Repeat with `knowledge-review` and `--strength frontier`. Expect Claude’s pinned model `claude-opus-5-5`, not the frontier slug.
7. Activate an agy override that sets no model. Pick `research` with `--strength frontier`. Expect model `gemini-4-neon-high`. Frontier agy is `gemini-4-neon-high`; the research pin keeps that Neon model.

## Gotchas

A valid task is required even with an override.

An active provider can win outside the task’s candidate list.

Without a model override, the provider keeps its configured task model if present.

`--strength` and `--effort` fill only a model or effort the task left unset. A task model, a task effort, and an override model stay as written. The effort value is the native string in `[effort.<level>]` for the selected agent, and the model is that agent’s autodetected strength slug.

Use `--cache DIR --no-refresh` for recorded inputs. The CLI still checks Agent Quota for an override.
