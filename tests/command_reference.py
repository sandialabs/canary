# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""The generated command reference pages."""

from _canary.cli.commands import make_commands_docs


def test_the_run_page_lists_the_options_plugins_add(tmp_path):
    (tmp_path / "commands").mkdir()
    make_commands_docs(str(tmp_path))
    run = (tmp_path / "commands" / "run.rst").read_text()
    assert "--only" in run
    assert "--hpc-batch-spec" in run and "--repeat-until-pass" in run
