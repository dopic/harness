"""The hooks are the only layer an agent cannot talk its way out of, so they are the
layer where a silent no-op costs the most: a guard that exits 0 on everything looks
exactly like a guard that works."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HOOKS = Path(__file__).resolve().parent.parent.parent / "core" / "hooks"


def run(script, file_path, project_dir, extra=None):
    payload = {"tool_input": {"file_path": str(file_path)}, **(extra or {})}
    return subprocess.run(["bash", str(HOOKS / script)], input=json.dumps(payload),
                          capture_output=True, text=True,
                          env={"PATH": "/usr/bin:/bin:/usr/local/bin",
                               "CLAUDE_PROJECT_DIR": str(project_dir)})


# ---------------------------------------------------------------- protect-compiled

@pytest.mark.parametrize("rel", [
    ".claude/agents/qa.md", ".claude/commands/dev.md", ".claude/harness/provider.md",
    ".claude/skills/harness-qa/SKILL.md", "CLAUDE.md",
])
def test_compiled_artifacts_cannot_be_hand_edited(tmp_path, rel):
    r = run("protect-compiled.sh", tmp_path / rel, tmp_path)
    assert r.returncode == 2
    assert "harness update" in r.stderr


def test_a_repo_override_is_not_a_compiled_artifact(tmp_path):
    """The escape hatch the block message points at must itself be writable."""
    r = run("protect-compiled.sh", tmp_path / ".harness/overrides/rules/qa.md", tmp_path)
    assert r.returncode == 0


def test_ordinary_source_is_left_alone(tmp_path):
    assert run("protect-compiled.sh", tmp_path / "src/app.ts", tmp_path).returncode == 0


def test_raw_drawio_is_blocked_but_drawio_svg_is_not(tmp_path):
    assert run("protect-compiled.sh", tmp_path / "d.drawio", tmp_path).returncode == 2
    assert run("protect-compiled.sh", tmp_path / "d.drawio.svg", tmp_path).returncode == 0


# ---------------------------------------------------------------- check-conventions

def write(tmp_path, rel, text):
    p = tmp_path / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    return p


def test_a_todo_without_an_item_is_handed_back(tmp_path):
    p = write(tmp_path, "src/a.js", "// TODO: later\n")
    r = run("check-conventions.sh", p, tmp_path)
    assert r.returncode == 2
    assert "TODO without a work item id" in r.stderr


@pytest.mark.parametrize("line", ["// TODO(#412): later", "// FIXME AB#77: later"])
def test_a_todo_that_names_its_item_passes(tmp_path, line):
    p = write(tmp_path, "src/a.js", line + "\n")
    assert run("check-conventions.sh", p, tmp_path).returncode == 0
    assert not (tmp_path / ".harness/log").exists()


@pytest.mark.parametrize("line", [
    'describe.skip("x", () => {})', 'it.only("x", () => {})', "xit('x')",
    "@pytest.mark.skip", "#[ignore]", "[Ignore]", "t.Skip()",
])
def test_a_disabled_or_exclusive_test_is_handed_back(tmp_path, line):
    p = write(tmp_path, "tests/a.spec.js", line + "\n")
    r = run("check-conventions.sh", p, tmp_path)
    assert r.returncode == 2
    assert "disabled or exclusive test" in r.stderr


def test_skip_outside_a_test_file_is_not_a_finding(tmp_path):
    """`.skip(` is ordinary vocabulary in production code; only tests are checked."""
    p = write(tmp_path, "src/pager.js", "rows.skip(10)\n")
    assert run("check-conventions.sh", p, tmp_path).returncode == 0


@pytest.mark.parametrize("rel", ["docs/notes.md", "data.json", "config.yaml"])
def test_prose_and_data_files_are_out_of_scope(tmp_path, rel):
    p = write(tmp_path, rel, "TODO: write this\n")
    assert run("check-conventions.sh", p, tmp_path).returncode == 0


def test_compiled_artifacts_are_out_of_scope(tmp_path):
    p = write(tmp_path, ".claude/agents/qa.md", "TODO: x\n")
    assert run("check-conventions.sh", p, tmp_path).returncode == 0


def test_a_file_outside_the_project_is_ignored(tmp_path, tmp_path_factory):
    other = tmp_path_factory.mktemp("elsewhere")
    p = other / "a.js"
    p.write_text("// TODO: later\n")
    assert run("check-conventions.sh", p, tmp_path).returncode == 0


def test_a_deleted_or_missing_file_does_not_crash_the_hook(tmp_path):
    assert run("check-conventions.sh", tmp_path / "gone.js", tmp_path).returncode == 0


def test_malformed_hook_input_is_survivable():
    r = subprocess.run(["bash", str(HOOKS / "check-conventions.sh")], input="not json",
                       capture_output=True, text=True)
    assert r.returncode == 0


def test_a_generated_file_is_too_big_to_be_agent_written(tmp_path):
    p = write(tmp_path, "src/bundle.js", "// TODO: later\n" * 6000)
    assert run("check-conventions.sh", p, tmp_path).returncode == 0


# ---------------------------------------------------------------- stop-test-gate

def stop_gate(tmp_path, test_fast_line, cmd_ran_marker=None):
    (tmp_path / "harness.yaml").write_text(
        "commands:\n" + test_fast_line + "\n\nsecurity:\n  test_fast: \"never me\"\n")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "dirty.txt").write_text("x")     # the gate only fires on a dirty tree
    return subprocess.run(["bash", str(HOOKS / "stop-test-gate.sh")],
                          input=json.dumps({}), capture_output=True, text=True,
                          env={"PATH": "/usr/bin:/bin:/usr/local/bin",
                               "CLAUDE_PROJECT_DIR": str(tmp_path)})


def test_the_gate_blocks_when_fast_tests_fail(tmp_path):
    r = stop_gate(tmp_path, '  test_fast: "exit 1"')
    assert r.returncode == 2
    assert "fast tests are FAILING" in r.stderr


def test_the_gate_lets_a_green_tree_finish(tmp_path):
    assert stop_gate(tmp_path, '  test_fast: "true"').returncode == 0
    assert log_lines(tmp_path) == []


@pytest.mark.parametrize("line", ['  test_fast: "exit 1"', "  test_fast: 'exit 1'",
                                  "  test_fast: exit 1"])
def test_the_gate_reads_the_command_however_it_was_quoted(tmp_path, line):
    """A hand-edit that unquotes the value must not silently turn the gate off."""
    assert stop_gate(tmp_path, line).returncode == 2


def test_the_gate_stays_out_of_the_way_before_the_commands_are_configured(tmp_path):
    assert stop_gate(tmp_path, '  test_fast: "echo TODO: test_fast"').returncode == 0


def test_the_gate_does_not_loop_on_itself(tmp_path):
    (tmp_path / "harness.yaml").write_text('commands:\n  test_fast: "exit 1"\n')
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "dirty.txt").write_text("x")
    r = subprocess.run(["bash", str(HOOKS / "stop-test-gate.sh")],
                       input=json.dumps({"stop_hook_active": True}),
                       capture_output=True, text=True,
                       env={"PATH": "/usr/bin:/bin:/usr/local/bin",
                            "CLAUDE_PROJECT_DIR": str(tmp_path)})
    assert r.returncode == 0


# ---------------------------------------------------------------- sensor log

def log_lines(project_dir, name="sensors.jsonl"):
    p = project_dir / ".harness/log" / name
    return [json.loads(line) for line in p.read_text().splitlines()] if p.exists() else []


def on_branch(project_dir, branch):
    subprocess.run(["git", "init", "-q", "-b", branch, str(project_dir)], check=True)


def test_a_blocked_edit_is_logged_with_its_rule_and_file(tmp_path):
    on_branch(tmp_path, "123-expired-card")
    assert run("protect-compiled.sh", tmp_path / ".claude/agents/qa.md", tmp_path).returncode == 2
    [line] = log_lines(tmp_path)
    assert {k: line[k] for k in ("item", "hook", "rule", "file")} == {
        "item": "123", "hook": "protect-compiled", "rule": "compiled-artifact",
        "file": ".claude/agents/qa.md"}
    assert line["ts"].startswith("20")


def test_a_raw_drawio_block_is_logged_under_its_own_rule(tmp_path):
    run("protect-compiled.sh", tmp_path / "docs/c4.drawio", tmp_path)
    assert [line["rule"] for line in log_lines(tmp_path)] == ["raw-drawio"]


@pytest.mark.parametrize("branch, item", [("AB45-login", "45"), ("refactor/4249-x", "4249"),
                                          ("main", None), ("feature-123", None),
                                          ("release/v2", None)])
def test_the_item_comes_from_the_branch_name_or_is_left_empty(tmp_path, branch, item):
    on_branch(tmp_path, branch)
    run("protect-compiled.sh", tmp_path / "CLAUDE.md", tmp_path)
    assert log_lines(tmp_path)[0]["item"] == item


def worktree(tmp_path, where, branch="123-x"):
    """A main checkout plus one worktree of it: `inside` is Claude Code's own layout
    (.claude/worktrees/<name>), `beside` a sibling directory."""
    main = tmp_path / "main"
    on_branch(main, "main")
    subprocess.run(["git", "-C", str(main), "-c", "user.name=t", "-c", "user.email=t@t",
                    "-c", "commit.gpgsign=false", "commit", "-q", "--allow-empty", "-m", "init"],
                   check=True)
    wt = main / ".claude/worktrees" / branch if where == "inside" else tmp_path / "wt"
    subprocess.run(["git", "-C", str(main), "worktree", "add", "-q", "-b", branch, str(wt)],
                   check=True)
    return main, wt


def test_a_session_in_a_worktree_logs_against_the_worktree_branch(tmp_path):
    """CLAUDE_PROJECT_DIR stays on the main checkout; the payload `cwd` is where the
    session works. The log stays in the main checkout: one log per repo."""
    main, wt = worktree(tmp_path, "beside")
    r = run("protect-compiled.sh", wt / "docs/c4.drawio", main, {"cwd": str(wt)})
    assert r.returncode == 2
    assert [line["item"] for line in log_lines(main)] == ["123"]
    assert not (wt / ".harness").exists()


def test_an_allowed_edit_leaves_no_log_behind(tmp_path):
    run("protect-compiled.sh", tmp_path / "src/app.py", tmp_path)
    assert not (tmp_path / ".harness").exists()


def test_each_convention_that_fired_is_logged_once(tmp_path):
    f = tmp_path / "tests/test_a.py"
    f.parent.mkdir()
    f.write_text("x = 1  # TODO later\n# TODO again\n@pytest.mark.skip\ndef test_x(): pass\n")
    assert run("check-conventions.sh", f, tmp_path).returncode == 2
    assert sorted((line["rule"], line["file"]) for line in log_lines(tmp_path)) == [
        ("disabled-test", "tests/test_a.py"), ("todo-without-item", "tests/test_a.py")]


def test_a_red_stop_gate_is_logged(tmp_path):
    assert stop_gate(tmp_path, '  test_fast: "exit 1"').returncode == 2
    [line] = log_lines(tmp_path)
    assert (line["hook"], line["rule"], line["file"]) == ("stop-test-gate", "test-fast-red", None)


def test_a_log_that_cannot_be_written_does_not_change_the_verdict(tmp_path):
    (tmp_path / ".harness").write_text("a file where the log directory should be")
    r = run("protect-compiled.sh", tmp_path / "CLAUDE.md", tmp_path)
    assert r.returncode == 2 and "compiled artifact" in r.stderr


# ---------------------------------------------------------------- session log

def assistant(msg_id, branch=None, **usage):
    entry = {"type": "assistant", "message": {"id": msg_id, "usage": usage}}
    if branch is not None:
        entry["gitBranch"] = branch
    return json.dumps(entry)


def end_session(project_dir, transcript, session_id="s1", cwd=None):
    payload = {"session_id": session_id, "transcript_path": str(transcript), "reason": "other"}
    if cwd is not None:
        payload["cwd"] = str(cwd)
    return subprocess.run(["bash", str(HOOKS / "session-log.sh")],
                          input=json.dumps(payload),
                          capture_output=True, text=True,
                          env={"PATH": "/usr/bin:/bin:/usr/local/bin",
                               "CLAUDE_PROJECT_DIR": str(project_dir)})


def test_a_session_logs_its_tokens_once_per_response_subagents_included(tmp_path):
    on_branch(tmp_path, "9-retro")
    transcript = tmp_path / "t/s1.jsonl"
    (transcript.parent / "s1/subagents").mkdir(parents=True)
    # one response is written as several entries repeating the same usage block
    transcript.write_text("\n".join([
        assistant("m1", input_tokens=10, output_tokens=5, cache_read_input_tokens=100),
        assistant("m1", input_tokens=10, output_tokens=5, cache_read_input_tokens=100),
        json.dumps({"type": "user", "message": {"content": "hi"}}),
        "not json",
    ]) + "\n")
    (transcript.parent / "s1/subagents/agent-x.jsonl").write_text(
        assistant("m2", input_tokens=1, output_tokens=2, cache_creation_input_tokens=30) + "\n")
    assert end_session(tmp_path, transcript).returncode == 0
    [line] = log_lines(tmp_path, "sessions.jsonl")
    assert (line["item"], line["session"]) == ("9", "s1")
    assert line["tokens"] == {"input": 11, "cache_write": 30, "cache_read": 100, "output": 7}


def test_session_tokens_are_split_by_the_branch_each_response_was_written_on(tmp_path):
    """A session that moves between items, or into a worktree, spends on each of them.
    A response with no parseable branch goes to the branch of the payload `cwd`."""
    on_branch(tmp_path, "main")
    wt = tmp_path / "wt"
    on_branch(wt, "AB7-fallback")
    transcript = tmp_path / "t/s1.jsonl"
    transcript.parent.mkdir()
    transcript.write_text("\n".join([
        assistant("m1", "123-expired-card", input_tokens=10, output_tokens=1),
        assistant("m1", "123-expired-card", input_tokens=10, output_tokens=1),
        assistant("m2", "refactor/4249-x", input_tokens=3),
        assistant("m3", "123-expired-card", cache_read_input_tokens=50),
        assistant("m4", input_tokens=2),
        assistant("m5", "main", output_tokens=4),
    ]) + "\n")
    assert end_session(tmp_path, transcript, cwd=wt).returncode == 0
    lines = log_lines(tmp_path, "sessions.jsonl")
    assert {line["item"]: line["tokens"] for line in lines} == {
        "123": {"input": 10, "cache_write": 0, "cache_read": 50, "output": 1},
        "4249": {"input": 3, "cache_write": 0, "cache_read": 0, "output": 0},
        "7": {"input": 2, "cache_write": 0, "cache_read": 0, "output": 0},
        None: {"input": 0, "cache_write": 0, "cache_read": 0, "output": 4},
    }
    assert len(lines) == 4 and {line["session"] for line in lines} == {"s1"}


def test_a_missing_transcript_logs_nothing_and_never_fails(tmp_path):
    assert end_session(tmp_path, tmp_path / "nowhere.jsonl").returncode == 0
    assert log_lines(tmp_path, "sessions.jsonl") == []


def test_malformed_session_end_input_is_survivable(tmp_path):
    r = subprocess.run(["bash", str(HOOKS / "session-log.sh")], input="garbage",
                       capture_output=True, text=True,
                       env={"PATH": "/usr/bin:/bin", "CLAUDE_PROJECT_DIR": str(tmp_path)})
    assert r.returncode == 0


def test_importing_hooklib_leaves_no_pycache_in_the_hooks_dir(tmp_path):
    """Every installed repo ships its own copy of core/hooks/. If importing hooklib wrote
    __pycache__ there, every session-log.sh or budget-guard.sh run would dirty that tree —
    defeating stop-test-gate's clean-tree shortcut."""
    hooks_dir = tmp_path / "hooks"
    hooks_dir.mkdir()
    for name in ("session-log.sh", "budget-guard.sh", "hooklib.py", "sensor-log.sh"):
        shutil.copy(HOOKS / name, hooks_dir / name)
    # A plain CPython writes __pycache__ next to an imported module by default (some
    # macOS installs of /usr/bin/python3 redirect it elsewhere, which would hide the bug
    # this test guards against): put the interpreter running this test suite on PATH
    # ahead of the system one, so the hook actually exercises that default behavior.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "python3").symlink_to(sys.executable)
    project_dir = tmp_path / "repo"
    on_branch(project_dir, "7-card")
    transcript = project_dir / "t/s1.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text(assistant("m1", input_tokens=1) + "\n")
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin:/usr/local/bin",
           "CLAUDE_PROJECT_DIR": str(project_dir)}
    subprocess.run(["bash", str(hooks_dir / "session-log.sh")],
                   input=json.dumps({"session_id": "s1", "transcript_path": str(transcript)}),
                   capture_output=True, text=True, env=env)
    subprocess.run(["bash", str(hooks_dir / "budget-guard.sh")],
                   input=json.dumps({"session_id": "now", "cwd": str(project_dir),
                                     "transcript_path": str(transcript), "tool_name": "Bash",
                                     "tool_input": {"command": "ls"}}),
                   capture_output=True, text=True, env=env)
    assert not (hooks_dir / "__pycache__").exists()


# ---------------------------------------------------------------- worktrees

# CLAUDE_PROJECT_DIR stays on the main checkout while a session edits files in a worktree.
# Judging paths against it made both guards wave everything in a worktree through.

@pytest.mark.parametrize("where", ["inside", "beside"])
def test_a_compiled_artifact_in_a_worktree_is_protected_too(tmp_path, where):
    main, wt = worktree(tmp_path, where)
    r = run("protect-compiled.sh", wt / ".claude/agents/qa.md", main, {"cwd": str(wt)})
    assert r.returncode == 2 and "harness update" in r.stderr
    assert [(line["rule"], line["file"]) for line in log_lines(main)] == [
        ("compiled-artifact", ".claude/agents/qa.md")]


@pytest.mark.parametrize("where", ["inside", "beside"])
def test_conventions_are_checked_in_a_worktree_too(tmp_path, where):
    main, wt = worktree(tmp_path, where)
    p = write(wt, "src/a.js", "// TODO: later\n")
    r = run("check-conventions.sh", p, main, {"cwd": str(wt)})
    assert r.returncode == 2
    assert [(line["rule"], line["file"]) for line in log_lines(main)] == [
        ("todo-without-item", "src/a.js")]


def test_a_new_file_in_a_directory_not_created_yet_keeps_its_whole_path(tmp_path):
    main, wt = worktree(tmp_path, "inside")
    target = wt / ".claude/skills/harness-new/SKILL.md"
    assert run("protect-compiled.sh", target, main, {"cwd": str(wt)}).returncode == 2
    assert log_lines(main)[0]["file"] == ".claude/skills/harness-new/SKILL.md"


def test_another_repository_is_not_ours_to_judge(tmp_path):
    main, _ = worktree(tmp_path, "inside")
    other = tmp_path / "other"
    on_branch(other, "main")
    p = write(other, "src/a.js", "// TODO: later\n")
    assert run("check-conventions.sh", p, main).returncode == 0
    assert run("protect-compiled.sh", other / ".claude/agents/qa.md", main).returncode == 0


# ---------------------------------------------------------------- no progress

def fire_protect(tmp_path, session="s1"):
    return run("protect-compiled.sh", tmp_path / "CLAUDE.md", tmp_path, {"session_id": session})


def test_the_third_identical_finding_in_a_session_asks_the_agent_to_stop(tmp_path):
    first, second, third = (fire_protect(tmp_path) for _ in range(3))
    assert all(r.returncode == 2 for r in (first, second, third))
    assert "Stop retrying" not in first.stderr + second.stderr
    assert "attempt 3" in third.stderr and "Stop retrying" in third.stderr
    rules = [line["rule"] for line in log_lines(tmp_path)]
    assert rules == ["compiled-artifact"] * 3 + ["no-progress"]
    assert {line["session"] for line in log_lines(tmp_path)} == {"s1"}


def test_findings_from_another_session_or_file_do_not_add_up(tmp_path):
    fire_protect(tmp_path, "s1")
    fire_protect(tmp_path, "s1")
    assert "Stop retrying" not in fire_protect(tmp_path, "s2").stderr
    other = run("protect-compiled.sh", tmp_path / ".claude/agents/qa.md", tmp_path,
                {"session_id": "s1"})
    assert "Stop retrying" not in other.stderr


def test_without_a_session_id_nothing_is_counted(tmp_path):
    for _ in range(3):
        r = run("protect-compiled.sh", tmp_path / "CLAUDE.md", tmp_path)
    assert "Stop retrying" not in r.stderr
    assert "no-progress" not in [line["rule"] for line in log_lines(tmp_path)]


def test_a_convention_that_keeps_coming_back_asks_the_agent_to_stop(tmp_path):
    p = write(tmp_path, "src/a.js", "// TODO: later\n")
    runs = [run("check-conventions.sh", p, tmp_path, {"session_id": "s1"}) for _ in range(3)]
    assert "Stop retrying" in runs[2].stderr and "Stop retrying" not in runs[1].stderr


# ---------------------------------------------------------------- budget guard

def budget_repo(tmp_path, items=5, median=100.0, age_days=0, earlier=0, running=0,
                branch="7-card"):
    """A repo on an item branch, a retro summary, an earlier session and a running one."""
    from datetime import datetime, timedelta, timezone
    on_branch(tmp_path, branch)
    log = tmp_path / ".harness/log"
    log.mkdir(parents=True)
    computed = datetime.now(timezone.utc) - timedelta(days=age_days)
    (log / "retro.json").write_text(json.dumps({
        "computed_at": computed.isoformat(timespec="seconds"), "median_cost_units": median,
        "outlier_factor": 3, "cost_weights": {"input": 1.0, "cache_write": 1.25,
                                              "cache_read": 0.1, "output": 5.0},
        "items": [{"item": str(i), "cost_units": median} for i in range(items)]}))
    (log / "sessions.jsonl").write_text(json.dumps(
        {"ts": "2026-09-10T10:00:00+00:00", "item": "7", "session": "old",
         "tokens": {"input": earlier, "cache_write": 0, "cache_read": 0, "output": 0}}) + "\n")
    transcript = tmp_path / "t/now.jsonl"
    transcript.parent.mkdir()
    transcript.write_text(assistant("m1", input_tokens=running) + "\n")
    return transcript


def guard(tmp_path, transcript, command="ls"):
    return subprocess.run(["bash", str(HOOKS / "budget-guard.sh")],
                          input=json.dumps({"session_id": "now", "cwd": str(tmp_path),
                                            "transcript_path": str(transcript),
                                            "tool_name": "Bash",
                                            "tool_input": {"command": command}}),
                          capture_output=True, text=True,
                          env={"PATH": "/usr/bin:/bin:/usr/local/bin",
                               "CLAUDE_PROJECT_DIR": str(tmp_path)})


def test_under_the_ceiling_the_tool_call_goes_through(tmp_path):
    assert guard(tmp_path, budget_repo(tmp_path, earlier=100, running=150)).returncode == 0


def test_over_the_ceiling_the_tool_call_is_denied_and_logged(tmp_path):
    r = guard(tmp_path, budget_repo(tmp_path, earlier=200, running=150))    # 350 > 3 × 100
    assert r.returncode == 2 and "item #7" in r.stderr and "comment on the item" in r.stderr
    assert [(line["rule"], line["item"], line["session"]) for line in log_lines(tmp_path)] == [
        ("budget-exceeded", "7", "now")]


def test_commenting_on_the_item_is_still_allowed_over_budget(tmp_path):
    t = budget_repo(tmp_path, earlier=200, running=150)
    assert guard(tmp_path, t, 'gh issue comment 7 --body "stopping: over budget"').returncode == 0


def test_a_comment_chained_to_another_command_is_still_denied(tmp_path):
    t = budget_repo(tmp_path, earlier=200, running=150)
    assert guard(tmp_path, t, "gh issue comment 7 --body x && ls").returncode == 2


@pytest.mark.parametrize("kwargs", [{"items": 4}, {"age_days": 15}, {"median": 0.0},
                                    {"branch": "main"}])
def test_no_trustworthy_history_or_no_item_means_no_ceiling(tmp_path, kwargs):
    t = budget_repo(tmp_path, **{"earlier": 5000, "running": 5000, **kwargs})
    assert guard(tmp_path, t).returncode == 0


def test_the_running_session_is_read_incrementally(tmp_path):
    t = budget_repo(tmp_path, earlier=0, running=100)
    assert guard(tmp_path, t).returncode == 0
    with t.open("a") as f:                                  # the session keeps spending
        f.write(assistant("m1", input_tokens=100) + "\n")   # same response: counted once
        f.write(assistant("m2", input_tokens=250) + "\n")
    assert guard(tmp_path, t).returncode == 2               # 100 + 250 > 300
    assert (tmp_path / ".harness/log/.budget-now.json").exists()
