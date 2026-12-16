# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import os

import pytest

from _canary.util import multiprocessing as mp

_STATE = {"value": "unset"}


def _report(i):
    return i, _STATE["value"], os.getpid()


def _never(*args):
    raise AssertionError("an inheriting worker does not run the initializer")


def test_starmap_inherit_forks_workers_with_this_process_state(monkeypatch):
    monkeypatch.setattr(mp, "fork_is_safe", lambda: True)
    monkeypatch.setitem(_STATE, "value", "set in the parent")
    args = [(i,) for i in range(mp.multiprocess_threshold)]
    results = mp.starmap(_report, args, processes=2, initializer=_never, inherit=True)
    assert [r[0] for r in results] == list(range(len(args)))
    assert {r[1] for r in results} == {"set in the parent"}
    assert os.getpid() not in {r[2] for r in results}


def test_fork_is_unsafe_with_other_threads(monkeypatch):
    if not mp.fork_is_safe() and mp.threading.active_count() == 1:
        pytest.skip("fork is not available here")
    monkeypatch.setattr(mp.threading, "active_count", lambda: 2)
    assert not mp.fork_is_safe()
