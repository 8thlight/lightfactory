"""Filesystem locks that hide everything under EVAL_HOME except one workspace.

During a variant run the runner sets mode 000 on the repo mirrors, on every
other run directory, and on the run's own reference directory. The OS then
refuses reads from any process the variant starts, Gradle included. The original
modes go to a JSON file first, so `unlock` can restore them after a crash.

Only one variant may run at a time: grading or validating another run needs the
mirror and its own reference, which a lock hides.
"""

import json
import os
import stat
from pathlib import Path


def lock_targets(eval_home, workspace):
    """Paths to lock so that only `workspace` stays readable under eval_home."""
    eval_home, workspace = Path(eval_home), Path(workspace)
    own_run = workspace.parent
    own_case = own_run.parent
    targets = []
    mirrors = eval_home / "mirrors"
    if mirrors.exists():
        targets.append(mirrors)
    runs = eval_home / "runs"
    for case_dir in sorted(p for p in runs.iterdir() if p.is_dir()) if runs.exists() else []:
        if case_dir != own_case:
            targets.append(case_dir)
            continue
        for run in sorted(p for p in case_dir.iterdir() if p.is_dir()):
            if run != own_run:
                targets.append(run)
    reference = own_run / "reference"
    if reference.exists():
        targets.append(reference)
    return targets


def lock(eval_home, workspace, record_path):
    targets = lock_targets(eval_home, workspace)
    record = {str(p): stat.S_IMODE(p.stat().st_mode) for p in targets}
    Path(record_path).write_text(json.dumps(record, indent=2))
    for path in targets:
        os.chmod(path, 0)
    return targets


def unlock(record_path):
    record_path = Path(record_path)
    if not record_path.exists():
        return []
    record = json.loads(record_path.read_text())
    restored = []
    for path, mode in record.items():
        if Path(path).exists():
            os.chmod(path, mode)
            restored.append(path)
    record_path.unlink()
    return restored
