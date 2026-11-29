# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""``canary annotate``: add records and measurements to a job's run."""

import argparse
import json
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any

from ..app.annotate import annotate_run
from ..core.job import JOB_ID_ENV
from ..core.job import LOCKFILE_ENV
from ..core.job import MeasurementExists
from ..plugins.hookspec import hookimpl
from ..testinst import load_instance
from .base import CanarySubcommand

if TYPE_CHECKING:
    from ..config.argparsing import Parser


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(Annotate())


class Annotate(CanarySubcommand):
    name = "annotate"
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
            action="append",
            default=[],
            metavar="NAME=VALUE",
            help="Add a measurement (repeatable)",
        )
        parser.add_argument(
            "--replace",
            action="store_true",
            default=False,
            help="Replace measurements already recorded",
        )
        parser.add_argument("--author", help="Who adds the annotations (default: the user)")
        parser.add_argument(
            "--job", metavar="JOBID", help="Annotate this job's finished run (ID prefix or name)"
        )
        parser.add_argument(
            "--session",
            help="With --job, the run in this session (name, prefix or 'latest'; default: "
            "the job's latest run)",
        )

    def execute(self, args: argparse.Namespace) -> int:
        try:
            records = [parse_record(arg) for arg in args.records]
            measurements = dict(split_pair(arg, parse=True) for arg in args.measurements)
            if not records and not measurements:
                raise ValueError("give -r KIND ... or -m NAME=VALUE")
            if args.session and not args.job:
                raise ValueError("--session needs --job")
            if args.job:
                annotate_run(
                    args.job,
                    session=args.session,
                    records=records,
                    measurements=measurements,
                    replace=args.replace,
                    author=args.author,
                )
            else:
                annotate_this_job(records, measurements, args.replace, args.author)
        except (ValueError, LookupError, MeasurementExists, FileNotFoundError) as e:
            sys.stderr.write(f"canary annotate: {e}\n")
            return 1
        return 0


def annotate_this_job(
    records: list[tuple[str, dict[str, Any]]],
    measurements: dict[str, Any],
    replace: bool,
    author: str | None,
) -> None:
    """Annotate the job this process runs inside, found through ``CANARY_LOCKFILE``."""
    lockfile = os.getenv(LOCKFILE_ENV)
    if not lockfile:
        raise ValueError(
            f"without --job, canary annotate must run inside a canary job ({LOCKFILE_ENV} "
            "is not set)"
        )
    instance = load_instance(Path(lockfile))
    if (job_id := os.getenv(JOB_ID_ENV)) and job_id != instance.id:
        raise ValueError(f"{lockfile} is not the lock of job {job_id} ({JOB_ID_ENV})")
    with instance.open() as f:
        for kind, fields in records:
            f.add_record(kind, fields, author=author)
        for name, value in measurements.items():
            f.add_measurement(name, value, replace=replace)


def parse_record(arg: list[str]) -> tuple[str, dict[str, Any]]:
    """``KIND [KEY=VALUE ...]`` or ``KIND JSON [KEY=VALUE ...]`` (``-`` reads JSON from stdin)."""
    kind, *rest = arg
    if "=" in kind:
        raise ValueError(f"-r needs a record kind first, got {kind!r}")
    fields: dict[str, Any] = {}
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
    fields.update(split_pair(item, parse=False) for item in rest)
    return kind, fields


def split_pair(arg: str, *, parse: bool) -> tuple[str, Any]:
    name, sep, value = arg.partition("=")
    if not sep or not name:
        raise ValueError(f"expected NAME=VALUE, got {arg!r}")
    if not parse:
        return name, value
    try:
        return name, json.loads(value)
    except ValueError:
        return name, value
