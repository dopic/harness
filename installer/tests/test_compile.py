"""What `harness install` puts on disk. These cover the two co-owned files — the ones
harness shares with the repo — plus the pruning that keeps a stale agent or skill from
outliving the config that produced it."""
import json

import pytest
import yaml

import harness_cli
from harness_cli import (
    HOOK_DIR,
    compile_claude_code,
    ensure_gitignored,
    hook_command,
    merge_settings,
    prune_orphans,
    scalar,
    split_frontmatter,
    wanted_hooks,
)

CORE = None   # resolved by the fixture below


def harness_entry(script):
    return {"hooks": [{"type": "command", "command": hook_command(script)}]}


# ---------------------------------------------------------------- settings.json

def test_repo_owned_keys_and_hooks_survive_a_merge():
    existing = {
        "permissions": {"allow": ["Bash(yarn test)"]},
        "hooks": {"PreToolUse": [{"matcher": "Bash",
                                  "hooks": [{"type": "command", "command": "echo mine"}]}]},
    }
    out = merge_settings(existing, {"PreToolUse": [harness_entry("protect-compiled.sh")]})
    assert out["permissions"] == {"allow": ["Bash(yarn test)"]}
    cmds = [h["command"] for e in out["hooks"]["PreToolUse"] for h in e["hooks"]]
    assert "echo mine" in cmds
    assert sum(HOOK_DIR in c for c in cmds) == 1


def test_merging_twice_is_idempotent():
    once = merge_settings({}, {"PreToolUse": [harness_entry("protect-compiled.sh")]})
    twice = merge_settings(once, {"PreToolUse": [harness_entry("protect-compiled.sh")]})
    assert once == twice


def test_a_disabled_hook_is_actually_removed():
    existing = merge_settings({}, {"PostToolUse": [harness_entry("check-conventions.sh")]})
    out = merge_settings(existing, {})
    assert "hooks" not in out          # nothing left, so no empty event dangling


def test_an_event_the_repo_also_uses_keeps_its_own_entries():
    existing = merge_settings(
        {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo mine"}]}]}},
        {"Stop": [harness_entry("stop-test-gate.sh")]})
    out = merge_settings(existing, {})
    assert [h["command"] for e in out["hooks"]["Stop"] for h in e["hooks"]] == ["echo mine"]


def test_event_order_is_stable_across_runs():
    """settings.json lands in a commit; key order that follows set iteration would put
    it in every diff."""
    hooks = {e: [harness_entry(s)] for _k, _d, e, s, _m in harness_cli.HOOK_SPECS}
    renders = {json.dumps(merge_settings({}, hooks)) for _ in range(5)}
    assert len(renders) == 1


def test_wanted_hooks_honours_the_defaults_and_the_config():
    on = {s for _e, s, _m in wanted_hooks({})}
    assert "check-conventions.sh" in on and "stop-test-gate.sh" not in on
    off = {s for _e, s, _m in wanted_hooks({"check_conventions": False,
                                            "stop_test_gate": True})}
    assert "check-conventions.sh" not in off and "stop-test-gate.sh" in off


# ---------------------------------------------------------------- pruning

def test_prune_removes_an_orphan_and_its_empty_directory(tmp_path):
    ghost = tmp_path / ".claude/skills/harness-ghost/SKILL.md"
    ghost.parent.mkdir(parents=True)
    ghost.write_text("x")
    kept = tmp_path / ".claude/agents/qa.md"
    kept.parent.mkdir(parents=True)
    kept.write_text("y")
    gone = prune_orphans(tmp_path, {".claude/skills/harness-ghost/SKILL.md": "h",
                                    ".claude/agents/qa.md": "h"}, [kept])
    assert gone == [".claude/skills/harness-ghost/SKILL.md"]
    assert not (tmp_path / ".claude/skills/harness-ghost").exists()
    assert kept.exists()


def test_prune_never_deletes_the_co_owned_settings_file(tmp_path):
    """Older manifests recorded settings.json as compile output. Upgrading must not take
    the repo's own hooks and permissions with it."""
    s = tmp_path / ".claude/settings.json"
    s.parent.mkdir(parents=True)
    s.write_text("{}")
    assert prune_orphans(tmp_path, {".claude/settings.json": "h"}, []) == []
    assert s.exists()


def test_prune_leaves_files_outside_the_compiled_roots(tmp_path):
    lh = tmp_path / "lefthook.yml"
    lh.write_text("x")
    assert prune_orphans(tmp_path, {"lefthook.yml": "h"}, []) == []
    assert lh.exists()


# ---------------------------------------------------------------- frontmatter

@pytest.mark.parametrize("value", [
    "Comment-only review protocol: severities and escalation.",
    'A "quoted" thing — with an em dash.',
    "ends with a colon:",
])
def test_a_prose_description_survives_the_round_trip(value):
    meta, _ = split_frontmatter(f"---\nname: x\ndescription: {scalar(value)}\n---\nbody\n")
    assert meta["description"] == value


# ---------------------------------------------------------------- full compile

@pytest.fixture
def compiled(tmp_path, request):
    root = harness_cli.Path(__file__).resolve().parent.parent.parent
    cfg = {"provider": {"kind": "github", "organization": "me", "repository": "r"},
           "stacks": ["python"], "commands": {"lint": "ruff check ."}}
    files, _report = compile_claude_code(root, tmp_path, cfg)
    return tmp_path, files


def test_every_rule_compiles_to_a_matchable_skill(compiled):
    repo, _ = compiled
    skills = sorted((repo / ".claude/skills").glob("harness-*/SKILL.md"))
    assert len(skills) == 8, "one skill per core rule"
    for s in skills:
        meta, body = split_frontmatter(s.read_text())
        assert meta["name"] == s.parent.name
        assert len(meta["description"]) > 40, f"{s.parent.name} has no usable description"
        assert body.strip()


def test_agents_point_at_the_skill_files_they_must_obey(compiled):
    repo, _ = compiled
    text = (repo / ".claude/agents/code-reviewer.md").read_text()
    assert ".claude/skills/harness-review/SKILL.md" in text


def test_the_rules_are_not_also_copied_somewhere_else(compiled):
    """One owner per definition: a second copy would drift from the skill."""
    repo, _ = compiled
    assert not (repo / ".claude/harness/rules").exists()


def test_a_matching_override_is_appended_into_the_skill(compiled):
    repo, _ = compiled
    ovr = repo / ".harness/overrides/rules/qa.md"
    ovr.parent.mkdir(parents=True, exist_ok=True)
    ovr.write_text("- repo-specific qa policy\n")
    root = harness_cli.Path(__file__).resolve().parent.parent.parent
    compile_claude_code(root, repo, {"provider": {"kind": "github"}, "stacks": ["python"]})
    text = (repo / ".claude/skills/harness-qa/SKILL.md").read_text()
    assert "repo-specific qa policy" in text
    assert text.index("Repo overrides") > text.index("# QA rules")


def test_settings_json_is_not_recorded_as_a_compiled_artifact(compiled):
    """It is co-owned, so hashing it would report every repo-added permission as drift."""
    repo, files = compiled
    assert (repo / ".claude/settings.json").exists()
    assert repo / ".claude/settings.json" not in files


def test_every_compiled_agent_and_command_has_parseable_frontmatter(compiled):
    repo, _ = compiled
    for p in list((repo / ".claude/agents").glob("*.md")) + \
             list((repo / ".claude/commands").glob("*.md")):
        head = p.read_text().split("---")[1]
        assert yaml.safe_load(head)["description"]


def test_the_session_log_hook_gets_room_to_read_long_transcripts(compiled):
    repo, _ = compiled
    settings = json.loads((repo / ".claude/settings.json").read_text())
    [entry] = settings["hooks"]["SessionEnd"]
    assert entry["hooks"][0]["command"].endswith("session-log.sh")
    assert entry["hooks"][0]["timeout"] == 10


def test_install_keeps_the_local_log_out_of_git(compiled):
    repo, _ = compiled
    assert ".harness/log/" in (repo / ".gitignore").read_text().splitlines()


@pytest.mark.parametrize("before, after", [
    ("", ".harness/log/\n"),
    ("node_modules/", "node_modules/\n.harness/log/\n"),
    ("dist/\n", "dist/\n.harness/log/\n"),
    ("dist/\n.harness/log/\n", "dist/\n.harness/log/\n"),
])
def test_the_gitignore_line_is_added_once_and_the_rest_is_left_alone(tmp_path, before, after):
    if before:
        (tmp_path / ".gitignore").write_text(before)
    ensure_gitignored(tmp_path, ".harness/log/")
    assert (tmp_path / ".gitignore").read_text() == after


def test_the_hooks_python_library_is_compiled_next_to_the_scripts(compiled):
    repo, files = compiled
    lib = repo / ".claude/harness/hooks/hooklib.py"
    assert lib in files and "def item_from_branch" in lib.read_text()
