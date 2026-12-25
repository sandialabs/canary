# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""``canary_resolve_pathspec``: what each pathspec item names, then tags and spec IDs."""

import os

import pytest

import canary
from _canary import app
from _canary.app.meta import create
from _canary.app.pathspec import ScanPathsRequest
from _canary.app.pathspec import SpecIdsRequest
from _canary.app.pathspec import TagRequest
from _canary.app.pathspec import resolve_pathspec
from _canary.app.pathspec import resolve_scanpaths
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
    assert builder.errors == ["Cannot mix paths (t) with jobs (ids!): name only one kind"]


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


def test_a_tag_names_the_selection(lookups):
    _, calls = lookups
    builder = app.classify_pathspec(["smoke"])
    assert not builder.errors, builder.errors
    assert builder.kind == "tag" and builder.tag == "smoke"
    assert calls == {"tags": 1, "find_specids": 0}


@pytest.fixture
def three_tags(lookups):
    """Tags a (the first two of three specs), b (the second) and c (the first)."""
    ids, _ = lookups
    with canary.config.override():
        db = Workspace.load().db
        specs = {spec.id: spec for spec in db.load_specs()}
        ordered = [specs[i] for i in ids]
        assert len(ordered) == 3
        db.put_selection("a", ordered[0:2])
        db.put_selection("b", ordered[1:2])
        db.put_selection("c", ordered[0:1])
    return ids


@pytest.mark.parametrize(
    "text,expected",
    [
        ("b or c", {0, 1}),
        ("a and b", {1}),
        ("a and not b", {0}),
        ("(b or c) and not (b and c)", {0, 1}),
        ("c or b and c", {0}),  # and binds tighter
        ("not a", {2}),  # every spec not tagged a
    ],
)
def test_a_tag_expression_is_set_algebra_on_the_tags(three_tags, text, expected):
    ids = three_tags
    with canary.config.override():
        found = Workspace.load().db.tag_spec_ids(text)
    assert found == {ids[i] for i in expected}


@pytest.mark.usefixtures("three_tags")
def test_the_words_of_an_expression_need_no_quotes():
    builder = app.classify_pathspec(["a", "or", "b"])
    assert not builder.errors, builder.errors
    assert builder.kind == "tag" and builder.tag == "a or b"
    builder = app.classify_pathspec(["(a or b) and not c"])
    assert builder.kind == "tag" and builder.tag == "(a or b) and not c"


@pytest.mark.usefixtures("three_tags")
def test_a_tag_expression_naming_a_missing_tag_is_an_error():
    [error] = app.classify_pathspec(["a", "or", "nope"]).errors
    assert error.startswith("a or nope: no tag named nope (tags: ")
    [error] = app.classify_pathspec(["a", "or"]).errors
    assert error.startswith("a or: ")


@pytest.mark.usefixtures("lookups")
def test_two_tags_are_an_error_naming_their_combinations():
    builder = app.classify_pathspec(["smoke", "smoke"])
    assert builder.errors == [
        "Name one tag, or combine them: 'smoke or smoke' (either's tests), "
        "'smoke and not smoke' (smoke's, less smoke's)"
    ]


def test_a_tag_named_before_the_operators_is_still_run_by_name(lookups):
    with canary.config.override():
        db = Workspace.load().db
        db.put_selection("fast-nightly", db.load_specs())  # as canary select once allowed
        builder = app.classify_pathspec(["fast-nightly"])
        assert builder.kind == "tag" and builder.tag == "fast-nightly", builder.errors
        assert db.tag_spec_ids("fast-nightly") == db.tag_spec_ids("smoke")
        assert db.tag_spec_ids("fast-nightly and not smoke") == set()


def test_tag_names_are_letters_digits_underscores_and_dots():
    from _canary.util.string import check_tag_name

    for name in ("smoke", "fast_nightly", "v1.2", "_x", "9a"):
        assert check_tag_name(name) == name
    for name in ("fast-nightly", "a+b", "^smoke", "a/b", ".x", "a b", "", "and", "or", "not"):
        with pytest.raises(ValueError, match="cannot name a tag"):
            check_tag_name(name)
    for name in ("FAILED", "STALE", "LATEST"):  # canary's own
        with pytest.raises(ValueError, match="cannot name a tag"):
            check_tag_name(name)


@pytest.mark.usefixtures("lookups")
def test_a_tag_wins_over_a_path_of_the_same_name_and_dot_slash_names_the_path(suite):
    builder = app.classify_pathspec(["t"])
    assert builder.kind == "tag" and builder.tag == "t"
    builder = app.classify_pathspec(["./t"])
    assert builder.kind == "scanpaths" and builder.scanpaths == {str(suite / "t"): []}


@pytest.mark.usefixtures("lookups")
def test_a_path_some_of_whose_terms_are_tags_is_still_a_path(suite):
    (suite / "smoke-dir").mkdir()
    (suite / "smoke-dir" / "x.pyt").write_text("def test():\n    pass\n")
    builder = app.classify_pathspec(["smoke-dir"])  # 'smoke' is a tag; 'dir' is not
    assert builder.kind == "scanpaths", builder.errors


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


def test_the_command_line_runs_a_selection_by_tag(suite):
    """Through argparse and canary's URL-decoding of arguments too, with a tag name that
    starts with hex digits (``%ba`` would be decoded; ``@`` read as an argument file)."""
    from _canary.testing import CanaryCommand

    for args in (["init", "."], ["add", "t"], ["tag", "-p", "a=3", "basic"]):
        cp = CanaryCommand(args[0])(*args[1:], check=False, capture_output=True, text=True)
        assert cp.returncode == 0, cp.stdout + cp.stderr
    cp = CanaryCommand("run")("basic", check=False, capture_output=True, text=True)
    assert cp.returncode == 0, cp.stdout + cp.stderr
    with canary.config.override():
        workspace = Workspace.load(suite)
        session = sorted(os.listdir(suite / ".canary" / "sessions"))[-1]
        ran = [row["spec_name"] for row in workspace.db.get_results_for_session(session)]
    assert ran == ["foo.a=3.b=4"]


@pytest.fixture
def named(tmp_path, monkeypatch):
    """A job, a meta job and a tag, each with a directory of its name."""
    monkeypatch.chdir(tmp_path)
    for name in ("base", "META", "TAG"):
        (tmp_path / name).mkdir()
        (tmp_path / name / f"{name.lower()}.pyt").write_text("import canary\n")
    with canary.config.override():
        app.run(app.RunOptions(pathspec=["base"]))
        app.select(app.SelectOptions(tag="TAG"))
        workspace = Workspace.load()
        create(workspace, "META", None, ["base"])
        yield {spec.name: spec.id for spec in workspace.db.load_specs()}


def test_a_name_wins_over_a_path_and_dot_slash_names_the_path(named, tmp_path):
    assert resolve_pathspec(["base"]) == SpecIdsRequest(value=[named["base"]])
    assert resolve_pathspec(["META"]) == SpecIdsRequest(value=[named["META"]])
    assert resolve_pathspec(["TAG"]) == TagRequest(value="TAG")
    for name in ("base", "META", "TAG"):
        path = ScanPathsRequest(value={str(tmp_path / name): []})
        assert resolve_pathspec([f"./{name}"]) == path
        assert resolve_scanpaths([name]) == path.value  # canary add, canary find
        assert resolve_pathspec([name], paths_first=True) == path  # canary run -w


def test_a_job_beside_a_testpaths_file_is_an_error_that_names_both(named, tmp_path):
    (tmp_path / "list.json").write_text('{"testpaths": [{"root": ".", "paths": ["TAG"]}]}')
    with pytest.raises(ValueError) as e:
        resolve_pathspec([named["base"], "nope"], "list.json")
    assert str(e.value).splitlines() == [
        f"Cannot mix paths (-f list.json) with jobs ({named['base']}): name only one kind",
        "nope: not a valid test identifier",
    ]


@pytest.mark.usefixtures("named")
def test_an_error_says_that_a_name_hides_a_path():
    with pytest.raises(ValueError, match="base is the job of that name; ./base is the path"):
        resolve_pathspec(["base", "./TAG"])


@pytest.mark.usefixtures("named")
def test_a_job_whose_file_is_gone_does_not_hide_a_path(tmp_path):
    (tmp_path / "base/base.pyt").rename(tmp_path / "base/other.pyt")
    assert resolve_pathspec(["base"]) == ScanPathsRequest(value={str(tmp_path / "base"): []})


def test_a_name_of_two_jobs_that_is_also_a_path_is_an_error(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for name in ("x", "y", "base"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "base.pyt").write_text("import canary\n")
    with canary.config.override():
        app.run(app.RunOptions(pathspec=["."]))
        with pytest.raises(ValueError, match="names .* jobs.*; ./base is the path"):
            resolve_pathspec(["base"])
