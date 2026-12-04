# Ticket evals

Compares the praxis RPI workflow against a one-shot prompt on real tickets, using the same model in both arms. Hidden tests grade correctness. An LLM judge scores change quality and test quality.

This directory holds the judge. The ticket cases, arm runners and test grader are not built yet.

## Layout

```
evals/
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
