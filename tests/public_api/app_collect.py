# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""``app.collect``, which ``canary collect`` and ``/canary/collect`` run.

It discovers specs under the given pathspec, persists them, and returns the resolved
specs; it needs an existing workspace and accepts filesystem paths only.
"""

import pytest

import canary
from _canary import app
from _canary.workspace.workspace import NotAWorkspaceError
from _canary.workspace.workspace import Workspace

PYT_BODY = """\
import sys
def test():
    pass
if __name__ == "__main__":
    sys.exit(test())
"""


def test_collect_returns_and_persists_resolved_specs(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.pyt").write_text(PYT_BODY)
    (tmp_path / "b.pyt").write_text(PYT_BODY)

    with canary.config.override():
        Workspace.create(tmp_path)
        specs = app.collect(app.CollectOptions(pathspec=["."]))

        assert {s.family for s in specs} == {"a", "b"}

        # The operation must persist, not merely resolve: a freshly opened
        # workspace sees the same specs.
        reopened = Workspace.load(tmp_path)
        assert {s.family for s in reopened.db.load_specs()} == {"a", "b"}


def test_collect_without_workspace_raises(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with canary.config.override():
        with pytest.raises(NotAWorkspaceError):
            app.collect(app.CollectOptions(pathspec=["."]))


def test_collect_permissive_keeps_invalid_import_file_as_masked_spec(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    bad = tmp_path / "bad_import.pyt"
    bad.write_text("import does_not_exist\n")

    with canary.config.override():
        Workspace.create(tmp_path)
        options = app.CollectOptions(pathspec=["."], parsing_policy="permissive")
        specs = app.collect(options)

    assert len(specs) == 1
    spec = specs[0]
    assert spec.family == "bad_import"
    assert spec.mask is not None
    assert "Failed to parse bad_import.pyt" in (spec.mask.reason or "")
    assert "does_not_exist" in (spec.mask.reason or "")
    assert spec.attributes["parse_error"]


def test_collect_reports_every_unresolved_item(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with canary.config.override():
        Workspace.create(tmp_path)
        with pytest.raises(ValueError, match="(?s)nowhere.*elsewhere"):
            app.collect(app.CollectOptions(pathspec=["nowhere", "elsewhere"]))
        with pytest.raises(ValueError, match="no paths given"):
            app.collect(app.CollectOptions())


def test_collect_accepts_only_filesystem_paths(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.pyt").write_text(PYT_BODY)
    with canary.config.override():
        Workspace.create(tmp_path)
        app.collect(app.CollectOptions(pathspec=["."]))
        app.select(app.SelectOptions(tag="mine"))
        with pytest.raises(ValueError, match="only filesystem paths"):
            app.collect(app.CollectOptions(pathspec=["mine"]))
