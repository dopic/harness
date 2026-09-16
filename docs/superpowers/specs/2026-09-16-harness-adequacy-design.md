# Harness adequacy roadmap — design

**Date:** 2026-09-16 · **Status:** Approved design · SP0 implemented, SP1–SP4 design only ·
**Target:** the core (`core/` + `installer/`), i.e. every repo that installs the harness.

## Why

A review of the current literature on harness engineering (Böckeler/martinfowler.com,
Anthropic on long-running agents and context engineering, DSA, Chen) against this core
found that the harness already does the hard parts well: on-demand guides (rules as
skills, a short `CLAUDE.md`), sensors at every point of the change lifecycle (Claude Code
hooks → lefthook → CI → reviewer agents), state upstream, and a behaviour harness that
separates who writes the spec from who makes it pass.

Six gaps remain. This roadmap closes the four worth closing, and adds a guard against
the failure mode every harness drifts into: bloat.

| Gap | Closed by |
|---|---|
| No steering loop: recurring failures never become guides or sensors | SP1 |
| No measurement of what agents cost or where they get blocked | SP1 (minimal) |
| Architecture is checked only by a reviewer's attention | SP2 |
| No human checkpoint on the plan; the human gates are prose, not enforced | SP3 |
| ADR review dates are never checked; sessions don't resume cleanly | SP4 |
| Nothing stops the always-loaded context from growing | SP0 |

## Design constraint: no bloat

Every harness addition costs context on every turn, maintenance, and agent attention.
The bar for this roadmap:

- **Reuse an existing contract before creating one.** Suites, marker comments, `doctor`
  checks, hook specs, provider verbs.
- **Record only what exists nowhere else.** Review blockers, escalations and gate history
  are already upstream; only hook firings and token spend are not.
- **No new agents, no new gate labels, no new `harness.yaml` sections.**
- **The always-loaded context has a budget, enforced by a test** (SP0).

Explicitly rejected, so they are not re-proposed later:

- Per-tool-call traces — the Claude Code transcript already has them, and nobody reads a
  JSONL of thousands of lines.
- A run-event schema file — a documented line format in each hook is enough.
- A `harness sweep` command for dead code / dependencies — the repo's own tools
  (dependabot and kin) own that.
- A `harness:plan-review` label — the marker-comment pattern already exists.
- A hard cost envelope that kills a session — in interactive Claude Code it is friction;
  `/retro` flags outliers instead.
- Automated behavioural evals of the agents on core changes — possible later, not now.

## Roadmap

Each SP gets its own implementation plan and is shippable alone. An SP that changes
`core/` or the CLI bumps `core/VERSION` and `harness_cli.__version__` together (minor);
SP0 changes neither, so it does not. No SP depends on a later one.

| SP | Delivers | Reuses |
|---|---|---|
| SP0 | Context budget test | `installer/tests/` |
| SP1 | Steering loop: hook firing log, session token line, `[blocker:<category>]`, `/retro` | hook specs, provider verbs, the gate |
| SP2 | Fitness functions: `test-suites[].protects` | suite↔stage contract, `doctor` |
| SP3 | Impact map, plan approval on risky items, `protect_gates` hook | marker comments, hook specs |
| SP4 | Expired ADR review dates in `doctor`; session resume/stop routine in `/dev` | toggle expiry check, upstream comments |

---

## SP0 · Context budget

**What:** one test in `installer/tests/` that compiles a fixture repo and measures what
the harness loads on every turn or every dispatch:

- the compiled `CLAUDE.md`;
- the largest compiled agent file (preamble + body), with every stack compiled;
- the `description:` of every compiled agent (loaded in the main session on every turn);
- the `description:` of every skill and command (these are matched on every turn).

**Budget:** measured in characters (a stable proxy for tokens; no tokenizer dependency;
lines added nothing characters don't already catch). The ceiling is the size at the time
SP0 lands plus ~10% headroom, written as constants in the test. Raising a ceiling is a
deliberate, reviewed change in its own commit — the point is that growth is a decision,
never a side effect.

Known exclusion: the SessionStart hook's stdout (`core/hooks/session-context.sh`, ~340
chars) is not measured; it is small and rarely changes.

**Done when:** the test passes on the current core and fails when any measured artifact
exceeds its ceiling.

---

## SP1 · Steering loop

### Failure taxonomy

Five categories plus a fallback, defined once in `rules/review.md`:

`context` (the item lacked what the agent needed) · `scope` (delivered beyond or short of
the scenarios) · `test-gap` (behaviour not proven by a spec/test) · `architecture`
(contradicts an ADR, boundary, or the Haiku) · `security` · `other`.

Reviewers write `[blocker:<category>]`. A bare `[blocker]` stays valid and counts as
`other`. Severity semantics are unchanged.

### Branch convention

`rules/engineering.md` gains one line: work branches are named `<item-id>-<slug>`
(e.g. `123-expired-card`, `AB123-expired-card`), optionally behind a lowercase `<type>/`
prefix (`refactor/123-…`). The hooks derive the item from the branch of the session's
`cwd` — inside a git worktree that is the worktree's branch, not the main checkout's —
and session tokens are split by the branch each transcript entry was written on. The
convention also makes branch↔item traceable for humans.

### Collection

- `check-conventions.sh`, `protect-compiled.sh`, `stop-test-gate.sh` (and SP3's
  `protect-gates.sh`) append one line to `.harness/log/sensors.jsonl` **when they fire**:
  `{"ts", "item", "hook", "rule", "file"}`. `item` is parsed from the branch of the
  session's `cwd`, or `null` — never guessed. Logging failures never change the hook's
  exit code. The log stays in the project root, one per repo, worktrees included.
- A new `session-log.sh` hook (SessionEnd; spec row `session_log`, default on) appends
  one line per session and item to `.harness/log/sessions.jsonl`:
  `{"ts", "item", "session", "tokens"}`, with `tokens` summed from the `usage` fields of
  the transcript at `transcript_path`, each response counted against the item of its
  entry's `gitBranch`.
  *To verify in the SP1 plan:* the SessionEnd payload and the transcript usage fields on
  the current Claude Code version; if SessionEnd is unsuitable, fall back to Stop with a
  per-session overwrite.
- `harness install` adds `.harness/log/` to the target repo's `.gitignore`. The log is a
  disposable local cache; nothing in it is the source of truth.

### `/retro [window]`

Counting is not left to the agent: `harness retro --days N` aggregates the two local logs
into JSON (firings by hook and rule; cost per item in relative cost units, with items
above 3× the window's median flagged), tested in `installer/tests/test_retro.py`. The
command consumes those numbers as given.

A new command, run by the **orchestrator** (no new agent). The provider adapters gain
one recipe: read the comments of items and PRs closed in a window.

1. Collect, for the window (default: last 30 days): `[blocker:*]` comments on PRs,
   two-round escalations, `harness:needs-revision` events, hook firings from
   `sensors.jsonl`, tokens per item from `sessions.jsonl`.
2. Group by category (blockers) and by rule (hook firings). Flag items whose token spend
   exceeds 3× the median of the window.
3. Output: a short report in the chat, and **at most one** item created at
   `harness:proposed` for the change with the highest frequency × cost. The item names
   the recurring failure, the evidence (links), and the proposed control: a rule
   override, a hook check, or a structural test.

`/retro` never edits the core, overrides, or hooks. The human decides through the normal
gate. One proposal per run keeps the loop from generating a backlog nobody triages.

### Done when

- Hook tests assert the log line on firing and its absence on pass; a log write failure
  does not change the exit code.
- `harness retro` is covered by unit tests on synthetic logs; the `/retro` command text
  is validated by running it once on a real repo (agent behaviour is not auto-tested —
  see "Explicitly rejected").
- SP0 budget holds without raising a ceiling, or with a ceiling commit of its own.

---

## SP2 · Fitness functions

- `test-suites[]` gains an optional `protects: [ADR-0007, …]`. No new section, no `kind`:
  a fitness function is a suite and inherits the suite↔stage contract (typically wired
  into the CI job that runs on every PR, since structural tests are fast).
- The link is one-directional (suite → ADR). ADRs gain no "enforced by" field — one owner
  per definition.
- `doctor` checks each referenced ADR exists under `architecture.adr_dir` and is
  `Accepted`. A suite protecting a `Superseded` ADR fails: it enforces a decision that no
  longer holds.
- `rules/architecture.md` gains: a decision that is machine-checkable → an item for a
  fitness suite via the issue-writer; plus one tool per stack (dependency-cruiser,
  import-linter, NetArchTest, cargo-deny/module visibility). It lives in the on-demand
  skill, not in agent preambles.

**Done when:** `doctor` passes for a suite protecting an Accepted ADR and fails for a
missing or Superseded one; the schema example documents `protects`; SP0 budget holds
without raising a ceiling, or with a ceiling commit of its own.

---

## SP3 · Plan approval on risky items and gate guard

### Impact map

The engineer's "Decompose" step publishes, in the same checklist comment it already
posts: modules and public contracts touched, ADRs involved, and the riskiest assumption.
No new artifact.

### Plan approval

For items tagged `arch-review` or `security-review`, the orchestrator does not dispatch
the test-engineer until the item carries a `[harness:plan-approved]` comment from the
human. `/triage` lists items waiting for it. Other items proceed without waiting; the
impact map is still there for the reviewers.

### `protect_gates` hook

Today "only the human moves `proposed → approved`" is prose, and the agent runs with the
human's `gh`/`az` identity. A new PreToolUse hook on Bash (`protect-gates.sh`, spec row
`protect_gates`, default on) blocks commands that **add** `harness:approved` or write
`[harness:plan-approved]`, exiting 2 with a message that says the gate belongs to the
human.

It is a tripwire, not a security boundary: it matches the literal forms used by the
adapter recipes, and an agent building the string indirectly would evade it. That is
accepted — the goal is to stop the honest mistake, deterministically.

*To verify in the SP3 plan:* every adapter's `set_gate_state` recipe, so the guard does
not block the legitimate *removal* of `harness:approved` when moving to `in-dev`
(e.g. `gh --remove-label harness:approved --add-label harness:in-dev`; the ADO tag
rebuild).

**Done when:** hook tests cover add (blocked), remove-and-move (allowed), reads/queries
containing the label (allowed), the marker (blocked); the orchestrator and `/triage` texts
cover the wait; SP0 budget holds without raising a ceiling, or with a ceiling commit of
its own.

---

## SP4 · Hygiene and continuity

### Expired reviews in `doctor`

Mirroring the expired-toggle check:

- an `Accepted` ADR under `architecture.adr_dir` whose `**Review by:**` date is past;
- a risk-acceptance block whose `**Re-read on**` date is past.

Both fail `doctor`, listing the offending ADRs and risk-acceptance blocks.

### Session continuity in `/dev`

Two short instructions for the orchestrator, applied to whoever it dispatches:

- **Resuming an item already `in-dev`:** read the latest progress comment, the
  scenario→spec map and the branch's `git log`; run `commands.test_fast` before changing
  anything, so a broken state left by the previous session is fixed first, not built on.
- **Stopping with the item still open:** comment on the item — done / next / blockers.

State stays upstream; no local progress file.

**Done when:** `doctor` tests cover past, future and Superseded ADRs, and a past
`**Re-read on**` date on a risk-acceptance block; the `/dev` and orchestrator texts carry
the routine; SP0 budget holds without raising a ceiling, or with a ceiling commit of its
own.

---

## Footprint of the whole roadmap

- 1 budget test
- 2 new hooks (`session_log`, `protect_gates`); 3 existing hooks gain a log line
- 1 new command (`/retro`) and 1 CLI subcommand (`harness retro`); 1 new recipe per
  provider adapter
- 3 new `doctor` checks
- ~15–20 lines across rules and agent texts, mostly in on-demand rule skills

Zero new agents, zero new gate labels, zero new `harness.yaml` sections.
