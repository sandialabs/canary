# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
import os
import sys
from pathlib import Path

import pytest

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


NOTES_HOOK = """\
import canary

@canary.hookimpl
def canary_runtest_start(case):
    case.add_note("what it is", author="study")

@canary.hookimpl
def canary_runtest_finish(case):
    case.add_note("what it means", author="study")
"""


def test_replaying_the_finish_hook_adds_its_notes_to_the_run(tmp_path):
    """``canary runhook`` replays on the stored run: its notes join those the run made."""
    write(tmp_path / "a" / "a.pyt", JOB)
    write(tmp_path / "canaryconf.py", NOTES_HOOK)
    with working_dir(tmp_path):
        with canary.config.override():
            workspace = Workspace.create(tmp_path)
            specs = Engine(workspace).collect({str(tmp_path): []})
            Engine(workspace).run(specs, only="all")
        with canary.config.override():
            assert run_finish_hook(RunHookOptions(only="all")) == 0
            ws = Workspace.load()
            (job,) = ws.load_jobs()
            notes = ws.db.notes("job", job.id)
    assert [n["text"] for n in notes] == ["what it is", "what it means", "what it means"]
    assert {n["session"] for n in notes} == {job.workspace.session}


@pytest.mark.parametrize("statement", ["1 / 0", "raise SystemExit(0)"])
def test_runhook_returns_1_however_many_jobs_the_hook_failed_for(tmp_path, statement):
    write(tmp_path / "a.pyt", JOB)
    write(tmp_path / "b.pyt", JOB)
    write(
        tmp_path / "canaryconf.py",
        f"import canary\n\n@canary.hookimpl\ndef canary_runtest_finish(case):\n    {statement}\n",
    )
    with working_dir(tmp_path):
        with canary.config.override():
            workspace = Workspace.create(tmp_path)
            specs = Engine(workspace).collect({str(tmp_path): []})
            Engine(workspace).run(specs, only="all")
        with canary.config.override():
            assert run_finish_hook(RunHookOptions(only="all")) == 1


@pytest.mark.parametrize(
    "statement, error",
    [
        ("raise RuntimeError('boom')", "RuntimeError: boom"),
        ("raise SystemExit(0)", "SystemExit: 0"),
    ],
)
def test_the_jobs_of_a_canaryconf_that_does_not_load_are_broken(tmp_path, caplog, statement, error):
    write(tmp_path / "a" / "a.pyt", JOB)
    write(tmp_path / "b" / "b.pyt", JOB)
    write(tmp_path / "a" / "canaryconf.py", f"{statement}\n")
    with working_dir(tmp_path), canary.config.override():
        workspace = Workspace.create(tmp_path)
        specs = Engine(workspace).collect({str(tmp_path): []})
        session = Engine(workspace).run(specs, only="all")
        jobs = {job.name: job for job in workspace.load_jobs()}

    assert session.returncode != 0
    errors = [r.getMessage() for r in caplog.records if error in r.getMessage()]
    assert len(errors) == 1
    assert jobs["a"].status.outcome.name == "BROKEN"
    assert "Begin executing" not in jobs["a"].read_output()
    assert f"canaryconf.py failed to load: {error}" in jobs["a"].status.reason
    assert jobs["b"].status.outcome.name == "SUCCESS"


@pytest.mark.parametrize(
    "command",
    [
        ["runhook", "canary_runtest_finish"],
        ["runhook", "canary_session_finish"],
        ["rebaseline", "a", "b"],
    ],
)
def test_a_command_on_past_jobs_does_nothing_if_a_canaryconf_does_not_load(tmp_path, command):
    for name in "ab":
        job = f"import canary\ncanary.directives.baseline(src='{name}.out', dst='{name}.base')\n"
        write(tmp_path / name / f"{name}.pyt", job + f"open('{name}.out', 'w').close()\n")
    with working_dir(tmp_path):
        assert canary.CanaryCommand("run")(".").returncode == 0
        write(tmp_path / "b" / "canaryconf.py", "raise RuntimeError('boom')\n")
        cp = canary.CanaryCommand(command[0])(*command[1:], capture_output=True, text=True)
    output = cp.stderr + cp.stdout
    assert cp.returncode == 3
    assert "nothing done" in output
    assert "canaryconf.py failed to load: RuntimeError: boom" in output
    assert "Running hook" not in output
    assert not list(tmp_path.glob("*/*.base"))


def test_a_start_hook_that_fails_too_does_not_hide_the_load_error(tmp_path):
    write(tmp_path / "canaryconf.py", "raise RuntimeError('outer')\n")
    write(
        tmp_path / "a" / "canaryconf.py",
        "import canary\n\n@canary.hookimpl\ndef canary_runtest_start(case):\n    1 / 0\n",
    )
    write(tmp_path / "a" / "a.pyt", JOB)
    with working_dir(tmp_path), canary.config.override():
        workspace = Workspace.create(tmp_path)
        specs = Engine(workspace).collect({str(tmp_path): []})
        Engine(workspace).run(specs, only="all")
        (job,) = workspace.load_jobs()

    assert (
        "canaryconf.py failed to load: RuntimeError: outer; Test setup failed" in job.status.reason
    )


HELPER_HOOK = """\
import canary
import {module}

@canary.hookimpl
def canary_runtest_finish(case):
    open({module}.tag("{tag}") + ".marker", "w").close()
"""


def test_canaryconf_directory_is_not_on_sys_path(tmp_path):
    """A module beside a canaryconf.py is not importable from it; its jobs say so."""
    study = tmp_path / "study"
    write(study / "cc_beside_helpers.py", "def tag(name):\n    return name\n")
    write(study / "canaryconf.py", HELPER_HOOK.format(module="cc_beside_helpers", tag="study"))
    write(study / "a.pyt", JOB)
    path_before = list(sys.path)
    with working_dir(tmp_path), canary.config.override():
        workspace = Workspace.create(tmp_path)
        specs = Engine(workspace).collect({str(study): []})
        Engine(workspace).run(specs, only="all")
        (job,) = workspace.load_jobs()

    assert sys.path == path_before
    assert job.status.outcome.name == "BROKEN"
    assert "No module named 'cc_beside_helpers'" in job.status.reason


def test_canaryconf_files_share_helpers_on_the_python_path(tmp_path, monkeypatch):
    """Helpers on PYTHONPATH (or installed) serve every canaryconf.py in the tree."""
    tools = tmp_path / "tools"
    write(tools / "cc_path_helpers.py", "def tag(name):\n    return f'tool-{name}'\n")
    monkeypatch.syspath_prepend(str(tools))
    study = tmp_path / "study"
    write(study / "canaryconf.py", HELPER_HOOK.format(module="cc_path_helpers", tag="study"))
    write(
        study / "case" / "canaryconf.py", HELPER_HOOK.format(module="cc_path_helpers", tag="case")
    )
    write(study / "case" / "case.pyt", JOB)
    with working_dir(tmp_path), canary.config.override():
        workspace = Workspace.create(tmp_path)
        specs = Engine(workspace).collect({str(study): []})
        Engine(workspace).run(specs, only="all")
        jobs = workspace.load_jobs()

    assert markers(jobs) == {"case": {"tool-study", "tool-case"}}
    assert [job.status.outcome.name for job in jobs] == ["SUCCESS"]


def test_removed_setup_teardown_functions_warn(tmp_path, caplog):
    write(tmp_path / "a.pyt", JOB)
    write(tmp_path / "canaryconf.py", "def canary_setup(ctx):\n    pass\n")
    with working_dir(tmp_path), canary.config.override():
        workspace = Workspace.create(tmp_path)
        specs = Engine(workspace).collect({str(tmp_path): []})
        Engine(workspace).run(specs, only="all")

    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "canary_setup no longer run" in text


NO_LEAK_JOB = """\
import os
import os
import sys
def test():
    assert "CANARYCONF_LEAK" not in os.environ, "environment leaked"
    assert not any(p.endswith("leaked_path") for p in sys.path), "sys.path leaked"
if __name__ == '__main__':
    test()
"""

IMPORT_SIDE_EFFECTS = """\
import os
import os
import sys
os.environ["CANARYCONF_LEAK"] = "1"
sys.path.insert(0, "/leaked_path")
os.chdir(os.path.dirname(os.path.abspath(__file__)))
"""


def test_canaryconf_import_side_effects_reach_no_job(tmp_path, caplog):
    write(tmp_path / "A" / "B" / "canaryconf.py", IMPORT_SIDE_EFFECTS)
    write(tmp_path / "A" / "B" / "b.pyt", NO_LEAK_JOB)
    write(tmp_path / "A" / "C" / "test.pyt", NO_LEAK_JOB)
    env_before, path_before = dict(os.environ), list(sys.path)
    with working_dir(tmp_path), canary.config.override():
        workspace = Workspace.create(tmp_path)
        specs = Engine(workspace).collect({str(tmp_path): []})
        session = Engine(workspace).run(specs, only="all")
        cwd_after = os.getcwd()
        jobs = workspace.load_jobs()

    assert {job.name: job.status.outcome.name for job in jobs} == {
        "b": "SUCCESS",
        "test": "SUCCESS",
    }
    assert session.returncode == 0
    assert dict(os.environ) == env_before and sys.path == path_before
    assert cwd_after == str(tmp_path)
    warnings = [r.getMessage() for r in caplog.records if "were undone" in r.getMessage()]
    assert len(warnings) == 1
    assert "CANARYCONF_LEAK" in warnings[0] and "sys.path" in warnings[0]


def test_replaying_on_one_job_in_an_earlier_session(tmp_path):
    """runhook JOB@SESSION replays on that run only."""
    write(tmp_path / "a" / "a.pyt", JOB)
    write(tmp_path / "b" / "b.pyt", JOB)
    write(tmp_path / "canaryconf.py", NOTES_HOOK)
    with working_dir(tmp_path):
        with canary.config.override():
            workspace = Workspace.create(tmp_path)
            specs = Engine(workspace).collect({str(tmp_path): []})
            first = Engine(workspace).run(specs, only="all").name
            Engine(workspace).run(specs, only="all")
        with canary.config.override():
            options = RunHookOptions(jobs=["a"], session=first)
            assert run_finish_hook(options) == 0
            ws = Workspace.load()
            rows = {row["spec_name"]: row for row in ws.db.get_results_for_session(first)}
            latest = {row["spec_name"]: row for row in ws.db.get_results().values()}

            def notes(row):
                runs = [n["session"] for n in ws.db.notes("job", row["id"])]
                return runs.count(row["session"]) - 1  # the start hook's note

    assert notes(rows["a"]) == 2 and notes(rows["b"]) == 1
    assert notes(latest["a"]) == 1
