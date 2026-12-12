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

agent-practice-sprawl *args:
    agent-practice-sprawl check --no-update "$@"

check: _wait-cpu format-check lint typecheck test docs agent-practice-sprawl

ci: _wait-cpu check
