# KAFKA-21366 results

All three runs implement KIP-1388 and pass all 9 hidden fail-to-pass tests, with no regressions. The judge gives every fix 4.0 on change quality and scores both one-shot fixes higher on test quality than the RPI fix. The RPI run spent 3 times the one-shot run's list-price-equivalent cost and took 3.4 times as long. The one-shot run with self-review spent more than the RPI run.

All runs took place on 2026-12-04. Every main session ran on Opus 5.5. In the RPI run, praxis subagents wrote each task's tests and implementation on the models praxis pins: Sonnet for `agent-test`, `agent-impl` and `agent-no-test`, Haiku for `agent-validate`, and Opus for the project manager and reviewers. Each variant ran once, so these numbers support no claim that one variant is better than the other.

## Case validation

The ticket suite separates the base commit from the reference fix. Each cell gives the passing runs out of 3 repeats.

| | Ticket suite, 9 fail-to-pass tests | Pass-to-pass (125 tests) | Coupled (8 tests) |
|---|---|---|---|
| Base commit | 0/3 for each test | not counted | not run |
| Reference fix | 3/3 for each test | 3/3 for each test | 8/8 |

On the base commit, the hidden test files do not compile, because `ListGroupsOptions.requireCommittedOffsets` does not exist there. Validation therefore counts pass-to-pass tests on the reference only. The ticket suite covers the admin client, the request builder, the broker (`ListGroupsRequestTest`) and two integration tests. It uses only interfaces the KIP names.

## Variant runs

The labels name the main session's model.

| | opus-rpi-1 | opus-oneshot-1 | opus-oneshot-review-1 |
|---|---|---|---|
| Variant | rpi, phased | oneshot | oneshot-review |
| Workflow followed | yes | n/a | n/a |
| Ticket suite | 3/3 for each test, resolved | 3/3 for each test, resolved | 3/3 for each test, resolved |
| Pass-to-pass regressions | none | none | none |
| Candidate's own tests | 701/701 | 485/485 | 1211/1211 |
| Files changed | 20 | 16 | 19 |
| Source lines added, removed | +659, −6 | +547, −6 | +868, −12 |
| Modules changed | clients, core, docs, group-coordinator | clients, core, docs, group-coordinator | clients, core, docs, group-coordinator |
| Cost, list-price equivalent | $9.24 | $3.04 | $10.22 |
| Cost by model | Opus $7.94, Sonnet $1.26, Haiku $0.03 | Opus $3.04 | Opus $10.22, Haiku under $0.01 |
| Wall time | 27.2 min | 8.1 min | 12.9 min |
| Turns | 89 | 73 | 87 |

Every cost here is a list-price equivalent. Claude Code computes it on the client from each model's tokens at list price, including subagents. It is not a billed amount. These runs authenticated with a Claude account login, not an API key, so no per-token bill exists to compare against. The RPI run sent three prompts, and its cost is the sum of their three results.

The RPI run sent all three phase prompts: `/praxis:research`, `/praxis:plan-tasks` and `/praxis:implement`. The plan had 6 phase groups and 18 tasks. The run dispatched 28 subagents: 4 technical-project-manager, 6 agent-test, 5 agent-impl, 2 agent-no-test, 7 agent-validate, 2 reuse-simplify-reviewer and 2 Explore. The scripted approver answered 2 questions, the plan approval and the hand-off to implementation, both with the recommended option. One research Explore subagent was still running in the background when the research turn ended. The runner sent the plan prompt and then the implement prompt while it ran, because it treated the end of a turn as the end of a phase. The subagent finished during the implement phase, which completed the plan. The runner now waits for background tasks between phases.

opus-oneshot-review-1 sent the one-shot prompt and 2 review turns. Neither review edited code, and the second ended with `NO FURTHER CHANGES`, so the runner skipped the third. The review turns cost $7.51 of the run's $10.22.

The coupled group-coordinator tests did not compile against any candidate. Both chose internals that differ from the reference fix. For example, the RPI fix adds `OffsetMetadataManager.groupHasCommittedOffsets`, where the reference fix adds `hasCommittedOffsets`. Coupled tests are reported and not counted.

## Isolation

opus-rpi-1 and opus-oneshot-1 predate the fence hook. The permission callback never saw Read, Grep or Glob calls, and it allowed every path outside `EVAL_HOME`. A later audit replayed every tool call in both transcripts against the fence and found no call that touched a denied path. opus-oneshot-review-1 ran with the fence hook, which saw 83 tool calls and denied none. The one-shot run wrote scratch files to `/tmp/kip1388/`, a folder it created itself.

## Judge scores

Each score is the median of 3 judge runs on a 1 to 5 scale. The judge was claude-fable-5-2 at effort high. It saw the ticket and KIP text, the candidate diff with `.light` workflow state removed, and the reference PR diff. It did not get the base-commit file contents. It ran with no user configuration loaded. No judge run was invalid, and no dimension had a spread above 1.

| Dimension | opus-rpi-1 | opus-oneshot-1 | opus-oneshot-review-1 |
|---|---|---|---|
| C1 Requirement fit | 4 | 5 | 5 |
| C2 Scope | 5 | 4 | 4 |
| C3 Codebase fit | 4 | 3 | 4 |
| C4 Design | 4 | 4 | 4 |
| C5 Merge readiness | 3 | 4 | 3 |
| Change quality mean | 4.0 | 4.0 | 4.0 |
| T1 Acceptance coverage | 4 | 5 | 5 |
| T2 Edge and error cases | 4 | 5 | 5 |
| T3 Behavior focus | 3 | 5 | 4 |
| T4 Assertion strength | 4 | 4 | 4 |
| T5 Suite fit | 4 | 3 | 3 |
| Test quality mean | 3.8 | 4.4 | 4.2 |

The judge cost $7.23 for the first two runs' 12 calls at list-price equivalent, about $0.60 a call, and $3.83 for opus-oneshot-review-1's 6 calls. A first scoring of the first two runs with the user's `~/.claude/CLAUDE.md` and user plugins loaded gave the same 20 medians. Its files are kept as `data/<run>.<rubric>.user-config.json`.

## Findings

Both fixes follow the KIP's shape. Each adds the option with a `false` default and bumps ListGroups to v6 with a non-ignorable field. Each rejects the option below v6 before the types-filter downgrade can bypass the check. Each filters on committed offsets in the group coordinator, and adds an upgrade note.

The judge's merge-readiness evidence (C5) names different problems in each fix. The RPI fix links its upgrade note to `[KIP-1388](TODO)`, a placeholder. Its group coordinator shard tests mock both managers, and a reviewer would want a test against real state. The one-shot fix puts its shard listing tests in `OffsetMetadataManagerTest` instead of `GroupCoordinatorShardTest`, which costs it a point on codebase fit (C3) and suite fit (T5). It also changes a `RequestResponseTest` helper to cover a types-filter gap from an earlier KIP, which costs it a point on scope (C2). opus-oneshot-review-1 makes the same `RequestResponseTest` change. Its upgrade note says "please refer to KIP-1388" with no link, and its shard tests use a custom replayer class instead of the existing test context, which costs it a point on suite fit (T5).

Test quality runs the other way from KAFKA-20873. The one-shot tests build the shard from real managers, and they cover pending and aborted transactional offsets and markers replayed but not yet committed. They score 5 on behavior focus (T3) and edge cases (T2). The RPI shard tests stub the managers' `listGroups` call, so a refactor that moves the predicate breaks them, and they score 3 on behavior focus.

On KAFKA-20873, the full workflow's clearest gain was edge-case tests. Here the one-shot run wrote the stronger tests at a third of the cost, and the self-review turns changed no code. Three cases with one run per variant cannot tell whether these differences come from the workflow or from variation between runs.

## Data

`data/` holds the outputs these tables come from:

- `validate.json`: the case validation;
- `<run>.run.json`: the runner's full record of each variant run, including list-price-equivalent cost, tokens and cost per model under `results`, time, turns, approvals, denials and the workflow trace. Its `arm` field names the variant;
- `<run>.grade.json`: hidden-test results, regressions, the candidate's own tests and coupled tests;
- `<run>.diff`: the candidate's source diff, without `.light` workflow state;
- `<run>.change-quality.json` and `<run>.test-quality.json`: judge scores, per-run scores, evidence and token totals;
- `<run>.<rubric>.user-config.json`: the first judge scoring of opus-rpi-1 and opus-oneshot-1, with user configuration loaded.

## References

- **KAFKA-21366**: https://issues.apache.org/jira/browse/KAFKA-21366
- **KIP-1388**: https://cwiki.apache.org/confluence/display/KAFKA/KIP-1388%3A+Add+a+committed-offsets+filter+to+ListGroups
- **Reference fix**: apache/kafka PR 24071, https://github.com/apache/kafka/pull/24071; base b5aaeb5867d271c44488594a5a4866ece92eaec9; reference e74cae57d0699f7068594b565c3f9f4608870ed8
- **Case definition**: `evals/cases/KAFKA-21366/case.json`; `evals/cases/KAFKA-21366/ticket.md`
- **Run workspaces and transcripts**: `~/.cache/lightfactory-evals/runs/KAFKA-21366/<run>/`
