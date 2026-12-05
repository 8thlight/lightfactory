import json
import os
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "variants"))

import locks  # noqa: E402


@pytest.fixture
def home(tmp_path):
    eval_home = tmp_path / "evals"
    for path in [
        "mirrors/kafka.git",
        "runs/CASE/rpi-1/workspace/src",
        "runs/CASE/rpi-1/reference",
        "runs/CASE/rpi-1/variant",
        "runs/CASE/validate-reference/workspace",
        "runs/OTHER/oneshot-1/workspace",
    ]:
        (eval_home / path).mkdir(parents=True)
    (eval_home / "runs/CASE/rpi-1/reference/reference.diff").write_text("fix")
    return eval_home, eval_home / "runs/CASE/rpi-1/workspace"


def test_lock_targets_cover_everything_but_the_workspace(home):
    eval_home, workspace = home
    targets = {str(p.relative_to(eval_home)) for p in locks.lock_targets(eval_home, workspace)}
    assert targets == {
        "mirrors",
        "runs/CASE/validate-reference",
        "runs/OTHER",
        "runs/CASE/rpi-1/reference",
    }


def test_lock_blocks_reads_and_unlock_restores_modes(home):
    eval_home, workspace = home
    record = workspace.parent / "variant" / "locks.json"
    reference = workspace.parent / "reference"
    before = stat.S_IMODE(reference.stat().st_mode)
    try:
        locks.lock(eval_home, workspace, record)
        assert stat.S_IMODE(reference.stat().st_mode) == 0
        if os.geteuid() != 0:
            with pytest.raises(PermissionError):
                (reference / "reference.diff").read_text()
        (workspace / "src" / "A.java").write_text("still writable")
        assert json.loads(record.read_text())[str(reference)] == before
    finally:
        restored = locks.unlock(record)
    assert str(reference) in restored
    assert stat.S_IMODE(reference.stat().st_mode) == before
    assert (reference / "reference.diff").read_text() == "fix"
    assert not record.exists()


def test_unlock_without_a_record_does_nothing(tmp_path):
    assert locks.unlock(tmp_path / "missing.json") == []
