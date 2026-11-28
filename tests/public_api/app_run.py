# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""The ``app.run`` application operation.

``canary run``, ``/canary/run`` and the TUI build a :class:`_canary.app.run.RunOptions`
and delegate the whole orchestration -- open/create the workspace, resolve the
pathspec into a spec set, apply filters, pick the rerun strategy, execute -- to
:func:`_canary.app.run.run`.  These tests pin that contract so a future edit
cannot quietly move orchestration back into an interface.
"""

import pytest

import canary
from _canary import app
from _canary.app.run import RunOptions
from _canary.workspace.workspace import Workspace

PYT_BODY = """\
import sys
def test():
    pass
if __name__ == "__main__":
    sys.exit(test())
"""


def test_run_scanpaths_creates_workspace_and_executes(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.pyt").write_text(PYT_BODY)

    with canary.config.override():
        rc = app.run(RunOptions(pathspec=["."]))

    assert rc == 0
    # The run must have created the workspace and persisted the spec it ran.
    with canary.config.override():
        reopened = Workspace.load(tmp_path)
        assert {s.family for s in reopened.db.load_specs()} == {"a"}


def test_run_reports_every_unresolved_item(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with canary.config.override():
        Workspace.create(tmp_path)
        with pytest.raises(ValueError, match="(?s)nowhere.*elsewhere"):
            app.run(RunOptions(pathspec=["nowhere", "elsewhere"]))


def test_run_makes_its_options_what_getoption_answers(tmp_path, monkeypatch):
    """Plugins and the engine read run options with ``config.getoption``."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.pyt").write_text(PYT_BODY)

    with canary.config.override():
        options = RunOptions(pathspec=["."], workers=1, timeout={"session": 600.0})
        assert app.run(options) == 0
        assert canary.config.getoption("workers") == 1
        assert canary.config.getoption("timeout") == {"session": 600.0}
        assert canary.config.get("run:timeout:session") == 600.0


def test_wipe_requires_scanpaths(tmp_path, monkeypatch):
    """Wiping the workspace is only valid for scanpaths requests."""
    monkeypatch.chdir(tmp_path)

    with canary.config.override():
        Workspace.create(tmp_path)
        (tmp_path / "a.pyt").write_text(PYT_BODY)
        app.select(app.SelectOptions(tag="smoke", pathspec=["."]))
        with pytest.raises(ValueError, match="-w"):
            app.run(RunOptions(pathspec=["smoke"], wipe=True))


def test_results_are_readable_through_the_workspace_after_a_run(tmp_path, monkeypatch):
    """After a run, the workspace database exposes the persisted results and history.

    This is the read seam the status command renders from.
    """
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.pyt").write_text(PYT_BODY)

    with canary.config.override():
        rc = app.run(RunOptions(pathspec=["."]))
        assert rc == 0

        results = Workspace.load().db.get_results()
        assert len(results) == 1
        (spec_id, record) = next(iter(results.items()))
        assert record["spec_name"] == "a"
        assert record["status"].is_success()

        history = Workspace.load().db.get_result_history(spec_id)
        assert len(history) >= 1
        assert history[-1]["id"] == spec_id
