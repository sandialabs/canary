# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import argparse
import json
import os
import shutil
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

import canary
from _canary import config as config_mod
from _canary.agent import render_bootstrap_markdown
from _canary.agent import write_agent_bootstrap
from _canary.app import learn as learn_mod
from _canary.app.learn import build_capabilities_tree
from _canary.app.learn import build_skills_tree
from _canary.app.learn import list_capability_paths
from _canary.app.learn import list_skill_paths
from _canary.cli.config import show_config
from _canary.cli.describe import Describe
from _canary.cli.find import Find
from _canary.cli.learn import CAPABILITY_HELP_QUERY
from _canary.cli.learn import SKILL_HELP_QUERY
from _canary.cli.learn import Learn
from _canary.cli.location import Location
from _canary.cli.log import Log
from _canary.cli.query import Query
from _canary.cli.status import Status
from _canary.cli.tree import Tree
from _canary.core import jobjournal
from _canary.engine.engine import Engine
from _canary.persistence.journal_index import JournalIndex
from _canary.testing import CanaryCommand
from _canary.util.filesystem import working_dir
from _canary.util.query_data import list_json_object_paths
from _canary.util.query_data import query_json
from _canary.util.query_data import skill_to_markdown
from _canary.workspace.workspace import Workspace

EXPECTED_CORE_SKILLS = {
    "canary-orientation",
    "canary-test-authoring",
    "canary-dev-testpaths",
    "canary-run-debug",
    "canary-workflows-results",
    "canary-extension-development",
    "canary-development",
}

EXPECTED_CORE_SKILL_PATHS = {f"core.{name}" for name in EXPECTED_CORE_SKILLS}


@pytest.fixture(scope="module")
def setup(tmp_path_factory):
    d = tmp_path_factory.mktemp("canary-command")

    with working_dir(d):
        with open("e.pyt", "w") as fh:
            fh.write(
                """\
import canary
import canary_pyt
canary_pyt.directives.parameterize('a', (1, 2, 3, 4, 5, 6, 7, 8))
def test():
    self = canary.get_instance()
    if self.parameters.a == 2:
        raise canary.TestDiffed()
    elif self.parameters.a == 3:
        raise canary.TestFailed()
    elif self.parameters.a == 4:
        raise canary.TestSkipped()
    elif self.parameters.a == 5:
        raise canary.TestTimedOut()
if __name__ == "__main__":
    test()
"""
            )

        with open("f.pyt", "w") as fh:
            fh.write(
                """\
import canary
import canary_pyt
canary_pyt.directives.parameterize('a', (1, 2))
def test():
    self = canary.get_instance()
    if self.parameters.a == 2:
        raise canary.TestDiffed()
if __name__ == "__main__":
    test()
"""
            )

        with open("g.pyt", "w") as fh:
            fh.write(
                """\
import canary
import canary_pyt
canary_pyt.directives.aggregate()
canary_pyt.directives.parameterize('a', (1, 2))
def test(job):
    pass
if __name__ == "__main__":
    self = canary.get_instance()
    if not isinstance(self, canary.TestMultiInstance):
        test(self)
"""
            )

        with canary.config.override():
            workspace = Workspace.create(d)
            specs = Engine(workspace).collect({str(d): []})
            session = Engine(workspace).run(specs, only="all")

        jobs = workspace.load_jobs()
        f_a1_job = next(job for job in jobs if job.name == "f.a=1")

        ns = SimpleNamespace(
            tmp_path=d,
            workspace=workspace,
            session=session,
            results_path=d / "TestResults",
            f_a1_id=f_a1_job.id,
        )
        yield ns


# -------------------------------------------------------------------------
# Shared helpers
# -------------------------------------------------------------------------


def run_location(
    testspec: str | list[str], *, input=False, log=False, source=False, x=False, output_json=False
) -> int:
    testspecs = [testspec] if isinstance(testspec, str) else testspec
    args = argparse.Namespace(
        show_input=input,
        show_log=log,
        show_source_dir=source,
        show_working_directory=x,
        json=output_json,
        testspec=testspecs,
    )
    return Location().execute(args)


def run_status(
    *, report_chars="dftns", durations=None, sort_by="name", show_all=False, show_failed_only=False
) -> int:
    args = argparse.Namespace(
        durations=durations,
        format_cols="ID,Name,Session,Exit Code,Duration,Status,Details",
        report_chars=report_chars,
        sort_by=sort_by,
        show_all=show_all,
        show_failed_only=show_failed_only,
        specs=[],
    )
    return Status().execute(args)


def run_query(*, jobid=None, session=None, query=".", terse=False, list_keys=False) -> int:
    """Compatibility shim: dispatch to the new Query subcommand structure."""
    if jobid is not None:
        args = argparse.Namespace(
            query_subcmd="job",
            jobid=jobid,
            path=query,
            cache=False,
            all_runs=False,
            clean=False,
            terse=terse,
            list_keys=list_keys,
        )
    else:
        args = argparse.Namespace(
            query_subcmd="session",
            session=session,
            path=query,
            expand_jobs=False,
            digest=False,
            where=None,
            clean=False,
            terse=terse,
            list_keys=list_keys,
            watch=None,
        )
    return Query().execute(args)


def run_learn_capabilities(*, query=".", terse=False, list_keys=False) -> int:
    args = argparse.Namespace(query=query, terse=terse, list_keys=list_keys)
    return Learn().run_capabilities(args)


def run_learn_skills(*, query=".", terse=False, list_keys=False) -> int:
    args = argparse.Namespace(query=query, terse=terse, list_keys=list_keys)
    return Learn().run_skills(args)


def run_query_capabilities_shortcut(*, query=".", terse=False, list_keys=False) -> int:
    args = argparse.Namespace(
        query_subcmd=None,
        capabilities_query=query,
        skills_query=None,
        job_shortcut=None,
        session_shortcut=None,
        clean=False,
        terse=terse,
        list_keys=list_keys,
    )
    return Query().execute(args)


def run_query_skills_shortcut(*, query=".", terse=False, list_keys=False) -> int:
    args = argparse.Namespace(
        query_subcmd=None,
        capabilities_query=None,
        skills_query=query,
        job_shortcut=None,
        session_shortcut=None,
        clean=False,
        terse=terse,
        list_keys=list_keys,
    )
    return Query().execute(args)


class FakeHook:
    def __init__(self, *, capabilities=None, skills=None):
        self._capabilities = list(capabilities or [])
        self._skills = list(skills or [])

    def canary_capabilities(self):
        return list(self._capabilities)

    def canary_skills(self):
        return list(self._skills)


class FakePluginManager:
    def __init__(self, *, capabilities=None, skills=None):
        self.hook = FakeHook(capabilities=capabilities, skills=skills)


def fake_capabilities_payload(namespace: str = "fake"):
    return {
        "schema_version": "2.0.0",
        "namespace": namespace,
        "capabilities": {
            "overview": {
                "summary": f"{namespace} namespace overview",
                "details": {"kind": namespace, "enabled": True},
            },
            "commands": {"run": {"purpose": f"run {namespace} jobs"}},
        },
    }


def fake_skills_payload(namespace: str = "fake"):
    return {
        "schema_version": "2.0.0",
        "namespace": namespace,
        "skills": {
            f"canary-{namespace}-authoring": {
                "name": f"canary-{namespace}-authoring",
                "description": f"Author {namespace} jobs.",
                "body": f"# Authoring {namespace} jobs\n\nUse this skill for {namespace} jobs.\n",
            },
            f"canary-{namespace}-debug": {
                "name": f"canary-{namespace}-debug",
                "description": f"Debug {namespace} jobs.",
                "body": f"# Debugging {namespace} jobs\n\nUse this skill to debug {namespace} jobs.\n",
            },
        },
    }


def install_fake_learn_plugin(monkeypatch, *, capabilities=None, skills=None):
    fake_config = SimpleNamespace(
        pluginmanager=FakePluginManager(capabilities=capabilities, skills=skills)
    )
    monkeypatch.setattr(learn_mod, "config", fake_config)


# -------------------------------------------------------------------------
# Existing command tests
# -------------------------------------------------------------------------


def test_location_0(setup):
    with working_dir(setup.results_path), canary.config.override():
        assert run_location(setup.f_a1_id, input=True) == 0


def test_location_1(setup):
    with working_dir(setup.results_path), canary.config.override():
        assert run_location(setup.f_a1_id, log=True) == 0


def test_location_2(setup):
    with working_dir(setup.results_path), canary.config.override():
        assert run_location(setup.f_a1_id, source=True) == 0


def test_location_3(setup):
    with working_dir(setup.results_path), canary.config.override():
        assert run_location(setup.f_a1_id, x=True) == 0


def test_location_4(setup):
    with working_dir(setup.results_path), canary.config.override():
        assert run_location(setup.f_a1_id) == 0


def test_log(setup, monkeypatch):
    from _canary.cli import log as log_module

    monkeypatch.setattr(log_module, "page_text", lambda text: None)

    with working_dir(setup.results_path), canary.config.override():
        args = argparse.Namespace(
            error=False, workspace_file=None, raw=False, tail=None, testspec=setup.f_a1_id
        )
        assert Log().execute(args) == 0


def test_pager_paging_disabled_env(monkeypatch):
    from _canary.util import pager

    monkeypatch.setenv("CANARY_NO_PAGER", "1")
    assert pager.paging_disabled() is True
    monkeypatch.setenv("CANARY_NO_PAGER", "true")
    assert pager.paging_disabled() is True
    monkeypatch.setenv("CANARY_NO_PAGER", "0")
    assert pager.paging_disabled() is False
    monkeypatch.setenv("CANARY_NO_PAGER", "no")
    assert pager.paging_disabled() is False


def test_pager_paging_disabled_flag(monkeypatch):
    from _canary.util import pager

    monkeypatch.delenv("CANARY_NO_PAGER", raising=False)
    assert pager.paging_disabled(no_pager=True) is True
    assert pager.paging_disabled(no_pager=False) is False
    monkeypatch.setenv("CANARY_NO_PAGER", "0")  # the environment wins
    assert pager.paging_disabled(no_pager=True) is False


def test_pager_should_page_not_a_tty(monkeypatch):
    from _canary.util import pager

    monkeypatch.delenv("CANARY_NO_PAGER", raising=False)
    # In the test harness stdout is not a TTY, so paging is always suppressed.
    assert pager.should_page(10_000) is False
    assert pager.should_page(None) is False


def test_pager_page_writes_when_not_paging(monkeypatch, capsys):
    from _canary.util import pager

    monkeypatch.delenv("CANARY_NO_PAGER", raising=False)
    pager.page("hello world")
    captured = capsys.readouterr()
    assert "hello world" in captured.out


def test_global_no_pager_flag_parses():
    from _canary.cli.argparsing import make_argument_parser

    ap = make_argument_parser()
    assert ap.parse_args(["--no-pager"]).no_pager is True
    with pytest.raises(SystemExit):
        ap.parse_args(["-P"])
    assert ap.parse_args([]).no_pager is None


def test_status(setup):
    with working_dir(setup.results_path), canary.config.override():
        assert run_status() == 0
        assert run_status(report_chars="A") == 0
        assert run_status(report_chars="A", durations=10) == 0
        assert run_status(sort_by="duration") == 0


def test_status_summary_always_printed(setup, capsys):
    """status always prints a summary line even when everything passes."""
    from _canary.cli.status import _build_summary_line
    from _canary.workspace.workspace import Workspace

    with working_dir(setup.results_path), canary.config.override():
        workspace = Workspace.load()
        results = workspace.db.get_results()
        rows = sorted(results.values(), key=lambda r: r["spec_name"])
        summary = _build_summary_line(rows)
        # Summary must mention total job count
        total = len(rows)
        assert str(total) in summary
        # Summary must not be empty
        assert summary.strip()


def test_status_all_flag(setup, capsys):
    """--all flag shows every job regardless of status."""
    with working_dir(setup.results_path), canary.config.override():
        assert run_status(show_all=True) == 0


def test_status_failed_flag(setup, capsys):
    """--failed flag restricts to failures-only rows."""
    with working_dir(setup.results_path), canary.config.override():
        assert run_status(show_failed_only=True) == 0


@pytest.fixture(scope="module")
def pass_and_fail(tmp_path_factory):
    """A workspace with one passing and one failing job."""
    d = tmp_path_factory.mktemp("canary-status")
    (d / "good.pyt").write_text('import sys\nif __name__ == "__main__":\n    sys.exit(0)\n')
    (d / "bad.pyt").write_text('import sys\nif __name__ == "__main__":\n    sys.exit(1)\n')
    with working_dir(d):
        CanaryCommand("run")("-w", ".", check=False)
    return d


@pytest.mark.parametrize(
    "args,names",
    [
        ([], ["bad", "good"]),
        (["-a"], ["bad", "good"]),
        (["--failed"], ["bad"]),
        (["-r", "f"], ["bad"]),
        (["-r", "p"], ["good"]),
    ],
    ids=["small-run", "all", "failed", "r-f", "r-p"],
)
def test_status_json_lists_the_jobs_the_table_would(pass_and_fail, args, names):
    with working_dir(pass_and_fail):
        cp = CanaryCommand("status")("--json", *args, capture_output=True, text=True)
    assert sorted(job["name"] for job in json.loads(cp.stdout)) == names


def test_status_of_a_job_name_shows_its_history_and_of_an_unknown_one_fails(pass_and_fail):
    with working_dir(pass_and_fail):
        cp = CanaryCommand("status")("good", capture_output=True, text=True)
        assert "good" in cp.stdout and "bad" not in cp.stdout
        for unknown in ("nosuch", "%"):
            assert CanaryCommand("status")(unknown, capture_output=True).returncode != 0


def test_status_build_summary_all_pass():
    """_build_summary_line returns green all-pass message when every row passes."""
    from _canary.cli.status import _build_summary_line
    from _canary.core.job import JobPhase
    from _canary.core.job import JobState
    from _canary.core.status import Category
    from _canary.core.status import Outcome
    from _canary.core.status import Status as _Status

    def _make_row(outcome):
        return {
            "status": _Status(category=Category.PASS, outcome=Outcome.SUCCESS, reason="", code=0),
            "state": JobState(phase=JobPhase.DONE),
        }

    rows = [_make_row("SUCCESS") for _ in range(3)]
    summary = _build_summary_line(rows)
    assert "3" in summary
    assert "passed" in summary
    assert "green" in summary


def test_status_build_summary_reports_running():
    """_build_summary_line counts RUNNING jobs distinctly (not as 'not run')."""
    from _canary.cli.status import _build_summary_line
    from _canary.core.job import JobPhase
    from _canary.core.job import JobState
    from _canary.core.status import Category
    from _canary.core.status import Outcome
    from _canary.core.status import Status as _Status

    rows = [
        {
            "status": _Status(category=Category.PASS, outcome=Outcome.SUCCESS, reason="", code=0),
            "state": JobState(phase=JobPhase.DONE),
        },
        # An in-flight job: result unset, phase RUNNING.
        {"status": _Status(), "state": JobState(phase=JobPhase.RUNNING)},
        # A queued/pending job: result unset, phase PENDING -> "not run".
        {"status": _Status(), "state": JobState(phase=JobPhase.PENDING)},
    ]
    summary = _build_summary_line(rows)
    assert "3" in summary
    assert "1 running" in summary
    assert "1 not run" in summary
    assert "1 passed" in summary


def test_status_filter_by_status_running_char():
    """filter_by_status honors the (r)unning report char."""
    from _canary.cli.status import filter_by_status
    from _canary.core.job import JobPhase
    from _canary.core.job import JobState
    from _canary.core.status import Status as _Status

    running = {"status": _Status(), "state": JobState(phase=JobPhase.RUNNING)}
    pending = {"status": _Status(), "state": JobState(phase=JobPhase.PENDING)}
    rows = [running, pending]

    # 'r' keeps only the running job.
    kept = filter_by_status(rows, "r")
    assert kept == [running]

    # 'n' keeps only the pending/not-run job.
    kept = filter_by_status(rows, "n")
    assert kept == [pending]

    # default filter surfaces both.
    kept = filter_by_status(rows, "dftnrs")
    assert running in kept and pending in kept


def test_describe(capsys):
    data_dir = os.path.join(os.path.dirname(__file__), "data")

    with canary.config.override():
        args = argparse.Namespace(on_options=None, testspec=os.path.join(data_dir, "empire.pyt"))
        rc = Describe().execute(args)
        captured = capsys.readouterr()
        assert rc == 0
        assert captured.out

        args = argparse.Namespace(on_options=None, testspec=os.path.join(data_dir, "empire.vvt"))
        rc = Describe().execute(args)
        captured = capsys.readouterr()
        assert rc == 0
        assert captured.out


def test_find():
    from importlib import resources

    examples = str(resources.files("canary").joinpath("examples"))
    root = os.path.dirname(examples)

    with working_dir(root), canary.config.override():
        args = argparse.Namespace(
            scanpaths={examples: []},
            on_options=None,
            keyword_exprs=None,
            parameter_expr=None,
            owners=None,
            regex_filter=None,
            print_paths=False,
            print_files=False,
            print_graph=False,
            print_lock=False,
            print_keywords=False,
        )
        assert Find().execute(args) == 0


def test_config_show():
    args = argparse.Namespace(file_paths=False, format="yaml", section=None)
    assert show_config(args) == 0


def test_analyze(setup):
    # Keep this one as a real command invocation because it specifically
    # tests command-line script-argument behavior after "--".
    #
    # Use --only all because the setup run already produced successful
    # results for the g jobs; the default --only not_pass would exclude them.
    with working_dir(setup.results_path), canary.config.override():
        run = CanaryCommand("run")
        cp = run("--only", "all", "-k", "g", "--", "--stage=analyze")
        assert cp.returncode == 0


def test_runhook_finish_replays_latest_session_jobs_with_only_filter(tmp_path):
    from _canary.app.runhook import RunHookOptions
    from _canary.app.runhook import run_finish_hook

    with working_dir(tmp_path), canary.config.override():
        (tmp_path / "case.pyt").write_text(
            """\
import canary
import canary_pyt
canary_pyt.directives.parameterize('a', (1, 2))
def test():
    self = canary.get_instance()
    if self.parameters.a == 2:
        raise canary.TestFailed()
if __name__ == '__main__':
    test()
"""
        )

        workspace = Workspace.create(tmp_path)
        specs = Engine(workspace).collect({str(tmp_path): []})
        session = Engine(workspace).run(specs, only="all")
        assert session.returncode != 0

        calls: list[tuple[str, str]] = []

        class Recorder:
            @canary.hookimpl
            def canary_runtest_finish(self, case):
                calls.append((case.name, case.status.outcome.name))

        config_mod.pluginmanager.register(Recorder(), name="test.runhook.recorder")
        try:
            count = run_finish_hook(RunHookOptions(only="failed"))
        finally:
            config_mod.pluginmanager.unregister(name="test.runhook.recorder")

    assert count == 0
    assert calls == [("case.a=2", "FAILED")]


def test_runhook_finish_saves_what_the_hook_measured_to_the_database(tmp_path):
    from _canary.app.runhook import RunHookOptions
    from _canary.app.runhook import run_finish_hook

    with working_dir(tmp_path), canary.config.override():
        (tmp_path / "case.pyt").write_text(
            """\
import canary
def test():
    pass
if __name__ == '__main__':
    test()
"""
        )

        workspace = Workspace.create(tmp_path)
        specs = Engine(workspace).collect({str(tmp_path): []})
        session = Engine(workspace).run(specs, only="all")

        class Measure:
            value = 42

            @canary.hookimpl
            def canary_runtest_finish(self, case):
                case.add_measurement("replayed", self.value, replace=True)

        hook = Measure()
        config_mod.pluginmanager.register(hook, name="test.runhook.measure")
        try:
            assert run_finish_hook(RunHookOptions()) == 0
            (row,) = Workspace.load().db.get_results_for_session(session.name)
            assert row["measurements"].data["replayed"] == 42
            hook.value = 43  # a replay replaces what an earlier replay recorded
            jobjournal.close()  # forget what was written, as a new process would
            assert run_finish_hook(RunHookOptions()) == 0
        finally:
            config_mod.pluginmanager.unregister(name="test.runhook.measure")

        (row,) = Workspace.load().db.get_results_for_session(session.name)

    assert row["measurements"].data["replayed"] == 43


def test_runhook_finish_replays_latest_session_for_the_all_tag(tmp_path):
    from _canary.app.pathspec import ALL_TAG
    from _canary.app.pathspec import TagRequest
    from _canary.app.runhook import RunHookOptions
    from _canary.app.runhook import _resolve_hook_jobs

    with working_dir(tmp_path), canary.config.override():
        (tmp_path / "case.pyt").write_text(
            """\
import canary
def test():
    pass
if __name__ == '__main__':
    test()
"""
        )

        workspace = Workspace.create(tmp_path)
        specs = Engine(workspace).collect({str(tmp_path): []})
        Engine(workspace).run(specs, only="all")

        jobs = _resolve_hook_jobs(workspace, TagRequest(value=ALL_TAG), RunHookOptions())

    assert [job.name for job in jobs] == ["case"]


def test_runhook_finish_honors_keyword_filter(tmp_path):
    from _canary.app.runhook import RunHookOptions
    from _canary.app.runhook import run_finish_hook

    with working_dir(tmp_path), canary.config.override():
        (tmp_path / "case_fast.pyt").write_text(
            """\
import canary
import canary_pyt
canary_pyt.directives.keywords('fast')
def test():
    pass
if __name__ == '__main__':
    test()
"""
        )
        (tmp_path / "case_slow.pyt").write_text(
            """\
import canary
import canary_pyt
canary_pyt.directives.keywords('slow')
def test():
    pass
if __name__ == '__main__':
    test()
"""
        )

        workspace = Workspace.create(tmp_path)
        specs = Engine(workspace).collect({str(tmp_path): []})
        Engine(workspace).run(specs, only="all")

        calls: list[str] = []

        class Recorder:
            @canary.hookimpl
            def canary_runtest_finish(self, case):
                calls.append(case.name)

        config_mod.pluginmanager.register(Recorder(), name="test.runhook.keyword")
        try:
            rc = run_finish_hook(RunHookOptions(keywords=["fast"]))
        finally:
            config_mod.pluginmanager.unregister(name="test.runhook.keyword")

    assert rc == 0
    assert calls == ["case_fast"]


def test_runhook_sessionfinish_replays_latest_session(tmp_path):
    from _canary.app.runhook import run_sessionfinish_hook

    with working_dir(tmp_path), canary.config.override():
        (tmp_path / "case.pyt").write_text(
            """\
import canary
def test():
    pass
if __name__ == '__main__':
    test()
"""
        )

        workspace = Workspace.create(tmp_path)
        specs = Engine(workspace).collect({str(tmp_path): []})
        session = Engine(workspace).run(specs, only="all")
        session.add_measurement("persisted", 7)
        session.save()

        calls: list[tuple[str, list[str], int | None]] = []

        class Recorder:
            @canary.hookimpl
            def canary_sessionfinish(self, session):
                calls.append(
                    (
                        session.name,
                        [job.name for job in session.jobs],
                        session.measurements.data.get("persisted"),
                    )
                )
                session.add_measurement("replayed", len(session.jobs))

        config_mod.pluginmanager.register(Recorder(), name="test.runhook.sessionfinish")
        try:
            rc = run_sessionfinish_hook("latest")
        finally:
            config_mod.pluginmanager.unregister(name="test.runhook.sessionfinish")

        saved = session.load_lock_data(session.prefix)

    assert rc == 0
    assert calls == [(session.name, ["case"], 7)]
    assert saved["measurements"] == {"persisted": 7, "replayed": 1}


def test_tree():
    from importlib import resources

    examples = str(resources.files("canary").joinpath("examples"))

    args = argparse.Namespace(a=False, d=False, exclude_results=False, directory=examples)
    assert Tree().execute(args) == 0


# -------------------------------------------------------------------------
# Query command: job/session lock queries only
# -------------------------------------------------------------------------


def test_query_runs_the_builtin_subcommands_last(monkeypatch):
    """The built-in canary_query_execute handles only its own subcommands, so an extension's
    (canary_hpc's ``batches``) reaches its plugin."""
    from _canary.cli import query

    monkeypatch.setattr(query, "_exec_jobs", lambda args: 17)
    assert query.canary_query_execute(argparse.Namespace(query_subcmd="jobs")) == 17
    assert query.canary_query_execute(argparse.Namespace(query_subcmd="batches")) is None
    assert query.canary_query_execute(argparse.Namespace(query_subcmd=None)) is None
    impls = config_mod.pluginmanager.hook.canary_query_execute.get_hookimpls()
    builtin = [impl for impl in impls if impl.function is query.canary_query_execute]
    assert [impl.trylast for impl in builtin] == [True]


def test_query_job_whole_lock_file(setup, capsys):
    with working_dir(setup.results_path), canary.config.override():
        rc = run_query(jobid=setup.f_a1_id)

    captured = capsys.readouterr()
    data = json.loads(captured.out)

    assert rc == 0
    assert data["spec"]["id"] == setup.f_a1_id


def test_query_job_field(setup, capsys):
    with working_dir(setup.results_path), canary.config.override():
        rc = run_query(jobid=setup.f_a1_id, query=".spec.id")

    captured = capsys.readouterr()

    assert rc == 0
    assert json.loads(captured.out) == setup.f_a1_id


def test_query_job_nested_field(setup, capsys):
    with working_dir(setup.results_path), canary.config.override():
        rc = run_query(jobid=setup.f_a1_id, query=".status")

    captured = capsys.readouterr()
    data = json.loads(captured.out)

    assert rc == 0
    assert isinstance(data, dict)
    assert "category" in data
    assert "outcome" in data


def test_query_job_measurements_are_by_name(setup, capsys):
    with working_dir(setup.results_path), canary.config.override():
        assert run_query(jobid=setup.f_a1_id, query=".measurements") == 0
        by_name = json.loads(capsys.readouterr().out)
        assert run_query(jobid=setup.f_a1_id, query="measurements.command_line") == 0
        command_line = json.loads(capsys.readouterr().out)

    assert "data" not in by_name and "__type__" not in by_name
    assert command_line == by_name["command_line"]


def test_query_job_list_keys(setup, capsys):
    with working_dir(setup.results_path), canary.config.override():
        rc = run_query(jobid=setup.f_a1_id, query=".", list_keys=True)

    captured = capsys.readouterr()
    out = captured.out.splitlines()

    assert rc == 0
    assert "spec" in out
    assert "status" in out


def test_query_job_all_runs_returns_list(setup, capsys):
    from _canary.cli.query import _exec_job

    args = argparse.Namespace(
        query_subcmd="job",
        jobid=setup.f_a1_id,
        path=".",
        cache=False,
        all_runs=True,
        clean=False,
        terse=False,
        list_keys=False,
    )
    with working_dir(setup.results_path), canary.config.override():
        rc = _exec_job(args)
    assert rc == 0
    rows = json.loads(capsys.readouterr().out)
    assert isinstance(rows, list)
    assert len(rows) >= 1


def test_query_job_all_runs_has_expected_fields(setup, capsys):
    from _canary.cli.query import _exec_job

    args = argparse.Namespace(
        query_subcmd="job",
        jobid=setup.f_a1_id,
        path=".",
        cache=False,
        all_runs=True,
        clean=False,
        terse=False,
        list_keys=False,
    )
    with working_dir(setup.results_path), canary.config.override():
        _exec_job(args)
    rows = json.loads(capsys.readouterr().out)
    for row in rows:
        assert "id" in row
        assert "name" in row
        assert "session" in row
        assert "exit_code" in row
        assert "status" in row
        assert "timings" in row


def test_query_job_env_returns_dict(setup, capsys):
    """env.json is written by SubprocessLauncher and queryable as 'env'."""
    from _canary.cli.query import _exec_job

    args = argparse.Namespace(
        query_subcmd="job",
        jobid=setup.f_a1_id,
        path="env",
        cache=False,
        all_runs=False,
        clean=False,
        terse=False,
        list_keys=False,
    )
    with working_dir(setup.results_path), canary.config.override():
        rc = _exec_job(args)

    captured = capsys.readouterr()
    assert rc == 0
    data = json.loads(captured.out)
    assert isinstance(data, dict)
    # PATH is always present in a subprocess environment
    assert "PATH" in data


def test_query_job_env_single_key(setup, capsys):
    """env.KEY drills into the env snapshot exactly like measurements.KEY."""
    from _canary.cli.query import _exec_job

    args = argparse.Namespace(
        query_subcmd="job",
        jobid=setup.f_a1_id,
        path="env.PATH",
        cache=False,
        all_runs=False,
        clean=False,
        terse=False,
        list_keys=False,
    )
    with working_dir(setup.results_path), canary.config.override():
        rc = _exec_job(args)

    captured = capsys.readouterr()
    assert rc == 0
    # PATH value is a non-empty string
    value = json.loads(captured.out)
    assert isinstance(value, str)
    assert len(value) > 0


def test_query_session_whole_lock_file(setup, capsys):
    with working_dir(setup.results_path), canary.config.override():
        rc = run_query(session=setup.session.name)

    captured = capsys.readouterr()
    data = json.loads(captured.out)

    assert rc == 0
    assert data["name"] == setup.session.name
    assert setup.f_a1_id in [job["id"] for job in data["jobs"]]


def test_query_session_field(setup, capsys):
    with working_dir(setup.results_path), canary.config.override():
        rc = run_query(session=setup.session.name, query=".name")

    captured = capsys.readouterr()

    assert rc == 0
    assert json.loads(captured.out) == setup.session.name


def test_query_session_list_index(setup, capsys):
    with working_dir(setup.results_path), canary.config.override():
        rc = run_query(session=setup.session.name, query=".jobs[0].id")

    captured = capsys.readouterr()

    assert rc == 0
    assert isinstance(json.loads(captured.out), str)


def test_query_latest_session_whole_lock_file_is_json(setup, capsys):
    with working_dir(setup.results_path), canary.config.override():
        rc = run_query(session="latest")

    captured = capsys.readouterr()
    data = json.loads(captured.out)

    assert rc == 0
    assert "name" in data
    assert "jobs" in data


def _run_query_session_digest(setup, *, where=None):
    args = argparse.Namespace(
        query_subcmd="session",
        session=setup.session.name,
        path=".",
        expand_jobs=False,
        digest=True,
        where=where,
        clean=False,
        terse=False,
        list_keys=False,
        watch=None,
    )
    return Query().execute(args)


def _run_query_session_expand(setup, *, with_fields=None):
    from _canary.cli.query import _exec_session

    args = argparse.Namespace(
        query_subcmd="session",
        session=setup.session.name,
        path=".",
        expand_jobs=True,
        digest=False,
        where=None,
        clean=False,
        terse=False,
        list_keys=False,
        watch=None,
        with_fields=with_fields,
    )
    with working_dir(setup.results_path), canary.config.override():
        return _exec_session(args)


def test_query_session_digest_outputs_one_line_per_job(setup, capsys):
    with working_dir(setup.results_path), canary.config.override():
        rc = _run_query_session_digest(setup)
    assert rc == 0
    lines = [l for l in capsys.readouterr().out.splitlines() if l.strip()]
    # Each line should be "name CATEGORY"
    valid_categories = {"PASS", "FAIL", "ABORTED", "NOTRUN", "NONE"}
    for line in lines:
        parts = line.rsplit(" ", 1)
        assert len(parts) == 2, f"Expected 'name CATEGORY', got {line!r}"
        _name, category = parts
        assert category in valid_categories, f"Unexpected category {category!r}"


def test_query_session_digest_line_count_matches_job_count(setup, capsys):
    with working_dir(setup.results_path), canary.config.override():
        rc = _run_query_session_digest(setup)
    assert rc == 0
    digest_lines = [l for l in capsys.readouterr().out.splitlines() if l.strip()]
    # Should have at least one line per job
    assert len(digest_lines) > 0


def test_query_session_digest_where_filters_jobs(setup, capsys):
    with working_dir(setup.results_path), canary.config.override():
        rc = _run_query_session_digest(setup, where="status.category==PASS")
    assert rc == 0
    lines = [l for l in capsys.readouterr().out.splitlines() if l.strip()]
    for line in lines:
        _, category = line.rsplit(" ", 1)
        assert category == "PASS"


def test_query_session_expand_with_logs_tail(setup, capsys):
    rc = _run_query_session_expand(setup, with_fields=["logs:2"])
    assert rc == 0
    rows = json.loads(capsys.readouterr().out)
    assert len(rows) > 0
    assert "logs" in rows[0]
    assert any("tail" in log for log in rows[0]["logs"])


def test_query_terse_outputs_single_line_json(setup, capsys):
    with working_dir(setup.results_path), canary.config.override():
        rc = run_query(session=setup.session.name, query=".", terse=True)

    captured = capsys.readouterr()
    out = captured.out

    assert rc == 0
    assert out.endswith("\n")
    assert "\n" not in out.rstrip("\n")
    data = json.loads(out)
    assert data["name"] == setup.session.name


def test_query_missing_key_reports_available_keys():
    data = {"alpha": 1, "beta": {"gamma": 2}}

    with pytest.raises(KeyError) as exc:
        query_json(data, ".missing")

    message = str(exc.value)

    assert "No such key" in message
    assert "missing" in message
    assert "alpha" in message
    assert "beta" in message


def test_query_json_existing_dot_semantics_are_preserved():
    data = {"measurements": {"data": {"max_stress": 12.5}}, "items": [{"name": "a"}]}

    assert query_json(data, ".") == data
    assert query_json(data, "measurements") == {"data": {"max_stress": 12.5}}
    assert query_json(data, ".measurements.data.max_stress") == 12.5
    assert query_json(data, ".items[0].name") == "a"


def test_prefixed_measurement_names_resolve_in_cli_and_route_paths():
    from _canary.app.queries import lookup

    data = {"measurements": {"myproject.loss": 0.5, "mymod.stats": {"max": 3}}}
    assert query_json(data, 'measurements."myproject.loss"') == 0.5
    assert query_json(data, '.measurements."mymod.stats".max') == 3
    assert lookup(data, "measurements/myproject.loss") == 0.5
    assert lookup(data, "measurements/mymod.stats/max") == 3


def test_query_json_supports_quoted_keys():
    data = {"a.b": {"key with spaces": [{"x": 1}], 'q"t': 2}}

    assert query_json(data, '["a.b"]["key with spaces"][0].x') == 1
    assert query_json(data, '"a.b"."key with spaces"[0].x') == 1
    assert query_json(data, ".'a.b'.[\"key with spaces\"][0].x") == 1
    assert query_json(data, '."a.b"."q\\"t"') == 2
    with pytest.raises(ValueError, match="Unclosed"):
        query_json(data, '."a.b')


def test_query_paths_quote_dotted_keys_jq_style():
    data = {"measurements": {"myplugin.stats": {"max": 3}, "plain": {"x": 1}}}

    paths = list_json_object_paths(data, "measurements")
    assert paths == ['measurements."myplugin.stats"', "measurements.plain"]
    assert query_json(data, paths[0]) == {"max": 3}


def test_where_resolves_quoted_measurement_names():
    from _canary.app.query_helpers import parse_where

    entry = {"measurements": {"myplugin.loss": 0.5}, "status": {"outcome": "FAILED"}}
    assert parse_where('measurements."myplugin.loss"<0.6')(entry)
    assert not parse_where('measurements."myplugin.loss">=0.6')(entry)
    assert parse_where("status.outcome==failed")(entry)


# -------------------------------------------------------------------------
# Learn command: core capabilities
# -------------------------------------------------------------------------


def test_build_capabilities_tree_contains_core_keys():
    data = build_capabilities_tree()

    assert isinstance(data, dict)
    assert "core" in data
    assert "overview" in data["core"]
    assert "hooks" in data["core"]
    assert "query" in data["core"]


def test_learn_capability_root_command(capsys):
    rc = run_learn_capabilities(query=".")

    assert rc == 0
    out = json.loads(capsys.readouterr().out)

    assert "core" in out
    assert "overview" in out["core"]
    assert "hooks" in out["core"]
    assert "query" in out["core"]


def test_learn_capability_overview_command(capsys):
    rc = run_learn_capabilities(query="core.overview")

    assert rc == 0
    out = json.loads(capsys.readouterr().out)

    assert "what_is_canary" in out
    assert "major_concepts" in out


def test_learn_capability_nested_command(capsys):
    rc = run_learn_capabilities(query="core.hooks.post")

    assert rc == 0
    out = json.loads(capsys.readouterr().out)

    assert "canary_runtest_finish" in out


def test_learn_capability_missing_key_reports_available_keys():
    data = build_capabilities_tree()

    with pytest.raises(KeyError) as exc:
        query_json(data, "core.does_not_exist")

    message = str(exc.value)
    assert "does_not_exist" in message
    assert "Available keys" in message
    assert "overview" in message


def test_learn_capability_list_root(capsys):
    rc = run_learn_capabilities(query=".", list_keys=True)

    assert rc == 0
    out = capsys.readouterr().out.splitlines()

    assert "core" in out


def test_learn_capability_list_core(capsys):
    rc = run_learn_capabilities(query="core", list_keys=True)

    assert rc == 0
    out = capsys.readouterr().out.splitlines()

    assert "core.commands" in out


def test_learn_capability_no_query_prints_help(capsys):
    rc = run_learn_capabilities(query=CAPABILITY_HELP_QUERY)

    assert rc == 0
    out = capsys.readouterr().out

    assert "Canary capability queries" in out
    assert "canary learn capabilities QUERY" in out
    assert "core" in out


def test_learn_capability_no_query_with_list_lists_root(capsys):
    rc = run_learn_capabilities(query=CAPABILITY_HELP_QUERY, list_keys=True)

    assert rc == 0
    out = capsys.readouterr().out.splitlines()

    assert "core" in out


def test_query_capability_shortcut_command(capsys):
    rc = run_query_capabilities_shortcut(query="core.overview")

    assert rc == 0
    out = json.loads(capsys.readouterr().out)

    assert "what_is_canary" in out
    assert "major_concepts" in out


def test_query_capability_shortcut_defaults_to_core_namespace(capsys):
    rc = run_query_capabilities_shortcut(query="overview")

    assert rc == 0
    out = json.loads(capsys.readouterr().out)

    assert "what_is_canary" in out
    assert "major_concepts" in out


def test_query_capability_shortcut_list_root(capsys):
    rc = run_query_capabilities_shortcut(query=".", list_keys=True)

    assert rc == 0
    out = capsys.readouterr().out.splitlines()

    assert "core" in out


def test_query_capability_shortcut_ext_alias_lists_extensions(monkeypatch, capsys):
    install_fake_learn_plugin(monkeypatch, capabilities=[fake_capabilities_payload("fake")])

    rc = run_query_capabilities_shortcut(query="ext", list_keys=True)

    assert rc == 0
    out = capsys.readouterr().out.splitlines()

    assert "fake" in out
    assert "core" not in out


# -------------------------------------------------------------------------
# Learn command: extension capabilities
# -------------------------------------------------------------------------


def test_plugin_capabilities_are_aggregated_under_ext(monkeypatch):
    install_fake_learn_plugin(monkeypatch, capabilities=[fake_capabilities_payload("fake")])

    data = build_capabilities_tree()

    assert "fake" in data
    assert data["fake"]["overview"]["summary"] == "fake namespace overview"


def test_learn_plugin_capability_command(monkeypatch, capsys):
    install_fake_learn_plugin(monkeypatch, capabilities=[fake_capabilities_payload("fake")])

    rc = run_learn_capabilities(query="fake.overview")

    assert rc == 0
    out = json.loads(capsys.readouterr().out)

    assert out["summary"] == "fake namespace overview"
    assert out["details"]["kind"] == "fake"


def test_learn_plugin_capability_nested_field(monkeypatch, capsys):
    install_fake_learn_plugin(monkeypatch, capabilities=[fake_capabilities_payload("fake")])

    rc = run_learn_capabilities(query="fake.overview.details.kind")

    assert rc == 0
    out = json.loads(capsys.readouterr().out)

    assert out == "fake"


def test_learn_plugin_capability_list_ext(monkeypatch, capsys):
    install_fake_learn_plugin(
        monkeypatch,
        capabilities=[fake_capabilities_payload("alpha"), fake_capabilities_payload("beta")],
    )

    rc = run_learn_capabilities(query=".", list_keys=True)

    assert rc == 0
    out = capsys.readouterr().out.splitlines()

    assert "alpha" in out
    assert "beta" in out


def test_learn_plugin_capability_list_extension(monkeypatch, capsys):
    install_fake_learn_plugin(monkeypatch, capabilities=[fake_capabilities_payload("fake")])

    rc = run_learn_capabilities(query="fake", list_keys=True)

    assert rc == 0
    out = capsys.readouterr().out.splitlines()

    assert "fake.overview" in out
    assert "fake.commands" in out


def test_duplicate_plugin_capability_namespace_raises(monkeypatch):
    install_fake_learn_plugin(
        monkeypatch,
        capabilities=[fake_capabilities_payload("fake"), fake_capabilities_payload("fake")],
    )

    with pytest.raises(ValueError) as exc:
        build_capabilities_tree()

    assert "Duplicate Canary capabilities namespace: fake" in str(exc.value)


def test_list_capability_paths_lists_only_child_objects(monkeypatch):
    install_fake_learn_plugin(monkeypatch, capabilities=[fake_capabilities_payload("fake")])

    data = build_capabilities_tree()
    paths = list_capability_paths(data, "fake.overview")

    assert "fake.overview.details" in paths
    assert "fake.overview.summary" not in paths


# -------------------------------------------------------------------------
# Learn command: core skills
# -------------------------------------------------------------------------


def test_build_skills_tree_contains_core_skills():
    data = build_skills_tree()

    assert isinstance(data, dict)
    assert "core" in data
    assert EXPECTED_CORE_SKILLS <= set(data["core"])


def test_each_core_skill_has_expected_shape():
    data = build_skills_tree()

    for name in EXPECTED_CORE_SKILLS:
        skill = query_json(data, f"core.{name}")

        assert isinstance(skill, dict)
        assert skill["name"] == name
        assert isinstance(skill["description"], str)
        assert skill["description"]
        assert isinstance(skill["body"], str)
        assert "canary" in skill["body"]


def test_learn_specific_skill_command(capsys):
    rc = run_learn_skills(query="core.canary-run-debug")

    assert rc == 0
    out = json.loads(capsys.readouterr().out)

    assert out["name"] == "canary-run-debug"
    assert "# Canary run and debug" in out["body"]


def test_learn_specific_skill_field_with_full_skill_query(capsys):
    rc = run_learn_skills(query="core.canary-run-debug.description")

    assert rc == 0
    out = json.loads(capsys.readouterr().out)

    assert "running Canary jobs" in out
    assert "debug" in out.lower()


def test_learn_unknown_skill_raises_clear_error():
    data = build_skills_tree()

    with pytest.raises(KeyError) as exc:
        query_json(data, "core.does-not-exist")

    message = str(exc.value)
    assert "does-not-exist" in message
    assert "Available keys" in message
    assert "canary-orientation" in message


def test_learn_skill_root_command(capsys):
    rc = run_learn_skills(query=".")

    assert rc == 0
    out = json.loads(capsys.readouterr().out)

    assert "core" in out
    assert EXPECTED_CORE_SKILLS <= set(out["core"])


def test_learn_skill_list_root(capsys):
    rc = run_learn_skills(query=".", list_keys=True)

    assert rc == 0
    out = capsys.readouterr().out.splitlines()

    assert EXPECTED_CORE_SKILL_PATHS <= set(out)


def test_learn_skill_no_query_prints_help(capsys):
    rc = run_learn_skills(query=SKILL_HELP_QUERY)

    assert rc == 0
    out = capsys.readouterr().out

    assert "Canary skill queries" in out
    assert "canary learn skills QUERY" in out
    assert "Available skills" in out
    assert "core.canary-orientation" in out


def test_learn_skill_no_query_with_list_lists_root(capsys):
    rc = run_learn_skills(query=SKILL_HELP_QUERY, list_keys=True)

    assert rc == 0
    out = capsys.readouterr().out.splitlines()

    assert EXPECTED_CORE_SKILL_PATHS <= set(out)


def test_learn_skill_terse_prints_compact_json(capsys):
    rc = run_learn_skills(query="core.canary-run-debug.name", terse=True)

    assert rc == 0

    output = capsys.readouterr().out
    assert output == '"canary-run-debug"\n'


def test_query_skills_shortcut_command(capsys):
    rc = run_query_skills_shortcut(query="core.canary-run-debug")

    assert rc == 0
    out = json.loads(capsys.readouterr().out)

    assert out["name"] == "canary-run-debug"
    assert "# Canary run and debug" in out["body"]


def test_query_skills_shortcut_defaults_to_core_namespace(capsys):
    rc = run_query_skills_shortcut(query="canary-run-debug")

    assert rc == 0
    out = json.loads(capsys.readouterr().out)

    assert out["name"] == "canary-run-debug"


# -------------------------------------------------------------------------
# Learn command: extension skills
# -------------------------------------------------------------------------


def test_plugin_skills_are_aggregated_under_namespace(monkeypatch):
    install_fake_learn_plugin(monkeypatch, skills=[fake_skills_payload("fake")])

    data = build_skills_tree()

    assert "fake" in data
    assert "canary-fake-authoring" in data["fake"]


def test_learn_plugin_skill_command(monkeypatch, capsys):
    install_fake_learn_plugin(monkeypatch, skills=[fake_skills_payload("fake")])

    rc = run_learn_skills(query="fake.canary-fake-authoring")

    assert rc == 0
    out = json.loads(capsys.readouterr().out)

    assert out["name"] == "canary-fake-authoring"
    assert "# Authoring fake jobs" in out["body"]


def test_learn_plugin_skill_field(monkeypatch, capsys):
    install_fake_learn_plugin(monkeypatch, skills=[fake_skills_payload("fake")])

    rc = run_learn_skills(query="fake.canary-fake-debug.description")

    assert rc == 0
    out = json.loads(capsys.readouterr().out)

    assert out == "Debug fake jobs."


def test_learn_plugin_skill_list_extension(monkeypatch, capsys):
    install_fake_learn_plugin(monkeypatch, skills=[fake_skills_payload("fake")])

    rc = run_learn_skills(query="fake", list_keys=True)

    assert rc == 0
    out = capsys.readouterr().out.splitlines()

    assert "fake.canary-fake-authoring" in out
    assert "fake.canary-fake-debug" in out


def test_duplicate_plugin_skill_namespace_raises(monkeypatch):
    install_fake_learn_plugin(
        monkeypatch, skills=[fake_skills_payload("fake"), fake_skills_payload("fake")]
    )

    with pytest.raises(ValueError) as exc:
        build_skills_tree()

    assert "Duplicate Canary skills namespace: fake" in str(exc.value)


def test_list_skill_paths_lists_terminal_skills(monkeypatch):
    install_fake_learn_plugin(monkeypatch, skills=[fake_skills_payload("fake")])

    data = build_skills_tree()
    paths = list_skill_paths(data, "fake")

    assert paths == ["fake.canary-fake-authoring", "fake.canary-fake-debug"]


# -------------------------------------------------------------------------
# Agent bootstrap
# -------------------------------------------------------------------------


def test_skill_to_markdown_emits_frontmatter_and_body():
    data = build_skills_tree()
    skill = query_json(data, "core.canary-workflows-results")

    markdown = skill_to_markdown(skill)

    assert markdown.startswith("---\n")
    assert "\n---\n\n# Canary workflows and result analysis" in markdown
    assert "canary" in markdown
    assert markdown.endswith("\n")

    frontmatter_text = markdown.split("---", 2)[1]
    frontmatter = yaml.safe_load(frontmatter_text)

    assert frontmatter["name"] == "canary-workflows-results"
    assert frontmatter["description"] == skill["description"]


def test_agent_bootstrap_generic_writes_bootstrap_index_and_skills(tmp_path):
    with working_dir(tmp_path):
        write_agent_bootstrap("generic")
        installed_skill_paths = list_skill_paths(build_skills_tree(), ".")

        root = tmp_path / ".agent" / "canary"
        assert (root / "BOOTSTRAP.md").is_file()
        assert (root / "INDEX.md").is_file()

        bootstrap = (root / "BOOTSTRAP.md").read_text(encoding="utf-8")
        assert "This repository uses Canary as its workflow and execution layer." in bootstrap
        assert "canary learn capabilities . --list" in bootstrap
        assert "canary query -c TOPIC" in bootstrap
        assert "Query-First Rule" in bootstrap
        assert "Do not query the workspace SQLite database directly" in bootstrap

        for query in installed_skill_paths:
            name = query.split(".", 1)[1]
            path = root / "skills" / f"{name}.md"
            assert path.is_file()
            text = path.read_text(encoding="utf-8")
            assert text.startswith("---\n")


def test_agent_bootstrap_generic_brief_writes_only_bootstrap(tmp_path):
    with working_dir(tmp_path):
        write_agent_bootstrap("generic", brief=True)

        root = tmp_path / ".agent" / "canary"
        assert (root / "BOOTSTRAP.md").is_file()
        assert not (root / "INDEX.md").exists()
        assert not (root / "skills").exists()


def test_agent_bootstrap_opencode_writes_skill_layout(tmp_path):
    with working_dir(tmp_path):
        write_agent_bootstrap("opencode")
        installed_skill_paths = list_skill_paths(build_skills_tree(), ".")

        agent_root = tmp_path / ".agent" / "canary"
        assert (agent_root / "BOOTSTRAP.md").is_file()
        assert (agent_root / "INDEX.md").is_file()

        root = tmp_path / ".opencode" / "skills"
        for query in installed_skill_paths:
            name = query.split(".", 1)[1]
            path = root / name / "SKILL.md"
            assert path.is_file()
            text = path.read_text(encoding="utf-8")
            assert text.startswith("---\n")
            assert f"name: {name}" in text


def test_agent_bootstrap_opencode_brief_writes_generic_bootstrap_only(tmp_path):
    with working_dir(tmp_path):
        write_agent_bootstrap("opencode", brief=True)

        root = tmp_path / ".agent" / "canary"
        assert (root / "BOOTSTRAP.md").is_file()
        assert not (tmp_path / ".opencode").exists()


def test_agent_bootstrap_claude_writes_claude_md_and_skill_layout(tmp_path):
    with working_dir(tmp_path):
        write_agent_bootstrap("claude")
        installed_skill_paths = list_skill_paths(build_skills_tree(), ".")

        claude_md = tmp_path / "CLAUDE.md"
        assert claude_md.is_file()
        guidance = claude_md.read_text(encoding="utf-8")
        assert "# Canary Guidance for Claude Code" in guidance
        assert "canary query -c TOPIC" in guidance
        assert "<!-- BEGIN CANARY GUIDANCE -->" in guidance
        assert "<!-- END CANARY GUIDANCE -->" in guidance

        root = tmp_path / ".claude" / "skills"
        for query in installed_skill_paths:
            name = query.split(".", 1)[1]
            path = root / name / "SKILL.md"
            assert path.is_file()
            text = path.read_text(encoding="utf-8")
            assert text.startswith("---\n")
            assert f"name: {name}" in text


def test_agent_bootstrap_claude_brief_writes_only_claude_md(tmp_path):
    with working_dir(tmp_path):
        write_agent_bootstrap("claude", brief=True)

        assert (tmp_path / "CLAUDE.md").is_file()
        assert not (tmp_path / ".claude").exists()


def test_agent_bootstrap_claude_refuses_existing_claude_md(tmp_path):
    with working_dir(tmp_path):
        path = tmp_path / "CLAUDE.md"
        path.write_text("existing\n", encoding="utf-8")

        with pytest.raises(FileExistsError) as exc:
            write_agent_bootstrap("claude")

        assert "CLAUDE.md exists" in str(exc.value)
        assert "--force" in str(exc.value)
        assert "--append" in str(exc.value)
        assert path.read_text(encoding="utf-8") == "existing\n"


def test_agent_bootstrap_claude_force_overwrites_existing_claude_md(tmp_path):
    with working_dir(tmp_path):
        path = tmp_path / "CLAUDE.md"
        path.write_text("existing\n", encoding="utf-8")

        write_agent_bootstrap("claude", force=True, brief=True)

        text = path.read_text(encoding="utf-8")
        assert not text.startswith("existing\n")
        assert "# Canary Guidance for Claude Code" in text


def test_agent_bootstrap_claude_append_adds_guidance_to_existing_claude_md(tmp_path):
    with working_dir(tmp_path):
        path = tmp_path / "CLAUDE.md"
        path.write_text("# Existing guidance\n\nKeep this.\n", encoding="utf-8")

        write_agent_bootstrap("claude", append=True)

        text = path.read_text(encoding="utf-8")
        assert text.startswith("# Existing guidance\n\nKeep this.\n")
        assert text.count("<!-- BEGIN CANARY GUIDANCE -->") == 1
        assert "# Canary Guidance for Claude Code" in text
        assert (tmp_path / ".claude" / "skills" / "canary-orientation" / "SKILL.md").is_file()


def test_agent_bootstrap_claude_append_refreshes_existing_guidance_block(tmp_path):
    with working_dir(tmp_path):
        path = tmp_path / "CLAUDE.md"
        path.write_text(
            "# Existing guidance\n\n"
            "<!-- BEGIN CANARY GUIDANCE -->\nold\n<!-- END CANARY GUIDANCE -->\n"
            "after\n",
            encoding="utf-8",
        )

        write_agent_bootstrap("claude", append=True, brief=True)

        text = path.read_text(encoding="utf-8")
        assert text.startswith("# Existing guidance\n\n")
        assert text.endswith("after\n")
        assert text.count("<!-- BEGIN CANARY GUIDANCE -->") == 1
        assert "old" not in text
        assert "# Canary Guidance for Claude Code" in text


def test_agent_bootstrap_rerun_refreshes_existing_managed_files(tmp_path):
    with working_dir(tmp_path):
        write_agent_bootstrap("generic")

        path = tmp_path / ".agent" / "canary" / "BOOTSTRAP.md"
        original = path.read_text(encoding="utf-8")
        path.write_text(original + "\nlocal drift\n", encoding="utf-8")

        write_agent_bootstrap("generic")

        text = path.read_text(encoding="utf-8")
        assert text == render_bootstrap_markdown()


def test_agent_bootstrap_refreshes_legacy_opencode_skill_file(tmp_path):
    with working_dir(tmp_path):
        path = tmp_path / ".opencode" / "skills" / "canary-orientation" / "SKILL.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            "---\nname: canary-orientation\ndescription: old\n---\n\nold body\n", encoding="utf-8"
        )

        write_agent_bootstrap("opencode")

        text = path.read_text(encoding="utf-8")
        assert "# Canary orientation for coding agents" in text


def test_agent_bootstrap_fails_on_existing_unmanaged_file(tmp_path):
    with working_dir(tmp_path):
        path = tmp_path / ".agent" / "canary" / "BOOTSTRAP.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("existing\n", encoding="utf-8")

        with pytest.raises(FileExistsError) as exc:
            write_agent_bootstrap("generic")

        assert "would overwrite existing files" in str(exc.value)
        assert "Re-run with --force" in str(exc.value)


def test_agent_bootstrap_force_overwrites_existing_file(tmp_path):
    with working_dir(tmp_path):
        path = tmp_path / ".agent" / "canary" / "BOOTSTRAP.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("existing\n", encoding="utf-8")

        write_agent_bootstrap("generic", force=True)

        text = path.read_text(encoding="utf-8")
        assert "# Canary Agent Bootstrap" in text


# -------------------------------------------------------------------------
# Rebaseline command
# -------------------------------------------------------------------------


def find_lockfiles_followlinks(path: Path) -> list[Path]:
    import os

    lockfiles: list[Path] = []
    for root, dirs, files in os.walk(path, followlinks=True):
        if "testcase.lock" in files:
            lockfiles.append(Path(root) / "testcase.lock")
    return lockfiles


def test_rebaseline_from_directory(tmpdir):

    def check_success(cp):
        assert cp.returncode == 0, (
            f"command failed with returncode={cp.returncode}\n"
            f"stdout:\n{getattr(cp, 'stdout', '')}\n"
            f"stderr:\n{getattr(cp, 'stderr', '')}\n"
        )

    with working_dir(tmpdir.strpath, create=True):
        Path("test_rebaseline.pyt").write_text(
            "\n".join(
                [
                    "import pathlib",
                    "import canary",
                    "import canary_pyt",
                    "",
                    "canary_pyt.directives.baseline(src='actual.txt', dst='expected.txt')",
                    "",
                    "pathlib.Path('actual.txt').write_text('original\\n')",
                    "",
                ]
            )
        )
        Path("expected.txt").write_text("old baseline\n")

        cp = CanaryCommand("init")(".")
        check_success(cp)

        cp = CanaryCommand("run")("-w", ".")
        check_success(cp)

        lockfiles = find_lockfiles_followlinks(Path("TestResults"))
        assert len(lockfiles) == 1

        result_dir = lockfiles[0].parent
        actual = result_dir / "actual.txt"
        assert actual.exists()
        actual.write_text("new baseline\n")

        cp = CanaryCommand("rebaseline")("TestResults")
        check_success(cp)

        assert Path("expected.txt").read_text() == "new baseline\n"


def test_rebaseline_multiple_job_ids(tmp_path):
    """``canary rebaseline ID1 ID2`` rebaselines exactly the named jobs."""
    from _canary.workspace.workspace import Workspace

    pyt = "\n".join(
        [
            "import pathlib",
            "import canary_pyt",
            "canary_pyt.directives.baseline(src='actual.txt', dst='{name}.gold')",
            "pathlib.Path('actual.txt').write_text('original\\n')",
            "",
        ]
    )
    names = ("alpha", "beta", "gamma")
    with working_dir(tmp_path, create=True):
        for name in names:
            Path(f"{name}.pyt").write_text(pyt.format(name=name))
            Path(f"{name}.gold").write_text("old\n")

        cp = CanaryCommand("run")("-w", ".", capture_output=True, text=True)
        assert cp.returncode == 0, cp.stdout + cp.stderr

        jobs = {job.name: job for job in Workspace.load().load_jobs()}
        assert set(jobs) == set(names)
        for name in names:
            jobs[name].workspace.joinpath("actual.txt").write_text(f"new {name}\n")

        # Mix a full id and a name; repeat one to check it is rebaselined once.
        targets = [jobs["alpha"].id, "gamma", jobs["alpha"].id]
        cp = CanaryCommand("rebaseline")(*targets, capture_output=True, text=True)
        assert cp.returncode == 0, cp.stdout + cp.stderr
        assert "Rebaselined 2 job(s)" in cp.stdout + cp.stderr

        assert Path("alpha.gold").read_text() == "new alpha\n"
        assert Path("beta.gold").read_text() == "old\n"
        assert Path("gamma.gold").read_text() == "new gamma\n"

        # An unresolvable id aborts before any baseline is touched.
        jobs["beta"].workspace.joinpath("actual.txt").write_text("newer beta\n")
        cp = CanaryCommand("rebaseline")(
            jobs["beta"].id, "no-such-job", capture_output=True, text=True
        )
        assert cp.returncode != 0
        assert Path("beta.gold").read_text() == "old\n"


def test_run_permissive_masks_invalid_import_file(tmp_path):
    with working_dir(tmp_path, create=True):
        Path("bad_import.pyt").write_text("import does_not_exist\n")

        cp = CanaryCommand("init")(".", capture_output=True, text=True)
        assert cp.returncode == 0, cp.stdout + cp.stderr

        cp = CanaryCommand("run")(
            "-w", "-P", "permissive", "--empty-ok", ".", capture_output=True, text=True
        )
        assert cp.returncode == 0, cp.stdout + cp.stderr
        output = cp.stdout + cp.stderr
        assert "Excluded" in output
        assert "Failed to parse test from" in output
        assert "does_not_exist" in output


# ---------------------------------------------------------------------------
# canary query batch / batches tests
# ---------------------------------------------------------------------------


def _write_basic_tests(n: int = 4) -> None:
    """Write n minimal .pyt test files into the current directory."""
    for i in range(n):
        Path(f"bt_{i}.pyt").write_text(
            "import sys\ndef test():\n    pass\nif __name__ == '__main__':\n    sys.exit(test())\n"
        )


@pytest.fixture(scope="module")
def batch_setup(tmp_path_factory):
    """Run a small HPC batch (shell backend, 2 batches) and yield workspace info."""

    import _canary.config as cfg
    from _canary.util.filesystem import working_dir
    from _canary.workspace.workspace import Workspace
    from canary_hpc.conductor import CanaryHPCConductor

    d = tmp_path_factory.mktemp("query-batch")
    with working_dir(d):
        _write_basic_tests(4)
        with cfg.override():
            cfg.options.hpc_backend = "shell"
            spec = {"count": 2, "duration": None, "layout": "flat", "nodes": "any"}
            cfg.options.hpc_batchspec = spec
            conductor = CanaryHPCConductor(backend="shell")
            cfg.pluginmanager.register(conductor, "canary_hpc_batch_setup")
            workspace = Workspace.create(d, force=True)
            specs = Engine(workspace).create_selection("default", {str(d): []})
            Engine(workspace).run(specs)

    # The batches are jobs of the session that ran them
    from canary_hpc import find_batch_dirs

    batch_dirs = find_batch_dirs(d / ".canary" / "sessions", "")
    assert len(batch_dirs) == 2, f"Expected 2 batch dirs, got {len(batch_dirs)}: {batch_dirs}"
    session_dirs = [batch_dirs[0].parent]
    session_name = session_dirs[0].name

    yield SimpleNamespace(
        root=d,
        workspace_dir=d / ".canary",
        session_name=session_name,
        session_dir=session_dirs[0],
        batch_dirs=batch_dirs,
        batch_id=batch_dirs[0].name,  # 7-char prefix
    )


def _run_query_batch(
    batch_id, *, session=None, path=".", clean=False, terse=False, list_keys=False
):
    from canary_hpc import _exec_query_batch

    args = argparse.Namespace(
        query_subcmd="batch",
        batchid=batch_id,
        path=path,
        session=session,
        clean=clean,
        terse=terse,
        list_keys=list_keys,
    )
    return _exec_query_batch(args)


def _run_query_batches(*, session="latest", where=None, terse=False, progress=False):
    from canary_hpc import _exec_query_batches

    args = argparse.Namespace(
        query_subcmd="batches", session=session, where=where, terse=terse, progress=progress
    )
    return _exec_query_batches(args)


def test_query_batch_returns_lock_file_as_json(batch_setup, capsys):
    with working_dir(batch_setup.root):
        rc = _run_query_batch(batch_setup.batch_id)
    assert rc == 0
    out = capsys.readouterr().out
    data = json.loads(out)
    assert "id" in data
    assert "jobs" in data
    assert "status" in data
    assert "timekeeper" in data
    assert "estimated_runtime" in data


def test_query_batch_path_expression(batch_setup, capsys):
    with working_dir(batch_setup.root):
        rc = _run_query_batch(batch_setup.batch_id, path=".status")
    assert rc == 0
    out = capsys.readouterr().out
    data = json.loads(out)
    # status has category, outcome, reason keys
    assert "category" in data or "outcome" in data or "code" in data


def test_query_batch_list_keys(batch_setup, capsys):
    with working_dir(batch_setup.root):
        rc = _run_query_batch(batch_setup.batch_id, list_keys=True)
    assert rc == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert any("status" in line for line in lines)
    assert any("timekeeper" in line for line in lines)


def test_query_batch_terse_outputs_single_line(batch_setup, capsys):
    with working_dir(batch_setup.root):
        rc = _run_query_batch(batch_setup.batch_id, terse=True)
    assert rc == 0
    lines = [ln for ln in capsys.readouterr().out.strip().splitlines() if ln.strip()]
    assert len(lines) == 1


def test_query_batch_with_explicit_session(batch_setup, capsys):
    with working_dir(batch_setup.root):
        rc = _run_query_batch(batch_setup.batch_id, session=batch_setup.session_name)
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert "id" in data


def test_query_batches_returns_list(batch_setup, capsys):
    with working_dir(batch_setup.root):
        rc = _run_query_batches(session=batch_setup.session_name)
    assert rc == 0
    out = capsys.readouterr().out
    rows = json.loads(out)
    assert isinstance(rows, list)
    assert len(rows) == 2


def test_query_batches_has_expected_fields(batch_setup, capsys):
    with working_dir(batch_setup.root):
        rc = _run_query_batches(session=batch_setup.session_name)
    assert rc == 0
    rows = json.loads(capsys.readouterr().out)
    for row in rows:
        assert "id" in row
        assert "id_prefix" in row
        assert "job_count" in row
        assert "status" in row
        assert "timings" in row
        assert "estimated_runtime" in row


def test_query_batches_sorted_by_job_count_descending(batch_setup, capsys):
    with working_dir(batch_setup.root):
        rc = _run_query_batches(session=batch_setup.session_name)
    assert rc == 0
    rows = json.loads(capsys.readouterr().out)
    counts = [r["job_count"] for r in rows]
    assert counts == sorted(counts, reverse=True)


def test_query_batches_where_filter(batch_setup, capsys):
    with working_dir(batch_setup.root):
        rc = _run_query_batches(session=batch_setup.session_name, where="status.category==PASS")
    assert rc == 0
    rows = json.loads(capsys.readouterr().out)
    assert isinstance(rows, list)
    # All returned rows should have category==PASS
    for row in rows:
        assert row["status"]["category"] == "PASS"


def test_query_batches_via_query_command(batch_setup, capsys):
    """Test the full dispatch path: Query().execute() -> canary_query_execute hook."""
    with working_dir(batch_setup.root):
        args = argparse.Namespace(
            query_subcmd="batches",
            session=batch_setup.session_name,
            where=None,
            terse=False,
            progress=False,
        )
        rc = Query().execute(args)
    assert rc == 0
    rows = json.loads(capsys.readouterr().out)
    assert len(rows) == 2


def test_query_batch_via_query_command(batch_setup, capsys):
    """Test the full dispatch path: Query().execute() -> canary_query_execute hook."""
    with working_dir(batch_setup.root):
        args = argparse.Namespace(
            query_subcmd="batch",
            batchid=batch_setup.batch_id,
            path=".",
            session=batch_setup.session_name,
            clean=False,
            terse=False,
            list_keys=False,
        )
        rc = Query().execute(args)
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert "id" in data


# -------------------------------------------------------------------------
# _parse_where unit tests — numeric comparisons on timings.* fields
# -------------------------------------------------------------------------


def test_parse_where_string_equality():
    from _canary.app.query_helpers import parse_where as _parse_where

    pred = _parse_where("status.category==PASS")
    assert pred({"status": {"category": "PASS"}}) is True
    assert pred({"status": {"category": "FAIL"}}) is False


def test_parse_where_string_inequality():
    from _canary.app.query_helpers import parse_where as _parse_where

    pred = _parse_where("status.outcome!=FAILED")
    assert pred({"status": {"outcome": "SUCCESS"}}) is True
    assert pred({"status": {"outcome": "FAILED"}}) is False


def test_parse_where_numeric_greater_than():
    from _canary.app.query_helpers import parse_where as _parse_where

    pred = _parse_where("timings.queue_wait>3600")
    assert pred({"timings": {"queue_wait": 5348.0}}) is True
    assert pred({"timings": {"queue_wait": 1262.0}}) is False
    assert pred({"timings": {"queue_wait": 3600.0}}) is False  # strict >


def test_parse_where_numeric_greater_than_or_equal():
    from _canary.app.query_helpers import parse_where as _parse_where

    pred = _parse_where("timings.queue_wait>=3600")
    assert pred({"timings": {"queue_wait": 3600.0}}) is True
    assert pred({"timings": {"queue_wait": 3600.1}}) is True
    assert pred({"timings": {"queue_wait": 3599.9}}) is False


def test_parse_where_numeric_less_than():
    from _canary.app.query_helpers import parse_where as _parse_where

    pred = _parse_where("timings.running<60")
    assert pred({"timings": {"running": 45.5}}) is True
    assert pred({"timings": {"running": 120.0}}) is False


def test_parse_where_numeric_less_than_or_equal():
    from _canary.app.query_helpers import parse_where as _parse_where

    pred = _parse_where("timings.running<=60")
    assert pred({"timings": {"running": 60.0}}) is True
    assert pred({"timings": {"running": 60.1}}) is False


def test_parse_where_none_value_ordered_returns_false():
    """None timing values (batch not yet finished) should never pass ordered predicates."""
    from _canary.app.query_helpers import parse_where as _parse_where

    for op in (">", "<", ">=", "<="):
        pred = _parse_where(f"timings.queue_wait{op}3600")
        assert pred({"timings": {"queue_wait": None}}) is False, (
            f"op={op!r} should be False for None"
        )


def test_parse_where_none_value_equality_returns_false():
    from _canary.app.query_helpers import parse_where as _parse_where

    pred = _parse_where("timings.queue_wait==3600")
    assert pred({"timings": {"queue_wait": None}}) is False


def test_parse_where_none_value_inequality_returns_true():
    from _canary.app.query_helpers import parse_where as _parse_where

    pred = _parse_where("timings.queue_wait!=3600")
    assert pred({"timings": {"queue_wait": None}}) is True


@pytest.mark.parametrize(
    "expr,matches",
    [
        ("m.iters>2.5", ["ten", "three"]),
        ("m.iters<2.5", []),
        ("m.iters==10.0", ["ten"]),
        ("m.big>1e2", ["ten", "three"]),
        ("m.ok==false", ["ten"]),
        ("m.ok==TRUE", ["three"]),
        ("m.ok!=false", ["three"]),
    ],
)
def test_parse_where_compares_numbers_as_numbers_and_bools_as_bools(expr, matches):
    from _canary.app.query_helpers import parse_where as _parse_where

    jobs = {
        "ten": {"m": {"iters": 10, "ok": False, "big": 1000}},
        "three": {"m": {"iters": 3, "ok": True, "big": 1000.0}},
    }
    pred = _parse_where(expr)
    assert [name for name, job in jobs.items() if pred(job)] == matches


def test_parse_where_invalid_expression_raises():
    from _canary.app.query_helpers import parse_where as _parse_where

    with pytest.raises(ValueError, match="Invalid --where expression"):
        _parse_where("not_valid_expression")


def test_query_batches_where_numeric_timing(batch_setup, capsys):
    """--where on a numeric timings field should filter correctly."""
    with working_dir(batch_setup.root):
        # All batches should have timings.total >= 0 (they are completed)
        rc = _run_query_batches(session=batch_setup.session_name, where="timings.total>=0")
    assert rc == 0
    rows = json.loads(capsys.readouterr().out)
    assert isinstance(rows, list)
    # All returned rows have timings.total >= 0
    for row in rows:
        total = row["timings"]["total"]
        assert total is not None and total >= 0


def test_query_batches_has_scheduler_state_field(batch_setup, capsys):
    """Every batch row must have a scheduler_state field."""
    with working_dir(batch_setup.root):
        rc = _run_query_batches(session=batch_setup.session_name)
    assert rc == 0
    rows = json.loads(capsys.readouterr().out)
    for row in rows:
        assert "scheduler_state" in row
        assert row["scheduler_state"] in ("unsubmitted", "pending", "running", "done")


def test_query_batches_completed_batches_have_done_state(batch_setup, capsys):
    """Completed (PASS/FAIL) batches must report scheduler_state=='done'."""
    with working_dir(batch_setup.root):
        rc = _run_query_batches(session=batch_setup.session_name)
    assert rc == 0
    rows = json.loads(capsys.readouterr().out)
    # batch_setup creates completed batches; all should be 'done'
    for row in rows:
        if row["status"]["category"] in ("PASS", "FAIL"):
            assert row["scheduler_state"] == "done", (
                f"Batch {row['id_prefix']} has category={row['status']['category']} "
                f"but scheduler_state={row['scheduler_state']!r}"
            )


def test_query_batches_where_scheduler_state(batch_setup, capsys):
    """--where on scheduler_state field filters correctly."""
    with working_dir(batch_setup.root):
        rc = _run_query_batches(session=batch_setup.session_name, where="scheduler_state==done")
    assert rc == 0
    rows = json.loads(capsys.readouterr().out)
    for row in rows:
        assert row["scheduler_state"] == "done"


def test_query_batches_progress_flag(batch_setup, capsys):
    """--progress emits a single human-readable line, not JSON."""
    with working_dir(batch_setup.root):
        rc = _run_query_batches(session=batch_setup.session_name, progress=True)
    assert rc == 0
    out = capsys.readouterr().out.strip()
    # Must not be JSON
    assert not out.startswith("[")
    assert not out.startswith("{")
    # Must contain 'batch' and state keywords
    assert "batch" in out
    assert "done" in out


def test_format_batch_progress_all_done_pass():
    """All-pass: summary says N done (N pass)."""
    from canary_hpc import _format_batch_progress

    rows = [
        {"scheduler_state": "done", "job_count": 1, "status": {"category": "PASS"}},
        {"scheduler_state": "done", "job_count": 1, "status": {"category": "PASS"}},
        {"scheduler_state": "done", "job_count": 1, "status": {"category": "PASS"}},
    ]
    result = _format_batch_progress(rows)
    assert "3 batches" in result
    assert "3 done" in result
    assert "3 pass" in result
    assert "fail" not in result


def test_format_batch_progress_mixed_states():
    """Mixed states are all represented."""
    from canary_hpc import _format_batch_progress

    rows = [
        {"scheduler_state": "done", "job_count": 1, "status": {"category": "PASS"}},
        {"scheduler_state": "done", "job_count": 1, "status": {"category": "FAIL"}},
        {"scheduler_state": "running", "job_count": 1, "status": {"category": "NONE"}},
        {"scheduler_state": "pending", "job_count": 1, "status": {"category": "NONE"}},
        {"scheduler_state": "unsubmitted", "job_count": 1, "status": {"category": "NONE"}},
        {"scheduler_state": "unsubmitted", "job_count": 1, "status": {"category": "NONE"}},
    ]
    result = _format_batch_progress(rows)
    assert "6 batches" in result
    assert "2 done" in result
    assert "1 pass" in result
    assert "1 fail" in result
    assert "1 running" in result
    assert "1 pending" in result
    assert "2 unsubmitted" in result


def test_batch_scheduler_state_function():
    """_batch_scheduler_state returns correct value for each timestamp pattern."""
    from canary_hpc import _batch_scheduler_state

    now = 1_700_000_000.0
    assert _batch_scheduler_state(-1, -1, -1) == "unsubmitted"
    assert _batch_scheduler_state(now, -1, -1) == "pending"
    assert _batch_scheduler_state(now, now + 10, -1) == "running"
    assert _batch_scheduler_state(now, now + 10, now + 3600) == "done"


def _run_query_jobs(
    setup_ns, *, session=None, where=None, terse=False, digest=False, with_fields=None
):
    """Helper: call _exec_jobs via Query().execute() dispatch."""
    from _canary.cli.query import _exec_jobs

    args = argparse.Namespace(
        query_subcmd="jobs",
        session=session,
        where=where,
        terse=terse,
        digest=digest,
        watch=None,
        with_fields=with_fields,
    )
    with working_dir(setup_ns.results_path), canary.config.override():
        return _exec_jobs(args)


def _run_query_failures(
    setup_ns,
    *,
    session="latest",
    where=None,
    group_by="signature",
    frame_filter=None,
    include_pass_with_errors=False,
    terse=False,
):
    from _canary.cli.query import _exec_failures

    args = argparse.Namespace(
        query_subcmd="failures",
        session=session,
        where=where,
        group_by=group_by,
        frame_filter=frame_filter,
        log_names=None,
        include_pass_with_errors=include_pass_with_errors,
        terse=terse,
    )
    with working_dir(setup_ns.results_path), canary.config.override():
        return _exec_failures(args)


def _run_query_compare(
    setup_ns,
    *,
    base_session,
    new_session="latest",
    by="spec_id",
    signatures=False,
    digest=False,
    terse=False,
):
    from _canary.cli.query import _exec_compare

    args = argparse.Namespace(
        query_subcmd="compare",
        base_session=base_session,
        new_session=new_session,
        where=None,
        by=by,
        signatures=signatures,
        digest=digest,
        terse=terse,
    )
    with working_dir(setup_ns.results_path), canary.config.override():
        return _exec_compare(args)


def test_query_jobs_returns_json_list(setup, capsys):
    rc = _run_query_jobs(setup)
    assert rc == 0
    rows = json.loads(capsys.readouterr().out)
    assert isinstance(rows, list)
    assert len(rows) > 0


def test_query_jobs_has_expected_fields(setup, capsys):
    rc = _run_query_jobs(setup, with_fields=["logs"])
    assert rc == 0
    rows = json.loads(capsys.readouterr().out)
    for row in rows:
        assert "id" in row
        assert "name" in row
        assert "fullname" in row
        assert "file_path" in row
        assert "exec_dir" in row
        assert "session" in row
        assert "exit_code" in row
        assert "status" in row
        assert "logs" in row
        assert "category" in row["status"]
        assert "outcome" in row["status"]
        assert "timings" in row


def test_query_jobs_logs_include_default_stdout_log(setup, capsys):
    rc = _run_query_jobs(setup, with_fields=["logs"])
    assert rc == 0
    rows = json.loads(capsys.readouterr().out)
    target = next(row for row in rows if row["id"] == setup.f_a1_id)
    assert any(log["name"] == "canary-out.txt" for log in target["logs"])


def test_query_jobs_with_logs_tail(setup, capsys):
    rc = _run_query_jobs(setup, with_fields=["logs:2"])
    assert rc == 0
    rows = json.loads(capsys.readouterr().out)
    target = next(row for row in rows if row["id"] == setup.f_a1_id)
    assert any("tail" in log for log in target["logs"])


def test_query_failures_returns_grouped_json(setup, capsys):
    rc = _run_query_failures(setup, session=setup.session.name)
    assert rc == 0
    groups = json.loads(capsys.readouterr().out)
    assert isinstance(groups, list)
    assert len(groups) > 0
    first = groups[0]
    assert "signature" in first
    assert "signature_normalized" in first
    assert "count" in first
    assert "jobs" in first


def test_query_failures_group_by_exception(setup, capsys):
    rc = _run_query_failures(setup, session=setup.session.name, group_by="exception")
    assert rc == 0
    groups = json.loads(capsys.readouterr().out)
    assert isinstance(groups, list)
    assert len(groups) > 0


def test_status_group_flag(setup, capsys):
    args = argparse.Namespace(
        interactive=False,
        durations=None,
        format_cols="ID,Name,Session,Exit Code,Duration,Status,Details",
        report_chars="dftns",
        sort_by="name",
        output_json=False,
        full_ids=False,
        group=True,
        show_all=False,
        show_failed_only=False,
        specs=[],
    )
    with working_dir(setup.results_path), canary.config.override():
        rc = Status().execute(args)
    assert rc == 0
    out = capsys.readouterr().out
    assert "Failure summary" in out
    assert "canary query failures" in out


def test_query_compare_detects_fixed_and_regressions(setup, capsys):
    import _canary.app.query_helpers as query_helpers
    from _canary.cli.query import _exec_compare
    from _canary.core.job import JobPhase
    from _canary.core.job import JobState
    from _canary.core.status import Status
    from _canary.workspace.workspace import Workspace

    with working_dir(setup.results_path), canary.config.override():
        workspace = Workspace.load()
        base_row = {
            "id": "same-id",
            "spec_name": "case_a",
            "spec_fullname": "suite/case_a",
            "file_path": "a.pyt",
            "session": "base",
            "workspace": "w_case_a",
            "status": Status.FAILED("old", code=1),
            "timekeeper": {},
            "measurements": {},
            "state": JobState(phase=JobPhase.DONE),
        }
        new_row = {
            "id": "same-id",
            "spec_name": "case_a",
            "spec_fullname": "suite/case_a",
            "file_path": "a.pyt",
            "session": "new",
            "workspace": "w_case_a",
            "status": Status.SUCCESS(),
            "timekeeper": {},
            "measurements": {},
            "state": JobState(phase=JobPhase.DONE),
        }
        extra_row = {
            "id": "new-id",
            "spec_name": "case_b",
            "spec_fullname": "suite/case_b",
            "file_path": "b.pyt",
            "session": "new",
            "workspace": "w_case_b",
            "status": Status.DIFFED("diff", code=64),
            "timekeeper": {},
            "measurements": {},
            "state": JobState(phase=JobPhase.DONE),
        }
        original_rows_for_named_session = query_helpers.rows_for_named_session
        query_helpers.rows_for_named_session = lambda _ws, session: (
            [base_row] if session == "base" else [new_row, extra_row]
        )
        args = argparse.Namespace(
            query_subcmd="compare",
            base_session="base",
            new_session="new",
            where=None,
            by="spec_id",
            signatures=False,
            digest=False,
            terse=False,
        )
        rc = _exec_compare(args)
        query_helpers.rows_for_named_session = original_rows_for_named_session
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert data["base"] == "base"
    assert data["new"] == "new"
    assert data["summary"]["fixed"] == 1
    assert data["summary"]["new_jobs"] == 1


def test_query_compare_digest(setup, capsys):
    import _canary.app.query_helpers as query_helpers
    from _canary.cli.query import _exec_compare
    from _canary.core.job import JobPhase
    from _canary.core.job import JobState
    from _canary.core.status import Status
    from _canary.workspace.workspace import Workspace

    with working_dir(setup.results_path), canary.config.override():
        workspace = Workspace.load()
        row_a = {
            "id": "same-id",
            "spec_name": "case_a",
            "spec_fullname": "suite/case_a",
            "file_path": "a.pyt",
            "session": "base",
            "workspace": "w_case_a",
            "status": Status.FAILED("old", code=1),
            "timekeeper": {},
            "measurements": {},
            "state": JobState(phase=JobPhase.DONE),
        }
        row_b = {
            "id": "same-id",
            "spec_name": "case_a",
            "spec_fullname": "suite/case_a",
            "file_path": "a.pyt",
            "session": "new",
            "workspace": "w_case_a",
            "status": Status.FAILED("new", code=1),
            "timekeeper": {},
            "measurements": {},
            "state": JobState(phase=JobPhase.DONE),
        }
        original_rows_for_named_session = query_helpers.rows_for_named_session
        query_helpers.rows_for_named_session = lambda _ws, session: (
            [row_a] if session == "base" else [row_b]
        )
        args = argparse.Namespace(
            query_subcmd="compare",
            base_session="base",
            new_session="new",
            where=None,
            by="spec_id",
            signatures=False,
            digest=True,
            terse=False,
        )
        rc = _exec_compare(args)
        query_helpers.rows_for_named_session = original_rows_for_named_session
    assert rc == 0
    lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert len(lines) > 0
    assert all("->" in line for line in lines)


def test_query_job_blockers(setup, capsys):
    from _canary.cli.query import _exec_job
    from _canary.core.status import Status
    from _canary.workspace.workspace import Workspace

    with working_dir(setup.results_path), canary.config.override():
        workspace = Workspace.load()
        jobs = {job.name: job for job in workspace.load_jobs()}
        jobs["g.a=1"].status = Status.FAILED("forced failure", code=1)
        jobs["g.a=1"].save()
        workspace.db.put_results(jobs["g.a=1"])
        jobs["g"].status = Status.BLOCKED(
            "Dependency g.a=1 finished with 'FAILED'; needed 'on_success'"
        )
        workspace.db.put_results(jobs["g"])
        args = argparse.Namespace(
            query_subcmd="job",
            jobid=jobs["g"].id,
            path=".",
            cache=False,
            all_runs=False,
            clean=False,
            terse=False,
            list_keys=False,
            blockers=True,
            recursive=True,
            signatures=True,
        )
        rc = _exec_job(args)
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert data["outcome"] == "BLOCKED"
    assert "blocked_by" in data
    assert data["blocked_by"]["failed"] >= 1


def test_query_job_missing_inputs(setup, capsys):
    from _canary.cli.query import _exec_job
    from _canary.workspace.workspace import Workspace

    with working_dir(setup.results_path), canary.config.override():
        workspace = Workspace.load()
        job = next(job for job in workspace.load_jobs() if job.name == "f.a=1")
        args = argparse.Namespace(
            query_subcmd="job",
            jobid=job.id,
            path=".",
            cache=False,
            all_runs=False,
            clean=False,
            terse=False,
            list_keys=False,
            blockers=False,
            recursive=False,
            signatures=False,
            missing_inputs=True,
        )
        rc = _exec_job(args)
    assert rc == 0
    assert json.loads(capsys.readouterr().out) == []  # its inputs are all there


def test_location_json_uses_remapped_path(setup, capsys):
    from _canary.app.paths import remap_path

    result = remap_path(
        "/host/work/project/session/job",
        root_at_creation="/host/work/project",
        current_root="/projects",
    )
    assert result == "/projects/session/job"


def test_query_jobs_with_session_scopes_to_session(setup, capsys):
    rc = _run_query_jobs(setup, session=setup.session.name)
    assert rc == 0
    rows = json.loads(capsys.readouterr().out)
    assert isinstance(rows, list)
    assert len(rows) > 0
    # All rows should belong to this session
    for row in rows:
        assert row["session"] == setup.session.name


def test_query_jobs_with_session_latest(setup, capsys):
    rc = _run_query_jobs(setup, session="latest")
    assert rc == 0
    rows = json.loads(capsys.readouterr().out)
    assert isinstance(rows, list)
    assert len(rows) > 0


def test_query_jobs_where_filter(setup, capsys):
    rc = _run_query_jobs(setup, where="status.category==PASS")
    assert rc == 0
    rows = json.loads(capsys.readouterr().out)
    assert isinstance(rows, list)
    # All returned rows should have category PASS
    for row in rows:
        assert row["status"]["category"] == "PASS"


def test_query_jobs_where_nonexistent_returns_empty(setup, capsys):
    # Use a category value that should not exist
    rc = _run_query_jobs(setup, where="status.category==NONEXISTENT")
    assert rc == 0
    rows = json.loads(capsys.readouterr().out)
    assert rows == []


def test_query_jobs_digest_outputs_one_line_per_job(setup, capsys):
    rc = _run_query_jobs(setup, digest=True)
    assert rc == 0
    lines = [l for l in capsys.readouterr().out.splitlines() if l.strip()]
    assert len(lines) > 0
    valid_categories = {"PASS", "FAIL", "ABORTED", "NOTRUN", "NONE"}
    for line in lines:
        parts = line.rsplit(" ", 1)
        assert len(parts) == 2, f"Expected 'name CATEGORY', got {line!r}"
        _, category = parts
        assert category in valid_categories, f"Unexpected category {category!r}"


def test_query_jobs_cross_session_returns_latest_per_spec(setup, capsys):
    """Cross-session default: each spec_name appears at most once."""
    rc = _run_query_jobs(setup)
    assert rc == 0
    rows = json.loads(capsys.readouterr().out)
    names = [r["name"] for r in rows]
    # No duplicates — latest per spec
    assert len(names) == len(set(names)), "Duplicate spec names in query jobs output"


def test_query_jobs_via_query_command(setup, capsys):
    """Test the full dispatch path: Query().execute() -> canary_query_execute hook."""
    args = argparse.Namespace(
        query_subcmd="jobs", session=None, where=None, terse=False, digest=False, watch=None
    )
    with working_dir(setup.results_path), canary.config.override():
        rc = Query().execute(args)
    assert rc == 0
    rows = json.loads(capsys.readouterr().out)
    assert isinstance(rows, list)
    assert len(rows) > 0


def test_query_jobs_terse_outputs_single_line(setup, capsys):
    rc = _run_query_jobs(setup, terse=True)
    assert rc == 0
    out = capsys.readouterr().out
    assert out.endswith("\n")
    assert "\n" not in out.rstrip("\n")
    rows = json.loads(out)
    assert isinstance(rows, list)


def test_batch_timings_fallback_no_batch_dir(setup):
    """_batch_timings_for_job returns all -1.0 when there is no batches/ directory."""
    from _canary.app.query_helpers import batch_timings_for_job as _batch_timings_for_job
    from _canary.workspace.workspace import Workspace

    with working_dir(setup.results_path), canary.config.override():
        workspace = Workspace.load()
        result = _batch_timings_for_job(workspace, "nonexistent_id", "nonexistent_session")
    assert all(v < 0 for v in result.values())
    assert set(result.keys()) == {
        "pending",
        "setup",
        "running",
        "teardown",
        "total",
        "_started_at",
        "_stopped_at",
    }


def _launched_by_a_batch(workspace, session: str, batch: str | None):
    """Make *session* one that *batch* of session ``s0`` launched (none if *batch* is
    ``None``), and return the batch's directory."""
    lockfile = workspace.sessions_dir / session / "session.lock"
    data = json.loads(lockfile.read_text())
    data["parent"] = None if batch is None else {"session": "s0", "job": batch}
    lockfile.write_text(json.dumps(data))
    batch_dir = workspace.sessions_dir / "s0" / (batch or "")[:7]
    if batch is None:
        shutil.rmtree(workspace.sessions_dir / "s0", ignore_errors=True)
        JournalIndex(workspace.db.path, workspace.journal_dir).remove_session("s0")
    else:
        batch_dir.mkdir(parents=True, exist_ok=True)
    return batch_dir


def _journal_batch(workspace, batch: str, times: dict, measurements: dict) -> None:
    """Journal the run of the job *batch* in session ``s0``: *times* and *measurements*."""
    from _canary.core import jobrecords as J
    from _canary.util import journal

    with journal.JournalWriter(workspace.journal_dir) as out:
        out.append(J.job_created(batch, "s0", 1, def_sha="x", exec_path=batch[:7], name="batch"))
        state = {"category": "PASS", "status": "SUCCESS", "exit_code": 0, **times}
        out.append(J.job_state(batch, "s0", 1, phase="DONE", **state))
        for name, value in measurements.items():
            out.append(J.job_measurement(batch, "s0", 1, name, value))


def test_batch_timings_fallback_from_the_launching_job(setup, tmp_path):
    """batch_timings_for_job gives the timings of the job that launched the session."""

    from _canary.app.query_helpers import batch_timings_for_job as _batch_timings_for_job
    from _canary.workspace.workspace import Workspace

    with working_dir(setup.results_path), canary.config.override():
        workspace = Workspace.load()
        session_name = setup.session.name
        _launched_by_a_batch(workspace, session_name, "abc1234" * 9)
        fake_job_id = "fakejobid" * 8  # 64 chars
        t_submitted = 1_700_000_000.0
        t_started = 1_700_001_000.0  # 1000 s queue wait
        t_stopped = 1_700_005_200.0  # 4200 s running
        times = {"submitted": t_submitted, "started": t_started, "stopped": t_stopped}
        _journal_batch(workspace, "abc1234" * 9, times, {})
        try:
            timings = _batch_timings_for_job(workspace, fake_job_id, session_name)
        finally:
            _launched_by_a_batch(workspace, session_name, None)

    assert timings["pending"] == pytest.approx(1000.0, abs=0.01)
    assert timings["running"] == pytest.approx(4200.0, abs=0.01)
    assert timings["total"] == pytest.approx(5200.0, abs=0.01)
    assert timings["setup"] < 0
    assert timings["teardown"] < 0
    assert timings["_started_at"] == pytest.approx(t_started, abs=0.01)
    assert timings["_stopped_at"] == pytest.approx(t_stopped, abs=0.01)


def test_query_jobs_timings_keys_present(setup, capsys):
    """All job entries from query jobs have the five standard timing keys."""
    rc = _run_query_jobs(setup)
    assert rc == 0
    rows = json.loads(capsys.readouterr().out)
    for row in rows:
        timings = row["timings"]
        for key in ("pending", "setup", "running", "teardown", "total"):
            assert key in timings, f"Missing timings key {key!r} in row {row['name']!r}"


def test_query_jobs_has_last_activity_field(setup, capsys):
    """Every job entry from query jobs carries a last_activity field (may be null)."""
    rc = _run_query_jobs(setup)
    assert rc == 0
    rows = json.loads(capsys.readouterr().out)
    assert len(rows) > 0
    for row in rows:
        assert "last_activity" in row, f"Missing last_activity in row {row['name']!r}"
        # For local-worker jobs (no batch) last_activity should be null
        assert row["last_activity"] is None


def test_query_jobs_has_started_at_stopped_at_fields(setup, capsys):
    """Every job entry from query jobs carries started_at and stopped_at fields."""
    rc = _run_query_jobs(setup)
    assert rc == 0
    rows = json.loads(capsys.readouterr().out)
    assert len(rows) > 0
    for row in rows:
        assert "started_at" in row, f"Missing started_at in {row['name']!r}"
        assert "stopped_at" in row, f"Missing stopped_at in {row['name']!r}"


def test_query_jobs_started_at_is_epoch_float_for_completed_jobs(setup, capsys):
    """started_at and stopped_at are positive floats for jobs that ran successfully."""
    rc = _run_query_jobs(setup)
    assert rc == 0
    rows = json.loads(capsys.readouterr().out)
    # At least the passing jobs (a=1) should have real timestamps
    passing = [r for r in rows if r["status"]["category"] == "PASS"]
    assert len(passing) > 0
    for row in passing:
        assert isinstance(row["started_at"], float), f"started_at not float in {row['name']!r}"
        assert isinstance(row["stopped_at"], float), f"stopped_at not float in {row['name']!r}"
        assert row["started_at"] > 0, f"started_at not positive in {row['name']!r}"
        assert row["stopped_at"] > 0, f"stopped_at not positive in {row['name']!r}"
        assert row["stopped_at"] >= row["started_at"]


def test_query_jobs_last_activity_from_the_launching_job(setup, tmp_path, capsys):
    """last_activity is the measurement of the job that launched the session."""

    from _canary.cli.query import _exec_jobs
    from _canary.workspace.workspace import Workspace

    with working_dir(setup.results_path), canary.config.override():
        workspace = Workspace.load()
        session_name = setup.session.name

        # Grab the first job id from the DB
        workspace.db.connect()
        try:
            rows = workspace.db.get_results()
        finally:
            workspace.db.close()
        first_row = next(iter(rows.values()))
        job_id = first_row["id"]

        _launched_by_a_batch(workspace, session_name, "testbatch1" * 7)
        expected_mtime = 1_700_010_000.0
        _journal_batch(workspace, "testbatch1" * 7, {}, {"last_activity": expected_mtime})

        args = argparse.Namespace(
            query_subcmd="jobs",
            session=session_name,
            where=None,
            terse=False,
            digest=False,
            watch=None,
        )
        try:
            rc = _exec_jobs(args)
        finally:
            _launched_by_a_batch(workspace, session_name, None)

    assert rc == 0
    rows_out = json.loads(capsys.readouterr().out)
    matching = [r for r in rows_out if r["id"] == job_id]
    assert matching, "Expected at least one row matching the job id"
    assert matching[0]["last_activity"] == pytest.approx(expected_mtime)


def test_batch_last_activity_no_batch_dir(setup):
    """_batch_last_activity_for_job returns None when no batches/ dir exists."""
    from _canary.app.query_helpers import (
        batch_last_activity_for_job as _batch_last_activity_for_job,
    )
    from _canary.workspace.workspace import Workspace

    with working_dir(setup.results_path), canary.config.override():
        workspace = Workspace.load()
        result = _batch_last_activity_for_job(workspace, "nonexistent", "nonexistent_session")
    assert result is None


def test_watch_all_terminal_detects_terminal():
    """_all_terminal returns True when all entries have non-NONE status categories."""
    from _canary.cli.query import _all_terminal

    all_pass = [{"status": {"category": "PASS"}}, {"status": {"category": "PASS"}}]
    assert _all_terminal(all_pass) is True


def test_watch_all_terminal_detects_none_status():
    """_all_terminal returns False when any entry has NONE category."""
    from _canary.cli.query import _all_terminal

    mixed = [{"status": {"category": "PASS"}}, {"status": {"category": "NONE"}}]
    assert _all_terminal(mixed) is False


def test_watch_all_terminal_empty_list():
    """_all_terminal returns False (keep polling) for an empty result set."""
    from _canary.cli.query import _all_terminal

    assert _all_terminal([]) is False


def test_watch_loop_exits_when_terminal(setup, capsys):
    """_watch_loop exits immediately when all jobs already have terminal status."""

    # All jobs in setup fixture have completed status — watch should exit after 1 cycle
    call_count = 0

    def counting_fetch():
        nonlocal call_count
        call_count += 1
        # Build the real job list from the DB
        from _canary.cli.query import _watch_loop  # noqa: F401
        from _canary.workspace.workspace import Workspace

        workspace = Workspace.load()
        from _canary.app.query_helpers import db_results_for_session as _db_results_for_session
        from _canary.app.query_helpers import row_to_job_entry as _row_to_job_entry

        session_dir = workspace.sessions_dir / setup.session.name
        rows = _db_results_for_session(workspace, setup.session.name)
        out = [_row_to_job_entry(workspace, row) for row in rows]
        return out, 0

    from _canary.cli.query import _watch_loop

    with working_dir(setup.results_path), canary.config.override():
        rc = _watch_loop(0.0, fetch=counting_fetch, terse=False, digest=False)
    assert rc == 0
    assert call_count == 1  # terminal on first poll → only one fetch


def test_watch_loop_terse_emits_ndjson(setup, capsys):
    """In --terse mode, _watch_loop emits one compact JSON line per cycle."""
    from _canary.cli.query import _watch_loop
    from _canary.workspace.workspace import Workspace

    def fetch():
        workspace = Workspace.load()
        from _canary.app.query_helpers import db_results_for_session as _db_results_for_session
        from _canary.app.query_helpers import row_to_job_entry as _row_to_job_entry

        rows = _db_results_for_session(workspace, setup.session.name)
        out = [_row_to_job_entry(workspace, row) for row in rows]
        return out, 0

    with working_dir(setup.results_path), canary.config.override():
        rc = _watch_loop(0.0, fetch=fetch, terse=True, digest=False)
    assert rc == 0
    out = capsys.readouterr().out
    # terse: one compact JSON line ending with \n
    lines = [l for l in out.splitlines() if l.strip()]
    assert len(lines) == 1
    rows = json.loads(lines[0])
    assert isinstance(rows, list)


def test_watch_loop_digest_mode(setup, capsys):
    """In --digest mode, _watch_loop emits one 'name CATEGORY' line per job per cycle."""
    from _canary.cli.query import _watch_loop
    from _canary.workspace.workspace import Workspace

    def fetch():
        workspace = Workspace.load()
        from _canary.app.query_helpers import db_results_for_session as _db_results_for_session
        from _canary.app.query_helpers import row_to_job_entry as _row_to_job_entry

        rows = _db_results_for_session(workspace, setup.session.name)
        out = [_row_to_job_entry(workspace, row) for row in rows]
        return out, 0

    with working_dir(setup.results_path), canary.config.override():
        rc = _watch_loop(0.0, fetch=fetch, terse=False, digest=True)
    assert rc == 0
    lines = [l for l in capsys.readouterr().out.splitlines() if l.strip()]
    assert len(lines) > 0
    for line in lines:
        parts = line.rsplit(" ", 1)
        assert len(parts) == 2


def test_watch_flag_in_query_jobs_namespace(setup, capsys):
    """--watch=0.0 in args namespace exits immediately for a completed session."""
    from _canary.cli.query import _exec_jobs

    args = argparse.Namespace(
        query_subcmd="jobs",
        session=setup.session.name,
        where=None,
        terse=False,
        digest=False,
        watch=0.0,
    )
    with working_dir(setup.results_path), canary.config.override():
        rc = _exec_jobs(args)
    assert rc == 0
    out = capsys.readouterr().out
    # Human watch mode: header line + JSON block
    assert "---" in out
    rows = None
    for line in out.splitlines():
        if line.strip().startswith("["):
            rows = json.loads(line + out[out.index(line) + len(line) :].split("\n---")[0])
            break
    # Just verify output is non-empty and contains valid data
    assert out.strip() != ""


def test_watch_flag_in_query_session_namespace(setup, capsys):
    """--watch=0.0 on session subcommand expands jobs and exits on terminal state."""
    from _canary.cli.query import _exec_session

    args = argparse.Namespace(
        query_subcmd="session",
        session=setup.session.name,
        path=".",
        expand_jobs=False,
        digest=False,
        where=None,
        clean=False,
        terse=True,
        list_keys=False,
        watch=0.0,
    )
    with working_dir(setup.results_path), canary.config.override():
        rc = _exec_session(args)
    assert rc == 0
    out = capsys.readouterr().out
    # terse watch: one compact JSON line per cycle
    lines = [l for l in out.splitlines() if l.strip()]
    assert len(lines) >= 1
    rows = json.loads(lines[0])
    assert isinstance(rows, list)


def test_failure_signature_captures_testfailed_message(tmp_path):
    """A .pyt raising canary.TestFailed is triaged by its message, not its exit code."""
    from _canary.app.failure_analysis import _DEFAULT_FRAME_FILTER
    from _canary.app.failure_analysis import analyze_failure_log

    log = tmp_path / "canary-out.txt"
    log.write_text(
        "[2026-11-13-07:59:34] Begin executing case\n"
        "Traceback (most recent call last):\n"
        '  File "/ws/case/case.pyt", line 9, in <module>\n'
        "    test()\n"
        '  File "/ws/case/case.pyt", line 6, in test\n'
        '    raise canary.TestFailed("material was not discarded at cycle 12")\n'
        "_canary.core.error.TestFailed: material was not discarded at cycle 12\n"
    )
    workspace = SimpleNamespace(root=tmp_path / ".canary")
    analysis = analyze_failure_log(
        workspace,
        log,
        frame_filter=_DEFAULT_FRAME_FILTER,
        status_reason="Test exited with exit code = 65",
    )
    assert analysis is not None
    assert analysis["signature"] == (
        "_canary.core.error.TestFailed: material was not discarded at cycle 12"
    )
    assert analysis["exception_type"] == "_canary.core.error.TestFailed"
    assert analysis["frame"]["line"] == 6
    assert analysis["frame"]["function"] == "test"
    assert analysis["log_line"] == 2


def test_failure_signature_captures_bare_testfailed(tmp_path):
    from _canary.app.failure_analysis import _DEFAULT_FRAME_FILTER
    from _canary.app.failure_analysis import analyze_failure_log

    log = tmp_path / "canary-out.txt"
    log.write_text(
        "Traceback (most recent call last):\n"
        '  File "/ws/case/case.pyt", line 6, in test\n'
        "    raise canary.TestFailed()\n"
        "_canary.core.error.TestFailed\n"
    )
    workspace = SimpleNamespace(root=tmp_path / ".canary")
    analysis = analyze_failure_log(
        workspace, log, frame_filter=_DEFAULT_FRAME_FILTER, status_reason="exit code = 65"
    )
    assert analysis["exception_type"] == "_canary.core.error.TestFailed"


def test_query_failures_reports_testfailed_from_pyt(setup, capsys):
    """e.pyt a=3 raises an empty TestFailed; triage should name the exception."""
    rc = _run_query_failures(setup, session=setup.session.name)
    assert rc == 0
    groups = json.loads(capsys.readouterr().out)
    failed = [g for g in groups if "FAILED" in g["outcomes"]]
    assert failed
    assert any(g["exception_type"] and g["exception_type"].endswith("TestFailed") for g in failed)


def test_query_jobs_reports_duration(setup, capsys):
    rc = _run_query_jobs(setup)
    assert rc == 0
    rows = json.loads(capsys.readouterr().out)
    target = next(row for row in rows if row["id"] == setup.f_a1_id)
    assert target["duration"] == target["timings"]["running"]
    assert target["duration"] > 0


@pytest.fixture(scope="module")
def two_session_setup(tmp_path_factory):
    """Run the same job in two sessions so a job ID has results in both."""
    d = tmp_path_factory.mktemp("canary-two-sessions")
    with working_dir(d):
        with open("m.pyt", "w") as fh:
            fh.write(
                """\
import canary
def test():
    pass
if __name__ == "__main__":
    test()
"""
            )
        with canary.config.override():
            workspace = Workspace.create(d)
            specs = Engine(workspace).collect({str(d): []})
            first = Engine(workspace).run(specs, only="all")
            time.sleep(0.01)
            second = Engine(workspace).run(specs, only="all")
        job = workspace.load_jobs()[0]
    return SimpleNamespace(
        root=d, job_id=job.id, first=first.name, second=second.name, workspace=workspace
    )


def _query_job(ns, path=".", session=None):
    from _canary.cli.query import _exec_job

    args = argparse.Namespace(
        query_subcmd="job",
        jobid=ns.job_id[:7],
        path=path,
        session=session,
        cache=False,
        all_runs=False,
        clean=False,
        terse=True,
        list_keys=False,
    )
    with working_dir(ns.root), canary.config.override():
        return _exec_job(args)


def test_query_job_session_selects_that_sessions_lock(two_session_setup, capsys):
    ns = two_session_setup
    assert ns.first != ns.second
    assert _query_job(ns, "workspace.session", session=ns.first) == 0
    assert json.loads(capsys.readouterr().out) == ns.first
    assert _query_job(ns, "workspace.session", session=ns.second) == 0
    assert json.loads(capsys.readouterr().out) == ns.second


def test_query_job_without_session_notes_superseded_runs(two_session_setup, capsys):
    ns = two_session_setup
    assert _query_job(ns, "workspace.session") == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out) == ns.second
    assert "results from 2 sessions" in captured.err
    assert ns.first in captured.err


def test_query_job_session_without_result_raises(two_session_setup, tmp_path):
    ns = two_session_setup
    bogus = ns.workspace.sessions_dir / "1999-01-01T00-00-00.000000"
    bogus.mkdir()
    try:
        with pytest.raises(ValueError, match="has no result in session"):
            _query_job(ns, session=bogus.name)
    finally:
        bogus.rmdir()


def test_query_failures_lists_jobs_that_passed_with_errors(tmp_path):
    """As /canary/query/failures does: a pass whose finish hook failed needs attention."""
    import subprocess
    import sys

    (tmp_path / "t.pyt").write_text('import sys\nif __name__ == "__main__":\n    sys.exit(0)\n')
    (tmp_path / "canaryhooks.py").write_text(
        "import canary\n\n\n@canary.hookimpl\ndef canary_runtest_finish(case):\n"
        "    raise RuntimeError('boom in my hook')\n"
    )
    run = subprocess.run([sys.executable, "-m", "canary", "run", "-w", "."], cwd=tmp_path)
    assert run.returncode == 0  # it passed
    query = [sys.executable, "-m", "canary", "query", "failures"]
    out = subprocess.run(query, cwd=tmp_path, capture_output=True, text=True, check=True).stdout
    (group,) = json.loads(out)
    assert group["outcomes"] == {"PASS_WITH_ERRORS": 1}
    assert "boom in my hook" in group["signature"]
