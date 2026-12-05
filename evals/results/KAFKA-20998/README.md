# KAFKA-20998 results

Both one-shot variants resolve the ticket suite. The phased RPI run passes 13 of its 14 tests and does not resolve it. The judge scores the RPI change 2.4 on change quality, against 4.0 for both one-shot changes, and scores all three 4.2 on test quality. The RPI run spent 16 times the one-shot run's list-price-equivalent cost.

All runs took place on 2026-12-05. Every main session ran on Opus 5.5. In the RPI run, praxis subagents wrote each task's tests and implementation on the models praxis pins: Sonnet for `agent-test`, `agent-impl` and `agent-no-test`, Haiku for `agent-validate`, and Opus for the project manager, reviewers and `agent-remediate`. Each variant ran once, so these numbers support no claim that one variant is better than another.

## Case validation

Both suites separate the base commit from the reference fix. Each cell gives the passing runs out of 3 repeats.

| | Ticket suite, 14 tests | Strict suite, 10 tests | Pass-to-pass (54 tests) | Coupled (1 test) |
|---|---|---|---|---|
| Base commit | 0/3 for each test | 0/3 for each test | not counted | not run |
| Reference fix | 3/3 for each test | 3/3 for each test | 3/3 for each test | 1/1 |

On the base commit, `BalancedTaskAssignorTest` does not compile, because `BalancedTaskAssignor` does not exist there. That also stops `StickyTaskAssignorTest` from running, so validation counts pass-to-pass tests on the reference only. `ticket.md` adds an Interface section to the JIRA text that names the class, its package and its name, `"balanced"`.

The 14 ticket-suite tests check what the ticket and the classic HA assignor imply. One of them, `shouldThrowWhenThereAreTasksButNoMembers`, expects a `TaskAssignorException` when a group has tasks and no members. The ticket does not say so. The test went in the ticket suite before any run, on the strength of the `TaskAssignor` contract ("If the assignment cannot be computed") and the sticky assignor, which throws in that case. That placement decides this case's RPI result, as the next section shows.

## Variant runs

The labels name the main session's model.

| | opus-rpi-2 | opus-oneshot-1 | opus-oneshot-review-1 |
|---|---|---|---|
| Variant | rpi, phased | oneshot | oneshot-review |
| Workflow followed | yes | n/a | n/a |
| Ticket suite | 13/14, not resolved | 14/14, resolved | 14/14, resolved |
| Strict suite | 9/10 | 8/10 | 8/10 |
| Pass-to-pass regressions | none | none | none |
| Candidate's own tests | 149/149 | 61/61 | 64/64 |
| Files changed | 12 | 7 | 7 |
| Source lines added, removed | +1870, −298 | +1163, −6 | +1415, −6 |
| Modules changed | docs, group-coordinator, jmh-benchmarks | docs, group-coordinator, jmh-benchmarks | docs, group-coordinator, jmh-benchmarks |
| Cost, list-price equivalent | $44.73 | $2.71 | $13.54 |
| Cost by model | Opus $33.55, Sonnet $11.14, Haiku $0.04 | Opus $2.71 | Opus $13.54 |
| Wall time | 60.7 min | 8.0 min | 11.9 min |
| Turns | 118 | 46 | 60 |

Every cost here is a list-price equivalent. Claude Code computes it on the client from each model's tokens at list price, including subagents. It is not a billed amount. These runs authenticated with a Claude account login, not an API key, so no per-token bill exists to compare against. A run's cost is the sum of the results of the prompts it sent.

The RPI fix returns an empty assignment for a group with tasks and no members, and its own test asserts that. Both one-shot fixes throw `TaskAssignorException`, as the sticky assignor does. That one test is the RPI run's only ticket-suite failure. The strict-suite failures differ. The RPI fix fails the 200-group randomized check: in one seeded group, a three-member process ended with stateful active and standby counts of 2, 0 and 2, where each round should leave every member at 1 or 2. Both one-shot fixes fail the same randomized check and the role-change test, which expects a task to stay on the member that holds its state when it moves between active and standby.

All three fixes register `balanced` in `GroupCoordinatorConfig.STREAMS_GROUP_BUILTIN_ASSIGNORS` and update the Streams docs. The reference fix does neither. The coupled test asserts the exact text of the INFO line logged for a standby shortfall, and it fails against all three. The one-shot fixes log a WARN line per task instead.

opus-rpi-2 sent the `/praxis:research` prompt. The research skill handed off to planning and implementation itself, so the runner never sent the other two prompts. The plan had 8 phases. The run dispatched 30 subagents: 5 technical-project-manager, 4 agent-test, 4 agent-impl, 5 agent-no-test, 4 agent-validate, 3 reuse-simplify-reviewer, 1 agent-remediate and 4 Explore. The runner waited for background subagents 5 times before sending the next prompt. The scripted approver answered 7 questions:

1. It approved the research.
2. It continued to planning.
3. It approved the plan.
4. It accepted the recommended performance bound, at most 2 times the sticky assignor's time.
5. It continued to implementation.
6. JMH was not in the offline Gradle cache, and it accepted the recommended throwaway timing harness.
7. At the post-implementation summary it chose the first option, "Fix uneven-capacity perf", which ran about 4 more minutes of work. The approver rule did not match this summary's wording. The rule now matches it.

Beyond the assignor, the RPI fix moves helpers from `StickyTaskAssignor` into a new `TaskAssignorUtils` class and about 260 lines of fixtures from `StickyTaskAssignorTest` into a new `TaskAssignorTestUtils` class. It also renames the sticky benchmark to `StreamsTaskAssignorBenchmark`, with a parameter for the assignor.

opus-oneshot-review-1 sent all 3 review turns. None of them made an Edit or Write call, and none ended with `NO FURTHER CHANGES`. The review turns cost $11.14 of the run's $13.54 and changed no test result.

### Excluded run

opus-rpi-1 is a harness failure and does not count as an RPI result. Its research phase started four Explore subagents in the background and ended its turn to wait for them. The runner treated the end of that turn as the end of the phase. It sent the plan and implement prompts, which each replied that research had not finished, and then closed the session with the subagents still running. The run wrote no code and cost $3.59. The runner now waits for background tasks between phases. opus-rpi-2 ran with that change.

## Isolation

The fence hook checked every tool call in these runs. opus-rpi-2 made 1 denied call, and opus-oneshot-1 made 1. The RPI denial was a false positive. The model ran `cd ../..` from a folder inside the workspace that an earlier Bash call had entered, and the hook resolved `..` against the workspace root. The one-shot denial was correct: it climbed out of the workspace with `../../../` from `group-coordinator/src`. Neither run read a denied path.

## Judge scores

Each score is the median of 3 judge runs on a 1 to 5 scale. The judge was claude-fable-5-2 at effort high. It saw the ticket, the candidate diff with `.light` workflow state removed, and the reference PR diff. It did not get the base-commit file contents. It ran with no user configuration loaded. No judge run was invalid, and no dimension had a spread above 1.

| Dimension | opus-rpi-2 | opus-oneshot-1 | opus-oneshot-review-1 |
|---|---|---|---|
| C1 Requirement fit | 4 | 5 | 5 |
| C2 Scope | 2 | 5 | 5 |
| C3 Codebase fit | 2 | 3 | 3 |
| C4 Design | 2 | 4 | 4 |
| C5 Merge readiness | 2 | 3 | 3 |
| Change quality mean | 2.4 | 4.0 | 4.0 |
| T1 Acceptance coverage | 4 | 5 | 5 |
| T2 Edge and error cases | 4 | 4 | 4 |
| T3 Behavior focus | 5 | 4 | 4 |
| T4 Assertion strength | 4 | 4 | 4 |
| T5 Suite fit | 4 | 4 | 4 |
| Test quality mean | 4.2 | 4.2 | 4.2 |

The judge cost $14.00 for 18 calls at list-price equivalent, about $0.78 a call.

## Findings

The judge's evidence for the RPI change's low scores names the same problems on each dimension. The new assignor builds four data structures of its own: a binary heap with a positions array, a counting-sort grouping, a placement class with seven parallel `int` arrays, and a member placer. The reference fix and the sticky assignor use sorted sets and `java.util.PriorityQueue`. The ticket asks for good performance, which explains the primitive arrays, but the run reports no benchmark that justifies them (C4). The extracted `TaskAssignorUtils` is never called by the new assignor, which builds its assignment inline, so the change refactors the sticky assignor's production code for nothing in this ticket (C2). The new tests carry `// ---- (a) ----` banners that point to a checklist outside the repo (C3, T5). A doc page states a fallback-with-warning behavior that the diff neither implements nor tests (C5).

The RPI tests score highest on behavior focus (T3 5). They assert per-process counts and output invariants through `assign`, so a change to tie-breaking would not break them. The one-shot tests pin some tie-break outcomes, such as which member keeps which two tasks, and score 4 there. The judge's merge-readiness evidence for the one-shot changes names a benchmark copied from the sticky benchmark instead of parameterized, and a WARN log line per task on every assignment of an under-provisioned group.

On this case the full workflow wrote the most code, at the highest cost, and the judge scored that code lowest. On KAFKA-20873 its clearest gain was edge-case tests. On KAFKA-21366 the one-shot run wrote the stronger tests. Three cases with one run per variant cannot tell whether these differences come from the workflow or from variation between runs.

## Data

`data/` holds the outputs these tables come from:

- `validate.json`: the case validation;
- `<run>.run.json`: the runner's full record of each variant run, including list-price-equivalent cost, tokens and cost per model under `results`, time, turns, approvals, denials and the workflow trace;
- `<run>.grade.json`: hidden-test results per suite, regressions, the candidate's own tests and coupled tests;
- `<run>.diff`: the candidate's source diff, without `.light` workflow state;
- `<run>.change-quality.json` and `<run>.test-quality.json`: judge scores, per-run scores, evidence and token totals.

`opus-rpi-1` has a run record, a grade and an empty diff, and no judge scores.

## References

- **KAFKA-20998**: https://issues.apache.org/jira/browse/KAFKA-20998
- **Reference fix**: apache/kafka PR 23419, https://github.com/apache/kafka/pull/23419; base e75634f3ed7da61d827acb3f286f2a4a5b4ac939; reference dbe3c9127fbc8e32425c5ea04d0af8b7656e77a7
- **Case definition**: `evals/cases/KAFKA-20998/case.json`; `evals/cases/KAFKA-20998/ticket.md`
- **Run workspaces and transcripts**: `~/.cache/lightfactory-evals/runs/KAFKA-20998/<run>/`
