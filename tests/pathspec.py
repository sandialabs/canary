# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import json
import os

import pytest

import canary
from _canary import app
from _canary.app.pathspec import resolve_pathspec
from _canary.engine.engine import Engine
from _canary.generation.scanpaths import scanpath_from_item
from _canary.util.filesystem import touchp
from _canary.util.filesystem import working_dir
from _canary.workspace.workspace import Workspace


def test_pathspec_resolves_items_and_a_testpaths_file(tmpdir):
    with working_dir(tmpdir.strpath, create=True):
        touchp("./baz/f.pyt")
        touchp("./spam/f.pyt")
        touchp("./eggs/f.pyt")
        touchp("./ham/f.pyt")
        touchp("./bacon/f.pyt")
        with open("foo.json", "w") as fh:
            f = {"testpaths": [{"root": os.getcwd(), "paths": ["bacon"]}]}
            json.dump(f, fh)
        values = ["./baz", "./spam", "./eggs:f.pyt", "./ham/f.pyt"]
        request = resolve_pathspec(values, paths_file="foo.json")
        d = os.getcwd()
        assert request is not None
        assert request.value == {
            os.getcwd(): ["bacon"],
            f"{d}/baz": [],
            f"{d}/spam": [],
            f"{d}/eggs": ["f.pyt"],
            f"{os.getcwd()}/ham": ["f.pyt"],
        }


def test_run_from_file(tmp_path):
    """canary run -f file.json only runs tests listed in testpaths.

    Converted from CanaryCommand subprocess to in-process workspace.run().
    We verify by checking which job *families* (spec names) were collected,
    since the JSON path filter is applied at the collect() stage.
    """
    root = tmp_path / "suite"
    root.mkdir()

    # Create stub .pyt files in a tree.
    pyt_body = """\
import sys
def test():
    pass
if __name__ == "__main__":
    sys.exit(test())
"""
    dirs = [
        "tests/regression/2D",
        "tests/verification/2D",
        "tests/verification/3D",
        "tests/prototype/a",
        "tests/prototype/b",
    ]
    for d in dirs:
        for name in ("test_1", "test_2"):
            p = root / d / f"{name}.pyt"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(pyt_body)

    # Build a scanpaths dict matching what "canary run -f file.json" would produce.
    tests_root = root / "tests"
    included = [
        "regression/2D/test_1.pyt",
        "verification/2D/test_1.pyt",
        "verification/3D/test_1.pyt",
        "prototype/a/test_1.pyt",
        "prototype/b/test_1.pyt",
    ]
    scanpaths = {str(tests_root): included}

    with working_dir(root), canary.config.override():
        workspace = Workspace.create(root)
        specs = Engine(workspace).collect(scanpaths)

    collected_names = {s.family for s in specs}

    # Only test_1 variants should be collected.
    assert "test_1" in collected_names
    assert "test_2" not in collected_names
    assert len(specs) == 5


def test_scanpath_from_item_expands_globbed_files_with_shared_root(tmp_path):
    touchp(tmp_path / "some" / "baz" / "foo" / "test.pyt")
    touchp(tmp_path / "some" / "spam" / "foo" / "test.pyt")

    scanpaths = scanpath_from_item(str(tmp_path / "some" / "**" / "foo" / "*.pyt"))

    assert scanpaths == {str(tmp_path / "some"): ["baz/foo/test.pyt", "spam/foo/test.pyt"]}


def test_globbed_directory_pathspec_collects_matching_subtrees(tmp_path, monkeypatch):
    root = tmp_path / "suite"
    pyt_body = """\
import sys
def test():
    pass
if __name__ == "__main__":
    sys.exit(test())
"""
    for branch, name in (("baz", "alpha"), ("spam", "beta")):
        p = root / "some" / branch / "foo" / f"{name}.pyt"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(pyt_body)

    monkeypatch.chdir(root)
    with canary.config.override():
        workspace = Workspace.create(root)
        request = app.classify_pathspec([str(root / "some" / "**" / "foo")]).finalize()
        assert request is not None
        specs = Engine(workspace).collect(request.value)

    assert sorted(spec.family for spec in specs) == ["alpha", "beta"]
    assert {str(spec.file_root) for spec in specs} == {str(root / "some")}
    assert {str(spec.file_path) for spec in specs} == {"baz/foo/alpha.pyt", "spam/foo/beta.pyt"}


def test_scanpath_from_item_keeps_explicit_root_with_globbed_relative_path(tmp_path):
    touchp(tmp_path / "some" / "dir" / "foo" / "a" / "spam" / "test.pyt")
    touchp(tmp_path / "some" / "dir" / "foo" / "b" / "spam" / "test.pyt")

    scanpaths = scanpath_from_item(f"{tmp_path / 'some' / 'dir'}:foo/**/spam")

    assert scanpaths == {str(tmp_path / "some" / "dir"): ["foo/a/spam", "foo/b/spam"]}


def test_scanpath_from_item_rejects_colon_after_first_globbed_component(tmp_path):
    touchp(tmp_path / "some" / "dir" / "a" / "spam" / "test.pyt")

    try:
        scanpath_from_item(f"{tmp_path / 'some' / 'dir'}/**/spam:baz")
    except ValueError as e:
        assert (
            str(e)
            == f"{tmp_path / 'some' / 'dir'}/**/spam:baz: ':' is only allowed before the first globbed component"
        )
    else:
        raise AssertionError("Expected ValueError for ':' after a globbed component")


def _write_testpaths(path, data):
    path.write_text(json.dumps(data))
    return str(path)


def test_testpaths_file_reports_every_missing_path(tmp_path):
    from _canary.generation.scanpaths import TestPathsFileError
    from _canary.generation.scanpaths import read_testpaths_file

    touchp(str(tmp_path / "tests" / "a.pyt"))
    file = _write_testpaths(
        tmp_path / "x_testpaths.json",
        {
            "testpaths": [
                {"root": "tests", "paths": ["a.pyt", "gone.pyt", "sub/*.vvt"]},
                {"root": "no-such-root", "paths": ["b.pyt"]},
            ]
        },
    )
    with pytest.raises(TestPathsFileError) as excinfo:
        read_testpaths_file(file)
    message = str(excinfo.value)
    assert "3 problems" in message
    assert "tests/gone.pyt: no such file or directory" in message
    assert "tests/sub/*.vvt: no paths matched pattern" in message
    assert "root 'no-such-root' does not exist" in message
    assert "a.pyt" not in message.replace("gone.pyt", "")


def test_testpaths_file_resolves_relative_to_file_and_accepts_description(tmp_path):
    from _canary.generation.scanpaths import read_testpaths_file

    touchp(str(tmp_path / "tests" / "a.pyt"))
    touchp(str(tmp_path / "tests" / "sub" / "b.pyt"))
    file = _write_testpaths(
        tmp_path / "x_testpaths.json",
        {
            "description": "derived by grepping for model FOO",
            "testpaths": [{"root": "tests", "paths": ["a.pyt", "sub/*.pyt"]}],
        },
    )
    with working_dir(str(tmp_path.parent)):
        paths = read_testpaths_file(file)
    assert paths == {str(tmp_path / "tests"): ["a.pyt", os.path.join("sub", "b.pyt")]}


@pytest.mark.parametrize(
    "content, expected",
    [
        ("{bad", "invalid JSON"),
        (
            json.dumps({"testpaths": [{"root": "tests", "paths": "a.pyt"}]}),
            "does not match the testpaths schema",
        ),
    ],
)
def test_testpaths_file_reports_malformed_file(tmp_path, content, expected):
    from _canary.generation.scanpaths import TestPathsFileError
    from _canary.generation.scanpaths import read_testpaths_file

    file = tmp_path / "x_testpaths.json"
    file.write_text(content)
    with pytest.raises(TestPathsFileError, match=expected):
        read_testpaths_file(str(file))


def test_testpaths_file_reports_unreadable_file(tmp_path):
    from _canary.generation.scanpaths import TestPathsFileError
    from _canary.generation.scanpaths import read_testpaths_file

    with pytest.raises(TestPathsFileError, match="cannot read testpaths file"):
        read_testpaths_file(str(tmp_path / "missing.json"))


def test_dash_f_rejects_missing_paths_with_message(tmp_path):
    """``-f`` (run, collect, select, find) reports the missing entries by name."""
    file = _write_testpaths(
        tmp_path / "x_testpaths.json", {"testpaths": [{"root": ".", "paths": ["gone.pyt"]}]}
    )
    with pytest.raises(ValueError, match="gone.pyt: no such file or directory"):
        resolve_pathspec([], paths_file=file)


def test_collector_reports_once_per_root_and_does_not_search_listed_files(tmp_path, monkeypatch):
    """Files listed under a root are taken as given, with one progress line per root."""
    from _canary.generation import collect as collect_mod
    from _canary.generation.collect import Collector

    touchp(str(tmp_path / "a" / "single" / "file.pyt"))
    touchp(str(tmp_path / "a" / "single" / "sibling.pyt"))  # same dir, not listed
    touchp(str(tmp_path / "another" / "file.pyt"))
    touchp(str(tmp_path / "dir" / "deep" / "x.pyt"))

    messages: list[str] = []
    real = collect_mod.logger.progress_monitor

    def spy(message, *args, **kwargs):
        messages.append(message)
        return real(message, *args, **kwargs)

    monkeypatch.setattr(collect_mod.logger, "progress_monitor", spy)
    from canary import AbstractTestGenerator

    class Pyt(AbstractTestGenerator):
        file_patterns = ("*.pyt",)

    collector = Collector()
    collector.add_generator(Pyt)
    collector.collect_from_root(str(tmp_path), ["a/single/file.pyt", "another/file.pyt", "dir"])

    assert sorted(collector.files[str(tmp_path)]) == sorted(
        [
            os.path.join("a", "single", "file.pyt"),
            os.path.join("another", "file.pyt"),
            os.path.join("dir", "deep", "x.pyt"),
        ]
    )
    collecting = [m for m in messages if "Collecting" in m]
    assert len(collecting) == 1
    assert collecting[0].endswith(f"generator files in {tmp_path}")


@pytest.mark.parametrize("entry_paths", ["missing", None, []])
def test_testpaths_entry_without_paths_scans_root(tmp_path, entry_paths):
    from _canary.generation.scanpaths import read_testpaths_file

    touchp(str(tmp_path / "tests" / "a.pyt"))
    entry: dict = {"root": "tests"}
    if entry_paths != "missing":
        entry["paths"] = entry_paths
    file = _write_testpaths(tmp_path / "x_testpaths.json", {"testpaths": [entry]})
    assert read_testpaths_file(file) == {str(tmp_path / "tests"): []}


def test_testpaths_yaml_entry_with_root_only(tmp_path):
    from _canary.generation.scanpaths import read_testpaths_file

    touchp(str(tmp_path / "tests" / "a.pyt"))
    file = tmp_path / "x_testpaths.yaml"
    file.write_text("testpaths:\n  - root: tests\n  - root: tests\n    paths:\n")
    assert read_testpaths_file(str(file)) == {str(tmp_path / "tests"): []}


def test_find_with_only_a_testpaths_file_does_not_also_search_cwd(tmp_path):
    from _canary.app.find import FindOptions
    from _canary.app.find import find

    touchp(tmp_path / "suite" / "a" / "a.pyt")
    file = tmp_path / "t.json"
    file.write_text(json.dumps({"testpaths": [{"root": "suite"}]}))
    with working_dir(tmp_path), canary.config.override():
        specs = find(FindOptions(paths_file=str(file)))

    assert [str(spec.file_path) for spec in specs] == ["a/a.pyt"]


AGGREGATE_PYT = """\
import sys
import canary
import canary_pyt

canary_pyt.directives.parameterize("a", [1, 2])
canary_pyt.directives.aggregate()


def test():
    self = canary.get_instance()
    if isinstance(self, canary.TestMultiInstance):
        assert len(self.dependencies) == 2


if __name__ == "__main__":
    sys.exit(test())
"""


def _job_dir(workspace: Workspace, name: str):
    row = next(r for r in workspace.db.get_results().values() if r["spec_name"] == name)
    return row["id"], workspace.sessions_dir / row["session"] / row["workspace"]


def test_run_in_a_job_directory_reruns_that_job(tmp_path):
    """The job directory holds a copy of the test file; scanning it would collect the copy
    as a second test claiming the job's directory ("Duplicate test exec paths")."""
    from _canary.testing import CanaryCommand

    (tmp_path / "suite").mkdir()
    (tmp_path / "suite" / "agg.pyt").write_text(AGGREGATE_PYT)
    with working_dir(tmp_path):
        assert CanaryCommand("run")("-w", "suite").returncode == 0
        job_id, job_dir = _job_dir(Workspace.load(), "agg")
    with working_dir(job_dir):
        cp = CanaryCommand("run")(".", capture_output=True, text=True, check=False)
    out = cp.stdout + cp.stderr
    assert cp.returncode == 0, out
    assert "Duplicate test exec paths" not in out
    assert "Rerunning agg from its directory in session" in out
    assert f"canary run {job_id[:7]}" in out
    assert "1 total" in out


def test_session_directory_paths_name_the_jobs_that_ran_there(tmp_path):
    from _canary.app.pathspec import classify_pathspec
    from _canary.testing import CanaryCommand

    (tmp_path / "suite").mkdir()
    (tmp_path / "suite" / "agg.pyt").write_text(AGGREGATE_PYT)
    with working_dir(tmp_path):
        assert CanaryCommand("run")("-w", "suite").returncode == 0
        workspace = Workspace.load()
        job_id, job_dir = _job_dir(workspace, "agg")
        (job_dir / "artifacts").mkdir(exist_ok=True)

        builder = classify_pathspec([str(job_dir / "artifacts")])
        assert builder.kind == "specids" and builder.specids == [job_id], builder.errors

        builder = classify_pathspec([str(job_dir.parent)])
        assert builder.kind == "specids" and len(builder.specids) == 3, builder.errors

        builder = classify_pathspec([str(workspace.sessions_dir)])
        assert any("name a job directory inside a session" in e for e in builder.errors)
