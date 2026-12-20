# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""canary query: the record of a job or a session, as JSON.

.. code-block:: text

   canary query -j JOB [PATH]       The job's record: its latest run's testcase.lock, with
                                    measurements by name and, under "env", its env.json
   canary query -j JOB -s S [PATH]  The record of the job's run in session S
   canary query -s SESSION [PATH]   The session's record

PATH selects part of the record (``status.outcome``, ``measurements.flux``, ``env.HOME``).
``-j`` is repeatable, and ``-j -`` reads job IDs from stdin, one per line; with more than
one job the output is an object keyed by each job as it was named.  Lists of jobs and
sessions come from ``canary status --json`` and ``canary log --json``.
"""

import argparse
import json
import sys
from typing import TYPE_CHECKING
from typing import Any

from ..core.job import unnest_measurements
from ..plugins.hookspec import hookimpl
from ..util import logging
from .base import CanarySubcommand

if TYPE_CHECKING:
    from ..workspace.workspace import Workspace
    from .argparsing import Parser

logger = logging.get_logger(__name__)

#: The options that read something of a job other than its record; at most one is given.
JOB_MODES = ("history", "blockers", "missing_inputs", "cache")


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(Query())


class Query(CanarySubcommand):
    """The record of a job (``-j``) or a session (``-s``), or part of it, as JSON."""

    name = "query"
    group = "results"
    description = "Print the record of a job or a session as JSON"
    epilog = (
        "Lists of jobs and sessions: canary status --json, canary log --json\n\n"
        "Examples:\n\n"
        "[pad]canary query -j abc1234\n\n"
        "[pad]canary query -j abc1234 status.outcome\n\n"
        "[pad]canary query -j abc1234 measurements --list\n\n"
        "[pad]canary query -j abc1234 env.CUDA_VISIBLE_DEVICES\n\n"
        "[pad]canary query -j abc1234 --history\n\n"
        "[pad]canary query -j abc1234 -s 2026-11-11T16-21-16 measurements\n\n"
        "[pad]canary query -j abc1234 --blockers --recursive\n\n"
        "[pad]canary query -s latest summary.outcomes\n\n"
        "[pad]canary status --json --failed | jq -r '.[].id' | canary query -j - status.reason"
    )

    def setup_parser(self, parser: "Parser") -> None:
        """Register ``-j/-s`` (:func:`.scope.add_scope_arguments`), ``PATH`` and the options."""
        from .scope import add_scope_arguments

        add_scope_arguments(
            parser,
            job_help="Print JOB's record (an ID prefix or a name); repeatable; - reads IDs "
            "from stdin, one per line",
            session_help="With -j, the jobs' records from SESSION's run; alone, SESSION's record "
            '(a name, a unique prefix, or "latest")',
            positional=False,
        )
        parser.add_argument(
            "path",
            nargs="?",
            default=".",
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
        parser.add_argument("--clean", action="store_true", help="Strip __type__ wrappers")
        parser.add_argument("--terse", action="store_true", help="Compact single-line JSON")
        parser.add_argument(
            "--history",
            action="store_true",
            help="With -j: every run of the job, oldest first, each with its session, status, "
            "timings, measurements and records",
        )
        parser.add_argument(
            "--blockers",
            action="store_true",
            help="With -j: which dependency failures kept the job from running",
        )
        parser.add_argument(
            "--recursive",
            action="store_true",
            help="With --blockers: include transitive upstream dependencies",
        )
        parser.add_argument(
            "--signatures",
            action="store_true",
            help="With --blockers: include the grouped root failure signatures",
        )
        parser.add_argument(
            "--missing-inputs",
            action="store_true",
            help="The staged inputs that are missing, of the job or across the session",
        )
        parser.add_argument(
            "--cache", action="store_true", help="With -j: the job's timing cache entry"
        )

    def execute(self, args: argparse.Namespace) -> int:
        from ..app.scope import JobScope
        from ..workspace.workspace import Workspace
        from .scope import scope_from_namespace

        try:
            scope = scope_from_namespace(args, command="query")
        except ValueError as e:
            return usage_error(str(e))
        if scope is None:
            return usage_error("canary query: name a job with -j JOB or a session with -s SESSION")
        modes = [mode for mode in JOB_MODES if getattr(args, mode, False)]
        if len(modes) > 1:
            flags = " and ".join("--" + mode.replace("_", "-") for mode in modes)
            return usage_error(f"canary query: {flags} cannot be combined")
        for flag in ("recursive", "signatures"):
            if getattr(args, flag) and not args.blockers:
                return usage_error(f"canary query: --{flag} needs --blockers")
        if modes and modes[0] in ("blockers", "missing_inputs"):
            flag = "--" + modes[0].replace("_", "-")
            if args.path != ".":
                return usage_error(f"canary query: PATH does not apply to {flag}")
            if args.list_keys:
                return usage_error(f"canary query: --list does not apply to {flag}")
        workspace = Workspace.load()
        if not isinstance(scope, JobScope):
            if modes and modes != ["missing_inputs"]:
                flag = "--" + modes[0].replace("_", "-")
                return usage_error(f"canary query: {flag} is not applicable to a session")
            value = session_value(workspace, scope.session, args)
            return emit(args, {scope.session: value}, keyed=False)
        if scope.session is not None and modes and modes != ["missing_inputs"]:
            flag = "--" + modes[0].replace("_", "-")
            return usage_error(
                f"canary query -j JOB -s SESSION {flag}: not applicable; {flag} is of the job, "
                "not of one run"
            )
        values: dict[str, Any] = {}
        rc = 0
        for job in scope.jobs:
            try:
                warn = len(scope.jobs) == 1 and scope.session is None
                values[job] = job_value(workspace, job, args, session=scope.session, warn=warn)
            except (LookupError, ValueError, FileNotFoundError) as e:
                text = message(e)
                sys.stderr.write(f"canary query: {text if job in text else f'{job}: {text}'}\n")
                rc = 1
        if values:
            # Keyed whenever more than one job was named, so a reader can tell which value is
            # whose even when one of them failed.
            emit(args, values, keyed=len(scope.jobs) > 1)
        return rc


def usage_error(text: str) -> int:
    """Report *text*, a misuse of the options, and return the usage exit code."""
    logger.error(text)
    return 2


def message(e: Exception) -> str:
    if isinstance(e, FileNotFoundError):
        return f"no such file: {e.filename or e}"
    return str(e.args[0]) if e.args else str(e)


def emit(args: argparse.Namespace, values: dict[str, Any], *, keyed: bool) -> int:
    """Print the value of each target, keyed by target with *keyed*, else the one alone."""
    from ..app.query_helpers import clean
    from ..util.query_data import print_json
    from ..util.query_data import print_query_paths

    if args.clean:
        values = {key: clean(value) for key, value in values.items()}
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
    """The part of *data* at ``args.path``, or with ``--list`` the keys under it."""
    from ..util.query_data import list_json_object_paths
    from ..util.query_data import query_json

    if args.list_keys:
        return list_json_object_paths(data, args.path)
    return query_json(data, args.path)


def job_value(
    workspace: "Workspace", job: str, args: argparse.Namespace, *, session: str | None, warn: bool
) -> Any:
    """What ``canary query -j JOB`` prints for *job*: of its latest run or, with *session*,
    of its run in that session.  With *warn*, a note on stderr says when the job ran in more
    than one session."""
    from ..app import query_helpers as qh
    from ..app.queries import job_history

    if args.blockers:
        return qh.job_blockers(workspace, job, recursive=args.recursive, signatures=args.signatures)
    if args.missing_inputs:
        return qh.missing_inputs(workspace, qh.job_row(workspace, job, session))
    if args.history:
        if history := job_history(job):
            return select(history, args)
        raise LookupError("no run history")
    if args.cache:
        cache_path = qh.find_cache_path(workspace.find_job(job))
        if cache_path is None:
            raise LookupError("no timing cache entry")
        return select(json.loads(cache_path.read_text()), args)

    lockfile = qh.job_lockfile(workspace, job, session=session)
    if warn:
        warn_if_superseded(workspace, job)
    data = json.loads(lockfile.read_text())
    # By name, also from an older lock (which stored them under "data").
    if isinstance(measurements := data.get("measurements"), dict):
        data["measurements"] = unnest_measurements(measurements)
    # env.json is read only for a PATH under "env".
    path = args.path.lstrip(".")
    if path == "env" or path.startswith(("env.", "env[")):
        env_file = lockfile.parent / "env.json"
        if not env_file.exists():
            raise FileNotFoundError(2, "no env.json", str(env_file))
        data["env"] = json.loads(env_file.read_text())
    return select(data, args)


def session_value(workspace: "Workspace", session: str, args: argparse.Namespace) -> Any:
    """What ``canary query -s SESSION`` prints for *session*."""
    from ..app.paths import source_remapper
    from ..app.query_helpers import db_results_for_session
    from ..app.query_helpers import missing_inputs
    from ..app.query_helpers import resolve_session_dir
    from ..workspace.session import lock_from_index

    session_dir = resolve_session_dir(workspace, session)
    if args.missing_inputs:
        remap = source_remapper(workspace)
        rows = db_results_for_session(workspace, session_dir.name)
        return [item for row in rows for item in missing_inputs(workspace, row, remap)]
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
        sessions = [row["session"] for row in job_result_history(workspace, job.id)]
    except Exception:  # nosec B110 — the note is advisory; never fail the query over it
        return
    if len(sessions) < 2:
        return
    sys.stderr.write(
        f"note: job {job.short_id} ran in {len(sessions)} sessions; this is the latest "
        f"({sessions[-1]}).  --history lists every run.\n"
    )
