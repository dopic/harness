---
name: retro
agent: orchestrator
description: Find the recurring failure worth a new guide or sensor and propose one item for it.
argument-hint: "[days — default 30]"
---
Act as the **orchestrator**. Window: the last $ARGUMENTS days (30 if empty).

1. **Local signal.** Run `harness --repo "$CLAUDE_PROJECT_DIR" retro --days <N>`: hook
   firings by rule, and cost per item (`outlier: true` = above 3× the window's median).
   Use its numbers as given — never recount the logs yourself.
2. **Upstream signal.** `list_closed_since` from `provider.md`: in the comments of items
   and PRs closed in the window, count `[blocker:<category>]` by category (a bare
   `[blocker]` is `other`), `[harness:escalation]` comments, and
   `harness:needs-revision` rounds.
3. **Report here:** categories and rules with counts and links, outlier items.
4. **Pick one.** Candidates are the categories and rules seen on two or more distinct
   items. The cost of one is the sum of `cost_units` of the distinct items it hit (an
   item absent from `harness retro` counts 0). Rank by distinct items, then that cost,
   then occurrences; take the first. If nothing recurs, say so and stop.
5. **Propose it:** dispatch the issue-writer for ONE Tech Debt item at
   `harness:proposed` — the failure, the evidence links, and the control that would
   have prevented or caught it: a rule override (`.harness/overrides/rules/`), a hook
   check, or a structural test. Then STOP.

Never change the core, overrides, hooks or `harness.yaml` yourself: the fix goes
through the gate like any other item.
