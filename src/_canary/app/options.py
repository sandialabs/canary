# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Structured inputs to app operations, shared by the CLI and the API.

An app operation takes a dataclass of options.  Each field is declared with
:func:`field`, which records what the CLI needs to add it as an argument and what the
API needs to accept it in a request.  :func:`add_arguments` derives the CLI arguments
and :func:`request_model` the API's pydantic model from that one declaration; both
interfaces end with an instance of the dataclass (:func:`from_namespace`,
:func:`from_request`) and pass it to the app.

A field's type decides its CLI shape: ``bool`` is a flag, ``list[X]`` repeats (and with
``parse``, extends by the list each use parses to), ``dict`` (or a dataclass) merges what
each use parses to, and ``Literal[...]`` gives the choices.  ``parse`` turns
a CLI string into the field's value (``--timeout session=10m``); the API takes the
value itself, as JSON.
"""

import argparse
import dataclasses
import types
import typing
from typing import TYPE_CHECKING
from typing import Any
from typing import Callable
from typing import Literal
from typing import TypeVar

from .. import config

if TYPE_CHECKING:
    import pydantic

T = TypeVar("T")

_KEY = "canary.option"


@dataclasses.dataclass(frozen=True)
class Meta:
    help: str
    flags: tuple[str, ...]
    metavar: str | None
    parse: Callable[[str], Any] | None
    group: str | None
    cli: bool
    api: bool


def field(
    *,
    help: str,
    flags: tuple[str, ...] = (),
    default: Any = dataclasses.MISSING,
    default_factory: Any = dataclasses.MISSING,
    metavar: str | None = None,
    parse: Callable[[str], Any] | None = None,
    group: str | None = None,
    cli: bool = True,
    api: bool = True,
) -> Any:
    """A dataclass field that is also a CLI option (*flags*) and an API request field.

    A field without *flags* is not added by :func:`add_arguments`: the command declares
    it (a positional, say) and :func:`from_namespace` still reads it.  ``cli=False``
    keeps a field off the command line, ``api=False`` out of requests.  *parse* raises
    ``ValueError`` for a bad value.
    """
    meta = Meta(help, flags, metavar, parse, group, cli, api)
    return dataclasses.field(
        default=default, default_factory=default_factory, metadata={_KEY: meta}
    )


def _meta(f: dataclasses.Field) -> Meta | None:
    return f.metadata.get(_KEY)


def _strip_none(hint: Any) -> Any:
    if typing.get_origin(hint) in (typing.Union, types.UnionType):
        args = [a for a in typing.get_args(hint) if a is not type(None)]
        if len(args) == 1:
            return args[0]
    return hint


def _converter(parse: Callable[[str], Any]) -> Callable[[str], Any]:
    def convert(value: str) -> Any:
        try:
            return parse(value)
        except ValueError as exc:  # argparse would replace the message with its own
            raise argparse.ArgumentTypeError(str(exc)) from None

    convert.__name__ = getattr(parse, "__name__", "value")
    return convert


class _Merge(argparse.Action):
    """Merge what each use of the option parses to into the option's value.

    The first use merges into ``start()``: the field's default (a dict or a list), or a
    default instance of the field's dataclass, whose fields the parsed dict replaces.
    A list is extended.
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


def _argument(f: dataclasses.Field, hint: Any, meta: Meta) -> dict[str, Any]:
    kwargs: dict[str, Any] = {"dest": f.name, "help": meta.help}
    if meta.metavar:
        kwargs["metavar"] = meta.metavar
    hint = _strip_none(hint)
    origin = typing.get_origin(hint)
    if hint is bool:
        kwargs["action"] = "store_true"
        kwargs["default"] = _default(f)
        return kwargs
    mergeable = origin is dict or hint is dict or dataclasses.is_dataclass(hint)
    if mergeable or (origin is list and meta.parse is not None):
        if meta.parse is None:
            raise TypeError(f"{f.name}: a dict or dataclass option needs parse")
        kwargs["action"] = _Merge
        kwargs["start"] = hint if dataclasses.is_dataclass(hint) else f.default_factory
        kwargs["type"] = _converter(meta.parse)
        return kwargs
    if origin is Literal:
        kwargs["choices"] = tuple(typing.get_args(hint))
    elif origin is list:
        kwargs["action"] = "append"
        (hint,) = typing.get_args(hint)
    if meta.parse is not None:
        kwargs["type"] = _converter(meta.parse)
    elif hint in (int, float):
        kwargs["type"] = hint
    if origin is not list:
        kwargs["default"] = _default(f)
    return kwargs


def _default(f: dataclasses.Field) -> Any:
    if f.default_factory is not dataclasses.MISSING:
        return f.default_factory()
    return None if f.default is dataclasses.MISSING else f.default


def add_arguments(parser: Any, cls: Any) -> None:
    """Add the options of the dataclass *cls* that have flags to *parser*.

    *parser* is anything with argparse's ``add_argument``: a parser, a group, ...
    """
    hints = typing.get_type_hints(cls)
    for f in dataclasses.fields(cls):
        meta = _meta(f)
        if meta is None or not meta.cli or not meta.flags:
            continue
        target: Any = parser
        if meta.group is not None:
            target = parser.get_group(meta.group)  # ty: ignore[missing-attribute]
        target.add_argument(*meta.flags, **_argument(f, hints[f.name], meta))


def install(options: Any) -> None:
    """Make the fields of the dataclass *options* what ``config.getoption`` answers.

    The set fields are also kept, as plain data, in ``run_request``; ``session.lock``
    records them.
    """
    for f in dataclasses.fields(options):
        setattr(config.options, f.name, getattr(options, f.name))
    request = dataclasses.asdict(options)
    config.options.run_request = {
        k: v for k, v in request.items() if v not in (None, False, [], {})
    }


def from_namespace(cls: type[T], ns: argparse.Namespace) -> T:
    """The *cls* the command line parsed to: each field from *ns*, its default if unset."""
    values: dict[str, Any] = {}
    for f in dataclasses.fields(cls):  # ty: ignore[invalid-argument-type]
        value = getattr(ns, f.name, None)
        if value is not None:
            values[f.name] = value
    return cls(**values)


def request_model(cls: Any, name: str | None = None) -> "type[pydantic.BaseModel]":
    """The pydantic model of a request for the dataclass *cls*: its API fields, no others."""
    import pydantic  # only the API needs it, and it is slow to import

    hints = typing.get_type_hints(cls)
    fields: dict[str, Any] = {}
    for f in dataclasses.fields(cls):
        meta = _meta(f)
        if meta is not None and not meta.api:
            continue
        info: dict[str, Any] = {"description": meta.help if meta else None}
        if f.default_factory is not dataclasses.MISSING:
            info["default_factory"] = f.default_factory
        elif f.default is not dataclasses.MISSING:
            info["default"] = f.default
        fields[f.name] = (hints[f.name], pydantic.Field(**info))
    return pydantic.create_model(
        name or cls.__name__,
        __config__=pydantic.ConfigDict(extra="forbid"),
        __doc__=cls.__doc__,
        **fields,
    )


def from_request(cls: type[T], request: "pydantic.BaseModel") -> T:
    """The *cls* a validated *request* (of :func:`request_model`'s model) asks for."""
    return cls(**{name: getattr(request, name) for name in type(request).model_fields})
