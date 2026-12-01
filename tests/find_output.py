# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Tests for ``canary find``'s listing output (``_canary.cli.find.page_columns``)."""

import sys

from _canary.cli import find
from _canary.util.rich import cstrip

GROUPS = {
    "/root/a": [("x.n=1", "x.\033[34mn=1\033[0m"), ("longer_name", "longer_name"), ("y", "y")],
    "/root/b": [("z", "z")],
}


def test_page_columns_piped_is_one_plain_item_per_line(capsys, monkeypatch):
    monkeypatch.setattr(sys.stdout, "isatty", lambda: False)
    find.page_columns(GROUPS)
    out = capsys.readouterr().out
    assert out.splitlines() == ["# /root/a", "x.n=1", "longer_name", "y", "# /root/b", "z"]


def test_page_columns_tty_aligns_columns_on_plain_width(capsys, monkeypatch):
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    monkeypatch.setenv("CANARY_NO_PAGER", "1")
    monkeypatch.setenv("COLUMNS", "30")
    find.page_columns(GROUPS)
    lines = capsys.readouterr().out.splitlines()
    assert "\033[34mn=1\033[0m" in lines[1]
    plain = [cstrip(line) for line in lines]
    assert "/root/a" in plain[0] and plain[0].startswith("─")
    # colwidth = len("longer_name") + 2 = 13 -> 2 columns in 30
    assert plain[1] == "x.n=1        longer_name"
    assert plain[2] == "y"
    assert "/root/b" in plain[3]
    assert plain[4] == "z"
