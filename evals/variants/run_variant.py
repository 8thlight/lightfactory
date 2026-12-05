#!/usr/bin/env python3
"""Run one variant on one case: headless, isolated, with scripted approvals.

Variants:
  rpi      loads the praxis plugin and sends /praxis:research with the
           ticket, then /praxis:plan-tasks, then /praxis:implement, in one
           session. A phase whose .light/sessions artifact already exists is
           skipped, because the skills can hand off to the next phase
           themselves. The approver answers each AskUserQuestion.
  oneshot  plain Claude Code with the same ticket and environment note.
  oneshot-review
           the oneshot prompt, then up to policy.REVIEW_ROUNDS turns asking
           the model to review its change as a strict maintainer and fix
           what it finds. A review turn ending with policy.REVIEW_DONE ends
           the loop. It spends extra compute without the praxis workflow.

The rpi variant runs the praxis model mix: the main session uses --model, and
each praxis subagent uses the model its definition pins.

Writes to runs/<case>/<label>/variant/:
  transcript.jsonl   every SDK message
  approvals.jsonl    each AskUserQuestion and the scripted answer
  denials.jsonl      each tool call the isolation policy refused
  run.json           variant, model, timing, cost, tokens per model, turns,
                     counts, and which workflow steps actually ran. Costs
                     are Claude Code's list-price estimates, not billed
                     amounts.

Run variants one at a time. During a run, the runner locks every path under
EVAL_HOME except the workspace (see locks.py), which also blocks grading or
validating other runs. If a run is killed before it restores the locks, run
`run_variant.py unlock <case> <label>`.

Needs the claude-agent-sdk package: uv run --with claude-agent-sdk python ...
"""

import argparse
import asyncio
import dataclasses
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ARMS_DIR = Path(__file__).resolve().parent
EVALS_DIR = ARMS_DIR.parent
REPO_DIR = EVALS_DIR.parent
sys.path.insert(0, str(EVALS_DIR / "harness"))
sys.path.insert(0, str(ARMS_DIR))

import approver  # noqa: E402
import cases  # noqa: E402
import locks  # noqa: E402
import policy  # noqa: E402

PLUGIN_DIR = REPO_DIR / "plugins" / "praxis"
DEFAULT_MODEL = "claude-opus-5-5"
DEFAULT_BUDGET_USD = 100.0
DEFAULT_WALL_HOURS = 4.0
MAX_CONTINUATIONS = 3
CONTINUATION_PROMPT = "Proceed with your recommendation."


def to_jsonable(obj):
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return {"type": type(obj).__name__, **{k: to_jsonable(v) for k, v in dataclasses.asdict(obj).items()}}
    if isinstance(obj, dict):
        return {str(k): to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_jsonable(v) for v in obj]
    if isinstance(obj, (str, int, float, bool)) or obj is None:
        return obj
    return str(obj)


class Recorder:
    def __init__(self, out_dir):
        out_dir.mkdir(parents=True, exist_ok=True)
        self.files = {name: open(out_dir / f"{name}.jsonl", "a") for name in ("transcript", "approvals", "denials")}
        self.approvals = self.denials = 0
        self.callback_calls = {}
        self.hook_calls = {}

    def write(self, name, payload):
        entry = {"at": datetime.now(timezone.utc).isoformat(), **payload}
        self.files[name].write(json.dumps(to_jsonable(entry)) + "\n")
        self.files[name].flush()

    def message(self, message):
        self.write("transcript", {"message": message})

    def approval(self, audit):
        self.approvals += len(audit)
        for entry in audit:
            self.write("approvals", entry)

    def denial(self, tool_name, tool_input, reason):
        self.denials += 1
        self.write("denials", {"tool": tool_name, "input": tool_input, "reason": reason})

    def close(self):
        for f in self.files.values():
            f.close()


def make_can_use_tool(rules, fence, recorder):
    from claude_agent_sdk.types import PermissionResultAllow, PermissionResultDeny

    async def can_use_tool(tool_name, tool_input, context):
        recorder.callback_calls[tool_name] = recorder.callback_calls.get(tool_name, 0) + 1
        if tool_name == "AskUserQuestion":
            answers, audit = approver.answer_questions(tool_input, rules)
            recorder.approval(audit)
            return PermissionResultAllow(
                updated_input={"questions": tool_input.get("questions", []), "answers": answers}
            )
        allowed, reason = policy.decide(tool_name, tool_input, fence)
        if not allowed:
            recorder.denial(tool_name, tool_input, reason)
            return PermissionResultDeny(message=reason)
        return PermissionResultAllow(updated_input=tool_input)

    return can_use_tool


def make_fence_hook(fence, recorder):
    """PreToolUse hook that applies the fence to every tool call.

    The permission callback sees only calls that ask for permission, so it
    never sees Read, Grep or Glob. This hook sees those and subagents' calls.
    The SDK also needs a PreToolUse hook registered before can_use_tool
    receives any call.
    """

    async def fence_hook(input_data, tool_use_id, context):
        tool_name = input_data.get("tool_name", "")
        recorder.hook_calls[tool_name] = recorder.hook_calls.get(tool_name, 0) + 1
        if tool_name == "AskUserQuestion":
            return {"continue_": True}
        allowed, reason = policy.decide(tool_name, input_data.get("tool_input") or {}, fence, input_data.get("cwd"))
        if allowed:
            return {"continue_": True}
        recorder.denial(tool_name, input_data.get("tool_input"), reason)
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        }

    return fence_hook


def clear_previous_sessions(workspace):
    """Delete session files left by an earlier run in this workspace path.

    A rerun with --force reuses the workspace path, so the fence would let it
    read the earlier attempt's transcripts and tool output.
    """
    slug = policy.session_slug(workspace)
    for path in (Path.home() / ".claude" / "projects" / slug, policy.claude_tmp_root() / slug):
        if path.exists():
            shutil.rmtree(path)


def build_options(args, case, workspace, can_use_tool, fence_hook):
    from claude_agent_sdk import ClaudeAgentOptions, HookMatcher

    extra = {"effort": args.effort} if args.effort else {}
    return ClaudeAgentOptions(
        cwd=str(workspace),
        model=args.model,
        setting_sources=["project"],
        strict_mcp_config=True,
        plugins=[{"type": "local", "path": str(PLUGIN_DIR)}] if args.variant == "rpi" else [],
        disallowed_tools=policy.DISALLOWED_TOOLS,
        can_use_tool=can_use_tool,
        hooks={"PreToolUse": [HookMatcher(matcher=None, hooks=[fence_hook])]},
        settings=json.dumps(policy.SETTINGS),
        max_budget_usd=args.max_budget_usd,
        env={**policy.CLEAN_ENV, "JAVA_HOME": cases.java_home(case)},
        **extra,
    )


def result_summary(message):
    return {
        "subtype": message.subtype,
        "is_error": message.is_error,
        "num_turns": message.num_turns,
        "duration_ms": message.duration_ms,
        "total_cost_usd": message.total_cost_usd,
        "usage": to_jsonable(message.usage),
        "model_usage": to_jsonable(getattr(message, "model_usage", None)),
        "session_id": message.session_id,
    }


def last_main_text(message):
    """Text of a top-level assistant message, ignoring subagent messages."""
    if getattr(message, "parent_tool_use_id", None):
        return None
    texts = [b.text for b in message.content if type(b).__name__ == "TextBlock"]
    return texts[-1] if texts else None


def light_artifacts(workspace):
    light = workspace / ".light" / "sessions"
    return sorted(p.name for p in light.iterdir()) if light.exists() else []


class BackgroundTasks:
    """Tracks the session's background tasks from its system messages.

    A ResultMessage ends a turn, not the work: a turn can end while background
    subagents or shells run. When one finishes, the session injects a turn of
    its own that reports it, and the model continues there. The runner keeps
    reading until no task is running and no finished task's turn is pending,
    as a user waits for their agents before typing the next phase.
    """

    def __init__(self):
        self.running = set()
        self.finished_since_result = False

    def observe(self, message):
        if getattr(message, "subtype", None) == "background_tasks_changed":
            running = {t["task_id"] for t in message.data.get("tasks", [])}
            if self.running - running:
                self.finished_since_result = True
            self.running = running
        elif type(message).__name__ == "ResultMessage":
            self.finished_since_result = False

    def turn_pending(self):
        return bool(self.running) or self.finished_since_result


async def run_phase(client, prompt, recorder, state, background):
    """Send one phase's prompt, then continue while turns end on a question.

    Waits out background tasks before the phase counts as finished.
    Returns (finished_ok, text of the last top-level assistant message).
    """
    from claude_agent_sdk import AssistantMessage, ResultMessage

    next_prompt = prompt
    while True:
        await client.query(next_prompt)
        last_text = ""
        while True:
            async for message in client.receive_response():
                recorder.message(message)
                background.observe(message)
                if isinstance(message, AssistantMessage):
                    last_text = last_main_text(message) or last_text
                elif isinstance(message, ResultMessage):
                    state["results"].append(result_summary(message))
            if not background.turn_pending():
                break
            recorder.write("transcript", {"waiting_for_background_tasks": sorted(background.running)})
        finished_ok = state["results"] and state["results"][-1]["subtype"] == "success"
        if not finished_ok:
            return False, last_text
        if state["continuations"] < MAX_CONTINUATIONS and policy.needs_continuation(last_text):
            state["continuations"] += 1
            recorder.write("transcript", {"continuation": CONTINUATION_PROMPT, "after": last_text[-500:]})
            next_prompt = CONTINUATION_PROMPT
            continue
        return True, last_text


async def run_session(options, phases, workspace, recorder, state):
    """Run the phases in one session.

    A phase whose artifact exists is skipped. Review phases stop after the
    first review turn that reports nothing left to change.
    """
    from claude_agent_sdk import ClaudeSDKClient

    reviews_done = False
    background = BackgroundTasks()
    async with ClaudeSDKClient(options=options) as client:
        for name, prompt, done_pattern in phases:
            skip = None
            if policy.phase_done(done_pattern, light_artifacts(workspace)):
                skip = "artifact already exists"
            elif name.startswith("review-") and reviews_done:
                skip = "an earlier review found nothing to change"
            if skip:
                state["phases"].append({"phase": name, "sent": False})
                recorder.write("transcript", {"phase": name, "skipped": skip})
                continue
            recorder.write("transcript", {"phase": name, "prompt": prompt})
            state["phases"].append({"phase": name, "sent": True})
            ok, last_text = await run_phase(client, prompt, recorder, state, background)
            if not ok:
                return
            if name.startswith("review-") and policy.review_done(last_text):
                reviews_done = True


def workflow_trace(transcript_path, workspace):
    """Which skills and subagents ran, and which .light artifacts exist.

    A model can read a skill and choose not to follow it. The trace records
    which steps ran. A run that skips steps still counts as an RPI result.
    """
    skills, subagents = [], []
    for line in open(transcript_path):
        message = json.loads(line).get("message") or {}
        for block in message.get("content") or [] if isinstance(message.get("content"), list) else []:
            if not isinstance(block, dict) or "name" not in block or "input" not in block:
                continue
            tool_input = block["input"] or {}
            if block["name"] == "Skill":
                skills.append(tool_input.get("skill") or tool_input.get("command") or "?")
            elif block["name"] in ("Task", "Agent"):
                subagents.append(tool_input.get("subagent_type") or "general-purpose")
    return {
        "skills": skills,
        "subagents": {name: subagents.count(name) for name in sorted(set(subagents))},
        "light_artifacts": light_artifacts(workspace),
    }


MODEL_USAGE_FIELDS = ("inputTokens", "outputTokens", "cacheReadInputTokens", "cacheCreationInputTokens", "costUSD")


def model_usage_totals(results):
    """Tokens and cost per model, summed over results.

    Each SDK result reports only its own query, so the sum covers the run.
    """
    totals = {}
    for result in results:
        for model, usage in (result.get("model_usage") or {}).items():
            if not isinstance(usage, dict):
                continue
            entry = totals.setdefault(model, {field: 0 for field in MODEL_USAGE_FIELDS})
            for field in MODEL_USAGE_FIELDS:
                entry[field] += usage.get(field) or 0
    return totals


def stop_gradle_daemons(case, workspace):
    env = {**os.environ, "JAVA_HOME": cases.java_home(case)}
    subprocess.run(["./gradlew", "--stop", "-q"], cwd=workspace, env=env, capture_output=True)


def run(args):
    case = cases.load_case(args.case)
    workdir = cases.run_dir(case["id"], args.label)
    variant_dir = workdir / "variant"
    if variant_dir.exists() and not args.force:
        raise cases.CaseError(f"{variant_dir} exists; pass --force to prepare a fresh workspace and rerun")
    workdir = cases.prepare(case, args.label, force=True)
    workspace = workdir / "workspace"
    clear_previous_sessions(workspace)

    phases = policy.build_phases(args.variant, case["ticket_path"].read_text())
    variant_dir.mkdir(parents=True)
    (variant_dir / "prompt.md").write_text("\n\n---\n\n".join(f"# {name}\n\n{prompt}" for name, prompt, _ in phases))
    recorder = Recorder(variant_dir)
    fence = policy.make_fence(
        cases.EVAL_HOME, workspace, REPO_DIR, plugin_dir=PLUGIN_DIR if args.variant == "rpi" else None
    )
    can_use_tool = make_can_use_tool(approver.load_rules(), fence, recorder)
    options = build_options(args, case, workspace, can_use_tool, make_fence_hook(fence, recorder))
    # Every variant starts with no Gradle daemon, so no variant inherits a warm one.
    stop_gradle_daemons(case, workspace)
    lock_record = variant_dir / "locks.json"
    locked = locks.lock(cases.EVAL_HOME, workspace, lock_record)

    state = {"results": [], "continuations": 0, "phases": []}
    started = time.monotonic()
    started_at = datetime.now(timezone.utc).isoformat()
    timed_out, error = False, None
    try:
        asyncio.run(asyncio.wait_for(run_session(options, phases, workspace, recorder, state), args.wall_hours * 3600))
    except asyncio.TimeoutError:
        timed_out = True
    except Exception as e:  # recorded so a crashed run still leaves a run.json
        error = f"{type(e).__name__}: {e}"
    finally:
        recorder.close()
        stop_gradle_daemons(case, workspace)
        locks.unlock(lock_record)

    costs = [r["total_cost_usd"] or 0 for r in state["results"]]
    summary = {
        "case": case["id"],
        "label": args.label,
        "variant": args.variant,
        "model": args.model,
        "effort": args.effort,
        "started_at": started_at,
        "wall_seconds": round(time.monotonic() - started, 1),
        "timed_out": timed_out,
        "error": error,
        "max_budget_usd": args.max_budget_usd,
        "results": state["results"],
        "cost_usd_last_result": costs[-1] if costs else None,
        "cost_usd_sum_of_results": round(sum(costs), 4),
        "model_usage_sum_of_results": model_usage_totals(state["results"]),
        "num_turns": sum(r["num_turns"] or 0 for r in state["results"]),
        "continuations": state["continuations"],
        "phases": state["phases"],
        "approvals": recorder.approvals,
        "denials": recorder.denials,
        "callback_calls": recorder.callback_calls,
        "hook_calls": recorder.hook_calls,
        "locked_paths": len(locked),
        "workflow": workflow_trace(variant_dir / "transcript.jsonl", workspace),
    }
    (variant_dir / "run.json").write_text(json.dumps(summary, indent=2))
    return summary


def main(argv=None):
    if argv is None:
        argv = sys.argv[1:]
    if argv[:1] == ["unlock"]:
        if len(argv) != 3:
            print("usage: run_variant.py unlock <case> <label>", file=sys.stderr)
            return 2
        restored = locks.unlock(cases.run_dir(argv[1], argv[2]) / "variant" / "locks.json")
        print(f"restored {len(restored)} paths")
        return 0
    parser = argparse.ArgumentParser(description="Run one variant on one case.")
    parser.add_argument("case")
    parser.add_argument("variant", choices=policy.VARIANTS)
    parser.add_argument("label", help="run name, such as rpi-1 or oneshot-1")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--effort", help="effort level for every variant; omit for the CLI default")
    parser.add_argument("--max-budget-usd", type=float, default=DEFAULT_BUDGET_USD)
    parser.add_argument("--wall-hours", type=float, default=DEFAULT_WALL_HOURS)
    parser.add_argument("--grade", action="store_true", help="grade the workspace after the run")
    parser.add_argument("--force", action="store_true", help="replace an existing run with this label")
    args = parser.parse_args(argv)

    try:
        summary = run(args)
        print(json.dumps({k: v for k, v in summary.items() if k != "results"}, indent=2))
        if args.grade:
            report = cases.grade(cases.load_case(args.case), cases.run_dir(args.case, args.label))
            print(json.dumps(report["hidden_tests"], indent=2))
    except cases.CaseError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
