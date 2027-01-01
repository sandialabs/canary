# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Time and duration utilities for canary.

Provides ``Duration`` (Go-style duration string parsing/formatting),
``hhmmss`` (HH:MM:SS formatter), ``pretty_seconds`` (auto-scaled time string),
``time_in_seconds`` (coerce any time representation to float seconds), and
``strftimestamp``/``timestamp`` helpers.
"""

import math
import re
import time
from datetime import datetime
from datetime import timedelta
from typing import Callable


def strftimestamp(timestamp: float, fmt: str = "%b %d %H:%M") -> str:
    """Format a UNIX timestamp as a human-readable local time string.

    Args:
        timestamp: UNIX epoch seconds.
        fmt: ``strftime`` format string (default ``"%b %d %H:%M"``).

    Returns:
        Formatted string with the local timezone name appended.
    """
    return datetime.fromtimestamp(timestamp).astimezone().strftime(f"{fmt} %Z")


def now() -> datetime:
    """The current local time, with its UTC offset."""
    return datetime.now().astimezone()


def isotime(at: float) -> str | None:
    """The Unix time *at* as Canary writes times: local, in ISO 8601, with the UTC offset.
    ``None`` for a negative one, which stands for a time not known."""
    if at < 0:
        return None
    # Rounded as attempt_of() rounds a job's submission, which identifies its run.
    seconds, microseconds = divmod(round(at * 1e6), 1_000_000)
    when = datetime.fromtimestamp(seconds).astimezone().replace(microsecond=microseconds)
    return when.isoformat(timespec="microseconds")


def parse_isotime(text: str) -> datetime:
    """Parse an ISO 8601 time.  One without an offset, as written before 27.1, is taken as local."""
    return datetime.fromisoformat(text).astimezone()


def timestamp(local: bool = True) -> float:
    """Return the current time as a UNIX timestamp.

    Args:
        local: If ``True`` (default), use local time; otherwise use UTC.

    Returns:
        Current time in seconds since the epoch.
    """
    return time.mktime(time.localtime()) if local else time.time()


def time_in_seconds(arg: int | float | str) -> float:
    """Coerce a time value to seconds as a float.

    Accepts numeric types directly, ``inf`` or ``infinity``, or a duration string parseable
    by ``Duration.from_str``.  A NaN is a :class:`DurationError`.

    Args:
        arg: Numeric seconds or a duration string (e.g. ``"1h30m"``).

    Returns:
        Duration in seconds.
    """
    if isinstance(arg, (float, int)):
        if math.isnan(arg):
            raise DurationError(f"Invalid duration {arg}")
        return float(arg)
    if arg.lower() in ("inf", "infinity"):
        return math.inf
    duration = Duration.from_str(arg)
    return duration.total_seconds()


def hhmmss(seconds: float | None, threshold: float = 2.0) -> str:
    """Format ``seconds`` as elapsed ``HH:MM:SS``.

    Unlike datetime-based formatting, this treats ``seconds`` as a duration and
    does not wrap after 24 hours.

    Args:
        seconds: Duration in seconds, or ``None`` to return a placeholder.
        threshold: Seconds below which fractional precision is included.

    Returns:
        Formatted duration string, or ``"--:--:--"`` when ``seconds`` is
        ``None``.
    """
    if seconds is None:
        return "--:--:--"

    if seconds < 0:
        raise ValueError(f"hhmmss requires a nonnegative duration; got {seconds!r}")

    if seconds < threshold:
        whole = int(seconds)
        frac = seconds - whole
        hours, rem = divmod(whole, 3600)
        minutes, secs = divmod(rem, 60)

        # Preserve the previous apparent behavior of two fractional digits:
        # old code used "%f"[:-4].
        centiseconds = int(frac * 100)
        return f"{hours:02d}:{minutes:02d}:{secs:02d}.{centiseconds:02d}"

    total_seconds = int(seconds)
    hours, rem = divmod(total_seconds, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def pretty_seconds_formatter(seconds: int | float) -> Callable:
    """Return a formatting callable that scales a duration to the most appropriate unit.

    Args:
        seconds: Reference duration used to choose the unit (s, ms, us, or ns).

    Returns:
        A callable that accepts a number of seconds and returns a formatted string.
    """
    multiplier: float
    unit: str
    if seconds >= 1:
        multiplier, unit = 1, "s"
    elif seconds >= 1e-3:
        multiplier, unit = 1e3, "ms"
    elif seconds >= 1e-6:
        multiplier, unit = 1e6, "us"
    else:
        multiplier, unit = 1e9, "ns"
    return lambda s: "%.3f%s" % (multiplier * s, unit)


def pretty_seconds(seconds: str | int | float) -> str:
    """Seconds to string with appropriate units

    Arguments:
        seconds (float): Number of seconds

    Returns:
        str: Time string with units
    """
    if isinstance(seconds, str):
        seconds = time_in_seconds(seconds)
    return pretty_seconds_formatter(seconds)(seconds)
    # -*- coding: UTF-8 -*-


class Duration:
    """Support for GO lang's duration format"""

    _nanosecond_size = 1
    _microsecond_size = 1000 * _nanosecond_size
    _millisecond_size = 1000 * _microsecond_size
    _second_size = 1000 * _millisecond_size
    _minute_size = 60 * _second_size
    _hour_size = 60 * _minute_size
    _day_size = 24 * _hour_size
    _week_size = 7 * _day_size
    _month_size = 30 * _day_size
    _year_size = 365 * _day_size

    units = {
        "ns": _nanosecond_size,
        "us": _microsecond_size,
        "µs": _microsecond_size,
        "μs": _microsecond_size,
        "ms": _millisecond_size,
        "s": _second_size,
        "m": _minute_size,
        "h": _hour_size,
        "d": _day_size,
        "w": _week_size,
        "mm": _month_size,
        "y": _year_size,
    }

    _re = re.compile(r"([\d\.]+)([a-zµμ]+)")

    @staticmethod
    def from_str(duration: str) -> timedelta:
        """Parse a duration string to a datetime.timedelta"""

        original = duration

        if not duration:
            return timedelta()
        elif duration in ("0", "+0", "-0"):
            return timedelta()

        sign = 1
        if duration[0] in "+-":
            sign = -1 if duration[0] == "-" else 1
            duration = duration[1:]

        if re.search(r"(?xm)(?:\s|^)([-+]*(?:\d+\.\d*|\.?\d+)(?:[eE][-+]?\d+)?)(?=\s|$)", duration):
            return timedelta(seconds=sign * float(duration))
        elif re.search(r"^\d+:\d{1,2}:\d{1,2}(\.\d+)?$", duration):
            hours, minutes, seconds = [float(_) for _ in duration.split(":")]
            units = Duration.units
            microseconds = hours * units["h"] + minutes * units["m"] + seconds * units["s"]
            return timedelta(microseconds=sign * microseconds / Duration._microsecond_size)
        elif re.search(r"^\d+:\d{1,2}(\.\d+)?$", duration):
            minutes, seconds = [float(_) for _ in duration.split(":")]
            units = Duration.units
            microseconds = minutes * units["m"] + seconds * units["s"]
            return timedelta(microseconds=sign * microseconds / Duration._microsecond_size)

        matches = list(Duration._re.finditer(duration))
        if not matches:
            raise DurationError("Invalid duration {}".format(original))
        if matches[0].start() != 0 or matches[-1].end() != len(duration):
            raise DurationError("Extra chars at start or end of duration {}".format(original))
        for before, after in zip(matches, matches[1:]):
            if duration[before.end() : after.start()].strip():
                raise DurationError("Invalid duration {}".format(original))

        total = 0.0
        for match in matches:
            value, unit = match.groups()
            if unit not in Duration.units:
                raise DurationError("Unknown unit {} in duration {}".format(unit, original))
            try:
                total += float(value) * Duration.units[unit]
            except Exception as exc:
                raise DurationError(
                    "Invalid value {} in duration {}".format(value, original)
                ) from exc

        microseconds = total / Duration._microsecond_size
        return timedelta(microseconds=sign * microseconds)

    @staticmethod
    def to_str(delta: timedelta, extended: bool = False) -> str:
        """Format a datetime.timedelta to a duration string"""

        total_seconds = delta.total_seconds()
        sign = "-" if total_seconds < 0 else ""
        nanoseconds = abs(total_seconds * Duration._second_size)

        if abs(total_seconds) < 1:
            result_str = Duration._to_str_small(nanoseconds, extended)
        else:
            result_str = Duration._to_str_large(nanoseconds, extended)

        return "{}{}".format(sign, result_str)

    @staticmethod
    def _to_str_small(nanoseconds: float, extended: bool) -> str:
        """Format sub-second durations (ms, us, ns)."""
        result_str = ""

        if not nanoseconds:
            return "0"

        milliseconds = int(nanoseconds / Duration._millisecond_size)
        if milliseconds:
            nanoseconds -= Duration._millisecond_size * milliseconds
            result_str += "{:g}ms".format(milliseconds)

        microseconds = int(nanoseconds / Duration._microsecond_size)
        if microseconds:
            nanoseconds -= Duration._microsecond_size * microseconds
            result_str += "{:g}us".format(microseconds)

        if nanoseconds:
            result_str += "{:g}ns".format(nanoseconds)

        return result_str

    @staticmethod
    def _to_str_large(nanoseconds: float, extended: bool) -> str:
        """Format durations of one second or longer; includes years/months/days when ``extended``."""
        result_str = ""

        if extended:
            years = int(nanoseconds / Duration._year_size)
            if years:
                nanoseconds -= Duration._year_size * years
                result_str += "{:g}y".format(years)

            months = int(nanoseconds / Duration._month_size)
            if months:
                nanoseconds -= Duration._month_size * months
                result_str += "{:g}mm".format(months)

            days = int(nanoseconds / Duration._day_size)
            if days:
                nanoseconds -= Duration._day_size * days
                result_str += "{:g}d".format(days)

        hours = int(nanoseconds / Duration._hour_size)
        if hours:
            nanoseconds -= Duration._hour_size * hours
            result_str += "{:g}h".format(hours)

        minutes = int(nanoseconds / Duration._minute_size)
        if minutes:
            nanoseconds -= Duration._minute_size * minutes
            result_str += "{:g}m".format(minutes)

        seconds = float(nanoseconds) / float(Duration._second_size)
        if seconds:
            nanoseconds -= Duration._second_size * seconds
            result_str += "{:g}s".format(seconds)

        return result_str


class DurationError(ValueError):
    """Raised when a duration string cannot be parsed."""
