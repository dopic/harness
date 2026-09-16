#!/usr/bin/env bash
# PreToolUse hook (Edit|Write|MultiEdit) — deterministic guards:
# 1. Block hand-edits to compiled harness artifacts (edit the core, run `harness update`).
# 2. Block raw .drawio files (diagram convention: .drawio.svg only).
input=$(cat)
# shellcheck source=/dev/null
. "$(dirname "$0")/sensor-log.sh"
# Judged by the path inside its own working tree, so a worktree is guarded like the main
# checkout; a file of another repository is not ours to block.
rel=$(harness_rel_path "$(hook_file "$input")")
[ -z "$rel" ] && exit 0

case "$rel" in
  .claude/harness/*|.claude/agents/*|.claude/commands/*|.claude/skills/harness-*|CLAUDE.md)
    echo "harness: blocked — this is a compiled artifact. Edit the harness core and run 'harness update'. Repo-local rules belong in .harness/overrides/rules/." >&2
    sensor_log protect-compiled compiled-artifact "$rel" "$(hook_cwd "$input")"
    exit 2;;
esac

case "$rel" in
  *.drawio)
    echo "harness: blocked — raw .drawio is forbidden in repos (opaque XML in review). Save as .drawio.svg (File > Export as > SVG, 'Include a copy of my diagram' checked). See templates/architecture/diagram-conventions.md." >&2
    sensor_log protect-compiled raw-drawio "$rel" "$(hook_cwd "$input")"
    exit 2;;
esac
exit 0
