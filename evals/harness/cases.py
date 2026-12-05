#!/usr/bin/env python3
"""Prepare and grade ticket cases.

A case is a real ticket pinned to the commit before its fix was merged
(`base_commit`) and the commit that merged it (`reference_commit`).

  prepare   copies the repo at base_commit into a fresh single-commit git repo,
            so no later history or the fix is reachable from the workspace.
            The reference diff and reference test files go beside it, outside
            the workspace.
  grade     runs the candidate's own changed tests, then copies the hidden
            reference test files over a copy of the workspace and runs them
            `repeats` times.
  validate  grades the untouched base and the reference fix, and checks that
            the fail-to-pass tests fail on base and pass on the reference.

Standard library only.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

EVALS_DIR = Path(__file__).resolve().parents[1]
CASES_DIR = EVALS_DIR / "cases"
EVAL_HOME = Path(os.environ.get("EVAL_HOME", Path.home() / ".cache" / "lightfactory-evals"))
GRADLE_TIMEOUT_SECONDS = int(os.environ.get("EVAL_GRADLE_TIMEOUT", 3600))
TIMEOUT_INIT_SCRIPT = Path(__file__).resolve().parent / "test-timeout.gradle"
DEFAULT_TEST_TIMEOUT = "5m"

TEST_SOURCE = re.compile(r"^(?P<project>.+?)/src/test/(java|scala)/(?P<cls>.+)\.(java|scala)$")
GIT_IDENTITY = ["-c", "user.name=eval", "-c", "user.email=eval@localhost"]

# Agent workflow state. It is never part of a candidate change.
WORKFLOW_STATE = re.compile(r"(^|/)\.(light|yaks|beads)(/|$)")


class CaseError(Exception):
    pass


# Case files


def load_case(case_id):
    case_dir = CASES_DIR / case_id
    case = json.loads((case_dir / "case.json").read_text())
    case["dir"] = case_dir
    case["ticket_path"] = case_dir / "ticket.md"
    return case


def run_dir(case_id, label):
    return EVAL_HOME / "runs" / case_id / label


# Test targets and results


def test_target(path, source=None):
    """Map a test source path to (gradle project path, fully qualified class).

    The class name comes from the file's package declaration when `source` is
    given. Without it, the path stands in for the package, which is wrong for
    trees such as Kafka's core/src/test/scala/integration/kafka/api/.
    """
    match = TEST_SOURCE.match(path)
    if not match:
        return None
    project = ":" + match.group("project").replace("/", ":")
    package = re.search(r"^\s*package\s+([\w.]+)", source or "", flags=re.MULTILINE)
    if package:
        return project, f"{package.group(1)}.{Path(path).stem}"
    return project, match.group("cls").replace("/", ".")


def gradle_task_args(targets):
    """Gradle arguments that run only the given (project, test filter) pairs."""
    by_project = {}
    for project, test_filter in targets:
        by_project.setdefault(project, []).append(test_filter)
    args = []
    for project in sorted(by_project):
        args.append(f"{project}:test")
        for test_filter in sorted(set(by_project[project])):
            args += ["--tests", test_filter]
        args.append("--rerun")
    return args


def normalize_test_name(name):
    """Drop parameter and invocation suffixes.

    `m(State)[2]` and `m [1] Type=Raft-Isolated` both become `m`.
    """
    return re.split(r"[(\[\s]", name.strip(), maxsplit=1)[0]


def parse_junit_xml(text):
    """Return {Class.method: status} for one JUnit XML report.

    A parameterized method fails if any invocation fails.
    """
    results = {}
    rank = {"skipped": 0, "passed": 1, "failed": 2}
    for case in ET.fromstring(text).iter("testcase"):
        test_id = f"{case.get('classname')}.{normalize_test_name(case.get('name', ''))}"
        if case.find("failure") is not None or case.find("error") is not None:
            status = "failed"
        elif case.find("skipped") is not None:
            status = "skipped"
        else:
            status = "passed"
        if rank[status] >= rank.get(results.get(test_id), -1):
            results[test_id] = status
    return results


def matches(test_id, selector):
    return test_id == selector or test_id.startswith(selector + ".")


def classify(results, fail_to_pass, pass_to_pass, exclude=()):
    """Split results into the fail-to-pass and pass-to-pass sets.

    A missing fail-to-pass test counts as failed: it did not compile or did not run.
    Pass-to-pass selectors may name a whole class; fail-to-pass tests inside it,
    and any test in `exclude`, are left out of the pass-to-pass set.
    """
    f2p = {test_id: results.get(test_id, "missing") for test_id in fail_to_pass}
    skip = set(f2p) | set(exclude)
    p2p = {}
    for selector in pass_to_pass:
        selected = {t: s for t, s in results.items() if matches(t, selector) and t not in skip}
        if not selected:
            p2p[selector] = "missing"
        p2p.update(selected)
    return {"fail_to_pass": f2p, "pass_to_pass": p2p}


def summarize_repeats(repeats):
    """Count passes per test across repeated runs of the hidden tests."""
    summary = {}
    for group in ("fail_to_pass", "pass_to_pass"):
        counts = {}
        for run in repeats:
            for test_id, status in run[group].items():
                passed, total = counts.get(test_id, (0, 0))
                counts[test_id] = (passed + (status == "passed"), total + 1)
        summary[group] = {t: {"passed": p, "runs": n} for t, (p, n) in sorted(counts.items())}
    n = len(repeats)
    summary["resolved"] = bool(summary["fail_to_pass"]) and all(
        c["passed"] == n for c in summary["fail_to_pass"].values()
    )
    summary["regressions"] = sorted(t for t, c in summary["pass_to_pass"].items() if c["passed"] < n)
    return summary


def all_fail_to_pass(hidden):
    return [t for suite in hidden["suites"].values() for t in suite["fail_to_pass"]]


def hidden_summary(hidden, run_results):
    """Summarize repeated hidden-test runs per suite.

    Each suite has its own fail-to-pass tests. The pass-to-pass set is shared
    and leaves out every suite's fail-to-pass tests. The primary suite decides
    whether the candidate resolved the case.
    """
    every_f2p = all_fail_to_pass(hidden)
    suites = {}
    for name, suite in hidden["suites"].items():
        runs = [classify(r, suite["fail_to_pass"], [], exclude=every_f2p) for r in run_results]
        summary = summarize_repeats(runs)
        suites[name] = {"fail_to_pass": summary["fail_to_pass"], "resolved": summary["resolved"]}
    shared = summarize_repeats(
        [classify(r, [], hidden["pass_to_pass"], exclude=every_f2p) for r in run_results]
    )
    return {
        "primary": hidden["primary"],
        "resolved": suites[hidden["primary"]]["resolved"],
        "suites": suites,
        "pass_to_pass": shared["pass_to_pass"],
        "regressions": shared["regressions"],
    }


# Git and filesystem


def git(*args, cwd=None, env=None, check=True):
    proc = subprocess.run(
        ["git", *args], cwd=cwd, env=env, capture_output=True, text=True
    )
    if check and proc.returncode != 0:
        raise CaseError(f"git {' '.join(args[:3])} failed: {proc.stderr.strip()[-500:]}")
    return proc.stdout


def ensure_mirror(case):
    mirror = EVAL_HOME / "mirrors" / f"{case['mirror']}.git"
    if not mirror.exists():
        mirror.parent.mkdir(parents=True, exist_ok=True)
        git("clone", "--bare", "--filter=blob:none", case["repo"], str(mirror))
    for commit in (case["base_commit"], case["reference_commit"]):
        present = subprocess.run(
            ["git", "--git-dir", str(mirror), "cat-file", "-e", f"{commit}^{{commit}}"],
            capture_output=True,
        ).returncode == 0
        if not present:
            git("--git-dir", str(mirror), "fetch", "origin", commit)
    return mirror


def export_tree(mirror, commit, dest):
    dest.mkdir(parents=True)
    archive = subprocess.Popen(
        ["git", "--git-dir", str(mirror), "archive", commit], stdout=subprocess.PIPE
    )
    subprocess.run(["tar", "-x", "-C", str(dest)], stdin=archive.stdout, check=True)
    if archive.wait() != 0:
        raise CaseError(f"git archive {commit} failed")


def changed_paths(mirror, base, ref):
    return git("--git-dir", str(mirror), "diff", "--name-only", base, ref).split()


def tree_files(workspace):
    """Tracked and untracked files git does not ignore, minus agent workflow state.

    The repo's own .gitignore keeps build output out.
    """
    listed = git("ls-files", "-z", "--cached", "--others", "--exclude-standard", cwd=workspace)
    paths = [p for p in listed.split("\0") if p]
    return [p for p in paths if (workspace / p).exists() and not WORKFLOW_STATE.search(p)]


def copy_tree(src, dest):
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    files = "\0".join(tree_files(src)) + "\0"
    subprocess.run(["rsync", "-a", "--from0", "--files-from=-", f"{src}/", f"{dest}/"],
                   input=files.encode(), check=True)


def candidate_diff(workspace):
    """Diff the workspace against its base commit without touching the agent's index."""
    index = workspace / ".git" / "eval-grade-index"
    env = {**os.environ, "GIT_INDEX_FILE": str(index)}
    try:
        git("read-tree", "HEAD", cwd=workspace, env=env)
        git("add", "-A", cwd=workspace, env=env)
        base = git("rev-list", "--max-parents=0", "HEAD", cwd=workspace).split()[0]
        return git("diff", "--cached", "--binary", base, cwd=workspace, env=env)
    finally:
        index.unlink(missing_ok=True)


# Prepare


def prepare(case, label, force=False):
    workdir = run_dir(case["id"], label)
    if workdir.exists():
        if not force:
            raise CaseError(f"{workdir} exists; pass --force to replace it")
        shutil.rmtree(workdir)
    mirror = ensure_mirror(case)
    base, ref = case["base_commit"], case["reference_commit"]

    workspace = workdir / "workspace"
    export_tree(mirror, base, workspace)
    git("init", "-q", "-b", "main", cwd=workspace)
    # Background auto-gc would repack objects while the grader copies the tree.
    git("config", "gc.auto", "0", cwd=workspace)
    git("add", "-A", cwd=workspace)
    git(*GIT_IDENTITY, "commit", "-q", "-m", f"{case['id']} base", cwd=workspace)

    reference = workdir / "reference"
    reference.mkdir()
    (reference / "reference.diff").write_text(
        git("--git-dir", str(mirror), "diff", base, ref)
    )
    shutil.copy(case["ticket_path"], reference / "ticket.md")
    for path in changed_paths(mirror, base, ref):
        if test_target(path):
            dest = reference / "tests" / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(git("--git-dir", str(mirror), "show", f"{ref}:{path}"))

    (workdir / "meta.json").write_text(json.dumps({"case": case["id"], "label": label}, indent=2))
    return workdir


def apply_reference_fix(case, workdir):
    """Write the reference commit's non-test files into the workspace."""
    mirror = ensure_mirror(case)
    for path in changed_paths(mirror, case["base_commit"], case["reference_commit"]):
        if test_target(path):
            continue
        dest = workdir / "workspace" / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(git("--git-dir", str(mirror), "show", f"{case['reference_commit']}:{path}"))


# Grade


def java_home(case):
    override = os.environ.get("EVAL_JAVA_HOME")
    if override:
        return override
    proc = subprocess.run(["mise", "where", f"java@{case['java']}"], capture_output=True, text=True)
    if proc.returncode != 0:
        raise CaseError(f"JDK {case['java']} not found: install it with `mise install java@{case['java']}` or set EVAL_JAVA_HOME")
    return proc.stdout.strip()


def gradle_base_args(case):
    return [
        "--init-script", str(TIMEOUT_INIT_SCRIPT),
        f"-PevalTestTimeout={case.get('test_timeout', DEFAULT_TEST_TIMEOUT)}",
        *case["gradle_args"],
    ]


def run_gradle_tests(case, tree, targets, log_path):
    """Run the targets and return ({test_id: status}, error or None)."""
    projects = {project for project, _ in targets}
    for project in projects:
        shutil.rmtree(tree / project.strip(":").replace(":", "/") / "build" / "test-results", ignore_errors=True)
    env = {**os.environ, "JAVA_HOME": java_home(case)}
    cmd = ["./gradlew", *gradle_base_args(case), *gradle_task_args(targets)]
    # Output goes straight to the log, so a long build can be watched with tail -f.
    with open(log_path, "w") as log:
        log.write(" ".join(cmd) + "\n\n")
        log.flush()
        try:
            code = subprocess.run(cmd, cwd=tree, env=env, stdout=log, stderr=subprocess.STDOUT,
                                  timeout=GRADLE_TIMEOUT_SECONDS).returncode
        except subprocess.TimeoutExpired:
            log.write(f"\nTIMEOUT after {GRADLE_TIMEOUT_SECONDS}s\n")
            code = -1

    results = {}
    for project in projects:
        report_dir = tree / project.strip(":").replace(":", "/") / "build" / "test-results" / "test"
        for report in sorted(report_dir.glob("TEST-*.xml")):
            results.update(parse_junit_xml(report.read_text()))
    error = None if code == 0 else f"gradle exited {code}; see {log_path.name}"
    return results, error


def selector_targets(case, selectors, files):
    """Gradle targets for test selectors.

    A selector names a class, or a class and method, by fully qualified name.
    Its project comes from the listed test file whose file name matches the
    class's simple name.
    """
    projects = {}
    for path in files:
        target = test_target(path)
        if target:
            projects[Path(path).stem] = target[0]
    targets = []
    for selector in selectors:
        segments = selector.split(".")
        stem = next((seg for seg in reversed(segments) if seg in projects), None)
        if stem is None:
            raise CaseError(f"no test file listed for {selector}")
        targets.append((projects[stem], selector))
    return targets


def hidden_targets(case, hidden):
    """Gradle targets for every hidden fail-to-pass and pass-to-pass selector.

    `pass_to_pass_files` lists test files the reference fix leaves unchanged.
    They locate a pass-to-pass class's project and are never overlaid, since the
    reference holds only the test files the fix changes.
    """
    files = hidden["files"] + hidden.get("pass_to_pass_files", [])
    return selector_targets(case, all_fail_to_pass(hidden) + hidden["pass_to_pass"], files)


def apply_patches(case, tree, patches):
    """Apply case-local patches to the overlaid test files."""
    for name in patches:
        patch = case["dir"] / name
        proc = subprocess.run(["patch", "-p1", "--forward", "-d", str(tree), "-i", str(patch)],
                              capture_output=True, text=True)
        if proc.returncode != 0:
            raise CaseError(f"patch {name} failed: {proc.stdout.strip()[-300:]} {proc.stderr.strip()[-300:]}")


def overlay(reference_dir, tree, files):
    for path in files:
        dest = tree / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(reference_dir / "tests" / path, dest)


def grade(case, workdir, repeats=None):
    repeats = repeats or case["repeats"]
    workspace, reference = workdir / "workspace", workdir / "reference"
    out = workdir / "grade"
    if out.exists():
        shutil.rmtree(out)
    out.mkdir()

    diff = candidate_diff(workspace)
    (out / "candidate.diff").write_text(diff)
    tree = out / "tree"
    copy_tree(workspace, tree)

    report = {"case": case["id"], "workdir": str(workdir)}

    # The candidate's own tests, as the candidate left them.
    own = sorted({
        test_target(p, (tree / p).read_text()) for p in changed_test_paths(diff)
        if test_target(p) and (tree / p).exists()
    })
    if own:
        results, error = run_gradle_tests(case, tree, own, out / "own-tests.log")
        report["own_tests"] = {"targets": [cls for _, cls in own], "results": results, "error": error}
    else:
        report["own_tests"] = {"targets": [], "results": {}, "error": None}

    # Hidden reference tests, repeated because concurrency tests can be flaky.
    hidden = case["hidden_tests"]
    overlay(reference, tree, hidden["files"])
    apply_patches(case, tree, hidden.get("patches", []))
    targets = hidden_targets(case, hidden)
    run_results, errors = [], []
    for i in range(repeats):
        results, error = run_gradle_tests(case, tree, targets, out / f"hidden-{i + 1}.log")
        run_results.append(results)
        errors.append(error)
    report["hidden_tests"] = {**hidden_summary(hidden, run_results), "errors": errors}

    # Reference tests coupled to the reference implementation: reported, not counted.
    coupled = case.get("coupled_tests")
    if coupled:
        overlay(reference, tree, coupled["files"])
        targets = selector_targets(case, coupled["tests"], coupled["files"])
        results, error = run_gradle_tests(case, tree, targets, out / "coupled.log")
        report["coupled_tests"] = {
            "passed": sum(s == "passed" for s in results.values()),
            "failed": sorted(t for t, s in results.items() if s == "failed"),
            "total": len(results),
            "error": error,
        }

    (out / "grade.json").write_text(json.dumps(report, indent=2))
    return report


def changed_test_paths(diff):
    paths = re.findall(r"^diff --git a/.* b/(.*)$", diff, flags=re.MULTILINE)
    return [p for p in paths if test_target(p)]


# Validate


def validate(case, repeats=None):
    """Check that the case's hidden tests separate the base from the reference fix."""
    base = grade(case, prepare(case, "validate-base", force=True), repeats)
    ref_dir = prepare(case, "validate-reference", force=True)
    apply_reference_fix(case, ref_dir)
    ref = grade(case, ref_dir, repeats)

    problems = []
    for name, suite in base["hidden_tests"]["suites"].items():
        for test_id, counts in suite["fail_to_pass"].items():
            if counts["passed"] > 0:
                problems.append(f"{name}: {test_id} passed {counts['passed']}/{counts['runs']} on base; it should fail")
    for name, suite in ref["hidden_tests"]["suites"].items():
        if not suite["resolved"]:
            problems.append(f"{name}: reference fix does not pass every fail-to-pass test in every run")
    # On the base, hidden test files can fail to compile against the old API,
    # so pass-to-pass tests are required to pass on the reference only.
    for test_id in ref["hidden_tests"]["regressions"]:
        problems.append(f"pass-to-pass {test_id} did not pass every run on reference")
    return {"base": base["hidden_tests"], "reference": ref["hidden_tests"],
            "reference_coupled": ref.get("coupled_tests"), "problems": problems}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Prepare and grade ticket cases.")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("prepare", help="create a workspace at the case's base commit")
    p.add_argument("case")
    p.add_argument("label", help="run name, such as rpi-1 or oneshot-2")
    p.add_argument("--force", action="store_true")
    g = sub.add_parser("grade", help="grade a prepared workspace")
    g.add_argument("case")
    g.add_argument("label")
    g.add_argument("--repeats", type=int)
    v = sub.add_parser("validate", help="check the hidden tests separate base from reference")
    v.add_argument("case")
    v.add_argument("--repeats", type=int)
    args = parser.parse_args(argv)

    case = load_case(args.case)
    try:
        if args.command == "prepare":
            print(prepare(case, args.label, args.force) / "workspace")
        elif args.command == "grade":
            print(json.dumps(grade(case, run_dir(case["id"], args.label), args.repeats), indent=2))
        else:
            result = validate(case, args.repeats)
            print(json.dumps(result, indent=2))
            return 1 if result["problems"] else 0
    except CaseError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
