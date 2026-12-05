import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "harness"))

import cases  # noqa: E402

F2P = "org.example.FooTest.shouldFix"


# Case files


def test_every_case_loads_with_required_fields():
    required = {"id", "repo", "mirror", "base_commit", "reference_commit", "java", "hidden_tests"}
    case_ids = [d.name for d in cases.CASES_DIR.iterdir() if (d / "case.json").exists()]
    assert case_ids
    for case_id in case_ids:
        case = cases.load_case(case_id)
        assert required <= case.keys(), case_id
        assert case["id"] == case_id
        assert case["ticket_path"].read_text().strip()
        hidden = case["hidden_tests"]
        assert hidden["primary"] in hidden["suites"], case_id
        assert all(s["fail_to_pass"] for s in hidden["suites"].values()), case_id
        for patch in hidden.get("patches", []):
            assert (case["dir"] / patch).exists(), patch


def test_every_hidden_selector_has_a_listed_test_file():
    for d in cases.CASES_DIR.iterdir():
        if not (d / "case.json").exists():
            continue
        case = cases.load_case(d.name)
        hidden = case["hidden_tests"]
        cases.hidden_targets(case, hidden)
        coupled = case.get("coupled_tests")
        if coupled:
            cases.selector_targets(case, coupled["tests"], coupled["files"])


# Test targets


@pytest.mark.parametrize(
    "path, expected",
    [
        ("streams/src/test/java/org/apache/kafka/streams/KafkaStreamsTest.java",
         (":streams", "org.apache.kafka.streams.KafkaStreamsTest")),
        ("streams/integration-tests/src/test/java/org/a/AdjustTest.java",
         (":streams:integration-tests", "org.a.AdjustTest")),
        ("core/src/test/scala/kafka/server/KafkaApisTest.scala",
         (":core", "kafka.server.KafkaApisTest")),
    ],
)
def test_test_target_maps_path_to_project_and_class(path, expected):
    assert cases.test_target(path) == expected


@pytest.mark.parametrize("path", ["streams/src/main/java/A.java", "README.md", "src/test/java/A.java"])
def test_test_target_ignores_non_test_sources(path):
    assert cases.test_target(path) is None


def test_gradle_task_args_group_filters_by_project():
    args = cases.gradle_task_args([
        (":streams", "a.B"),
        (":streams:integration-tests", "c.D.m"),
        (":streams", "a.C"),
    ])
    assert args == [
        ":streams:test", "--tests", "a.B", "--tests", "a.C", "--rerun",
        ":streams:integration-tests:test", "--tests", "c.D.m", "--rerun",
    ]


def test_hidden_targets_resolve_pass_to_pass_classes_from_unchanged_files():
    hidden = {
        "files": ["gc/src/test/java/org/a/NewTest.java"],
        "pass_to_pass_files": ["gc/src/test/java/org/a/OldTest.java"],
        "suites": {"ticket": {"fail_to_pass": ["org.a.NewTest.shouldX"]}},
        "pass_to_pass": ["org.a.OldTest"],
    }
    assert cases.hidden_targets({}, hidden) == [(":gc", "org.a.NewTest.shouldX"), (":gc", "org.a.OldTest")]


def test_selector_targets_resolve_class_and_method_selectors():
    files = ["streams/integration-tests/src/test/java/org/a/AdjustTest.java"]
    targets = cases.selector_targets({}, ["org.a.AdjustTest.shouldX", "org.a.AdjustTest"], files)
    assert targets == [
        (":streams:integration-tests", "org.a.AdjustTest.shouldX"),
        (":streams:integration-tests", "org.a.AdjustTest"),
    ]


def test_test_target_reads_the_package_declaration():
    source = "/* license */\npackage kafka.api\n\nimport x\nclass PlaintextAdminIntegrationTest"
    path = "core/src/test/scala/integration/kafka/api/PlaintextAdminIntegrationTest.scala"
    assert cases.test_target(path, source) == (":core", "kafka.api.PlaintextAdminIntegrationTest")


def test_selector_targets_match_scala_classes_whose_package_differs_from_the_path():
    files = ["core/src/test/scala/integration/kafka/api/PlaintextAdminIntegrationTest.scala",
             "clients/src/test/java/org/apache/kafka/clients/admin/ListGroupsOptionsTest.java"]
    targets = cases.selector_targets({}, [
        "kafka.api.PlaintextAdminIntegrationTest.testListGroupsWithRequireCommittedOffsets",
        "org.apache.kafka.clients.admin.ListGroupsOptionsTest",
    ], files)
    assert targets == [
        (":core", "kafka.api.PlaintextAdminIntegrationTest.testListGroupsWithRequireCommittedOffsets"),
        (":clients", "org.apache.kafka.clients.admin.ListGroupsOptionsTest"),
    ]


@pytest.mark.parametrize("name", [
    "testListGroups [1] Type=Raft-Isolated, MetadataVersion=4.3",
    "testListGroups(String)[1]",
    "testListGroups()",
])
def test_normalize_test_name_handles_cluster_test_display_names(name):
    assert cases.normalize_test_name(name) == "testListGroups"


def test_selector_without_a_test_file_is_an_error():
    with pytest.raises(cases.CaseError, match="no test file listed for org.b.Other"):
        cases.selector_targets({}, ["org.b.Other"], ["x/src/test/java/org/a/AdjustTest.java"])


# JUnit results

JUNIT = """<?xml version="1.0" encoding="UTF-8"?>
<testsuite name="org.example.FooTest" tests="5">
  <testcase name="shouldFix()" classname="org.example.FooTest" time="0.1"/>
  <testcase name="shouldKeep()" classname="org.example.FooTest" time="0.1">
    <failure message="boom">trace</failure>
  </testcase>
  <testcase name="[1] RUNNING" classname="org.example.FooTest" time="0.1"/>
  <testcase name="param(State)[1]" classname="org.example.FooTest" time="0.1"/>
  <testcase name="param(State)[2]" classname="org.example.FooTest" time="0.1">
    <error message="err"/>
  </testcase>
  <testcase name="ignored()" classname="org.example.FooTest"><skipped/></testcase>
</testsuite>
"""


def test_parse_junit_xml_reads_status_per_method():
    results = cases.parse_junit_xml(JUNIT)
    assert results["org.example.FooTest.shouldFix"] == "passed"
    assert results["org.example.FooTest.shouldKeep"] == "failed"
    assert results["org.example.FooTest.ignored"] == "skipped"


def test_parse_junit_xml_fails_a_parameterized_method_if_any_invocation_fails():
    assert cases.parse_junit_xml(JUNIT)["org.example.FooTest.param"] == "failed"


def test_classify_counts_missing_fail_to_pass_tests_as_missing():
    result = cases.classify({}, [F2P], [])
    assert result["fail_to_pass"] == {F2P: "missing"}


def test_classify_excludes_fail_to_pass_tests_from_a_pass_to_pass_class():
    results = {F2P: "passed", "org.example.FooTest.shouldKeep": "passed", "org.other.X.y": "failed"}
    result = cases.classify(results, [F2P], ["org.example.FooTest"])
    assert result["pass_to_pass"] == {"org.example.FooTest.shouldKeep": "passed"}


def test_classify_reports_a_pass_to_pass_selector_with_no_results_as_missing():
    result = cases.classify({}, [F2P], ["org.example.FooTest"])
    assert result["pass_to_pass"] == {"org.example.FooTest": "missing"}


def test_selector_does_not_match_a_class_with_a_longer_name():
    assert not cases.matches("org.example.FooTestExtra.m", "org.example.FooTest")


def run(f2p_status, p2p_status):
    return {"fail_to_pass": {F2P: f2p_status}, "pass_to_pass": {"org.example.FooTest.keep": p2p_status}}


def test_summarize_repeats_resolves_only_when_every_run_passes():
    assert cases.summarize_repeats([run("passed", "passed")] * 3)["resolved"] is True
    flaky = cases.summarize_repeats([run("passed", "passed"), run("failed", "passed"), run("passed", "passed")])
    assert flaky["resolved"] is False
    assert flaky["fail_to_pass"][F2P] == {"passed": 2, "runs": 3}


def test_summarize_repeats_lists_pass_to_pass_regressions():
    summary = cases.summarize_repeats([run("passed", "passed"), run("passed", "failed")])
    assert summary["regressions"] == ["org.example.FooTest.keep"]


# Workspace diff


@pytest.fixture
def workspace(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "a.txt").write_text("one\n")
    for cmd in (["init", "-q", "-b", "main"], ["add", "-A"], [*cases.GIT_IDENTITY, "commit", "-q", "-m", "base"]):
        subprocess.run(["git", *cmd], cwd=ws, check=True)
    return ws


def test_candidate_diff_includes_commits_edits_and_untracked_files(workspace):
    (workspace / "a.txt").write_text("two\n")
    subprocess.run(["git", "add", "a.txt"], cwd=workspace, check=True)
    subprocess.run(["git", *cases.GIT_IDENTITY, "commit", "-q", "-m", "agent"], cwd=workspace, check=True)
    (workspace / "a.txt").write_text("three\n")
    (workspace / "new.txt").write_text("new\n")
    diff = cases.candidate_diff(workspace)
    assert "-one" in diff and "+three" in diff
    assert "b/new.txt" in diff


def test_candidate_diff_leaves_the_agent_index_alone(workspace):
    (workspace / "new.txt").write_text("new\n")
    cases.candidate_diff(workspace)
    status = subprocess.run(["git", "status", "--porcelain"], cwd=workspace, capture_output=True, text=True)
    assert status.stdout == "?? new.txt\n"


def test_changed_test_paths_lists_test_sources_only():
    diff = (
        "diff --git a/s/src/main/java/A.java b/s/src/main/java/A.java\n"
        "diff --git a/s/src/test/java/ATest.java b/s/src/test/java/ATest.java\n"
    )
    assert cases.changed_test_paths(diff) == ["s/src/test/java/ATest.java"]


def test_tree_files_keeps_tracked_and_untracked_and_drops_ignored_and_workflow_state(workspace):
    (workspace / ".gitignore").write_text("build/\n")
    (workspace / "bin").mkdir()
    (workspace / "bin" / "run.sh").write_text("x\n")
    (workspace / "build").mkdir()
    (workspace / "build" / "out.class").write_text("x\n")
    (workspace / ".light" / "sessions").mkdir(parents=True)
    (workspace / ".light" / "sessions" / "plan.md").write_text("x\n")
    (workspace / "a.txt").unlink()
    assert sorted(cases.tree_files(workspace)) == [".gitignore", "bin/run.sh"]


def test_copy_tree_copies_listed_files_only(workspace, tmp_path):
    (workspace / "sub").mkdir()
    (workspace / "sub" / "b.txt").write_text("b\n")
    (workspace / ".yaks").mkdir()
    (workspace / ".yaks" / "t").write_text("x\n")
    dest = tmp_path / "copy"
    cases.copy_tree(workspace, dest)
    copied = sorted(str(p.relative_to(dest)) for p in dest.rglob("*") if p.is_file())
    assert copied == ["a.txt", "sub/b.txt"]


def test_gradle_base_args_apply_the_timeout_init_script():
    args = cases.gradle_base_args({"gradle_args": ["--continue"], "test_timeout": "2m"})
    assert args[:2] == ["--init-script", str(cases.TIMEOUT_INIT_SCRIPT)]
    assert cases.TIMEOUT_INIT_SCRIPT.exists()
    assert "-PevalTestTimeout=2m" in args
    assert args[-1] == "--continue"


HIDDEN = {
    "primary": "ticket",
    "suites": {
        "ticket": {"fail_to_pass": ["org.example.FooTest.ticketScoped"]},
        "strict": {"fail_to_pass": ["org.example.FooTest.strict"]},
    },
    "pass_to_pass": ["org.example.FooTest"],
}


def results(ticket, strict, keep="passed"):
    return {
        "org.example.FooTest.ticketScoped": ticket,
        "org.example.FooTest.strict": strict,
        "org.example.FooTest.keep": keep,
    }


def test_hidden_summary_resolves_on_the_primary_suite_only():
    summary = cases.hidden_summary(HIDDEN, [results("passed", "failed")] * 3)
    assert summary["resolved"] is True
    assert summary["suites"]["ticket"]["resolved"] is True
    assert summary["suites"]["strict"]["resolved"] is False
    assert summary["suites"]["strict"]["fail_to_pass"] == {"org.example.FooTest.strict": {"passed": 0, "runs": 3}}


def test_hidden_summary_keeps_every_suites_fail_to_pass_out_of_pass_to_pass():
    summary = cases.hidden_summary(HIDDEN, [results("failed", "failed")] * 2)
    assert list(summary["pass_to_pass"]) == ["org.example.FooTest.keep"]
    assert summary["regressions"] == []


def test_hidden_summary_reports_pass_to_pass_regressions():
    summary = cases.hidden_summary(HIDDEN, [results("passed", "passed", keep="failed")])
    assert summary["regressions"] == ["org.example.FooTest.keep"]


def test_apply_patches_patches_the_tree(tmp_path):
    case_dir = tmp_path / "case"
    case_dir.mkdir()
    (case_dir / "fix.patch").write_text("--- a/f.txt\n+++ b/f.txt\n@@ -1 +1,2 @@\n one\n+two\n")
    tree = tmp_path / "tree"
    tree.mkdir()
    (tree / "f.txt").write_text("one\n")
    cases.apply_patches({"dir": case_dir}, tree, ["fix.patch"])
    assert (tree / "f.txt").read_text() == "one\ntwo\n"


def test_apply_patches_fails_loudly_when_a_patch_does_not_apply(tmp_path):
    case_dir = tmp_path / "case"
    case_dir.mkdir()
    (case_dir / "bad.patch").write_text("--- a/f.txt\n+++ b/f.txt\n@@ -1 +1 @@\n-zzz\n+two\n")
    tree = tmp_path / "tree"
    tree.mkdir()
    (tree / "f.txt").write_text("one\n")
    with pytest.raises(cases.CaseError, match="patch bad.patch failed"):
        cases.apply_patches({"dir": case_dir}, tree, ["bad.patch"])
