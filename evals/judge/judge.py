#!/usr/bin/env python3
"""LLM-as-judge scoring of a candidate diff against an anchored rubric.

The judge runs several times per diff. Each run must score every dimension
with evidence; runs that do not are discarded. The result keeps the median
score per dimension and the spread across runs, so an unstable dimension is
visible instead of averaged away.

Standard library only, so promptfoo can import it without a virtualenv.
"""

import argparse
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

JUDGE_DIR = Path(__file__).resolve().parent
RUBRICS_DIR = JUDGE_DIR.parent / "rubrics"
PROMPT_PATH = JUDGE_DIR / "prompt.md"

DEFAULT_MODEL = os.environ.get("EVAL_JUDGE_MODEL", "claude-fable-5-2")
DEFAULT_EFFORT = os.environ.get("EVAL_JUDGE_EFFORT", "high")
DEFAULT_RUNS = 3
CALL_TIMEOUT_SECONDS = 900

# A spread above this across runs means the dimension's anchors are too vague
# for the judge to apply consistently.
MAX_STABLE_SPREAD = 1

# Workflow state that identifies the RPI variant. The judge must not see it.
BLINDED_PATH = re.compile(r"(^|/)\.(light|yaks|beads|claude)(/|$)")

TEST_PATH = re.compile(
    r"(^|/)(tests?|spec|__tests__)/"
    r"|_test\.[^/]+$|\.test\.[^/]+$|_spec\.[^/]+$|\.spec\.[^/]+$"
    r"|(^|/)test_[^/]+$"
)

DIFF_HEADER = re.compile(r"^diff --git a/(.*) b/(.*)$")


class JudgeError(Exception):
    pass


def load_rubric(path):
    path = Path(path)
    if not path.suffix:
        path = RUBRICS_DIR / f"{path}.json"
    with open(path) as f:
        return json.load(f)


# Diff handling


def split_diff(diff):
    """Return (path, chunk) for each file section of a unified git diff."""
    sections = []
    current_path, current_lines = None, []
    for line in diff.splitlines(keepends=True):
        header = DIFF_HEADER.match(line.rstrip("\n"))
        if header:
            if current_path is not None:
                sections.append((current_path, "".join(current_lines)))
            current_path, current_lines = header.group(2), [line]
        elif current_path is not None:
            current_lines.append(line)
    if current_path is not None:
        sections.append((current_path, "".join(current_lines)))
    return sections


def is_blinded_path(path):
    return bool(BLINDED_PATH.search(path))


def is_test_path(path):
    return bool(TEST_PATH.search(path))


def blind_diff(diff):
    return "".join(chunk for path, chunk in split_diff(diff) if not is_blinded_path(path))


def test_paths_in_diff(diff):
    return [path for path, _ in split_diff(diff) if is_test_path(path)]


# Prompt and schema


def render_dimensions(rubric):
    blocks = []
    for dim in rubric["dimensions"]:
        lines = [f"### {dim['id']} {dim['name']}", "", dim["question"], ""]
        lines += [f"- {score}: {text}" for score, text in sorted(dim["anchors"].items())]
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def render_rubric_markdown(rubric):
    """The rubric as human scorers see it during calibration."""
    return f"# {rubric['title']}\n\n{rubric['focus']}\n\n{render_dimensions(rubric)}\n"


def render_prompt(rubric, ticket, candidate_diff, reference_diff, context):
    values = {
        "ticket": ticket,
        "context": context or "(none provided)",
        "candidate_diff": fenced(candidate_diff),
        "reference_diff": fenced(reference_diff),
        "rubric_title": rubric["title"],
        "rubric_focus": rubric["focus"],
        "dimensions": render_dimensions(rubric),
    }
    template = PROMPT_PATH.read_text()
    # One pass, so placeholder-like text inside a diff is never substituted.
    return re.sub(r"\{\{(\w+)\}\}", lambda m: values[m.group(1)], template)


def fenced(diff):
    return f"```diff\n{diff.rstrip()}\n```"


def build_schema(rubric):
    dim_ids = [dim["id"] for dim in rubric["dimensions"]]
    dimension = {
        "type": "object",
        "properties": {
            "evidence": {"type": "string"},
            "score": {"type": "integer", "minimum": 1, "maximum": 5},
        },
        "required": ["evidence", "score"],
    }
    return {
        "type": "object",
        "properties": {
            "scores": {
                "type": "object",
                "properties": {dim_id: dimension for dim_id in dim_ids},
                "required": dim_ids,
            }
        },
        "required": ["scores"],
    }


# Scoring


def validate_run(rubric, run):
    errors = []
    scores = run.get("scores", {}) if isinstance(run, dict) else {}
    for dim in rubric["dimensions"]:
        entry = scores.get(dim["id"])
        if not isinstance(entry, dict):
            errors.append(f"{dim['id']}: missing")
            continue
        score = entry.get("score")
        if not isinstance(score, int) or not 1 <= score <= 5:
            errors.append(f"{dim['id']}: score {score} outside 1-5")
        if not str(entry.get("evidence", "")).strip():
            errors.append(f"{dim['id']}: no evidence")
    return errors


def aggregate(rubric, runs):
    dimensions, flags = {}, []
    for dim in rubric["dimensions"]:
        scores = [run["scores"][dim["id"]]["score"] for run in runs]
        spread = max(scores) - min(scores)
        dimensions[dim["id"]] = {
            "name": dim["name"],
            "median": statistics.median(scores),
            "spread": spread,
            "scores": scores,
            "evidence": [run["scores"][dim["id"]]["evidence"] for run in runs],
        }
        if spread > MAX_STABLE_SPREAD:
            flags.append(f"unstable:{dim['id']}")
    mean = statistics.mean(d["median"] for d in dimensions.values())
    return {"dimensions": dimensions, "mean": round(mean, 2), "flags": flags}


def floor_result(rubric, flag):
    dimensions = {
        dim["id"]: {"name": dim["name"], "median": 1, "spread": 0, "scores": [], "evidence": []}
        for dim in rubric["dimensions"]
    }
    return {
        "rubric": rubric["id"],
        "dimensions": dimensions,
        "mean": 1,
        "flags": [flag],
        "valid_runs": 0,
        "invalid_runs": [],
        "cost_usd": 0,
    }


TOKEN_FIELDS = ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")


def add_tokens(total, usage):
    for field in TOKEN_FIELDS:
        total[field] = total.get(field, 0) + int((usage or {}).get(field) or 0)
    return total


def run_judge(rubric, ticket, candidate_diff, reference_diff, context, call, runs=DEFAULT_RUNS):
    """Score a candidate diff.

    `call(prompt, schema)` returns (parsed_json, cost_usd) or
    (parsed_json, cost_usd, usage), where usage holds token counts.
    """
    candidate = blind_diff(candidate_diff)
    if rubric.get("requires_tests") and not test_paths_in_diff(candidate):
        return floor_result(rubric, "no-tests")

    prompt = render_prompt(rubric, ticket, candidate, reference_diff, context)
    schema = build_schema(rubric)
    valid, invalid, cost, tokens = [], [], 0.0, add_tokens({}, None)
    for _ in range(runs):
        try:
            run, run_cost, *usage = call(prompt, schema)
        except JudgeError as e:
            invalid.append([str(e)])
            continue
        cost += run_cost
        add_tokens(tokens, usage[0] if usage else None)
        errors = validate_run(rubric, run)
        if errors:
            invalid.append(errors)
        else:
            valid.append(run)

    min_valid = runs // 2 + 1
    if len(valid) < min_valid:
        raise JudgeError(f"{len(valid)} of {runs} judge runs valid, need {min_valid}: {invalid}")

    result = aggregate(rubric, valid)
    return {
        "rubric": rubric["id"],
        **result,
        "valid_runs": len(valid),
        "invalid_runs": invalid,
        "cost_usd": round(cost, 4),
        "tokens": tokens,
    }


# Claude CLI

# Keeps the user's Claude configuration out of the judge, as the variant runner
# does for variants. Without the first variable, ~/.claude/CLAUDE.md loads.
CLEAN_ENV = {
    "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1",
    "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
    "ENABLE_CLAUDEAI_MCP_SERVERS": "false",
}


def judge_env():
    return {**os.environ, **CLEAN_ENV}


def cli_args(model, effort, schema):
    return [
        "claude",
        "-p",
        "--model", model,
        "--effort", effort,
        "--tools", "",
        # Project settings only, from an empty working directory: no user
        # settings, so no user plugins or hooks.
        "--setting-sources", "project",
        "--strict-mcp-config",
        "--no-session-persistence",
        "--output-format", "json",
        "--json-schema", json.dumps(schema),
    ]


def parse_cli_output(stdout):
    try:
        data = json.loads(stdout)
    except json.JSONDecodeError as e:
        raise JudgeError(f"claude output is not JSON: {e}") from e
    if data.get("is_error"):
        raise JudgeError(f"claude returned an error: {data.get('result')}")
    if data.get("structured_output") is None:
        raise JudgeError(f"claude returned no structured_output: {str(data.get('result'))[:200]}")
    return data["structured_output"], data.get("total_cost_usd", 0.0), data.get("usage") or {}


def make_claude_call(model=DEFAULT_MODEL, effort=DEFAULT_EFFORT):
    def call(prompt, schema):
        # An empty working directory keeps repo instructions out of the judge.
        with tempfile.TemporaryDirectory() as cwd:
            try:
                proc = subprocess.run(
                    cli_args(model, effort, schema),
                    input=prompt,
                    capture_output=True,
                    text=True,
                    cwd=cwd,
                    env=judge_env(),
                    timeout=CALL_TIMEOUT_SECONDS,
                )
            except subprocess.TimeoutExpired as e:
                raise JudgeError(f"claude timed out after {CALL_TIMEOUT_SECONDS}s") from e
        if proc.returncode != 0:
            raise JudgeError(f"claude exited {proc.returncode}: {proc.stderr[-500:]}")
        return parse_cli_output(proc.stdout)

    return call


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--rubric", required=True, help="rubric id or path to rubric JSON")
    parser.add_argument("--print-rubric", action="store_true", help="print the rubric as markdown and exit")
    parser.add_argument("--ticket", type=Path, help="ticket text file")
    parser.add_argument("--candidate", type=Path, help="candidate diff file")
    parser.add_argument("--reference", type=Path, help="reference diff file")
    parser.add_argument("--context", type=Path, help="base-commit contents of touched files")
    parser.add_argument("--runs", type=int, default=DEFAULT_RUNS)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--effort", default=DEFAULT_EFFORT)
    args = parser.parse_args(argv)

    rubric = load_rubric(args.rubric)
    if args.print_rubric:
        print(render_rubric_markdown(rubric))
        return 0
    missing = [name for name in ("ticket", "candidate", "reference") if getattr(args, name) is None]
    if missing:
        parser.error(f"required unless --print-rubric: {', '.join('--' + m for m in missing)}")

    try:
        result = run_judge(
            rubric,
            args.ticket.read_text(),
            args.candidate.read_text(),
            args.reference.read_text(),
            args.context.read_text() if args.context else None,
            make_claude_call(args.model, args.effort),
            runs=args.runs,
        )
    except JudgeError as e:
        print(f"judge failed: {e}", file=sys.stderr)
        return 1
    print(json.dumps({"judge_model": args.model, "judge_effort": args.effort, **result}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
