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
    assert "-b KEY=VALUE" in run and "--hpc-" not in run and "--repeat-until-pass" in run


def test_examples_are_a_literal_block_without_the_pad_marker(tmp_path):
    (tmp_path / "commands").mkdir()
    make_commands_docs(str(tmp_path))
    for page in (tmp_path / "commands").glob("*.rst"):
        assert "[pad]" not in page.read_text(), page.name
    info = (tmp_path / "commands" / "info.rst").read_text()
    assert "Examples::\n\n   canary info\n\n   canary info -s LATEST" in info
    add = (tmp_path / "commands" / "add.rst").read_text()
    assert "examples::\n\n   canary add -k fast tests   " in add
