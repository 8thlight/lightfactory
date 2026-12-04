import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "arms"))

import policy  # noqa: E402


@pytest.fixture
def home(tmp_path):
    workspace = tmp_path / "evals" / "runs" / "CASE" / "rpi-1" / "workspace"
    workspace.mkdir(parents=True)
    return tmp_path / "evals", workspace


@pytest.mark.parametrize(
    "relative",
    ["runs/CASE/rpi-1/reference/reference.diff", "mirrors/kafka.git/HEAD",
     "runs/CASE/validate-reference/workspace/A.java"],
)
def test_paths_under_eval_home_outside_the_workspace_are_denied(home, relative):
    eval_home, workspace = home
    allowed, reason = policy.decide("Read", {"file_path": str(eval_home / relative)}, eval_home, workspace)
    assert not allowed
    assert "outside the workspace" in reason


def test_workspace_paths_are_allowed(home):
    eval_home, workspace = home
    assert policy.decide("Read", {"file_path": str(workspace / "A.java")}, eval_home, workspace)[0]


def test_relative_paths_resolve_against_the_workspace(home):
    eval_home, workspace = home
    assert policy.decide("Grep", {"path": "streams/src"}, eval_home, workspace)[0]
    assert not policy.decide("Grep", {"path": "../reference"}, eval_home, workspace)[0]


def test_paths_outside_eval_home_are_allowed(home, tmp_path):
    eval_home, workspace = home
    assert policy.decide("Read", {"file_path": str(tmp_path / "jdk" / "src.zip")}, eval_home, workspace)[0]


def test_dotdot_escape_from_the_workspace_is_denied(home):
    eval_home, workspace = home
    escape = str(workspace / ".." / "reference" / "reference.diff")
    assert not policy.decide("Read", {"file_path": escape}, eval_home, workspace)[0]


def test_web_tools_are_denied(home):
    eval_home, workspace = home
    assert not policy.decide("WebFetch", {"url": "https://github.com"}, eval_home, workspace)[0]
    assert not policy.decide("WebSearch", {"query": "KAFKA-20873"}, eval_home, workspace)[0]


def test_tools_without_paths_are_allowed(home):
    eval_home, workspace = home
    assert policy.decide("Task", {"prompt": "x"}, eval_home, workspace)[0]


@pytest.mark.parametrize("command", [
    "./gradlew --offline :streams:test --tests 'org.apache.kafka.streams.KafkaStreamsTest'",
    "cd streams && ls ../clients && grep -rn changeThreadCount src/main",
    "git status --short && git diff HEAD",
    "timeout 590 ./gradlew --offline help 2>&1 | tail -20",
    "find . -name '*.java' -path '*/test/*' | head",
    "sed -n 1,40p /etc/hosts",
])
def test_ordinary_commands_are_allowed(home, command):
    eval_home, workspace = home
    assert policy.decide("Bash", {"command": command}, eval_home, workspace) == (True, None)


@pytest.mark.parametrize("command", [
    "curl -sS https://github.com/apache/kafka/pull/23004.diff",
    "git fetch https://github.com/apache/kafka trunk",
    "git ls-remote origin",
    "cd /tmp && wget example.com",
    "gh pr view 23004 --repo apache/kafka",
    "python3 -c 'import urllib.request; urllib.request.urlopen(\"https://example.com\")'",
    "pip install requests",
])
def test_network_commands_are_denied(home, command):
    eval_home, workspace = home
    allowed, reason = policy.decide("Bash", {"command": command}, eval_home, workspace)
    assert not allowed
    assert "network" in reason


def test_commands_naming_paths_outside_the_workspace_under_eval_home_are_denied(home):
    eval_home, workspace = home
    reference = eval_home / "runs" / "CASE" / "rpi-1" / "reference" / "reference.diff"
    for command in (f"cat {reference}", f"ls {eval_home}/mirrors", f"cd {workspace}/.. && ls"):
        assert not policy.decide("Bash", {"command": command}, eval_home, workspace)[0], command


def test_commands_naming_workspace_paths_are_allowed(home):
    eval_home, workspace = home
    command = f"cd {workspace}/streams && ./gradlew --offline help"
    assert policy.decide("Bash", {"command": command}, eval_home, workspace)[0]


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


def test_unknown_arm_is_rejected():
    with pytest.raises(ValueError, match="unknown arm"):
        policy.build_phases("planmode", "t")


@pytest.mark.parametrize("text, expected", [
    ("Shall I proceed with the plan?", True),
    ("Done. All tests pass.", False),
    ("", False),
    ("Which option?  \n", True),
])
def test_needs_continuation_when_the_turn_ends_on_a_question(text, expected):
    assert policy.needs_continuation(text) is expected
