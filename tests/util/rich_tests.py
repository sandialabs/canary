# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Rendering messages that mix Rich markup with bracketed data."""

import logging
import sys

import pytest

from _canary.util import logging as canary_logging
from _canary.util.rich import colorize


@pytest.mark.parametrize(
    "message,plain",
    [
        ("/work/[abc]/file", "/work/[abc]/file"),
        ("see [ok] and [bold]this[/]", "see [ok] and this"),
        ("failed [/tmp/x/y.log]", "failed [/tmp/x/y.log]"),
        ("got [/bold] here", "got [/bold] here"),
        ("[/]", "[/]"),
        ("[bold blue]3 total[/bold blue]: ok", "3 total: ok"),
        ("a \\[literal] b", "a [literal] b"),
        ("./a:b: no such file", "./a:b: no such file"),
        ("[bold]./a:b:[/] no such file", "./a:b: no such file"),
    ],
)
def test_bracketed_data_is_kept_and_styles_still_apply(message, plain):
    assert colorize(message, color=False) == plain


def test_a_style_still_renders_beside_bracketed_data():
    assert colorize("[bold]Run[/] [abc]", color=True) == "\x1b[1mRun\x1b[0m [abc]"


def test_a_log_message_with_bracketed_data_is_emitted():
    record = logging.LogRecord("canary", logging.INFO, __file__, 1, "failed [/tmp/x.log]", (), None)
    formatter = canary_logging.Formatter(color=False)
    assert formatter.format(record).endswith("failed [/tmp/x.log]")


def test_a_traceback_is_not_markup():
    try:
        raise ValueError("x[i]")
    except ValueError:
        record = logging.LogRecord(
            "canary", logging.ERROR, __file__, 1, "[bold]failed[/]", (), sys.exc_info()
        )
    text = canary_logging.Formatter(color=False).format(record)
    assert text.startswith("[error] failed\n")
    assert text.endswith("ValueError: x[i]")
