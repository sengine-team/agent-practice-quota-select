---
Kind: feature
Status: active
Last verified: 2026-12-11
Actors: [human, llm]
Surfaces: [cli]
---

# Install or remove the command

## Agent Index

- **Kind:** feature
- **Status:** active
- **Last verified:** 2026-12-11
- **Read when:** installing, planning, or removing the `agent-practice-quota-select` command.

## Sub-features

- `feat.install-help` (`human`, `llm` / `cli`) prints usage and exits 0.
- `feat.install-dry-run` (`human`, `llm` / `cli`) prints the uv install command and does not run it.
- `feat.install-uninstall-plan` (`human`, `llm` / `cli`) prints the uv uninstall command and does not run it.
- `feat.install-bad-args` (`human`, `llm` / `cli`) rejects an unknown option with exit 2.

## How to get to it

Run `./install.sh` from the repository root to install the command. Run `./install.sh --uninstall` to remove it. `just install` passes its arguments through to that script.

## Driving it

1. Run `/usr/bin/bash ./install.sh --help`. Expect exit 0 and a usage line that starts with `Usage: ./install.sh`.
2. Remove every `PATH` directory that contains `uv`, then run `/usr/bin/bash ./install.sh --dry-run`. Expect exit 0. The first stdout line is `CLI-only, no host plugin`. The last line starts with `uv tool install --reinstall` and includes this checkout's path. `uv` is not executed.
3. Run `/usr/bin/bash ./install.sh --dry-run --uninstall` with that same `PATH`. Expect exit 0, the same first line, and a last line `uv tool uninstall agent-practice-quota-select`.
4. Run `/usr/bin/bash ./install.sh --not-a-flag`. Expect exit 2, an unknown-option error on stderr, and empty stdout.

## Gotchas

A real install or uninstall needs `uv` on `PATH`. A missing `uv` exits 1. A failed install exits 1. Uninstall exits 0 and prints that the tool is not installed when it is already absent, and exits 1 on any other uv failure. `--dry-run` does not need `uv`.

Start the script with `/usr/bin/bash ./install.sh` when you remove `uv` from `PATH`. On this machine `/usr/bin` contains both `bash` and `uv`, so `#!/usr/bin/env bash` cannot find bash on a `PATH` that also hides `uv`.

`--editable` cannot be combined with `--uninstall`.

`--host auto`, `--host all`, `--host none`, `--cli-only`, and a host list such as `--host claude,codex` are accepted. They do not register a plugin. A missing host command is not an error.

`just --dry-run install` prints the just recipe and does not run the script. `just install --dry-run` runs `./install.sh --dry-run`.
