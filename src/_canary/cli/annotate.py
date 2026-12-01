# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""``canary annotate``: add records and measurements to a job's run."""

import argparse
import json
import sys
from typing import TYPE_CHECKING

from ..core.job import MeasurementExists
from ..plugins.hookspec import hookimpl
from .base import CanarySubcommand

if TYPE_CHECKING:
    from ..app.annotate import AnnotationRecord
    from ..config.argparsing import Parser


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(Annotate())


class Annotate(CanarySubcommand):
    name = "annotate"
    group = "results"
    description = "Add records and measurements to a job's run"
    epilog = """\
From inside a canary job (a shell script, a solver's wrapper), annotate that job; canary
sets CANARY_LOCKFILE in every job's environment.  With --job, annotate a finished run.

  canary annotate -r software name=my_fe_solver version=2026.2
  canary annotate -r file '{"path": "out.exo", "bytes": 1024}'
  canary annotate -m max_stress=412.5 -m solver.iterations=17
  canary annotate --job ID -r note text="accepted for review" -m verdict=accepted

-r KIND takes KEY=VALUE fields (strings: version=2026.10 stays "2026.10"), or a JSON
object ('-' reads it from stdin).  -m values are parsed as JSON, falling back to a
string.  A measurement added to a finished run also gets a `measurement` record."""

    def setup_parser(self, parser: "Parser") -> None:
        from ..app.annotate import AnnotateOptions
        from ..app.options import add_arguments

        parser.add_argument(
            "-r",
            "--record",
            dest="records",
            action="append",
            nargs="+",
            default=[],
            metavar="ARG",
            help="Add a record: KIND [KEY=VALUE ... | JSON] (repeatable)",
        )
        add_arguments(parser, AnnotateOptions)

    def execute(self, args: argparse.Namespace) -> int:
        from ..app.annotate import AnnotateOptions
        from ..app.annotate import annotate
        from ..app.options import from_namespace

        try:
            args.records = [parse_record(arg) for arg in args.records]
            annotate(from_namespace(AnnotateOptions, args))
        except (ValueError, LookupError, MeasurementExists, FileNotFoundError) as e:
            sys.stderr.write(f"canary annotate: {e}\n")
            return 1
        return 0


def parse_record(arg: list[str]) -> "AnnotationRecord":
    """``KIND [KEY=VALUE ...]`` or ``KIND JSON [KEY=VALUE ...]`` (``-`` reads JSON from stdin)."""
    from ..app.annotate import AnnotationRecord

    kind, *rest = arg
    if "=" in kind:
        raise ValueError(f"-r needs a record kind first, got {kind!r}")
    fields: dict[str, str] = {}
    if rest and (rest[0] == "-" or rest[0].lstrip().startswith("{")):
        text = sys.stdin.read() if rest[0] == "-" else rest[0]
        try:
            data = json.loads(text)
        except ValueError as e:
            raise ValueError(f"-r {kind}: {e}") from None
        if not isinstance(data, dict):
            raise ValueError(f"-r {kind}: fields must be a JSON object")
        fields.update(data)
        rest = rest[1:]
    for item in rest:
        name, sep, value = item.partition("=")
        if not sep or not name:
            raise ValueError(f"expected NAME=VALUE, got {item!r}")
        fields[name] = value
    return AnnotationRecord(kind, fields)
