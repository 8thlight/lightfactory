# Ticket eval results

On three Apache Kafka tickets, the phased praxis RPI workflow resolved 2 and both one-shot variants resolved all 3. The phased RPI runs cost about 10 times as much as the one-shot runs in total. The judge found no consistent quality difference between variants. With one run per variant per case, none of these differences is evidence that one variant is better.

These results cover runs from 2026-12-04 and 2026-12-05. Each case's write-up holds the full tables, the judge's evidence and the data.

## What was compared

Each case is a merged Kafka fix whose ticket was created after the model's training cutoff. Hidden tests decide correctness, as the next section describes. An LLM judge scores change quality and test quality on a 1 to 5 scale. The variants are:

- `rpi`: praxis research, plan-tasks and implement in one session. The main session runs on Opus 5.5, and praxis subagents run on the models praxis pins for them: Sonnet for test and implementation agents, Haiku for validation, and Opus for the project manager and reviewers. A scripted approver accepts each recommended option.
- `oneshot`: plain Claude Code on Opus 5.5, prompted to fix the ticket and include tests.
- `oneshot-review`: the one-shot prompt, then up to 3 turns that ask the model to review and fix its own change.

## How a fix is graded

Each Kafka PR that fixed a ticket added or changed tests. A variant works in a copy of the repo at the commit before that PR, with the ticket text and nothing else. It cannot see the PR, its tests or any later commit. When the variant finishes, the grader copies the PR's test files into the variant's tree and runs them against the variant's fix. These are the hidden tests. A fix that passes them behaves as the merged fix does on those tests, although the variant never saw them.

The grader sorts the hidden tests into two suites:

- **Ticket suite**: tests whose assertions follow from the ticket. Passing every one of them in all 3 repeats is what "resolved" means. On KAFKA-20873 this suite holds a test written for the eval: the PR's test with the assertion the ticket does not ask for removed.
- **Strict suite**: the PR's tests that also check choices the PR's authors made beyond the ticket. On KAFKA-20873, the PR's test checks that the deadlock is gone and also that no replacement thread starts for a thread being removed. The ticket asks only for the first. KAFKA-21366 has no strict suite, because all its hidden tests follow from the KIP.

The grader also runs existing tests near the change, to catch regressions, and reports PR tests that call internals of the merged fix without counting them. The variant's own tests are a separate matter: the grader runs them as the variant left them, and the judge scores them under test quality. Each case write-up gives those results.

## Results

The columns:

- **Case**: the Kafka ticket. Its variants start from the commit before the merged fix.
- **Variant**: how the fix was produced, as listed above. "rpi, phased" means the runner sends the three praxis phases as separate prompts.
- **Ticket suite**: "resolved", or the hidden ticket-suite tests that passed in all 3 repeats, out of the suite's total.
- **Strict suite**: the hidden strict-suite tests that passed in all 3 repeats, out of the suite's total. "none" means the case has no strict suite.
- **Change quality**: the judge's mean over 5 dimensions: requirement fit, scope, codebase fit, design and merge readiness. Each dimension is the median of 3 judge runs on a 1 to 5 scale.
- **Test quality**: the same, over acceptance coverage, edge and error cases, behavior focus, assertion strength and suite fit.
- **Cost**: the variant run's list-price equivalent, summed over its prompts and every model it used, subagents included. Claude Code computes it on the client from each model's tokens. It is not a billed amount, and it leaves out grading and the judge.
- **Wall time**: the variant run from session start to end, without grading.

| Case | Variant | Ticket suite | Strict suite | Change quality | Test quality | Cost | Wall time |
|---|---|---|---|---|---|---|---|
| KAFKA-20873 | rpi, phased | resolved | 0/1 | 4.2 | 4.2 | $7.31 | 24.5 min |
| KAFKA-20873 | oneshot | resolved | 0/1 | 3.8 | 3.6 | $0.64 | 2.8 min |
| KAFKA-20873 | oneshot-review | resolved | 0/1 | 4.2 | 3.8 | $7.05 | 19.0 min |
| KAFKA-21366 | rpi, phased | resolved | none | 4.0 | 3.8 | $9.24 | 27.2 min |
| KAFKA-21366 | oneshot | resolved | none | 4.0 | 4.4 | $3.04 | 8.1 min |
| KAFKA-21366 | oneshot-review | resolved | none | 4.0 | 4.2 | $10.22 | 12.9 min |
| KAFKA-20998 | rpi, phased | 13/14, not resolved | 9/10 | 2.4 | 4.2 | $44.73 | 60.7 min |
| KAFKA-20998 | oneshot | resolved | 8/10 | 4.0 | 4.2 | $2.71 | 8.0 min |
| KAFKA-20998 | oneshot-review | resolved | 8/10 | 4.0 | 4.2 | $13.54 | 11.9 min |

Across the three cases the phased RPI runs cost $61.28, the one-shot runs $6.39 and the one-shot runs with self-review $30.81.

The cases differ in size. KAFKA-20873 is a deadlock fix in one Streams class. KAFKA-21366 implements KIP-1388, a ListGroups filter across the admin client, the protocol and the group coordinator. KAFKA-20998 adds a new task assignor of about 540 lines to the group coordinator.

## What the runs show

The phased RPI workflow's cost grew with the change, from $7.31 to $44.73, while the one-shot cost stayed between $0.64 and $3.04. On KAFKA-20998 the RPI run wrote the largest change, refactored the sticky assignor, and built four custom data structures. The judge scored that change 2.4 on change quality, the lowest score in the table. Its ticket-suite failure comes from one test: the RPI fix returns an empty assignment for a group with tasks and no members, where the hidden test expects an exception. The ticket does not state that behavior. The test was placed in the ticket suite before any run, so the case's write-up names it and leaves the reading to the reader.

Test quality shows no consistent winner. On KAFKA-20873 the RPI run wrote the most edge-case tests. On KAFKA-21366 the one-shot run wrote the stronger tests. On KAFKA-20998 all three variants scored 4.2.

The self-review turns cost more than the first prompt in every case. No oneshot-review run graded differently from the plain one-shot run on the same case. On KAFKA-20873 the first review changed the fix's behavior. On KAFKA-21366 and KAFKA-20998 the reviews made no code edits. Only the KAFKA-21366 run ended its reviews early with "NO FURTHER CHANGES".

No variant passed a whole strict suite. On KAFKA-20873 every fix still lets a replacement thread start for a thread being removed, which the merged PR prevents.

## Limits

- **One run per variant per case.** Run-to-run variation is unmeasured. Three runs per variant per case would cost roughly $250 at list-price equivalent, judge included.
- **Judge variation.** Rescoring the KAFKA-20873 diffs with a different configuration moved 6 of 30 medians by 1 point. Differences of 1 point between two runs mean little on their own.
- **The scripted approver.** It accepts each recommended option, so the workflow approves its own proposals. On KAFKA-20873 it accepted a design that the strict suite rejects.
- **Runner changes during the runs.** The KAFKA-20873 and KAFKA-21366 RPI runs predate two runner fixes. The runner then sent the next phase prompt while background subagents still ran, and its approver rule missed one wording of the post-implementation menu. Both runs resolved, but their cost and approval records reflect the older runner. A KAFKA-20998 RPI run cut off this way wrote no code and is excluded as a harness failure.
- **Isolation.** The variants ran on the host, behind filesystem locks and a hook that checks each tool call's paths. An audit of the runs from before the hook found no read of the hidden tests or the fix, and the hook denied each later call that left the workspace. The hook checks text, so a container would close gaps it leaves open.

## Case write-ups

- [KAFKA-20873](KAFKA-20873/README.md): `removeStreamThread` deadlock with the REPLACE_THREAD handler.
- [KAFKA-21366](KAFKA-21366/README.md): KIP-1388, a committed-offsets filter for ListGroups.
- [KAFKA-20998](KAFKA-20998/README.md): a balanced task assignor for Streams groups.

How the cases, variants, grading and judge work is in [the evals README](../README.md).

## References

- **KAFKA-20873**: https://issues.apache.org/jira/browse/KAFKA-20873; apache/kafka PR 23004, https://github.com/apache/kafka/pull/23004
- **KAFKA-21366**: https://issues.apache.org/jira/browse/KAFKA-21366; apache/kafka PR 24071, https://github.com/apache/kafka/pull/24071
- **KAFKA-20998**: https://issues.apache.org/jira/browse/KAFKA-20998; apache/kafka PR 23419, https://github.com/apache/kafka/pull/23419
