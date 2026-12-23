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
sets CANARY_LOCKFILE in every job's environment.  With -j, annotate a finished run: the
job's latest, or with -s SESSION its run there.

  canary annotate -r software name=my_fe_solver version=2026.2
  canary annotate -r file '{"path": "out.exo", "bytes": 1024}'
  canary annotate -m max_stress=412.5 -m solver.iterations=17
  canary annotate -j ID -r note text="accepted for review" -m verdict=accepted
  canary annotate -j ID -s 2026-11-11T16-21-16 -r note text="baseline"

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
        from .scope import add_scope_arguments

        add_scope_arguments(
            parser,
            job_help="Annotate JOB's finished run (an ID prefix, a name, or a glob pattern); repeatable; - reads "
            "IDs from stdin, one per line",
            session_help="With -j, annotate the jobs' runs in SESSION (a name, a unique prefix, "
            'or "LATEST") [default: each job\'s latest run]',
            positional=False,
        )

    def execute(self, args: argparse.Namespace) -> int:
        from ..app.annotate import AnnotateOptions
        from ..app.annotate import annotate
        from ..app.scope import JobScope
        from .scope import scope_from_namespace

        try:
            scope = scope_from_namespace(args, command="annotate")
            if scope is not None and not isinstance(scope, JobScope):
                raise ValueError("-s SESSION needs -j JOB: a session itself is not annotated")
            records = [parse_record(arg) for arg in args.records]
            jobs: list[str | None] = list(scope.jobs) if scope else [None]
            for job in jobs:
                options = AnnotateOptions(
                    records=records,
                    measurements=args.measurements or {},
                    replace=args.replace,
                    author=args.author,
                    job=job,
                    session=scope.session if scope else None,
                )
                annotate(options)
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
