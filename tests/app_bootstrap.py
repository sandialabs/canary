# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""``app.bootstrap``: setting canary up from Python, without a command line."""

import os
import sys
from pathlib import Path

import pytest

from _canary import app
from _canary import config
from _canary.app import lifecycle
from _canary.util import logging


@pytest.fixture(autouse=True)
def forget_canaryhooks(monkeypatch):
    """Bootstrapping imports the cwd's canaryhooks.py into this process; later tests must
    not find it (``maybe_get_autoload_plugin_spec``), nor the snapshots they write."""
    monkeypatch.setattr(sys, "path", list(sys.path))
    yield
    sys.modules.pop("canaryhooks", None)


HOOKS = """\
import canary

@canary.hookimpl
def canary_configure(config):
    open("configured", "w").write(str(config.get("timeout:fast")))

@canary.hookimpl
def canary_finish(config):
    open("finished", "w").write("")
"""


def test_bootstrap_sets_canary_up_without_a_command_line(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    project = tmp_path / "project"
    project.mkdir()
    (project / "canaryhooks.py").write_text(HOOKS)
    (tmp_path / "extra.yaml").write_text("canary:\n  timeout:\n    fast: 5\n    long: 6\n")
    level = logging.get_level()
    with config.override():
        options = app.BootstrapOptions(
            cwd="project",
            config_file=str(tmp_path / "extra.yaml"),
            config_mods={"timeout": {"long": 7}},
            verbosity=1,
        )
        ctx = app.bootstrap(options)
        try:
            assert Path.cwd() == project
            assert (config.get("timeout:fast"), config.get("timeout:long")) == (5.0, 7.0)
            assert config.get("log_level") == "DEBUG"
            assert not (project / "configured").exists()
            app.start(ctx)
            assert (project / "configured").read_text() == "5.0"
        finally:
            app.shutdown(ctx)
            logging.set_level(level, only="stream")
        assert (project / "finished").exists()
        assert os.getcwd() == config.invocation_dir


def test_shutdown_runs_canary_finish_only_after_start(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "canaryhooks.py").write_text(HOOKS)
    with config.override():
        ctx = app.bootstrap(app.BootstrapOptions())
        app.shutdown(ctx)
    assert not (tmp_path / "finished").exists()


def test_a_resumed_process_leaves_canary_finish_to_the_canary_the_user_ran(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "canaryhooks.py").write_text(HOOKS)
    with config.override():
        app.bootstrap(app.BootstrapOptions())
        config.save(tmp_path / "config.json")
        resumed = lifecycle.resume(tmp_path / "config.json")
        app.start(resumed)
        app.shutdown(resumed)
    assert (tmp_path / "configured").exists()
    assert not (tmp_path / "finished").exists()


def test_a_canary_a_job_runs_leaves_canary_finish_to_the_canary_the_user_ran(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CANARY_JOB_ID", "abc")
    (tmp_path / "canaryhooks.py").write_text(HOOKS)
    with config.override():
        ctx = app.bootstrap(app.BootstrapOptions())
        app.start(ctx)
        app.shutdown(ctx)
    assert (tmp_path / "configured").exists()
    assert not (tmp_path / "finished").exists()


def test_a_canary_a_job_runs_that_runs_a_session_runs_canary_finish(tmp_path, monkeypatch):
    from _canary.engine import engine

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CANARY_JOB_ID", "abc")
    (tmp_path / "canaryhooks.py").write_text(HOOKS)
    with config.override():
        ctx = app.bootstrap(app.BootstrapOptions())
        app.start(ctx)
        monkeypatch.setattr(engine, "ran_session", True)
        app.shutdown(ctx)
    assert (tmp_path / "finished").exists()


def test_a_missing_cwd_is_an_error(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with config.override(), pytest.raises(ValueError, match="cannot change to 'nowhere'"):
        lifecycle.load(app.BootstrapOptions(cwd="nowhere"))
