# SP5 · Loop — owner runbook

**For:** Douglas, executing the rest of SP5 by hand, with Claude Code sessions doing the
implementation work. **Spec:** `docs/superpowers/specs/2026-09-16-harness-adequacy-design.md`
(section "SP5 · Loop"). **State at writing:** core `0.10.0` — pillar 3 (verification) is
implemented: `harness done-check`, the no-progress guard, the opt-in budget guard,
`hooklib.py`.

This is not an agent plan. It is the order of what you do, what you decide, and what you
hand to a Claude session — with the evidence that closes each stage.

## Overview

| Stage | What | Who | Effort | Closes |
|---|---|---|---|---|
| 0 | Update the CLI on your machine | you | 10 min | — |
| 1 | Manual validation on a real repo | you (+ agents in that repo) | 2–4 h | SP5 precondition, SP1's open done-criterion |
| 2 | Pillars 1 + 4: resume/stop routine, "what to read" | Claude session | 1 h + review | SP5 §1, §4 |
| 3 | Decide how an over-budget item leaves the queue | you | 15 min | SP5 §2 open question |
| 4 | Pillar 2: the heartbeat | you (checks) + Claude session | 2 h | SP5 §2 |
| 5 | Pillar 5: loop health in `/retro`, weekly cadence | Claude session + you | 1 h | SP5 §5 |
| 6 | One real unattended iteration | you | 1 h | SP5 done |

Stages 2 and 5 do not depend on stage 1 and can run while it is pending. Stage 4 must not
start before stage 1 passes: automating an unvalidated cycle only multiplies its mistakes.

For every Claude session below, the pattern is the one used so far: ask for a plan with
`superpowers:writing-plans`, review it, then execute it with
`superpowers:subagent-driven-development`, committing directly on `main`.

---

## Stage 0 · Update your machine

```bash
cd ~/git/harness && git pull
pipx reinstall harness-cli          # the CLI is not read live; core/ is
harness --version                   # both lines must say 0.10.0
gh auth status                      # scopes: repo, workflow (+ project if used)
```

**Done when:** `harness --version` prints `harness-cli 0.10.0` and `core 0.10.0`.

---

## Stage 1 · Manual validation on a real repo

**Goal:** one item goes from demand to `harness:done` through `/issue` and `/dev`, and
`/retro` runs on the result — with you watching every step.

**Pick the repo.** Prefer a **GitHub** repo you own: `harness done-check` only supports
GitHub today (Azure DevOps exits 4 and falls back to the prose definition of done, and
its `list_closed_since` recipe is still unvalidated). A small, low-risk repo is better
than an important one — this run is about the harness, not the change.

**Pick the item.** A small user story with 1–2 Gherkin scenarios, in a stack the harness
supports (javascript, csharp, python, rust). Something you would merge anyway.

### Steps

1. **Install**
   ```bash
   cd <repo>
   harness init --provider github --stacks <stack>
   # review harness.yaml: commands.* must be real commands, not placeholders
   harness provider-setup
   harness install --tool claude-code
   harness doctor                     # must end with "all checks passed"
   git add -A && git commit -m "chore: install harness 0.10.0"
   ```
2. **Create the item** — in Claude Code, in that repo: `/issue <the demand>`. Check that
   the issue exists with `harness:proposed`, a `type:*` label and Gherkin scenarios.
3. **Approve it** yourself, upstream (the gate is yours):
   ```bash
   gh issue edit <n> --remove-label harness:proposed --add-label harness:approved
   ```
4. **Develop** — `/dev <n>`. Do not intervene unless it escalates. Watch for:
   - the branch is named `<n>-<slug>`;
   - the test-engineer's comment starts with `[harness:spec-map]`, one line per scenario;
   - the engineer's task checklist on the item;
   - reviewers' comments use `[blocker:<category>]` and the verdict markers;
   - `harness:in-dev` → `harness:in-review` transitions happen upstream as they occur.
5. **Check done yourself** before the orchestrator closes it:
   ```bash
   harness done-check <n>; echo "exit $?"
   ```
   Compare its answer with what you see on the PR. Any disagreement is a harness bug.
6. **Merge**, let the orchestrator finish, and read the closing comment.
7. **Logs:**
   ```bash
   cat .harness/log/sessions.jsonl     # at least one line with "item": "<n>"
   cat .harness/log/sensors.jsonl      # may be empty if no guard fired — that is fine
   git status                          # .harness/log/ must not appear (git-ignored)
   ```
8. **Retro** — `harness retro --days 30`, then `/retro`. With a single item the expected
   outcome is "nothing recurs" and no proposal; what you are validating is that it reads
   the logs and the upstream comments without errors.

### Evidence to record

Keep a short note (Notion or an issue in the harness repo) with one line per check:

| Check | Pass? | Note |
|---|---|---|
| install + doctor green | | |
| `/issue` created a gated, complete item | | |
| `/dev` respected the gate and the branch name | | |
| spec-map comment in the right format | | |
| review markers and categories used | | |
| `done-check` agreed with reality | | |
| closing comment useful | | |
| `sessions.jsonl` attributed tokens to the item | | |
| `harness retro` and `/retro` ran cleanly | | |

**On a failure:** stop, open an issue in the harness repo with the evidence, and fix it
(Claude session, same plan → execute pattern) before stage 4.

**Done when:** every row passes. This closes the SP5 precondition and SP1's
"run `/retro` once on a real repo" criterion — update the spec's status line.

---

## Stage 2 · Pillars 1 and 4 (context and observability)

Both are agent-text changes of a few lines; one plan covers them.

**Prompt for the Claude session (in `~/git/harness`):**

> Plan and implement SP5 pillars 1 and 4 from
> `docs/superpowers/specs/2026-09-16-harness-adequacy-design.md`: the resume/stop routine
> for the orchestrator and whoever it dispatches (§1), and "what to read" in the closing
> comment of the definition of done (§4). Text changes only in `core/agents/` and
> `core/commands/dev.md`; the SP0 context budget must hold without raising a ceiling.
> Use writing-plans, then subagent-driven-development, committing on main.

**Review points:** the routine must say *run `commands.test_fast` before changing
anything* when resuming; the stop comment must be done / next / blockers; "what to read"
must name files and decisions, not repeat the PR description.

**Done when:** the plan's tests pass (SP0 budget included) and a `/dev` resumed in a new
session on an `in-dev` item visibly follows the routine — you can check this on the
stage 1 repo with a second item.

---

## Stage 3 · Decide: how does an over-budget item leave the queue?

Today, when `budget_guard` stops an item, every later session on its branch is denied
except a one-line comment. With a heartbeat, the loop could keep resuming it and never
move on. Decide one of these before stage 4:

| Option | How | Trade-off |
|---|---|---|
| **A · A stopped item waits for you** *(recommended)* | The resume routine skips an `in-dev` item whose latest comment is a budget or no-progress stop until you reply on it; `/dev` moves on to the next approved item; `/triage` lists stopped items | Text-only change; you stay the one who decides whether it deserves more budget. Items pile up if you don't triage |
| B · The agent returns it to the gate | Allow the agent, even while denied, to move the item to `harness:needs-revision` | Reuses the rejection path, but that label means *you* rejected it — the meaning blurs |
| C · Ceiling only while `in-dev` | The guard ignores items not in `in-dev`, and the stop moves the item out | Needs a state to move it to; no such label exists without breaking "no new labels" |

Also decide the **brake's freshness**: the ceiling disappears when `retro.json` is older
than 14 days. Recommended: stage 5's weekly `/retro` is a precondition for enabling
`budget_guard` on any repo.

**Done when:** you write the decision into the spec's "Open question for the heartbeat
plan" paragraph (or ask the stage 4 session to do it from your answer).

---

## Stage 4 · Pillar 2: the heartbeat

**Requires:** stage 1 passed; stage 3 decided.

### Checks you run first (in the stage 1 repo)

1. **Headless custom commands** — does `/dev` work non-interactively?
   ```bash
   claude -p "/triage"                 # read-only: must list the queue, not ask anything
   ```
   If it does not run the command, note the error: the heartbeat then needs a prompt that
   says "Run /dev" instead of the bare command.
2. **Auth where it will run** — cron runs without your shell profile: run
   `env -i HOME="$HOME" PATH="/usr/bin:/bin:/opt/homebrew/bin:$HOME/.local/bin" gh auth status`
   and the same for `claude`. For `/schedule` (cloud), confirm the routine's environment
   has GitHub access to the repo.
3. **Permissions** — an unattended session cannot answer permission prompts. Decide which
   `permissions.allow` entries the repo's `.claude/settings.json` needs (git, gh, the
   stack's test/lint commands) — settings.json is co-owned, so they survive
   `harness update`.

### Prompt for the Claude session

> Plan and implement SP5 pillar 2 (§2) from
> `docs/superpowers/specs/2026-09-16-harness-adequacy-design.md`: `/dev` stops cheaply
> when no item is approved; `harness:in-dev` is set before any other work (the lock); a
> README section "Running the loop" with the three triggers (`/loop /dev`, `claude -p` from
> cron or CI, `/schedule`), the permissions an unattended run needs, and pairing
> `budget_guard` with the weekly `/retro`. Apply my decision on the open question: <A, B or
> C, plus anything you add>. Findings from my checks: <paste stage 4 check results>.
> Use writing-plans, then subagent-driven-development, committing on main.

**Done when:** the plan is implemented and `harness update` in the stage 1 repo brings the
new texts in.

---

## Stage 5 · Pillar 5: loop health

### Prompt for the Claude session

> Plan and implement SP5 pillar 5 (§5): `harness retro` adds per-item counts of
> `no-progress`, `budget-exceeded` and `done-check-failed` from `sensors.jsonl`, and
> `/retro` ranks loop failures alongside review blockers. Code change with unit tests in
> `installer/tests/test_retro.py`; `/retro` text within the SP0 budget. Use writing-plans,
> then subagent-driven-development, committing on main.

### What you do

Schedule the weekly retro for each repo that runs the loop, e.g. `/schedule` → weekly,
Monday morning, in that repo: `/retro`. Enable `budget_guard: true` in that repo's
`harness.yaml` (then `harness update`) only after `retro.json` holds at least 5 items.

**Done when:** the counts appear in `harness retro` output and the weekly routine exists.

---

## Stage 6 · One real unattended iteration

1. In the stage 1 repo, create and approve a new small item (`/issue`, then the label).
2. Trigger one iteration **without** a session open: `claude -p "/dev"` from a terminal
   (or wait for the cron / `/schedule` run you configured).
3. Afterwards, check upstream: gate labels moved, the spec-map and review markers exist,
   `harness done-check <n>` exits 0 before `harness:done`, and the closing comment has
   *what to read*. Locally: `sessions.jsonl` has the item, no `__pycache__` under
   `.claude/harness/hooks/`, `git status` clean.
4. Trigger it once more with nothing approved: it must say so and stop, cheaply.

**Done when:** both runs behave as above. SP5 is done — update the spec's status line
(`SP5 implemented`), and the roadmap continues with SP2 (fitness functions), SP3 (plan
approval and the gate guard) and SP4 (expired ADR reviews).
