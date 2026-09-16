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
import json, re, sys
from datetime import datetime, timezone
from pathlib import Path

# The pair of harness_item in sensor-log.sh — `[<type>/]<item-id>-<slug>`: change both.
BRANCH = re.compile(r"^([a-z]+/)?(AB)?([0-9]+)-")

try:
    d = json.load(sys.stdin)
except ValueError:
    sys.exit(0)
main = Path(d.get("transcript_path") or "")
if not main.is_file():
    sys.exit(0)
session = d.get("session_id") or main.stem
fallback = sys.argv[1] or None      # the item of the payload cwd branch, for entries without one
files = [main] + sorted((main.parent / session / "subagents").glob("*.jsonl"))

# A response is written as several transcript entries that repeat the same usage block,
# so usage is keyed by message id: summing entries would count it two or three times.
# Each entry records the branch it was written on; a session that moves to another item
# (or into a worktree) spends on each of them.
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
                branch = e.get("gitBranch")
                if isinstance(branch, str) and branch:
                    hit = BRANCH.match(branch)
                    item = hit.group(3) if hit else None
                else:
                    item = fallback
                usage[(f.name, m.get("id"))] = (item, m["usage"])

FIELDS = {"input": "input_tokens", "cache_write": "cache_creation_input_tokens",
          "cache_read": "cache_read_input_tokens", "output": "output_tokens"}
by_item = {}
for item, u in usage.values():
    by_item.setdefault(item, []).append(u)
ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
for item, spent in by_item.items():
    tokens = {k: sum(int(u.get(v) or 0) for u in spent) for k, v in FIELDS.items()}
    print(json.dumps({"ts": ts, "item": item, "session": session, "tokens": tokens}))
' "$(harness_item "$(hook_cwd "$input")")" >> "$root/.harness/log/sessions.jsonl" 2>/dev/null
exit 0
