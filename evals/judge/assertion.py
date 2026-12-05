"""Promptfoo python assertion that scores a candidate diff with the LLM judge.

Output: the candidate diff, as raw text or as JSON with a "diff" key.
Test vars: `ticket` and `reference_diff` are file paths; `context_file` is an
optional path to the base-commit contents of touched files.
Assertion config: `rubric` (id or path), optional `threshold` on the 1-5 mean
(default 3), `runs`, `model`, `effort`.

The returned score is the rubric mean scaled to 0-1. namedScores carries the
unscaled 1-5 mean under the rubric id, for per-variant comparison in reports.
"""

import json
from pathlib import Path

import judge

DEFAULT_THRESHOLD = 3


def candidate_diff(output):
    try:
        parsed = json.loads(output)
    except (json.JSONDecodeError, TypeError):
        return output
    return parsed["diff"] if isinstance(parsed, dict) and "diff" in parsed else output


def read_var(test_vars, name):
    path = test_vars.get(name)
    return Path(path).read_text() if path else None


def get_assert(output, context):
    config = context.get("config") or {}
    test_vars = context.get("vars") or {}
    rubric = judge.load_rubric(config.get("rubric") or test_vars["rubric"])
    threshold = config.get("threshold", DEFAULT_THRESHOLD)

    try:
        result = judge.run_judge(
            rubric,
            read_var(test_vars, "ticket"),
            candidate_diff(output),
            read_var(test_vars, "reference_diff"),
            read_var(test_vars, "context_file"),
            judge.make_claude_call(
                config.get("model", judge.DEFAULT_MODEL),
                config.get("effort", judge.DEFAULT_EFFORT),
            ),
            runs=config.get("runs", judge.DEFAULT_RUNS),
        )
    except judge.JudgeError as e:
        return {"pass": False, "score": 0, "reason": f"{rubric['id']} judge failed: {e}"}

    components = [
        {
            "pass": dim["median"] >= threshold,
            "score": dim["median"] / 5,
            "reason": f"{dim_id} {dim['name']}: {dim['median']} (spread {dim['spread']})",
            "assertion": {"type": "python", "metric": f"{rubric['id']}/{dim_id}"},
        }
        for dim_id, dim in result["dimensions"].items()
    ]
    flags = f" flags: {', '.join(result['flags'])}" if result["flags"] else ""
    return {
        "pass": result["mean"] >= threshold,
        "score": result["mean"] / 5,
        "reason": f"{rubric['title']} mean {result['mean']}/5{flags}",
        "namedScores": {rubric["id"]: result["mean"]},
        "componentResults": components,
    }
