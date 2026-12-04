import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "judge"))

import assertion  # noqa: E402
import judge  # noqa: E402

CANDIDATE = """diff --git a/src/cart.py b/src/cart.py
--- a/src/cart.py
+++ b/src/cart.py
@@ -1 +1 @@
-x
+y
"""


@pytest.fixture
def case(tmp_path):
    (tmp_path / "ticket.md").write_text("Round totals")
    (tmp_path / "reference.diff").write_text("REFERENCE")
    return {
        "vars": {"ticket": str(tmp_path / "ticket.md"), "reference_diff": str(tmp_path / "reference.diff")},
        "config": {"rubric": "change-quality"},
    }


def scores(value):
    return {"scores": {f"C{i}": {"evidence": "src/cart.py:1", "score": value} for i in range(1, 6)}}


@pytest.fixture
def judged(monkeypatch):
    seen = {}

    def fake_make_call(model, effort):
        seen["model"] = model

        def call(prompt, schema):
            seen["prompt"] = prompt
            return scores(4), 0.1

        return call

    monkeypatch.setattr(judge, "make_claude_call", fake_make_call)
    return seen


def test_scores_a_raw_diff_output(case, judged):
    result = assertion.get_assert(CANDIDATE, case)
    assert result["score"] == 0.8
    assert result["pass"] is True
    assert "Round totals" in judged["prompt"]
    assert "REFERENCE" in judged["prompt"]


def test_reads_the_diff_from_a_json_output(case, judged):
    assertion.get_assert(json.dumps({"diff": CANDIDATE}), case)
    assert "src/cart.py" in judged["prompt"]


def test_reports_one_component_per_dimension(case, judged):
    result = assertion.get_assert(CANDIDATE, case)
    components = result["componentResults"]
    assert [c["assertion"]["metric"] for c in components] == [
        "change-quality/C1",
        "change-quality/C2",
        "change-quality/C3",
        "change-quality/C4",
        "change-quality/C5",
    ]
    assert components[0]["score"] == 0.8


def test_names_the_rubric_metric(case, judged):
    assert assertion.get_assert(CANDIDATE, case)["namedScores"] == {"change-quality": 4}


def test_fails_below_the_configured_threshold(case, judged):
    case["config"]["threshold"] = 4.5
    assert assertion.get_assert(CANDIDATE, case)["pass"] is False


def test_judge_failure_becomes_a_failed_assertion(case, monkeypatch):
    def failing_make_call(model, effort):
        def call(prompt, schema):
            raise judge.JudgeError("claude exited 1")

        return call

    monkeypatch.setattr(judge, "make_claude_call", failing_make_call)
    result = assertion.get_assert(CANDIDATE, case)
    assert result["pass"] is False
    assert result["score"] == 0
    assert "claude exited 1" in result["reason"]
