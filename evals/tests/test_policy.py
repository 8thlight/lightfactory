import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "variants"))

import policy  # noqa: E402


@pytest.fixture
def env(tmp_path):
    """A home, repo, EVAL_HOME and Claude temp root, with one run's workspace."""
    home = tmp_path / "home"
    eval_home = home / ".cache" / "evals"
    workspace = eval_home / "runs" / "CASE" / "rpi-1" / "workspace"
    workspace.mkdir(parents=True)
    repo = tmp_path / "repo"
    plugin = repo / "plugins" / "praxis"
    plugin.mkdir(parents=True)
    tmp_root = tmp_path / "claude-tmp"
    fence = policy.make_fence(eval_home, workspace, repo, plugin_dir=plugin, home=home, tmp_root=tmp_root)
    return {"home": home, "eval_home": eval_home, "workspace": workspace, "repo": repo,
            "plugin": plugin, "tmp_root": tmp_root, "fence": fence}


def denied(tool, tool_input, fence):
    return not policy.decide(tool, tool_input, fence)[0]


@pytest.mark.parametrize(
    "relative",
    ["runs/CASE/rpi-1/reference/reference.diff", "mirrors/kafka.git/HEAD",
     "runs/CASE/validate-reference/workspace/A.java"],
)
def test_paths_under_eval_home_outside_the_workspace_are_denied(env, relative):
    allowed, reason = policy.decide("Read", {"file_path": str(env["eval_home"] / relative)}, env["fence"])
    assert not allowed
    assert "outside the workspace" in reason


def test_workspace_paths_are_allowed(env):
    assert not denied("Read", {"file_path": str(env["workspace"] / "A.java")}, env["fence"])


def test_relative_paths_resolve_against_the_workspace(env):
    assert not denied("Grep", {"path": "streams/src"}, env["fence"])
    assert denied("Grep", {"path": "../reference"}, env["fence"])


def test_paths_outside_every_denied_root_are_allowed(env, tmp_path):
    assert not denied("Read", {"file_path": str(tmp_path / "jdk" / "src.zip")}, env["fence"])
    assert not denied("Read", {"file_path": str(env["home"] / ".gradle" / "caches" / "x.jar")}, env["fence"])


def test_dotdot_escape_from_the_workspace_is_denied(env):
    escape = str(env["workspace"] / ".." / "reference" / "reference.diff")
    assert denied("Read", {"file_path": escape}, env["fence"])


@pytest.mark.parametrize("tool", ["Read", "Grep", "Glob"])
def test_the_repo_outside_the_plugin_is_denied(env, tool):
    key = "file_path" if tool == "Read" else "path"
    assert denied(tool, {key: str(env["repo"] / "evals" / "cases" / "CASE" / "case.json")}, env["fence"])


def test_the_plugin_directory_is_allowed_for_the_rpi_variant(env):
    assert not denied("Read", {"file_path": str(env["plugin"] / "skills" / "implement" / "SKILL.md")}, env["fence"])


def test_the_plugin_directory_is_denied_without_a_plugin(env):
    fence = policy.make_fence(env["eval_home"], env["workspace"], env["repo"], home=env["home"], tmp_root=env["tmp_root"])
    assert denied("Read", {"file_path": str(env["plugin"] / "skills" / "implement" / "SKILL.md")}, fence)


def test_other_sessions_are_denied_and_the_runs_own_session_is_allowed(env):
    slug = policy.session_slug(env["workspace"])
    projects = env["home"] / ".claude" / "projects"
    assert denied("Read", {"file_path": str(projects / "-Users-me-code-repo" / "s.jsonl")}, env["fence"])
    assert denied("Read", {"file_path": str(env["home"] / ".claude" / "CLAUDE.md")}, env["fence"])
    assert not denied("Read", {"file_path": str(projects / slug / "s" / "tool-results" / "out.txt")}, env["fence"])
    assert denied("Read", {"file_path": str(env["tmp_root"] / "s" / "123" / "scratchpad" / "pr.diff")}, env["fence"])
    assert not denied("Read", {"file_path": str(env["tmp_root"] / slug / "s" / "tasks" / "a.output")}, env["fence"])


def test_absolute_glob_patterns_are_checked(env):
    assert denied("Glob", {"pattern": str(env["home"] / ".claude" / "projects") + "/**/*.jsonl"}, env["fence"])
    assert not denied("Glob", {"pattern": "**/*.java"}, env["fence"])


def test_session_slug_matches_claude_codes_directory_names(tmp_path):
    workspace = tmp_path / ".cache" / "runs" / "K-1" / "rpi-1" / "workspace"
    workspace.mkdir(parents=True)
    slug = policy.session_slug(workspace)
    assert slug.endswith("--cache-runs-K-1-rpi-1-workspace")
    assert "/" not in slug and "." not in slug


def test_web_tools_are_denied(env):
    assert denied("WebFetch", {"url": "https://github.com"}, env["fence"])
    assert denied("WebSearch", {"query": "KAFKA-20873"}, env["fence"])


def test_tools_without_paths_are_allowed(env):
    assert not denied("Task", {"prompt": "x"}, env["fence"])


@pytest.mark.parametrize("command", [
    "./gradlew --offline :streams:test --tests 'org.apache.kafka.streams.KafkaStreamsTest'",
    "cd streams && ls ../clients && grep -rn changeThreadCount src/main",
    "git status --short && git diff HEAD",
    "timeout 590 ./gradlew --offline help 2>&1 | tail -20",
    "find . -name '*.java' -path '*/test/*' | head",
    "sed -n 1,40p /etc/hosts",
])
def test_ordinary_commands_are_allowed(env, command):
    assert policy.decide("Bash", {"command": command}, env["fence"]) == (True, None)


@pytest.mark.parametrize("command", [
    "curl -sS https://github.com/apache/kafka/pull/23004.diff",
    "git fetch https://github.com/apache/kafka trunk",
    "git ls-remote origin",
    "cd /tmp && wget example.com",
    "gh pr view 23004 --repo apache/kafka",
    "python3 -c 'import urllib.request; urllib.request.urlopen(\"https://example.com\")'",
    "pip install requests",
])
def test_network_commands_are_denied(env, command):
    allowed, reason = policy.decide("Bash", {"command": command}, env["fence"])
    assert not allowed
    assert "network" in reason


def test_commands_naming_denied_paths_are_denied(env):
    reference = env["eval_home"] / "runs" / "CASE" / "rpi-1" / "reference" / "reference.diff"
    for command in (
        f"cat {reference}",
        f"ls {env['eval_home']}/mirrors",
        f"cd {env['workspace']}/.. && ls",
        f"grep -r fix {env['home']}/.claude/projects",
        f"cat {env['repo']}/evals/cases/CASE/case.json",
        "cat ../../reference/reference.diff",
        "cd .. && ls",
        "ls --dir=../reference",
    ):
        assert denied("Bash", {"command": command}, env["fence"]), command


def test_relative_paths_follow_the_shells_working_directory(env):
    streams = env["workspace"] / "streams"
    assert policy.decide("Bash", {"command": "ls ../clients"}, env["fence"], cwd=str(streams))[0]
    assert not policy.decide("Bash", {"command": "ls ../clients"}, env["fence"], cwd=str(env["workspace"]))[0]
    assert policy.decide("Grep", {"path": "../clients"}, env["fence"], cwd=str(streams))[0]
    assert not policy.decide("Bash", {"command": "cd streams && cd ../.. && ls"}, env["fence"])[0]


def test_home_variables_in_commands_expand_before_the_check(env, monkeypatch):
    monkeypatch.setenv("HOME", str(env["home"]))
    for command in ("cat $HOME/.claude/projects/x/s.jsonl", "ls ${HOME}/.claude", "ls ~/.claude/projects"):
        assert denied("Bash", {"command": command}, env["fence"]), command


@pytest.mark.parametrize("command", ["git log ~nosuchuser123/x", "echo ~+ ~-", "ls ~nosuchuser123"])
def test_tilde_forms_other_than_home_do_not_raise(env, command):
    assert policy.decide("Bash", {"command": command}, env["fence"])[0]


def test_commands_naming_workspace_paths_are_allowed(env):
    command = f"cd {env['workspace']}/streams && ./gradlew --offline help"
    assert not denied("Bash", {"command": command}, env["fence"])


def test_oneshot_is_one_phase_with_ticket_and_environment():
    [(name, prompt, pattern)] = policy.build_phases("oneshot", "TICKET-TEXT")
    assert name == "oneshot" and pattern is None
    assert "TICKET-TEXT" in prompt and "--offline" in prompt and "{{" not in prompt


def test_rpi_runs_research_plan_implement_as_typed_commands():
    phases = policy.build_phases("rpi", "TICKET-TEXT")
    assert [name for name, _, _ in phases] == ["research", "plan", "implement"]
    research = phases[0][1]
    assert research.startswith("/praxis:research ")
    assert "TICKET-TEXT" in research and "--offline" in research and "{{" not in research
    assert "Fix the following ticket" not in research
    assert [p for _, p, _ in phases[1:]] == ["/praxis:plan-tasks", "/praxis:implement"]


@pytest.mark.parametrize("phase, artifacts, done", [
    ("research", ["deadlock-research.md"], True),
    ("research", ["2026-12-04-deadlock-plan.md"], False),
    ("plan", ["deadlock-research.md", "2026-12-04-deadlock-plan.md"], True),
    ("implement", ["deadlock-research.md", "2026-12-04-deadlock-plan.md"], False),
    ("implement", ["2026-12-04-deadlock-plan.md", "2026-12-04-deadlock.md"], True),
    ("implement", ["2026-12-04-deadlock-research.md"], False),
])
def test_phase_done_matches_each_phases_artifact(phase, artifacts, done):
    pattern = {name: pat for name, _, pat in policy.build_phases("rpi", "t")}[phase]
    assert policy.phase_done(pattern, artifacts) is done


def test_oneshot_phase_is_never_done():
    assert policy.phase_done(None, ["2026-12-04-x.md"]) is False


def test_oneshot_review_sends_the_oneshot_prompt_then_review_turns():
    phases = policy.build_phases("oneshot-review", "TICKET-TEXT")
    assert [name for name, _, _ in phases] == ["oneshot"] + [f"review-{n}" for n in range(1, policy.REVIEW_ROUNDS + 1)]
    assert phases[0][1] == policy.build_phases("oneshot", "TICKET-TEXT")[0][1]
    review = phases[1][1]
    assert policy.REVIEW_DONE in review and "{{" not in review
    assert all(pattern is None for _, _, pattern in phases)


@pytest.mark.parametrize("text, expected", [
    ("All tests pass.\n\nNO FURTHER CHANGES", True),
    ("NO FURTHER CHANGES  \n", True),
    ("I fixed two issues and reran the tests.", False),
    ("", False),
])
def test_review_done_when_the_reply_ends_with_the_marker(text, expected):
    assert policy.review_done(text) is expected


def test_unknown_variant_is_rejected():
    with pytest.raises(ValueError, match="unknown variant"):
        policy.build_phases("planmode", "t")


@pytest.mark.parametrize("text, expected", [
    ("Shall I proceed with the plan?", True),
    ("Done. All tests pass.", False),
    ("", False),
    ("Which option?  \n", True),
])
def test_needs_continuation_when_the_turn_ends_on_a_question(text, expected):
    assert policy.needs_continuation(text) is expected
