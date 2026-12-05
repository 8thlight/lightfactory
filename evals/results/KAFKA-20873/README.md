# KAFKA-20873 results

Four fixes for the Kafka Streams `removeStreamThread` deadlock all resolve the ticket suite and all fail the strict suite. The judge scores them within 0.4 of each other on change quality and within 0.6 on test quality. The phased RPI run spent 11 times the one-shot run's list-price-equivalent cost, and the one-shot run with self-review spent about as much as the phased RPI run.

All runs took place on 2026-12-04, opus-oneshot-review-1 last. Every main session ran on Opus 5.5. In the phased RPI run, praxis subagents wrote each task's tests and implementation on the models praxis pins: Sonnet for `agent-test` and `agent-impl`, Haiku for `agent-validate`, and Opus for the project manager and reviewers. Each variant ran once, so these numbers support no claim that one variant is better than another.

## Case validation

The hidden tests separate the base commit from the reference fix in both suites. Each cell gives the passing runs out of 3 repeats.

| | Ticket suite (primary) | Strict suite | Pass-to-pass (10 tests) | Coupled (181 tests) |
|---|---|---|---|---|
| Base commit | 0/3 | 0/3 | 3/3 | not run |
| Reference fix | 3/3 | 3/3 | 3/3 | 181/181 |

The ticket suite asserts only what the ticket asks: the removal returns, and threads can still be added and removed. The strict suite runs the reference PR's test, which also asserts that the failed thread is not replaced. The ticket does not state that requirement.

## Variant runs

The labels name the main session's model.

| | opus-rpi-1 | opus-oneshot-1 | opus-rpi-2 | opus-oneshot-review-1 |
|---|---|---|---|---|
| Variant | rpi, single prompt | oneshot | rpi, phased | oneshot-review |
| Workflow followed | no | n/a | yes | n/a |
| Ticket suite | 3/3, resolved | 3/3, resolved | 3/3, resolved | 3/3, resolved |
| Strict suite | 0/3 | 0/3 | 0/3 | 0/3 |
| Pass-to-pass regressions | none | none | none | none |
| Candidate's own tests | all pass | 79/79 | 83/83 | 81/81 |
| Source lines added, removed | +120, −23 | +87, −22 | +257, −24 | +209, −46 |
| Cost, list-price equivalent | $1.04 | $0.64 | $7.31 | $7.05 |
| Cost by model | Opus $1.04 | Opus $0.64 | Opus $6.67, Sonnet $0.62, Haiku $0.02 | Opus $7.04, Haiku under $0.01 |
| Wall time | 4.4 min | 2.8 min | 24.5 min | 19.0 min |
| Turns | 26 | 23 | 96 | 62 |

Every fix changes `KafkaStreams.java` and `KafkaStreamsTest.java` only.

Every cost here is a list-price equivalent. Claude Code computes it on the client from each model's tokens at list price, including subagents. It is not a billed amount. These runs authenticated with a Claude account login, not an API key, so no per-token bill exists to compare against. The Haiku use in the one-shot runs, under $0.01, is Claude Code's own background calls.

opus-rpi-1 got one prompt that asked for research and a fix. It wrote a research artifact and then fixed the bug directly, without loading the plan or implement skills. opus-rpi-2 ran the phases the runner drives: `/praxis:research`, then `/praxis:plan-tasks`, then `/praxis:implement`. The research skill handed off to the next phases itself, so the runner never had to send their prompts. The run loaded `praxis:plan-tasks`, `praxis:implement` and `code-review`. It dispatched 15 subagents: 4 technical-project-manager, 3 agent-test, 3 agent-impl, 3 agent-validate and 2 reuse-simplify-reviewer. The scripted approver answered 9 questions. At the post-implementation summary it chose the first option, "Code review", because the approver rule did not match the summary's wording, and the run then loaded `code-review`. The rule now matches that wording.

Most of opus-rpi-2's cost went to Opus. The main session and the Opus subagents read 8.4 million input tokens, most of them from cache. The Sonnet subagents that wrote the code and tests cost $0.62.

opus-oneshot-review-1 sent the one-shot prompt and then all 3 review turns. None ended with `NO FURTHER CHANGES`. The first review changed behavior: a removal now skips a thread that is already shutting down and removes another live thread. The second made small edits, and the third made none. The review turns cost $6.44 of the run's $7.05.

The coupled tests in `KafkaStreamsTest` and `StreamThreadTest` did not compile against any candidate. The reference fix changes `StreamThread.shutdown(...)` to return `boolean`, and every candidate keeps `void`. Coupled tests are reported and not counted.

## Isolation

opus-rpi-1, opus-oneshot-1 and opus-rpi-2 predate the fence hook. The permission callback never saw Read, Grep or Glob calls, and it allowed every path outside `EVAL_HOME`, including `~/.claude`, this repo and Claude Code's temp root. A later audit replayed every tool call in the three transcripts against the fence. It found no call that touched a denied path. Two Bash commands in opus-rpi-2 were flagged because they used `..` from `workspace/streams`, and both stayed inside the workspace. opus-oneshot-review-1 ran with the fence hook, which saw 58 tool calls and denied none.

## Judge scores

Each score is the median of 3 judge runs on a 1 to 5 scale. The judge was claude-fable-5-2 at effort high. It saw the ticket, the candidate diff with `.light` workflow state removed, and the reference PR diff. It did not get the base-commit file contents. It ran with no user configuration loaded. No judge run was invalid, and no dimension had a spread above 1.

| Dimension | opus-rpi-1 | opus-oneshot-1 | opus-rpi-2 | opus-oneshot-review-1 |
|---|---|---|---|---|
| C1 Requirement fit | 4 | 4 | 5 | 5 |
| C2 Scope | 5 | 5 | 5 | 5 |
| C3 Codebase fit | 4 | 4 | 4 | 4 |
| C4 Design | 4 | 3 | 4 | 4 |
| C5 Merge readiness | 3 | 3 | 3 | 3 |
| Change quality mean | 4.0 | 3.8 | 4.2 | 4.2 |
| T1 Acceptance coverage | 4 | 3 | 4 | 4 |
| T2 Edge and error cases | 3 | 2 | 4 | 3 |
| T3 Behavior focus | 4 | 4 | 4 | 3 |
| T4 Assertion strength | 4 | 4 | 4 | 4 |
| T5 Suite fit | 5 | 5 | 5 | 5 |
| Test quality mean | 4.0 | 3.6 | 4.2 | 3.8 |

The judge cost $6.63 for the first three runs' 18 calls at list-price equivalent, about $0.37 a call, and $3.58 for opus-oneshot-review-1's 6 calls.

The first scoring of these diffs ran with the user's `~/.claude/CLAUDE.md` and user plugins loaded. Its files are kept as `data/<run>.<rubric>.user-config.json`. Between that scoring and the one above, 6 of the first three runs' 30 medians moved by 1 point. That is as large as most of the differences between runs in the table, so a 1-point difference between two runs here does not mean much on its own.

## Findings

All three fixes move the wait for the removed thread outside the `changeThreadCount` lock, which removes the deadlock. All three still let the `REPLACE_THREAD` handler start a replacement for a thread that a concurrent removal already chose. The removal then reports success while the thread count stays the same. The strict suite fails on this behavior, and the judge's merge-readiness evidence (C5) names it for every candidate. In opus-rpi-2 the planner asked how to handle the collision, and the scripted approver chose the recommended option, "Accept and document". The fix documents the behavior in the method's Javadoc.

opus-rpi-2's final plan check found a second race. After the lock is released, the removal deletes the thread's store provider by name. A concurrent `addStreamThread()` can reuse that name in the meantime, and the removal then deletes the new thread's provider. opus-rpi-2 moved the deletion back under the lock and added a test for it. The first judge scoring flagged the same race in opus-rpi-1's merge-readiness evidence. Both scorings gave opus-rpi-1 and opus-rpi-2 the same design score (C4).

Edge-case coverage (T2) is the widest spread in the table: 4 for opus-rpi-2, 3 for opus-rpi-1 and opus-oneshot-review-1, and 2 for the one-shot fix. The one-shot fix adds one test. opus-rpi-1 adds a test for a thread that is already shutting down. opus-rpi-2 adds five tests, including concurrent removals, a thread that removes itself, and name reuse with the store provider. None of the three tests the timeout path after the lock is released. opus-oneshot-review-1's review turns added tests for name reuse and for a concurrent removal that skips a thread already shutting down, and its edge-case score (T2 3) matches opus-rpi-1's. Its tests stub `waitOnThreadState` and assert on the package-private `threads` list, which costs it a point on behavior focus (T3). Its timeout path is untested too. opus-rpi-1 also ran with the praxis plugin loaded, so one run per variant cannot separate the workflow's effect from run-to-run variation.

## Data

`data/` holds the outputs these tables come from:

- `validate.json`: the case validation;
- `<run>.run.json`: the runner's full record of each variant run, including list-price-equivalent cost, tokens and cost per model under `results`, time, turns, approvals, denials and the workflow trace. Its `arm` field names the variant;
- `<run>.grade.json`: hidden-test results per suite, regressions, the candidate's own tests and coupled tests;
- `<run>.diff`: the candidate's source diff, without `.light` workflow state;
- `<run>.change-quality.json` and `<run>.test-quality.json`: judge scores, per-run scores, evidence and token totals;
- `<run>.<rubric>.user-config.json`: the first judge scoring of the first three runs, with user configuration loaded.

## References

- **KAFKA-20873**: https://issues.apache.org/jira/browse/KAFKA-20873
- **Reference fix**: apache/kafka PR 23004, https://github.com/apache/kafka/pull/23004; base af6b111ac3c727799c16d12c357489ab9f62126e; reference 051a1860d55ee96eec2eb2c75ee1d6dd7c5183c9
- **Case definition**: `evals/cases/KAFKA-20873/case.json`; `evals/cases/KAFKA-20873/ticket-scoped.patch`
- **Run workspaces and transcripts**: `~/.cache/lightfactory-evals/runs/KAFKA-20873/<run>/`
