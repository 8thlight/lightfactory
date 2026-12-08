# Ticket evals: agent guide

This directory measures whether the praxis RPI workflow (`/praxis:research`, `/praxis:plan-tasks`, `/praxis:implement`) fixes real Apache Kafka tickets better than a one-shot prompt. Hidden tests from the merged Kafka PR decide correctness. An LLM judge scores change quality and test quality.

Read these first, in order:

1. `results/README.md`: what the runs found so far, the column definitions and the limits.
2. `README.md`: how cases, the harness, the variant runner, isolation and the judge work. It is the reference for everything below.
3. One case write-up, such as `results/KAFKA-20998/README.md`, to see what a finished result looks like.

## Vocabulary

- **Case**: one Kafka ticket pinned to a base commit and the merged fix. It lives in `cases/<ticket>/` as `case.json` and `ticket.md`.
- **Variant**: one way of producing a fix. The three variants are `rpi`, `oneshot` and `oneshot-review`. Older `run.json` files in `results/*/data/` name the variant in an `arm` field.
- **Ticket suite**: the hidden tests whose assertions follow from the ticket. It is the `primary` suite in `case.json`. Passing all of it in every repeat means "resolved".
- **Strict suite**: hidden PR tests that also check choices the ticket does not state. It is reported beside the ticket suite and never decides "resolved".
- **Coupled tests**: PR tests that call internals of the merged fix. The grader reports them and does not count them.
- **Run label**: `<model>-<variant>-<n>`, such as `opus-rpi-2`. Run folders live under `~/.cache/lightfactory-evals/runs/<case>/<label>/`.

## Commands

```bash
# Unit tests, no API calls
uv run --with pytest pytest evals/tests

# Check a new case separates base from reference
python3 evals/harness/cases.py validate KAFKA-20998

# Run one variant on one case and grade it
uv run --with claude-agent-sdk python evals/variants/run_variant.py KAFKA-20998 oneshot opus-oneshot-2 --grade

# Restore filesystem locks after a killed run
python3 evals/variants/run_variant.py unlock KAFKA-20998 opus-oneshot-2

# Score one diff
python3 evals/judge/judge.py --rubric change-quality \
  --ticket <run>/reference/ticket.md \
  --candidate <run>/grade/candidate.diff \
  --reference <run>/reference/reference.diff
```

`<run>` is `~/.cache/lightfactory-evals/runs/<case>/<label>`.

## Rules that keep results comparable

- **Count every RPI run.** An RPI run that skipped phases still counts as an RPI result. Dropping it would remove the variant's failures. Exclude a run only for a harness failure, and give it its own section in the write-up, as `results/KAFKA-20998/README.md` does for opus-rpi-1.
- **Describe RPI as a model mix.** The RPI main session runs on Opus, and praxis subagents run on the models their definitions pin: Sonnet for test and implementation agents, Haiku for validation, Opus for the project manager and reviewers. Never call an RPI result an "Opus fix". Report cost per model.
- **Keep the case material away from the variant.** The variant gets the ticket text and nothing else. Never copy the reference diff, the PR's tests or this repo into a workspace.
- **Run one variant at a time.** The runner sets mode 000 on the repo mirrors and on other runs' folders. Grading or validating anything during a variant run fails.
- **Report cost as a list-price equivalent.** The figure comes from Claude Code's client-side estimate. It is not a billed amount. Sum it over every prompt result in a run (`cost_usd_sum_of_results`).
- **Pin the judge.** Use one judge model and effort for a whole comparison. The default is `claude-fable-5-2` at `high`.
- **Assign tests to suites before any run.** Moving a test between the ticket and strict suites after seeing results changes what "resolved" means.

## Spending money

A variant run and the judge both call the API. Estimate before starting and get approval for anything over a few dollars:

- `oneshot`: $0.64 to $3.04 per run on the three cases so far.
- `oneshot-review`: $7 to $14 per run.
- `rpi`: $7 to $45 per run. The cost grows with the size of the change.
- Judge: 6 calls per run (2 rubrics, 3 repeats each), at $0.37 to $0.78 a call. Estimates have run low: a batch estimated at about $8 cost $21.39.

## Adding a case

1. Pick a ticket created after the model's training cutoff, with a merged PR that adds tests.
2. Write `cases/<ticket>/ticket.md` from the JIRA summary and description only. Comments often link the fix. Add the KIP text for a KIP ticket. Add an "Interface" section only when the hidden tests need a class or method name the ticket does not give.
3. Write `case.json`. Sort the PR's tests into the ticket suite, the strict suite, pass-to-pass and coupled tests. `README.md` describes each key.
4. Run `validate`. The base must fail every fail-to-pass test, and the reference must pass all of them.
5. Add the case to the layout and cases sections of `README.md`.

## Adding results

1. Run each variant, then grade it with `--grade` or `cases.py grade`.
2. Score each run's diff with both rubrics.
3. Copy `validate.json`, and each run's `run.json`, `grade.json`, diff and judge JSON, into `results/<case>/data/`. Strip `.light/` sections from the diff.
4. Write `results/<case>/README.md` in the shape of the existing write-ups, and add a row per run to the table in `results/README.md`.

## Traps

- A turn can end while background subagents still run. The runner waits for them before it sends the next phase. A run whose transcript shows a phase prompt sent during a background task predates that wait.
- The scripted approver picks the recommended option, so the workflow approves its own proposals. Check `approvals.jsonl` when an RPI result looks like a design choice.
- The fence hook resolves relative Bash paths against the session's starting folder. A `..` path after an earlier `cd` can be denied although it stays inside the workspace.
- The judge sees no base-commit files unless you pass `--context`. Without them it can criticize code the base already had. Check judge evidence against the base before quoting it.

## State of the branch (2026-12-08)

Branch `ticket-eval-judge` holds three cases with one run per variant each. It is not pushed. Open follow-ups, none started:

- Rescore the judge with base-file context (`--context`). On KAFKA-20998 opus-rpi-2, the judge faulted a fallback that `GroupMetadataManager.streamsGroupAssignor` already provides on the base commit.
- Report to praxis that plan acceptance labels such as `// ---- (a) ----` leaked into source comments in KAFKA-20998 opus-rpi-2.
- Rerun the KAFKA-20873 and KAFKA-21366 RPI runs under the current runner, about $17.
- Make the fence hook track the shell's current folder across Bash calls.
- Run each variant 3 times per case to measure run-to-run variation, about $250 with the judge.
