# SP0 · Context Budget Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make growth of the always-loaded compiled context a deliberate decision by failing the test suite when it exceeds a recorded ceiling.

**Architecture:** One new pytest module compiles the core into a temporary repo with every stack enabled, measures three things in characters (the compiled `CLAUDE.md`, the largest compiled agent file, and the sum of all skill and command `description:` values), and compares them to ceilings stored as constants in the same module. A pure helper does the comparison, so the failure message is tested independently of the real core. No change to `harness_cli.py`, `core/`, or the compiled output.

**Tech Stack:** Python ≥ 3.10, pytest, the existing `harness_cli.compile_claude_code` and `harness_cli.split_frontmatter`.

**Spec:** `docs/superpowers/specs/2026-09-16-harness-adequacy-design.md` (section "SP0 · Context budget")

## Global Constraints

- No new dependencies (only `pytest` and `PyYAML`, already declared in `installer/pyproject.toml`).
- Ruff rule set is pinned in `installer/pyproject.toml`; the new file must pass `ruff check installer core` unchanged. No `ruff format` — the code is hand-aligned.
- Test names read as sentences (`tests/*` ignores E501 for that reason).
- Budget unit is **characters** (stable proxy for tokens; no tokenizer dependency).
- Ceilings are the size when SP0 lands plus ~10% headroom. Raising one is its own reviewed commit.
- SP0 changes no shipped behaviour (`core/`, `harness_cli.py`), so it does **not** bump `core/VERSION` / `__version__`.
- No new agents, gate labels or `harness.yaml` sections (roadmap-wide).

---

## File Structure

| File | Change | Responsibility |
|---|---|---|
| `installer/tests/test_context_budget.py` | Create | Compile with all stacks, measure, compare against ceilings, explain a breach |
| `README.md` | Modify (section "Working on the harness itself") | Test count, and how/when to raise a ceiling |
| `docs/superpowers/specs/2026-09-16-harness-adequacy-design.md` | Modify (SP0 section + Roadmap intro) | Align the spec with two decisions made while planning: characters only; version bump only for SPs that change `core/` or the CLI |

Measured sizes at planning time (github provider, stacks javascript+csharp+python+rust):
`CLAUDE.md` 1835 · largest agent `issue-writer.md` 2896 (next: `engineer-rust.md` 2888) · descriptions total 2085.
Ceilings: `CLAUDE.md` **2000** · agent **3200** · descriptions **2300**.

---

### Task 1: Budget comparison helper and the real budget test

**Files:**
- Create: `installer/tests/test_context_budget.py`

**Interfaces:**
- Consumes: `harness_cli.compile_claude_code(harness_root: Path, repo: Path, cfg: dict) -> tuple[list[Path], list[str]]`; `harness_cli.split_frontmatter(text: str) -> tuple[dict, str]`
- Produces (module-local, used only in this file):
  - `BUDGET: dict[str, int]` — keys `"CLAUDE.md"`, `"agent"`, `"descriptions"`
  - `measure(repo: Path) -> dict[str, tuple[int, str]]` — same keys → `(size_in_chars, what_was_measured)`
  - `over_budget(sizes: dict[str, tuple[int, str]], budget: dict[str, int]) -> list[str]` — one human-readable line per breached key, empty when within budget

- [ ] **Step 1: Write the failing unit test for the comparison helper**

Create `installer/tests/test_context_budget.py` with exactly this content:

```python
"""Everything a compiled harness loads on every turn — CLAUDE.md, the agent a dispatch
opens, the descriptions matched against each prompt — is context the actual work no
longer gets. Growth is allowed; growth nobody decided is not. The ceilings below are
the size when this test landed plus ~10%. Raising one is a change of its own, reviewed
on its own, never a side effect of the commit that needed the room."""
from pathlib import Path


def over_budget(sizes, budget):
    raise NotImplementedError


def test_a_breach_names_the_artifact_its_size_and_the_ceiling():
    sizes = {"CLAUDE.md": (2100, "CLAUDE.md"), "agent": (100, "qa.md")}
    budget = {"CLAUDE.md": 2000, "agent": 3200}
    assert over_budget(sizes, budget) == [
        "CLAUDE.md: 2100 chars (CLAUDE.md) exceeds the 2000 ceiling"]


def test_within_budget_there_is_nothing_to_report():
    assert over_budget({"agent": (3200, "qa.md")}, {"agent": 3200}) == []
```

- [ ] **Step 2: Run it to verify it fails**

Run: `pytest installer/tests/test_context_budget.py -v`
Expected: 2 FAILED with `NotImplementedError`

- [ ] **Step 3: Implement the helper**

Replace the `over_budget` stub with:

```python
def over_budget(sizes, budget):
    return [f"{key}: {size} chars ({what}) exceeds the {budget[key]} ceiling"
            for key, (size, what) in sizes.items() if size > budget[key]]
```

- [ ] **Step 4: Run it to verify it passes**

Run: `pytest installer/tests/test_context_budget.py -v`
Expected: 2 PASSED

- [ ] **Step 5: Add the measurement and the real budget test**

First, replace the single `from pathlib import Path` line under the docstring with this import block:

```python
from pathlib import Path

from harness_cli import compile_claude_code, split_frontmatter
```

Then append to the end of `installer/tests/test_context_budget.py`:

```python
ROOT = Path(__file__).resolve().parent.parent.parent

# Characters, not tokens: stable across tokenizers and needs no dependency.
BUDGET = {
    "CLAUDE.md": 2000,       # loaded on every turn
    "agent": 3200,           # the largest agent file: what one dispatch opens
    "descriptions": 2300,    # every skill + command description, matched on every turn
}

# Every stack, so the largest engineer-<stack> agent is the one measured.
FULL_CONFIG = {"provider": {"kind": "github", "organization": "me", "repository": "r"},
               "stacks": ["javascript", "csharp", "python", "rust"],
               "commands": {"lint": "x"}}


def measure(repo):
    agents = {p.name: len(p.read_text())
              for p in (repo / ".claude/agents").glob("*.md")}
    largest = max(agents, key=agents.get)
    described = sorted((repo / ".claude/skills").glob("harness-*/SKILL.md")) \
        + sorted((repo / ".claude/commands").glob("*.md"))
    descriptions = sum(len(split_frontmatter(p.read_text())[0]["description"])
                       for p in described)
    return {
        "CLAUDE.md": (len((repo / "CLAUDE.md").read_text()), "CLAUDE.md"),
        "agent": (agents[largest], largest),
        "descriptions": (descriptions, f"{len(described)} skills and commands"),
    }


def test_the_compiled_context_stays_within_its_budget(tmp_path):
    compile_claude_code(ROOT, tmp_path, FULL_CONFIG)
    breaches = over_budget(measure(tmp_path), BUDGET)
    assert not breaches, (
        "the always-loaded harness context grew past its budget:\n  "
        + "\n  ".join(breaches)
        + "\nCut it, move detail into an on-demand rule skill, or raise the ceiling in "
          "installer/tests/test_context_budget.py in a commit of its own.")
```

- [ ] **Step 6: Run the budget test and the whole suite**

Run: `pytest installer -q`
Expected: `80 passed` (77 before this plan + the 3 tests in this file).

If the budget test fails, compare its message with "Measured sizes at planning time" above. A difference means the core changed after planning: stop and report instead of editing the ceilings.

- [ ] **Step 7: Prove the gate can fail**

Temporarily change `"CLAUDE.md": 2000` to `"CLAUDE.md": 100` and run:
`pytest installer/tests/test_context_budget.py::test_the_compiled_context_stays_within_its_budget -q`
Expected: FAIL whose message contains `CLAUDE.md: ` and `exceeds the 100 ceiling` and `in a commit of its own`.
Restore `2000` and re-run; expected: PASS.

- [ ] **Step 8: Lint**

Run: `ruff check installer core`
Expected: `All checks passed!`

- [ ] **Step 9: Commit**

```bash
git add installer/tests/test_context_budget.py
git commit -m "test(budget): fail when the always-loaded compiled context outgrows its ceiling

Co-Authored-By: Claude Opus 5 (1M context) <noreply@anthropic.com>"
```

---

### Task 2: Document the budget and align the spec

**Files:**
- Modify: `README.md` — section "Working on the harness itself" (the `pytest installer` line and the "Two deliberate choices" list)
- Modify: `docs/superpowers/specs/2026-09-16-harness-adequacy-design.md` — "Roadmap" intro paragraph and "SP0 · Context budget" section

**Interfaces:**
- Consumes: the file and ceilings from Task 1 (`installer/tests/test_context_budget.py`, `BUDGET`)
- Produces: nothing code-level

- [ ] **Step 1: Update the test count in the README**

In `README.md`, replace:

```
pytest installer                    # 75 cases: the CLI's pure functions + the hooks
```

with:

```
pytest installer                    # 80 cases: the CLI, the hooks, the context budget
```

(Use the exact number printed by `pytest installer -q` in Task 1, Step 6.)

- [ ] **Step 2: Add the budget to the deliberate choices**

In `README.md`, replace:

```
Two deliberate choices in them, so they don't get "fixed" later:
```

with:

```
Three deliberate choices in them, so they don't get "fixed" later:
```

and append this bullet after the "No `ruff format`." bullet:

```markdown
- **The compiled context has a budget** (`installer/tests/test_context_budget.py`):
  `CLAUDE.md`, the largest agent, and the sum of skill and command descriptions, in
  characters. They are loaded on every turn or dispatch, so growth is paid on every
  item. A breach fails the suite; raising a ceiling is a commit of its own.
```

- [ ] **Step 3: Align the spec with the planning decisions**

In `docs/superpowers/specs/2026-09-16-harness-adequacy-design.md`, in "SP0 · Context budget", replace:

```
**Budget:** measured in lines and in characters (a stable proxy for tokens; no tokenizer
dependency).
```

with:

```
**Budget:** measured in characters (a stable proxy for tokens; no tokenizer dependency;
lines added nothing characters don't already catch).
```

and in the SP0 "What" list, replace:

```
- each compiled agent file (preamble + body);
```

with:

```
- the largest compiled agent file (preamble + body), with every stack compiled;
```

In "Roadmap", replace:

```
Each SP gets its own implementation plan, is shippable alone, and bumps `core/VERSION`
and `harness_cli.__version__` together (minor). No SP depends on a later one.
```

with:

```
Each SP gets its own implementation plan and is shippable alone. An SP that changes
`core/` or the CLI bumps `core/VERSION` and `harness_cli.__version__` together (minor);
SP0 changes neither, so it does not. No SP depends on a later one.
```

- [ ] **Step 4: Verify nothing else moved**

Run: `pytest installer -q && ruff check installer core && shellcheck core/hooks/*.sh`
Expected: all tests pass, `All checks passed!`, shellcheck silent.

- [ ] **Step 5: Commit**

```bash
git add README.md docs/superpowers/specs/2026-09-16-harness-adequacy-design.md
git commit -m "docs: describe the context budget and align the roadmap spec with it

Co-Authored-By: Claude Opus 5 (1M context) <noreply@anthropic.com>"
```
