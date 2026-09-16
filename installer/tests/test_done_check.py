"""`harness done-check` is the loop's exit condition: the agent that did the work does not
get to decide it is done. Every check here must be able to say no."""
import argparse
import json
import subprocess
from pathlib import Path

import pytest

import harness_cli
from harness_cli import (
    cmd_done_check,
    done_problems,
    gh_json,
    load_hooklib,
    pr_for_item,
    thread_nodes,
)

ROOT = Path(__file__).resolve().parent.parent.parent
BODY = "Story\n\n```gherkin\nScenario: expired card is refused\nScenario Outline: retry <n> times\n```\n"
MAP = {"body": "[harness:spec-map]\n- expired card is refused → specs/card.feature::refuse\n"
               "- retry <n> times → specs/card.feature::retry\n"}
GREEN = [{"name": "ci", "bucket": "pass"}, {"name": "label", "bucket": "skipping"}]


def review(body):
    return {"body": body, "state": "COMMENTED"}


def pr(**extra):
    return {"number": 7, "reviewDecision": "", "reviews": [
        review("[harness:approved-by:code-reviewer] clean"),
        review("[harness:approved-by:security-reviewer] no new input")], **extra}


def test_an_item_with_everything_in_place_is_done():
    assert done_problems(BODY, [MAP], pr(), [{"isResolved": True}], GREEN) == []


def test_no_pr_is_not_done():
    assert "no PR found" in done_problems(BODY, [MAP], None, [], [])[0]


def test_the_latest_marker_per_reviewer_is_the_verdict():
    p = pr()
    p["reviews"].append(review("[harness:changes-requested] by security-reviewer\n\n[blocker:security] x"))
    assert done_problems(BODY, [MAP], p, [], GREEN) == ["security-reviewer: changes requested"]
    p["reviews"].append(review("[harness:approved-by:security-reviewer] fixed"))
    assert done_problems(BODY, [MAP], p, [], GREEN) == []


def test_a_missing_reviewer_is_not_an_approval():
    p = pr()
    p["reviews"] = p["reviews"][:1]
    assert done_problems(BODY, [MAP], p, [], GREEN) == ["security-reviewer: no verdict"]


def test_a_native_approval_with_no_markers_still_needs_both_verdicts():
    """A native review state is not a substitute for the per-reviewer marker: `harness
    done-check` reads verdicts from review bodies, which native reviews also carry."""
    p = {"number": 7, "reviewDecision": "APPROVED", "reviews": []}
    assert done_problems(BODY, [MAP], p, [{"isResolved": True}], GREEN) == [
        "code-reviewer: no verdict", "security-reviewer: no verdict"]


def test_a_native_approval_with_both_markers_is_done():
    p = pr(reviewDecision="APPROVED")
    assert done_problems(BODY, [MAP], p, [{"isResolved": True}], GREEN) == []


def test_native_changes_requested_is_a_problem_even_with_both_markers_approved():
    p = pr(reviewDecision="CHANGES_REQUESTED")
    assert done_problems(BODY, [MAP], p, [{"isResolved": True}], GREEN) == [
        "native review: changes requested"]


def test_an_open_thread_is_not_done():
    assert done_problems(BODY, [MAP], pr(), [{"isResolved": False}], GREEN) == [
        "1 unresolved review thread(s) on PR #7"]


@pytest.mark.parametrize("checks, expected", [
    ([], "no checks ran on PR #7"),
    ([{"name": "ci", "bucket": "fail"}, {"name": "e2e", "bucket": "pending"}],
     "checks not green: ci (fail), e2e (pending)"),
])
def test_checks_must_have_run_and_be_green(checks, expected):
    assert done_problems(BODY, [MAP], pr(), [], checks) == [expected]


def test_every_scenario_needs_a_spec_in_the_latest_map():
    stale = {"body": "[harness:spec-map]\n- expired card is refused → specs/card.feature::refuse\n"}
    assert done_problems(BODY, [MAP, stale], pr(), [], GREEN) == [
        "scenarios without a spec in the map: retry <n> times"]
    assert done_problems(BODY, [], pr(), [], GREEN) == ["no [harness:spec-map] comment on the item"]


def test_example_is_a_scenario_synonym():
    body = "Story\n\n```gherkin\nExample: guest checkout works\n```\n"
    assert done_problems(body, [], pr(), [], GREEN) == ["no [harness:spec-map] comment on the item"]


def test_scenario_template_is_a_scenario_outline_synonym():
    body = "Story\n\n```gherkin\nScenario Template: retry <n> times\n```\n"
    assert done_problems(body, [], pr(), [], GREEN) == ["no [harness:spec-map] comment on the item"]


def test_an_item_without_scenarios_needs_no_map():
    assert done_problems("Tech debt: bump the driver.", [], pr(), [], GREEN) == []


def test_a_comment_quoting_the_marker_mid_text_does_not_replace_the_map():
    """The test-engineer's map comment starts with the marker; a later comment that just
    mentions it in prose is not a map and must not shadow the real one."""
    quote = {"body": "please remember the [harness:spec-map] convention next time"}
    assert done_problems(BODY, [MAP, quote], pr(), [{"isResolved": True}], GREEN) == []


def test_the_pr_is_found_by_the_item_in_its_branch():
    item_from_branch = load_hooklib(ROOT).item_from_branch
    prs = [{"number": 1, "headRefName": "12-other", "updatedAt": "2026-09-10"},
           {"number": 2, "headRefName": "refactor/7-card", "updatedAt": "2026-09-11"},
           {"number": 3, "headRefName": "7-card-take-2", "updatedAt": "2026-09-12"},
           {"number": 4, "headRefName": "main", "updatedAt": "2026-09-13"}]
    assert pr_for_item(prs, "7", item_from_branch)["number"] == 3
    assert pr_for_item(prs, "99", item_from_branch) is None


def test_other_providers_are_told_to_check_by_hand(tmp_path, capsys):
    (tmp_path / "harness.yaml").write_text("provider:\n  kind: azure-devops\n")
    with pytest.raises(SystemExit) as e:
        cmd_done_check(argparse.Namespace(repo=str(tmp_path), core=None, item="7"))
    assert e.value.code == 4
    assert "not supported" in capsys.readouterr().err


def test_a_missing_harness_yaml_cannot_be_told_apart_from_not_done(tmp_path, capsys):
    """No config means done-check cannot even decide which provider to ask — that is
    'could not tell', never a silent 'not done'."""
    with pytest.raises(SystemExit) as e:
        cmd_done_check(argparse.Namespace(repo=str(tmp_path), core=None, item="7"))
    assert e.value.code == 3
    assert "harness.yaml" in capsys.readouterr().err


def test_gh_json_fails_closed_when_gh_is_not_installed(monkeypatch):
    def boom(*a, **k):
        raise FileNotFoundError("gh")
    monkeypatch.setattr(harness_cli.subprocess, "run", boom)
    with pytest.raises(SystemExit) as e:
        gh_json("issue", "view", "7", "-R", "o/r", "--json", "body,comments")
    assert e.value.code == 3


def test_a_scenario_title_inside_another_title_is_not_covered():
    body = "Story\n\n```gherkin\nScenario: card is refused\nScenario: expired card is refused\n```\n"
    overlap_map = {"body": "[harness:spec-map]\n"
                           "- expired card is refused → specs/card.feature::refuse\n"}
    assert done_problems(body, [overlap_map], pr(), [], GREEN) == [
        "scenarios without a spec in the map: card is refused"]


def test_thread_nodes_flattens_paginated_pages():
    pages = [
        {"data": {"repository": {"pullRequest": {"reviewThreads": {"nodes": [
            {"isResolved": True}]}}}}},
        {"data": {"repository": {"pullRequest": {"reviewThreads": {"nodes": [
            {"isResolved": False}]}}}}},
    ]
    assert thread_nodes(pages) == [{"isResolved": True}, {"isResolved": False}]


def test_gh_json_fails_closed_on_a_graphql_error(monkeypatch):
    body = json.dumps({"data": {"repository": {"pullRequest": None}},
                       "errors": [{"message": "boom"}]})
    monkeypatch.setattr(harness_cli.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a[0], 1, stdout=body, stderr=""))
    with pytest.raises(SystemExit) as e:
        gh_json("api", "graphql", "-f", "query=...")
    assert e.value.code == 3


def test_gh_json_returns_the_list_when_pr_checks_exits_non_zero_but_prints_json(monkeypatch):
    body = json.dumps([{"name": "ci", "bucket": "fail"}])
    monkeypatch.setattr(harness_cli.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a[0], 8, stdout=body, stderr=""))
    assert gh_json("pr", "checks", "7", "-R", "o/r", "--json", "name,bucket") == [
        {"name": "ci", "bucket": "fail"}]
