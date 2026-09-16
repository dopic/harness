# SP1 · Steering Loop Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn recurring failures into proposals for new guides or sensors: hooks log when they fire, sessions log what they cost, `harness retro` aggregates both deterministically, and `/retro` proposes at most one item through the normal gate.

**Architecture:** A sourced shell helper (`core/hooks/sensor-log.sh`) gives every hook one best-effort function that appends a JSON line to `.harness/log/sensors.jsonl` when it fires, with the work item derived from the branch name. A new SessionEnd hook sums de-duplicated token usage from the session transcript and its subagent transcripts into `.harness/log/sessions.jsonl`. A new `harness retro` subcommand turns both logs into a JSON summary (firings by hook/rule, cost per item, outliers above 3× the median); the `/retro` command reads that JSON plus upstream review blockers through a new provider recipe and proposes one item.

**Tech Stack:** Bash (macOS `/bin/bash` 3.2 compatible), Python ≥ 3.10 standard library, pytest, PyYAML (already declared), `gh` / `az` recipes in Markdown.

**Spec:** `docs/superpowers/specs/2026-09-16-harness-adequacy-design.md` (section "SP1 · Steering loop")

## Global Constraints

- No new dependencies. Hooks use only `bash`, `python3`, `git`; tests run hooks with `PATH=/usr/bin:/bin:/usr/local/bin`.
- Hooks must work under macOS `/bin/bash` 3.2 (no `mapfile`, no associative arrays, no `${var,,}`).
- Logging is best-effort: a log write failure never changes a hook's exit code or message.
- `.harness/log/` is a disposable local cache, git-ignored in the target repo; the source of truth stays upstream.
- Log line formats (exact keys):
  - `sensors.jsonl`: `{"ts", "item", "hook", "rule", "file"}` — `item` is the digits of a `<item-id>-<slug>` branch (`123-x` → `"123"`, `AB123-x` → `"123"`), else `null`; `file` is repo-relative or `null`.
  - `sessions.jsonl`: `{"ts", "item", "session", "tokens"}` with `tokens = {"input", "cache_write", "cache_read", "output"}`.
- Rule ids: `compiled-artifact`, `raw-drawio` (protect-compiled); `todo-without-item`, `disabled-test` (check-conventions); `test-fast-red` (stop-test-gate). Hook names in logs are the script stems.
- Blocker taxonomy (exact): `context` · `scope` · `test-gap` · `architecture` · `security` · `other`; reviewers write `[blocker:<category>]`, a bare `[blocker]` counts as `other`.
- `/retro` proposes **at most one** item and never edits core, overrides, hooks or `harness.yaml`.
- No new agents, no new gate labels, no new `harness.yaml` sections (a new key under the existing `hooks:` is allowed).
- SP0 budget holds without raising a ceiling, or with a ceiling commit of its own.
- Ruff rule set pinned in `installer/pyproject.toml`; `ruff check installer core` clean; never `ruff format`. `shellcheck core/hooks/*.sh` clean.
- SP1 changes `core/` and the CLI: bump `core/VERSION` and `harness_cli.__version__` together to `0.9.0` (Task 4).
- Controller decision recorded with the owner: local-log aggregation is the deterministic `harness retro` subcommand (reverses the spec's rejection of a report command — it now has a consumer and tests). Task 4 updates the spec accordingly.

---

## File Structure

| File | Change | Responsibility |
|---|---|---|
| `core/hooks/sensor-log.sh` | Create | Sourced helper: `harness_item`, `sensor_log` (never wired as a hook) |
| `core/hooks/protect-compiled.sh` | Modify | Log `compiled-artifact` / `raw-drawio` when blocking |
| `core/hooks/check-conventions.sh` | Modify | Emit fired rules on stdout; log each once |
| `core/hooks/stop-test-gate.sh` | Modify | Log `test-fast-red` when blocking |
| `core/hooks/session-log.sh` | Create | SessionEnd: de-duplicated token totals incl. subagents |
| `installer/harness_cli.py` | Modify | `LOG_DIR`, `session_log` hook spec + timeout, `ensure_gitignored`, `retro` subcommand, `/retro` in CLAUDE.md, version |
| `installer/tests/test_hooks.py` | Modify | Sensor-log and session-log behaviour |
| `installer/tests/test_compile.py` | Modify | Timeout entry, `.gitignore` handling |
| `installer/tests/test_retro.py` | Create | Aggregation and command output |
| `core/rules/review.md`, `core/rules/engineering.md` | Modify | Taxonomy, escalation marker, branch convention |
| `core/agents/code-reviewer.md`, `core/agents/security-reviewer.md`, `core/agents/orchestrator.md`, `core/workflows/development-cycle.md` | Modify | Categorised blockers, escalation marker, new verb |
| `core/commands/retro.md` | Create | The `/retro` command |
| `providers/interface.md`, `providers/github.md`, `providers/azure-devops.md`, `providers/gitlab.md` | Modify | `list_closed_since` verb and recipes |
| `schema/harness.yaml`, `README.md`, `core/VERSION`, spec | Modify | Documentation and version |

---

### Task 1: Hooks log when they fire

**Files:**
- Create: `core/hooks/sensor-log.sh`
- Modify: `core/hooks/protect-compiled.sh`, `core/hooks/check-conventions.sh`, `core/hooks/stop-test-gate.sh`
- Test: `installer/tests/test_hooks.py` (append)

**Interfaces:**
- Consumes: existing test helpers in `installer/tests/test_hooks.py`: `run(script, file_path, project_dir, extra=None)`, `stop_gate(tmp_path, test_fast_line, cmd_ran_marker=None)`, `HOOKS`.
- Produces:
  - Shell functions (sourced via `. "$(dirname "$0")/sensor-log.sh"`): `harness_item` (prints item digits or nothing), `sensor_log <hook> <rule> [file]` (always returns 0).
  - Test helpers appended to `test_hooks.py`, used again in Task 2: `log_lines(project_dir, name="sensors.jsonl") -> list[dict]`, `on_branch(project_dir, branch) -> None`.

- [ ] **Step 1: Write the failing tests**

Append to `installer/tests/test_hooks.py`:

```python


# ---------------------------------------------------------------- sensor log

def log_lines(project_dir, name="sensors.jsonl"):
    p = project_dir / ".harness/log" / name
    return [json.loads(line) for line in p.read_text().splitlines()] if p.exists() else []


def on_branch(project_dir, branch):
    subprocess.run(["git", "init", "-q", "-b", branch, str(project_dir)], check=True)


def test_a_blocked_edit_is_logged_with_its_rule_and_file(tmp_path):
    on_branch(tmp_path, "123-expired-card")
    assert run("protect-compiled.sh", tmp_path / ".claude/agents/qa.md", tmp_path).returncode == 2
    [line] = log_lines(tmp_path)
    assert {k: line[k] for k in ("item", "hook", "rule", "file")} == {
        "item": "123", "hook": "protect-compiled", "rule": "compiled-artifact",
        "file": ".claude/agents/qa.md"}
    assert line["ts"].startswith("20")


def test_a_raw_drawio_block_is_logged_under_its_own_rule(tmp_path):
    run("protect-compiled.sh", tmp_path / "docs/c4.drawio", tmp_path)
    assert [line["rule"] for line in log_lines(tmp_path)] == ["raw-drawio"]


@pytest.mark.parametrize("branch, item", [("AB45-login", "45"), ("main", None),
                                          ("feature-123", None)])
def test_the_item_comes_from_the_branch_name_or_is_left_empty(tmp_path, branch, item):
    on_branch(tmp_path, branch)
    run("protect-compiled.sh", tmp_path / "CLAUDE.md", tmp_path)
    assert log_lines(tmp_path)[0]["item"] == item


def test_an_allowed_edit_leaves_no_log_behind(tmp_path):
    run("protect-compiled.sh", tmp_path / "src/app.py", tmp_path)
    assert not (tmp_path / ".harness").exists()


def test_each_convention_that_fired_is_logged_once(tmp_path):
    f = tmp_path / "tests/test_a.py"
    f.parent.mkdir()
    f.write_text("x = 1  # TODO later\n# TODO again\n@pytest.mark.skip\ndef test_x(): pass\n")
    assert run("check-conventions.sh", f, tmp_path).returncode == 2
    assert sorted((line["rule"], line["file"]) for line in log_lines(tmp_path)) == [
        ("disabled-test", "tests/test_a.py"), ("todo-without-item", "tests/test_a.py")]


def test_a_red_stop_gate_is_logged(tmp_path):
    assert stop_gate(tmp_path, '  test_fast: "exit 1"').returncode == 2
    [line] = log_lines(tmp_path)
    assert (line["hook"], line["rule"], line["file"]) == ("stop-test-gate", "test-fast-red", None)


def test_a_log_that_cannot_be_written_does_not_change_the_verdict(tmp_path):
    (tmp_path / ".harness").write_text("a file where the log directory should be")
    r = run("protect-compiled.sh", tmp_path / "CLAUDE.md", tmp_path)
    assert r.returncode == 2 and "compiled artifact" in r.stderr
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python3 -m pytest installer/tests/test_hooks.py -q -k "logged or branch_name or no_log or cannot_be_written"`
Expected: the logging tests FAIL (no `.harness/log/sensors.jsonl` is written; `ValueError: not enough values to unpack`); `test_an_allowed_edit_leaves_no_log_behind` and `test_a_log_that_cannot_be_written_does_not_change_the_verdict` already PASS.

- [ ] **Step 3: Create the helper**

Create `core/hooks/sensor-log.sh`:

```bash
#!/usr/bin/env bash
# Sourced by the hooks, never wired on its own. When a guard FIRES it appends one line to
# .harness/log/sensors.jsonl — the local signal `harness retro` aggregates. Logging is
# best-effort by design: nothing here may change the exit code of the hook that sourced it.

# The work item a branch named `<item-id>-<slug>` stands for (rules/engineering.md):
# `123-expired-card` → 123, `AB123-expired-card` → 123. Anything else → empty.
harness_item() {
  local branch
  branch=$(git -C "${CLAUDE_PROJECT_DIR:-.}" symbolic-ref --short HEAD 2>/dev/null) || return 0
  [[ $branch =~ ^(AB)?([0-9]+)- ]] && printf '%s' "${BASH_REMATCH[2]}"
  return 0
}

# sensor_log <hook> <rule> [file]
sensor_log() {
  local root="${CLAUDE_PROJECT_DIR:-.}"
  mkdir -p "$root/.harness/log" 2>/dev/null || return 0
  python3 -c '
import json, sys
from datetime import datetime, timezone
hook, rule, file, item = sys.argv[1:5]
print(json.dumps({"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  "item": item or None, "hook": hook, "rule": rule, "file": file or None}))
' "$1" "$2" "${3:-}" "$(harness_item)" >> "$root/.harness/log/sensors.jsonl" 2>/dev/null
  return 0
}
```

- [ ] **Step 4: Log from `protect-compiled.sh`**

In `core/hooks/protect-compiled.sh`, directly after the line `input=$(cat)`, insert:

```bash
# shellcheck source=/dev/null
. "$(dirname "$0")/sensor-log.sh"
```

In the compiled-artifact branch, between its `echo … >&2` line and `exit 2;;`, insert:

```bash
    sensor_log protect-compiled compiled-artifact "${fp#"$root"/}"
```

In the `*.drawio)` branch, between its `echo … >&2` line and `exit 2;;`, insert:

```bash
    sensor_log protect-compiled raw-drawio "${fp#"$root"/}"
```

- [ ] **Step 5: Log from `stop-test-gate.sh`**

In `core/hooks/stop-test-gate.sh`, directly after the line `input=$(cat)`, insert:

```bash
# shellcheck source=/dev/null
. "$(dirname "$0")/sensor-log.sh"
```

Between the closing `  } >&2` of the failure message and the `  exit 2` that follows it, insert:

```bash
  sensor_log stop-test-gate test-fast-red
```

- [ ] **Step 6: Log from `check-conventions.sh`**

In `core/hooks/check-conventions.sh`:

1. Directly after `input=$(cat)`, insert:

```bash
# shellcheck source=/dev/null
. "$(dirname "$0")/sensor-log.sh"
```

2. Replace the line `printf '%s' "$input" | python3 -c '` with:

```bash
fired=$(printf '%s' "$input" | python3 -c '
```

3. Replace the two `found.append(...)` statements with (a rule id is added as the second tuple element):

```python
    if TODO.search(line) and not ITEM.search(line):
        found.append((n, "todo-without-item",
                      "TODO without a work item id (rules/engineering.md): "
                      + line.strip()[:100]))
    if is_test and DISABLED.search(line):
        found.append((n, "disabled-test",
                      "disabled or exclusive test (rules/qa.md — fix it or delete "
                      "it, `skip` is not a state): " + line.strip()[:100]))
```

4. Replace `    for n, msg in found[:10]:` with `    for n, _rule, msg in found[:10]:`.

5. Replace the final block, from the line `    sys.exit(2)` inside `if found:` to the end of the file (currently `    sys.exit(2)`, `sys.exit(0)`, `'`, `exit $?`), with:

```bash
    for rule in sorted({r for _n, r, _m in found}):
        print(f"{rule}\t{rel}")     # stdout: what fired, for the sensor log
    sys.exit(2)
sys.exit(0)
')
rc=$?
if [ "$rc" -eq 2 ]; then
  while IFS=$'\t' read -r rule file; do
    [ -n "$rule" ] && sensor_log check-conventions "$rule" "$file"
  done <<< "$fired"
fi
exit "$rc"
```

(The findings still go to stderr exactly as before; only the rule ids go to stdout, which a PostToolUse exit-2 hook does not show the agent.)

- [ ] **Step 7: Run the hook tests**

Run: `python3 -m pytest installer/tests/test_hooks.py -q`
Expected: all PASS (34 existing + 9 new = 43).

- [ ] **Step 8: Lint and full suite**

Run: `shellcheck core/hooks/*.sh && ruff check installer core && python3 -m pytest installer -q`
Expected: shellcheck silent, `All checks passed!`, `89 passed`.

- [ ] **Step 9: Commit**

```bash
git add core/hooks/sensor-log.sh core/hooks/protect-compiled.sh core/hooks/check-conventions.sh core/hooks/stop-test-gate.sh installer/tests/test_hooks.py
git commit -m "feat(hooks): log every guard that fires, with its rule and the branch's item

Co-Authored-By: Claude Opus 5 (1M context) <noreply@anthropic.com>"
```

---

### Task 2: Session token log, wired and git-ignored

**Files:**
- Create: `core/hooks/session-log.sh`
- Modify: `installer/harness_cli.py` (constants near line 26; `HOOK_SPECS` near line 401; new `ensure_gitignored` before `compile_claude_code`; hook entry loop and `sync_settings` call inside `compile_claude_code`; `init` template `hooks:` block near line 340)
- Modify: `schema/harness.yaml` (`hooks:` block), `README.md` ("Enforcement layers")
- Test: `installer/tests/test_hooks.py` (append), `installer/tests/test_compile.py` (append + import)

**Interfaces:**
- Consumes: `sensor-log.sh` `harness_item` (Task 1); `log_lines`, `on_branch` test helpers (Task 1).
- Produces:
  - `LOG_DIR = ".harness/log"` (module constant in `harness_cli`) — used by Task 3.
  - `ensure_gitignored(repo: Path, entry: str) -> bool` (True when a line was added).
  - `HOOK_TIMEOUTS: dict[str, int]` = `{"session-log.sh": 10}`.
  - `HOOK_SPECS` row `("session_log", True, "SessionEnd", "session-log.sh", None)`.

- [ ] **Step 1: Write the failing hook tests**

Append to `installer/tests/test_hooks.py`:

```python


# ---------------------------------------------------------------- session log

def assistant(msg_id, **usage):
    return json.dumps({"type": "assistant", "message": {"id": msg_id, "usage": usage}})


def end_session(project_dir, transcript, session_id="s1"):
    return subprocess.run(["bash", str(HOOKS / "session-log.sh")],
                          input=json.dumps({"session_id": session_id,
                                            "transcript_path": str(transcript),
                                            "reason": "other"}),
                          capture_output=True, text=True,
                          env={"PATH": "/usr/bin:/bin:/usr/local/bin",
                               "CLAUDE_PROJECT_DIR": str(project_dir)})


def test_a_session_logs_its_tokens_once_per_response_subagents_included(tmp_path):
    on_branch(tmp_path, "9-retro")
    transcript = tmp_path / "t/s1.jsonl"
    (transcript.parent / "s1/subagents").mkdir(parents=True)
    # one response is written as several entries repeating the same usage block
    transcript.write_text("\n".join([
        assistant("m1", input_tokens=10, output_tokens=5, cache_read_input_tokens=100),
        assistant("m1", input_tokens=10, output_tokens=5, cache_read_input_tokens=100),
        json.dumps({"type": "user", "message": {"content": "hi"}}),
        "not json",
    ]) + "\n")
    (transcript.parent / "s1/subagents/agent-x.jsonl").write_text(
        assistant("m2", input_tokens=1, output_tokens=2, cache_creation_input_tokens=30) + "\n")
    assert end_session(tmp_path, transcript).returncode == 0
    [line] = log_lines(tmp_path, "sessions.jsonl")
    assert (line["item"], line["session"]) == ("9", "s1")
    assert line["tokens"] == {"input": 11, "cache_write": 30, "cache_read": 100, "output": 7}


def test_a_missing_transcript_logs_nothing_and_never_fails(tmp_path):
    assert end_session(tmp_path, tmp_path / "nowhere.jsonl").returncode == 0
    assert log_lines(tmp_path, "sessions.jsonl") == []


def test_malformed_session_end_input_is_survivable(tmp_path):
    r = subprocess.run(["bash", str(HOOKS / "session-log.sh")], input="garbage",
                       capture_output=True, text=True,
                       env={"PATH": "/usr/bin:/bin", "CLAUDE_PROJECT_DIR": str(tmp_path)})
    assert r.returncode == 0
```

- [ ] **Step 2: Write the failing compile tests**

In `installer/tests/test_compile.py`, add `ensure_gitignored,` to the `from harness_cli import (...)` list directly after `compile_claude_code,`. Then append:

```python


def test_the_session_log_hook_gets_room_to_read_long_transcripts(compiled):
    repo, _ = compiled
    settings = json.loads((repo / ".claude/settings.json").read_text())
    [entry] = settings["hooks"]["SessionEnd"]
    assert entry["hooks"][0]["command"].endswith("session-log.sh")
    assert entry["hooks"][0]["timeout"] == 10


def test_install_keeps_the_local_log_out_of_git(compiled):
    repo, _ = compiled
    assert ".harness/log/" in (repo / ".gitignore").read_text().splitlines()


@pytest.mark.parametrize("before, after", [
    ("", ".harness/log/\n"),
    ("node_modules/", "node_modules/\n.harness/log/\n"),
    ("dist/\n", "dist/\n.harness/log/\n"),
    ("dist/\n.harness/log/\n", "dist/\n.harness/log/\n"),
])
def test_the_gitignore_line_is_added_once_and_the_rest_is_left_alone(tmp_path, before, after):
    if before:
        (tmp_path / ".gitignore").write_text(before)
    ensure_gitignored(tmp_path, ".harness/log/")
    assert (tmp_path / ".gitignore").read_text() == after
```

- [ ] **Step 3: Run them to verify they fail**

Run: `python3 -m pytest installer/tests/test_hooks.py installer/tests/test_compile.py -q`
Expected: collection ERROR in `test_compile.py` (`ImportError: cannot import name 'ensure_gitignored'`); the session-log hook tests FAIL (`session-log.sh` does not exist).

- [ ] **Step 4: Create the SessionEnd hook**

Create `core/hooks/session-log.sh`:

```bash
#!/usr/bin/env bash
# SessionEnd hook — appends one line to .harness/log/sessions.jsonl with the tokens this
# session spent, the main transcript plus every subagent it dispatched (where /dev spends
# most of them). Totals are cumulative for the session, so when a resumed session ends
# again its newer line supersedes the older one. Cannot block; never fails the session.
input=$(cat)
root="${CLAUDE_PROJECT_DIR:-.}"
# shellcheck source=/dev/null
. "$(dirname "$0")/sensor-log.sh"
mkdir -p "$root/.harness/log" 2>/dev/null || exit 0
# shellcheck disable=SC2016  # the python source must reach the interpreter verbatim
printf '%s' "$input" | python3 -c '
import json, sys
from datetime import datetime, timezone
from pathlib import Path

try:
    d = json.load(sys.stdin)
except ValueError:
    sys.exit(0)
main = Path(d.get("transcript_path") or "")
if not main.is_file():
    sys.exit(0)
session = d.get("session_id") or main.stem
files = [main] + sorted((main.parent / session / "subagents").glob("*.jsonl"))

# A response is written as several transcript entries that repeat the same usage block,
# so usage is keyed by message id: summing entries would count it two or three times.
usage = {}
for f in files:
    try:
        lines = f.open(encoding="utf-8", errors="replace")
    except OSError:
        continue
    with lines:
        for line in lines:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            m = e.get("message") if isinstance(e, dict) else None
            if e.get("type") == "assistant" and isinstance(m, dict) and m.get("usage"):
                usage[(f.name, m.get("id"))] = m["usage"]

FIELDS = {"input": "input_tokens", "cache_write": "cache_creation_input_tokens",
          "cache_read": "cache_read_input_tokens", "output": "output_tokens"}
tokens = {k: sum(int(u.get(v) or 0) for u in usage.values()) for k, v in FIELDS.items()}
print(json.dumps({"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  "item": sys.argv[1] or None, "session": session, "tokens": tokens}))
' "$(harness_item)" >> "$root/.harness/log/sessions.jsonl" 2>/dev/null
exit 0
```

- [ ] **Step 5: Wire it in the CLI**

In `installer/harness_cli.py`:

1. Directly below `MANIFEST = ".harness/manifest.json"`, add:

```python
LOG_DIR = ".harness/log"          # hook firings + session tokens; local, disposable
```

2. In `HOOK_SPECS`, add this row after the `stop_test_gate` row, and add `HOOK_TIMEOUTS` right after the list's closing `]`:

```python
    ("session_log",       True,  "SessionEnd",   "session-log.sh",      None),
]
# SessionEnd hooks share a 1.5 s budget unless an entry asks for more; reading a long
# session's transcripts (subagents included) should never be cut off halfway.
HOOK_TIMEOUTS = {"session-log.sh": 10}
```

3. Directly above `def compile_claude_code(`, add:

```python
def ensure_gitignored(repo: Path, entry: str) -> bool:
    """Add one line to the repo's .gitignore unless it is already there. The repo owns
    the file; harness only makes sure its disposable local log never lands in a commit."""
    p = repo / ".gitignore"
    text = p.read_text() if p.exists() else ""
    if entry in text.splitlines():
        return False
    p.write_text(text + ("" if not text or text.endswith("\n") else "\n") + entry + "\n")
    return True


```

4. In `compile_claude_code`, in the loop `for event, script, matcher in wanted_hooks(hooks_cfg):`, directly after the line that builds `e: dict = {"hooks": [...]}`, add:

```python
        if script in HOOK_TIMEOUTS:
            e["hooks"][0]["timeout"] = HOOK_TIMEOUTS[script]
```

5. Directly after `    settings_report = sync_settings(repo, settings_hooks)`, add:

```python
    ensure_gitignored(repo, LOG_DIR + "/")
```

6. In the `harness init` template's `hooks:` block (the line `  stop_test_gate: false      # OPT-IN: block finishing while fast tests fail on a dirty tree`), add below it:

```yaml
  session_log: true          # at session end: log the tokens spent (read by `harness retro`)
```

- [ ] **Step 6: Document it**

In `schema/harness.yaml`, below the `stop_test_gate:` entry and its two continuation comment lines, add:

```yaml
  session_log: true            # SessionEnd: appends the session's tokens (subagents included)
                               # to .harness/log/sessions.jsonl — local, git-ignored, read by
                               # `harness retro`. Hooks that block also log there
                               # (sensors.jsonl), whatever this key says.
```

In `README.md`, section "Enforcement layers", after the `stop_test_gate` bullet (ending "…genuinely fast."), add:

```markdown
- `session_log` (SessionEnd) — appends what the session spent in tokens, subagents
  included, to `.harness/log/sessions.jsonl`. On by default; never blocks.

Every guard above that blocks also appends one line to `.harness/log/sensors.jsonl`
(hook, rule, file, and the item read from a `<item-id>-<slug>` branch). The log is
local and git-ignored (`harness install` adds it to `.gitignore`); `harness retro`
turns it into the numbers `/retro` works from.
```

- [ ] **Step 7: Run tests, lint, budget**

Run: `python3 -m pytest installer -q && ruff check installer core && shellcheck core/hooks/*.sh`
Expected: `98 passed` (89 + 3 hook + 6 compile), `All checks passed!`, shellcheck silent. The SP0 budget test is part of the suite and must pass unchanged.

- [ ] **Step 8: Commit**

```bash
git add core/hooks/session-log.sh installer/harness_cli.py installer/tests/test_hooks.py installer/tests/test_compile.py schema/harness.yaml README.md
git commit -m "feat(hooks): log each session's token spend, subagents included, git-ignored

Co-Authored-By: Claude Opus 5 (1M context) <noreply@anthropic.com>"
```

---

### Task 3: `harness retro` aggregates the logs

**Files:**
- Modify: `installer/harness_cli.py` (imports; new section before the `# ---- main` divider near line 1311; `main()` subparser)
- Create: `installer/tests/test_retro.py`
- Modify: `README.md` (install command block)

**Interfaces:**
- Consumes: `LOG_DIR` (Task 2); log line formats (Global Constraints).
- Produces:
  - `COST_WEIGHTS: dict[str, float]`, `OUTLIER_FACTOR = 3`
  - `read_jsonl(path: Path) -> list[dict]`
  - `cost_units(tokens: dict) -> float`
  - `retro_summary(sensors: list[dict], sessions: list[dict], since: str) -> dict` returning `{"since": str, "firings": [{"hook", "rule", "count", "items": [str]}], "items": [{"item": str|None, "sessions": int, "cost_units": float, "outlier": bool}], "median_cost_units": float|None}`
  - `cmd_retro(args)` with `args.repo: str`, `args.days: int`; CLI `harness retro [--days N]` prints that dict as JSON — consumed by `/retro` in Task 4.

- [ ] **Step 1: Write the failing tests**

Create `installer/tests/test_retro.py`:

```python
"""`harness retro` does the counting `/retro` would otherwise do in its head. A median an
agent eyeballs is a number nobody can reproduce; these are the numbers it must use."""
import argparse
import json

from harness_cli import cmd_retro, cost_units, read_jsonl, retro_summary


def session(sid, item, ts="2026-09-10T10:00:00+00:00", **tokens):
    return {"ts": ts, "item": item, "session": sid,
            "tokens": {"input": 0, "cache_write": 0, "cache_read": 0, "output": 0, **tokens}}


def firing(hook, rule, item=None, ts="2026-09-10T10:00:00+00:00"):
    return {"ts": ts, "item": item, "hook": hook, "rule": rule, "file": "x.py"}


def test_cost_weighs_each_kind_of_token_by_its_price():
    assert cost_units({"input": 10, "cache_write": 4, "cache_read": 100, "output": 2}) == \
        10 * 1.0 + 4 * 1.25 + 100 * 0.1 + 2 * 5.0


def test_firings_are_counted_by_hook_and_rule_with_the_items_they_hit():
    out = retro_summary([firing("check-conventions", "todo-without-item", "7"),
                         firing("check-conventions", "todo-without-item", "9"),
                         firing("check-conventions", "todo-without-item", "7"),
                         firing("protect-compiled", "compiled-artifact")], [], "2026-09-01")
    assert out["firings"] == [
        {"hook": "check-conventions", "rule": "todo-without-item", "count": 3,
         "items": ["7", "9"]},
        {"hook": "protect-compiled", "rule": "compiled-artifact", "count": 1, "items": []}]


def test_rows_before_the_window_are_left_out():
    out = retro_summary([firing("h", "r", ts="2026-08-31T23:59:59+00:00")],
                        [session("s", "1", ts="2026-08-01T00:00:00+00:00", input=5)],
                        "2026-09-01")
    assert out["firings"] == [] and out["items"] == []


def test_a_resumed_session_counts_once_with_its_latest_totals():
    out = retro_summary([], [session("s", "1", input=100),
                             session("s", "1", ts="2026-09-11T10:00:00+00:00", input=300)],
                        "2026-09-01")
    assert out["items"] == [{"item": "1", "sessions": 1, "cost_units": 300.0,
                             "outlier": False}]


def test_an_item_far_above_the_median_is_flagged():
    rows = [session("a", "1", input=100), session("b", "2", input=100),
            session("c", "3", input=100), session("d", "4", input=1000)]
    out = retro_summary([], rows, "2026-09-01")
    assert out["median_cost_units"] == 100.0
    assert [it["item"] for it in out["items"] if it["outlier"]] == ["4"]


def test_sessions_on_no_item_are_reported_but_never_flagged():
    out = retro_summary([], [session("a", "1", input=10), session("b", None, input=5000)],
                        "2026-09-01")
    unbound = next(it for it in out["items"] if it["item"] is None)
    assert unbound["outlier"] is False and unbound["cost_units"] == 5000.0


def test_a_torn_line_in_a_log_is_skipped(tmp_path):
    p = tmp_path / "sensors.jsonl"
    p.write_text(json.dumps(firing("h", "r")) + "\n" + '{"ts": "2026-09-1')
    assert len(read_jsonl(p)) == 1
    assert read_jsonl(tmp_path / "missing.jsonl") == []


def test_the_command_prints_the_summary_of_the_repo_logs(tmp_path, capsys):
    log = tmp_path / ".harness/log"
    log.mkdir(parents=True)
    (log / "sensors.jsonl").write_text(json.dumps(firing("h", "r", "5", ts="2999-01-01")) + "\n")
    cmd_retro(argparse.Namespace(repo=str(tmp_path), days=30))
    out = json.loads(capsys.readouterr().out)
    assert out["firings"][0]["count"] == 1 and out["items"] == []
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python3 -m pytest installer/tests/test_retro.py -q`
Expected: collection ERROR — `ImportError: cannot import name 'cmd_retro' from 'harness_cli'`.

- [ ] **Step 3: Implement the aggregation**

In `installer/harness_cli.py`:

1. Imports: add `import statistics` after `import shutil`, and change `from datetime import date` to `from datetime import date, timedelta`.

2. Directly above the `# ---------------------------------------------------------------- main` divider, insert:

```python
# ---------------------------------------------------------------- retro

# Relative cost of one token of each kind — the ratios Anthropic prices by, so items
# compare by what they cost rather than by a raw count cache reads would dominate.
COST_WEIGHTS = {"input": 1.0, "cache_write": 1.25, "cache_read": 0.1, "output": 5.0}
OUTLIER_FACTOR = 3


def read_jsonl(path: Path) -> list[dict]:
    """Every well-formed object in a log file. A torn last line from an interrupted
    write is the normal case for an append-only log, not an error."""
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(errors="replace").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def cost_units(tokens: dict) -> float:
    return sum(w * float(tokens.get(k) or 0) for k, w in COST_WEIGHTS.items())


def retro_summary(sensors: list[dict], sessions: list[dict], since: str) -> dict:
    """What `/retro` reads instead of counting by itself: hook firings by rule, and the
    cost of each item with the ones far above the window's median flagged."""
    firings: dict[tuple[str, str], dict] = {}
    for row in sensors:
        if str(row.get("ts", "")) < since:
            continue
        key = (str(row.get("hook")), str(row.get("rule")))
        f = firings.setdefault(key, {"hook": key[0], "rule": key[1], "count": 0,
                                     "items": set()})
        f["count"] += 1
        if row.get("item"):
            f["items"].add(str(row["item"]))

    latest: dict[str, dict] = {}   # totals are cumulative per session: the last line wins
    for row in sessions:
        if str(row.get("ts", "")) >= since and row.get("session"):
            latest[str(row["session"])] = row
    items: dict[str, dict] = {}
    for row in latest.values():
        name = str(row["item"]) if row.get("item") else None
        it = items.setdefault(name or "", {"item": name, "sessions": 0, "cost_units": 0.0})
        it["sessions"] += 1
        it["cost_units"] += cost_units(row.get("tokens") or {})

    bound = [it["cost_units"] for it in items.values() if it["item"]]
    median = statistics.median(bound) if bound else None
    for it in items.values():
        it["cost_units"] = round(it["cost_units"], 1)
        it["outlier"] = bool(it["item"] and median and
                             it["cost_units"] > OUTLIER_FACTOR * median)
    return {
        "since": since,
        "firings": sorted(({**f, "items": sorted(f["items"])} for f in firings.values()),
                          key=lambda f: (-f["count"], f["hook"], f["rule"])),
        "items": sorted(items.values(), key=lambda it: -it["cost_units"]),
        "median_cost_units": round(median, 1) if median is not None else None,
    }


def cmd_retro(args: argparse.Namespace) -> None:
    repo = Path(args.repo).resolve()
    since = (date.today() - timedelta(days=args.days)).isoformat()
    log = repo / LOG_DIR
    print(json.dumps(retro_summary(read_jsonl(log / "sensors.jsonl"),
                                   read_jsonl(log / "sessions.jsonl"), since), indent=2))


```

3. In `main()`, directly after the `doctor` subparser's `p.set_defaults(fn=cmd_doctor)`, add:

```python

    p = sub.add_parser("retro", help="aggregate the local sensor and session logs (JSON)")
    p.add_argument("--days", type=int, default=30, help="window, in days (default: 30)")
    p.set_defaults(fn=cmd_retro)
```

4. Update the module docstring's first line from `"""harness CLI — init | install | update | doctor.` to `"""harness CLI — init | install | update | doctor | retro.`

- [ ] **Step 4: Run the tests**

Run: `python3 -m pytest installer/tests/test_retro.py -q`
Expected: `8 passed`.

- [ ] **Step 5: Document the command**

In `README.md`, in the bash block that lists `harness init` / `harness provider-setup` / `harness install` / `harness doctor`, add after the `harness doctor` line:

```bash
harness retro --days 30             # hook firings by rule + cost per item, as JSON (/retro reads it)
```

- [ ] **Step 6: Full suite and lint**

Run: `python3 -m pytest installer -q && ruff check installer core`
Expected: `106 passed`, `All checks passed!`.

- [ ] **Step 7: Commit**

```bash
git add installer/harness_cli.py installer/tests/test_retro.py README.md
git commit -m "feat(retro): aggregate hook firings and per-item cost deterministically

Co-Authored-By: Claude Opus 5 (1M context) <noreply@anthropic.com>"
```

---

### Task 4: Categorised blockers, `/retro`, the provider recipe, and the release

**Files:**
- Modify: `core/rules/review.md`, `core/rules/engineering.md`
- Modify: `core/agents/code-reviewer.md`, `core/agents/security-reviewer.md`, `core/agents/orchestrator.md`, `core/workflows/development-cycle.md`
- Create: `core/commands/retro.md`
- Modify: `providers/interface.md`, `providers/github.md`, `providers/azure-devops.md`, `providers/gitlab.md`
- Modify: `installer/harness_cli.py` (`render_claude_md` commands line; `__version__`), `core/VERSION`
- Modify: `docs/superpowers/specs/2026-09-16-harness-adequacy-design.md`
- Test: existing suite (compile, budget, version lock)

**Interfaces:**
- Consumes: `harness retro --days N` JSON (Task 3); log files (Tasks 1–2).
- Produces: `/retro` command; provider verb `list_closed_since(date)`; markers `[blocker:<category>]` and `[harness:escalation]`.

- [ ] **Step 1: Taxonomy and escalation marker in `rules/review.md`**

Replace:

```
- **Severity is explicit.** Prefix each comment: `[blocker]`, `[should]`, `[nit]`.
  Only blockers hold the merge. Three nits don't add up to a blocker.
```

with:

```
- **Severity is explicit.** Prefix each comment: `[blocker:<category>]`, `[should]`,
  `[nit]`. Only blockers hold the merge. Three nits don't add up to a blocker.
- **A blocker names its category:** `context` (the item lacked what was needed) ·
  `scope` (beyond or short of the scenarios) · `test-gap` (behaviour no spec or test
  proves) · `architecture` (contradicts an ADR, a boundary or the Haiku) · `security` ·
  `other`. `/retro` counts them to find the failure worth a new guide or sensor; a bare
  `[blocker]` counts as `other`.
```

Replace:

```
- **Two rounds without convergence → escalate.** Comment mentioning Douglas with a
  one-paragraph summary of the disagreement and both positions. Stop looping.
```

with:

```
- **Two rounds without convergence → escalate.** A comment starting with
  `[harness:escalation]`, mentioning Douglas, with a one-paragraph summary of the
  disagreement and both positions. Stop looping.
```

- [ ] **Step 2: Branch convention in `rules/engineering.md`**

Directly after the Conventional Commits bullet (the one ending "`Refs #123` links without closing."), add:

```
- **One branch per item, named `<item-id>-<slug>`** (`123-expired-card`;
  `AB123-expired-card` on Azure DevOps). The hooks read the item from it: a branch
  without the id logs its guard firings and token spend against no item.
```

- [ ] **Step 3: Agents and workflow speak the new markers**

In `core/agents/code-reviewer.md`, replace:

```
- Severity prefixes: `[blocker]` / `[should]` / `[nit]`. Only blockers hold the merge.
```

with:

```
- Severity prefixes: `[blocker:<category>]` / `[should]` / `[nit]` (categories in
  `rules/review.md`). Only blockers hold the merge.
```

and replace:

```
- Two rounds without convergence → summarize both positions in a comment mentioning
  Douglas; stop.
```

with:

```
- Two rounds without convergence → summarize both positions in a `[harness:escalation]`
  comment mentioning Douglas; stop.
```

In `core/agents/security-reviewer.md`, replace every `` `[blocker]` `` with `` `[blocker:security]` `` (two occurrences: "Any = `[blocker]`" and "dependency = `[blocker]`").

In `core/agents/orchestrator.md`:
- in the frontmatter, change `provider-verbs: [list_by_gate_state, update_item, comment, set_gate_state, link_items, get_pr_diff]` to `provider-verbs: [list_by_gate_state, list_closed_since, update_item, comment, set_gate_state, link_items, get_pr_diff]`;
- replace:

```
- Reviews looping forever: after two rounds without convergence, comment mentioning
  Douglas and stop.
```

with:

```
- Reviews looping forever: after two rounds without convergence, a
  `[harness:escalation]` comment mentioning Douglas, and stop.
```

In `core/workflows/development-cycle.md`, replace:

```
6. Two review rounds without convergence → comment mentioning Douglas; stop.
```

with:

```
6. Two review rounds without convergence → `[harness:escalation]` comment mentioning
   Douglas; stop.
```

- [ ] **Step 4: The `/retro` command**

Create `core/commands/retro.md`:

```markdown
---
name: retro
agent: orchestrator
description: Find the recurring failure worth a new guide or sensor and propose one item for it.
argument-hint: "[days — default 30]"
---
Act as the **orchestrator**. Window: the last $ARGUMENTS days (30 if empty).

1. **Local signal.** Run `harness retro --days <N>`: hook firings by rule, and cost per
   item (`outlier: true` = above 3× the window's median). Use its numbers as given —
   never recount the logs yourself.
2. **Upstream signal.** `list_closed_since` from `provider.md`: in the comments of items
   and PRs closed in the window, count `[blocker:<category>]` by category (a bare
   `[blocker]` is `other`), `[harness:escalation]` comments, and
   `harness:needs-revision` rounds.
3. **Report here:** categories and rules with counts and links, outlier items.
4. **Pick one:** the failure seen on two or more items with the highest frequency × cost.
   If nothing recurs, say so and stop.
5. **Propose it:** dispatch the issue-writer for ONE Tech Debt item at
   `harness:proposed` — the failure, the evidence links, and the control that would
   have prevented or caught it: a rule override (`.harness/overrides/rules/`), a hook
   check, or a structural test. Then STOP.

Never change the core, overrides, hooks or `harness.yaml` yourself: the fix goes
through the gate like any other item.
```

- [ ] **Step 5: The provider verb and recipes**

In `providers/interface.md`, in the Verbs table, add a row directly after the `list_by_gate_state(state)` row:

```
| `list_closed_since(date)` | items and PRs closed on or after `date`, with their comments — `/retro`'s upstream signal |
```

In `providers/github.md`, insert directly before `### create_pr`:

````markdown
### list_closed_since
```bash
SINCE=<YYYY-MM-DD>
gh issue list -R "$REPO" --state closed --search "closed:>=$SINCE" --limit 200 \
  --json number,title,url
gh pr list -R "$REPO" --state merged --search "merged:>=$SINCE" --limit 200 \
  --json number,title,url
gh issue view <N> -R "$REPO" --json comments --jq '.comments[].body'
gh pr view <PR> -R "$REPO" --json reviews,comments --jq '.reviews[].body, .comments[].body'
gh api "repos/$REPO/pulls/<PR>/comments" --paginate --jq '.[].body'   # line comments
# needs-revision rounds on an item:
gh api "repos/$REPO/issues/<N>/events" --paginate \
  --jq '[.[] | select(.event == "labeled" and .label.name == "harness:needs-revision")] | length'
```

````

In `providers/azure-devops.md`, insert directly before `### create_pr`:

````markdown
### list_closed_since
Not yet validated end to end — confirm the `az devops invoke` route parameters on first
use and correct this recipe if they differ.
```bash
az boards query --wiql "SELECT [System.Id],[System.Title] FROM WorkItems \
 WHERE [System.Tags] CONTAINS 'harness:done' AND [System.ChangedDate] >= '<YYYY-MM-DD>' \
 AND [System.TeamProject] = @project"
az repos pr list --repository "{provider.repository}" --status completed --top 200 \
  --query "[?closedDate >= '<YYYY-MM-DD>'].{id:pullRequestId,title:title}"
az devops invoke --area wit --resource comments --api-version 7.1-preview \
  --route-parameters project="{provider.project}" workItemId=<ID>
az devops invoke --area git --resource pullRequestThreads --api-version 7.1 \
  --route-parameters project="{provider.project}" \
  repositoryId="{provider.repository}" pullRequestId=<PR>
# needs-revision rounds: updates whose System.Tags newValue gains harness:needs-revision
az devops invoke --area wit --resource updates --api-version 7.1 \
  --route-parameters project="{provider.project}" id=<ID>
```

````

In `providers/gitlab.md`, add a bullet directly after the verb-mapping bullet (the one whose last line is `` `request_changes/approve` → `glab mr note` + `glab mr approve`. ``) and before `- Auth check: `glab auth status`.`:

```
- `list_closed_since` → `glab issue list --closed` / `glab mr list --merged`, filtered by
  date, + `glab issue view --comments` / `glab mr view --comments`.
```

- [ ] **Step 6: `/retro` in the compiled CLAUDE.md, version bump**

In `installer/harness_cli.py`, in `render_claude_md`, replace the line

```
`/issue` `/triage` `/dev` `/review` `/qa` `/adr` `/haiku` `/c4` `/solution-diagram`
```

with

```
`/issue` `/triage` `/dev` `/review` `/qa` `/retro` `/adr` `/haiku` `/c4` `/solution-diagram`
```

Set `__version__ = "0.9.0"` in `installer/harness_cli.py` and write `0.9.0` (single line, trailing newline as before) to `core/VERSION`.

- [ ] **Step 7: Align the spec with the recorded decision**

In `docs/superpowers/specs/2026-09-16-harness-adequacy-design.md`:

- In "Explicitly rejected", delete the bullet that begins `- A run-event schema file and a `harness report` command` (both of its lines) and add in its place:

```
- A run-event schema file — a documented line format in each hook is enough.
```

- In "SP1 · Steering loop" → "`/retro [window]`", directly under the heading, add:

```
Counting is not left to the agent: `harness retro --days N` aggregates the two local logs
into JSON (firings by hook and rule; cost per item in relative cost units, with items
above 3× the window's median flagged), tested in `installer/tests/test_retro.py`. The
command consumes those numbers as given.
```

- In SP1 "Done when", replace the bullet beginning `- `/retro` against a fixture with synthetic upstream data` (both lines) with:

```
- `harness retro` is covered by unit tests on synthetic logs; the `/retro` command text
  is validated by running it once on a real repo (agent behaviour is not auto-tested —
  see "Explicitly rejected").
```

- In "Footprint of the whole roadmap", replace `- 1 new command (`/retro`); 1 new recipe per provider adapter` with `- 1 new command (`/retro`) and 1 CLI subcommand (`harness retro`); 1 new recipe per provider adapter`.

- [ ] **Step 8: Verify everything, budget included**

Run: `python3 -m pytest installer -q && ruff check installer core && shellcheck core/hooks/*.sh`
Expected: `106 passed` (the version-lock and SP0 budget tests included), `All checks passed!`, shellcheck silent.

If the budget test fails, do not raise a ceiling in this commit: report the breach (which artifact, size, ceiling) as BLOCKED.

- [ ] **Step 9: Commit**

```bash
git add core/rules/review.md core/rules/engineering.md core/agents/code-reviewer.md core/agents/security-reviewer.md core/agents/orchestrator.md core/workflows/development-cycle.md core/commands/retro.md providers/interface.md providers/github.md providers/azure-devops.md providers/gitlab.md installer/harness_cli.py core/VERSION docs/superpowers/specs/2026-09-16-harness-adequacy-design.md
git commit -m "feat(retro): categorised blockers, the /retro command and its provider recipe

Bumps core and CLI to 0.9.0.

Co-Authored-By: Claude Opus 5 (1M context) <noreply@anthropic.com>"
```
