"""Scripted answers for AskUserQuestion in headless variant runs.

The approver stands in for a user who approves whatever the workflow
recommends. Rules in approver.json override that for specific questions,
such as ending the run at the post-implementation menu.
"""

import json
import re
from pathlib import Path

DEFAULT_RULES = Path(__file__).resolve().parent / "approver.json"


def load_rules(path=DEFAULT_RULES):
    return json.loads(Path(path).read_text())["rules"]


def is_recommended(option):
    text = f"{option.get('label', '')} {option.get('description', '')}"
    return "recommended" in text.lower()


def choose(question, rules):
    """Return (answer, reason) for one AskUserQuestion question."""
    text = question.get("question", "")
    options = question.get("options") or []
    for rule in rules:
        if re.search(rule["match"], text, flags=re.IGNORECASE | re.DOTALL):
            wanted = rule["answer"]
            label = next((o["label"] for o in options if o["label"].lower() == wanted.lower()), None)
            return (label or wanted), f"rule: {rule['match']}"
    recommended = next((o for o in options if is_recommended(o)), None)
    if recommended:
        return recommended["label"], "recommended option"
    if options:
        return options[0]["label"], "first option"
    return "Proceed with your recommendation.", "no options"


def answer_questions(tool_input, rules):
    """Answer every question in an AskUserQuestion input.

    Returns ({question text: answer}, [audit entries]).
    """
    answers, audit = {}, []
    for question in tool_input.get("questions", []):
        answer, reason = choose(question, rules)
        answers[question["question"]] = answer
        audit.append({
            "question": question["question"],
            "options": [o.get("label") for o in question.get("options") or []],
            "answer": answer,
            "reason": reason,
        })
    return answers, audit
