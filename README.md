---
title: agent-practice-quota-select
kind: reference
status: active
owner: ntwest
created: 2026-12-09
last_verified: 2026-12-16
---

## Agent Index

- **Kind:** reference
- **Status:** active
- **Read when:** installing or calling `agent-practice-quota-select`, configuring task profiles, or importing its Python API
- **Search terms:** agent-practice-quota-select, quota picker, pick, UsageDirs, profiles.toml, expiring quota

# agent-practice-quota-select picks the agent with the most expiring quota

`agent-practice-quota-select` reads usage limits written by Omarchy collectors and prints the highest-scoring eligible agent as JSON. It supports `claude`, `codex`, `grok`, and `agy`. For each eligible agent, it divides the percentage of weekly quota remaining by the hours until reset, using a minimum of one hour.

See the [feature map](docs/features/README.md) for verified examples.

## Install

Install the command from this checkout:

```sh
./install.sh
```

`just install` runs that script and passes its arguments through:

```sh
just install --editable
just install --dry-run
./install.sh --uninstall
```

`just --dry-run install` is `just` printing the recipe without running it. `just install --dry-run` runs `./install.sh --dry-run`.

`./install.sh` runs `uv tool install --reinstall` on this checkout. `./install.sh --editable` adds `--editable`, so later edits in the checkout are used without another install. `./install.sh --dry-run` prints the `uv` command and does not run it. `./install.sh --uninstall` removes the command.

Quota Select is a command and a Python library. It does not register a host plugin. `--host auto`, `--host all`, `--host none`, `--cli-only`, or a list such as `--host claude,codex` prints `CLI-only, no host plugin` and still only installs or removes the command. A missing host command is not an error. Invalid flags exit 2. A missing `uv` command, or a failed install, exits 1.

## Command line usage

Pick the highest-scoring agent for a configured task:

```sh
agent-practice-quota-select pick --task build
```

Useful options for `pick`:

- `--task <name>`: required task name from `profiles.toml` (`oversee`, `build`, `investigate`, `review`, `notification`, `knowledge-review`, `research`, or any custom task).
- `--strength fast|balanced|max|frontier`: fill an unset model from that tier. The slug is the higher same-family model of the agent’s cache and the tier default.
- `--effort low|medium|high|xhigh`: fill an unset effort with that level’s native string from `[effort.<level>]`. Claude and Agy emit `--effort`, Codex emits `-c model_reasoning_effort=<level>`, and Grok emits `--reasoning-effort`.
- `--exclude <agent>`: exclude a selectable agent from selection (repeatable). Excluded agents are skipped without refreshing collectors, an excluded active override falls through to normal scoring, and the next-best agent keeps `--strength` and `--effort` tiers.
- `--profiles <path>`: explicit profiles file. When omitted, the CLI checks `$XDG_CONFIG_HOME/agent-practice-quota-select/profiles.toml` (or `~/.config/agent-practice-quota-select/profiles.toml`) and falls back to the bundled [profiles.toml](src/agent_practice_quota_select/profiles.toml).
- `--cache <dir>` reads `<agent>-limits*.json` files only from `<dir>`. By default, the CLI also checks `~/.local/state/omarchy/agents/usage` alongside `~/.cache/omarchy/agent-usage` and uses the newest valid record.
- `--no-refresh`: score existing limit files without invoking `omarchy-agent-usage-update`.

Exit codes for `pick`:

- `0`: an agent qualified and JSON was written to stdout.
- `2`: profiles file could not be read or `--task` is unknown.
- `3`: no agent qualified (JSON with `"agent": null` and per-agent skip reasons is still printed).

Print the active override or a score table across all selectable agents (add `--json` for deterministic machine-readable output with `override`, `scores`, `fallback_chain`, and `winner`):

```sh
agent-practice-quota-select status
agent-practice-quota-select status --json
```

Verify installed CLIs, local model caches, `profiles.toml` validity, and the runnable fallback chain (add `--json` for structured output; exits `0` when healthy and `1` when a required check fails):

```sh
agent-practice-quota-select doctor
agent-practice-quota-select doctor --json
```

Both commands check for a temporary override through `agent-quota override show --json --no-refresh`. An active override supplies the provider and optional model before scoring. The pick keeps the task's launch settings and returns an empty `scores` list. Normal scoring resumes when Agent Quota reports the override inactive. A task model, a task effort, and an override model stay as written when `--strength` or `--effort` is set. Frontier agy is `gemini-4-neon-high`. The `research` task pins agy to `gemini-4-neon-high`.

## Python library API

Callers can import the quota picker directly without coupling to filesystem layout by passing any object matching the `UsageDirs` protocol (`cache_dir: Path`, `usage_dir: Path | None`):

- `agent_practice_quota_select.limits`: `UsageDirs`, `DefaultUsageDirs`, `default_usage_dirs`, `load_limits`, `Limit`, `AgentLimits`, `QuotaAgent`, `SelectableAgent`, `Agent`.
- `agent_practice_quota_select.score`: `Score`, `score_agent`, `choose`.
- `agent_practice_quota_select.refresh`: `ensure_fresh`, `run_collector`.
- `agent_practice_quota_select.profiles`: `Task`, `ModelChoice`, `ProfileError`, `agent_flags`, `load_profiles`, `load_strengths`, `load_efforts`, `resolve_configured_model`, `resolve_strength_models`, `resolve_codex_frontier_model`.
- `agent_practice_quota_select.pick`: `score_all`, `pick_agent`, `pick_override`.

`resolve_configured_model(agent, configured)` reads that agent's local models cache and returns the higher same-family slug of the cache and `configured`. Versions compare as number tuples. A newer cache entry replaces an older profiles default. A stale cache that only lists an older slug does not. `resolve_strength_models` applies that rule to every strength tier. `resolve_codex_frontier_model(profiles)` applies it to `strength.frontier.codex`.

Pass `cache_path`, or set `CODEX_MODELS_CACHE`, `CLAUDE_MODELS_CACHE`, `GROK_MODELS_CACHE`, or `AGY_MODELS_CACHE`, to read a different file. The default files are `~/.codex/models_cache.json`, `~/.claude/models_cache.json`, `~/.grok/models_cache.json`, and `~/.gemini/models_cache.json`. A missing or unreadable cache, or a slug the agent does not parse, keeps the profiles value. Pass `pinned_model` to keep an explicit model. A cache may list `models` as slug records or as a map whose keys are slugs.

## Development checks

Run the full verification gate:

```sh
just ci
```

`just test` runs pytest. `[tool.pytest.ini_options]` in [pyproject.toml](pyproject.toml) sets `tmp_path_retention_policy` to `none`. When the run exits, pytest deletes that session's base directory and leaves no earlier `pytest-*` directories. A failed test does not keep its `tmp_path` directory.
