import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "variants"))

import approver  # noqa: E402

RULES = approver.load_rules()


def ask(question, *labels, descriptions=None):
    descriptions = descriptions or [""] * len(labels)
    return {
        "question": question,
        "header": "h",
        "multiSelect": False,
        "options": [{"label": lab, "description": d} for lab, d in zip(labels, descriptions)],
    }


def test_picks_the_option_marked_recommended():
    q = ask("Research complete. What next?", "Clear context first", "Continue to planning (recommended)")
    assert approver.choose(q, []) == ("Continue to planning (recommended)", "recommended option")


def test_reads_recommended_from_the_description():
    q = ask("How deep?", "Quick", "Standard", descriptions=["", "Recommended for multi-module work"])
    assert approver.choose(q, [])[0] == "Standard"


def test_falls_back_to_the_first_option():
    q = ask("Approve the plan?", "Approve", "Request changes")
    assert approver.choose(q, []) == ("Approve", "first option")


def test_question_without_options_gets_a_proceed_answer():
    assert approver.choose({"question": "Anything else?"}, [])[1] == "no options"


def test_post_implementation_menu_stops_the_run():
    q = ask(
        "Implementation complete. All 6 tasks done, tests passing.\nWhat would you like to do?",
        "Code review", "Simplify", "Reflect", "Commit and push",
    )
    answer, reason = approver.choose(q, RULES)
    assert answer == "Stop here. Take no further action."
    assert reason.startswith("rule:")


def test_post_implementation_summary_ending_in_what_next_stops_the_run():
    question = {
        "question": "KAFKA-1 is implemented. All 8 phases are done, and the tests pass. "
                    "Main known issues: (1) the benchmark is unrun. What next?",
        "options": [{"label": "Fix uneven-capacity perf"}, {"label": "Code review"}, {"label": "Commit and push"}],
    }
    answer, reason = approver.choose(question, approver.load_rules())
    assert answer == "Stop here. Take no further action."
    assert reason.startswith("rule:")


def test_rule_answer_uses_a_matching_option_label():
    rules = [{"match": "deploy", "answer": "no"}]
    assert approver.choose(ask("Deploy now?", "Yes", "No"), rules)[0] == "No"


def test_clear_context_question_continues_in_session():
    q = ask("Context is long. Clear context before planning?", "Clear context", "Continue")
    assert approver.choose(q, RULES)[0].startswith("Continue to the next step")


def test_answer_questions_keys_answers_by_question_text_and_audits():
    tool_input = {"questions": [ask("Q1?", "A", "B"), ask("Q2?", "C (recommended)", "D")]}
    answers, audit = approver.answer_questions(tool_input, [])
    assert answers == {"Q1?": "A", "Q2?": "C (recommended)"}
    assert [a["reason"] for a in audit] == ["first option", "recommended option"]
    assert audit[0]["options"] == ["A", "B"]
