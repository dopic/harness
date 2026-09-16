#!/usr/bin/env bash
# Stop hook (OPT-IN via harness.yaml -> hooks.stop_test_gate) — blocks the session from
# finishing while fast tests fail on an uncommitted working tree. Trade-off: runs
# commands.test_fast at the end of EVERY response when the tree is dirty.
input=$(cat)
# shellcheck source=/dev/null
. "$(dirname "$0")/sensor-log.sh"
# loop guard: if we already blocked once and Claude is continuing, let it stop.
printf '%s' "$input" | grep -q '"stop_hook_active": *true' && exit 0

cd "${CLAUDE_PROJECT_DIR:-.}" 2>/dev/null || exit 0
git rev-parse --is-inside-work-tree >/dev/null 2>&1 || exit 0
[ -z "$(git status --porcelain 2>/dev/null)" ] && exit 0

# Read commands.test_fast the way the installer writes it (a JSON-quoted scalar), but
# survive a hand-edit that unquoted it or switched to single quotes — a gate that
# silently reads "" is a gate that is not there. Scoped to the `commands:` block so a
# key of the same name elsewhere in the file cannot be picked up instead.
cmd=$(python3 - harness.yaml <<'PY'
import json, re, sys
try:
    text = open(sys.argv[1], encoding="utf-8").read()
except OSError:
    sys.exit(0)
m = re.search(r"^commands:.*?(?=^\S|\Z)", text, re.M | re.S)
block = m.group(0) if m else ""
for pat, unquote in ((r'^\s*test_fast:\s*"((?:[^"\\]|\\.)*)"', lambda s: json.loads('"' + s + '"')),
                     (r"^\s*test_fast:\s*'([^']*)'", lambda s: s.replace("''", "'")),
                     (r"^\s*test_fast:\s*([^#\n]+)", lambda s: s.strip())):
    m = re.search(pat, block, re.M)
    if m:
        try:
            print(unquote(m.group(1)))
        except ValueError:
            pass
        break
PY
)
[ -z "$cmd" ] && exit 0
case "$cmd" in *TODO*) exit 0;; esac   # placeholder from `harness init` — not configured yet

log=$(mktemp)
trap 'rm -f "$log"' EXIT
if ! ( eval "$cmd" ) >"$log" 2>&1; then
  {
    echo "harness stop gate: fast tests are FAILING and the working tree has uncommitted changes."
    echo "Fix the tests (or explicitly report the red state on the work item) before finishing. Last output:"
    tail -20 "$log"
  } >&2
  sensor_log stop-test-gate test-fast-red "" "$(hook_cwd "$input")"
  exit 2
fi
exit 0
