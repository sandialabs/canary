# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""canary query: the record of a job or a session, as JSON.

.. code-block:: text

   canary query JOB [PATH]          The job's record: its latest run's testcase.lock, with
                                    measurements by name, the run's notes and, under "env",
                                    its env.json
   canary query JOB@SESSION [PATH]  The record of the job's run in that session
   canary query SESSION [PATH]      The session's record

PATH selects part of the record (``status.outcome``, ``measurements.flux``, ``env.HOME``).
A glob pattern, or ``-`` for stdin, one per line, names several jobs; with more than one the
output is an object keyed by job.  Lists of jobs and sessions come from ``canary status --json`` and
``canary info --json``, and a job's runs from ``canary info JOB``.
"""

import argparse
import json
import sys
from typing import TYPE_CHECKING
from typing import Any

from ..core.job import unnest_measurements
from ..plugins.hookspec import hookimpl
from ..util import logging
from ..util.returncode import NOT_FOUND
from ..util.returncode import USAGE_ERROR
from .base import CanarySubcommand

if TYPE_CHECKING:
    from ..workspace.workspace import Workspace
    from .argparsing import Parser

logger = logging.get_logger(__name__)


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(Query())


class Query(CanarySubcommand):
    """The record of a job or a session, or part of it, as JSON."""

    name = "query"
    group = "results"
    description = "Print the record of a job or a session as JSON"
    epilog = (
        "Lists of jobs and sessions: canary status --json, canary info --json\n"
        "A job's runs: canary info JOB --json\n\n"
        "Examples:\n\n"
        "[pad]canary query abc1234\n\n"
        "[pad]canary query abc1234 status.outcome\n\n"
        "[pad]canary query abc1234 measurements --list\n\n"
        "[pad]canary query abc1234 env.CUDA_VISIBLE_DEVICES\n\n"
        "[pad]canary query abc1234@2026-11-11T16-21-16 measurements\n\n"
        "[pad]canary query LATEST summary.outcomes\n\n"
        "[pad]canary status --json | jq -r '.[].id' | canary query - status.reason"
    )

    def setup_parser(self, parser: "Parser") -> None:
        """Register the object, ``PATH`` and the options."""
        from .options import deprecated_action
        from .scope import FORMS

        parser.add_argument(
            "object",
            nargs="?",
            metavar="JOB|SESSION",
            help=f"Print the record of the job or the session.  {FORMS}",
        )
        # Kept, undocumented, through 2027: with one of these, the first positional is PATH.
        action = deprecated_action(argparse._AppendAction, "name it without the option")
        parser.add_argument("-j", "--job", dest="flagged", action=action, help=argparse.SUPPRESS)
        parser.add_argument(
            "-s",
            "--session",
            dest="flagged",
            action=action,
            type=lambda session: f"session:{session}",
            help=argparse.SUPPRESS,
        )
        parser.add_argument(
            "path",
            nargs="?",
            metavar="PATH",
            help="The part of the record to print, e.g. status.outcome, measurements.flux, or "
            "for a job env.KEY (its env.json) [default: the whole record]",
        )
        parser.add_argument(
            "--list",
            dest="list_keys",
            action="store_true",
            help="List the keys under PATH instead of printing it",
        )
        parser.add_argument(
            "--clean",
            action=deprecated_action(argparse._StoreTrueAction, "it is the default; remove it"),
            help=argparse.SUPPRESS,
        )
        parser.add_argument("--terse", action="store_true", help="Compact single-line JSON")

    def execute(self, args: argparse.Namespace) -> int:
        from ..app.scope import JobScope
        from ..workspace.workspace import Workspace
        from .scope import scope_from_objects

        objects = [args.object] if args.object is not None else []
        if args.flagged:
            if args.path is not None:
                return usage_error("canary query: name one PATH")
            objects, args.path = args.flagged, args.object
        args.path = args.path or "."
        scope = scope_from_objects(objects, "query")
        if scope is None:
            return usage_error("canary query: name a job or a session")
        workspace = Workspace.load()
        if not isinstance(scope, JobScope):
            try:
                value = session_value(workspace, scope.session, args)
            except (LookupError, ValueError, FileNotFoundError) as e:
                sys.stderr.write(f"canary query: {message(e)}\n")
                return NOT_FOUND
            return emit(args, {scope.session: value}, keyed=False)
        values: dict[str, Any] = {}
        rc = 0
        for job in scope.jobs:
            try:
                warn = len(scope.jobs) == 1 and scope.session is None
                values[job] = job_value(workspace, job, args, session=scope.session, warn=warn)
            except (LookupError, ValueError, FileNotFoundError) as e:
                text = message(e)
                sys.stderr.write(f"canary query: {text if job in text else f'{job}: {text}'}\n")
                rc = NOT_FOUND
        if values:
            # Keyed whenever more than one job was named, so a reader can tell which value is
            # whose even when one of them failed.
            emit(args, values, keyed=len(scope.jobs) > 1)
        return rc


def usage_error(text: str) -> int:
    """Report *text*, a misuse of the options, and return the usage exit code."""
    logger.error(text)
    return USAGE_ERROR


def message(e: Exception) -> str:
    if isinstance(e, FileNotFoundError):
        return f"no such file: {e.filename or e}"
    return str(e.args[0]) if e.args else str(e)


def emit(args: argparse.Namespace, values: dict[str, Any], *, keyed: bool) -> int:
    """Print the value of each target, keyed by target with *keyed*, else the one alone."""
    from ..util.query_data import print_json
    from ..util.query_data import print_query_paths

    if not keyed:
        (value,) = values.values()
        if args.list_keys:
            print_query_paths(value)
        else:
            print_json(value, terse=args.terse)
        return 0
    print_json(values, terse=args.terse)
    return 0


def select(data: Any, args: argparse.Namespace) -> Any:
    """The part of *data* at ``args.path``, or the keys under it with ``--list``; no ``__type__``."""
    from ..app.query_helpers import clean
    from ..util.query_data import list_json_object_paths
    from ..util.query_data import query_json

    data = clean(data)
    if args.list_keys:
        return list_json_object_paths(data, args.path)
    return query_json(data, args.path)


def job_value(
    workspace: "Workspace", job: str, args: argparse.Namespace, *, session: str | None, warn: bool
) -> Any:
    """What ``canary query JOB`` prints for *job*: of its latest run or, with *session*,
    of its run in that session.  With *warn*, a note on stderr says when the job ran in more
    than one session."""
    from ..app import query_helpers as qh

    lockfile = qh.job_lockfile(workspace, job, session=session)
    if warn:
        warn_if_superseded(workspace, job)
    data = json.loads(lockfile.read_text())
    # By name, also from an older lock (which stored them under "data").
    if isinstance(measurements := data.get("measurements"), dict):
        data["measurements"] = unnest_measurements(measurements)
    data.pop("records", None)  # an earlier canary's; notes replace them
    run_session = (data.get("workspace") or {}).get("session")
    notes = workspace.db.notes("job", qh.resolve_job_id(workspace, job))
    data["notes"] = [note for note in notes if note["session"] == run_session]
    # env.json is read only for a PATH under "env".
    path = args.path.lstrip(".")
    if path == "env" or path.startswith(("env.", "env[")):
        env_file = lockfile.parent / "env.json"
        if not env_file.exists():
            raise FileNotFoundError(2, "no env.json", str(env_file))
        data["env"] = json.loads(env_file.read_text())
    return select(data, args)


def session_value(workspace: "Workspace", session: str, args: argparse.Namespace) -> Any:
    """What ``canary query SESSION`` prints for *session*."""
    from ..app.query_helpers import resolve_session_dir
    from ..workspace.session import lock_from_index

    session_dir = resolve_session_dir(workspace, session)
    data = lock_from_index(workspace.db, session_dir.name)
    if data is None:
        raise FileNotFoundError(2, "no session record", str(session_dir / "session.lock"))
    return select(data, args)


def warn_if_superseded(workspace: "Workspace", jobid: str) -> None:
    """Note on stderr when a job has results from more than one session: the record is the
    latest run's, and an earlier session's is easy to mistake for it."""
    from ..app.query_helpers import job_result_history

    try:
        job = workspace.find_job(jobid)
        removed = workspace.db.removed_sessions()
        rows = job_result_history(workspace, job.id)
        sessions = [row["session"] for row in rows if row["session"] not in removed]
    except Exception:  # nosec B110 — the note is advisory; never fail the query over it
        return
    if len(sessions) < 2:
        return
    sys.stderr.write(
        f"note: job {job.short_id} ran in {len(sessions)} sessions; this is the latest "
        f"({sessions[-1]}).  canary info {job.short_id} lists every run.\n"
    )
