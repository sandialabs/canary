# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""``app.collect``, which ``canary collect`` and ``/canary/collect`` run.

It discovers specs under the given pathspec, persists the ones its filters keep, and
returns them; it creates the workspace if there is none and accepts filesystem paths only.
"""

import os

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


def test_collect_without_a_workspace_creates_one_in_the_current_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.pyt").write_text(PYT_BODY)
    with canary.config.override():
        with pytest.raises(NotAWorkspaceError):
            Workspace.load(tmp_path)
        app.collect(app.CollectOptions(pathspec=["."]))
        assert {s.family for s in Workspace.load(tmp_path).db.load_specs()} == {"a"}


PARAMETERIZED = """\
import sys
import canary
canary.directives.keywords("{keyword}")
canary.directives.parameterize("n", [1, 2, 3])
def test():
    pass
if __name__ == "__main__":
    sys.exit(test())
"""


def test_collect_stores_only_the_specs_its_filters_keep(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "fast.pyt").write_text(PARAMETERIZED.format(keyword="fast"))
    (tmp_path / "slow.pyt").write_text(PARAMETERIZED.format(keyword="slow"))
    with canary.config.override():
        options = app.CollectOptions(pathspec=["."], keywords=["fast"], parameter="n<3")
        specs = app.collect(options)
        assert sorted(s.name for s in specs) == ["fast.n=1", "fast.n=2"]
        stored = Workspace.load(tmp_path).db.load_specs()
        assert sorted(s.name for s in stored) == ["fast.n=1", "fast.n=2"]


def test_collect_adds_to_what_the_workspace_has(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "fast.pyt").write_text(PARAMETERIZED.format(keyword="fast"))
    (tmp_path / "slow.pyt").write_text(PARAMETERIZED.format(keyword="slow"))
    with canary.config.override():
        app.collect(app.CollectOptions(pathspec=["."], keywords=["fast"], parameter="n=1"))
        app.collect(app.CollectOptions(pathspec=["slow.pyt::slow.n=3"]))
        stored = Workspace.load(tmp_path).db.load_specs()
        assert sorted(s.name for s in stored) == ["fast.n=1", "slow.n=3"]
        assert Workspace.load(tmp_path).db.tags == []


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


def test_collect_with_a_tag_saves_what_it_keeps_as_the_tag_replacing_it(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for name in ("a", "b"):
        (tmp_path / f"{name}.pyt").write_text(PYT_BODY)
    with canary.config.override():
        app.collect(app.CollectOptions(pathspec=["a.pyt"], tag="t"))
        app.collect(app.CollectOptions(pathspec=["b.pyt"], tag="t"))
        workspace = Workspace.load(tmp_path)
        assert {s.family for s in workspace.db.load_specs()} == {"a", "b"}  # collect adds
        tagged = workspace.db.load_specs_by_tagname("t")
        assert {s.family for s in tagged} == {"b"}  # the tag is the latest collect's


def test_collect_masks_the_tests_whose_file_is_gone_and_unmasks_them_if_it_returns(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "t").mkdir()
    for name in ("a", "b"):
        (tmp_path / "t" / f"{name}.pyt").write_text(PYT_BODY)
    with canary.config.override():
        app.collect(app.CollectOptions(pathspec=["t"]))
        (tmp_path / "t" / "b.pyt").unlink()
        app.collect(app.CollectOptions(pathspec=["t"]))
        masks = {s.family: s.mask for s in Workspace.load(tmp_path).db.load_specs()}
        assert not masks["a"]
        assert masks["b"] and masks["b"].reason == "stale: b.pyt no longer exists"

        app.collect(app.CollectOptions(pathspec=["t/a.pyt"]))  # b is not under t/a.pyt
        (tmp_path / "t" / "b.pyt").write_text(PYT_BODY)
        app.collect(app.CollectOptions(pathspec=["t"]))
        masks = {s.family: s.mask for s in Workspace.load(tmp_path).db.load_specs()}
        assert not masks["a"] and not masks["b"]


def test_a_collect_that_generates_fewer_tests_from_a_file_masks_nothing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.pyt").write_text(PYT_BODY)
    (tmp_path / "b.pyt").write_text(
        "import canary\ncanary.directives.enable(True, when='options=x')\n" + PYT_BODY
    )
    with canary.config.override():
        app.collect(app.CollectOptions(pathspec=["."], on_options=["x"]))
        app.collect(app.CollectOptions(pathspec=["."]))  # b is not enabled without -o x
        masks = {s.family: s.mask for s in Workspace.load(tmp_path).db.load_specs()}
        assert set(masks) == {"a", "b"}
        assert not any((m.reason or "").startswith("stale") for m in masks.values())


@pytest.mark.parametrize("pathspec", [[], ["t"]], ids=["bare", "tag"])
def test_a_run_skips_a_test_whose_file_is_gone_and_marks_it_stale(tmp_path, monkeypatch, pathspec):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "src").mkdir()
    for name in ("a", "b"):
        (tmp_path / "src" / f"{name}.pyt").write_text(PYT_BODY)
    with canary.config.override():
        app.collect(app.CollectOptions(pathspec=["src"], tag="t"))
        (tmp_path / "src" / "b.pyt").unlink()
        assert app.run(app.RunOptions(pathspec=pathspec)) == 0
        workspace = Workspace.load(tmp_path)
        masks = {s.family: s.mask for s in workspace.db.load_specs()}
        assert masks["b"] and masks["b"].reason == "stale: b.pyt no longer exists"
        ran = {
            row["spec_name"]
            for row in workspace.db.get_results_for_session(
                sorted(os.listdir(tmp_path / ".canary" / "sessions"))[-1]
            )
        }
        assert "a" in ran
