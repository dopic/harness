---
rule: review
description: "Comment-only review protocol: severities, how a verdict is expressed on this provider, and the two-round escalation. Load before reviewing a PR or reading a review verdict."
applies-to: [code-reviewer, security-reviewer, orchestrator]
---

# Review rules

- **Reviewers comment, never edit.** All feedback goes through the provider's review
  mechanism (PR review with request-changes/approve). The engineer owns the fix.
- **The verdict follows the adapter, not your habits.** `provider.md` defines how
  approve / request-changes is expressed. Where the provider refuses a review from the
  identity that opened the PR (GitHub), the marker comment defined there
  (`[harness:approved-by:<agent>]` / `[harness:changes-requested]`) **is** the verdict —
  it is read by the orchestrator and holds the merge exactly like a native review.
- **A blocking comment carries a reason and a suggestion.** "This breaks X because Y;
  consider Z." Blocking without an alternative is taste, not review.
- **Severity is explicit.** Prefix each comment: `[blocker:<category>]`, `[should]`,
  `[nit]`. Only blockers hold the merge. Three nits don't add up to a blocker.
- **A blocker names its category:** `context` (the item lacked what was needed) ·
  `scope` (beyond or short of the scenarios) · `test-gap` (behaviour no spec or test
  proves) · `architecture` (contradicts an ADR, a boundary or the Haiku) · `security` ·
  `other`. `/retro` counts them to find the failure worth a new guide or sensor; a bare
  `[blocker]` counts as `other`.
- **Review the diff against the item.** Covered scenarios, honored ADRs, declared
  toggles. Code that is fine in isolation but doesn't deliver the item fails review.
- **Two rounds without convergence → escalate.** A comment starting with
  `[harness:escalation]`, mentioning Douglas, with a one-paragraph summary of the
  disagreement and both positions. Stop looping.
- **Approve means approve.** No "approve with comments" on blockers. If it blocks,
  request changes.
