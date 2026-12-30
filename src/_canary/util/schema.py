# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Validation against JSON Schema (draft 2020-12, with :mod:`jsonschema`).

JSON Schema only validates.  A setting given in a form canary converts (a duration, a
word for a boolean, a log level in any case) is checked by one of canary's formats here,
and converted by its owner once it is valid, with :func:`duration`, :func:`boolean` or
:func:`log_level`.  The formats apply to strings only, so a schema that accepts other
types too gives both: ``{"type": ["number", "string"], "format": "duration"}``.
"""

import functools
from typing import TYPE_CHECKING
from typing import Any

from .time import time_in_seconds

if TYPE_CHECKING:
    from jsonschema import FormatChecker
    from jsonschema.exceptions import ValidationError

# jsonschema is imported where a value is validated, not here: it is about 100 ms, and every
# process that loads canary's configuration reaches this module, most without validating.

FALSE_WORDS = ("0", "off", "false", "no")
TRUE_WORDS = ("1", "on", "true", "yes")
LOG_LEVELS = ("TRACE", "DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")


class SchemaError(ValueError):
    """A value does not match its schema; the message names where in the value."""


def _is_duration(value: object) -> bool:
    if isinstance(value, str):
        time_in_seconds(value)
    return True


def _is_boolean(value: object) -> bool:
    return not isinstance(value, str) or value.lower() in FALSE_WORDS + TRUE_WORDS


def _is_log_level(value: object) -> bool:
    return not isinstance(value, str) or value.upper() in LOG_LEVELS


@functools.cache
def formats() -> "FormatChecker":
    """canary's formats: ``duration``, ``boolean`` and ``log-level``."""
    from jsonschema import FormatChecker

    checker = FormatChecker(())
    checker.checks("duration", raises=ValueError)(_is_duration)
    checker.checks("boolean")(_is_boolean)
    checker.checks("log-level")(_is_log_level)
    return checker


#: Seconds, or a duration such as ``"1h30m"``; :func:`duration` converts it.
DURATION: dict[str, Any] = {"type": ["number", "string"], "format": "duration"}
#: A boolean, an integer or a word in :data:`TRUE_WORDS` or :data:`FALSE_WORDS`.
BOOLEAN: dict[str, Any] = {"type": ["boolean", "integer", "string"], "format": "boolean"}
#: One of :data:`LOG_LEVELS`, in any case.
LOG_LEVEL: dict[str, Any] = {"type": "string", "format": "log-level"}


def duration(value: float | str) -> float:
    """A valid :data:`DURATION`, in seconds."""
    return time_in_seconds(value)


def boolean(value: bool | int | str) -> bool:
    """A valid :data:`BOOLEAN`, as a ``bool``."""
    if isinstance(value, str):
        return value.lower() not in FALSE_WORDS
    return bool(value)


def log_level(value: str) -> str:
    """A valid :data:`LOG_LEVEL`, upper-cased."""
    return value.upper()


#: Schemas found valid, by id; each is kept so that its id is not reused.
_checked: dict[int, dict[str, Any]] = {}


def check_schema(schema: dict[str, Any]) -> None:
    """Raise :class:`jsonschema.SchemaError` if *schema* is not a valid JSON Schema.

    A schema is checked once per process: every configuration load adds each section
    again, and checking a schema against the metaschema is slow.
    """
    if _checked.get(id(schema)) is schema:
        return
    from jsonschema import Draft202012Validator

    Draft202012Validator.check_schema(schema)
    _checked[id(schema)] = schema


def validate(value: Any, schema: dict[str, Any], *, where: str = "") -> None:
    """Raise :class:`SchemaError` if *value* does not match *schema*.

    The message starts with the path of the value that does not match: *where*, then the
    keys and indices below it, separated by ``:``.
    """
    from jsonschema import Draft202012Validator
    from jsonschema.exceptions import best_match

    validator = Draft202012Validator(schema, format_checker=formats())
    if (error := best_match(validator.iter_errors(value))) is not None:
        raise SchemaError(describe(error, where=where))


def describe(error: "ValidationError", *, where: str = "") -> str:
    """*error*'s message, after the path of the value it is about."""
    path = ":".join(
        [where, *map(str, error.absolute_path)] if where else map(str, error.absolute_path)
    )
    message = _message(error)
    return f"{path}: {message}" if path else message


_FORMATS = {
    "duration": "a duration (seconds, or such as '30s' or '1h30m')",
    "boolean": f"a boolean (true or false, or one of {', '.join(TRUE_WORDS + FALSE_WORDS)})",
    "log-level": f"a log level ({', '.join(LOG_LEVELS)})",
}


def _message(error: "ValidationError") -> str:
    from jsonschema.exceptions import best_match

    if error.validator == "format":
        what = _FORMATS.get(str(error.validator_value), repr(error.validator_value))
        return f"{error.instance!r} is not {what}"
    if error.validator in ("anyOf", "oneOf") and error.context:
        # The alternatives' errors, each the best of its branch, say what would match.
        branches: dict[Any, list["ValidationError"]] = {}
        for sub in error.context:
            branches.setdefault(sub.relative_schema_path[0], []).append(sub)
        wanted = []
        for subs in branches.values():
            if (best := best_match(subs)) is not None:
                at = ":".join(map(str, best.relative_path))
                wanted.append(f"{at}: {_message(best)}" if at else _message(best))
        return f"{error.instance!r} matches none of: " + "; ".join(wanted)
    return error.message
