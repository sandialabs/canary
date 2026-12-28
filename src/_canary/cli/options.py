# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Helpers for commands whose arguments are the fields of an app options dataclass.

A command adds each argument itself, with the field's name as its dest and the field's
description as its help, and builds the dataclass from the parsed command line::

    parser.add_argument(
        "--workers", dest="workers", type=int, metavar="N",
        help=description(app.RunOptions, "workers"),
    )
    options = from_namespace(app.RunOptions, args)
"""

import argparse
import dataclasses
from collections.abc import Callable
from typing import Any
from typing import TypeVar

from ..util.deprecation import deprecated

T = TypeVar("T")


def from_namespace(cls: type[T], ns: argparse.Namespace) -> T:
    """The *cls* the command line parsed to: each field from *ns*, its default if unset."""
    values: dict[str, Any] = {}
    for f in dataclasses.fields(cls):  # ty: ignore[invalid-argument-type]
        value = getattr(ns, f.name, None)
        if value is not None:
            values[f.name] = value
    return cls(**values)


def argument_type(parse: Callable[[str], Any]) -> Callable[[str], Any]:
    """*parse* as an argparse ``type``: its ``ValueError`` message is the error shown."""

    def convert(value: str) -> Any:
        try:
            return parse(value)
        except ValueError as exc:  # argparse would replace the message with its own
            raise argparse.ArgumentTypeError(str(exc)) from None

    convert.__name__ = getattr(parse, "__name__", "value")
    return convert


class Merge(argparse.Action):
    """Merge what each use of the option parses to into the option's value.

    The first use merges into ``start()``: a dict, a list (which is extended), or a
    dataclass, whose fields the parsed dict replaces.
    """

    def __init__(self, *args: Any, start: Callable[[], Any], **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.start = start

    def __call__(self, parser, namespace, values, option_string=None):
        current = getattr(namespace, self.dest, None)
        if current is None:
            current = self.start()
        if dataclasses.is_dataclass(current):
            merged = dataclasses.replace(current, **values)  # ty: ignore[invalid-argument-type]
        elif isinstance(current, list):
            merged = [*current, *values]  # ty: ignore[not-iterable]
        else:
            merged = {**current, **values}  # ty: ignore[invalid-argument-type]
        setattr(namespace, self.dest, merged)


def deprecated_action(base: type[argparse.Action], instead: str) -> type[argparse.Action]:
    """*base* as the action of a deprecated option: it warns, saying what to do *instead*."""

    class Deprecated(base):  # ty: ignore[unsupported-base]
        def __call__(self, parser, namespace, values, option_string=None):
            deprecated(option_string or self.option_strings[0], instead)
            super().__call__(parser, namespace, values, option_string)

    return Deprecated


def add_removed_option(
    parser: argparse.ArgumentParser, *flags: str, replacement: str, nargs: int = 0
) -> None:
    """Accept *flags*, a removed option, only to fail with a message naming *replacement*.

    It is hidden from the help.  *nargs* is how many values the option took, so the
    message is the one given whatever follows it.
    """
    parser.add_argument(
        *flags,
        action=Removed,
        nargs=nargs,
        replacement=replacement,
        dest=argparse.SUPPRESS,
        default=argparse.SUPPRESS,
        help=argparse.SUPPRESS,
    )


class Removed(argparse.Action):
    """The action of :func:`add_removed_option`: a usage error naming the replacement."""

    def __init__(self, *args: Any, replacement: str, **kwargs: Any) -> None:
        self.replacement = replacement
        super().__init__(*args, **kwargs)

    def __call__(self, parser, namespace, values, option_string=None) -> None:
        parser.error(f"{option_string} was removed: use {self.replacement}")
