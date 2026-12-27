# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""``canary measurement``: add measurements to a job's run."""

import argparse
import json
import sys
from typing import TYPE_CHECKING
from typing import Any

from ..plugins.hookspec import hookimpl
from .base import CanarySubcommand

if TYPE_CHECKING:
    from .argparsing import Parser


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(Measurement())


class Measurement(CanarySubcommand):
    name = "measurement"
    group = "results"
    description = "Add measurements to a job's run"
    epilog = """\
examples:

  canary measurement '{"max_stress": 412.5, "solver.iterations": 17}'  inside a job: on its run
  canary measurement - < result.json                                   the same, from stdin
  canary measurement job:3f1c9a2 '{"verdict": "accepted"}'             on the job's latest run
  canary measurement job:3f1c9a2 '{"verdict": "rejected"}' --replace

JSON is an object: each key is the name of a measurement, as written, and each value is that
measurement.  A measurement already recorded is kept, with a warning, unless --replace.  One
added to a finished run also gets a `measurement` record, which keeps the previous value if
--replace replaced one.  A run that is not finished is refused, except from inside the job."""

    def setup_parser(self, parser: "Parser") -> None:
        parser.add_argument(
            "job", nargs="?", metavar="job:ID", help="The job [default: the one this is inside]"
        )
        parser.add_argument(
            "json", metavar="JSON", help="The measurements, one argument; - reads them from stdin"
        )
        parser.add_argument(
            "--replace", action="store_true", help="Replace measurements already recorded"
        )

    def execute(self, args: argparse.Namespace) -> int:
        from ..app import measurement
        from ..workspace.workspace import Workspace

        try:
            text = sys.stdin.read() if args.json == "-" else args.json
            measurements = parse_measurements(text)
            if args.job is not None:
                workspace = Workspace.load()
                job_id = measurement.resolve_job(workspace, args.job)
                measurement.measure_finished_run(
                    workspace, job_id, measurements, replace=args.replace
                )
            else:
                measurement.measure_this_run(measurements, replace=args.replace)
        except (ValueError, LookupError, FileNotFoundError) as e:
            sys.stderr.write(f"canary measurement: {e}\n")
            return 1
        return 0


def parse_measurements(text: str) -> dict[str, Any]:
    try:
        data = json.loads(text)
    except ValueError as e:
        raise ValueError(f"the measurements are not JSON: {e}") from None
    if not isinstance(data, dict):
        raise ValueError("the measurements must be a JSON object of names and values")
    return data
