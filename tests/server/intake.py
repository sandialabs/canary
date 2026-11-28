# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Taking inbox files: only a caller's own regular file is read, and nothing stalls the server."""

import getpass
import json
import os
import threading

import pytest

from _canary.service.fs import inbox
from _canary.service.fs.testing import drop
from _canary.service.fs.testing import read_json
from _canary.service.fs.testing import request_dir
from _canary.service.fs.testing import server_dir

HELP = {"path": "/canary/help"}


@pytest.fixture
def sdir(root):
    inbox.make_dirs(root)
    return server_dir(root)


def _reason(sdir, name):
    return (sdir / "rejected" / f"{name}.reason").read_text()


def _take_all(root, timeout=10.0):
    """Run accept_inbox in a thread; fail if it does not return within *timeout*."""
    thread = threading.Thread(target=inbox.accept_inbox, args=(root,), daemon=True)
    thread.start()
    thread.join(timeout)
    assert not thread.is_alive(), "accept_inbox blocked"


def test_a_regular_file_is_accepted_as_its_owners(root, sdir):
    drop(root, "mine", HELP)
    _take_all(root)
    assert read_json(request_dir(root, "mine") / "result.json")["user"] == getpass.getuser()
    assert not list((sdir / "inbox").iterdir()) and not list((sdir / "accepting").iterdir())


def test_a_fifo_is_rejected_without_blocking_the_server(root, sdir):
    os.mkfifo(sdir / "inbox" / "pipe.json")
    drop(root, "after", HELP)
    _take_all(root)
    assert "not a regular file" in _reason(sdir, "pipe.json")
    assert not request_dir(root, "pipe").exists()
    assert read_json(request_dir(root, "after") / "result.json")["state"] == "done"


def test_a_symbolic_link_is_rejected_and_its_target_is_not_read(root, sdir, tmp_path):
    target = tmp_path / "someone-elses.json"
    target.write_text(json.dumps(HELP))
    os.symlink(target, sdir / "inbox" / "link.json")
    os.symlink(tmp_path / "missing", sdir / "inbox" / "dangling.json")
    _take_all(root)
    assert "symbolic link" in _reason(sdir, "link.json")
    assert "symbolic link" in _reason(sdir, "dangling.json")
    assert not request_dir(root, "link").exists() and target.exists()


def test_a_hard_link_is_rejected(root, sdir, tmp_path):
    target = tmp_path / "someone-elses.json"
    target.write_text(json.dumps(HELP))
    os.link(target, sdir / "inbox" / "hard.json")
    _take_all(root)
    assert "2 links" in _reason(sdir, "hard.json")
    assert not request_dir(root, "hard").exists()


def test_an_oversized_envelope_is_rejected_unread(root, sdir):
    big = {**HELP, "request": {}, "env": {"X": "x" * inbox.MAX_ENVELOPE_BYTES}}
    drop(root, "big", big)
    _take_all(root)
    assert "an envelope is at most" in _reason(sdir, "big.json")
    assert not request_dir(root, "big").exists()


def test_a_file_swapped_while_being_accepted_is_rejected(root, sdir, monkeypatch):
    drop(root, "swap", HELP)
    real_open = inbox.open_envelope

    def open_then_swap(path):
        fd = real_open(path)
        replacement = path.with_name("other.json.tmp")
        replacement.write_text(json.dumps({"path": "/canary/schema"}))
        os.replace(replacement, path)  # the name now names another file
        return fd

    monkeypatch.setattr(inbox, "open_envelope", open_then_swap)
    inbox.take(root, sdir / "inbox" / "swap.json")
    assert "replaced" in _reason(sdir, "swap.json")
    assert not request_dir(root, "swap").exists()


def test_a_planted_reason_link_is_replaced_not_written_through(root, sdir, tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("precious\n")
    os.symlink(victim, sdir / "rejected" / "pipe.json.reason")
    os.mkfifo(sdir / "inbox" / "pipe.json")
    _take_all(root)
    assert victim.read_text() == "precious\n"
    reason = sdir / "rejected" / "pipe.json.reason"
    assert not reason.is_symlink() and "not a regular file" in reason.read_text()


def test_recovery_refuses_a_link_left_in_accepting(root, sdir, tmp_path):
    target = tmp_path / "someone-elses.json"
    target.write_text(json.dumps(HELP))
    os.symlink(target, sdir / "accepting" / "left.json")
    inbox.recover(root)
    assert "symbolic link" in _reason(sdir, "left.json")
    assert not request_dir(root, "left").exists()
