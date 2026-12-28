# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Canary writes times in ISO 8601 with a UTC offset."""

import random
import re
import time

from _canary.core.job import attempt_of
from _canary.core.timekeeper import Timekeeper
from _canary.util.time import isotime
from _canary.util.time import parse_isotime

ISO = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}[+-]\d\d:\d\d")


def test_a_time_has_its_offset_and_an_unset_one_is_null():
    assert ISO.fullmatch(isotime(time.time()) or "")
    assert isotime(-1.0) is None


def test_a_time_without_an_offset_is_local():
    now = time.time()
    text = isotime(now)
    assert text is not None
    assert parse_isotime(text) == parse_isotime(text[: len("2026-12-27T00:00:00.000000")])


def test_a_timekeeper_read_back_names_the_same_run():
    rng = random.Random(1)
    for _ in range(2000):
        written = Timekeeper()
        written.open(at=1.8e9 + rng.random() * 1e6)
        read = Timekeeper.__deserialize__(written.__serialize__())
        assert attempt_of(read._submitted) == attempt_of(written._submitted)
        assert read._started == -1.0


def test_a_timekeeper_with_unix_times_loads():
    old = Timekeeper.__deserialize__({"_submitted": 5.0, "_started": -1.0})
    assert (old._submitted, old._started) == (5.0, -1.0)
