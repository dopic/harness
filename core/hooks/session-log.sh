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
printf '%s' "$input" | python3 -B -c '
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
