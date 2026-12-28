# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""``canary find --testpaths``: a ``canary run -f`` file naming each test case found."""

import json
import os
import subprocess
import sys
from types import SimpleNamespace

import canary
from _canary.engine.engine import Engine
from _canary.generation import scanpaths as scanpaths_mod
from _canary.generation.scanpaths import read_testpaths_file
from _canary.testing import CanaryCommand
from _canary.workspace.workspace import Workspace

FOO = """\
import sys
import canary
canary.directives.parameterize("a,x", [(1, 0.5), (3, 1.5), (5, 2.5)])
def test():
    pass
if __name__ == "__main__":
    sys.exit(test())
"""

POST = """\
import sys
import canary
canary.directives.depends_on("foo.a=1.x=0.5")
def test():
    pass
if __name__ == "__main__":
    sys.exit(test())
"""


def suite(path):
    (path / "t").mkdir(parents=True)
    (path / "t" / "foo.pyt").write_text(FOO)
    (path / "t" / "post.pyt").write_text(POST)
    return path


def spec(root, path, name):
    return SimpleNamespace(file_root=root, file_path=path, name=name)


def test_document_names_each_case_with_roots_relative_to_the_file(tmp_path):
    specs = [
        spec(tmp_path / "suite", "t/foo.pyt", "foo.a=3.x=1.5"),
        spec(tmp_path / "suite", "t/foo.pyt", "foo.a=1.x=0.5"),
        spec("/elsewhere/tests", "b.pyt", "b"),
    ]
    document = scanpaths_mod.testpaths_document(specs, str(tmp_path), "how")
    assert document == {
        "description": "how",
        "testpaths": [
            {"root": "/elsewhere/tests", "paths": ["b.pyt::b"]},
            {"root": "suite", "paths": ["t/foo.pyt::foo.a=1.x=0.5", "t/foo.pyt::foo.a=3.x=1.5"]},
        ],
    }


def test_written_file_selects_the_cases_found(tmp_path, monkeypatch):
    root = suite(tmp_path / "suite")
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.chdir(out)
    found = [spec(root, "t/foo.pyt", "foo.a=3.x=1.5"), spec(root, "t/post.pyt", "post")]
    (out / "picked.json").write_text(json.dumps(scanpaths_mod.testpaths_document(found, str(out))))

    scanpaths = read_testpaths_file(str(out / "picked.json"))
    with canary.config.override():
        workspace = Workspace.create(out)
        specs = Engine(workspace).create_selection(tag=None, scanpaths=scanpaths)
    # post's dependency comes along, as for any selector
    assert sorted(s.name for s in specs) == ["foo.a=1.x=0.5", "foo.a=3.x=1.5", "post"]


def test_find_writes_a_testpaths_file_that_run_runs(tmp_path, monkeypatch):
    root = suite(tmp_path)
    monkeypatch.chdir(root)
    cp = CanaryCommand("find")(
        "--testpaths", "-p", "a>1", ".", check=False, capture_output=True, text=True
    )
    assert cp.returncode == 0, cp.stdout + cp.stderr
    document = json.loads((root / "testpaths.json").read_text())
    assert document["description"].startswith("Written by: canary")
    assert document["testpaths"] == [
        {"root": ".", "paths": ["t/foo.pyt::foo.a=3.x=1.5", "t/foo.pyt::foo.a=5.x=2.5"]}
    ]

    cp = CanaryCommand("run")(
        "-w", "-f", "testpaths.json", check=False, capture_output=True, text=True
    )
    assert cp.returncode == 0, cp.stdout + cp.stderr
    with canary.config.override():
        ran = Workspace.load(root).db.get_results_for_session(
            sorted(os.listdir(root / ".canary" / "sessions"))[-1]
        )
    assert sorted(row["spec_name"] for row in ran) == ["foo.a=3.x=1.5", "foo.a=5.x=2.5"]


def test_find_testpaths_takes_a_file_name(tmp_path, monkeypatch):
    root = suite(tmp_path)
    monkeypatch.chdir(root)
    cp = CanaryCommand("find")(
        "--testpaths", "mine.json", "t/foo.pyt", check=False, capture_output=True, text=True
    )
    assert cp.returncode == 0, cp.stdout + cp.stderr
    document = json.loads((root / "mine.json").read_text())
    paths = ["foo.pyt::foo.a=1.x=0.5", "foo.pyt::foo.a=3.x=1.5", "foo.pyt::foo.a=5.x=2.5"]
    assert document["testpaths"] == [{"root": "t", "paths": paths}]


def test_find_lists_only_the_case_named(tmp_path):
    suite(tmp_path)

    def find(case):
        return subprocess.run(
            [sys.executable, "-m", "canary", "find", f"t/foo.pyt::{case}"],
            cwd=tmp_path,
            capture_output=True,
            text=True,
        )

    assert find("foo.a=3").stdout.split() == ["#", str(tmp_path / "t"), "foo.a=3.x=1.5"]
    unknown = find("nope")
    assert unknown.returncode == 3 and "no matching test case" in unknown.stderr
