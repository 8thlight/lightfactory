# Ticket evals

Compares the praxis RPI workflow against a one-shot prompt on real tickets, using the same model in both arms. Hidden tests grade correctness. An LLM judge scores change quality and test quality.

This directory holds the judge, the ticket cases, and the harness that prepares and grades them. The arm runners are not built yet.

## Layout

```
evals/
├── cases/
│   └── KAFKA-20873/          # case.json, ticket.md (JIRA text), ticket-scoped.patch
├── arms/
│   ├── run_arm.py            # run one arm on one case, headless and isolated
│   ├── policy.py             # isolation rules and prompts
│   ├── locks.py              # filesystem locks for the length of a run
│   ├── approver.py           # scripted AskUserQuestion answers
│   ├── approver.json         # approver rules
│   └── prompts/              # rpi-research, oneshot and the shared environment note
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
- `coupled_tests`: reference tests that depend on the reference implementation's internals, such as a changed method signature. A correct fix can fail to compile against them, so the grader reports them and does not count them.

Pick tickets created after the arm model's training cutoff, so the fix cannot be in the training data. Give the arms only the ticket's summary and description. Comments often link the fix. A ticket that tracks a KIP also gets the KIP's text, because the KIP is the specification a contributor works from.

### KAFKA-20873

The ticket reports a deadlock in Kafka Streams between `removeStreamThread` and a `REPLACE_THREAD` uncaught-exception handler. The reference fix is apache/kafka PR 23004, merged to `trunk`. It changes `KafkaStreams.java` and `StreamThread.java` and adds tests in three classes.

- The PR's integration test, `AdjustStreamThreadCountTest.shouldNotReplaceFailedThreadWhoseShutdownWasInitiatedByRemoval`, drives the race through the public API. It also asserts that the failed thread is not replaced. That is a design choice the ticket does not state, and a fix that removes the deadlock but lets the replacement happen fails it. The `strict` suite runs this test as merged.
- `ticket-scoped.patch` adds `shouldNotDeadlockWhenRemovalRacesReplaceThreadHandler` to the same class. It drives the same race and asserts only what the ticket asks for: the removal returns the removed thread, and the client can still add and remove a thread afterwards. The `ticket` suite runs it, and it is the primary suite.
- The new unit tests in `KafkaStreamsTest` and `StreamThreadTest` mock `StreamThread.shutdown(...)` returning `boolean`. The reference fix changes that method from `void` to `boolean`, so these tests are coupled tests.
- On the base commit, both fail-to-pass tests reproduce the deadlock. `KafkaStreams.close()` then waits forever, until the class-level `@Timeout(600)` fails the test. Each hidden-test run on a candidate that still deadlocks takes about 20 minutes.
- The build needs JDK 25: `mise install java@temurin-25`.

## Harness

`harness/cases.py` keeps a blobless mirror of each repo and all run workspaces under `~/.cache/lightfactory-evals`. Override the location with `EVAL_HOME`.

1. `prepare <case> <label>` exports the repo at `base_commit` into `runs/<case>/<label>/workspace`, as a new git repo with one commit. The workspace contains no later history, so neither the fix nor the PR's tests are reachable from it. The reference diff, the ticket and the PR's test files go in `runs/<case>/<label>/reference`, outside the workspace.
2. An arm works in the workspace.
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

The harness runs Gradle on the host. Grading needs no isolation. The arm runner isolates the arms.

## Arm runner

`arms/run_arm.py` runs one arm on one case through the Claude Agent SDK, then optionally grades it. Both arms get the same model, ticket and environment note. `arms/prompts/` holds the prompts.

- `rpi` loads `plugins/praxis` and sends three prompts in one session, as a user would type them: `/praxis:research` with the ticket, then `/praxis:plan-tasks`, then `/praxis:implement`. Before each phase the runner checks `.light/sessions/`. It skips a phase whose artifact already exists, because the skills can hand off to the next phase themselves.
- `oneshot` is plain Claude Code with no plugin, prompted to fix the ticket and include tests.

The research prompt asks for research on the change the ticket needs, not for a fix. When the first prompt said "Fix the following ticket" and started with `/praxis:research`, Opus wrote a short research note and then implemented the fix directly, skipping planning and the TDD agents.

```bash
uv run --with claude-agent-sdk python evals/arms/run_arm.py KAFKA-20873 rpi rpi-1 --grade
uv run --with claude-agent-sdk python evals/arms/run_arm.py KAFKA-20873 oneshot oneshot-1 --grade
```

`--model` defaults to `claude-opus-5-5`. `--effort` applies to whichever arm runs, so pass the same value to both. Each run is capped at `--max-budget-usd` (default 100) and `--wall-hours` (default 4). Each run starts with no Gradle daemon running.

### Scripted approvals

The RPI skills stop for a user at several points: research depth, research review, the hand-off to planning, plan approval, and the post-implementation menu. The runner answers each `AskUserQuestion` call with `arms/approver.py`:

1. A rule in `arms/approver.json` matches the question text. The post-implementation menu gets "Stop here", which ends the run.
2. Otherwise the approver picks the option marked recommended.
3. Otherwise it picks the first option.

When a turn ends on a plain-text question, the runner replies "Proceed with your recommendation." It does this at most 3 times per run. Both arms get the same approver and the same continuation rule.

### Isolation

An arm may use its own workspace and anything outside `EVAL_HOME`. Everything else under `EVAL_HOME` is blocked: the reference diff and tests, the repo mirror, and other runs' workspaces. A `validate-reference` workspace, for example, holds the merged fix. Three layers enforce this:

- **Filesystem locks, enforced by the OS** (`arms/locks.py`). For the length of the run, the runner sets mode 000 on the mirrors, on every other run directory, and on the run's own `reference/` directory. No process the arm starts can read them, Gradle included. The original modes go to `arm/locks.json`, and the runner restores them when the run ends. If a run is killed first, restore them with `python3 evals/arms/run_arm.py unlock <case> <label>`.
- **The permission callback** (`arms/policy.py`). It refuses file tools on paths under `EVAL_HOME` outside the workspace. It refuses Bash commands that name such paths, and Bash commands that reach the network (`curl`, `wget`, `gh`, `ssh`, `git fetch`/`clone`/`ls-remote`, package installs, any `http(s)://` URL).
- **Disabled tools:** WebFetch and WebSearch.

The network rule is a check on command text, not an OS barrier. An agent could get past it, for example with a language runtime's HTTP client and no literal URL in the command. `denials.jsonl` and the transcript record every command, so a slip is visible in review.

The Claude Code sandbox is not used. Inside it, one process cannot connect to another over 127.0.0.1. Gradle's worker processes connect to the daemon that way, so no Gradle test task can run. A daemon started inside the sandbox keeps that restriction, which is why each run stops all Gradle daemons first.

Run arms one at a time. The locks hide the mirror and other runs' references, so grading or validating anything else during an arm run fails.

The runner keeps the user's Claude configuration out of the run. It loads project settings only, sets `CLAUDE_CODE_DISABLE_CLAUDE_MDS=1` and `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`, and turns off claude.ai connectors and MCP servers. `setting_sources` alone does not stop `~/.claude/CLAUDE.md` from loading. The switch also skips the repo's own `CLAUDE.md` files, for every arm equally. Kafka's `AGENTS.md` does not load either way.

### Workflow fidelity

A model can read a skill and choose not to follow it. In a Haiku smoke run of the RPI arm, the model received `/praxis:research` and wrote that it skipped the research artifact and plan because the change was small. `run.json` therefore records a `workflow` trace: the skills invoked, the subagents dispatched by type, and the files in `.light/sessions/`. Count an RPI run as RPI only when that trace shows research, planning and implementation.

### Output

`runs/<case>/<label>/arm/` holds:

- `prompt.md`;
- `transcript.jsonl`, every SDK message;
- `approvals.jsonl`, each question with its scripted answer and the reason for that answer;
- `denials.jsonl`, each refused tool call;
- `run.json`, with wall time, cost, turns, continuations, approvals, denials and the workflow trace.

`total_cost_usd` is the SDK's client-side estimate and includes subagents. `run.json` records the cost from each result. `cost_usd_last_result` assumes each result reports the session total. `cost_usd_sum_of_results` assumes each result reports only its own query.

## How the judge scores

Each rubric has five dimensions scored 1 to 5, with anchors at 1, 3 and 5. Neither rubric covers correctness, because the hidden tests measure it.

1. `judge.py` removes `.light/`, `.yaks/`, `.beads/` and `.claude/` sections from the candidate diff, so the judge cannot tell which arm produced it.
2. The judge sees the ticket, the base-commit files the change touches (optional), the candidate diff and the merged reference diff. The prompt labels the reference as one acceptable solution.
3. The judge runs 3 times. Each run must give `path:line` evidence and a score for every dimension. A run that misses either is discarded. Fewer than 2 valid runs fails the judgment.
4. The result keeps the median per dimension and the spread across runs. A spread above 1 adds an `unstable:<dimension>` flag, which means that dimension's anchors need tightening.
5. If the candidate diff adds no test files, the test-quality rubric scores 1 on every dimension, flags `no-tests` and skips the judge call.

The judge runs `claude -p` in an empty temp directory with tools and MCP servers disabled. It uses structured output against a schema generated from the rubric. The model and effort default to `claude-fable-5-2` and `high`. Override them with `EVAL_JUDGE_MODEL` and `EVAL_JUDGE_EFFORT`, or with `--model` and `--effort`. Pin one value for a whole comparison. The CLI exposes no temperature setting, so repeated runs and the median absorb the variance.

## Running

Score one diff:

```bash
cd evals/fixtures/smoke
python3 ../../judge/judge.py --rubric change-quality \
  --ticket ticket.md --candidate candidate.diff --reference reference.diff
```

Add `--context <file>` to pass base-commit file contents. The output is JSON with per-dimension medians, spreads, evidence, the mean and the judge cost.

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

One judge run on the smoke fixture cost about $0.25 with `claude-fable-5-2` at high effort. Real diffs and base-file context are larger. Two rubrics times 3 runs times 60 candidate diffs comes to at least 360 judge calls.

## Calibration

Calibrate before trusting the scores:

1. Two engineers score 10 diffs blind, using `--print-rubric` output.
2. Compare their scores with the judge medians. Aim for at least 80% of judge scores within 1 point of the human mean on each dimension.
3. Rewrite the anchors of any dimension below that bar, then rescore.
4. Freeze the rubrics and the judge model for the comparison run.
