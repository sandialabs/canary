# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
from pathlib import Path

import canary
from _canary.app.runhook import RunHookOptions
from _canary.app.runhook import run_finish_hook
from _canary.engine.engine import Engine
from _canary.plugins.canaryconf import find_canaryconf_files
from _canary.util.filesystem import working_dir
from _canary.workspace.workspace import Workspace

JOB = """\
import canary
def test():
    pass
if __name__ == '__main__':
    test()
"""

#: Writes ``<tag>.marker`` into the job's workspace (the hook's cwd) for each job it sees.
MARKER_HOOK = """\
import canary

@canary.hookimpl
def canary_runtest_finish(case):
    open("{tag}.marker", "w").close()
"""


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def make_study(root: Path) -> None:
    write(root / "baseline" / "baseline.pyt", JOB)
    write(root / "follow_up" / "follow_up.pyt", JOB)
    write(root / "follow_up" / "deeper" / "deeper.pyt", JOB)
    write(root / "canaryconf.py", MARKER_HOOK.format(tag="study"))
    write(root / "follow_up" / "canaryconf.py", MARKER_HOOK.format(tag="follow_up"))
    write(root / "baseline" / "canaryconf.py", MARKER_HOOK.format(tag="baseline"))


def markers(jobs) -> dict[str, set[str]]:
    return {job.name: {p.stem for p in Path(job.workspace.dir).glob("*.marker")} for job in jobs}


def test_find_canaryconf_files_outermost_first_and_bounded_by_root(tmp_path):
    root = tmp_path / "root"
    write(tmp_path / "canaryconf.py", "")
    write(root / "canaryconf.py", "")
    write(root / "a" / "b" / "canaryconf.py", "")
    (root / "a" / "b" / "c").mkdir()

    assert find_canaryconf_files(root / "a" / "b" / "c", root) == [
        root / "canaryconf.py",
        root / "a" / "b" / "canaryconf.py",
    ]
    assert find_canaryconf_files(tmp_path, root) == []


def test_find_canaryconf_files_walks_up_to_the_workspace_and_no_further(tmp_path):
    ws = tmp_path / "ws"
    write(tmp_path / "canaryconf.py", "")
    write(ws / "canaryconf.py", "")
    write(ws / "study" / "canaryconf.py", "")
    (ws / "study" / "baseline").mkdir()
    with working_dir(ws), canary.config.override():
        Workspace.create(ws)

    assert find_canaryconf_files(ws / "study" / "baseline", ws / "study" / "baseline") == [
        ws / "canaryconf.py",
        ws / "study" / "canaryconf.py",
    ]


def test_running_one_study_still_applies_the_common_canaryconf(tmp_path):
    """``canary run study/baseline``: the test root is study/baseline, study/ is above it."""
    make_study(tmp_path)
    with working_dir(tmp_path), canary.config.override():
        workspace = Workspace.create(tmp_path)
        specs = Engine(workspace).collect({str(tmp_path / "baseline"): []})
        Engine(workspace).run(specs, only="all")
        jobs = workspace.load_jobs()

    assert markers(jobs) == {"baseline": {"study", "baseline"}}


def test_canaryconf_hooks_apply_to_their_subtree_only(tmp_path):
    make_study(tmp_path)
    with working_dir(tmp_path), canary.config.override():
        workspace = Workspace.create(tmp_path)
        specs = Engine(workspace).collect({str(tmp_path): []})
        session = Engine(workspace).run(specs, only="all")
        assert session.returncode == 0
        jobs = workspace.load_jobs()

    assert markers(jobs) == {
        "baseline": {"study", "baseline"},
        "follow_up": {"study", "follow_up"},
        "deeper": {"study", "follow_up"},
    }


def test_canaryconf_hooks_load_without_collection(tmp_path):
    """``canary runhook`` rebuilds jobs in a fresh configuration and still finds them."""
    write(tmp_path / "a" / "a.pyt", JOB)
    write(tmp_path / "b" / "b.pyt", JOB)
    write(tmp_path / "a" / "canaryconf.py", MARKER_HOOK.format(tag="a"))
    with working_dir(tmp_path):
        with canary.config.override():
            workspace = Workspace.create(tmp_path)
            specs = Engine(workspace).collect({str(tmp_path): []})
            Engine(workspace).run(specs, only="all")
        for marker in tmp_path.glob(".canary/**/*.marker"):
            marker.unlink()
        with canary.config.override():
            run_finish_hook(RunHookOptions(only="all"))
            jobs = Workspace.load().load_jobs()

    assert markers(jobs) == {"a": {"a"}, "b": set()}


def test_broken_canaryconf_is_reported_and_jobs_still_run(tmp_path, caplog):
    write(tmp_path / "a.pyt", JOB)
    write(tmp_path / "canaryconf.py", "raise RuntimeError('boom')\n")
    with working_dir(tmp_path), canary.config.override():
        workspace = Workspace.create(tmp_path)
        specs = Engine(workspace).collect({str(tmp_path): []})
        session = Engine(workspace).run(specs, only="all")

    assert session.returncode == 0
    errors = [r.getMessage() for r in caplog.records if "boom" in r.getMessage()]
    assert len(errors) == 1


def test_removed_setup_teardown_functions_warn(tmp_path, caplog):
    write(tmp_path / "a.pyt", JOB)
    write(tmp_path / "canaryconf.py", "def canary_setup(ctx):\n    pass\n")
    with working_dir(tmp_path), canary.config.override():
        workspace = Workspace.create(tmp_path)
        specs = Engine(workspace).collect({str(tmp_path): []})
        Engine(workspace).run(specs, only="all")

    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "canary_setup no longer run" in text
