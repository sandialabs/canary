# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""``canary_resolve_pathspec``: what each pathspec item names, then tags and spec IDs."""

import os

import pytest

import canary
from _canary import app
from _canary.app.pathspec import ScanPathsRequest
from _canary.app.pathspec import SpecIdsRequest
from _canary.engine.engine import Engine
from _canary.persistence.database import WorkspaceDatabase
from _canary.workspace.workspace import Workspace

FOO = """\
import sys
import canary
canary.directives.parameterize("a,b", [(1, 2), (3, 4), (5, 6)])
def test():
    pass
if __name__ == "__main__":
    sys.exit(test())
"""


class CasesFile:
    """Claims ``*.cases`` files: each line is ``path::case``, relative to the file."""

    def __init__(self) -> None:
        self.asked: list[str] = []

    @canary.hookimpl
    def canary_resolve_pathspec(self, item, workspace):
        self.asked.append(item)
        if not item.endswith(".cases"):
            return None
        if not os.path.isfile(item):
            raise ValueError(f"{item}: no such list of cases")
        root = os.path.dirname(os.path.abspath(item))
        with open(item) as fh:
            return ScanPathsRequest(value={root: fh.read().split()})


@pytest.fixture
def plugin():
    plugin = CasesFile()
    canary.config.pluginmanager.register(plugin, name="test.pathspec.cases")
    try:
        yield plugin
    finally:
        canary.config.pluginmanager.unregister(name="test.pathspec.cases")


@pytest.fixture
def suite(tmp_path, monkeypatch):
    (tmp_path / "t").mkdir()
    (tmp_path / "t" / "foo.pyt").write_text(FOO)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def select(root, scanpaths):
    with canary.config.override():
        workspace = Workspace.create(root)
        specs = Engine(workspace).create_selection(tag=None, scanpaths=scanpaths)
    return sorted(spec.name for spec in specs)


@pytest.mark.usefixtures("plugin")
def test_a_plugin_file_names_cases_that_canary_selects(suite):
    (suite / "picked.cases").write_text("t/foo.pyt::foo.a=1.b=2\nt/foo.pyt::foo.a=5\n")
    builder = app.classify_pathspec(["picked.cases"])
    assert not builder.errors, builder.errors
    assert builder.scanpaths == {str(suite): ["t/foo.pyt::foo.a=1.b=2", "t/foo.pyt::foo.a=5"]}
    assert select(suite, builder.scanpaths) == ["foo.a=1.b=2", "foo.a=5.b=6"]


@pytest.mark.usefixtures("plugin")
def test_a_plugin_request_merges_with_canary_s_own_items(suite):
    (suite / "picked.cases").write_text("t/foo.pyt::foo.a=3\n")
    (suite / "other").mkdir()
    builder = app.classify_pathspec(["picked.cases", "other"])
    assert not builder.errors, builder.errors
    assert builder.scanpaths == {str(suite): ["t/foo.pyt::foo.a=3"], str(suite / "other"): []}


def test_a_plugin_is_asked_before_canary_scans_and_the_rest_fall_through(suite, plugin):
    builder = app.classify_pathspec(["t"])
    assert plugin.asked == ["t"]
    assert builder.scanpaths == {str(suite / "t"): []}


@pytest.mark.usefixtures("plugin")
def test_a_value_error_is_reported_with_the_other_problems(suite):
    builder = app.classify_pathspec(["missing.cases", str(suite / "nowhere")])
    assert builder.kind is None
    assert builder.errors[0] == "missing.cases: no such list of cases"
    assert builder.errors[1].startswith(f"{suite / 'nowhere'}: no such file or directory")


def test_a_plugin_request_of_another_kind_conflicts(suite):
    class Ids:
        @canary.hookimpl
        def canary_resolve_pathspec(self, item, workspace):
            return SpecIdsRequest(value=["abc"]) if item == "ids!" else None

    canary.config.pluginmanager.register(Ids(), name="test.pathspec.ids")
    try:
        builder = app.classify_pathspec(["t", "ids!"])
    finally:
        canary.config.pluginmanager.unregister(name="test.pathspec.ids")
    assert builder.errors == ["Cannot mix scanpaths with specids ids!"]


@pytest.fixture
def lookups(suite, monkeypatch):
    """A workspace with tags ``smoke`` and ``t``, and counts of its tag and id lookups."""
    with canary.config.override():
        app.run(app.RunOptions(pathspec=[str(suite / "t")]))
        app.select(app.SelectOptions(tag="smoke"))
        app.select(app.SelectOptions(tag="t"))
        ids = sorted(spec.id for spec in Workspace.load().db.load_specs())
    calls: dict[str, int] = {"tags": 0, "find_specids": 0}
    tags = WorkspaceDatabase.tags.fget
    find_specids = Workspace.find_specids

    def counted_tags(self):
        calls["tags"] += 1
        return tags(self)

    def counted_find_specids(self, items):
        calls["find_specids"] += 1
        return find_specids(self, items)

    monkeypatch.setattr(WorkspaceDatabase, "tags", property(counted_tags))
    monkeypatch.setattr(Workspace, "find_specids", counted_find_specids)
    return ids, calls


def test_unclaimed_items_are_spec_ids_looked_up_together(lookups):
    ids, calls = lookups
    builder = app.classify_pathspec([i[:8] for i in ids])
    assert not builder.errors, builder.errors
    assert builder.kind == "specids" and sorted(builder.specids) == ids
    assert calls == {"tags": 1, "find_specids": 1}


def test_caret_tag_names_the_selection(lookups):
    _, calls = lookups
    builder = app.classify_pathspec(["^smoke"])
    assert not builder.errors, builder.errors
    assert builder.kind == "tag" and builder.tag == "smoke"
    assert calls["find_specids"] == 0


@pytest.mark.usefixtures("lookups")
def test_caret_tag_names_a_tag_a_path_of_the_same_name_would_shadow():
    builder = app.classify_pathspec(["^t"])
    assert builder.kind == "tag" and builder.tag == "t"


@pytest.mark.usefixtures("lookups")
def test_caret_tag_that_is_not_a_selection_is_an_error():
    builder = app.classify_pathspec(["^nope"])
    [error] = builder.errors  # the tags listed include the one canary run made up
    assert error.startswith("^nope: no selection is tagged 'nope' (tags: ") and "smoke" in error
    assert app.classify_pathspec(["^"]).errors == ["^: name a selection tag after '^'"]


def test_caret_tag_needs_a_workspace(suite):
    builder = app.classify_pathspec(["^smoke"])
    assert builder.errors == ["^smoke: selection tags require an active workspace"]


def test_a_bare_tag_name_still_names_the_selection_with_a_warning(lookups, caplog):
    _, calls = lookups
    builder = app.classify_pathspec(["smoke"])
    assert builder.kind == "tag" and builder.tag == "smoke"
    assert calls == {"tags": 1, "find_specids": 0}
    assert any("use: ^smoke" in r.getMessage() for r in caplog.records)


def test_tag_options_accept_the_sigil():
    from _canary.util.string import tag_name

    assert tag_name("^smoke") == "smoke"
    assert tag_name("smoke") == "smoke"


@pytest.mark.usefixtures("lookups")
def test_a_path_wins_over_a_tag_of_the_same_name(suite):
    builder = app.classify_pathspec(["t"])
    assert builder.kind == "scanpaths" and builder.scanpaths == {str(suite / "t"): []}


def test_merged_scan_paths_stay_unique_and_shallowest_first():
    from _canary.generation.scanpaths import merge_scanpaths

    merged: dict[str, list[str]] = {}
    for paths in (["b/c.pyt", "z.pyt"], ["a.pyt", "b/c.pyt"], ["a/b/c.pyt", "b.pyt::b"]):
        merge_scanpaths(merged, {"/r": paths})
    assert merged == {"/r": ["a.pyt", "b.pyt::b", "z.pyt", "b/c.pyt", "a/b/c.pyt"]}
    merge_scanpaths(merged, {"/r": [], "/s": ["x.pyt"]})
    assert merged == {"/r": [], "/s": ["x.pyt"]}  # an empty list scans all of the root
    merge_scanpaths(merged, {"/r": ["y.pyt"]})
    assert merged["/r"] == []


def test_the_command_line_runs_a_selection_by_caret_tag(suite):
    """Through argparse and canary's URL-decoding of arguments too, with a tag name that
    starts with hex digits (``%ba`` would be decoded; ``@`` read as an argument file)."""
    from _canary.testing import CanaryCommand

    for args in (["init", "."], ["collect", "t"], ["select", "^basic", "-p", "a=3"]):
        cp = CanaryCommand(args[0])(*args[1:], check=False, capture_output=True, text=True)
        assert cp.returncode == 0, cp.stdout + cp.stderr
    cp = CanaryCommand("run")("^basic", check=False, capture_output=True, text=True)
    assert cp.returncode == 0, cp.stdout + cp.stderr
    with canary.config.override():
        workspace = Workspace.load(suite)
        session = sorted(os.listdir(suite / ".canary" / "sessions"))[-1]
        ran = [row["spec_name"] for row in workspace.db.get_results_for_session(session)]
    assert ran == ["foo.a=3.b=4"]
