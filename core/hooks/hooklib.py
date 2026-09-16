"""Shared by the python parts of the hooks (session-log.sh, budget-guard.sh). Standard
library only: the hooks run with the system python3, outside any virtualenv."""
from __future__ import annotations

import json
import re
from pathlib import Path

# The pair of harness_item in sensor-log.sh — `[<type>/]<item-id>-<slug>`: change both.
BRANCH = re.compile(r"^([a-z]+/)?(AB)?([0-9]+)-")
FIELDS = {"input": "input_tokens", "cache_write": "cache_creation_input_tokens",
          "cache_read": "cache_read_input_tokens", "output": "output_tokens"}


def item_from_branch(branch: str | None) -> str | None:
    hit = BRANCH.match(branch or "")
    return hit.group(3) if hit else None


def transcripts(transcript_path: str, session: str) -> list[Path]:
    """The session's main transcript plus every subagent transcript it dispatched."""
    main = Path(transcript_path)
    return [main] + sorted((main.parent / session / "subagents").glob("*.jsonl"))


def read_new_lines(path: Path, offset: int = 0) -> tuple[list[dict], int]:
    """Complete JSON lines from `offset` on, and the offset after the last complete one.
    A line still being written (no newline yet) is left for the next read."""
    try:
        with path.open("rb") as f:
            f.seek(offset)
            chunk = f.read()
    except OSError:
        return [], offset
    end = chunk.rfind(b"\n") + 1
    rows = []
    for raw in chunk[:end].splitlines():
        try:
            row = json.loads(raw)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows, offset + end


def add_usage(rows: list[dict], source: str, seen: dict, fallback_item: str | None) -> None:
    """Record each response's usage once, against the item of the branch it was written on.
    A response is written as several entries repeating the same usage block, so `seen` is
    keyed by (transcript, message id): summing entries would count it two or three times.
    Entries with no branch take `fallback_item` (the item of the session's cwd)."""
    for e in rows:
        m = e.get("message")
        if e.get("type") != "assistant" or not isinstance(m, dict) or not m.get("usage"):
            continue
        branch = e.get("gitBranch")
        item = item_from_branch(branch) if isinstance(branch, str) and branch else fallback_item
        u = m["usage"]
        seen[f"{source}|{m.get('id')}"] = [item] + [int(u.get(v) or 0) for v in FIELDS.values()]


def tokens_by_item(seen: dict) -> dict:
    out: dict = {}
    for item, *counts in seen.values():
        t = out.setdefault(item, dict.fromkeys(FIELDS, 0))
        for k, c in zip(FIELDS, counts):
            t[k] += c
    return out


# ---------------------------------------------------------------- budget guard

RETRO_MAX_AGE_DAYS = 14   # an older `harness retro` summary says nothing about today's costs
MIN_ITEMS = 5             # below this, a median is an anecdote — no ceiling


def cost_units(tokens: dict, weights: dict) -> float:
    return sum(float(w) * float(tokens.get(k) or 0) for k, w in weights.items())


def ceiling(retro: dict, now) -> float | None:
    """OUTLIER_FACTOR × the median item cost of the latest `harness retro` summary — or
    None when there is no trustworthy history (missing, stale, too few items). Never
    raises: a hook that crashed reading its own history must not fail open by accident."""
    from datetime import datetime, timedelta, timezone
    try:
        computed = datetime.fromisoformat(retro["computed_at"])
        if computed.tzinfo is None:      # a naive timestamp from `harness retro` is UTC
            computed = computed.replace(tzinfo=timezone.utc)
        median = float(retro["median_cost_units"])
        factor = float(retro["outlier_factor"])
        bound = [it for it in retro.get("items") or [] if it.get("item")]
        if now - computed > timedelta(days=RETRO_MAX_AGE_DAYS) or len(bound) < MIN_ITEMS \
                or median <= 0:
            return None
        return factor * median
    except (KeyError, TypeError, ValueError):
        return None


def earlier_cost(sessions: list[dict], item: str, current_session: str, weights: dict) -> float:
    """What the item cost in the sessions before this one (latest line per session wins)."""
    latest = {}
    for row in sessions:
        if row.get("item") == item and row.get("session") and row["session"] != current_session:
            latest[row["session"]] = row
    return sum(cost_units(r.get("tokens") or {}, weights) for r in latest.values())


# The one thing a denied session must still be able to do: report on the item and stop.
COMMENT_PREFIXES = ("gh issue comment ", "gh pr comment ", "glab issue note ", "glab mr note ")
BAD_CHARS = ("&", "|", ";", "<", ">", "`", "$(")


def is_item_comment(command: str) -> bool:
    """Over budget, only a one-line comment on the item may still run."""
    c = (command or "").strip()
    if "\n" in c or any(tok in c for tok in BAD_CHARS):
        return False
    if c.startswith(COMMENT_PREFIXES):
        return True
    return c.startswith("az boards work-item update ") and " --discussion" in c
