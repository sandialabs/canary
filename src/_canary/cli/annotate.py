# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""``canary annotate``: add records and measurements to a job's run."""

import argparse
import json
import sys
from typing import TYPE_CHECKING
from typing import Any

from ..plugins.hookspec import hookimpl
from ..util import json_helper
from .base import CanarySubcommand

if TYPE_CHECKING:
    from ..app.annotate import AnnotationRecord
    from .argparsing import Parser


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
        from ..app.options import description
        from .options import Merge
        from .options import argument_type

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
        parser.add_argument(
            "-m",
            "--measurement",
            dest="measurements",
            action=Merge,
            start=dict,
            type=argument_type(parse_measurement),
            metavar="NAME=VALUE",
            help=description(AnnotateOptions, "measurements"),
        )
        parser.add_argument(
            "--replace",
            dest="replace",
            action="store_true",
            default=False,
            help=description(AnnotateOptions, "replace"),
        )
        parser.add_argument("--author", dest="author", help=description(AnnotateOptions, "author"))
        parser.add_argument(
            "--job", dest="job", metavar="JOBID", help=description(AnnotateOptions, "job")
        )
        parser.add_argument(
            "--session", dest="session", help=description(AnnotateOptions, "session")
        )

    def execute(self, args: argparse.Namespace) -> int:
        from ..app.annotate import AnnotateOptions
        from ..app.annotate import annotate
        from .options import from_namespace

        try:
            args.records = [parse_record(arg) for arg in args.records]
            annotate(from_namespace(AnnotateOptions, args))
        except (ValueError, LookupError, FileNotFoundError) as e:
            sys.stderr.write(f"canary annotate: {e}\n")
            return 1
        return 0


def parse_measurement(arg: str) -> dict[str, Any]:
    """``NAME=VALUE``, the value parsed as JSON or, failing that, kept as a string."""
    name, sep, value = arg.partition("=")
    if not sep or not name:
        raise ValueError(f"expected NAME=VALUE, got {arg!r}")
    try:
        return {name: json_helper.loads(value)}
    except ValueError:
        return {name: value}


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
