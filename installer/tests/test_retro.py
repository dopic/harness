"""`harness retro` does the counting `/retro` would otherwise do in its head. A median an
agent eyeballs is a number nobody can reproduce; these are the numbers it must use."""
import argparse
import json

import pytest

from harness_cli import cmd_retro, cost_units, read_jsonl, retro_summary


def session(sid, item, ts="2026-09-10T10:00:00+00:00", **tokens):
    return {"ts": ts, "item": item, "session": sid,
            "tokens": {"input": 0, "cache_write": 0, "cache_read": 0, "output": 0, **tokens}}


def firing(hook, rule, item=None, ts="2026-09-10T10:00:00+00:00"):
    return {"ts": ts, "item": item, "hook": hook, "rule": rule, "file": "x.py"}


def test_cost_weighs_each_kind_of_token_by_its_price():
    assert cost_units({"input": 10, "cache_write": 4, "cache_read": 100, "output": 2}) == \
        10 * 1.0 + 4 * 1.25 + 100 * 0.1 + 2 * 5.0


def test_firings_are_counted_by_hook_and_rule_with_the_items_they_hit():
    out = retro_summary([firing("check-conventions", "todo-without-item", "7"),
                         firing("check-conventions", "todo-without-item", "9"),
                         firing("check-conventions", "todo-without-item", "7"),
                         firing("protect-compiled", "compiled-artifact")], [], "2026-09-01")
    assert out["firings"] == [
        {"hook": "check-conventions", "rule": "todo-without-item", "count": 3,
         "items": ["7", "9"]},
        {"hook": "protect-compiled", "rule": "compiled-artifact", "count": 1, "items": []}]


def test_rows_before_the_window_are_left_out():
    out = retro_summary([firing("h", "r", ts="2026-08-31T23:59:59+00:00")],
                        [session("s", "1", ts="2026-08-01T00:00:00+00:00", input=5)],
                        "2026-09-01")
    assert out["firings"] == [] and out["items"] == []


def test_a_resumed_session_counts_once_with_its_latest_totals():
    out = retro_summary([], [session("s", "1", input=100),
                             session("s", "1", ts="2026-09-11T10:00:00+00:00", input=300)],
                        "2026-09-01")
    assert out["items"] == [{"item": "1", "sessions": 1, "cost_units": 300.0,
                             "outlier": False}]


def test_a_session_that_worked_on_two_items_counts_for_both():
    """session-log.sh writes one line per (session, item): neither may supersede the other."""
    out = retro_summary([], [session("s", "1", input=100), session("s", "2", input=40),
                             session("s", "1", ts="2026-09-11T10:00:00+00:00", input=300),
                             session("t", "2", input=60)],
                        "2026-09-01")
    assert out["items"] == [
        {"item": "1", "sessions": 1, "cost_units": 300.0, "outlier": False},
        {"item": "2", "sessions": 2, "cost_units": 100.0, "outlier": False}]


def test_an_item_far_above_the_median_is_flagged():
    rows = [session("a", "1", input=100), session("b", "2", input=100),
            session("c", "3", input=100), session("d", "4", input=1000)]
    out = retro_summary([], rows, "2026-09-01")
    assert out["median_cost_units"] == 100.0
    assert [it["item"] for it in out["items"] if it["outlier"]] == ["4"]


def test_a_zero_median_still_flags_the_item_that_spent_something():
    rows = [session("a", "1"), session("b", "2"), session("c", "3"),
            session("d", "4", input=1000)]
    out = retro_summary([], rows, "2026-09-01")
    assert out["median_cost_units"] == 0.0
    assert [it["item"] for it in out["items"] if it["outlier"]] == ["4"]


def test_sessions_on_no_item_are_reported_but_never_flagged():
    out = retro_summary([], [session("a", "1", input=10), session("b", None, input=5000)],
                        "2026-09-01")
    unbound = next(it for it in out["items"] if it["item"] is None)
    assert unbound["outlier"] is False and unbound["cost_units"] == 5000.0


def test_a_torn_line_in_a_log_is_skipped(tmp_path):
    p = tmp_path / "sensors.jsonl"
    p.write_text(json.dumps(firing("h", "r")) + "\n" + '{"ts": "2026-09-1')
    assert len(read_jsonl(p)) == 1
    assert read_jsonl(tmp_path / "missing.jsonl") == []


def test_the_command_prints_the_summary_of_the_repo_logs(tmp_path, capsys):
    (tmp_path / "harness.yaml").write_text("provider:\n  kind: github\n")
    log = tmp_path / ".harness/log"
    log.mkdir(parents=True)
    (log / "sensors.jsonl").write_text(json.dumps(firing("h", "r", "5", ts="2999-01-01")) + "\n")
    cmd_retro(argparse.Namespace(repo=str(tmp_path), days=30))
    out = json.loads(capsys.readouterr().out)
    assert out["firings"][0]["count"] == 1 and out["items"] == []


def test_the_command_fails_outside_a_harness_repo(tmp_path, capsys):
    """Run from the wrong directory, an empty summary would read as "nothing recurs"."""
    with pytest.raises(SystemExit) as exc:
        cmd_retro(argparse.Namespace(repo=str(tmp_path), days=30))
    assert exc.value.code != 0
    assert "harness.yaml not found" in capsys.readouterr().err


def test_the_command_leaves_the_summary_for_the_budget_guard(tmp_path, capsys):
    (tmp_path / "harness.yaml").write_text("provider:\n  kind: github\n")
    cmd_retro(argparse.Namespace(repo=str(tmp_path), days=30))
    saved = json.loads((tmp_path / ".harness/log/retro.json").read_text())
    assert saved["outlier_factor"] == 3 and saved["cost_weights"]["output"] == 5.0
    assert saved["computed_at"].startswith("20") and "items" in saved
