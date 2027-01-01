# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import argparse
from pathlib import Path

import canary
from _canary.config import timeout_multiplier
from _canary.config.schemas import environment_settings
from _canary.core.rules import SessionTimeoutRule
from _canary.engine.engine import Engine
from _canary.workspace.workspace import Workspace


def test_timeout_environment_variables_map_into_timeout() -> None:
    validated = environment_settings({"CANARY_TIMEOUT_FAST": "7", "CANARY_TIMEOUT_DEFAULT": "11"})

    assert validated == {"timeout": {"fast": 7.0, "default": 11.0}}


def test_timeout_multiplier_is_the_timeout_multiplier_setting() -> None:
    with canary.config.override() as cfg:
        cfg.options = argparse.Namespace(timeout={"multiplier": 4.0})  # read only through config
        cfg.data = {"timeout": {"multiplier": 3.0}}
        assert timeout_multiplier() == 3.0
        cfg.data = {}
        assert timeout_multiplier() == 1.0


def test_dash_dash_timeout_sets_the_timeout_settings() -> None:
    from _canary.cli.run import parse_timeout
    from _canary.core.jobspec import default_timeout

    with canary.config.override():
        canary.config.set("timeout", {**parse_timeout("default=10"), **parse_timeout("*=3m")})
        assert canary.config.get("timeout:all") == 180.0
        assert default_timeout(["fast"]) == 180.0  # all wins over keywords
        canary.config.pop("timeout:all")
        assert default_timeout(["fast"]) == 120.0  # the fast keyword's timeout
        assert default_timeout(["other"]) == 10.0


def test_workspace_run_uses_session_timeout_from_config_when_cli_timeout_missing(tmp_path) -> None:
    proj = tmp_path / "project"
    proj.mkdir()

    with canary.config.override() as cfg:
        cfg.options = argparse.Namespace(timeout=None, config_mods=None)
        cfg.data = {"timeout": {"session": 13.0}}

        ws = Workspace.create(proj)
        captured: list[object] = []

        class DummySelector:
            def __init__(self, jobs, workspace=None):
                self.jobs = jobs

            def add_rule(self, rule):
                captured.append(rule)

            def run(self):
                return None

        import _canary.engine.engine as runner_mod

        original_selector = runner_mod.select.RuntimeSelector
        runner_mod.select.RuntimeSelector = DummySelector  # type: ignore[assignment]
        try:
            try:
                Engine(ws).run(specs=[], view_t=None)
            except Exception:
                # The rest of the run path is not under test here.
                pass
        finally:
            runner_mod.select.RuntimeSelector = original_selector  # type: ignore[assignment]

    session_rules = [rule for rule in captured if isinstance(rule, SessionTimeoutRule)]
    assert len(session_rules) == 1
    assert session_rules[0].timeout == 13.0


def test_a_job_with_an_infinite_timeout_gets_a_week(tmp_path):
    (tmp_path / "a.pyt").write_text("import canary\ncanary.directives.timeout('inf')\n")
    (tmp_path / "b.pyt").write_text("import canary\ncanary.directives.keywords('long')\n")
    with canary.filesystem.working_dir(tmp_path):
        run = canary.CanaryCommand("run")("-b", "scheduler=shell", "--timeout", "long=inf", ".")
        assert run.returncode == 0
        jobs = Workspace.load(tmp_path).load_jobs()
    assert [job.timeout for job in jobs] == [7 * 86400.0] * 2


def test_a_spec_made_by_a_plugin_with_an_infinite_timeout_gets_a_week(tmp_path):
    with canary.config.override():
        canary.config.set("timeout:all", "inf")
        spec = canary.JobSpec(file_root=tmp_path, file_path=Path("a.txt"))
    assert spec.timeout == 7 * 86400.0


def test_a_run_with_no_session_or_queue_timeout(tmp_path):
    (tmp_path / "a.pyt").write_text("")
    with canary.filesystem.working_dir(tmp_path):
        timeouts = ["--timeout", "session=inf", "--timeout", "queue=inf"]
        run = canary.CanaryCommand("run")("-b", "scheduler=shell", *timeouts, ".")
    assert run.returncode == 0
