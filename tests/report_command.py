# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""``canary report`` is an error stub; ``canary run --report X`` aliases ``--X``."""

import argparse

import pytest

import canary
from _canary.cli.report import Report
from _canary.cli.report import suggestion
from _canary.util.filesystem import working_dir

PASSING = """\
import canary

def test():
    pass

if __name__ == "__main__":
    test()
"""


@pytest.mark.parametrize(
    "argv,expected",
    [
        ("junit create -o x.xml", "Use: canary junit -o x.xml"),
        ("junit --output=x.xml", "Use: canary junit --output=x.xml"),
        ("json create", "Use: canary json"),
        ("markdown create --output-dir M --bogus", "Use: canary markdown --output-dir M"),
        ("html serve -o H", "Use: canary html --serve -o H"),
        ("html --serve", "Use: canary html --serve"),
        (
            "cdash post --url u --project p a.xml",
            "Use: canary cdash post --url u --project p a.xml",
        ),
        ("gitlab-mr create -a TOKEN --cdash-url u", "Use: canary gitlab-mr -a TOKEN --cdash-url u"),
    ],
)
def test_stub_suggests_the_replacement_command(argv, expected):
    assert suggestion(argv.split()) == expected


@pytest.mark.parametrize("argv", [[], ["nope", "create"]])
def test_stub_lists_the_replacements_without_a_known_format(argv):
    hint = suggestion(argv)
    for name in ("junit", "json", "html", "markdown", "cdash", "gitlab-mr"):
        assert f"canary {name}" in hint


def test_stub_fails_and_prints_the_suggestion(capsys):
    rc = Report().execute(argparse.Namespace(argv=["junit", "create", "-o", "x.xml"]))
    assert rc != 0
    assert "canary junit -o x.xml" in capsys.readouterr().err


def test_stub_from_the_command_line():
    cp = canary.CanaryCommand("report")(
        "junit", "create", "-o", "x.xml", capture_output=True, text=True
    )
    assert cp.returncode != 0
    assert "canary junit -o x.xml" in cp.stderr


def test_report_alias_sets_the_format_flag(tmp_path):
    (tmp_path / "a.pyt").write_text(PASSING)
    with working_dir(tmp_path):
        cp = canary.CanaryCommand("run")("--report", "junit", "--report", "none", ".")
        assert cp.returncode == 0, cp.stderr
        assert (tmp_path / "junit.xml").exists()
        assert not (tmp_path / "canary.json").exists()
        cp = canary.CanaryCommand("run")("--report", "bogus", ".", capture_output=True, text=True)
    assert cp.returncode != 0
    assert "unknown report format 'bogus'" in cp.stderr


def test_no_report_is_written_by_default(tmp_path):
    (tmp_path / "a.pyt").write_text(PASSING)
    with working_dir(tmp_path):
        cp = canary.CanaryCommand("run")(".")
    assert cp.returncode == 0, cp.stderr
    for name in ("junit.xml", "canary.json", "HTML", "MARKDOWN"):
        assert not (tmp_path / name).exists()
