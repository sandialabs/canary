# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""``canary tag`` names workspace tests; the workspace's tests are what a bare run runs."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

import canary
from _canary.testing import CanaryCommand
from _canary.workspace.workspace import Workspace

PYT = """\
import sys
import canary
canary.directives.keywords("{keyword}")
canary.directives.parameterize("n", [1, 2, 3])
def test():
    pass
if __name__ == "__main__":
    sys.exit(test())
"""


@pytest.fixture
def suite(tmp_path, monkeypatch):
    (tmp_path / "t").mkdir()
    (tmp_path / "t" / "fast.pyt").write_text(PYT.format(keyword="fast"))
    (tmp_path / "t" / "slow.pyt").write_text(PYT.format(keyword="slow"))
    monkeypatch.chdir(tmp_path)
    return tmp_path


def canary_cmd(*args, returns=0):
    cp = CanaryCommand(args[0])(*args[1:], check=False, capture_output=True, text=True)
    assert cp.returncode == returns, cp.stdout + cp.stderr
    return cp


def stored(root):
    with canary.config.override():
        return sorted(spec.name for spec in Workspace.load(root).db.load_specs())


def latest_session_ran(root):
    with canary.config.override():
        workspace = Workspace.load(root)
        session = sorted(os.listdir(root / ".canary" / "sessions"))[-1]
        return sorted(row["spec_name"] for row in workspace.db.get_results_for_session(session))


def tag_counts(root):
    with canary.config.override():
        return Workspace.load(root).db.tag_counts()


def test_collect_then_a_bare_run_runs_what_was_collected(suite):
    canary_cmd("add", "-k", "fast", "-p", "n<3", "t")
    assert stored(suite) == ["fast.n=1", "fast.n=2"]
    canary_cmd("run")
    assert latest_session_ran(suite) == ["fast.n=1", "fast.n=2"]
    canary_cmd("add", "t/slow.pyt::slow.n=3")
    canary_cmd("run")  # what passed already does not run again
    assert latest_session_ran(suite) == ["slow.n=3"]
    assert tag_counts(suite) == {}


def test_a_run_of_paths_keeps_only_what_it_selects_and_makes_no_tag(suite):
    canary_cmd("run", "-k", "slow", "t")
    assert stored(suite) == ["slow.n=1", "slow.n=2", "slow.n=3"]
    assert tag_counts(suite) == {}


def test_run_tag_still_works_with_a_deprecation_warning(suite):
    cp = canary_cmd("run", "--tag", "f", "-k", "fast", "-p", "n=2", "t")
    assert "canary run --tag is deprecated" in cp.stdout + cp.stderr
    assert tag_counts(suite) == {"f": 1}


def tagged(root, tag):
    with canary.config.override():
        return sorted(spec.name for spec in Workspace.load(root).db.load_specs_by_tagname(tag))


def test_tag_takes_the_pathspec_of_run(suite):
    canary_cmd("add", "t")
    fast = ["fast.n=1", "fast.n=2", "fast.n=3"]
    (suite / "paths.json").write_text('{"testpaths": [{"root": "t", "paths": ["slow.pyt"]}]}')
    canary_cmd("tag", "dir", "t")
    canary_cmd("tag", "file", "t/fast.pyt")
    canary_cmd("tag", "case", "t/fast.pyt::fast.n=2", "t/slow.pyt")
    canary_cmd("tag", "-f", "paths.json", "listed")
    canary_cmd("tag", "-p", "n<3", "filtered", "t/fast.pyt")
    canary_cmd("tag", "combined", "dir", "and", "not", "listed")
    assert len(tagged(suite, "dir")) == 6
    assert tagged(suite, "file") == tagged(suite, "combined") == fast
    assert tagged(suite, "case") == ["fast.n=2", "slow.n=1", "slow.n=2", "slow.n=3"]
    assert tagged(suite, "listed") == ["slow.n=1", "slow.n=2", "slow.n=3"]
    assert tagged(suite, "filtered") == ["fast.n=1", "fast.n=2"]


def test_tag_refuses_paths_with_no_added_tests(suite):
    canary_cmd("add", "t/fast.pyt")
    cp = canary_cmd("tag", "x", "t/fast.pyt::fast.n=9", "t/slow.pyt", "t/fast.pyt", returns=3)
    for path in ("t/fast.pyt::fast.n=9", "t/slow.pyt"):
        assert str(suite / path) in cp.stdout + cp.stderr
    assert "canary add" in cp.stdout + cp.stderr
    canary_cmd("tag", "x", "git@.", returns=3)
    assert tag_counts(suite) == {} and len(stored(suite)) == 3


def test_tag_needs_a_pathspec_or_a_filter(suite):
    canary_cmd("add", "t")
    assert "canary tag x ." in canary_cmd("tag", "x", returns=3).stderr
    canary_cmd("tag", "-f", "paths.json", returns=3)
    canary_cmd("tag", "x", ".")
    canary_cmd("tag", "-d", "x", "t", returns=3)
    assert tag_counts(suite) == {"x": 6}


def test_tag_keeps_what_the_tests_in_a_path_depend_on(suite):
    (suite / "t2").mkdir()
    (suite / "t2" / "next.pyt").write_text(
        'import canary\ncanary.directives.keywords("post")\n'
        'canary.directives.depends_on("fast.n=1")\n'
    )
    canary_cmd("add", "t", "t2")
    canary_cmd("tag", "file", "t/fast.pyt")
    canary_cmd("tag", "stage2", "t2")
    canary_cmd("tag", "-k", "post", "filtered", "t2")
    assert tagged(suite, "stage2") == tagged(suite, "filtered") == ["fast.n=1", "next"]
    canary_cmd("tag", "-k", "fast", "none", "t2", returns=1)  # only the dependency matches
    canary_cmd("tag", "job", "next")  # a job's name is that job
    canary_cmd("tag", "cut", "stage2", "and", "not", "file")
    assert tagged(suite, "job") == tagged(suite, "cut") == ["next"]
    canary_cmd("info", "-t", "job")
    canary_cmd("select", "--from", "job", "same")
    assert tagged(suite, "same") == ["next"]


def test_tag_leaves_out_tests_whose_file_is_gone(suite):
    (suite / "t" / "gone.pyt").write_text(
        'import canary\ncanary.directives.depends_on("slow.n=1")\n'
    )
    canary_cmd("add", "t")
    (suite / "t" / "gone.pyt").unlink()
    canary_cmd("add", "t")
    canary_cmd("tag", "-k", "fast", "fast", "t")
    assert tagged(suite, "fast") == ["fast.n=1", "fast.n=2", "fast.n=3"]


def test_tag_keeps_the_tests_with_a_result(suite):
    (suite / "t" / "bad.pyt").write_text(PYT.format(keyword="bad").replace("pass", "return 1"))
    subprocess.run([sys.executable, "-m", "canary", "run", "t"], check=False)
    canary_cmd("tag", "broken", "FAILED")
    assert tagged(suite, "broken") == ["bad.n=1", "bad.n=2", "bad.n=3"]


def test_tag_names_lists_renames_and_deletes(suite):
    canary_cmd("add", "t")
    cp = canary_cmd("tag")
    assert "No tags" in cp.stdout + cp.stderr
    canary_cmd("tag", "-k", "fast", "-p", "n>1", "fast_big")
    canary_cmd("tag", "-k", "slow", "slow")
    assert tag_counts(suite) == {"fast_big": 2, "slow": 3}
    listing = canary_cmd("tag").stdout.splitlines()
    assert listing[0].split() == ["TAG", "TESTS", "CREATED", "MADE", "BY", "MESSAGE"]
    assert [line.split()[:2] for line in listing[1:]] == [["fast_big", "2"], ["slow", "3"]]
    assert listing[1].endswith("canary tag -k fast -p 'n>1' fast_big")
    canary_cmd("tag", "--move", "fast_big", "fb")
    assert canary_cmd("tag").stdout.splitlines()[1].endswith("-p 'n>1' fast_big")  # kept
    canary_cmd("run", "fb")
    assert latest_session_ran(suite) == ["fast.n=2", "fast.n=3"]
    canary_cmd("tag", "-d", "fb")
    assert tag_counts(suite) == {"slow": 3}
    assert len(stored(suite)) == 6  # deleting a tag keeps its tests


def test_tag_only_chooses_among_the_workspace_s_tests(suite):
    canary_cmd("add", "-k", "slow", "t")
    cp = canary_cmd("tag", "-k", "fast", "none", returns=1)
    assert "'none' was not created" in cp.stderr + cp.stdout
    assert tag_counts(suite) == {}
    canary_cmd("tag", "slow", "t")
    cp = canary_cmd("tag", "--force", "-k", "fast", "slow", returns=1)
    assert (
        "'slow' was left unchanged (remove it with 'canary tag -d slow')" in cp.stderr + cp.stdout
    )
    assert tag_counts(suite) == {"slow": 3}
    canary_cmd("tag", "-d", "slow")
    cp = canary_cmd("tag", "--move", "nope", "other", returns=3)
    assert "No selection for tag 'nope' found" in cp.stderr


def test_tag_metadata_follows_a_rename(suite):
    canary_cmd("add", "t")
    canary_cmd("tag", "-k", "fast", "a")
    canary_cmd("tag", "--move", "a", "b")
    with canary.config.override():
        meta = Workspace.load(suite).db.get_selection_metadata("b")
    assert meta["tag"] == "b" and meta["keyword_exprs"] == ["fast"]


@pytest.mark.skipif(sys.version_info[:2] <= (3, 11), reason="Fails on older python")
def test_select_still_works_with_a_deprecation_warning(suite):
    canary_cmd("init", ".")
    cp = canary_cmd("select", "s", "-k", "slow", "t")
    assert "canary select is deprecated" in cp.stdout + cp.stderr
    assert tag_counts(suite) == {"s": 3}
    assert operations(suite)[-1] == ("select", ["canary", "select", "s", "-k", "slow", "t"])


def test_collect_still_works_with_a_deprecation_warning(suite):
    cp = canary_cmd("collect", "-k", "slow", "t")
    assert (
        "canary collect is deprecated and will be removed in 2027: use 'canary add'"
        in cp.stdout + cp.stderr
    )
    assert operations(suite)[-1] == ("add", ["canary", "collect", "-k", "slow", "t"])
    canary_cmd("tag", "s", "t")
    assert tag_counts(suite) == {"s": 3}


def test_collect_is_hidden_from_canary_help():
    lines = canary_cmd("-h").stdout.splitlines()
    commands = {line.split()[0] for line in lines if line.startswith("  ") and line.split()}
    assert "add" in commands
    assert "collect" not in commands


def operations(root):
    with canary.config.override():
        return [(op["command"], op["argv"]) for op in Workspace.load(root).db.get_operations()]


def test_canary_log_journals_add_and_every_tag_command(suite):
    canary_cmd("add", "t")
    canary_cmd("tag", "all", "t")
    canary_cmd("tag", "-k", "fast or slow", "both")
    canary_cmd("tag", "--move", "both", "either")
    canary_cmd("tag", "-d", "either")
    assert operations(suite) == [
        ("add", ["canary", "add", "t"]),
        ("tag", ["canary", "tag", "all", "t"]),
        ("tag", ["canary", "tag", "-k", "fast or slow", "both"]),
        ("tag", ["canary", "tag", "--move", "both", "either"]),
        ("tag", ["canary", "tag", "-d", "either"]),
    ]
    log = canary_cmd("log").stdout
    assert "canary tag -k 'fast or slow' both" in log
    listing = canary_cmd("tag").stdout.splitlines()
    assert listing[1].endswith("canary tag all t")


def test_a_tag_has_one_message(suite):
    canary_cmd("add", "t")
    canary_cmd("tag", "-m", "why\nand how", "a", "t/fast.pyt")

    def listed():
        (_, row) = canary_cmd("tag").stdout.splitlines()
        return row

    assert listed().endswith("t/fast.pyt  why")
    with canary.config.override():
        before = Workspace.load(suite).db.get_selection_metadata("a")
    canary_cmd("tag", "-m", "what happened", "a")
    with canary.config.override():
        after = Workspace.load(suite).db.get_selection_metadata("a")
    assert after["created_on"] == before["created_on"]
    assert after["message"]["text"] == "what happened"
    assert after["message"]["author"] and after["message"]["date"]
    assert len(tagged(suite, "a")) == 3
    canary_cmd("tag", "--move", "a", "b")
    assert listed().endswith("t/fast.pyt  what happened")


def test_a_message_needs_a_tag(suite):
    canary_cmd("add", "t")
    canary_cmd("tag", "-m", "x", returns=3)
    canary_cmd("tag", "-m", "x", "new", returns=3)
    assert tag_counts(suite) == {}


def test_a_tag_is_fixed_unless_forced(suite):
    canary_cmd("add", "t")
    canary_cmd("tag", "-k", "slow", "s")
    cp = canary_cmd("tag", "-k", "fast", "s", returns=3)
    assert "--force" in cp.stdout + cp.stderr
    assert tagged(suite, "s") == ["slow.n=1", "slow.n=2", "slow.n=3"]
    canary_cmd("tag", "--force", "-k", "fast", "s")
    assert tagged(suite, "s") == ["fast.n=1", "fast.n=2", "fast.n=3"]


PASS_BODY = """\
def test():
    return 0
"""


def test_info_tag_prints_its_metadata_as_written(tmp_path: Path) -> None:

    (tmp_path / "check.pyt").write_text(
        'import canary\ncanary.directives.keywords("fast")\n' + PASS_BODY
    )

    def canary(*args: str, **env: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "-m", "canary", *args],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            env=os.environ | env,
        )

    assert canary("add", ".").returncode == 0
    assert canary("tag", "-k", "fast", "fast").returncode == 0
    run = canary("info", "-t", "fast", FORCE_COLOR="1", CANARY_NO_PAGER="1", COLUMNS="100")
    assert run.returncode == 0, run.stderr
    header = run.stdout.split("Test specs")[0]
    assert "Created on: 20" in header and "\033[" not in header, header
