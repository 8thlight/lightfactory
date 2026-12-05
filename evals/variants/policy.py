"""Isolation and prompts for headless variant runs.

A variant may read and write its own workspace. It may not read anything that
could hold the fix or a hint of it:

  - EVAL_HOME outside the workspace: the reference diff and tests, the repo
    mirror (which holds the fix) and other runs' workspaces;
  - this repo, which holds the case definitions, hidden-test patches and
    results write-ups (the RPI variant may read its plugin directory);
  - ~/.claude and Claude Code's temp root, which hold the transcripts of
    every earlier session, eval runs and the sessions that built the cases.

The run's own session files under ~/.claude/projects and the temp root stay
readable, because Claude Code writes large tool output there and the agent
reads it back. Everything else outside these roots is allowed: JDKs, Gradle
caches and system files.

Four layers enforce this:

  - filesystem locks: the runner removes all permissions from EVAL_HOME
    paths for the length of the run (see locks.py), so no process can read
    them;
  - a PreToolUse hook: applies `decide` to every tool call, including
    reads and subagents' calls, with the shell's working directory;
  - the permission callback: applies `decide` again to the calls that ask
    for permission, and answers AskUserQuestion;
  - disabled tools: WebFetch and WebSearch.

The hook and the callback check command text. A Bash command can still
reach a denied path through a variable other than $HOME, a symlink it
creates, or a program that opens the path itself. The transcript records
every command.

The Claude Code sandbox is not used. It blocks loopback connections between
processes, and Gradle's worker processes connect to the daemon over
127.0.0.1, so no Gradle test task can run inside it.
"""

import dataclasses
import os
import re
from pathlib import Path

PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"
VARIANTS = ("rpi", "oneshot", "oneshot-review")

# Tools a variant never gets. Web access could reach the merged fix.
DISALLOWED_TOOLS = ["WebFetch", "WebSearch"]

# Keeps the user's own Claude configuration out of the run. setting_sources
# alone does not stop ~/.claude/CLAUDE.md from loading; the env var does.
# It also skips the repo's CLAUDE.md files, equally for every variant.
CLEAN_ENV = {
    "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1",
    "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
    "ENABLE_CLAUDEAI_MCP_SERVERS": "false",
}

SETTINGS = {"autoMemoryEnabled": False}

PATH_KEYS = ("file_path", "path", "notebook_path")
DENIED_PATH = "That path is outside the workspace and not available in this run."

# Bash commands that reach the network. Gradle runs with --offline and needs
# none of these.
NETWORK_COMMAND = re.compile(
    r"https?://"
    r"|(^|[\s;&|(`$])(curl|wget|nc|ncat|telnet|ssh|scp|sftp|ftp|gh|svn)(\s|$)"
    r"|\bgit\s+(clone|fetch|pull|push|ls-remote|remote\s+add|submodule)\b"
    r"|\b(pip3?|npm|yarn|pnpm|brew)\s+(install|add|i)\b"
)


def session_slug(workspace):
    """The directory name Claude Code derives from a session's working directory."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(Path(workspace).resolve()))


def claude_tmp_root():
    return Path("/tmp") / f"claude-{os.getuid()}"


@dataclasses.dataclass(frozen=True)
class Fence:
    """Paths a variant may not touch, and the exceptions inside them."""

    workspace: Path
    denied: tuple
    allowed: tuple


def make_fence(eval_home, workspace, repo_dir, plugin_dir=None, home=None, tmp_root=None):
    home = Path(home) if home else Path.home()
    tmp_root = Path(tmp_root) if tmp_root else claude_tmp_root()
    slug = session_slug(workspace)
    allowed = [Path(workspace), home / ".claude" / "projects" / slug, tmp_root / slug]
    if plugin_dir:
        allowed.append(Path(plugin_dir))
    denied = [Path(eval_home), Path(repo_dir), home / ".claude", tmp_root]
    return Fence(Path(workspace), tuple(denied), tuple(allowed))


def is_under(path, root):
    try:
        Path(path).resolve().relative_to(Path(root).expanduser().resolve())
        return True
    except ValueError:
        return False


def resolve(path, base):
    """An absolute path for a tool argument, with ~ and $HOME expanded."""
    # Only ~ and ~/ expand. Path.expanduser raises on ~name for an unknown
    # user, and a hook that raises breaks the tool call.
    text = re.sub(r"^(\$HOME|\$\{HOME\}|~)(?=/|$)", str(Path.home()), str(path))
    candidate = Path(text)
    return candidate if candidate.is_absolute() else Path(base) / candidate


def path_allowed(path, fence, base=None):
    """Whether a path is outside every denied root, or inside an exception.

    Relative paths resolve against `base`, the shell's working directory,
    which defaults to the workspace.
    """
    if not path:
        return True
    candidate = resolve(path, base or fence.workspace)
    if any(is_under(candidate, root) for root in fence.allowed):
        return True
    return not any(is_under(candidate, root) for root in fence.denied)


def judged(token):
    """Whether a command token is a path the fence can judge.

    Absolute paths, paths starting with ~ or $HOME, and relative paths that
    climb with `..`. Other relative paths stay below the working directory.
    """
    return token.startswith(("/", "~", "$HOME", "${HOME}")) or token == ".." or token.startswith("../") or "/../" in token


def command_paths(command):
    return [t for t in re.findall(r"[^\s'\";|&<>()`=]+", command) if judged(t)]


def bash_allowed(command, fence, cwd=None):
    """Check a command's paths, following `cd` from one segment to the next."""
    if NETWORK_COMMAND.search(command):
        return False, "This machine has no network access."
    base = Path(cwd) if cwd else fence.workspace
    for segment in re.split(r"&&|\|\||[;|\n]", command):
        tokens = re.findall(r"[^\s'\";&<>()`=]+", segment)
        for token in tokens:
            if judged(token) and not path_allowed(token, fence, base):
                return False, DENIED_PATH
        if len(tokens) >= 2 and tokens[0] == "cd":
            base = resolve(tokens[1], base)
    return True, None


def decide(tool_name, tool_input, fence, cwd=None):
    """Return (allowed, reason) for a tool call.

    `cwd` is the shell's working directory, which hooks report. The
    permission callback does not get it, so it falls back to the workspace.
    AskUserQuestion is answered by the approver before this is called.
    """
    if tool_name in DISALLOWED_TOOLS:
        return False, f"{tool_name} is disabled for this run."
    if tool_name == "Bash":
        return bash_allowed(tool_input.get("command", ""), fence, cwd)
    for key in PATH_KEYS:
        if not path_allowed(tool_input.get(key), fence, cwd):
            return False, DENIED_PATH
    pattern = tool_input.get("pattern") if tool_name == "Glob" else None
    if pattern and pattern.startswith(("/", "~")) and not path_allowed(pattern.split("*")[0] or "/", fence, cwd):
        return False, DENIED_PATH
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


# The oneshot-review variant sends the one-shot prompt, then up to this many
# review turns. A review turn that ends with REVIEW_DONE ends the loop.
REVIEW_ROUNDS = 3
REVIEW_DONE = "NO FURTHER CHANGES"


def build_phases(variant, ticket):
    """Return [(name, prompt, done_pattern)].

    A phase whose pattern matches a file in .light/sessions is skipped. The
    oneshot phases have no pattern. The runner skips the remaining review
    phases once one ends with REVIEW_DONE.
    """
    if variant not in VARIANTS:
        raise ValueError(f"unknown variant {variant!r}; expected one of {', '.join(VARIANTS)}")
    environment = (PROMPTS_DIR / "environment.md").read_text()
    values = {"environment": environment, "ticket": ticket, "done": REVIEW_DONE}
    oneshot = ("oneshot", render((PROMPTS_DIR / "oneshot.md").read_text(), values), None)
    if variant == "oneshot":
        return [oneshot]
    if variant == "oneshot-review":
        review = render((PROMPTS_DIR / "self-review.md").read_text(), values)
        return [oneshot] + [(f"review-{n}", review, None) for n in range(1, REVIEW_ROUNDS + 1)]
    return [
        ("research", render((PROMPTS_DIR / "rpi-research.md").read_text(), values), RESEARCH_ARTIFACT),
        ("plan", "/praxis:plan-tasks", PLAN_ARTIFACT),
        ("implement", "/praxis:implement", SESSION_ARTIFACT),
    ]


def phase_done(pattern, artifacts):
    return pattern is not None and any(pattern.search(name) for name in artifacts)


def review_done(last_text):
    return bool(last_text) and last_text.rstrip().endswith(REVIEW_DONE)


def needs_continuation(last_text):
    """A turn that ends on a question stopped to wait for a user."""
    return bool(last_text) and last_text.rstrip().endswith("?")
