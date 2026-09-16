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
