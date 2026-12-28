# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""``canary measurement``: add measurements to a job's run."""

import argparse
import json
import os
import sys
from typing import TYPE_CHECKING
from typing import Any

from ..plugins.hookspec import hookimpl
from ..stop import UsageError
from ..util.returncode import NOT_FOUND
from .base import CanarySubcommand

if TYPE_CHECKING:
    from .argparsing import Parser


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(Measurement())


class Measurement(CanarySubcommand):
    name = "measurement"
    group = "results"
    description = "Add measurements to a job's run, or list them"
    epilog = """\
examples:

  canary measurement rod.n=10 '{"verdict": "accepted"}'                 on the job's latest run
  canary measurement 3f1c9a2 -s 2026-12-26T08 '{"accepted": false}'     its run in that session
  canary measurement 3f1c9a2 '{"verdict": "rejected"}' --replace
  canary measurement 3f1c9a2 - < result.json                            the JSON on stdin
  canary measurement 3f1c9a2                                            list the run's measurements
  canary measurement '{"max_stress": 412.5, "solver.iterations": 17}'   inside a job: on its run
  canary measurement                                                    inside a job: list its run's

A JOB is named as canary run names one: its name, a prefix of its ID, or its file; job: may come
before it, and must inside a job, where a lone argument is the JSON.  JSON is an object: each key
is the name of a measurement, as written, and each value is that measurement.  A measurement
already recorded is kept, with a warning, unless --replace.  Measurements added to a finished run
also get a note, by the user or --author, that lists them and any values --replace replaced.  A
run that is not finished is refused, except from inside the job.  canary annotate adds a note:
text, not values."""

    def setup_parser(self, parser: "Parser") -> None:
        parser.add_argument(
            "job",
            nargs="?",
            metavar="JOB",
            help="The job [default: the run of the job this is inside]",
        )
        parser.add_argument(
            "json",
            nargs="?",
            metavar="JSON",
            help="The measurements, one argument; - reads them from stdin [default: list them]",
        )
        parser.add_argument(
            "--replace", action="store_true", help="Replace measurements already recorded"
        )
        parser.add_argument(
            "--author", help="With a JOB, who adds the measurements [default: the user]"
        )
        parser.add_argument(
            "-s",
            "--session",
            help="With a JOB, the session of the run (a name, a prefix or LATEST) "
            "[default: the job's latest run]",
        )

    def execute(self, args: argparse.Namespace) -> int:
        from ..app import measurement
        from ..core.job import JOB_ID_ENV
        from ..workspace.workspace import Workspace

        def is_json(arg: str) -> bool:
            """Whether a lone argument is the measurements, not a job: always inside a job, unless
            job: comes first."""
            if JOB_ID_ENV in os.environ:
                return not arg.startswith("job:")
            return arg == "-" or arg.lstrip()[:1] in ("{", "[")

        job, text = args.job, args.json
        if job is not None and text is None and is_json(job):
            job, text = None, job
        try:
            if job is None and (args.author or args.session):
                raise UsageError(f"--{'author' if args.author else 'session'} needs a JOB")
            if text is None:
                if args.author or args.replace:
                    raise UsageError(f"--{'author' if args.author else 'replace'} needs JSON")
                if job is None:
                    found = measurement.measurements_of_this_run()
                else:
                    workspace = Workspace.load()
                    job_id = measurement.resolve_job(workspace, job)
                    found = measurement.measurements_of(workspace, job_id, args.session)
                print(json.dumps(found, indent=2))
                return 0
            measurements = parse_measurements(sys.stdin.read() if text == "-" else text)
            if job is None:
                measurement.measure_this_run(measurements, replace=args.replace)
            else:
                workspace = Workspace.load()
                job_id = measurement.resolve_job(workspace, job)
                measurement.measure_finished_run(
                    workspace,
                    job_id,
                    measurements,
                    replace=args.replace,
                    session=args.session,
                    author=args.author,
                )
        except UsageError:
            raise
        except (ValueError, LookupError, FileNotFoundError) as e:
            sys.stderr.write(f"canary measurement: {e}\n")
            return NOT_FOUND
        return 0


def parse_measurements(text: str) -> dict[str, Any]:
    try:
        data = json.loads(text)
    except ValueError as e:
        raise UsageError(f"the measurements are not JSON: {e}") from None
    if not isinstance(data, dict):
        raise UsageError("the measurements must be a JSON object of names and values")
    return data
