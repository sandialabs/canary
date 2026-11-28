# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import argparse
import dataclasses
from typing import Any
from typing import Literal

import pydantic
import pytest

from _canary.api.dispatch import EndpointRegistry
from _canary.app.options import add_arguments
from _canary.app.options import field
from _canary.app.options import from_namespace
from _canary.app.options import from_request
from _canary.app.options import request_model


def seconds(value: str) -> dict[str, float]:
    key, sep, num = value.partition("=")
    if not sep:
        raise ValueError(f"expected key=value, got {value!r}")
    return {key: float(num)}


@dataclasses.dataclass
class Opts:
    """Options for a test."""

    paths: list[str] = field(default_factory=list, help="Paths")
    keyword: list[str] = field(default_factory=list, flags=("-k",), help="Keyword")
    workers: int | None = field(default=None, flags=("--workers",), help="Workers")
    only: Literal["all", "failed"] | None = field(default=None, flags=("--only",), help="Only")
    fail_fast: bool = field(default=False, flags=("--fail-fast",), help="Fail fast")
    timeout: dict[str, float] = field(
        default_factory=dict, flags=("--timeout",), parse=seconds, help="Timeouts"
    )
    wipe: bool = field(default=False, flags=("-w",), api=False, help="Wipe")


def parse(*argv: str) -> Opts:
    parser = argparse.ArgumentParser(exit_on_error=False)
    add_arguments(parser, Opts)
    parser.add_argument("paths", nargs="*")
    return from_namespace(Opts, parser.parse_args(argv))


def test_cli_defaults_are_the_dataclass_defaults():
    assert parse() == Opts()


def test_cli_shapes_follow_the_field_types():
    opts = parse(
        "-k", "a", "-k", "b", "--workers", "3", "--only", "failed", "--fail-fast",
        "--timeout", "session=10", "--timeout", "test=2", "-w", "x", "y",
    )  # fmt: skip
    assert opts == Opts(
        paths=["x", "y"],
        keyword=["a", "b"],
        workers=3,
        only="failed",
        fail_fast=True,
        timeout={"session": 10.0, "test": 2.0},
        wipe=True,
    )


def test_literal_is_choices_in_declared_order():
    parser = argparse.ArgumentParser()
    add_arguments(parser, Opts)
    (only,) = [a for a in parser._actions if a.dest == "only"]
    assert only.choices == ("all", "failed")


def test_parse_error_keeps_its_message(capsys):
    parser = argparse.ArgumentParser()
    add_arguments(parser, Opts)
    with pytest.raises(SystemExit):
        parser.parse_args(["--timeout", "bogus"])
    assert "expected key=value, got 'bogus'" in capsys.readouterr().err


def test_request_model_takes_api_fields_as_json():
    model = request_model(Opts)
    assert "wipe" not in model.model_fields
    assert model.model_fields["workers"].description == "Workers"
    request = model.model_validate({"keyword": ["a"], "timeout": {"session": 600}})
    assert from_request(Opts, request) == Opts(keyword=["a"], timeout={"session": 600.0})
    with pytest.raises(pydantic.ValidationError):
        model.model_validate({"wipe": True})
    with pytest.raises(pydantic.ValidationError):
        model.model_validate({"only": "bogus"})


def test_endpoint_may_take_an_options_dataclass():
    def handler(request: Opts, ctx) -> dict:
        """Handle a test request."""
        return {"workers": request.workers}

    registry = EndpointRegistry()
    registry.register("/test", handler, lane="work")
    endpoint = registry.get("/test")
    assert endpoint is not None and endpoint.options is Opts
    body = endpoint.model.model_validate({"workers": 2})
    ctx: Any = None
    assert endpoint(body, ctx) == {"workers": 2}


@dataclasses.dataclass
class Point:
    x: int = 0
    y: int = 0


def coords(value: str) -> dict[str, int]:
    key, _, num = value.partition("=")
    return {key: int(num)}


@dataclasses.dataclass
class Merged:
    style: dict[str, str] = field(
        default_factory=lambda: {"name": "short"}, flags=("--style",), parse=seconds, help="Style"
    )
    point: Point | None = field(default=None, flags=("--point",), parse=coords, help="Point")


def test_repeated_dict_and_dataclass_options_merge_into_their_defaults():
    parser = argparse.ArgumentParser()
    add_arguments(parser, Merged)
    assert from_namespace(Merged, parser.parse_args([])) == Merged()
    ns = parser.parse_args(["--style", "live=1", "--point", "y=2", "--point", "x=1"])
    assert from_namespace(Merged, ns) == Merged(
        style={"name": "short", "live": 1.0}, point=Point(x=1, y=2)
    )
