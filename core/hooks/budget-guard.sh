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
verdict=$(printf '%s' "$input" | python3 -B -c '
import fcntl, json, os, subprocess, sys, tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from hooklib import (add_usage, ceiling, cost_units, earlier_cost, is_item_comment,
                     item_from_branch, read_new_lines, tokens_by_item, transcripts)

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
if is_item_comment(command):
    sys.exit(0)             # reporting on the item is exactly what the agent must still do
branch = subprocess.run(["git", "-C", d.get("cwd") or sys.argv[2], "symbolic-ref", "--short",
                         "HEAD"], capture_output=True, text=True).stdout.strip()
item = item_from_branch(branch)
if not item:
    sys.exit(0)

# Incremental: each call reads only what the transcripts gained since the previous call.
# Locked + written atomically: concurrent subagent tool calls in the same session must
# not read-modify-write the cache over each other and drop an update.
cache_path = log / f".budget-{session}.json"
lock_path = log / f".budget-{session}.lock"
with open(lock_path, "a+") as lock_f:
    fcntl.flock(lock_f, fcntl.LOCK_EX)
    try:
        cache = json.loads(cache_path.read_text())
    except (ValueError, OSError):
        cache = {"offsets": {}, "seen": {}}
    for f in transcripts(transcript, session):
        rows, cache["offsets"][str(f)] = read_new_lines(f, cache["offsets"].get(str(f), 0))
        add_usage(rows, f.name, cache["seen"], item)
    fd, tmp_name = tempfile.mkstemp(dir=str(log), prefix=cache_path.name + ".")
    try:
        with os.fdopen(fd, "w") as tmp_f:
            tmp_f.write(json.dumps(cache))
        os.replace(tmp_name, cache_path)
    finally:
        if os.path.exists(tmp_name):    # only set if the replace above never happened
            os.unlink(tmp_name)
    # the lock releases when `lock_f` closes at the end of this block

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
echo "harness budget guard: item #$item has cost $spent units, over its ceiling of $limit (3× the median item of the last harness retro). Stop here: comment on the item in ONE line — e.g. gh issue comment $item --body \"...\" — with no shell operators, then end this iteration." >&2
sensor_log budget-guard budget-exceeded "" "$(hook_cwd "$input")" "$(hook_field "$input" session_id)"
exit 2
