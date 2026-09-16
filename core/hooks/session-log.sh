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
