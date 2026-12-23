set shell := ["sh", "-eu", "-c"]
set positional-arguments

default:
    @just --list --unsorted

setup: setup-py
    mise install

setup-py:
    uv sync --locked

# Install the CLI from this checkout. Arguments pass through to ./install.sh.
install *args:
    ./install.sh "$@"

# Check formatting across Python and config files.
format-check: format-check-py format-check-config

format-check-py:
    uv run --locked ruff format --check .

format-py:
    uv run --locked ruff format .

format-check-config: format-check-just-config format-check-toml-config

format-check-just-config:
    #!/bin/sh
    set -euf
    IFS='
    '
    set -- $(git -c core.quotepath=off ls-files -- '*justfile' '*Justfile' '*.just')
    [ "$#" -gt 0 ] || { echo "no justfiles; skipping"; exit 0; }
    for f in "$@"; do just --unstable --fmt --check --justfile "$f"; done

format-check-toml-config:
    #!/bin/sh
    set -euf
    IFS='
    '
    set -- $(git -c core.quotepath=off ls-files -- '*.toml')
    [ "$#" -gt 0 ] || { echo "no TOML files; skipping"; exit 0; }
    command -v taplo >/dev/null || { echo "install taplo" >&2; exit 1; }
    taplo fmt --check "$@"

# Lint Python and config files.
lint: lint-py lint-config

lint-py:
    uv run --locked ruff check --no-fix .

lint-fix-py:
    uv run --locked ruff check --fix .

lint-config: lint-toml-config lint-md-config lint-yaml-config

lint-toml-config:
    #!/bin/sh
    set -euf
    IFS='
    '
    set -- $(git -c core.quotepath=off ls-files -- '*.toml')
    [ "$#" -gt 0 ] || { echo "no TOML files; skipping"; exit 0; }
    command -v taplo >/dev/null || { echo "install taplo" >&2; exit 1; }
    taplo lint "$@"

lint-md-config:
    #!/bin/sh
    set -euf
    IFS='
    '
    set -- $(git -c core.quotepath=off ls-files -- '*.md')
    [ "$#" -gt 0 ] || { echo "no Markdown files; skipping"; exit 0; }
    command -v markdownlint-cli2 >/dev/null || { echo "install markdownlint-cli2" >&2; exit 1; }
    markdownlint-cli2 "$@"

lint-yaml-config:
    #!/bin/sh
    set -euf
    IFS='
    '
    set -- $(git -c core.quotepath=off ls-files -- '*.yml' '*.yaml')
    [ "$#" -gt 0 ] || { echo "no YAML files; skipping"; exit 0; }
    command -v yamllint >/dev/null || { echo "install yamllint" >&2; exit 1; }
    yamllint --strict "$@"

_wait-cpu:
    @if command -v wait-for-cpu >/dev/null 2>&1; then wait-for-cpu; fi

typecheck: _wait-cpu typecheck-py

typecheck-py:
    uv run --locked basedpyright

# agent-practice-builds: pytest
[doc("Run pytest. Pass options or paths.")]
test *args: _wait-cpu
    uv run --locked pytest "$@"

docs:
    agent-practice-docs check --strict

sprawl *args:
    agent-practice-sprawl check --no-update "$@"

# Run read-only Sprawl audit against per-language base standards and integration-point complexity.
sprawl-audit *args:
    @agent-practice-sprawl audit "$@"

# Time `just ci` against its recorded wall-time budget. Runs the full CI 11 times, so never call it from ci.
sprawl-perf *args:
    @agent-practice-sprawl perf --no-update "$@"

check: _wait-cpu format-check lint typecheck test docs sprawl

ci: _wait-cpu check

# Remove local build, test, cache, and generated index artifacts. Leaves tracked files, .venv, and .worktrees.
clean:
    #!/bin/sh
    set -eu
    rm -rf -- dist build htmlcov mutants .mypy_cache .ruff_cache .pytest_cache .complexipy_cache .agent-practice-docs .coverage coverage.xml
    for coverage_file in .coverage.*; do
        if [ -e "$coverage_file" ] || [ -L "$coverage_file" ]; then
            rm -f -- "$coverage_file"
        fi
    done
    find . \( -name .git -o -name .venv -o -name .worktrees \) -prune -o -type d \( -name __pycache__ -o -name .pytest_cache -o -name .ruff_cache -o -name .mypy_cache -o -name .complexipy_cache -o -name '*.egg-info' -o -name htmlcov \) -prune -exec rm -rf -- {} +
    find . \( -name .git -o -name .venv -o -name .worktrees \) -prune -o -type f \( -name '*.pyc' -o -name '*.pyo' -o -name .coverage -o -name '.coverage.*' -o -name coverage.xml \) -exec rm -f -- {} +

[doc("Run pytest for changes since BASE and direct consumers. Uncertain selections run the full suite.")]
test-changed base="origin/master" *args:
    #!/usr/bin/env bash
    set -euo pipefail
    base=$1; shift
    if selection=$("${SPRAWL_BIN:-agent-practice-sprawl}" test-select --base "$base" --format pytest --record-selection) && [[ -n "$selection" ]]; then
        mapfile -t files <<<"$selection"
        exec just test "$@" "${files[@]}"
    fi
    exec just test "$@"
