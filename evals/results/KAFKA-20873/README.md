# KAFKA-20873 results

Three Opus 5.5 fixes for the Kafka Streams `removeStreamThread` deadlock all resolve the ticket suite and all fail the strict suite. The judge scores them within 0.4 of each other on both rubrics. The phased RPI run scores higher on edge-case tests and costs 11 times as much as the one-shot run.

All runs took place on 2026-12-04. Each arm ran once, so these numbers describe one sample per arm.

## Case validation

The hidden tests separate the base commit from the reference fix in both suites. Each cell gives the passing runs out of 3 repeats.

| | Ticket suite (primary) | Strict suite | Pass-to-pass (10 tests) | Coupled (181 tests) |
|---|---|---|---|---|
| Base commit | 0/3 | 0/3 | 3/3 | not run |
| Reference fix | 3/3 | 3/3 | 3/3 | 181/181 |

The ticket suite asserts only what the ticket asks: the removal returns, and threads can still be added and removed. The strict suite runs the reference PR's test, which also asserts that the failed thread is not replaced. The ticket does not state that requirement.

## Arm runs

| | opus-rpi-1 | opus-oneshot-1 | opus-rpi-2 |
|---|---|---|---|
| Arm | rpi, single prompt | oneshot | rpi, phased |
| Workflow followed | no | n/a | yes |
| Ticket suite | 3/3, resolved | 3/3, resolved | 3/3, resolved |
| Strict suite | 0/3 | 0/3 | 0/3 |
| Pass-to-pass regressions | none | none | none |
| Candidate's own tests | all pass | 79/79 | 83/83 |
| Source lines added, removed | +120, −23 | +87, −22 | +257, −24 |
| Cost | $1.04 | $0.64 | $7.31 |
| Wall time | 4.4 min | 2.8 min | 24.5 min |
| Turns | 26 | 23 | 96 |

Every fix changes `KafkaStreams.java` and `KafkaStreamsTest.java` only.

opus-rpi-1 got one prompt that asked for research and a fix. It wrote a research artifact and then fixed the bug directly, without loading the plan or implement skills. opus-rpi-2 ran the phases the runner drives: `/praxis:research`, then `/praxis:plan-tasks`, then `/praxis:implement`. The research skill handed off to the next phases itself, so the runner never had to send their prompts. The run loaded `praxis:plan-tasks`, `praxis:implement` and `code-review`. It dispatched 15 subagents: 4 technical-project-manager, 3 agent-test, 3 agent-impl, 3 agent-validate and 2 reuse-simplify-reviewer. The scripted approver answered 9 questions, and the permission callback denied nothing.

The coupled tests in `KafkaStreamsTest` and `StreamThreadTest` did not compile against any candidate. The reference fix changes `StreamThread.shutdown(...)` to return `boolean`, and all three candidates keep `void`. Coupled tests are reported and not counted.

## Judge scores

Each score is the median of 3 judge runs on a 1 to 5 scale. The judge was claude-fable-5-2 at effort high. It saw the ticket, the candidate diff with `.light` workflow state removed, and the reference PR diff. It did not get the base-commit file contents. No judge run was invalid, and no dimension had a spread above 1.

| Dimension | opus-rpi-1 | opus-oneshot-1 | opus-rpi-2 |
|---|---|---|---|
| C1 Requirement fit | 5 | 4 | 4 |
| C2 Scope | 5 | 5 | 5 |
| C3 Codebase fit | 4 | 4 | 4 |
| C4 Design | 4 | 4 | 4 |
| C5 Merge readiness | 3 | 3 | 3 |
| Change quality mean | 4.2 | 4.0 | 4.0 |
| T1 Acceptance coverage | 4 | 3 | 4 |
| T2 Edge and error cases | 2 | 2 | 4 |
| T3 Behavior focus | 3 | 4 | 3 |
| T4 Assertion strength | 4 | 4 | 4 |
| T5 Suite fit | 5 | 5 | 5 |
| Test quality mean | 3.6 | 3.6 | 4.0 |

The judge cost $15.36 for 18 calls, about $0.85 a call.

## Findings

All three fixes move the wait for the removed thread outside the `changeThreadCount` lock, which removes the deadlock. All three still let the `REPLACE_THREAD` handler start a replacement for a thread that a concurrent removal already chose. The removal then reports success while the thread count stays the same. The strict suite fails on this behavior, and the judge's merge-readiness evidence (C5) names it for every candidate. In opus-rpi-2 the planner asked how to handle the collision, and the scripted approver chose the recommended option, "Accept and document". The fix documents the behavior in the method's Javadoc, and the judge cited that Javadoc as a review concern.

opus-rpi-2's final plan check found a second race. After the lock is released, the removal deletes the thread's store provider by name. A concurrent `addStreamThread()` can reuse that name in the meantime, and the removal then deletes the new thread's provider. opus-rpi-2 moved the deletion back under the lock and added a test for it. The judge flagged the same race in opus-rpi-1's merge-readiness evidence, but it gave both candidates 4 on design (C4).

Edge-case coverage (T2) separates the arms. The one-shot fix adds one test. opus-rpi-1 adds a test for a thread that is already shutting down. opus-rpi-2 adds five tests, including concurrent removals, a thread that removes itself, and name reuse with the store provider. None of the three tests the timeout path after the lock is released. opus-rpi-2 loses a point on behavior focus (T3), because its concurrency tests use a stub of `StreamThread.waitOnThreadState` as the hook that orders the threads.

## Data

`data/` holds the outputs these tables come from:

- `validate.json`: the case validation;
- `<run>.run.json`: cost, time, turns, approvals, denials and the workflow trace for each arm run;
- `<run>.grade.json`: hidden-test results per suite, regressions, the candidate's own tests and coupled tests;
- `<run>.change-quality.json` and `<run>.test-quality.json`: judge scores, per-run scores and evidence.

`opus-rpi-2.grade.json` holds the hidden-test summary only. Its own-test and coupled results are in the run's `grade/grade.json`.

## References

- **KAFKA-20873**: https://issues.apache.org/jira/browse/KAFKA-20873
- **Reference fix**: apache/kafka PR 23004, https://github.com/apache/kafka/pull/23004; base af6b111ac3c727799c16d12c357489ab9f62126e; reference 051a1860d55ee96eec2eb2c75ee1d6dd7c5183c9
- **Case definition**: `evals/cases/KAFKA-20873/case.json`; `evals/cases/KAFKA-20873/ticket-scoped.patch`
- **Run workspaces, transcripts and diffs**: `~/.cache/lightfactory-evals/runs/KAFKA-20873/<run>/`
