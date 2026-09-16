"""Everything a compiled harness loads on every turn — CLAUDE.md, the agent a dispatch
opens, the descriptions matched against each prompt — is context the actual work no
longer gets. Growth is allowed; growth nobody decided is not. The ceilings below are
the size when this test landed plus ~10%. Raising one is a change of its own, reviewed
on its own, never a side effect of the commit that needed the room."""
from pathlib import Path

from harness_cli import compile_claude_code, split_frontmatter


def over_budget(sizes, budget):
    return [f"{key}: {size} chars ({what}) exceeds the {budget[key]} ceiling"
            for key, (size, what) in sizes.items() if size > budget[key]]


def test_a_breach_names_the_artifact_its_size_and_the_ceiling():
    sizes = {"CLAUDE.md": (2100, "CLAUDE.md"), "agent": (100, "qa.md")}
    budget = {"CLAUDE.md": 2000, "agent": 3200}
    assert over_budget(sizes, budget) == [
        "CLAUDE.md: 2100 chars (CLAUDE.md) exceeds the 2000 ceiling"]


def test_within_budget_there_is_nothing_to_report():
    assert over_budget({"agent": (3200, "qa.md")}, {"agent": 3200}) == []


ROOT = Path(__file__).resolve().parent.parent.parent

# Characters, not tokens: stable across tokenizers and needs no dependency.
BUDGET = {
    "CLAUDE.md": 2000,       # loaded on every turn
    "agent": 3200,           # the largest agent file: what one dispatch opens
    "descriptions": 2300,    # every skill + command description, matched on every turn
    "agent descriptions": 2750,  # every subagent description: in the main session, every turn
}

# Every stack, so the largest engineer-<stack> agent is the one measured.
FULL_CONFIG = {"provider": {"kind": "github", "organization": "me", "repository": "r"},
               "stacks": sorted(p.stem for p in (ROOT / "core/stacks").glob("*.md")),
               "commands": {"lint": "x"}}


def measure(repo):
    agent_texts = {p: p.read_text()
                   for p in (repo / ".claude/agents").glob("*.md")}
    agents = {p.name: len(text) for p, text in agent_texts.items()}
    largest = max(agents, key=agents.get)
    agent_descriptions = sum(len(split_frontmatter(text)[0]["description"])
                             for text in agent_texts.values())
    described = sorted((repo / ".claude/skills").glob("harness-*/SKILL.md")) \
        + sorted((repo / ".claude/commands").glob("*.md"))
    descriptions = sum(len(split_frontmatter(p.read_text())[0]["description"])
                       for p in described)
    return {
        "CLAUDE.md": (len((repo / "CLAUDE.md").read_text()), "CLAUDE.md"),
        "agent": (agents[largest], largest),
        "descriptions": (descriptions, f"{len(described)} skills and commands"),
        "agent descriptions": (agent_descriptions, f"{len(agent_texts)} agents"),
    }


def test_the_compiled_context_stays_within_its_budget(tmp_path):
    compile_claude_code(ROOT, tmp_path, FULL_CONFIG)
    sizes = measure(tmp_path)
    assert sizes.keys() == BUDGET.keys()
    breaches = over_budget(sizes, BUDGET)
    assert not breaches, (
        "the always-loaded harness context grew past its budget:\n  "
        + "\n  ".join(breaches)
        + "\nCut it, move detail into an on-demand rule skill, or raise the ceiling in "
          "installer/tests/test_context_budget.py in a commit of its own.")
