"""hooklib.py is what the hooks' python shares: the branch → item rule, reading transcripts
that are still being written, counting each response once, and the budget ceiling."""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "core" / "hooks"))
import hooklib  # noqa: E402


@pytest.mark.parametrize("branch, item", [("123-x", "123"), ("AB45-x", "45"),
                                          ("refactor/4249-x", "4249"), ("main", None),
                                          ("feature-123", None), (None, None)])
def test_the_item_comes_from_the_branch(branch, item):
    assert hooklib.item_from_branch(branch) == item


def test_a_line_still_being_written_is_left_for_the_next_read(tmp_path):
    p = tmp_path / "t.jsonl"
    p.write_text('{"a": 1}\nnot json\n{"b": 2')
    rows, offset = hooklib.read_new_lines(p)
    assert rows == [{"a": 1}]
    with p.open("a") as f:
        f.write("}\n")
    rows, _ = hooklib.read_new_lines(p, offset)
    assert rows == [{"b": 2}]


def test_a_response_is_counted_once_against_the_branch_it_was_written_on():
    entry = {"type": "assistant", "gitBranch": "9-x",
             "message": {"id": "m1", "usage": {"input_tokens": 10, "output_tokens": 2}}}
    seen = {}
    hooklib.add_usage([entry, entry, {"type": "user"}], "main.jsonl", seen, None)
    hooklib.add_usage([{**entry, "gitBranch": None}], "sub.jsonl", seen, "5")
    assert hooklib.tokens_by_item(seen) == {
        "9": {"input": 10, "cache_write": 0, "cache_read": 0, "output": 2},
        "5": {"input": 10, "cache_write": 0, "cache_read": 0, "output": 2}}


def retro(**kw):
    base = {"computed_at": datetime.now(timezone.utc).isoformat(), "median_cost_units": 100,
            "outlier_factor": 3, "items": [{"item": str(i)} for i in range(5)]}
    return {**base, **kw}


def test_the_ceiling_needs_recent_history_with_enough_items():
    now = datetime.now(timezone.utc)
    assert hooklib.ceiling(retro(), now) == 300
    assert hooklib.ceiling(retro(items=[{"item": "1"}] * 4 + [{"item": None}]), now) is None
    assert hooklib.ceiling(retro(computed_at=(now - timedelta(days=15)).isoformat()), now) is None
    assert hooklib.ceiling({}, now) is None


def test_earlier_cost_takes_each_other_session_once_at_its_latest_total():
    w = {"input": 1.0, "cache_write": 1.25, "cache_read": 0.1, "output": 5.0}
    rows = [{"item": "7", "session": "a", "tokens": {"input": 10}},
            {"item": "7", "session": "a", "tokens": {"input": 30}},
            {"item": "7", "session": "b", "tokens": {"output": 2}},
            {"item": "8", "session": "a", "tokens": {"input": 999}},
            {"item": "7", "session": "now", "tokens": {"input": 999}}]
    assert hooklib.earlier_cost(rows, "7", "now", w) == 30 + 10


def test_a_naive_computed_at_is_treated_as_utc():
    now = datetime.now(timezone.utc)
    naive = now.replace(tzinfo=None).isoformat()
    assert hooklib.ceiling(retro(computed_at=naive), now) == 300


@pytest.mark.parametrize("command", [
    'gh issue comment 7 --body "stop: over budget, next is the retry path"',
    'gh pr comment 3 -R o/r --body "done"',
    'glab issue note 7 -m "stopping"',
    'az boards work-item update --id 7 --discussion "stop"',
])
def test_is_item_comment_allows_a_real_item_comment(command):
    assert hooklib.is_item_comment(command) is True


@pytest.mark.parametrize("command", [
    'gh issue comment 7 --body x && rm -rf /tmp/x',
    'ls; gh issue comment 7 --body x',
    "gh issue comment 7 --body-file - <<'MD'\nx\nMD",
    'gh issue comment 7 --body "<<EOF"\nrm -rf /tmp/evil\nEOF',
    'gh issue comment 7 --body "hi" > >(touch /tmp/pwned)',
    'gh issue comment 7 --body "$(cat /etc/passwd)"',
    'echo --discussion',
    'gh issue list',
])
def test_is_item_comment_denies_anything_else(command):
    assert hooklib.is_item_comment(command) is False
