"""hooklib.py is what the hooks' python shares: the branch → item rule, reading transcripts
that are still being written, counting each response once, and the budget ceiling."""
import sys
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
