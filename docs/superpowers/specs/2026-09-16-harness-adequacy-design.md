# Harness adequacy roadmap — design

**Date:** 2026-09-16 · **Status:** Approved design · SP0, SP1 and SP5 pillar 3
implemented; rest of SP5 in progress (owner runbook in `docs/superpowers/plans/`); SP2–SP4
design only · **Target:** the core (`core/` + `installer/`), i.e. every repo that installs
the harness.

## Why

A review of the current literature on harness engineering (Böckeler/martinfowler.com,
Anthropic on long-running agents and context engineering, DSA, Chen) against this core
found that the harness already does the hard parts well: on-demand guides (rules as
skills, a short `CLAUDE.md`), sensors at every point of the change lifecycle (Claude Code
hooks → lefthook → CI → reviewer agents), state upstream, and a behaviour harness that
separates who writes the spec from who makes it pass.

Seven gaps remain. This roadmap closes the five worth closing, and adds a guard against
the failure mode every harness drifts into: bloat.

| Gap | Closed by |
|---|---|
| No steering loop: recurring failures never become guides or sensors | SP1 |
| No measurement of what agents cost or where they get blocked | SP1 (minimal) |
| Architecture is checked only by a reviewer's attention | SP2 |
| No human checkpoint on the plan; the human gates are prose, not enforced | SP3 |
| ADR review dates are never checked | SP4 |
| No loop: the human starts every iteration, "done" is the agent's own claim, nothing stops a loop that no longer progresses, sessions don't resume cleanly | SP5 |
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
- A hard cost envelope on by default — in interactive Claude Code it is friction; `/retro`
  flags outliers instead. SP5 adds one only as an opt-in guard for unattended loops.
- Items developed in parallel worktrees — the bottleneck is the human's review bandwidth,
  not the agent; one item per repo stays an invariant.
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
| SP4 | Expired ADR review dates in `doctor` | toggle expiry check |
| SP5 | Loop: resume/stop routine, heartbeat recipes, `harness done-check`, no-progress and opt-in budget guards, loop health in `/retro` | `/dev`, gate labels, sensor log, `harness retro` |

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

## SP4 · Hygiene

### Expired reviews in `doctor`

Mirroring the expired-toggle check:

- an `Accepted` ADR under `architecture.adr_dir` whose `**Review by:**` date is past;
- a risk-acceptance block whose `**Re-read on**` date is past.

Both fail `doctor`, listing the offending ADRs and risk-acceptance blocks.

(Session continuity moved to SP5: an unattended loop depends on it.)

**Done when:** `doctor` tests cover past, future and Superseded ADRs, and a past
`**Re-read on**` date on a risk-acceptance block; SP0 budget holds without raising a
ceiling, or with a ceiling commit of its own.

---

## SP5 · Loop

"Loop engineering is replacing yourself as the person who prompts the agent. You design
the system that does it instead." (Addy Osmani, *Loop engineering*.) The harness already
has the body of that loop — maker and checker are different agents, state lives upstream,
the human gate decides what may be worked on. What it lacks is the heartbeat, an exit
condition the maker does not grade, and the brakes an unattended loop needs.

### Precondition

One `/dev` and one `/retro` run end to end, by hand, on a real harness-managed repo
(this closes SP1's open done-criterion). Automating an unvalidated cycle only multiplies
its mistakes while nobody watches. Everything below except the heartbeat is useful — and
shippable — before that validation; the heartbeat is enabled only after it.

The design is organised by the five components of a harness (reference: *Harness
engineering (consolidado)*): every pillar gets what the loop needs, nothing more.

### 1 · Context — each iteration starts cold

Two instructions for the orchestrator, applied to whoever it dispatches:

- **Resuming an item already `in-dev`:** read the latest progress comment, the
  scenario→spec map and the branch's `git log`; run `commands.test_fast` before changing
  anything, so a broken state left by the previous iteration is fixed first, not built on.
- **Stopping with the item still open** (any reason — budget, no progress, end of
  session): comment on the item — done / next / blockers.

State stays upstream; no local progress file.

### 2 · Tools and execution — the heartbeat

No new code and no new command:

- `/dev` without an argument already takes the next `harness:approved` item. It gains one
  line: *no approved item → say so and stop* (an idle heartbeat must be cheap).
- The `harness:in-dev` label is the lock: the orchestrator sets it before any other work,
  so a second run never picks the same item. The race window (two runs reading the queue
  in the same seconds) is accepted and stated; one item per repo remains the invariant.
- README gains a short "Running the loop" section with the three triggers, all native to
  Claude Code: attended `/loop /dev` in a session; unattended `claude -p "/dev"` from cron
  or CI; `/schedule` for cloud routines. *To verify in the SP5 plan:* custom slash
  commands in `claude -p`, and provider auth in the unattended environments.

The human gate is the throttle: the loop only ever works on what Douglas approved.

**Open question for the heartbeat plan:** an item over its budget ceiling (§3) denies
every later session on its branch except a one-line comment, so an unattended loop can
wedge on it — nothing moves it off `harness:in-dev`. The heartbeat plan must decide how
such an item leaves the queue (e.g. allowing the gate-label change to
`harness:needs-revision` even while denied, or enforcing the ceiling only while the item
is `in-dev`). It must also account for the ceiling's own brake going stale: a `retro.json`
older than 14 days means no ceiling at all, so the guard is only as fresh as the weekly
`/retro` that regenerates it — pair the two.

### 3 · Verification — an exit the maker does not grade, and brakes

**`harness done-check <item>`** — a CLI subcommand the orchestrator must pass before it
sets `harness:done`. It checks deterministically what can be checked, and says so for the
rest:

- the latest verdict marker per reviewer is `approved-by` for both reviewers — a native
  review (`reviewDecision`) counts only through that marker, never on its own, and a
  native `CHANGES_REQUESTED` is itself a problem even when both markers approve;
- no unresolved review thread on the item's PR;
- every check on the PR's head commit succeeded;
- the scenario→spec map covers every `Scenario:` in the item body (the test-engineer's
  map comment gains a `[harness:spec-map]` marker so it can be found and parsed).

Exit 0 done; 1 not done (the problems above, listed; logged as `done-check-failed`); 3
could not tell (gh or config failure — retry or report, never read as a verdict); 4
provider not supported. Implemented for GitHub first (the validated adapter); on other
providers it exits 4 with "not supported" and the orchestrator falls back to the prose
definition of done — explicitly, in its closing comment. Toggles and ADR updates stay
prose.

**No-progress guard** — `sensor_log` learns the `session_id` (it is in every hook
payload). When the same hook, rule and file fire for the third time in one session, the
hook's message changes from "fix it" to "stop: this is the third attempt — comment on the
item what you tried, and end the iteration". The firing is logged as `no-progress`.

**Budget guard (opt-in)** — a PreToolUse hook (`budget-guard.sh`, spec row `budget_guard`,
default **off**, under the existing `hooks:` section) denies further tool calls once the
current item's cost — earlier sessions from `sessions.jsonl` plus the running session —
exceeds `outlier_factor` × the median item cost of the latest `harness retro` summary,
which `harness retro` leaves in `.harness/log/retro.json` together with the weights it
used. A summary older than 14 days or with fewer than 5 items means no ceiling, so no
magic number enters `harness.yaml`. Commenting on the item stays allowed, so the agent
can still report before it stops. The denial message tells the agent to comment on the
item and stop; it is logged as `budget-exceeded`.
The running session is read incrementally (byte-offset cache per session). Measured at
~140 ms per tool call on the owner's machine, almost all of it python start-up — the
same cost every python hook pays there; the guard's own work is negligible.

### 4 · Observability — see what the loop did without reading transcripts

- Sensor lines gain `session`; `no-progress`, `budget-exceeded` and `done-check-failed`
  become rules in `sensors.jsonl` like any other firing.
- The closing comment on the item gains *what to read*: the files and decisions that
  matter most — the answer to comprehension debt, one line in the definition of done.

### 5 · Continuous evaluation — does the loop get better or worse

- `/retro` runs weekly via `/schedule` (documented, no code).
- `harness retro` adds per-item counts of `no-progress`, `budget-exceeded` and
  `done-check-failed`, so `/retro` can rank loop failures alongside review blockers.

### Order

Precondition (manual validation) → 3 (verification) → 1 (context) → 4 (observability)
→ 2 (heartbeat) → 5 (evaluation). The heartbeat is last on purpose.

**Done when:** `harness done-check` has unit tests over recorded `gh` JSON (approved,
changes requested, open thread, failing check, uncovered scenario, unsupported provider);
hook tests cover the third firing and the budget guard (off by default; no history → no
ceiling; over the ceiling → denied and logged); `harness retro` tests cover the new counts;
the orchestrator, test-engineer and `/dev` texts carry the routine, the lock, the marker
and *what to read*; the README documents the triggers; one real unattended iteration ran
after the precondition; SP0 budget holds without raising a ceiling, or with a ceiling
commit of its own.

---

## Footprint of the whole roadmap

- 1 budget test
- 3 new hooks (`session_log`, `protect_gates`, `budget_guard` opt-in); 3 existing hooks
  gain a log line and the no-progress message
- 1 new command (`/retro`) and 2 CLI subcommands (`harness retro`, `harness done-check`);
  1 new recipe per provider adapter
- 3 new `doctor` checks
- ~25–30 lines across rules, agent and command texts, mostly in on-demand rule skills
- 1 README section ("Running the loop"); the heartbeat itself uses Claude Code's own
  triggers

Zero new agents, zero new gate labels, zero new `harness.yaml` sections.
