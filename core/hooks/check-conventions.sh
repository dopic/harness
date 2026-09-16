#!/usr/bin/env bash
# PostToolUse hook (Edit|Write|MultiEdit) — the textually decidable part of the rules,
# enforced deterministically instead of being left to a reviewer's attention.
#
# The write already happened; exit 2 hands the finding back to the agent to fix. Two
# checks, both currently review blockers that only a human or a reviewer agent catches:
#   1. rules/engineering.md — "No TODO without an item": a TODO/FIXME must carry the
#      work item it stands for (`AB#123` on Azure DevOps, `#123` on GitHub/GitLab).
#   2. rules/qa.md — "`skip` is not a state": a disabled or exclusive test keeps CI
#      green while it proves nothing. Only applied to files that look like tests.
input=$(cat)
# shellcheck source=/dev/null
. "$(dirname "$0")/sensor-log.sh"
# The path inside the file's own working tree (main checkout or worktree); empty for a
# file outside this project, which is not ours to judge.
rel=$(harness_rel_path "$(hook_file "$input")")
[ -z "$rel" ] && exit 0
# shellcheck disable=SC2016  # the single quotes are the point: the python source
# below must reach the interpreter verbatim, not through shell expansion.
fired=$(printf '%s' "$input" | python3 -c '
import json, re, sys, os

try:
    d = json.load(sys.stdin)
except (json.JSONDecodeError, ValueError):
    sys.exit(0)
fp = (d.get("tool_input") or {}).get("file_path") or ""
if not fp or not os.path.isfile(fp):
    sys.exit(0)

rel = sys.argv[1]                # relative to the working tree that holds the file
# Prose, data and compiled artifacts are out of scope: a TODO in a doc is a doc.
SKIP_SUFFIX = (".md", ".mdx", ".txt", ".rst", ".json", ".lock", ".snap", ".svg",
               ".csv", ".yaml", ".yml", ".toml", ".ini", ".cfg")
if rel.startswith(".claude/") or fp.endswith(SKIP_SUFFIX):
    sys.exit(0)

try:
    lines = open(fp, encoding="utf-8", errors="replace").read().splitlines()
except OSError:
    sys.exit(0)
if len(lines) > 5000:            # generated or vendored: not something an agent wrote
    sys.exit(0)

# A TODO earns its place by naming the debt it stands for.
TODO = re.compile(r"\b(TODO|FIXME|XXX|HACK)\b")
ITEM = re.compile(r"(?:AB)?#\d+")
# Disabled or exclusive tests. `.only` is the same failure with the opposite sign: the
# suite passes because almost none of it ran.
DISABLED = re.compile(
    r"(?:\b(?:xit|xdescribe|fit|fdescribe)\s*\(|"
    r"\.(?:skip|only)\s*\(|"
    r"@pytest\.mark\.(?:skip|skipif)|"
    r"@(?:Ignore|Disabled)\b|"
    r"\[\s*Ignore\b|"
    r"#\[ignore\]|"
    r"\bt\.Skip\s*\()")
is_test = bool(re.search(r"(^|[/._-])(tests?|specs?|__tests__)([/._-]|$)",
                         rel.replace(os.sep, "/"), re.I))

found = []
for n, line in enumerate(lines, 1):
    if TODO.search(line) and not ITEM.search(line):
        found.append((n, "todo-without-item",
                      "TODO without a work item id (rules/engineering.md): "
                      + line.strip()[:100]))
    if is_test and DISABLED.search(line):
        found.append((n, "disabled-test",
                      "disabled or exclusive test (rules/qa.md — fix it or delete "
                      "it, `skip` is not a state): " + line.strip()[:100]))

if found:
    print(f"harness: {rel} violates a rule the review would block on:", file=sys.stderr)
    for n, _rule, msg in found[:10]:
        print(f"  line {n}: {msg}", file=sys.stderr)
    if len(found) > 10:
        print(f"  … and {len(found) - 10} more", file=sys.stderr)
    print("Fix it now, or remove the line. A TODO carries the item id of the debt it "
          "represents (AB#123 / #123); a skipped test gets fixed or deleted inside the "
          "current item.", file=sys.stderr)
    for rule in sorted({r for _n, r, _m in found}):
        print(f"{rule}\t{rel}")     # stdout: what fired, for the sensor log
    sys.exit(2)
sys.exit(0)
' "$rel")
rc=$?
if [ "$rc" -eq 2 ]; then
  dir=$(hook_cwd "$input")
  while IFS=$'\t' read -r rule file; do
    [ -n "$rule" ] && sensor_log check-conventions "$rule" "$file" "$dir"
  done <<< "$fired"
fi
exit "$rc"
