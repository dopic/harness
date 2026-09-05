"""Command resolution and the propagation of a changed command into the files that
carry copies of it. Every function here decides what actually runs at a commit or in
CI, and every one of them fails silently: the wrong string still looks like a command."""
import json

import pytest

from harness_cli import (
    add_segment,
    drop_segment,
    propagation_files,
    recorded_commands,
    render_commands,
    resolve_commands,
    set_command,
    set_yaml_path,
    swap_command,
    swap_in_yaml,
)


def test_single_stack_uses_its_defaults(tmp_path):
    assert resolve_commands(tmp_path, ["rust"], detect=False)["lint"] == \
        "cargo clippy --all-targets -- -D warnings"


def test_multi_stack_chains_in_declaration_order(tmp_path):
    got = resolve_commands(tmp_path, ["python", "rust"], detect=False)["test_fast"]
    assert got == "pytest -q && cargo test"


def test_identical_commands_are_not_chained_twice(tmp_path):
    """Two stacks whose default happens to coincide must not produce `x && x`."""
    got = resolve_commands(tmp_path, ["javascript", "javascript"], detect=False)["lint"]
    assert got == "yarn lint"


def test_unknown_stack_yields_a_loud_placeholder(tmp_path):
    assert resolve_commands(tmp_path, ["cobol"], detect=False)["build"] == "echo TODO: build"


def test_detection_prefers_the_repo_over_the_default(tmp_path):
    (tmp_path / "package.json").write_text(json.dumps({"scripts": {"lint": "eslint ."}}))
    (tmp_path / "pnpm-lock.yaml").write_text("")
    assert resolve_commands(tmp_path, ["javascript"])["lint"] == "pnpm lint"


def test_render_commands_quotes_values_that_would_break_yaml(tmp_path):
    out = render_commands({"lint": 'sh -c "a && b"', "format": "x",
                           "test_fast": "y", "build": "z"})
    assert '  lint: "sh -c \\"a && b\\""\n' in out


# ---------------------------------------------------------------- chain surgery

@pytest.mark.parametrize("chain,seg,expected", [
    ("a && b && c", "b", "a && c"),          # middle
    ("a && b", "a", "b"),                    # first of several
    ("a && b", "b", "a"),                    # last of several
    ("a", "a", ""),                          # the only link
])
def test_drop_segment_takes_its_separator_with_it(chain, seg, expected):
    out, hit = drop_segment(chain, seg)
    assert (out, hit) == (expected, True)


def test_drop_segment_reports_a_miss_instead_of_mangling():
    out, hit = drop_segment("yarn lint && yarn other", "yarn lin")
    assert (out, hit) == ("yarn lint && yarn other", False)


def test_drop_segment_does_not_match_a_longer_command():
    """`npm test` must not be found inside `npm test:integration`."""
    out, hit = drop_segment("npm test:integration", "npm test")
    assert hit is False


def test_add_segment_replaces_a_placeholder_rather_than_chaining_it():
    assert add_segment("echo TODO: lint", "cargo clippy") == "cargo clippy"


def test_add_segment_is_idempotent():
    assert add_segment("a && b", "b") == "a && b"


# ---------------------------------------------------------------- harness.yaml edits

CFG = '''commands:
  lint: "old lint"      # keep this comment
  format: "old format"

security:
  lint: "not this one"
'''


def test_set_command_stays_inside_the_commands_block():
    out = set_command(CFG, "lint", "new lint")
    assert '  lint: "new lint"      # keep this comment' in out
    assert '  lint: "not this one"' in out


def test_set_command_on_a_missing_key_changes_nothing():
    assert set_command(CFG, "build", "x") == CFG


# ---------------------------------------------------------------- yaml copies

LEFTHOOK = '''pre-commit:
  parallel: true
  commands:
    lint:
      glob: "*.ts"
      run: "old"
'''


def test_set_yaml_path_touches_only_its_own_line():
    out, ok = set_yaml_path(LEFTHOOK, ["pre-commit", "commands", "lint", "run"], "new")
    assert ok
    assert '      run: "new"' in out
    assert '      glob: "*.ts"' in out and "  parallel: true" in out


def test_set_yaml_path_reports_a_path_that_is_not_there():
    _, ok = set_yaml_path(LEFTHOOK, ["pre-push", "commands", "x", "run"], "new")
    assert ok is False


def test_swap_command_respects_command_boundaries():
    text = "run: npm test\nrun: npm test:integration\n"
    out, n = swap_command(text, "npm test", "npm run test")
    assert n == 1
    assert "npm test:integration" in out


def test_swap_in_yaml_requotes_when_the_new_command_carries_quotes():
    text = 'steps:\n  - run: "npm test"\n'
    out, n, err = swap_in_yaml(text, "npm test", 'sh -c "npm test"')
    assert n == 1 and err == ""
    assert not err
    import yaml
    assert yaml.safe_load(out)["steps"][0]["run"] == 'sh -c "npm test"'


def test_swap_in_yaml_refuses_a_swap_that_would_break_the_host_file():
    text = 'steps:\n  - run: npm test\n'
    out, n, err = swap_in_yaml(text, "npm test", 'a: "b" : c')
    assert (out, n) == (text, 0)
    assert err


def test_recorded_commands_includes_the_suite_commands():
    cfg = {"commands": {"lint": "a"},
           "test-suites": [{"name": "smoke", "command": "b"}, {"name": "x"}]}
    assert recorded_commands(cfg) == {"lint": "a", "test-suites.smoke": "b"}


def test_propagation_files_picks_up_github_workflows(tmp_path):
    (tmp_path / ".github/workflows").mkdir(parents=True)
    (tmp_path / ".github/workflows/ci.yml").write_text("x")
    (tmp_path / "lefthook.yml").write_text("x")
    names = {p.name for p in propagation_files(tmp_path)}
    assert names == {"ci.yml", "lefthook.yml"}
