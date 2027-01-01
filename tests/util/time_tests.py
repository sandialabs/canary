# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import pytest

from _canary.util.time import DurationError
from _canary.util.time import hhmmss
from _canary.util.time import pretty_seconds
from _canary.util.time import time_in_seconds


def isclose(a, b, rtol=1e-16, atol=1e-16):
    return abs(a - b) <= (atol + rtol * abs(b))


def test_pretty_seconds():
    assert pretty_seconds("4s") == "4.000s"
    assert pretty_seconds(4) == "4.000s"
    assert pretty_seconds("00:00:10") == "10.000s"
    ten_miliseconds = 0.01
    assert pretty_seconds(ten_miliseconds) == "10.000ms"
    assert pretty_seconds(1e-3 * ten_miliseconds) == "10.000us"
    assert pretty_seconds(1e-6 * ten_miliseconds) == "10.000ns"


def test_time_in_seconds():
    assert isclose(time_in_seconds("00:01:00"), 60)
    assert isclose(time_in_seconds("00:00:10"), 10)
    assert isclose(time_in_seconds("00:00:10.001"), 10.001)
    assert isclose(time_in_seconds("01:00:00"), 3600)
    assert isclose(time_in_seconds("1"), 1)
    assert isclose(time_in_seconds("1.0"), 1)
    assert isclose(time_in_seconds("1."), 1)
    assert isclose(time_in_seconds("1.e+00"), 1)
    assert isclose(time_in_seconds("+1.e+00"), 1)
    assert isclose(time_in_seconds("-1.e+00"), -1)
    assert isclose(time_in_seconds("-1.e0"), -1)
    assert isclose(time_in_seconds("1s"), 1)
    assert isclose(time_in_seconds("5s"), 5)
    assert isclose(time_in_seconds("1m"), 60)
    assert isclose(time_in_seconds("-1m"), -60)
    assert isclose(time_in_seconds("5m"), 5 * 60)
    assert isclose(time_in_seconds("1h"), 60 * 60)
    assert isclose(time_in_seconds("5h"), 5 * 60 * 60)
    assert isclose(time_in_seconds("1d"), 24 * 60 * 60)
    assert isclose(time_in_seconds("2d"), 2 * 24 * 60 * 60)
    assert isclose(time_in_seconds("1d23h15m"), 1 * 24 * 60 * 60 + 23 * 60 * 60 + 15 * 60)
    assert isclose(time_in_seconds(4000), 4000)
    assert isclose(time_in_seconds(400.0), 400.0)


def test_hhmmss_does_not_wrap_after_24_hours():
    assert hhmmss(25 * 3600) == "25:00:00"


def test_hhmmss_formats_large_elapsed_hours():
    assert hhmmss((49 * 3600) + (2 * 60) + 3) == "49:02:03"


def test_hhmmss_formats_none_as_placeholder():
    assert hhmmss(None) == "--:--:--"


def test_hhmmss_formats_sub_threshold_with_fractional_precision():
    assert hhmmss(1.25) == "00:00:01.25"


def test_hhmmss_rejects_negative_durations():
    with pytest.raises(ValueError, match="nonnegative duration"):
        hhmmss(-1)


@pytest.mark.parametrize(
    "text,seconds",
    [
        ("1:30", 90.0),
        ("01:30", 90.0),
        ("1:30.5", 90.5),
        ("-1:30", -90.0),
        ("90:00", 5400.0),
        ("1:30:00", 5400.0),
        ("100:00:00", 360000.0),
    ],
)
def test_clock_forms_are_minutes_and_seconds_or_hours_minutes_and_seconds(text, seconds):
    assert time_in_seconds(text) == seconds


def test_units_may_be_separated_only_by_whitespace():
    assert time_in_seconds("1h 30m") == 5400.0


@pytest.mark.parametrize("text", ["30m,run=2h", "1h junk 2m", "1h,30m"])
def test_text_between_units_is_an_error(text):
    """Regression: '30m,run=2h' was read as 2h30m, so --timeout queue=30m,run=2h set the
    queue timeout to 2h30m and dropped the run key."""
    with pytest.raises(DurationError, match="Invalid duration"):
        time_in_seconds(text)


@pytest.mark.parametrize("arg", ["inf", "INF", "infinity", float("inf")])
def test_an_infinite_duration(arg):
    assert time_in_seconds(arg) == float("inf")


@pytest.mark.parametrize("arg", ["nan", float("nan")])
def test_nan_is_not_a_duration(arg):
    with pytest.raises(DurationError, match="Invalid duration nan"):
        time_in_seconds(arg)
