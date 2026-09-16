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

# hook_file <payload> — `tool_input.file_path` from a hook's JSON payload, or empty.
hook_file() {
  printf '%s' "$1" | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
except ValueError:
    sys.exit(0)
t = d.get("tool_input") if isinstance(d, dict) else None
print((t.get("file_path") or "") if isinstance(t, dict) else "")' 2>/dev/null
  return 0
}

# harness_rel_path <file> — the file's path relative to the root of the working tree that
# holds it: the main checkout, or any git worktree of this project. CLAUDE_PROJECT_DIR
# stays on the main checkout while a session edits a worktree, so judging paths against
# it alone waved every worktree file through. Prints nothing for a file outside this
# project: a guard never judges another repository. Outside git, falls back to the
# project root.
harness_rel_path() {
  local fp="$1" project="${CLAUDE_PROJECT_DIR:-$(pwd)}" dir rest top mine theirs rel
  [ -n "$fp" ] || return 0
  case "$fp" in /*) ;; *) fp="$project/$fp" ;; esac
  dir="${fp%/*}" rest="${fp##*/}"
  while [ ! -d "$dir" ]; do                  # a Write may create directories as it goes
    rest="${dir##*/}/$rest" dir="${dir%/*}"
    [ -n "$dir" ] || return 0
  done
  # canonical on both sides: git reports /private/tmp for a file opened as /tmp
  dir=$(cd "$dir" && pwd -P) || return 0
  project=$(cd "$project" 2>/dev/null && pwd -P) || return 0
  top=$(git -C "$dir" rev-parse --show-toplevel 2>/dev/null)
  if [ -n "$top" ]; then
    theirs=$(git -C "$dir" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)
    mine=$(git -C "$project" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)
    if [ -n "$mine" ] && [ "$theirs" = "$mine" ]; then     # every worktree shares it
      rel="${dir#"$top"}/$rest"
      printf '%s' "${rel#/}"
      return 0
    fi
  fi
  case "$dir/" in
    "$project"/*) rel="${dir#"$project"}/$rest"; printf '%s' "${rel#/}" ;;
  esac
  return 0
}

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
