#!/usr/bin/env bash
# Sourced by the hooks, never wired on its own. When a guard FIRES it appends one line to
# .harness/log/sensors.jsonl — the local signal `harness retro` aggregates. Logging is
# best-effort by design: nothing here may change the exit code of the hook that sourced it.

# harness_item [dir] — the work item the branch checked out in `dir` (default: the
# project root) stands for, named `[<type>/]<item-id>-<slug>` (rules/engineering.md):
# `123-expired-card` → 123, `AB123-expired-card` → 123, `refactor/4249-x` → 4249.
# Anything else → empty. session-log.sh mirrors this pattern in python: change both.
harness_item() {
  local branch
  branch=$(git -C "${1:-${CLAUDE_PROJECT_DIR:-.}}" symbolic-ref --short HEAD 2>/dev/null) || return 0
  [[ $branch =~ ^([a-z]+/)?(AB)?([0-9]+)- ]] && printf '%s' "${BASH_REMATCH[3]}"
  return 0
}

# hook_cwd <payload> — the session's working directory from a hook's JSON payload: inside
# a git worktree it is the worktree, while CLAUDE_PROJECT_DIR stays on the main checkout.
# Empty when absent, and sensor_log then falls back to the project root. Called only once
# a guard fired, so a hook that lets the edit through pays nothing for it.
hook_cwd() {
  printf '%s' "$1" | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
except ValueError:
    sys.exit(0)
print((d.get("cwd") or "") if isinstance(d, dict) else "")' 2>/dev/null
  return 0
}

# sensor_log <hook> <rule> [file] [dir] — the item comes from the branch of `dir` (the
# payload cwd); the log stays in the project root, one per repo, worktrees included.
sensor_log() {
  local root="${CLAUDE_PROJECT_DIR:-.}"
  mkdir -p "$root/.harness/log" 2>/dev/null || return 0
  python3 -c '
import json, sys
from datetime import datetime, timezone
hook, rule, file, item = sys.argv[1:5]
print(json.dumps({"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  "item": item or None, "hook": hook, "rule": rule, "file": file or None}))
' "$1" "$2" "${3:-}" "$(harness_item "${4:-}")" >> "$root/.harness/log/sensors.jsonl" 2>/dev/null
  return 0
}
