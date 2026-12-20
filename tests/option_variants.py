# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""A test collected with and without ``-o`` options is two jobs with one name.

The options a job's generation used put it under their directory (``+a+b``) in its
session and in the results view, so both variants can be collected, selected, and run
together while the job name, ``exec_path``, and dependencies stay as they are.
"""

import json
import os
from pathlib import Path

import pytest

from _canary.core.jobspec import UnsafeParameterError
from _canary.core.jobspec import options_dirname
from _canary.core.jobspec import validate_options
from _canary.testing import CanaryCommand
from _canary.util.filesystem import working_dir
from _canary.workspace.workspace import Workspace

NO_COLOR = {**os.environ, "NO_COLOR": "1", "COLUMNS": "200", "CANARY_NO_PAGER": "1"}

SOLVE = """\
import sys
import canary
import canary_pyt
canary_pyt.directives.keywords("big", when="options=big")
def test():
    self = canary.get_instance()
    with open("out.txt", "w") as fh:
        fh.write("big" if "big" in self.keywords else "small")
if __name__ == "__main__":
    sys.exit(test())
"""

# Depends on solve, never asks about options, and reads its upstream as a sibling.
CHECK = """\
import sys
import canary_pyt
canary_pyt.directives.depends_on("solve")
def test():
    with open("../solve/out.txt") as fh:
        print(f"solve said {fh.read()}")
if __name__ == "__main__":
    sys.exit(test())
"""


def test_options_dirname_is_the_sorted_options():
    assert options_dirname(None) is None
    assert options_dirname([]) is None
    assert options_dirname(["spam", "baz", "spam"]) == "+baz+spam"


@pytest.mark.parametrize("option", ["a+b", "a/b", ".."])
def test_an_option_that_cannot_name_a_directory_is_rejected(option):
    with pytest.raises(UnsafeParameterError):
        validate_options([option])


def stored_specs(root: Path):
    return Workspace.load(root).db.load_specs()


def test_variants_collected_apart_run_together(tmp_path):
    (tmp_path / "t").mkdir()
    (tmp_path / "t" / "solve.pyt").write_text(SOLVE)
    (tmp_path / "t" / "check.pyt").write_text(CHECK)
    with working_dir(str(tmp_path)):
        assert CanaryCommand("init")(".").returncode == 0
        assert CanaryCommand("add")("./t").returncode == 0
        assert CanaryCommand("add")("-o", "big", "./t").returncode == 0

        # check never asks about -o, but its upstream does: it is a variant too.
        specs = stored_specs(tmp_path)
        variants = sorted((s.family, s.options or []) for s in specs)
        assert variants == [("check", []), ("check", ["big"]), ("solve", []), ("solve", ["big"])]
        assert all(str(s.exec_path) == s.family for s in specs)  # exec_path is unchanged
        # The +big check depends on the +big solve, the other on the other.
        for s in specs:
            if s.family == "check":
                assert [d.spec.options for d in s.dependencies] == [s.options]

        assert CanaryCommand("select")("both").returncode == 0
        cp = CanaryCommand("run")("both", check=False, capture_output=True, text=True)
        assert cp.returncode == 0, cp.stdout + cp.stderr

        # status tells the variants apart by their options.
        status = CanaryCommand("status")
        cp = status("--outcome", "all", capture_output=True, text=True, env=NO_COLOR)
        assert "check +big" in cp.stdout and "solve +big" in cp.stdout, cp.stdout
        cp = status("--json", "--outcome", "all", capture_output=True, text=True)
        records = sorted((r["name"], r["options"] or []) for r in json.loads(cp.stdout))
        assert records == [("check", []), ("check", ["big"]), ("solve", []), ("solve", ["big"])]

    (session,) = (tmp_path / ".canary" / "sessions").iterdir()
    for variant, said in (("", "small"), ("+big", "big")):
        out = (session / variant / "check" / "canary-out.txt").read_text()
        assert f"solve said {said}" in out
        assert (tmp_path / "TestResults" / variant / "check").is_dir()


def test_a_variant_rerun_alone_finds_its_upstream_from_the_earlier_session(tmp_path):
    (tmp_path / "t").mkdir()
    (tmp_path / "t" / "solve.pyt").write_text(SOLVE)
    (tmp_path / "t" / "check.pyt").write_text(CHECK)
    with working_dir(str(tmp_path)):
        assert CanaryCommand("run")("-o", "big", "./t").returncode == 0
        (check_id,) = [s.id for s in stored_specs(tmp_path) if s.family == "check"]
        cp = CanaryCommand("run")(check_id[:7], check=False, capture_output=True, text=True)
        assert cp.returncode == 0, cp.stdout + cp.stderr

    first, second = sorted((tmp_path / ".canary" / "sessions").iterdir())
    link = second / "+big" / "solve"
    assert link.is_symlink()
    assert link.resolve() == (first / "+big" / "solve").resolve()
    assert "solve said big" in (second / "+big" / "check" / "canary-out.txt").read_text()
