# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Engine: Workspace.run() split into prepare() and execute()."""

import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import canary
from _canary.core import jobjournal
from _canary.core.execspace import ExecutionSpace
from _canary.core.job import Job
from _canary.core.job import JobPhase
from _canary.core.jobspec import JobSpec
from _canary.engine.engine import Engine
from _canary.util import journal
from _canary.util.filesystem import working_dir
from _canary.workspace.session import Session
from _canary.workspace.workspace import Workspace
from _canary.workspace.workspace import current_operation

PASSING = """\
import sys

def test():
    pass

if __name__ == "__main__":
    sys.exit(test())
"""

SEEDED = "0000-seeded-session"


def make_workspace(root: Path, *names: str) -> tuple[Workspace, dict[str, JobSpec]]:
    for name in names:
        (root / f"{name}.pyt").write_text(PASSING)
    with working_dir(root), canary.config.override():
        workspace = Workspace.create(root)
        specs = Engine(workspace).collect({str(root): []})
    return workspace, {spec.family: spec for spec in specs}


def seed_result(workspace: Workspace, spec: JobSpec, *, outcome: str, submitted: float) -> Job:
    space = ExecutionSpace(
        root=workspace.sessions_dir / SEEDED, path=Path(spec.family), session=SEEDED
    )
    job = Job(spec=spec, workspace=space)
    job.timekeeper.open(at=submitted)
    job.timekeeper.maybe_start(at=submitted + 0.1)
    job.status.set(outcome=outcome)
    job.state.phase = JobPhase.DONE
    workspace.db.put_results(job)
    return job


def test_prepare_does_not_execute_or_persist(tmp_path):
    workspace, specs = make_workspace(tmp_path, "a")
    with working_dir(tmp_path), canary.config.override():
        session = Engine(workspace).prepare(list(specs.values()), only="all")
    assert [job.name for job in session.jobs] == ["a"]
    assert session.parent is None
    assert all(job.workspace.session == session.name for job in session.jobs)
    assert session.lockfile.exists()
    assert workspace.latest_session() is None  # prepared, not finished
    assert workspace.db.get_results() == {}


def test_prepare_with_a_masked_job(tmp_path):
    """A job masked by the rerun rule must not reach the Session (which rejects masked jobs)."""
    workspace, specs = make_workspace(tmp_path, "a", "b")
    seed_result(workspace, specs["a"], outcome="SUCCESS", submitted=time.time() - 10)
    with working_dir(tmp_path), canary.config.override():
        session = Engine(workspace).prepare(list(specs.values()), only="not_pass")
    assert [job.name for job in session.jobs] == ["b"]


def test_prepare_inplace_starts_a_new_attempt(tmp_path):
    """In-place reruns keep the old session row; their mid-run rows must be accepted."""
    workspace, specs = make_workspace(tmp_path, "a")
    old = seed_result(workspace, specs["a"], outcome="FAILED", submitted=time.time() - 10)
    old.workspace.dir.mkdir(parents=True)
    with working_dir(tmp_path), canary.config.override():
        session = Engine(workspace).prepare([specs["a"]], inplace=True, only="all")
    (job,) = session.jobs
    assert job.workspace.session == SEEDED
    assert job.timekeeper._submitted == -1.0

    job.on_submit(at=time.time())
    job.on_start(at=time.time())
    workspace.db.put_results(job)
    row = workspace.db.get_results()[job.id]
    assert row["session"] == SEEDED
    assert row["state"].phase is JobPhase.RUNNING


def test_prepare_rewrites_session_dir_variables(tmp_path):
    workspace, specs = make_workspace(tmp_path, "a")
    old = seed_result(workspace, specs["a"], outcome="FAILED", submitted=time.time() - 10)
    old_dir = str(old.workspace.dir)
    original = Job.get_environ_from_spec

    def environ(self):
        env = original(self)
        env["PYTHONPATH"] = old_dir
        env["PATH"] = f"{old_dir}:/usr/bin"
        return env

    Job.get_environ_from_spec = environ  # type: ignore[method-assign]
    try:
        with working_dir(tmp_path), canary.config.override():
            session = Engine(workspace).prepare([specs["a"]], only="all")
    finally:
        Job.get_environ_from_spec = original  # type: ignore[method-assign]
    (job,) = session.jobs
    new_dir = str(job.workspace.dir)
    assert new_dir != old_dir
    assert job.variables["PYTHONPATH"] == new_dir
    assert job.variables["PATH"] == f"{new_dir}:/usr/bin"


def test_execute_prepared_session(tmp_path):
    workspace, specs = make_workspace(tmp_path, "a")
    with working_dir(tmp_path), canary.config.override():
        runner = Engine(workspace)
        session = runner.execute(runner.prepare(list(specs.values()), only="all"))
    assert session.returncode == 0
    assert workspace.latest_session() == session.name
    row = workspace.db.get_results()[specs["a"].id]
    assert row["session"] == session.name
    assert row["status"].outcome.name == "SUCCESS"
    view = workspace.latest_view()  # the engine registered the live view
    assert view is not None and view.dir.exists()


def test_raising_sessionfinish_hook_leaves_the_session_intact(tmp_path):
    workspace, specs = make_workspace(tmp_path, "a")
    (tmp_path / "a.pyt").write_text(PASSING.replace("pass", "return 1"))

    class Raises:
        @canary.hookimpl(tryfirst=True)
        def canary_sessionfinish(self, session):
            session.add_measurement("seen", 1)
            raise RuntimeError("boom")

    with working_dir(tmp_path), canary.config.override():
        canary.config.pluginmanager.register(Raises(), name="test.raising.sessionfinish")
        try:
            runner = Engine(workspace)
            session = runner.execute(runner.prepare(list(specs.values()), only="all"))
        finally:
            canary.config.pluginmanager.unregister(name="test.raising.sessionfinish")
    assert session.returncode != 0
    assert workspace.latest_session() == session.name
    row = workspace.db.get_results()[specs["a"].id]
    assert row["session"] == session.name
    assert row["status"].outcome.name == "FAILED"
    saved = session.load_lock_data(session.prefix)
    assert saved["returncode"] == session.returncode
    assert saved["measurements"] == {"seen": 1}


class _FinishRecorder:
    def __init__(self, interrupt: bool = False) -> None:
        self.calls: list[str] = []
        self.interrupt = interrupt

    @canary.hookimpl(tryfirst=True)
    def canary_runtests(self, runner):
        if self.interrupt:
            raise KeyboardInterrupt

    @canary.hookimpl
    def canary_runtests_finish(self, runner):
        self.calls.append("runtests_finish")

    @canary.hookimpl
    def canary_sessionfinish(self, session):
        self.calls.append("sessionfinish")


def _execute_with(
    recorder: _FinishRecorder, workspace: Workspace, specs, parent: dict | None = None
) -> Session:
    canary.config.pluginmanager.register(recorder, name="test.finish.recorder")
    try:
        runner = Engine(workspace)
        return runner.execute(runner.prepare(list(specs.values()), only="all", parent=parent))
    finally:
        canary.config.pluginmanager.unregister(name="test.finish.recorder")


def test_interrupt_skips_session_finish_but_keeps_results(tmp_path):
    workspace, specs = make_workspace(tmp_path, "a")
    recorder = _FinishRecorder(interrupt=True)
    with working_dir(tmp_path), canary.config.override():
        with pytest.raises(KeyboardInterrupt):
            _execute_with(recorder, workspace, specs)
    assert recorder.calls == ["runtests_finish"]
    row = workspace.db.get_results()[specs["a"].id]
    assert row["status"].outcome.name == "INTERRUPTED"


def test_a_launched_session_skips_session_finish_and_ends_itself(tmp_path):
    workspace, specs = make_workspace(tmp_path, "a")
    recorder = _FinishRecorder()
    parent = {"session": "s0", "job": "b" * 32}
    with working_dir(tmp_path), canary.config.override():
        session = _execute_with(recorder, workspace, specs, parent=parent)
    assert recorder.calls == ["runtests_finish"]
    assert Session.load_lock_data(session.prefix)["parent"] == parent
    (pack,) = journal.files(workspace.journal_dir, journal.COMPLETED, session.name)
    assert pack.name.startswith(f"{session.name}~{journal.PACK_PREFIX}")


def test_context_exposes_paths_and_record_journals_then_syncs(tmp_path, monkeypatch):
    workspace, specs = make_workspace(tmp_path, "a")
    calls: list[tuple[str, Job]] = []
    monkeypatch.setattr(jobjournal, "record_job", lambda job, *_: calls.append(("journal", job)))

    def sync(job: Job) -> None:
        calls.append(("sync", job))
        raise RuntimeError("view failure must not escape record")

    context = Engine(workspace)._context(SimpleNamespace(sync=sync))  # type: ignore[arg-type]
    assert context.root == workspace.root
    assert context.sessions_dir == workspace.sessions_dir
    assert context.cache_dir == workspace.cache_dir

    job = seed_result(workspace, specs["a"], outcome="SUCCESS", submitted=time.time())
    calls.clear()
    context.record(job)
    assert calls == [("journal", job), ("sync", job)]


FAILING = """\
import sys

def test():
    return 1

if __name__ == "__main__":
    sys.exit(test())
"""

DEPENDENT = """\
import sys
import canary

canary.directives.depends_on("up")

def test():
    pass

if __name__ == "__main__":
    sys.exit(test())
"""


def _dependent_workspace(root: Path, upstream: str) -> tuple[Workspace, dict[str, JobSpec]]:
    (root / "up.pyt").write_text(upstream)
    (root / "down.pyt").write_text(DEPENDENT)
    with working_dir(root), canary.config.override():
        workspace = Workspace.create(root)
        specs = Engine(workspace).collect({str(root): []})
    return workspace, {spec.family: spec for spec in specs}


def test_exec_job_runs_one_job_and_writes_the_database(tmp_path):
    workspace, specs = make_workspace(tmp_path, "a")
    events: list[str] = []
    with working_dir(tmp_path), canary.config.override():
        engine = Engine(workspace)
        job = engine.exec_job(engine.job_for("a"), observer=lambda e: events.append(e["event"]))
    assert job.status.outcome.name == "SUCCESS"
    assert events[:3] == ["job_submitted", "job_staged", "job_started"]
    assert workspace.db.get_results()[specs["a"].id]["session"] == job.workspace.session


def test_exec_job_records_a_job_blocked_by_a_failed_upstream(tmp_path):
    workspace, specs = _dependent_workspace(tmp_path, FAILING)
    with working_dir(tmp_path), canary.config.override():
        engine = Engine(workspace)
        engine.exec_job(engine.job_for("up"))
        job = engine.exec_job(engine.job_for("down"))
    assert job.status.outcome.name == "BLOCKED"
    assert workspace.db.get_results()[specs["down"].id]["status"].outcome.name == "BLOCKED"


def test_exec_job_refuses_a_job_whose_upstream_has_not_run(tmp_path):
    workspace, _ = _dependent_workspace(tmp_path, PASSING)
    with working_dir(tmp_path), canary.config.override():
        engine = Engine(workspace)
        with pytest.raises(RuntimeError, match="not ready"):
            engine.exec_job(engine.job_for("down"))


def test_a_sessions_lock_is_rendered_again_from_the_index_alone(tmp_path):
    import json

    from _canary.workspace.session import lock_from_index

    (tmp_path / "fails.pyt").write_text("import sys\nif __name__ == '__main__':\n    sys.exit(1)\n")
    workspace, specs = make_workspace(tmp_path, "a")
    with working_dir(tmp_path), canary.config.override():
        runner = Engine(workspace)
        session = runner.execute(runner.prepare(list(specs.values()), only="all"))
    written = json.loads(session.lockfile.read_text())
    assert written["state"] == "finished" and written["summary"]["outcomes"] == {
        "FAILED": 1,
        "SUCCESS": 1,
    }
    session.lockfile.unlink()
    assert lock_from_index(workspace.db, session.name) == written


def test_a_session_that_ran_nothing_leaves_no_journal(tmp_path):
    from _canary.stop import StopExecution

    workspace, specs = make_workspace(tmp_path, "a")
    with working_dir(tmp_path), canary.config.override():
        runner = Engine(workspace)
        session = runner.prepare(list(specs.values()), only="all")
        for job in session.jobs:
            job.state.phase = JobPhase.DONE  # not runnable
        with pytest.raises(StopExecution):
            runner.execute(session)
    assert not session.prefix.exists()
    assert journal.files(workspace.journal_dir, journal.COMPLETED, session.name) == []
    assert journal.files(workspace.journal_dir, journal.INFLIGHT, session.name) == []
    assert workspace.db.get_session(session.name) is None


def test_sessions_are_listed_and_queried_without_their_lock(tmp_path):
    from _canary.app.queries import operation_history
    from _canary.app.queries import session_document

    workspace, specs = make_workspace(tmp_path, "a")
    with working_dir(tmp_path), canary.config.override():
        runner = Engine(workspace)
        session = runner.execute(runner.prepare(list(specs.values()), only="all"))
        session.lockfile.unlink()
        assert workspace.latest_session() == session.name
        ((entry,),) = [op["sessions"] for op in operation_history(workspace)]
        assert (entry["name"], entry["state"], entry["returncode"]) == (session.name, "finished", 0)
        document = session_document(session.name, start=tmp_path)
        assert document["state"] == "finished" and document["summary"]["total"] == 1


def test_a_session_names_the_operation_that_prepared_it_which_outlives_it(tmp_path):
    from _canary.app.queries import operation_history

    workspace, specs = make_workspace(tmp_path, "a")
    with working_dir(tmp_path), canary.config.override():
        with workspace.operation("run"):
            with workspace.operation("nested") as op:  # part of the outer one
                runner = Engine(workspace)
                session = runner.execute(runner.prepare(list(specs.values()), only="all"))
                op["returncode"] = 3
            # Still open after the session closed its files, so a closer finds it if killed.
            current = current_operation(workspace.journal_dir)
            assert journal.files(workspace.journal_dir, journal.INFLIGHT, current)
        (run,) = operation_history(workspace)
        assert (run["command"], run["state"], run["returncode"]) == ("run", "finished", 3)
        assert [s["name"] for s in run["sessions"]] == [session.name]
        assert workspace.db.get_session(session.name)["created"]["op"] == run["op"]
        workspace.remove_session(session.name)
        (run, rm) = operation_history(workspace)
        assert run["sessions"] == [] and rm["command"] == "rm"
    files = sorted(p.name for p in (workspace.journal_dir / "completed").rglob("*.jsonl"))
    assert [name.split("~")[0] for name in files] == [run["op"], rm["op"]]


def test_an_operation_ends_with_how_its_block_exited(tmp_path):
    from _canary.app.queries import operation_history

    workspace, _ = make_workspace(tmp_path, "a")
    with pytest.raises(RuntimeError), workspace.operation("rebaseline"):
        raise RuntimeError("no baseline")
    with pytest.raises(SystemExit), workspace.operation("annotate"):
        raise SystemExit(0)
    with pytest.raises(KeyboardInterrupt), workspace.operation("select"):
        raise KeyboardInterrupt
    raised, exited, interrupted = operation_history(workspace)
    assert (raised["returncode"], raised["error"]) == (1, "RuntimeError: no baseline")
    assert (exited["state"], exited["returncode"], exited["error"]) == ("finished", 0, None)
    assert (interrupted["state"], interrupted["error"]) == ("interrupted", "interrupted")
    assert raised["sessions"] == [] and raised["argv"]


def test_an_operation_of_another_workspace_is_its_own(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    first, _ = make_workspace(tmp_path / "a", "a")
    second, _ = make_workspace(tmp_path / "b", "b")
    with first.operation("run"), second.operation("rm"):
        assert current_operation(first.journal_dir) != current_operation(second.journal_dir)
    assert [op["command"] for op in first.db.get_operations()] == ["run"]
    assert [op["command"] for op in second.db.get_operations()] == ["rm"]


def test_a_session_no_operation_prepared_is_listed_on_its_own(tmp_path):
    from _canary.app.queries import operation_history

    workspace, specs = make_workspace(tmp_path, "a")
    with working_dir(tmp_path), canary.config.override():
        runner = Engine(workspace)
        session = runner.execute(runner.prepare(list(specs.values()), only="all"))
    (entry,) = operation_history(workspace)
    assert (entry["op"], entry["state"]) == (None, "finished")
    assert [s["name"] for s in entry["sessions"]] == [session.name]
