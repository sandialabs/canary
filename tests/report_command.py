# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""``canary report FORMAT`` runs ``canary FORMAT``; ``canary run --report X`` aliases ``--X``."""

import pytest

import canary
from _canary.util.filesystem import working_dir

PASSING = """\
import canary

def test():
    pass

if __name__ == "__main__":
    test()
"""


@pytest.mark.parametrize(
    "argv,output",
    [
        (["junit", "-o", "x.xml"], "x.xml"),
        (["junit", "create", "-o", "x.xml"], "x.xml"),
        (["json", "create", "--output=x.json"], "x.json"),
        (["markdown", "create", "-o", "M"], "M"),
        (["html", "create", "-o", "H"], "H/index.html"),
    ],
)
def test_report_runs_the_format_command(tmp_path, argv, output):
    (tmp_path / "a.pyt").write_text(PASSING)
    with working_dir(tmp_path):
        assert canary.CanaryCommand("run", in_process=True)(".").returncode == 0
        cp = canary.CanaryCommand("report", in_process=True)(*argv, capture_output=True, text=True)
    assert cp.returncode == 0, cp.stderr
    assert (tmp_path / output).exists()
    assert f"use canary {argv[0]}" in cp.stdout + cp.stderr


def test_report_parses_every_format():
    for argv in (["cdash", "create", "-h"], ["gitlab-mr", "create", "-h"], ["html", "serve", "-h"]):
        cp = canary.CanaryCommand("report", in_process=True)(*argv, capture_output=True, text=True)
        assert cp.returncode == 0, (argv, cp.stderr)


def test_report_rejects_an_unknown_format():
    cp = canary.CanaryCommand("report", in_process=True)("nope", capture_output=True, text=True)
    assert cp.returncode != 0


def test_report_alias_sets_the_format_flag(tmp_path):
    (tmp_path / "a.pyt").write_text(PASSING)
    with working_dir(tmp_path):
        cp = canary.CanaryCommand("run", in_process=True)(
            "--report", "junit", "--report", "none", ".", capture_output=True, text=True
        )
        assert cp.returncode == 0, cp.stderr
        assert "canary run --report junit is deprecated" in cp.stderr
        assert (tmp_path / "junit.xml").exists()
        assert not (tmp_path / "canary.json").exists()
        cp = canary.CanaryCommand("run", in_process=True)(
            "--report", "bogus", ".", capture_output=True, text=True
        )
    assert cp.returncode != 0
    assert "unknown report format 'bogus'" in cp.stderr


def test_no_report_is_written_by_default(tmp_path):
    (tmp_path / "a.pyt").write_text(PASSING)
    with working_dir(tmp_path):
        cp = canary.CanaryCommand("run", in_process=True)(".")
    assert cp.returncode == 0, cp.stderr
    for name in ("junit.xml", "canary.json", "HTML", "MARKDOWN"):
        assert not (tmp_path / name).exists()
