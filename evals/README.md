# Ticket evals

Compares the praxis RPI workflow against a one-shot prompt on real tickets, using the same model in both arms. Hidden tests grade correctness. An LLM judge scores change quality and test quality.

This directory holds the judge, the ticket cases, and the harness that prepares and grades them. The arm runners are not built yet.

## Layout

```
evals/
├── cases/
│   └── KAFKA-20873/          # case.json pins base and reference commits; ticket.md is the JIRA text
├── harness/
│   └── cases.py              # prepare, grade and validate workspaces
├── rubrics/
│   ├── change-quality.json   # C1-C5: requirement fit, scope, codebase fit, design, merge readiness
│   └── test-quality.json     # T1-T5: acceptance coverage, edge cases, behavior focus, assertion strength, suite fit
├── judge/
│   ├── judge.py              # CLI and library: scores one diff against one rubric
│   ├── assertion.py          # promptfoo python assertion wrapping judge.py
│   └── prompt.md             # judge prompt template
├── fixtures/smoke/           # synthetic case with planted defects, for a live check
└── tests/                    # unit tests, no API calls
```

## Cases

A case is a real ticket pinned to two commits: `base_commit`, the parent of the merged fix, and `reference_commit`, the merged fix. `case.json` also lists the hidden tests:

- `fail_to_pass`: tests that fail on the base and pass on the reference. These decide whether a candidate resolved the ticket.
- `pass_to_pass`: tests that pass on both. A failure here is a regression.
- `coupled_tests`: reference tests that depend on the reference implementation's internals, such as a changed method signature. A correct fix can fail to compile against them, so the grader reports them and does not count them.

Pick tickets created after the arm model's training cutoff, so the fix cannot be in the training data. Give the arms only the ticket's summary and description. Comments often link the fix.

### KAFKA-20873

The ticket reports a deadlock in Kafka Streams between `removeStreamThread` and a `REPLACE_THREAD` uncaught-exception handler. The reference fix is apache/kafka PR 23004, merged to `trunk`. It changes `KafkaStreams.java` and `StreamThread.java` and adds tests in three classes.

- The fail-to-pass test is `AdjustStreamThreadCountTest.shouldNotReplaceFailedThreadWhoseShutdownWasInitiatedByRemoval`. It is an integration test that drives the race through the public API.
- The new unit tests in `KafkaStreamsTest` and `StreamThreadTest` mock `StreamThread.shutdown(...)` returning `boolean`. The reference fix changes that method from `void` to `boolean`, so these tests are coupled tests.
- On the base commit, the fail-to-pass test reproduces the deadlock. `KafkaStreams.close()` then waits forever, until the class-level `@Timeout(600)` fails the test. Each hidden-test run on an unresolved candidate takes about 10 minutes.
- The build needs JDK 25: `mise install java@temurin-25`.

## Harness

`harness/cases.py` keeps a blobless mirror of each repo and all run workspaces under `~/.cache/lightfactory-evals`. Override the location with `EVAL_HOME`.

1. `prepare <case> <label>` exports the repo at `base_commit` into `runs/<case>/<label>/workspace`, as a new git repo with one commit. The workspace contains no later history, so neither the fix nor the PR's tests are reachable from it. The reference diff, the ticket and the PR's test files go in `runs/<case>/<label>/reference`, outside the workspace.
2. An arm works in the workspace.
3. `grade <case> <label>` writes `grade/candidate.diff` (commits, edits and untracked files, against the base). It then copies the workspace to `grade/tree` and runs, in order:
   1. the test classes the candidate changed, as the candidate left them;
   2. the hidden tests, `repeats` times, with the PR's test files copied over;
   3. the coupled tests.

   Results go to `grade/grade.json`. Gradle output streams to `grade/*.log`, so `tail -f` shows progress. A candidate resolves the case when every fail-to-pass test passes in every repeat.

   Every Gradle run applies `harness/test-timeout.gradle`. It runs JUnit timeouts in a separate thread, so a deadlocked test fails and the run continues. It also gives tests without a `@Timeout` annotation a default timeout (`test_timeout` in `case.json`, default `5m`).
4. `validate <case>` grades the untouched base and the reference fix. It fails if a fail-to-pass test passes on the base, if the reference does not resolve the case, or if a pass-to-pass test fails on either.

Run `validate` once per new case before using it.

```bash
python3 evals/harness/cases.py validate KAFKA-20873
python3 evals/harness/cases.py prepare KAFKA-20873 rpi-1
python3 evals/harness/cases.py grade KAFKA-20873 rpi-1
```

The harness runs Gradle on the host. Isolating the arms from the network belongs to the arm runner.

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
