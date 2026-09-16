# SP5 · Loop — Verification Pillar Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give the loop an exit condition the maker does not grade and two brakes: `harness done-check <item>`, a no-progress guard on every blocking hook, and an opt-in budget guard.

**Architecture:** The python the hooks share moves into `core/hooks/hooklib.py` (compiled next to the scripts), so the branch→item rule, incremental transcript reading and per-response token counting exist once. `sensor-log.sh` gains `sensor_fire`, which every blocking hook calls: it logs the firing with the session id and, on the third identical finding in a session, tells the agent to stop. `harness done-check` decides "done" from GitHub facts through a pure function tested on recorded JSON. The budget guard is a PreToolUse hook that reads its ceiling from the `retro.json` that `harness retro` now leaves behind.

**Tech Stack:** Bash (macOS `/bin/bash` 3.2), Python ≥ 3.10 standard library, `gh` CLI, pytest.

**Spec:** `docs/superpowers/specs/2026-09-16-harness-adequacy-design.md` (section "SP5 · Loop" → "3 · Verification", plus the sensor-log parts of "4 · Observability")

## Global Constraints

- No new dependencies. Hooks use only `bash`, `python3` (standard library), `git`; the CLI uses only `gh` for done-check.
- Hooks work under macOS `/bin/bash` 3.2 with `PATH=/usr/bin:/bin:/usr/local/bin`; logging stays best-effort and never changes a hook's verdict or original message.
- No new agents, no new gate labels, no new `harness.yaml` sections — the new key `budget_guard` lives under the existing `hooks:` section, default `false`.
- `sensors.jsonl` lines become `{"ts", "item", "session", "hook", "rule", "file"}` (`session` added; readers ignore unknown keys). New rules: `no-progress`, `budget-exceeded`, `done-check-failed`.
- No-progress threshold: the 3rd firing of the same hook + rule + file in one session.
- Budget ceiling: `outlier_factor` × `median_cost_units` from `.harness/log/retro.json`, only when computed within 14 days and holding ≥ 5 items with an id; otherwise no ceiling. Commenting on the item (`gh issue comment`, `gh pr comment`, `glab issue note`, `glab mr note`, `--discussion`) stays allowed over budget.
- `harness done-check <item>`: exit 0 = done; 1 = not done (problems listed, `done-check-failed` logged); 2 = provider not supported (anything but `github`).
- SP0 budget holds without raising a ceiling, or with a ceiling commit of its own.
- `ruff check installer core` and `shellcheck core/hooks/*.sh` clean; never `ruff format`.
- Work and commit directly on `main` (owner's instruction); never push.
- Version: bump `core/VERSION` and `harness_cli.__version__` together to `0.10.0` in the last task.
- All code below was validated in a scratch clone at planning time: 155 tests passing, ruff and shellcheck clean, and the `gh` calls of done-check exercised against a public repository. Measured budget-guard latency: ~140 ms per tool call warm on the owner's machine, dominated by python start-up (an empty `python3 -c pass` takes 120–140 ms there); Task 4 records this in the spec.

---

## File Structure

| File | Change | Responsibility |
|---|---|---|
| `core/hooks/hooklib.py` | Create (T1), extend (T4) | Branch→item, incremental transcript reading, per-response usage, budget ceiling |
| `core/hooks/session-log.sh` | Rewrite (T1) | Same behaviour, python moved onto hooklib |
| `core/hooks/sensor-log.sh` | Modify (T2) | `hook_field`, `session` in log lines, `sensor_fire` + no-progress |
| `core/hooks/protect-compiled.sh`, `check-conventions.sh`, `stop-test-gate.sh` | Modify (T2) | Call `sensor_fire` |
| `core/hooks/budget-guard.sh` | Create (T4) | Opt-in PreToolUse budget guard |
| `installer/harness_cli.py` | Modify (T1, T3, T4) | Compile `*.py` hooks; `done-check`; `retro.json`; `budget_guard` spec row; version |
| `installer/tests/test_hooklib.py` | Create (T1), extend (T4) | hooklib unit tests |
| `installer/tests/test_hooks.py` | Extend (T2, T4) | No-progress and budget guard behaviour |
| `installer/tests/test_done_check.py` | Create (T3) | done-check decisions on recorded facts |
| `installer/tests/test_compile.py`, `test_retro.py` | Extend (T1, T4) | hooklib compiled; retro.json written |
| `core/agents/test-engineer.md`, `core/agents/orchestrator.md` | Modify (T3) | `[harness:spec-map]` format; run done-check |
| `README.md`, `schema/harness.yaml`, spec | Modify (T2–T4) | Documentation |

---

### Task 1: Shared hook library

**Files:**
- Create: `core/hooks/hooklib.py`, `installer/tests/test_hooklib.py`
- Modify: `core/hooks/session-log.sh` (full rewrite below), `installer/harness_cli.py` (hook copy loop in `compile_claude_code`, right after `hooks_dir = core / "hooks"`), `installer/tests/test_compile.py` (append)

**Interfaces:**
- Produces (module `hooklib`, imported by hook python with `sys.path.insert(0, <hooks dir>)`):
  - `BRANCH` (regex), `FIELDS: dict[str, str]`
  - `item_from_branch(branch: str | None) -> str | None`
  - `transcripts(transcript_path: str, session: str) -> list[Path]`
  - `read_new_lines(path: Path, offset: int = 0) -> tuple[list[dict], int]`
  - `add_usage(rows: list[dict], source: str, seen: dict, fallback_item: str | None) -> None` — `seen["<source>|<message id>"] = [item, input, cache_write, cache_read, output]`
  - `tokens_by_item(seen: dict) -> dict[str | None, dict[str, int]]`

- [ ] **Step 1: Write the failing tests**

Create `installer/tests/test_hooklib.py`:

```python
"""hooklib.py is what the hooks' python shares: the branch → item rule, reading transcripts
that are still being written, counting each response once, and the budget ceiling."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "core" / "hooks"))
import hooklib  # noqa: E402


@pytest.mark.parametrize("branch, item", [("123-x", "123"), ("AB45-x", "45"),
                                          ("refactor/4249-x", "4249"), ("main", None),
                                          ("feature-123", None), (None, None)])
def test_the_item_comes_from_the_branch(branch, item):
    assert hooklib.item_from_branch(branch) == item


def test_a_line_still_being_written_is_left_for_the_next_read(tmp_path):
    p = tmp_path / "t.jsonl"
    p.write_text('{"a": 1}\nnot json\n{"b": 2')
    rows, offset = hooklib.read_new_lines(p)
    assert rows == [{"a": 1}]
    with p.open("a") as f:
        f.write("}\n")
    rows, _ = hooklib.read_new_lines(p, offset)
    assert rows == [{"b": 2}]


def test_a_response_is_counted_once_against_the_branch_it_was_written_on():
    entry = {"type": "assistant", "gitBranch": "9-x",
             "message": {"id": "m1", "usage": {"input_tokens": 10, "output_tokens": 2}}}
    seen = {}
    hooklib.add_usage([entry, entry, {"type": "user"}], "main.jsonl", seen, None)
    hooklib.add_usage([{**entry, "gitBranch": None}], "sub.jsonl", seen, "5")
    assert hooklib.tokens_by_item(seen) == {
        "9": {"input": 10, "cache_write": 0, "cache_read": 0, "output": 2},
        "5": {"input": 10, "cache_write": 0, "cache_read": 0, "output": 2}}
```

Append to `installer/tests/test_compile.py`:

```python


def test_the_hooks_python_library_is_compiled_next_to_the_scripts(compiled):
    repo, files = compiled
    lib = repo / ".claude/harness/hooks/hooklib.py"
    assert lib in files and "def item_from_branch" in lib.read_text()
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python3 -m pytest installer/tests/test_hooklib.py installer/tests/test_compile.py -q`
Expected: collection ERROR `ModuleNotFoundError: No module named 'hooklib'`; the compile test FAILS (`hooklib.py` not among the compiled files).

- [ ] **Step 3: Create the library**

Create `core/hooks/hooklib.py`:

```python
"""Shared by the python parts of the hooks (session-log.sh, budget-guard.sh). Standard
library only: the hooks run with the system python3, outside any virtualenv."""
from __future__ import annotations

import json
import re
from pathlib import Path

# The pair of harness_item in sensor-log.sh — `[<type>/]<item-id>-<slug>`: change both.
BRANCH = re.compile(r"^([a-z]+/)?(AB)?([0-9]+)-")
FIELDS = {"input": "input_tokens", "cache_write": "cache_creation_input_tokens",
          "cache_read": "cache_read_input_tokens", "output": "output_tokens"}


def item_from_branch(branch: str | None) -> str | None:
    hit = BRANCH.match(branch or "")
    return hit.group(3) if hit else None


def transcripts(transcript_path: str, session: str) -> list[Path]:
    """The session's main transcript plus every subagent transcript it dispatched."""
    main = Path(transcript_path)
    return [main] + sorted((main.parent / session / "subagents").glob("*.jsonl"))


def read_new_lines(path: Path, offset: int = 0) -> tuple[list[dict], int]:
    """Complete JSON lines from `offset` on, and the offset after the last complete one.
    A line still being written (no newline yet) is left for the next read."""
    try:
        with path.open("rb") as f:
            f.seek(offset)
            chunk = f.read()
    except OSError:
        return [], offset
    end = chunk.rfind(b"\n") + 1
    rows = []
    for raw in chunk[:end].splitlines():
        try:
            row = json.loads(raw)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows, offset + end


def add_usage(rows: list[dict], source: str, seen: dict, fallback_item: str | None) -> None:
    """Record each response's usage once, against the item of the branch it was written on.
    A response is written as several entries repeating the same usage block, so `seen` is
    keyed by (transcript, message id): summing entries would count it two or three times.
    Entries with no branch take `fallback_item` (the item of the session's cwd)."""
    for e in rows:
        m = e.get("message")
        if e.get("type") != "assistant" or not isinstance(m, dict) or not m.get("usage"):
            continue
        branch = e.get("gitBranch")
        item = item_from_branch(branch) if isinstance(branch, str) and branch else fallback_item
        u = m["usage"]
        seen[f"{source}|{m.get('id')}"] = [item] + [int(u.get(v) or 0) for v in FIELDS.values()]


def tokens_by_item(seen: dict) -> dict:
    out: dict = {}
    for item, *counts in seen.values():
        t = out.setdefault(item, dict.fromkeys(FIELDS, 0))
        for k, c in zip(FIELDS, counts):
            t[k] += c
    return out
```

- [ ] **Step 4: Compile `*.py` hooks too**

In `installer/harness_cli.py`, `compile_claude_code`, replace:

```python
    for p in sorted(hooks_dir.glob("*.sh")):
        write(f".claude/harness/hooks/{p.name}", p.read_text())
        (repo / f".claude/harness/hooks/{p.name}").chmod(0o755)
```

with:

```python
    # the scripts, plus hooklib.py their python parts import
    for p in sorted([*hooks_dir.glob("*.sh"), *hooks_dir.glob("*.py")]):
        write(f".claude/harness/hooks/{p.name}", p.read_text())
        if p.suffix == ".sh":
            (repo / f".claude/harness/hooks/{p.name}").chmod(0o755)
```

- [ ] **Step 5: Move `session-log.sh` onto the library (behaviour unchanged)**

Replace the whole content of `core/hooks/session-log.sh` with:

```bash
#!/usr/bin/env bash
# SessionEnd hook — appends to .harness/log/sessions.jsonl the tokens this session spent,
# the main transcript plus every subagent it dispatched (where /dev spends most of them):
# one line per item, each response counted against the branch it was written on. Totals
# are cumulative per (session, item), so when a resumed session ends again its newer lines
# supersede the older ones. Cannot block; never fails the session.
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

sys.path.insert(0, sys.argv[2])
from hooklib import add_usage, read_new_lines, tokens_by_item, transcripts

try:
    d = json.load(sys.stdin)
except ValueError:
    sys.exit(0)
if not isinstance(d, dict) or not Path(d.get("transcript_path") or "").is_file():
    sys.exit(0)
session = d.get("session_id") or Path(d["transcript_path"]).stem
seen = {}
for f in transcripts(d["transcript_path"], session):
    rows, _ = read_new_lines(f)
    add_usage(rows, f.name, seen, sys.argv[1] or None)
ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
for item, tokens in tokens_by_item(seen).items():
    print(json.dumps({"ts": ts, "item": item, "session": session, "tokens": tokens}))
' "$(harness_item "$(hook_cwd "$input")")" "$(dirname "$0")" >> "$root/.harness/log/sessions.jsonl" 2>/dev/null
exit 0
```

- [ ] **Step 6: Run the tests**

Run: `python3 -m pytest installer -q && ruff check installer core && shellcheck core/hooks/*.sh`
Expected: `128 passed` (119 + 8 hooklib + 1 compile; the existing session-log tests prove the refactor kept behaviour), `All checks passed!`, shellcheck silent.

- [ ] **Step 7: Commit**

```bash
git add core/hooks/hooklib.py core/hooks/session-log.sh installer/harness_cli.py installer/tests/test_hooklib.py installer/tests/test_compile.py
git commit -m "refactor(hooks): share the hooks' python in hooklib.py

Co-Authored-By: Claude Opus 5 (1M context) <noreply@anthropic.com>"
```

---

### Task 2: No-progress guard

**Files:**
- Modify: `core/hooks/sensor-log.sh`, `core/hooks/protect-compiled.sh`, `core/hooks/check-conventions.sh`, `core/hooks/stop-test-gate.sh`, `README.md` ("Enforcement layers" paragraph about `sensors.jsonl`)
- Test: `installer/tests/test_hooks.py` (append)

**Interfaces:**
- Consumes: existing test helpers `run`, `write`, `log_lines` in `test_hooks.py`.
- Produces (shell, sourced): `hook_field <payload> <key>`; `hook_cwd <payload>` (one-liner over `hook_field`); `sensor_log <hook> <rule> [file] [dir] [session]`; `NO_PROGRESS_AT=3`; `sensor_fire <hook> <rule> <file> <payload>`. Task 4 uses `sensor_log`, `hook_cwd`, `hook_field`.

- [ ] **Step 1: Write the failing tests**

Append to `installer/tests/test_hooks.py`:

```python
# ---------------------------------------------------------------- no progress

def fire_protect(tmp_path, session="s1"):
    return run("protect-compiled.sh", tmp_path / "CLAUDE.md", tmp_path, {"session_id": session})


def test_the_third_identical_finding_in_a_session_asks_the_agent_to_stop(tmp_path):
    first, second, third = (fire_protect(tmp_path) for _ in range(3))
    assert all(r.returncode == 2 for r in (first, second, third))
    assert "Stop retrying" not in first.stderr + second.stderr
    assert "attempt 3" in third.stderr and "Stop retrying" in third.stderr
    rules = [line["rule"] for line in log_lines(tmp_path)]
    assert rules == ["compiled-artifact"] * 3 + ["no-progress"]
    assert {line["session"] for line in log_lines(tmp_path)} == {"s1"}


def test_findings_from_another_session_or_file_do_not_add_up(tmp_path):
    fire_protect(tmp_path, "s1")
    fire_protect(tmp_path, "s1")
    assert "Stop retrying" not in fire_protect(tmp_path, "s2").stderr
    other = run("protect-compiled.sh", tmp_path / ".claude/agents/qa.md", tmp_path,
                {"session_id": "s1"})
    assert "Stop retrying" not in other.stderr


def test_without_a_session_id_nothing_is_counted(tmp_path):
    for _ in range(3):
        r = run("protect-compiled.sh", tmp_path / "CLAUDE.md", tmp_path)
    assert "Stop retrying" not in r.stderr
    assert "no-progress" not in [line["rule"] for line in log_lines(tmp_path)]


def test_a_convention_that_keeps_coming_back_asks_the_agent_to_stop(tmp_path):
    p = write(tmp_path, "src/a.js", "// TODO: later\n")
    runs = [run("check-conventions.sh", p, tmp_path, {"session_id": "s1"}) for _ in range(3)]
    assert "Stop retrying" in runs[2].stderr and "Stop retrying" not in runs[1].stderr
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python3 -m pytest installer/tests/test_hooks.py -q -k "stop or add_up or without_a_session or keeps_coming"`
Expected: `test_the_third_identical_finding_in_a_session_asks_the_agent_to_stop` and `test_a_convention_that_keeps_coming_back_asks_the_agent_to_stop` FAIL (no "Stop retrying"; no `session` key). The other two may already pass — they guard against over-firing.

- [ ] **Step 3: `hook_field` replaces `hook_cwd`'s body**

In `core/hooks/sensor-log.sh`, replace the whole block from the comment line starting `# hook_cwd <payload>` down to (not including) the comment line starting `# hook_file <payload>` with:

```bash
# hook_field <payload> <key> — a top-level string field of a hook's JSON payload, or empty.
# `cwd` is the session's working directory (inside a git worktree it is the worktree,
# while CLAUDE_PROJECT_DIR stays on the main checkout); `session_id` identifies the session.
# Called only once a guard fired, so a hook that lets the edit through pays nothing for it.
hook_field() {
  printf '%s' "$1" | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
except ValueError:
    sys.exit(0)
v = d.get(sys.argv[1]) if isinstance(d, dict) else None
print(v if isinstance(v, str) else "")' "$2" 2>/dev/null
  return 0
}

hook_cwd() { hook_field "$1" cwd; }
```

- [ ] **Step 4: `sensor_log` gains the session; add `sensor_fire`**

In `core/hooks/sensor-log.sh`, replace everything from the comment line starting `# sensor_log <hook>` to the end of the file with:

```bash
# sensor_log <hook> <rule> [file] [dir] [session] — the item comes from the branch of `dir`
# (the payload cwd); the log stays in the project root, one per repo, worktrees included.
sensor_log() {
  local root="${CLAUDE_PROJECT_DIR:-.}"
  mkdir -p "$root/.harness/log" 2>/dev/null || return 0
  python3 -c '
import json, sys
from datetime import datetime, timezone
hook, rule, file, item, session = sys.argv[1:6]
print(json.dumps({"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  "item": item or None, "session": session or None, "hook": hook,
                  "rule": rule, "file": file or None}))
' "$1" "$2" "${3:-}" "$(harness_item "${4:-}")" "${5:-}" >> "$root/.harness/log/sensors.jsonl" 2>/dev/null
  return 0
}

# How many times the same finding may come back in one session before the guard stops
# asking for a fix and asks the agent to stop: a loop that keeps hitting the same wall is
# spending tokens, not making progress.
NO_PROGRESS_AT=3

# sensor_fire <hook> <rule> <file> <payload> — what a hook calls when it blocks: log the
# firing and, from the NO_PROGRESS_AT-th time the same hook, rule and file fire in this
# session, tell the agent to stop and log `no-progress` too.
sensor_fire() {
  local session dir prior=0
  session=$(hook_field "$4" session_id)
  dir=$(hook_field "$4" cwd)
  if [ -n "$session" ]; then
    prior=$(python3 -c '
import json, sys
hook, rule, file, session, path = sys.argv[1:6]
n = 0
try:
    for line in open(path, encoding="utf-8", errors="replace"):
        try:
            r = json.loads(line)
        except ValueError:
            continue
        n += (isinstance(r, dict) and r.get("session") == session and r.get("hook") == hook
              and r.get("rule") == rule and (r.get("file") or "") == file)
except OSError:
    pass
print(n)' "$1" "$2" "${3:-}" "$session" "${CLAUDE_PROJECT_DIR:-.}/.harness/log/sensors.jsonl" 2>/dev/null)
  fi
  sensor_log "$1" "$2" "${3:-}" "$dir" "$session"
  if [ "${prior:-0}" -ge $((NO_PROGRESS_AT - 1)) ]; then
    echo "harness: this is attempt $((prior + 1)) at the same finding in this session ($1 / $2${3:+ on $3}). Stop retrying: comment on the item what you tried and what blocks you, then end this iteration." >&2
    sensor_log "$1" no-progress "${3:-}" "$dir" "$session"
  fi
  return 0
}
```

- [ ] **Step 5: The hooks call `sensor_fire`**

- `core/hooks/protect-compiled.sh`: replace `sensor_log protect-compiled compiled-artifact "$rel" "$(hook_cwd "$input")"` with `sensor_fire protect-compiled compiled-artifact "$rel" "$input"`, and `sensor_log protect-compiled raw-drawio "$rel" "$(hook_cwd "$input")"` with `sensor_fire protect-compiled raw-drawio "$rel" "$input"`.
- `core/hooks/stop-test-gate.sh`: replace `sensor_log stop-test-gate test-fast-red "" "$(hook_cwd "$input")"` with `sensor_fire stop-test-gate test-fast-red "" "$input"`.
- `core/hooks/check-conventions.sh`: replace

```bash
  dir=$(hook_cwd "$input")
  while IFS=$'\t' read -r rule file; do
    [ -n "$rule" ] && sensor_log check-conventions "$rule" "$file" "$dir"
  done <<< "$fired"
```

with

```bash
  while IFS=$'\t' read -r rule file; do
    [ -n "$rule" ] && sensor_fire check-conventions "$rule" "$file" "$input"
  done <<< "$fired"
```

- [ ] **Step 6: Document it**

In `README.md`, replace:

```
Every guard above that blocks also appends one line to `.harness/log/sensors.jsonl`
(hook, rule, file, and the item read from a `<item-id>-<slug>` branch).
```

with:

```
Every guard above that blocks also appends one line to `.harness/log/sensors.jsonl`
(hook, rule, file, session, and the item read from a `<item-id>-<slug>` branch). When the
same finding comes back a third time in one session, the guard stops asking for a fix and
tells the agent to stop and comment on the item (`no-progress`): a loop hitting the same
wall is spending tokens, not making progress.
```

- [ ] **Step 7: Run the tests**

Run: `python3 -m pytest installer -q && ruff check installer core && shellcheck core/hooks/*.sh`
Expected: `132 passed`, `All checks passed!`, shellcheck silent.

- [ ] **Step 8: Commit**

```bash
git add core/hooks/sensor-log.sh core/hooks/protect-compiled.sh core/hooks/check-conventions.sh core/hooks/stop-test-gate.sh installer/tests/test_hooks.py README.md
git commit -m "feat(hooks): stop the agent on the third identical finding in a session

Co-Authored-By: Claude Opus 5 (1M context) <noreply@anthropic.com>"
```

---

### Task 3: `harness done-check`

**Files:**
- Modify: `installer/harness_cli.py` (imports; new section before the `# ---- main` divider; `main()` subparser before `retro`), `core/agents/test-engineer.md`, `core/agents/orchestrator.md`, `README.md` (command block)
- Create: `installer/tests/test_done_check.py`

**Interfaces:**
- Consumes: `hooklib.item_from_branch` (Task 1); existing `LOG_DIR`, `load_config`, `find_core`, `repo_slug`, `fail`, `last_line`.
- Produces: `REVIEWERS`, `SCENARIO`, `SPEC_MAP = "[harness:spec-map]"`, `load_hooklib(harness_root: Path)`, `pr_for_item(prs: list[dict], item: str, item_from_branch) -> dict | None`, `done_problems(item_body: str, item_comments: list[dict], pr: dict | None, threads: list[dict], checks: list[dict]) -> list[str]`, `gh_json(*args: str) -> object`, `cmd_done_check(args)` with `args.repo`, `args.core`, `args.item`, `log_sensor(repo: Path, hook: str, rule: str, item: str | None) -> None`.

- [ ] **Step 1: Write the failing tests**

Create `installer/tests/test_done_check.py`:

````python
"""`harness done-check` is the loop's exit condition: the agent that did the work does not
get to decide it is done. Every check here must be able to say no."""
import argparse
from pathlib import Path

import pytest

from harness_cli import cmd_done_check, done_problems, load_hooklib, pr_for_item

ROOT = Path(__file__).resolve().parent.parent.parent
BODY = "Story\n\n```gherkin\nScenario: expired card is refused\nScenario Outline: retry <n> times\n```\n"
MAP = {"body": "[harness:spec-map]\n- expired card is refused → specs/card.feature::refuse\n"
               "- retry <n> times → specs/card.feature::retry\n"}
GREEN = [{"name": "ci", "bucket": "pass"}, {"name": "label", "bucket": "skipping"}]


def review(body):
    return {"body": body, "state": "COMMENTED"}


def pr(**extra):
    return {"number": 7, "reviewDecision": "", "reviews": [
        review("[harness:approved-by:code-reviewer] clean"),
        review("[harness:approved-by:security-reviewer] no new input")], **extra}


def test_an_item_with_everything_in_place_is_done():
    assert done_problems(BODY, [MAP], pr(), [{"isResolved": True}], GREEN) == []


def test_no_pr_is_not_done():
    assert "no PR found" in done_problems(BODY, [MAP], None, [], [])[0]


def test_the_latest_marker_per_reviewer_is_the_verdict():
    p = pr()
    p["reviews"].append(review("[harness:changes-requested] by security-reviewer\n\n[blocker:security] x"))
    assert done_problems(BODY, [MAP], p, [], GREEN) == ["security-reviewer: changes requested"]
    p["reviews"].append(review("[harness:approved-by:security-reviewer] fixed"))
    assert done_problems(BODY, [MAP], p, [], GREEN) == []


def test_a_missing_reviewer_is_not_an_approval():
    p = pr()
    p["reviews"] = p["reviews"][:1]
    assert done_problems(BODY, [MAP], p, [], GREEN) == ["security-reviewer: no verdict"]


def test_a_native_approval_counts_when_a_machine_account_reviews():
    assert done_problems(BODY, [MAP], {"number": 7, "reviewDecision": "APPROVED", "reviews": []},
                         [], GREEN) == []


def test_an_open_thread_is_not_done():
    assert done_problems(BODY, [MAP], pr(), [{"isResolved": False}], GREEN) == [
        "1 unresolved review thread(s) on PR #7"]


@pytest.mark.parametrize("checks, expected", [
    ([], "no checks ran on PR #7"),
    ([{"name": "ci", "bucket": "fail"}, {"name": "e2e", "bucket": "pending"}],
     "checks not green: ci (fail), e2e (pending)"),
])
def test_checks_must_have_run_and_be_green(checks, expected):
    assert done_problems(BODY, [MAP], pr(), [], checks) == [expected]


def test_every_scenario_needs_a_spec_in_the_latest_map():
    stale = {"body": "[harness:spec-map]\n- expired card is refused → specs/card.feature::refuse\n"}
    assert done_problems(BODY, [MAP, stale], pr(), [], GREEN) == [
        "scenarios without a spec in the map: retry <n> times"]
    assert done_problems(BODY, [], pr(), [], GREEN) == ["no [harness:spec-map] comment on the item"]


def test_an_item_without_scenarios_needs_no_map():
    assert done_problems("Tech debt: bump the driver.", [], pr(), [], GREEN) == []


def test_the_pr_is_found_by_the_item_in_its_branch():
    item_from_branch = load_hooklib(ROOT).item_from_branch
    prs = [{"number": 1, "headRefName": "12-other", "updatedAt": "2026-09-10"},
           {"number": 2, "headRefName": "refactor/7-card", "updatedAt": "2026-09-11"},
           {"number": 3, "headRefName": "7-card-take-2", "updatedAt": "2026-09-12"},
           {"number": 4, "headRefName": "main", "updatedAt": "2026-09-13"}]
    assert pr_for_item(prs, "7", item_from_branch)["number"] == 3
    assert pr_for_item(prs, "99", item_from_branch) is None


def test_other_providers_are_told_to_check_by_hand(tmp_path, capsys):
    (tmp_path / "harness.yaml").write_text("provider:\n  kind: azure-devops\n")
    with pytest.raises(SystemExit) as e:
        cmd_done_check(argparse.Namespace(repo=str(tmp_path), core=None, item="7"))
    assert e.value.code == 2
    assert "not supported" in capsys.readouterr().err
````

- [ ] **Step 2: Run them to verify they fail**

Run: `python3 -m pytest installer/tests/test_done_check.py -q`
Expected: collection ERROR — `ImportError: cannot import name 'cmd_done_check'`.

- [ ] **Step 3: Implement**

In `installer/harness_cli.py`:

1. Imports: add `import importlib.util` after `import hashlib`; change `from datetime import date, timedelta` to `from datetime import date, datetime, timedelta, timezone`.

2. Directly above the `# ---------------------------------------------------------------- main` divider, insert:

```python
# ---------------------------------------------------------------- done-check

REVIEWERS = ("code-reviewer", "security-reviewer")
SCENARIO = re.compile(r"^\s*Scenario(?: Outline)?:\s*(.+?)\s*$", re.M)
SPEC_MAP = "[harness:spec-map]"
APPROVED_BY = re.compile(r"^\[harness:approved-by:([a-z-]+)\]")
CHANGES_BY = re.compile(r"^\[harness:changes-requested\]\s*by\s+([a-z-]+)")
CHECKS_OK = {"pass", "skipping"}


def load_hooklib(harness_root: Path):
    """core/hooks/hooklib.py — the branch→item rule lives there once, for hooks and CLI."""
    spec = importlib.util.spec_from_file_location("hooklib",
                                                  harness_root / "core/hooks/hooklib.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def pr_for_item(prs: list[dict], item: str, item_from_branch) -> dict | None:
    """The most recently updated PR whose head branch names the item."""
    mine = [p for p in prs if item_from_branch(p.get("headRefName")) == item]
    return max(mine, key=lambda p: p.get("updatedAt") or "", default=None)


def done_problems(item_body: str, item_comments: list[dict], pr: dict | None,
                  threads: list[dict], checks: list[dict]) -> list[str]:
    """What still stands between the item and harness:done, as far as it can be decided
    without judgment. Empty means done. Toggles and ADR updates stay the orchestrator's."""
    problems = []
    if pr is None:
        return ["no PR found whose branch names this item ([type/]<item-id>-<slug>)"]
    if pr.get("reviewDecision") != "APPROVED":       # native reviews, when a machine account reviews
        verdict: dict[str, str] = {}
        for r in pr.get("reviews") or []:           # chronological: the latest marker wins
            body = (r.get("body") or "").strip()
            if m := APPROVED_BY.match(body):
                verdict[m.group(1)] = "approved"
            elif m := CHANGES_BY.match(body):
                verdict[m.group(1)] = "changes requested"
        for who in REVIEWERS:
            if verdict.get(who) != "approved":
                problems.append(f"{who}: {verdict.get(who, 'no verdict')}")
    open_threads = sum(1 for t in threads if not t.get("isResolved"))
    if open_threads:
        problems.append(f"{open_threads} unresolved review thread(s) on PR #{pr.get('number')}")
    if not checks:
        problems.append(f"no checks ran on PR #{pr.get('number')}")
    bad = sorted(f"{c.get('name')} ({c.get('bucket')})" for c in checks
                 if c.get("bucket") not in CHECKS_OK)
    if bad:
        problems.append("checks not green: " + ", ".join(bad))
    scenarios = SCENARIO.findall(item_body or "")
    if scenarios:
        maps = [c.get("body") or "" for c in item_comments if SPEC_MAP in (c.get("body") or "")]
        if not maps:
            problems.append(f"no {SPEC_MAP} comment on the item")
        else:
            missing = [t for t in scenarios if t not in maps[-1]]
            if missing:
                problems.append("scenarios without a spec in the map: " + "; ".join(missing))
    return problems


def gh_json(*args: str) -> object:
    """`gh` output as JSON. `gh pr checks` exits non-zero while checks fail or are pending,
    with the JSON still on stdout — so stdout decides, not the exit code."""
    r = subprocess.run(["gh", *args], capture_output=True, text=True)
    try:
        return json.loads(r.stdout)
    except ValueError:
        if "no checks reported" in r.stderr:
            return []
        fail(f"gh {' '.join(args[:2])}: {last_line(r.stderr) or 'no JSON output'}")
        return None


def cmd_done_check(args: argparse.Namespace) -> None:
    repo = Path(args.repo).resolve()
    cfg = load_config(repo)
    kind = cfg.get("provider", {}).get("kind")
    if kind != "github":
        print(f"done-check: not supported for provider '{kind}' yet — apply the definition of "
              "done by hand and say so in the closing comment.", file=sys.stderr)
        sys.exit(2)
    slug, item = repo_slug(cfg), str(args.item).lstrip("#")
    hooklib = load_hooklib(find_core(args.core, cfg))
    issue = gh_json("issue", "view", item, "-R", slug, "--json", "body,comments")
    prs = gh_json("pr", "list", "-R", slug, "--state", "all", "--limit", "200",
                  "--json", "number,headRefName,updatedAt")
    pr = pr_for_item(prs, item, hooklib.item_from_branch)
    threads, checks = [], []
    if pr:
        pr = {**pr, **gh_json("pr", "view", str(pr["number"]), "-R", slug,
                              "--json", "number,reviewDecision,reviews")}
        owner, name = slug.split("/", 1)
        q = ("query($o:String!,$r:String!,$n:Int!){repository(owner:$o,name:$r){"
             "pullRequest(number:$n){reviewThreads(first:100){nodes{isResolved}}}}}")
        threads = gh_json("api", "graphql", "-f", f"query={q}", "-f", f"o={owner}",
                          "-f", f"r={name}", "-F", f"n={pr['number']}")[
                              "data"]["repository"]["pullRequest"]["reviewThreads"]["nodes"]
        checks = gh_json("pr", "checks", str(pr["number"]), "-R", slug,
                         "--json", "name,bucket")
    problems = done_problems(issue.get("body", ""), issue.get("comments") or [], pr,
                             threads, checks)
    if not problems:
        print(f"item #{item}: done")
        return
    print(f"item #{item}: not done")
    for p in problems:
        print(f"  - {p}")
    log_sensor(repo, "done-check", "done-check-failed", item)
    sys.exit(1)


def log_sensor(repo: Path, hook: str, rule: str, item: str | None) -> None:
    """The CLI's own line in the sensor log, same format as the hooks' (sensor-log.sh)."""
    try:
        p = repo / LOG_DIR / "sensors.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a") as f:
            f.write(json.dumps({"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                "item": item, "session": None, "hook": hook, "rule": rule,
                                "file": None}) + "\n")
    except OSError:
        pass
```

3. In `main()`, directly before the line `    p = sub.add_parser("retro",`, insert:

```python
    p = sub.add_parser("done-check",
                       help="is an item done? reviews, threads, checks, spec map (GitHub)")
    p.add_argument("item", help="work item id")
    p.set_defaults(fn=cmd_done_check)

```

4. Module docstring, first line: `"""harness CLI — init | install | update | doctor | retro.` → `"""harness CLI — init | install | update | doctor | retro | done-check.`

- [ ] **Step 4: Run the tests**

Run: `python3 -m pytest installer/tests/test_done_check.py -q`
Expected: `12 passed`.

- [ ] **Step 5: Agents speak the marker and run the check**

In `core/agents/test-engineer.md`, replace:

```
3. Deliver: the branch, plus the **scenario → spec file/name map** as a comment on the
   item. This map is the engineer's checklist and the orchestrator's evidence.
```

with:

```
3. Deliver: the branch, plus the **scenario → spec map** as a comment on the item that
   starts with `[harness:spec-map]`, one line per scenario:
   `- <scenario title, exactly as in the item> → <spec file>::<spec name>`. It is the
   engineer's checklist and the evidence `harness done-check` reads.
```

In `core/agents/orchestrator.md`, directly under `## Definition of done (all of it)` and its blank line, insert as the first bullet:

```
- `harness done-check <item>` passes (reviews, threads, checks, spec map). Where it
  reports the provider as not supported, check the list below by hand and say so in
  the closing comment.
```

In `README.md`, in the command block, after the `harness retro --days 30` line add:

```bash
harness done-check 123               # the loop's exit: reviews, threads, checks, spec map (GitHub)
```

- [ ] **Step 6: Verify, budget included**

Run: `python3 -m pytest installer -q && ruff check installer core`
Expected: `144 passed` (the SP0 budget test covers the grown orchestrator text), `All checks passed!`. If the budget test fails, report BLOCKED — do not raise a ceiling.

- [ ] **Step 7: Commit**

```bash
git add installer/harness_cli.py installer/tests/test_done_check.py core/agents/test-engineer.md core/agents/orchestrator.md README.md
git commit -m "feat(done-check): decide done from reviews, threads, checks and the spec map

Co-Authored-By: Claude Opus 5 (1M context) <noreply@anthropic.com>"
```

---

### Task 4: Opt-in budget guard, and the release

**Files:**
- Modify: `core/hooks/hooklib.py` (append), `installer/harness_cli.py` (`cmd_retro`; `HOOK_SPECS`; `init` template `hooks:` block; `__version__`), `core/VERSION`, `schema/harness.yaml`, `README.md`, spec
- Create: `core/hooks/budget-guard.sh`
- Test: `installer/tests/test_hooklib.py` (append), `installer/tests/test_hooks.py` (append), `installer/tests/test_retro.py` (append)

**Interfaces:**
- Consumes: `hooklib` (Task 1); `sensor_log`, `hook_cwd`, `hook_field` (Task 2); existing `COST_WEIGHTS`, `OUTLIER_FACTOR`, `retro_summary`, `LOG_DIR`.
- Produces: `hooklib.RETRO_MAX_AGE_DAYS = 14`, `hooklib.MIN_ITEMS = 5`, `hooklib.cost_units(tokens, weights) -> float`, `hooklib.ceiling(retro: dict, now: datetime) -> float | None`, `hooklib.earlier_cost(sessions, item, current_session, weights) -> float`; `.harness/log/retro.json` = retro summary + `computed_at`, `cost_weights`, `outlier_factor`; cache `.harness/log/.budget-<session>.json`; `HOOK_SPECS` row `("budget_guard", False, "PreToolUse", "budget-guard.sh", None)`.

- [ ] **Step 1: Write the failing tests**

In `installer/tests/test_hooklib.py`, add `from datetime import datetime, timedelta, timezone` after `import sys`, then append:

```python
def retro(**kw):
    base = {"computed_at": datetime.now(timezone.utc).isoformat(), "median_cost_units": 100,
            "outlier_factor": 3, "items": [{"item": str(i)} for i in range(5)]}
    return {**base, **kw}


def test_the_ceiling_needs_recent_history_with_enough_items():
    now = datetime.now(timezone.utc)
    assert hooklib.ceiling(retro(), now) == 300
    assert hooklib.ceiling(retro(items=[{"item": "1"}] * 4 + [{"item": None}]), now) is None
    assert hooklib.ceiling(retro(computed_at=(now - timedelta(days=15)).isoformat()), now) is None
    assert hooklib.ceiling({}, now) is None


def test_earlier_cost_takes_each_other_session_once_at_its_latest_total():
    w = {"input": 1.0, "cache_write": 1.25, "cache_read": 0.1, "output": 5.0}
    rows = [{"item": "7", "session": "a", "tokens": {"input": 10}},
            {"item": "7", "session": "a", "tokens": {"input": 30}},
            {"item": "7", "session": "b", "tokens": {"output": 2}},
            {"item": "8", "session": "a", "tokens": {"input": 999}},
            {"item": "7", "session": "now", "tokens": {"input": 999}}]
    assert hooklib.earlier_cost(rows, "7", "now", w) == 30 + 10
```

Append to `installer/tests/test_hooks.py`:

```python
# ---------------------------------------------------------------- budget guard

def budget_repo(tmp_path, items=5, median=100.0, age_days=0, earlier=0, running=0,
                branch="7-card"):
    """A repo on an item branch, a retro summary, an earlier session and a running one."""
    from datetime import datetime, timedelta, timezone
    on_branch(tmp_path, branch)
    log = tmp_path / ".harness/log"
    log.mkdir(parents=True)
    computed = datetime.now(timezone.utc) - timedelta(days=age_days)
    (log / "retro.json").write_text(json.dumps({
        "computed_at": computed.isoformat(timespec="seconds"), "median_cost_units": median,
        "outlier_factor": 3, "cost_weights": {"input": 1.0, "cache_write": 1.25,
                                              "cache_read": 0.1, "output": 5.0},
        "items": [{"item": str(i), "cost_units": median} for i in range(items)]}))
    (log / "sessions.jsonl").write_text(json.dumps(
        {"ts": "2026-09-10T10:00:00+00:00", "item": "7", "session": "old",
         "tokens": {"input": earlier, "cache_write": 0, "cache_read": 0, "output": 0}}) + "\n")
    transcript = tmp_path / "t/now.jsonl"
    transcript.parent.mkdir()
    transcript.write_text(assistant("m1", input_tokens=running) + "\n")
    return transcript


def guard(tmp_path, transcript, command="ls"):
    return subprocess.run(["bash", str(HOOKS / "budget-guard.sh")],
                          input=json.dumps({"session_id": "now", "cwd": str(tmp_path),
                                            "transcript_path": str(transcript),
                                            "tool_name": "Bash",
                                            "tool_input": {"command": command}}),
                          capture_output=True, text=True,
                          env={"PATH": "/usr/bin:/bin:/usr/local/bin",
                               "CLAUDE_PROJECT_DIR": str(tmp_path)})


def test_under_the_ceiling_the_tool_call_goes_through(tmp_path):
    assert guard(tmp_path, budget_repo(tmp_path, earlier=100, running=150)).returncode == 0


def test_over_the_ceiling_the_tool_call_is_denied_and_logged(tmp_path):
    r = guard(tmp_path, budget_repo(tmp_path, earlier=200, running=150))    # 350 > 3 × 100
    assert r.returncode == 2 and "item #7" in r.stderr and "comment on the item" in r.stderr
    assert [(line["rule"], line["item"], line["session"]) for line in log_lines(tmp_path)] == [
        ("budget-exceeded", "7", "now")]


def test_commenting_on_the_item_is_still_allowed_over_budget(tmp_path):
    t = budget_repo(tmp_path, earlier=200, running=150)
    assert guard(tmp_path, t, 'gh issue comment 7 --body "stopping: over budget"').returncode == 0


@pytest.mark.parametrize("kwargs", [{"items": 4}, {"age_days": 15}, {"median": 0.0},
                                    {"branch": "main"}])
def test_no_trustworthy_history_or_no_item_means_no_ceiling(tmp_path, kwargs):
    t = budget_repo(tmp_path, **{"earlier": 5000, "running": 5000, **kwargs})
    assert guard(tmp_path, t).returncode == 0


def test_the_running_session_is_read_incrementally(tmp_path):
    t = budget_repo(tmp_path, earlier=0, running=100)
    assert guard(tmp_path, t).returncode == 0
    with t.open("a") as f:                                  # the session keeps spending
        f.write(assistant("m1", input_tokens=100) + "\n")   # same response: counted once
        f.write(assistant("m2", input_tokens=250) + "\n")
    assert guard(tmp_path, t).returncode == 2               # 100 + 250 > 300
    assert (tmp_path / ".harness/log/.budget-now.json").exists()
```

Append to `installer/tests/test_retro.py`:

```python


def test_the_command_leaves_the_summary_for_the_budget_guard(tmp_path, capsys):
    (tmp_path / "harness.yaml").write_text("provider:\n  kind: github\n")
    cmd_retro(argparse.Namespace(repo=str(tmp_path), days=30))
    saved = json.loads((tmp_path / ".harness/log/retro.json").read_text())
    assert saved["outlier_factor"] == 3 and saved["cost_weights"]["output"] == 5.0
    assert saved["computed_at"].startswith("20") and "items" in saved
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python3 -m pytest installer/tests/test_hooklib.py installer/tests/test_hooks.py installer/tests/test_retro.py -q -k "ceiling or earlier_cost or budget or over_the or under_the or commenting or trustworthy or incrementally"`
Expected: FAIL — `AttributeError: module 'hooklib' has no attribute 'ceiling'`, `budget-guard.sh` missing (returncode 127), no `retro.json`.

- [ ] **Step 3: Budget functions in hooklib**

Append to `core/hooks/hooklib.py`:

```python
# ---------------------------------------------------------------- budget guard

RETRO_MAX_AGE_DAYS = 14   # an older `harness retro` summary says nothing about today's costs
MIN_ITEMS = 5             # below this, a median is an anecdote — no ceiling


def cost_units(tokens: dict, weights: dict) -> float:
    return sum(float(w) * float(tokens.get(k) or 0) for k, w in weights.items())


def ceiling(retro: dict, now) -> float | None:
    """OUTLIER_FACTOR × the median item cost of the latest `harness retro` summary — or
    None when there is no trustworthy history (missing, stale, too few items)."""
    from datetime import datetime, timedelta
    try:
        computed = datetime.fromisoformat(retro["computed_at"])
        median = float(retro["median_cost_units"])
        factor = float(retro["outlier_factor"])
    except (KeyError, TypeError, ValueError):
        return None
    bound = [it for it in retro.get("items") or [] if it.get("item")]
    if now - computed > timedelta(days=RETRO_MAX_AGE_DAYS) or len(bound) < MIN_ITEMS \
            or median <= 0:
        return None
    return factor * median


def earlier_cost(sessions: list[dict], item: str, current_session: str, weights: dict) -> float:
    """What the item cost in the sessions before this one (latest line per session wins)."""
    latest = {}
    for row in sessions:
        if row.get("item") == item and row.get("session") and row["session"] != current_session:
            latest[row["session"]] = row
    return sum(cost_units(r.get("tokens") or {}, weights) for r in latest.values())
```

- [ ] **Step 4: The hook**

Create `core/hooks/budget-guard.sh`:

```bash
#!/usr/bin/env bash
# PreToolUse hook (every tool) — OPT-IN via harness.yaml -> hooks.budget_guard. For loops
# that run unattended: once the current item has cost more than OUTLIER_FACTOR × the median
# item of the latest `harness retro` summary, further tool calls are denied — except the
# ones that comment on the item — so the agent reports and stops instead of spending on.
# No trustworthy history (no summary, older than 14 days, under 5 items) = no ceiling.
input=$(cat)
root="${CLAUDE_PROJECT_DIR:-.}"
# shellcheck source=/dev/null
. "$(dirname "$0")/sensor-log.sh"
# One python run per tool call decides; everything slow happens only when it denies.
# shellcheck disable=SC2016  # the python source must reach the interpreter verbatim
verdict=$(printf '%s' "$input" | python3 -c '
import json, subprocess, sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from hooklib import (add_usage, ceiling, cost_units, earlier_cost, item_from_branch,
                     read_new_lines, tokens_by_item, transcripts)

log = Path(sys.argv[2]) / ".harness/log"
try:
    d = json.load(sys.stdin)
    retro = json.loads((log / "retro.json").read_text())
except (ValueError, OSError):
    sys.exit(0)
limit = ceiling(retro, datetime.now(timezone.utc))
session, transcript = d.get("session_id") or "", d.get("transcript_path") or ""
if limit is None or not session or not Path(transcript).is_file():
    sys.exit(0)
command = (d.get("tool_input") or {}).get("command") or ""
if any(c in command for c in ("gh issue comment", "gh pr comment", "glab issue note",
                              "glab mr note", "--discussion")):
    sys.exit(0)             # reporting on the item is exactly what the agent must still do
branch = subprocess.run(["git", "-C", d.get("cwd") or sys.argv[2], "symbolic-ref", "--short",
                         "HEAD"], capture_output=True, text=True).stdout.strip()
item = item_from_branch(branch)
if not item:
    sys.exit(0)

# Incremental: each call reads only what the transcripts gained since the previous call.
cache_path = log / f".budget-{session}.json"
try:
    cache = json.loads(cache_path.read_text())
except (ValueError, OSError):
    cache = {"offsets": {}, "seen": {}}
for f in transcripts(transcript, session):
    rows, cache["offsets"][str(f)] = read_new_lines(f, cache["offsets"].get(str(f), 0))
    add_usage(rows, f.name, cache["seen"], item)
cache_path.write_text(json.dumps(cache))

weights = retro["cost_weights"]
sessions = []
for line in (log / "sessions.jsonl").read_text().splitlines() if (log / "sessions.jsonl").exists() else []:
    try:
        sessions.append(json.loads(line))
    except ValueError:
        pass
spent = earlier_cost(sessions, item, session, weights) + \
    cost_units(tokens_by_item(cache["seen"]).get(item) or {}, weights)
if spent > limit:
    print(f"{item}\t{spent:.0f}\t{limit:.0f}")
' "$(dirname "$0")" "$root" 2>/dev/null)
[ -z "$verdict" ] && exit 0
IFS=$'\t' read -r item spent limit <<< "$verdict"
echo "harness budget guard: item #$item has cost $spent units, over its ceiling of $limit (3× the median item of the last harness retro). Stop here: comment on the item what is done, what is next and what blocks you — that comment is still allowed — and end this iteration." >&2
sensor_log budget-guard budget-exceeded "" "$(hook_cwd "$input")" "$(hook_field "$input" session_id)"
exit 2
```

- [ ] **Step 5: CLI — retro.json, spec row, init template, version**

In `installer/harness_cli.py`:

1. In `cmd_retro`, replace:

```python
    since = (date.today() - timedelta(days=args.days)).isoformat()
    log = repo / LOG_DIR
    print(json.dumps(retro_summary(read_jsonl(log / "sensors.jsonl"),
                                   read_jsonl(log / "sessions.jsonl"), since), indent=2))
```

with:

```python
    since = (date.today() - timedelta(days=args.days)).isoformat()
    log = repo / LOG_DIR
    summary = retro_summary(read_jsonl(log / "sensors.jsonl"),
                            read_jsonl(log / "sessions.jsonl"), since)
    print(json.dumps(summary, indent=2))
    # The latest summary is also what the opt-in budget guard reads its ceiling from, with
    # the weights and factor it was computed with — so the hook never re-derives them.
    try:
        log.mkdir(parents=True, exist_ok=True)
        (log / "retro.json").write_text(json.dumps({
            **summary, "computed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "cost_weights": COST_WEIGHTS, "outlier_factor": OUTLIER_FACTOR}, indent=2) + "\n")
    except OSError:
        pass
```

2. In `HOOK_SPECS`, after the `session_log` row, add:

```python
    ("budget_guard",      False, "PreToolUse",   "budget-guard.sh",     None),
```

3. In the `harness init` template, after the line that starts `  session_log: true          # at session end`, add:

```yaml
  budget_guard: false        # OPT-IN, unattended loops: deny tools past 3× the median item cost
```

4. `__version__ = "0.9.1"` → `__version__ = "0.10.0"`; write `0.10.0` plus a newline to `core/VERSION`.

- [ ] **Step 6: Document it**

`schema/harness.yaml`: after the `session_log:` entry and its three continuation comment lines, add:

```yaml
  budget_guard: false          # PreToolUse, OPT-IN for unattended loops: once the current item
                               # costs more than 3× the median item of the latest `harness retro`
                               # (run within 14 days, ≥ 5 items), tool calls are denied except
                               # commenting on the item. No such history = no ceiling.
```

`README.md`, "Enforcement layers": after the `session_log` bullet (ending "On by default; never blocks."), add:

```markdown
- `budget_guard` (PreToolUse) — for loops that run unattended: once the current item has
  cost more than 3× the median item of the latest `harness retro`, every tool call is
  denied except commenting on the item, so the agent reports and stops. **Opt-in**, and
  without recent history (14 days, 5 items) there is no ceiling at all.
```

Spec `docs/superpowers/specs/2026-09-16-harness-adequacy-design.md`, SP5 "3 · Verification", **Budget guard (opt-in)** paragraph: replace the text from `denies further tool calls once the` through `no magic number enters `harness.yaml`.` with:

```
denies further tool calls once the current item's cost — earlier sessions from
`sessions.jsonl` plus the running session — exceeds `outlier_factor` × the median item
cost of the latest `harness retro` summary, which `harness retro` leaves in
`.harness/log/retro.json` together with the weights it used. A summary older than 14 days
or with fewer than 5 items means no ceiling, so no magic number enters `harness.yaml`.
Commenting on the item stays allowed, so the agent can still report before it stops.
```

and replace the sentence starting `*To verify in the SP5 plan:* reading the running session incrementally` through the end of that paragraph with:

```
The running session is read incrementally (byte-offset cache per session). Measured at
~140 ms per tool call on the owner's machine, almost all of it python start-up — the
same cost every python hook pays there; the guard's own work is negligible.
```

- [ ] **Step 7: Verify everything**

Run: `python3 -m pytest installer -q && ruff check installer core && shellcheck core/hooks/*.sh`
Expected: `155 passed` (version lock and SP0 budget included), `All checks passed!`, shellcheck silent.

- [ ] **Step 8: Commit**

```bash
git add core/hooks/hooklib.py core/hooks/budget-guard.sh installer/harness_cli.py core/VERSION schema/harness.yaml README.md docs/superpowers/specs/2026-09-16-harness-adequacy-design.md installer/tests/test_hooklib.py installer/tests/test_hooks.py installer/tests/test_retro.py
git commit -m "feat(hooks): opt-in budget guard for unattended loops

Bumps core and CLI to 0.10.0.

Co-Authored-By: Claude Opus 5 (1M context) <noreply@anthropic.com>"
```
