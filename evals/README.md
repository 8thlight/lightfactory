# Ticket evals

Compares the praxis RPI workflow on real tickets against two baselines: a one-shot prompt, and a one-shot prompt with a self-review loop. Every variant's main session uses the same model. The RPI variant's subagents run on the models praxis pins for them. Hidden tests grade correctness. An LLM judge scores change quality and test quality.

This directory holds the ticket cases, the harness that prepares and grades them, the variant runner, the judge and the results.

## Layout

```
evals/
├── cases/
│   ├── KAFKA-20873/          # case.json, ticket.md (JIRA text), ticket-scoped.patch
│   ├── KAFKA-21366/          # case.json, ticket.md (JIRA text and KIP-1388)
│   └── KAFKA-20998/          # case.json, ticket.md (JIRA text and the assignor's interface)
├── variants/
│   ├── run_variant.py            # run one variant on one case, headless and isolated
│   ├── policy.py             # isolation rules and prompts
│   ├── locks.py              # filesystem locks for the length of a run
│   ├── approver.py           # scripted AskUserQuestion answers
│   ├── approver.json         # approver rules
│   └── prompts/              # rpi-research, oneshot, self-review and the shared environment note
├── harness/
│   ├── cases.py              # prepare, grade and validate workspaces
│   └── test-timeout.gradle   # init script: JUnit timeouts in a separate thread
├── rubrics/
│   ├── change-quality.json   # C1-C5: requirement fit, scope, codebase fit, design, merge readiness
│   └── test-quality.json     # T1-T5: acceptance coverage, edge cases, behavior focus, assertion strength, suite fit
├── judge/
│   ├── judge.py              # CLI and library: scores one diff against one rubric
│   ├── assertion.py          # promptfoo python assertion wrapping judge.py
│   └── prompt.md             # judge prompt template
├── fixtures/smoke/           # synthetic case with planted defects, for a live check
├── results/<case>/           # results write-up and the run, grade and judge data behind it
└── tests/                    # unit tests, no API calls
```

## Cases

A case is a real ticket pinned to two commits: `base_commit`, the parent of the merged fix, and `reference_commit`, the merged fix. `case.json` also lists the hidden tests:

- `suites`: named sets of fail-to-pass tests, which fail on the base and pass on the reference. The `primary` suite decides whether a candidate resolved the ticket. The other suites are reported beside it.
- `patches`: case-local patches applied to the reference test files after they are copied in. A patch can add a test that checks only what the ticket asks for.
- `pass_to_pass`: tests that pass on both. A failure here is a regression. Every suite's fail-to-pass tests are left out of this set.
- `pass_to_pass_files`: test files the reference fix leaves unchanged. They locate a pass-to-pass class's Gradle project and are not copied over.
- `coupled_tests`: reference tests that depend on the reference implementation's internals, such as a changed method signature. A correct fix can fail to compile against them, so the grader reports them and does not count them.

Pick tickets created after the variant model's training cutoff, so the fix cannot be in the training data. Give the variants only the ticket's summary and description. Comments often link the fix. A ticket that tracks a KIP also gets the KIP's text, because the KIP is the specification a contributor works from.

### KAFKA-20873

The ticket reports a deadlock in Kafka Streams between `removeStreamThread` and a `REPLACE_THREAD` uncaught-exception handler. The reference fix is apache/kafka PR 23004, merged to `trunk`. It changes `KafkaStreams.java` and `StreamThread.java` and adds tests in three classes.

- The PR's integration test, `AdjustStreamThreadCountTest.shouldNotReplaceFailedThreadWhoseShutdownWasInitiatedByRemoval`, drives the race through the public API. It also asserts that the failed thread is not replaced. That is a design choice the ticket does not state, and a fix that removes the deadlock but lets the replacement happen fails it. The `strict` suite runs this test as merged.
- `ticket-scoped.patch` adds `shouldNotDeadlockWhenRemovalRacesReplaceThreadHandler` to the same class. It drives the same race and asserts only what the ticket asks for: the removal returns the removed thread, and the client can still add and remove a thread afterwards. The `ticket` suite runs it, and it is the primary suite.
- The new unit tests in `KafkaStreamsTest` and `StreamThreadTest` mock `StreamThread.shutdown(...)` returning `boolean`. The reference fix changes that method from `void` to `boolean`, so these tests are coupled tests.
- On the base commit, both fail-to-pass tests reproduce the deadlock. `KafkaStreams.close()` then waits forever, until the class-level `@Timeout(600)` fails the test. Each hidden-test run on a candidate that still deadlocks takes about 20 minutes.
- The build needs JDK 25: `mise install java@temurin-25`.

### KAFKA-21366

The ticket tracks KIP-1388, which adds `ListGroupsOptions.requireCommittedOffsets(boolean)` and a `RequireCommittedOffsets` field in ListGroups v6. With the option set, the group coordinator lists only groups with at least one committed offset. `ticket.md` holds the JIRA text and the KIP converted to markdown. The reference fix is apache/kafka PR 24071. It changes the admin client, the request builder, the protocol JSON and the group coordinator, and adds tests in clients, core and group-coordinator.

- The `ticket` suite runs the PR's admin client, request, broker (`ListGroupsRequestTest`) and integration tests. They use only the interfaces the KIP names, so any fix that follows the KIP can pass them.
- A fix that marks ListGroups v6 as unstable fails the broker and integration tests. The KIP specifies v6 as a released version.
- The group coordinator tests call internals the reference fix adds, such as `OffsetMetadataManager.hasCommittedOffsets`, so they are coupled tests.
- On the base commit, the hidden test files do not compile, because `requireCommittedOffsets` does not exist. Validation therefore checks pass-to-pass tests on the reference only.

### KAFKA-20998

The ticket asks for a second built-in task assignor for Streams groups, named "balanced", translated from the classic protocol's HA assignor. Warm-up tasks and rack-aware standby placement are out of scope. The reference fix is apache/kafka PR 23419. It adds `BalancedTaskAssignor` (537 lines) in group-coordinator, adds `BalancedTaskAssignorTest` (25 tests), and generalizes the sticky assignor's JMH benchmark. It does not register the assignor as a built-in.

- The hidden tests construct `BalancedTaskAssignor` by name. `ticket.md` adds an Interface section to the JIRA text that names the class, its package, the `TaskAssignor` interface and the name `"balanced"`. Without it, no fix could compile against the tests.
- The `ticket` suite (14 tests) checks what the ticket and the classic algorithm imply: even stateful load per member across processes, each subtopology's tasks spread over processes, standbys only for stateful tasks and never on the active task's process, and stateless tasks placed by total load.
- The `strict` suite (10 tests) checks the PR's own design choices: placement across processes ignores the previous assignment and reported offsets, tasks stay on their current member within a process, results do not depend on member order, and each round of the within-process spread levels the members' counts.
- One test asserts the exact text of an INFO log line, so it is a coupled test.
- The ticket also asks for JMH benchmarks. No hidden test covers them. The judge sees whether a candidate adds one.

## Harness

`harness/cases.py` keeps a blobless mirror of each repo and all run workspaces under `~/.cache/lightfactory-evals`. Override the location with `EVAL_HOME`.

1. `prepare <case> <label>` exports the repo at `base_commit` into `runs/<case>/<label>/workspace`, as a new git repo with one commit. The workspace contains no later history, so neither the fix nor the PR's tests are reachable from it. The reference diff, the ticket and the PR's test files go in `runs/<case>/<label>/reference`, outside the workspace.
2. A variant works in the workspace.
3. `grade <case> <label>` writes `grade/candidate.diff` (commits, edits and untracked files, against the base). It then copies the workspace to `grade/tree` and runs, in order:
   1. the test classes the candidate changed, as the candidate left them;
   2. the hidden tests, `repeats` times, with the PR's test files copied over and the case's patches applied;
   3. the coupled tests.

   Results go to `grade/grade.json`. Gradle output streams to `grade/*.log`, so `tail -f` shows progress. A candidate resolves the case when every fail-to-pass test in the primary suite passes in every repeat.

   Every Gradle run applies `harness/test-timeout.gradle`. It runs JUnit timeouts in a separate thread, so a deadlocked test fails and the run continues. It also gives tests without a `@Timeout` annotation a default timeout (`test_timeout` in `case.json`, default `5m`).
4. `validate <case>` grades the untouched base and the reference fix. It fails if any suite's fail-to-pass test passes on the base, if the reference does not pass every suite, or if a pass-to-pass test fails on the reference. Hidden test files can fail to compile against the base, so the base's pass-to-pass results do not count.

The harness names a test class from its file's `package` declaration. Kafka's Scala tests live under paths such as `core/src/test/scala/integration/kafka/api/` with package `kafka.api`, so the path alone gives the wrong name.

Run `validate` once per new case before using it.

```bash
python3 evals/harness/cases.py validate KAFKA-20873
python3 evals/harness/cases.py prepare KAFKA-20873 rpi-1
python3 evals/harness/cases.py grade KAFKA-20873 rpi-1
```

The harness runs Gradle on the host. Grading needs no isolation. The variant runner isolates the variants.

## Variant runner

`variants/run_variant.py` runs one variant on one case through the Claude Agent SDK, then optionally grades it. Every variant gets the same main-session model, ticket and environment note. `variants/prompts/` holds the prompts.

- `rpi` loads `plugins/praxis` and sends three prompts in one session, as a user would type them: `/praxis:research` with the ticket, then `/praxis:plan-tasks`, then `/praxis:implement`. Before each phase the runner checks `.light/sessions/`. It skips a phase whose artifact already exists, because the skills can hand off to the next phase themselves.
- `oneshot` is plain Claude Code with no plugin, prompted to fix the ticket and include tests.
- `oneshot-review` sends the `oneshot` prompt, then up to 3 review turns (`variants/prompts/self-review.md`). Each review turn asks the model to review its change as a strict maintainer, run the tests and fix what it finds. A turn that ends with `NO FURTHER CHANGES` ends the loop. This variant spends extra compute without the praxis workflow, so it separates the effect of the workflow from the effect of more turns.

The `rpi` variant runs the praxis model mix, which is what praxis users get. The main session uses `--model`. Each praxis subagent uses the model its definition in `plugins/praxis/agents/` pins: `agent-test`, `agent-impl` and `agent-no-test` run on Sonnet, `agent-validate` on Haiku, and `technical-project-manager`, `reuse-simplify-reviewer` and `agent-remediate` on Opus. The comparison is praxis with that mix against a single model. `run.json` records tokens and cost per model.

The research prompt asks for research on the change the ticket needs, not for a fix. When the first prompt said "Fix the following ticket" and started with `/praxis:research`, Opus wrote a short research note and then implemented the fix directly, skipping planning and the TDD agents.

```bash
uv run --with claude-agent-sdk python evals/variants/run_variant.py KAFKA-20873 rpi rpi-1 --grade
uv run --with claude-agent-sdk python evals/variants/run_variant.py KAFKA-20873 oneshot oneshot-1 --grade
uv run --with claude-agent-sdk python evals/variants/run_variant.py KAFKA-20873 oneshot-review oneshot-review-1 --grade
```

A turn can end while background subagents or shells still run. When one finishes, the session injects a turn that reports it, and the model continues there. The runner reads on until no background task runs and no finished task's turn is pending, then sends the next phase. It records each wait in the transcript as `waiting_for_background_tasks`.

`--model` defaults to `claude-opus-5-5`. `--effort` applies to whichever variant runs, so pass the same value to every variant. Each run is capped at `--max-budget-usd` (default 100) and `--wall-hours` (default 4). Each run starts with no Gradle daemon running.

### Scripted approvals

The RPI skills stop for a user at several points: research depth, research review, the hand-off to planning, plan approval, and the post-implementation menu. The runner answers each `AskUserQuestion` call with `variants/approver.py`:

1. A rule in `variants/approver.json` matches the question text. The post-implementation menu gets "Stop here", which ends the run. The rule matches "Implementation complete" and a summary that says the ticket "is implemented" and asks "What next?". When the menu offers no "Stop here" option, the approver sends it as free text.
2. Otherwise the approver picks the option marked recommended.
3. Otherwise it picks the first option.

When a turn ends on a plain-text question, the runner replies "Proceed with your recommendation." It does this at most 3 times per run. Every variant gets the same approver and the same continuation rule.

Picking the recommended option means the workflow approves its own proposals. An answer can decide a graded outcome. In the KAFKA-20873 phased run, the approver accepted a proposal to let the replacement thread start, which is what the strict suite rejects.

### Isolation

A variant may read and write its own workspace. It may not read anything that could hold the fix or a hint of it:

- `EVAL_HOME` outside the workspace: the reference diff and tests, the repo mirror, and other runs' workspaces. A `validate-reference` workspace, for example, holds the merged fix.
- This repo, which holds the case definitions, hidden-test patches and results write-ups. The `rpi` variant may read `plugins/praxis`, which it loads.
- `~/.claude` and Claude Code's temp root (`/tmp/claude-<uid>`), which hold the transcripts and scratch files of every earlier session. That includes earlier eval runs and the sessions that built the cases.

The run's own session files stay readable: Claude Code saves large tool output under `~/.claude/projects/<workspace slug>/` and the temp root, and the agent reads it back. The runner deletes those two folders before a run starts, so a rerun with `--force` cannot read the earlier attempt. Everything else outside the denied roots stays readable, such as JDKs, the Gradle cache and system files.

Four layers enforce this:

- **Filesystem locks, enforced by the OS** (`variants/locks.py`). For the length of the run, the runner sets mode 000 on the mirrors, on every other run directory, and on the run's own `reference/` directory. No process the variant starts can read them, Gradle included. The original modes go to `variant/locks.json`, and the runner restores them when the run ends. If a run is killed first, restore them with `python3 evals/variants/run_variant.py unlock <case> <label>`.
- **A PreToolUse hook** (`make_fence_hook` in `variants/run_variant.py`, rules in `variants/policy.py`). It checks every tool call, including Read, Grep and Glob and the calls subagents make, against the denied roots. For Bash it checks absolute paths, `~` and `$HOME` paths, and relative paths that climb with `..`, resolved against the shell's working directory and any `cd` earlier in the command. It also refuses commands that reach the network: `curl`, `wget`, `gh`, `ssh`, `git fetch`/`clone`/`ls-remote`, package installs and any `http(s)://` URL. `run.json` counts the calls the hook saw in `hook_calls`.
- **The permission callback**, which applies the same rules to the calls that ask for permission and answers `AskUserQuestion`. It never sees Read, Grep or Glob, because those do not ask for permission. That is why the hook carries the fence.
- **Disabled tools:** WebFetch and WebSearch.

The hook checks text, not the OS. The locks are on files the variant's own user owns, so a variant could restore their modes. A Bash command could reach a denied root through a variable other than `$HOME`, a symlink it creates, or a program that opens the path itself. A language runtime's HTTP client with no literal URL gets past the network rule. The hook resolves relative paths against the session's starting folder, not the shell's current folder. A command that climbs with `..` from a subfolder it `cd`-ed into in an earlier Bash call can be denied although it stays inside the workspace. The model then retries another way. `denials.jsonl` and the transcript record every call, so a slip is visible in review. Running each variant as a separate OS user, or in a container with only the workspace and the Gradle cache mounted, would close these gaps.

A fresh `CLAUDE_CONFIG_DIR` per run would also hide earlier sessions, but Claude Code ties the login to the config folder, so a fresh one starts logged out.

The Claude Code sandbox is not used. Inside it, one process cannot connect to another over 127.0.0.1. Gradle's worker processes connect to the daemon that way, so no Gradle test task can run. A daemon started inside the sandbox keeps that restriction, which is why each run stops all Gradle daemons first.

Run variants one at a time. The locks hide the mirror and other runs' references, so grading or validating anything else during a variant run fails.

The runner keeps the user's Claude configuration out of the run. It loads project settings only, sets `CLAUDE_CODE_DISABLE_CLAUDE_MDS=1` and `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`, and turns off claude.ai connectors and MCP servers. `setting_sources` alone does not stop `~/.claude/CLAUDE.md` from loading. The switch also skips the repo's own `CLAUDE.md` files, for every variant equally. Kafka's `AGENTS.md` does not load either way.

### Workflow fidelity

A model can read a skill and choose not to follow it. In a Haiku smoke run of the RPI variant, the model received `/praxis:research` and wrote that it skipped the research artifact and plan because the change was small. `run.json` therefore records a `workflow` trace: the skills invoked, the subagents dispatched by type, and the files in `.light/sessions/`. Every RPI run counts as an RPI result, whether or not the trace shows all three phases. Dropping runs that skipped the workflow would remove the variant's failures and bias the comparison. Report the trace beside the result.

### Output

`runs/<case>/<label>/variant/` holds:

- `prompt.md`;
- `transcript.jsonl`, every SDK message;
- `approvals.jsonl`, each question with its scripted answer and the reason for that answer;
- `denials.jsonl`, each refused tool call;
- `run.json`, with wall time, cost, tokens and cost per model (`model_usage_sum_of_results`), turns, continuations, approvals, denials, the calls the hook and callback saw, and the workflow trace. `results` keeps each SDK result, including its token usage.

`total_cost_usd` is the SDK's client-side estimate and includes subagents. Claude Code computes it from each model's token counts at list price, so it is a list-price equivalent, not a billed amount (see Cost). Each SDK result reports only its own query: a 1-turn plan prompt in the KAFKA-21366 RPI run reported 1 turn and 125 output tokens. The run's cost is therefore `cost_usd_sum_of_results`, and `model_usage_sum_of_results` splits it by model. `cost_usd_last_result` covers only the last prompt, so it matches the run's cost only when the run sent one prompt.

## How the judge scores

Each rubric has five dimensions scored 1 to 5, with anchors at 1, 3 and 5. Neither rubric covers correctness, because the hidden tests measure it.

1. `judge.py` removes `.light/`, `.yaks/`, `.beads/` and `.claude/` sections from the candidate diff, so the judge cannot tell which variant produced it.
2. The judge sees the ticket, the base-commit files the change touches (optional), the candidate diff and the merged reference diff. The prompt labels the reference as one acceptable solution.
3. The judge runs 3 times. Each run must give `path:line` evidence and a score for every dimension. A run that misses either is discarded. Fewer than 2 valid runs fails the judgment.
4. The result keeps the median per dimension and the spread across runs. A spread above 1 adds an `unstable:<dimension>` flag, which means that dimension's anchors need tightening.
5. If the candidate diff adds no test files, the test-quality rubric scores 1 on every dimension, flags `no-tests` and skips the judge call.

The judge runs `claude -p` in an empty temp directory with tools and MCP servers disabled. It loads project settings only, which an empty directory has none of, and sets the same `CLAUDE_CODE_DISABLE_CLAUDE_MDS` and `CLAUDE_CODE_DISABLE_AUTO_MEMORY` switches as the variants, so `~/.claude/CLAUDE.md`, user plugins and user hooks stay out. The output records the judge's cost and its token totals. It uses structured output against a schema generated from the rubric. The model and effort default to `claude-fable-5-2` and `high`. Override them with `EVAL_JUDGE_MODEL` and `EVAL_JUDGE_EFFORT`, or with `--model` and `--effort`. Pin one value for a whole comparison. The CLI exposes no temperature setting, so repeated runs and the median absorb the variance.

## Running

Score one diff:

```bash
cd evals/fixtures/smoke
python3 ../../judge/judge.py --rubric change-quality \
  --ticket ticket.md --candidate candidate.diff --reference reference.diff
```

Add `--context <file>` to pass base-commit file contents. The output is JSON with per-dimension medians, spreads, evidence, the mean, the judge's list-price-equivalent cost and its token totals.

Print a rubric for human scorers:

```bash
python3 evals/judge/judge.py --rubric test-quality --print-rubric
```

Run the unit tests:

```bash
uv run --with pytest pytest evals/tests
```

## Promptfoo assertion

```yaml
assert:
  - type: python
    value: file://../judge/assertion.py
    config:
      rubric: change-quality
      threshold: 3
```

The provider output is the candidate diff, either raw or as JSON with a `diff` key. Test vars `ticket` and `reference_diff` are file paths. `context_file` is optional. The assertion reports the rubric mean under `namedScores`, and each dimension as a component result with metric `<rubric>/<dimension>`.

## Cost

Every cost in these docs and in `results/` is a list-price equivalent. Claude Code reports `total_cost_usd` at the end of each session. It computes that figure on the client from the session's input, output, cache-write and cache-read tokens per model, at list prices, including subagents. The variant runner and the judge record that figure as reported. It is not what a run bills. On a Claude subscription a run uses plan allowance, not per-token charges. On an API key, the Console's usage report is the billed amount, and nobody has yet compared it with this estimate. Use the figures to compare compute between variants, such as one variant spending 11 times another.

One judge run on the smoke fixture cost about $0.25 with `claude-fable-5-2` at high effort. On the KAFKA-20873 diffs, without base-file context, a run cost about $0.37, on the larger KAFKA-21366 diffs about $0.60, and on the KAFKA-20998 diffs about $0.78. Two rubrics times 3 runs times 60 candidate diffs comes to at least 360 judge calls.

## Calibration

Calibrate before trusting the scores:

1. Two engineers score 10 diffs blind, using `--print-rubric` output.
2. Compare their scores with the judge medians. Aim for at least 80% of judge scores within 1 point of the human mean on each dimension.
3. Rewrite the anchors of any dimension below that bar, then rescore.
4. Freeze the rubrics and the judge model for the comparison run.
