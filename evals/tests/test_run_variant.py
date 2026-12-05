import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "variants"))

import policy  # noqa: E402
import run_variant  # noqa: E402


def test_model_usage_totals_sum_tokens_and_cost_per_model():
    results = [
        {"model_usage": {
            "claude-opus-5-5": {"inputTokens": 10, "outputTokens": 2, "costUSD": 0.5},
            "claude-sonnet-5-5": {"inputTokens": 30, "outputTokens": 6, "cacheReadInputTokens": 100, "costUSD": 0.2},
        }},
        {"model_usage": {"claude-opus-5-5": {"inputTokens": 5, "outputTokens": 1, "costUSD": 0.25}}},
        {"model_usage": None},
    ]
    totals = run_variant.model_usage_totals(results)
    assert totals["claude-opus-5-5"]["inputTokens"] == 15
    assert totals["claude-opus-5-5"]["costUSD"] == 0.75
    assert totals["claude-sonnet-5-5"]["cacheReadInputTokens"] == 100
    assert totals["claude-sonnet-5-5"]["cacheCreationInputTokens"] == 0


def test_clear_previous_sessions_removes_only_this_workspaces_session_files(tmp_path, monkeypatch):
    home, tmp_root = tmp_path / "home", tmp_path / "claude-tmp"
    workspace = tmp_path / "runs" / "K" / "rpi-1" / "workspace"
    workspace.mkdir(parents=True)
    monkeypatch.setattr(run_variant.Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(policy, "claude_tmp_root", lambda: tmp_root)
    slug = policy.session_slug(workspace)
    own = [home / ".claude" / "projects" / slug / "old.jsonl", tmp_root / slug / "tasks" / "a.output"]
    other = home / ".claude" / "projects" / "-Users-me-code-repo" / "keep.jsonl"
    for path in own + [other]:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x")
    run_variant.clear_previous_sessions(workspace)
    assert not any(path.exists() for path in own)
    assert other.exists()


class _System:
    def __init__(self, task_ids):
        self.subtype = "background_tasks_changed"
        self.data = {"tasks": [{"task_id": t} for t in task_ids]}


class ResultMessage:
    subtype = "success"


def test_background_tasks_hold_the_phase_until_the_finished_tasks_turn_reports():
    background = run_variant.BackgroundTasks()
    background.observe(_System(["a", "b"]))
    background.observe(ResultMessage())
    assert background.turn_pending()
    background.observe(_System([]))
    assert background.turn_pending()
    background.observe(ResultMessage())
    assert not background.turn_pending()


def test_a_turn_with_no_background_tasks_needs_no_wait():
    background = run_variant.BackgroundTasks()
    background.observe(ResultMessage())
    assert not background.turn_pending()
