---
name: implement
description: Execute an approved implementation plan using task-graph-driven orchestration with isolated TDD agents (RED/GREEN/VALIDATE gates). Reads a task graph from yaks, beads, or native tasks and dispatches agents phase by phase. Use when the user has an approved plan and wants to start building, execute a task graph, resume an interrupted implementation, or pick up where a previous session left off. Do NOT use for planning (use plan-tasks instead) or codebase exploration (use research instead). Triggers on phrases like "implement the plan", "execute the plan", "start building", "resume implementation", "pick up where we left off", "dispatch agents", or "build from plan".
triggers:
  - "implement the plan"
  - "execute plan"
  - "build from plan"
  - "implement from plan"
allowed-tools: Read Glob Write Bash Task TaskOutput Skill AskUserQuestion
---

# Implement Skill

**RPI Phase 3 of 3:** Research → Plan → **Implement**

Use this skill to execute an implementation plan using task-graph-driven orchestration with isolated agents for strict test-first discipline.

## Phase Contract

**Receives:** Task graph (epic + per-agent-step child tasks) created by `/plan-tasks` — or delegates to `/plan-tasks` to create it
**Produces:** Working feature with passing tests + execution audit trail + session artifact at `.light/sessions/`
**Does NOT read:** The plan file during execution — task contexts are self-contained. Two exceptions: the slice review checks the plan's `## Risks & Mitigations` rows for the phase that just finished, and final verification checks the whole plan. Execution agents never read the plan.

## Purpose

The Implement phase executes a task graph created by `/plan-tasks`. Each task's context contains everything needed for agent dispatch. The naming convention enforces ordering. Readiness is computed from the task graph state.

Three registered agents per TDD phase (see `plugins/praxis/agents/`):
- **agent-test** (RED): Creates failing tests from the task's test spec — knows nothing about the implementation (also repairs a test after an upheld TEST-DEFECT)
- **agent-impl** (GREEN): Writes minimal code to make tests pass + YAGNI simplification — guided only by the tests
- **agent-validate** (VALIDATE): Runs the validate task's tests, type-check and lint — confirms nothing is broken

Plus **agent-remediate** for fixing failures and **agent-no-test** for non-TDD phases. Once VALIDATE passes, a **slice review** checks each phase's diff for reuse and for the mitigations the plan assigned to it: the REFACTOR step of RED → GREEN → REFACTOR.

## When to Use

Use this skill when:
- Have a complete task graph from `/plan-tasks`
- Ready to execute plan phase by phase
- Want strict test/implementation isolation enforced
- Resuming an interrupted implementation session

**Don't use** for:
- Exploratory coding without a plan
- Simple bug fixes
- Research or planning tasks

## Execution Log

**REQUIRED:** Create `.light/sessions/YYYY-MM-DD-{topic}-execution.md` in the project root at the start of every RPI session (when resuming, append to the existing log). Append entries throughout orchestration. This provides an observable audit trail of agent dispatch and gate results.

Entry types: `[DISPATCHED]`, `[GATE PASS]`, `[GATE FAIL]`, `[REMEDIATION]`, `[CARRIED]`, `[BLOCKED]`, `[CLOSED]`, `[WRITE]`. Formats, and the rule that a refused close is never forced without recorded user approval, are in [workflow-detail.md](references/workflow-detail.md#execution-log-format).

**Known issues.** Log every item the run defers as `[CARRIED]`: slice review items that don't block (LOW reuse findings, changed mitigations that still cover their risk), items that live outside the repo, items the user defers at a STOP, and final verification's follow-ups. Together these entries are the session's known issues. Pass them to every later slice review, so the reviewers don't report them again, and to final verification. List them wherever the session reports what it left open: the session artifact's Outcome and the post-execution prompt.

## Workflow

### 1. Identify the Epic

Detect the active tracker and find the target epic:

1. Run `yx list --format json` — if it succeeds → **YAKS mode**
2. Run `ls .beads/config.yaml` — if it exists → **BEADS mode**
3. Otherwise → **NATIVE mode** (use `TaskList`)

The tracker is an infrastructure detail — agent isolation, TDD gates, and execution log are identical across all three modes.

The slice review needs the plan and research artifact paths that `/plan-tasks` recorded in the epic's context. In yaks, run `yx context --show "{epic id}"`; in beads and native, read the epic's description. If they are missing, use `.light/sessions/{topic}-plan.md` and `.light/sessions/{topic}-research.md`.

**If no task graph exists** (no epic or tasks found in the detected tracker), invoke `Skill: plan-tasks` to create one. STOP after plan-tasks completes — the user will re-run `/implement`.

If resuming a previous session, this step is the same — the readiness computation skips done tasks automatically.

### 2. Orchestration Loop

This is the core execution loop. It runs until all tasks in the epic are done or an unrecoverable error occurs.

**Clean start:** on a fresh run (not a resume) whose `commit:` policy commits, STOP before the loop if tracked files outside `.light/` and `.beads/` have uncommitted changes (workflow-detail.md, Commits).

**File tracking:** Maintain running lists of `files_created` and `files_modified` throughout the loop. After each agent completes, parse its report for `Files created:`, `Files created/modified:`, and `Files modified:` lines and append paths to the appropriate list; add the files of the orchestrator's own `[WRITE]` entries too. These lists feed into the session manifest (step 5b).

```
Loop:
  a. Compute ready tasks (see Readiness Computation below)
  b. If no ready tasks and non-done tasks remain → escalate to user
  c. If no ready tasks and all tasks are done → proceed to final verification
  d. For each ready task:
     - Read task context (see tracker-specific command below)
     - Determine agent type from field: agent-type
     - Dispatch Task with agent prompt built from task context
     - If multiple ready tasks: dispatch in parallel (single message, multiple Task calls)
  e. Wait for agent(s) to complete
  f. For each completed agent, update files_created / files_modified from its report, then act on
     its outcome per the Gate Outcomes table in workflow-detail.md. In short:
     - PASS → mark done (RED: first confirm the failure matches the task's RED gate)
     - VALIDATE PASS → first add the phase's slice review task (see Slice Review)
     - RED or no-test gate FAIL → STOP, report to user, leave the task open
     - GREEN FAIL, or a remediation ALL PASS / STILL FAILING → mark done; validation runs next
     - TEST-DEFECT → TEST-DEFECT Route
     - SLICE FAIL → route its items (see Slice Review)
     - VALIDATE failures: behavior or type-check → Remediation; else lint → Lint Fast Path;
       else only FLAKY/environmental → STOP and ask
     Before each "mark done", commit if the policy calls for it (g). Act on every agent in a
     parallel batch before stopping
  g. Commit per the `commit:` line in the epic context (workflow-detail.md, Commits):
     `per-task` before each task is marked done, `per-group` before a group's last task is
     (a journey fragment commits once, at its last validate), `none`/absent never. Only the
     orchestrator commits, staging only that commit's files; it stops if the index already
     holds staged files
  h. Loop back to (a)
```

**Tracker commands for step (d) read context and step (f) mark done:**

| Action | YAKS | BEADS | NATIVE |
|--------|------|-------|--------|
| Read context | `yx context --show "{id}"` | `Skill: beads:show "{id}"` | `TaskGet {id}` |
| Read epic context (`commit:`, acceptance criteria) | `yx context --show "{epic id}"` | `Skill: beads:show "{epic-id}"` | `TaskGet {epic id}` |
| Mark done | `yx done "{id}"` | `Skill: beads:close "{id}"` | `TaskUpdate {id} completed` |
| List/progress | `yx list` | `Skill: beads:list` | `TaskList` |

See [workflow-detail.md](references/workflow-detail.md) for agent prompt templates and dispatch details.

### Readiness Computation

**YAKS and NATIVE:** Parse the task list for the epic and apply these rules:

1. **Extract phase prefix** from each top-level child's name (e.g., `P2` from `P2-Core-Logic`)
2. **Group by prefix number**: P1 group, P2 group, etc.
3. **A group is active** when ALL yaks in ALL lower-numbered groups are done
4. **Within an active group**:
   - **Leaf task** (no children): ready if state != `done`
   - **Parent task** (has children): first child by name sort with state != `done` is ready
5. **Collect all ready tasks** across all active groups → dispatch in parallel

**BEADS:** Use `Skill: beads:ready` — it returns the set of ready tasks directly, replacing the in-skill computation above.

This enables parallel dispatch across independent phase groups while enforcing sequential ordering within TDD triplets.

#### Dispatching Agents

For each ready task, build the agent prompt from its context:

1. Read the task context via the tracker-specific command above
2. The context contains the full Agent Context — file paths, test specs, commands, gates, constraints
3. Dispatch via `Task` tool using the registered agent type matching the task's `agent-type` field (e.g., `subagent_type: praxis:agent-test`)
4. The agent does NOT need to read the plan file — the task context is self-contained

#### Parallel Dispatch

When readiness computation returns multiple tasks, dispatch them all in a **single message with multiple `Task` tool calls**. TDD phases can't parallelize internally (Implement needs Write Test's output on disk), but independent phases parallelize across each other automatically via the naming convention.

#### Slice Review

When a validate task passes VALIDATE (`03-validate` or a re-validation), add `06-slice-review` (agent-type `slice-review`) to its phase group before marking the validate task done, unless the group already has one. It is then the group's only open task, so it runs next. Its context records the phase group, the phase diff, the plan and research paths, and the known issues so far. When it is ready, dispatch both reviewers in one message:

1. `praxis:reuse-simplify-reviewer` — the phase diff, the research artifact's `### Reuse candidates` if a research artifact exists, and the known issues
2. `praxis:technical-project-manager` with `mode: slice-check` and the phase group name — it reports nothing to check when the plan tags no mitigation to the group

The SLICE gate passes when neither reports a remediation item: a HIGH or MEDIUM reuse finding, or an entry under the TPM's Remediation. Route each item by what fixing it touches. If it is implementation only, it goes to `07-slice-remediate-attempt-{M}` (`agent-remediate`); `08-slice-revalidate-attempt-{M}` then runs the full suite and `09-slice-verify-attempt-{M}` re-checks the items, with the same 2-attempt cap as Remediation. If it touches a test, STOP and ask the user, because remediation never edits tests. If it lives outside the repo (a runbook step, a metric), log it `[CARRIED]`. A failed review or verify task stays open until every item has one of these routes. In beads, make the next phase depend on each new terminal slice task before closing the task it follows. See [workflow-detail.md](references/workflow-detail.md#slice-review) for the procedure, contexts and tracker commands.

#### Remediation

When Agent 3 (Validate) finds behavior or type-check failures, create `04-remediate-attempt-{N}` and `05-revalidate-attempt-{N}` under the same phase group and mark the failed validate done. Attempts are numbered per phase group, TEST-DEFECT claims included; when `N` would exceed 2, **STOP — ask the user**. See [workflow-detail.md](references/workflow-detail.md#remediation) for the procedure, context template, and per-tracker commands.

#### Lint Fast Path

When only lint fails, the orchestrator runs the formatter itself (logged `[WRITE]`) and re-dispatches the validate task instead of dispatching agent-remediate. Lint still failing only in test files stops for the user, since no implementation agent may edit tests. See [workflow-detail.md](references/workflow-detail.md#lint-fast-path).

### 3. Report Progress

After each task completes, report status using the tracker list command:
```markdown
**Progress Update:**
- [done] P1-Schema-Setup
- [done] P2-Core-Logic / 01-write-tests
- [done] P2-Core-Logic / 02-implement
- [done] P2-Core-Logic / 03-validate
- [wip]  P2-Core-Logic / 06-slice-review (dispatched)
- [todo] P3-Repository-Layer (waiting for P2)
```

### 4. Final Verification

After all tasks in the epic are done:
1. Run the project's full test suite one final time, and each journey through its spec command (which builds first when needed)
2. **Plan check.** Dispatch `praxis:technical-project-manager` with `mode: review`, passing the plan path, the epic's acceptance criteria, the run's diff (`git diff {run base} -- {files_modified}`, plus `{files_created}` read in full; run base as in workflow-detail.md, Slice Review) and the known issues. It checks every phase's mitigations and every acceptance criterion, including `no-test` phases, which get no slice review. Pass `[deploy]` criteria as pending: no diff can prove them, so they never count as not met. If its merge path is Block or an acceptance criterion is not met, **STOP**: show the user its `## Decision` and ask how to proceed. Otherwise, log each follow-up that isn't already a known issue as `[CARRIED]`.
3. **Deployed checks.** A criterion tagged `[deploy: {task}]`, or one only a real host, account or production run can prove, is pending until that run passes. Don't close the epic while one is pending: make it depend on each named user task (create any that is missing; without tracker dependencies, record them in the epic context) and list the pending criteria in the Outcome
4. Report the agent execution summary (tasks closed, remediations, known issues, pending deployed checks)

Check plannotator availability: `Bash: plannotator --help`

**If available:** Run `plannotator review` via Bash to open the full git diff in the browser code review UI. Wait for the result:
- **"LGTM" returned:** Proceed to the next-steps prompt.
- **Feedback returned:** Address each item — fix code, NOT tests (log `[WRITE]` and add the files to the file lists). Re-run the full test suite after fixes. Then re-run `plannotator review`. Repeat until LGTM.

**If unavailable:** Skip browser review; proceed to next-steps prompt.

### 5. Write Session Artifact

After final verification passes, write a single session artifact to `.light/sessions/YYYY-MM-DD-{topic}.md`. This is the ONLY persistent artifact from the entire research → plan → implement flow.

**Required sections:**
- **Research Summary** — Key findings from the plan's inline research section (or "No research phase" if skipped)
- **Plan Summary** — Phases, acceptance criteria, architectural decisions
- **Execution Log** — Agent dispatches, gate results, remediations (from `.light/sessions/YYYY-MM-DD-{topic}-execution.md`)
- **Outcome** — Final test suite result, acceptance criteria status (pending `[deploy]` criteria with the user tasks that prove them), the plan check's merge path, and the known issues (`[CARRIED]` entries)
- **RED evidence** (last) — one line per RED gate PASS (not repair N/A lines): `{task} | {decisive error line} | {test/spec file:line}`, ready to paste into the PR description. Plans, task graphs and execution logs stay out of the code repo (they live in `.light/` and the tracker); only this distilled block goes into the PR

Use kebab-case for the topic slug (e.g., `2026-03-07-add-discount-codes.md`).

### 5b. Write Session Manifest

After writing the session artifact, write (or overwrite the pre-commit draft of) a JSON manifest to `.light/sessions/YYYY-MM-DD-{topic}.manifest.json` using the same topic slug. This enables automated commit-time verification that the lightfactory workflow was followed. See [session-manifest.md](references/session-manifest.md) for the full schema and field reference.

Build the manifest from data collected during orchestration:
- **`files_created` / `files_modified`** — from the running file lists maintained in step 2
- **`workflow_steps`** — check if `.light/sessions/{bare-topic}-research.md` exists (note: research artifacts use the bare topic without the `YYYY-MM-DD-` date prefix) → include `"research"`; always include `"plan"` and `"implement"`
- **`gates`** — count RED/GREEN/VALIDATE passes from the execution log (RED gate N/A lines excluded)
- **`phases_completed` / `total_phases`** — from the task graph state
- **`test_suite_passed`** — from final verification (step 4)

### 6. Post-Execution Recommendations

Use `AskUserQuestion` to present:

```
Code complete. All {N} tasks done, tests passing.
{When P > 0: P acceptance criteria wait on a deployed check ({user task ids}). The epic stays open until they pass.}
Session artifact: .light/sessions/YYYY-MM-DD-{topic}.md

What would you like to do?

1. Code review — final pass over the whole diff, starting with the {K} known issues
2. Simplify — refine recently modified code for clarity and maintainability
3. Reflect — extract learnings to improve skills, hooks, CLAUDE.md
4. Commit (anything the `commit:` policy left uncommitted) and push — run /commit
```

## Agent Isolation Discipline

**CRITICAL:** The three-agent pattern exists to maintain honest separation between tests and implementation.

### Rules

1. **Agent 1 writes tests only** — never implementation code
2. **Agent 2 writes implementation only** — never modifies test files
3. **Agent 3 and the slice reviewers modify nothing** — they only check and report (validate's run logs under `.light/` only)
4. **Agent 2-R fixes implementation only** — never modifies test files
5. **Each agent starts fresh** — no shared context between agents
6. **Gate predictions stay test-side** — through task contexts, the RED gate signature reaches only agent-test; the RED gate profile reaches agent-test and agent-validate; neither reaches agent-impl or agent-remediate (Claude Code's own rule auto-loading is outside praxis's control)
7. **Tests change only through agent-test** — a test an implementation agent believes is wrong is reported as TEST-DEFECT and decided by the orchestrator ([TEST-DEFECT Route](references/workflow-detail.md#test-defect-route)); the orchestrator itself only formats tests in the lint fast path or restores a repair's `.orig` copy at the user's request

### RED and GREEN Gate Failures

A RED gate FAIL (tests passed, wrong-reason failure, or failed preflight) stops the run with the task left open for the user; it is never re-dispatched automatically. A GREEN FAIL goes to validation and then remediation, and a TEST-DEFECT goes through the TEST-DEFECT Route. Full handling: [Gate Outcomes](references/workflow-detail.md#gate-outcomes).

### VALIDATE Gate Definition

The VALIDATE gate is the validate task's test command plus the project's type-check and lint; all must exit 0. The test command is the task context's Full test command when it names one (inside an open e2e-journey fragment it excludes the journey spec; the fragment's last validate also runs its Journey spec command), otherwise the project's full suite. Type-check and lint always come from the project's `CLAUDE.md` (or `package.json` / equivalent build file).

Example for a TypeScript/Bun project: `tsc --noEmit && vitest run && biome check .`
Example for a Python project: `mypy . && pytest && ruff check .`

## Session Recovery

**YAKS:** Run `yx list --format json` for the epic and recompute readiness. Done tasks = completed work; ready tasks = next to dispatch; waiting tasks = predecessors not yet done. No special recovery logic needed.

**All trackers:** append to the existing execution log and rebuild the file lists, and each task's files still to commit, from its `files:` and `[WRITE]` entries (workflow-detail.md, Execution Log Format). A ready task whose last log entry is `[GATE FAIL]` or `[BLOCKED]` waits for the user's decision instead of being re-dispatched. A remediation or upheld TEST-DEFECT claim the log shows stopped part-way is finished first (workflow-detail.md, TEST-DEFECT Route step 5 and Remediation).

**BEADS:** Same as YAKS — use `Skill: beads:list` and `Skill: beads:ready`. Bead state persists cross-session.

**NATIVE:** Native tasks are session-scoped only — they do not persist across Claude Code sessions. On recovery, recreate the task list from the session artifact at `.light/sessions/` or the plan file, then resume the orchestration loop.

## Anti-Patterns to Avoid

- **Don't let agents share context** — each agent starts from the task context and files on disk
- **Don't skip Agent 3** — validation catches regressions in other tests
- **Don't modify tests during implementation** — tests define the contract
- **Don't read the plan file during execution** — task contexts are self-contained. The slice review reads only the `## Risks & Mitigations` rows for the phase that just finished; final verification's plan check reads the whole plan.
- **Don't improvise beyond the plan** — stick to the tasks or update them explicitly
- **Don't run agents in background** — synchronous dispatch ensures ordering
- **Don't treat a lint-only VALIDATE failure as a full remediation event** — use the lint fast path
