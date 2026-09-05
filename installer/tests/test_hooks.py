"""The hooks are the only layer an agent cannot talk its way out of, so they are the
layer where a silent no-op costs the most: a guard that exits 0 on everything looks
exactly like a guard that works."""
import json
import subprocess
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
