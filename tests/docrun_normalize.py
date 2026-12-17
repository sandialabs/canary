# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import getpass
import socket
import sys
from pathlib import Path

import pytest

pytest.importorskip("sphinx")
sys.path.insert(0, str(Path(__file__).parents[1] / "docs/source/lib/python/sphinxext"))
import docrun


def test_normalize_output_hides_the_machine_that_built_the_docs(tmp_path):
    user, host = getpass.getuser(), socket.gethostname()
    output = (
        f"-rw-r--r--+ 1 {user} staff 1368 Dec 17 08:04 {tmp_path}/examples/copy.txt\n"
        f"lrwxrwxrwx  1 {user} {user}   50 Dec 17 08:04 link.txt -> {tmp_path}/link.txt\n"
        f"nodename: {host}\n"
    )
    assert docrun._normalize_output(output, tmp_path) == (
        "-rw-r--r--+ 1 user group 1368 Dec 17 08:04 /home/user/examples/copy.txt\n"
        "lrwxrwxrwx  1 user group   50 Dec 17 08:04 link.txt -> /home/user/link.txt\n"
        "nodename: host\n"
    )


def test_normalize_output_leaves_words_that_only_contain_the_user_name(tmp_path):
    user = getpass.getuser()
    if len(user) < 3:
        pytest.skip("short user names are not replaced")
    text = f"x{user} {user}x {user}-dir"
    assert docrun._normalize_output(text, tmp_path) == text
