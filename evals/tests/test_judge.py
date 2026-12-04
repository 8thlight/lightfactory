import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "judge"))

import judge  # noqa: E402

RUBRICS = Path(__file__).resolve().parents[1] / "rubrics"

DIFF = """diff --git a/src/cart.py b/src/cart.py
--- a/src/cart.py
+++ b/src/cart.py
@@ -1,2 +1,3 @@
 def total(items):
-    return sum(items)
+    return round(sum(items), 2)
diff --git a/tests/test_cart.py b/tests/test_cart.py
--- a/tests/test_cart.py
+++ b/tests/test_cart.py
@@ -0,0 +1,2 @@
+def test_total_rounds():
+    assert total([0.1, 0.2]) == 0.3
diff --git a/.light/sessions/2026-12-04-research.md b/.light/sessions/2026-12-04-research.md
--- /dev/null
+++ b/.light/sessions/2026-12-04-research.md
@@ -0,0 +1 @@
+research notes
"""


def change_rubric():
    return judge.load_rubric(RUBRICS / "change-quality.json")


def run_with(scores, evidence="src/cart.py:3 rounds the sum"):
    return {
        "scores": {
            dim: {"evidence": evidence, "score": score} for dim, score in scores.items()
        }
    }


def uniform(score):
    return {f"C{i}": score for i in range(1, 6)}


# Diff handling


def test_split_diff_returns_each_file_path():
    paths = [path for path, _ in judge.split_diff(DIFF)]
    assert paths == [
        "src/cart.py",
        "tests/test_cart.py",
        ".light/sessions/2026-12-04-research.md",
    ]


def test_blind_diff_removes_workflow_artifacts():
    blinded = judge.blind_diff(DIFF)
    assert ".light/" not in blinded
    assert "src/cart.py" in blinded
    assert "tests/test_cart.py" in blinded


@pytest.mark.parametrize(
    "path",
    [".light/x.md", ".yaks/a", ".beads/b", ".claude/settings.json", "sub/.light/x"],
)
def test_blind_patterns_cover_workflow_state(path):
    assert judge.is_blinded_path(path)


@pytest.mark.parametrize(
    "path",
    [
        "tests/test_cart.py",
        "test/cart_test.go",
        "src/__tests__/cart.ts",
        "src/cart.test.ts",
        "spec/cart_spec.rb",
        "src/cart.spec.js",
        "pkg/test_util.py",
    ],
)
def test_is_test_path_recognizes_common_layouts(path):
    assert judge.is_test_path(path)


@pytest.mark.parametrize("path", ["src/cart.py", "src/contest.py", "lib/attestation.rb"])
def test_is_test_path_rejects_source_files(path):
    assert not judge.is_test_path(path)


def test_test_paths_in_diff_lists_only_tests():
    assert judge.test_paths_in_diff(DIFF) == ["tests/test_cart.py"]


# Prompt and schema


def test_prompt_contains_inputs_and_every_anchor():
    rubric = change_rubric()
    prompt = judge.render_prompt(rubric, "Round totals", "CANDIDATE", "REFERENCE", "CONTEXT")
    for text in ["Round totals", "CANDIDATE", "REFERENCE", "CONTEXT", rubric["focus"]]:
        assert text in prompt
    for dim in rubric["dimensions"]:
        assert dim["id"] in prompt
        for anchor in dim["anchors"].values():
            assert anchor in prompt


def test_prompt_marks_missing_context():
    prompt = judge.render_prompt(change_rubric(), "t", "c", "r", None)
    assert "(none provided)" in prompt


def test_schema_requires_every_dimension():
    schema = judge.build_schema(change_rubric())
    assert schema["required"] == ["scores"]
    assert schema["properties"]["scores"]["required"] == ["C1", "C2", "C3", "C4", "C5"]
    score = schema["properties"]["scores"]["properties"]["C1"]["properties"]["score"]
    assert score == {"type": "integer", "minimum": 1, "maximum": 5}


# Run validation


def test_valid_run_has_no_errors():
    assert judge.validate_run(change_rubric(), run_with(uniform(4))) == []


def test_run_missing_a_dimension_is_invalid():
    run = run_with(uniform(4))
    del run["scores"]["C3"]
    assert judge.validate_run(change_rubric(), run) == ["C3: missing"]


def test_run_with_out_of_range_score_is_invalid():
    run = run_with({**uniform(4), "C2": 6})
    assert judge.validate_run(change_rubric(), run) == ["C2: score 6 outside 1-5"]


def test_run_with_blank_evidence_is_invalid():
    run = run_with(uniform(4), evidence="  ")
    errors = judge.validate_run(change_rubric(), run)
    assert len(errors) == 5
    assert errors[0] == "C1: no evidence"


# Aggregation


def test_aggregate_takes_median_and_spread_per_dimension():
    runs = [run_with(uniform(2)), run_with(uniform(4)), run_with(uniform(5))]
    result = judge.aggregate(change_rubric(), runs)
    c1 = result["dimensions"]["C1"]
    assert c1["median"] == 4
    assert c1["scores"] == [2, 4, 5]
    assert c1["spread"] == 3
    assert result["mean"] == 4


def test_aggregate_flags_dimensions_with_spread_over_one():
    runs = [
        run_with({**uniform(3), "C4": 1}),
        run_with({**uniform(3), "C4": 3}),
        run_with(uniform(3)),
    ]
    result = judge.aggregate(change_rubric(), runs)
    assert result["flags"] == ["unstable:C4"]


# Judge loop


def fake_call(responses):
    calls = []

    def call(prompt, schema):
        calls.append(prompt)
        return responses[len(calls) - 1], 0.25

    call.calls = calls
    return call


def test_judge_runs_n_times_and_aggregates():
    call = fake_call([run_with(uniform(3)), run_with(uniform(4)), run_with(uniform(4))])
    result = judge.run_judge(change_rubric(), "t", DIFF, DIFF, None, call, runs=3)
    assert len(call.calls) == 3
    assert result["valid_runs"] == 3
    assert result["dimensions"]["C1"]["median"] == 4
    assert result["cost_usd"] == 0.75


def test_judge_blinds_the_candidate_diff_before_prompting():
    call = fake_call([run_with(uniform(3))] * 3)
    judge.run_judge(change_rubric(), "t", DIFF, "ref", None, call, runs=3)
    assert ".light/" not in call.calls[0]


def test_judge_drops_invalid_runs():
    bad = run_with(uniform(9))
    call = fake_call([run_with(uniform(3)), bad, run_with(uniform(5))])
    result = judge.run_judge(change_rubric(), "t", DIFF, DIFF, None, call, runs=3)
    assert result["valid_runs"] == 2
    assert result["dimensions"]["C1"]["median"] == 4
    assert len(result["invalid_runs"]) == 1
    assert result["invalid_runs"][0][0] == "C1: score 9 outside 1-5"


def test_judge_fails_when_too_few_runs_are_valid():
    bad = run_with(uniform(9))
    call = fake_call([bad, bad, run_with(uniform(3))])
    with pytest.raises(judge.JudgeError, match="1 of 3 judge runs valid, need 2"):
        judge.run_judge(change_rubric(), "t", DIFF, DIFF, None, call, runs=3)


def test_judge_treats_a_failed_call_as_an_invalid_run():
    def call(prompt, schema):
        if not hasattr(call, "n"):
            call.n = 0
        call.n += 1
        if call.n == 1:
            raise judge.JudgeError("claude exited 1")
        return run_with(uniform(4)), 0.1

    result = judge.run_judge(change_rubric(), "t", DIFF, DIFF, None, call, runs=3)
    assert result["valid_runs"] == 2
    assert result["invalid_runs"] == [["claude exited 1"]]


def test_test_quality_floors_to_one_when_candidate_adds_no_tests():
    rubric = judge.load_rubric(RUBRICS / "test-quality.json")
    source_only = DIFF.split("diff --git a/tests")[0]
    call = fake_call([])
    result = judge.run_judge(rubric, "t", source_only, DIFF, None, call, runs=3)
    assert call.calls == []
    assert result["mean"] == 1
    assert result["flags"] == ["no-tests"]
    assert all(d["median"] == 1 for d in result["dimensions"].values())


# Claude CLI call


def test_parse_cli_output_reads_structured_output_and_cost():
    stdout = json.dumps(
        {"is_error": False, "structured_output": {"scores": {}}, "total_cost_usd": 0.5}
    )
    assert judge.parse_cli_output(stdout) == ({"scores": {}}, 0.5, {})


def test_parse_cli_output_returns_token_usage():
    stdout = json.dumps({"is_error": False, "structured_output": {}, "total_cost_usd": 0.5,
                         "usage": {"input_tokens": 10, "output_tokens": 3}})
    assert judge.parse_cli_output(stdout)[2] == {"input_tokens": 10, "output_tokens": 3}


def test_judge_sums_tokens_across_runs():
    usage = {"input_tokens": 100, "output_tokens": 20, "cache_read_input_tokens": 5}
    result = judge.run_judge(change_rubric(), "t", DIFF, DIFF, None,
                             lambda prompt, schema: (run_with(uniform(4)), 0.1, usage), runs=3)
    assert result["tokens"] == {"input_tokens": 300, "output_tokens": 60,
                                "cache_creation_input_tokens": 0, "cache_read_input_tokens": 15}


def test_judge_env_keeps_user_claude_config_out(monkeypatch):
    monkeypatch.setenv("PATH", "/usr/bin")
    env = judge.judge_env()
    assert env["CLAUDE_CODE_DISABLE_CLAUDE_MDS"] == "1"
    assert env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] == "1"
    assert env["PATH"] == "/usr/bin"


def test_parse_cli_output_rejects_error_results():
    stdout = json.dumps({"is_error": True, "result": "rate limited"})
    with pytest.raises(judge.JudgeError, match="rate limited"):
        judge.parse_cli_output(stdout)


def test_parse_cli_output_rejects_missing_structured_output():
    stdout = json.dumps({"is_error": False, "result": "not json"})
    with pytest.raises(judge.JudgeError, match="no structured_output"):
        judge.parse_cli_output(stdout)


def test_cli_args_pin_model_effort_and_disable_tools():
    args = judge.cli_args("claude-fable-5-2", "high", {"type": "object"})
    assert args[:2] == ["claude", "-p"]
    assert args[args.index("--model") + 1] == "claude-fable-5-2"
    assert args[args.index("--effort") + 1] == "high"
    assert args[args.index("--tools") + 1] == ""
    assert "--strict-mcp-config" in args
    assert args[args.index("--setting-sources") + 1] == "project"
    assert json.loads(args[args.index("--json-schema") + 1]) == {"type": "object"}
