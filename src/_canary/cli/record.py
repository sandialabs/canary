# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""``canary record``: add records and measurements to the running job's lock file."""

import argparse
import json
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any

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
    parser.add_command(Record())


class Record(CanarySubcommand):
    name = "record"
    description = "Add a record or measurements to the job this runs inside"
    epilog = """\
Run from inside a canary job (a shell script, a solver's wrapper): the job is found
through CANARY_LOCKFILE, which canary sets in every job's environment.

  canary record software name=my_fe_solver version=2026.2
  canary record note text="refined mesh at fillet" --author Claude
  canary record file --json '{"path": "out.exo", "bytes": 1024}'
  canary record --measurement max_stress=412.5 --measurement solver.iterations=17

Record fields are strings (version=2026.10 stays "2026.10"); use --json for other
types.  Measurement values are parsed as JSON, falling back to a string."""

    def setup_parser(self, parser: "Parser") -> None:
        parser.add_argument("kind", nargs="?", help="Record kind: note, software, file, ...")
        parser.add_argument("fields", nargs="*", metavar="KEY=VALUE", help="Record fields")
        parser.add_argument(
            "--json",
            dest="record_json",
            metavar="JSON",
            help="Record fields as a JSON object ('-' reads it from stdin)",
        )
        parser.add_argument(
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
            help="Replace measurements already recorded this run",
        )
        parser.add_argument("--author", help="Who adds the record (default: the user)")

    def execute(self, args: argparse.Namespace) -> int:
        try:
            record = record_fields(args.kind, args.fields, args.record_json)
            measurements = dict(split_pair(arg, parse=True) for arg in args.measurements)
            if record is None and not measurements:
                raise ValueError("give a record kind or --measurement NAME=VALUE")
            lockfile = os.getenv(LOCKFILE_ENV)
            if not lockfile:
                raise ValueError(
                    f"canary record must run inside a canary job ({LOCKFILE_ENV} is not set)"
                )
            instance = load_instance(Path(lockfile))
            if (job_id := os.getenv(JOB_ID_ENV)) and job_id != instance.id:
                raise ValueError(f"{lockfile} is not the lock of job {job_id} ({JOB_ID_ENV})")
            with instance.open() as f:
                if record is not None:
                    f.add_record(args.kind, record, author=args.author)
                for name, value in measurements.items():
                    f.add_measurement(name, value, replace=args.replace)
        except (ValueError, MeasurementExists, FileNotFoundError) as e:
            sys.stderr.write(f"canary record: {e}\n")
            return 1
        return 0


def record_fields(
    kind: str | None, fields: list[str], record_json: str | None
) -> dict[str, Any] | None:
    """The record *kind*'s fields, from ``KEY=VALUE`` pairs and/or a JSON object."""
    if kind is None:
        if record_json is not None:
            raise ValueError("--json needs a record kind")
        return None
    record: dict[str, Any] = {}
    if record_json is not None:
        text = sys.stdin.read() if record_json == "-" else record_json
        try:
            data = json.loads(text)
        except ValueError as e:
            raise ValueError(f"--json: {e}") from None
        if not isinstance(data, dict):
            raise ValueError("--json must be a JSON object")
        record.update(data)
    record.update(split_pair(arg, parse=False) for arg in fields)
    return record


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
