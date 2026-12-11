---
name: verify-app
description: Verify install, quota selection, and the Python picker using disposable profiles, quota records, an override stub, and a PATH without uv.
---

# Verify quota selection

## Launch

From the repository root, run these blocks in order in one Bash session.

Install the locked project and create separate directories for fixtures and evidence.

```bash
set -eu
uv sync --locked
scratch=$(mktemp -d)
evidence=$(mktemp -d)
mkdir "$scratch/bin" "$scratch/cache" "$scratch/empty"
export scratch evidence
printf 'Evidence directory: %s\n' "$evidence"
```

## Doctor

Check the installed command, the Python import and the fixture writer.

For documentation edits, use an Agent Practice Docs release whose
`new --help` lists the feature kind.

```bash
.venv/bin/agent-practice-quota-select --help
.venv/bin/python -c 'from agent_practice_quota_select.pick import pick_agent; from tests.conftest import write_limits'
```

## Install

Check help, a planned install, a planned uninstall, and a rejected option.

Run the executable with only Bash on its search path. This exercises the installer shebang and verifies that planning works without uv.

```bash
ln -s "$(type -P bash)" "$scratch/bin/bash"
.venv/bin/python - <<'PY'
import os
import subprocess
from pathlib import Path

evidence = Path(os.environ["evidence"])
root = Path(".").resolve()
bindir = Path(os.environ["scratch"]) / "bin"
env = {"PATH": str(bindir), "HOME": os.environ["scratch"]}

def invoke(label, code, *args):
    proc = subprocess.run(["./install.sh", *args], env=env, capture_output=True, text=True)
    (evidence / label).write_text(
        f"exit {proc.returncode}\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    )
    assert proc.returncode == code, (label, proc.returncode, proc.stdout, proc.stderr)
    return proc

help_proc = invoke("feat.install-help", 0, "--help")
assert help_proc.stdout.splitlines()[0].startswith("Usage: ./install.sh")

dry = invoke("feat.install-dry-run", 0, "--dry-run")
dry_lines = dry.stdout.splitlines()
quoted_root = subprocess.check_output(
    ["bash", "-c", 'printf "%q" "$1"', "bash", str(root)], env=env, text=True
)
assert dry_lines == ["CLI-only, no host plugin", f"uv tool install --reinstall {quoted_root}"]

plan = invoke("feat.install-uninstall-plan", 0, "--dry-run", "--uninstall")
plan_lines = plan.stdout.splitlines()
assert plan_lines == ["CLI-only, no host plugin", "uv tool uninstall agent-practice-quota-select"]

bad = invoke("feat.install-bad-args", 2, "--not-a-flag")
assert bad.stdout == ""
assert "unknown option" in bad.stderr
print("Pass: four install checks")
PY
```

## Drive

Seed a task and two fresh weekly windows.

The CLI subprocess sees only the scratch command directory on PATH.

Every call specifies the cache and disables collectors.

```bash
cat > "$scratch/profiles.toml" <<'PROFILE'
[tasks.demo]
agents = ["claude", "codex"]
prompt = "demo.md"
models.codex = {model = "profile-model", effort = "low"}
PROFILE
cat > "$scratch/bin/agent-quota" <<'STUB'
#!/bin/sh
printf '%s\n' "$OVERRIDE_JSON"
STUB
chmod +x "$scratch/bin/agent-quota"
.venv/bin/python - <<'PY'
import json
import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

from agent_practice_quota_select.limits import DefaultUsageDirs
from agent_practice_quota_select.pick import pick_agent
from agent_practice_quota_select.profiles import load_profiles
from tests.conftest import write_limits

root = Path(os.environ["scratch"])
evidence = Path(os.environ["evidence"])
cli = Path(".venv/bin/agent-practice-quota-select").absolute()
cache = root / "cache"
profiles = root / "profiles.toml"
now = datetime.now(UTC)
for agent, hours in [("claude", 1), ("codex", 8)]:
    write_limits(cache, agent, used=0.5, fetched=now, resets=now + timedelta(hours=hours))

override = {"active": False}

def invoke(label, code, *args, directory=cache):
    env = dict(os.environ, PATH=str(root / "bin"), OVERRIDE_JSON=json.dumps(override))
    proc = subprocess.run([cli, *args, "--cache", directory, "--no-refresh"],
                          env=env, capture_output=True, text=True)
    (evidence / label).write_text(f"exit {proc.returncode}\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}")
    assert proc.returncode == code, (label, proc)
    return proc

pick = ["pick", "--profiles", profiles, "--task"]
winner = json.loads(invoke("feat.rank", 0, *pick, "demo").stdout)
assert winner["agent"] == "claude" and len(winner["scores"]) == 2
rows = [line.split() for line in invoke("feat.status", 0, "status").stdout.splitlines()]
assert [row[0] for row in rows] == ["claude", "codex", "grok", "agy"]
assert rows[0][1:] == ["50%", "1.0h", "50.00"]
assert all(row[-2:] == ["no", "limits"] for row in rows[2:])

empty = json.loads(invoke("feat.empty", 3, *pick, "demo", directory=root / "empty").stdout)
assert empty["agent"] is None and [s["skipped"] for s in empty["scores"]] == ["no limits"] * 2

override = {"active": True, "agent": "codex", "model": "override-model"}
forced = json.loads(invoke("feat.override", 0, *pick, "demo", directory=root / "empty").stdout)
assert (forced["agent"], forced["model"], forced["effort"]) == ("codex", "override-model", "low")
assert forced["scores"] == [] and forced["prompt"] == str(root / "demo.md")
assert invoke("feat.override-status", 0, "status").stdout.strip() == "temporary quota override: codex override-model"
bad = invoke("feat.bad-task", 2, *pick, "missing")
assert not bad.stdout and "unknown task" in bad.stderr

task = load_profiles(profiles)["demo"]
for label, directory, expected in [("feat.python-choice", cache, "claude"),
                                   ("feat.python-empty", root / "empty", None)]:
    result = pick_agent(task, DefaultUsageDirs(directory), now, lambda agent: None)
    (evidence / label).write_text(json.dumps(result, indent=2))
    assert result["agent"] == expected
    assert [row["agent"] for row in result["scores"]] == ["claude", "codex"]
    if expected is None:
        assert [row["skipped"] for row in result["scores"]] == ["no limits", "no limits"]
        assert result["reason"] == "no agent qualifies: claude: no limits; codex: no limits"
    else:
        assert result["prompt"] == str(root / "demo.md")
        assert result["flags"] == ["--dangerously-skip-permissions"]
print("Pass: all eight selection checks")
PY
```

## Evidence

Each file in `$evidence` records one feature ID. CLI files include the exit code,
stdout and stderr. Library files contain the returned dictionary as JSON.

Record Pass when all assertions succeed, Fail with the first mismatched result,
or Unrun with the reason a check could not execute.

## Cleanup

Remove the fixtures after the run. Keep the printed evidence directory for review.

```bash
rm -r -- "${scratch:?}"
ls "$evidence"
```

## Helpers

The fixture writer in `tests/conftest.py` accepts quota used as a fraction from 0 to 1.

## Feature-to-Source Map

Paths in the source column are relative to `src/agent_practice_quota_select/`, except `install.sh`, which is at the repository root.

| Feature | Source |
| --- | --- |
| `docs/features/install.md` | `install.sh` at the repository root |
| `docs/features/task-pick.md` | `cli.py`, `pick.py`, `limits.py`, `profiles.py`, `profiles.toml`, `refresh.py`, `score.py` |
| `docs/features/quota-status.md` | `cli.py`, `pick.py`, `limits.py`, `profiles.py`, `refresh.py`, `score.py` |
| `docs/features/python-pick.md` | `pick.py`, `limits.py`, `profiles.py`, `refresh.py`, `score.py` |
