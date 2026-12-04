"""Isolation and prompts for headless arm runs.

An arm may read and write its own workspace and anything outside EVAL_HOME.
Everything else under EVAL_HOME is off limits: the reference diff and tests,
the repo mirror (which holds the fix), and other runs' workspaces (one of
them may hold the reference fix). Three layers enforce this:

  - filesystem locks: the runner removes all permissions from those paths
    for the length of the run (see locks.py), so no process can read them;
  - the permission callback: refuses file tools on those paths, Bash
    commands that name them, and Bash commands that reach the network;
  - disabled tools: WebFetch and WebSearch.

The Claude Code sandbox is not used. It blocks loopback connections between
processes, and Gradle's worker processes connect to the daemon over
127.0.0.1, so no Gradle test task can run inside it.
"""

import re
from pathlib import Path

PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"
ARMS = ("rpi", "oneshot")

# Tools an arm never gets. Web access could reach the merged fix.
DISALLOWED_TOOLS = ["WebFetch", "WebSearch"]

# Keeps the user's own Claude configuration out of the run. setting_sources
# alone does not stop ~/.claude/CLAUDE.md from loading; the env var does.
# It also skips the repo's CLAUDE.md files, equally for every arm.
CLEAN_ENV = {
    "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1",
    "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
    "ENABLE_CLAUDEAI_MCP_SERVERS": "false",
}

SETTINGS = {"autoMemoryEnabled": False}

PATH_KEYS = ("file_path", "path", "notebook_path")

# Bash commands that reach the network. Gradle runs with --offline and needs
# none of these.
NETWORK_COMMAND = re.compile(
    r"https?://"
    r"|(^|[\s;&|(`$])(curl|wget|nc|ncat|telnet|ssh|scp|sftp|ftp|gh|svn)(\s|$)"
    r"|\bgit\s+(clone|fetch|pull|push|ls-remote|remote\s+add|submodule)\b"
    r"|\b(pip3?|npm|yarn|pnpm|brew)\s+(install|add|i)\b"
)


def is_under(path, root):
    try:
        Path(path).expanduser().resolve().relative_to(Path(root).expanduser().resolve())
        return True
    except ValueError:
        return False


def path_allowed(path, eval_home, workspace):
    if not path:
        return True
    candidate = Path(path).expanduser()
    if not candidate.is_absolute():
        candidate = Path(workspace) / candidate
    return is_under(candidate, workspace) or not is_under(candidate, eval_home)


def command_paths(command):
    """Absolute and home-relative paths in a command.

    Relative paths are left to the filesystem locks: the callback cannot know
    the shell's working directory after a cd.
    """
    return re.findall(r"(?<![\w.])~?/[^\s'\";|&<>()`]+", command)


def bash_allowed(command, eval_home, workspace):
    if NETWORK_COMMAND.search(command):
        return False, "This machine has no network access."
    for token in command_paths(command):
        if not path_allowed(token, eval_home, workspace):
            return False, "That path is outside the workspace and not available in this run."
    return True, None


def decide(tool_name, tool_input, eval_home, workspace):
    """Return (allowed, reason) for a tool call the permission callback sees.

    AskUserQuestion is answered by the approver before this is called.
    """
    if tool_name in DISALLOWED_TOOLS:
        return False, f"{tool_name} is disabled for this run."
    if tool_name == "Bash":
        return bash_allowed(tool_input.get("command", ""), eval_home, workspace)
    for key in PATH_KEYS:
        if not path_allowed(tool_input.get(key), eval_home, workspace):
            return False, "That path is outside the workspace and not available in this run."
    return True, None


def render(template, values):
    for key, value in values.items():
        template = template.replace("{{" + key + "}}", value.strip())
    return template


# Each RPI phase is the command a user types, and the .light/sessions
# artifact that shows the phase already ran. The skills can hand off to the
# next phase themselves; the runner then skips the phase.
RESEARCH_ARTIFACT = re.compile(r"-research\.md$")
PLAN_ARTIFACT = re.compile(r"-plan\.md$")
SESSION_ARTIFACT = re.compile(r"^\d{4}-\d{2}-\d{2}-.+(?<!-research)(?<!-plan)\.md$")


def build_phases(arm, ticket):
    """Return [(name, prompt, done_pattern)]. A phase whose pattern matches a
    file in .light/sessions is skipped. oneshot has one phase with no pattern."""
    if arm not in ARMS:
        raise ValueError(f"unknown arm {arm!r}; expected one of {', '.join(ARMS)}")
    environment = (PROMPTS_DIR / "environment.md").read_text()
    values = {"environment": environment, "ticket": ticket}
    if arm == "oneshot":
        return [("oneshot", render((PROMPTS_DIR / "oneshot.md").read_text(), values), None)]
    return [
        ("research", render((PROMPTS_DIR / "rpi-research.md").read_text(), values), RESEARCH_ARTIFACT),
        ("plan", "/praxis:plan-tasks", PLAN_ARTIFACT),
        ("implement", "/praxis:implement", SESSION_ARTIFACT),
    ]


def phase_done(pattern, artifacts):
    return pattern is not None and any(pattern.search(name) for name in artifacts)


def needs_continuation(last_text):
    """A turn that ends on a question stopped to wait for a user."""
    return bool(last_text) and last_text.rstrip().endswith("?")
