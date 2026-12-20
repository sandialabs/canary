# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Implements the ``canary status`` subcommand for displaying test run results."""

import argparse
import io
import json
import sys
from typing import TYPE_CHECKING
from typing import Any

from ..core.job import JobState
from ..core.jobspec import short_id
from ..core.status import Status as _Status
from ..plugins.hookspec import hookimpl
from ..util import glyphs
from ..util import logging
from ..util.filesystem import other_host
from .base import CanarySubcommand

if TYPE_CHECKING:
    from rich.table import Table

    from ..app.scope import Scope
    from ..workspace.workspace import Workspace
    from .argparsing import Parser

logger = logging.get_logger(__name__)

#: The columns of the table, unless -o names others.
_DEFAULT_COLS = "ID,Name,Status,Duration,Details"


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(Status())


class Status(CanarySubcommand):
    """Print a tabular or JSON summary of test results from the current workspace."""

    name = "status"
    group = "results"
    description = "Print information about a test run"

    def setup_parser(self, parser: "Parser"):
        """Register ``--durations``, ``-o`` columns, ``--outcome``, ``--sort-by``, ``--json``,
        ``--full-ids``, ``--group`` and ``-j/-s``."""
        parser.add_argument("-i", "--interactive", action="store_true", help="Interactive status")
        parser.add_argument(
            "--durations",
            nargs="?",
            type=int,
            const=10,
            metavar="N",
            help="Show N slowest test durations (N<0 for all) [default: 10]",
        )
        parser.add_argument(
            "-o",
            dest="format_cols",
            default=None,
            action=StatusFormatAction,
            help="Comma separated list of fields to print to the screen "
            f"[default: {_DEFAULT_COLS}]. "
            "Choices are:\n\n"
            "• ID: the job ID (7-char prefix by default; use --full-ids for full 64-char ID)\n\n"
            "• Name: the job name\n\n"
            "• FullName: the job full name (name including relative execution path)\n\n"
            "• FilePath: path to the test file relative to file_root\n\n"
            "• Session: the session name the job was last ran in\n\n"
            "• Exit Code: the job's exit code\n\n"
            "• Duration: job duration\n\n"
            "• Status: job exit status\n\n"
            "• Details: additional details, if any\n\n",
        )
        parser.add_argument(
            "--outcome",
            dest="outcomes",
            action=OutcomeAction,
            default=None,
            metavar="NAME[,NAME...]",
            help="Show the jobs of these outcomes or categories, as the Status column names "
            "them (SUCCESS, FAILED, DIFFED, TIMEOUT, SKIPPED, ...; PASS, FAIL, ABORTED, NOTRUN; "
            "RUNNING), or all [default: the jobs that did not pass; with -j, the jobs named]",
        )
        parser.add_argument(
            "--sort-by",
            default="name",
            choices=("duration", "name"),
            help="Sort cases by this field [default: %(default)s]",
        )
        parser.add_argument(
            "--json",
            dest="output_json",
            action="store_true",
            default=False,
            help="Emit results as a JSON array instead of a terminal table",
        )
        parser.add_argument(
            "--full-ids",
            dest="full_ids",
            action="store_true",
            default=False,
            help="Show full 64-character spec IDs instead of 7-character prefixes",
        )
        parser.add_argument(
            "--group",
            action="store_true",
            default=False,
            help="Group the jobs that did not pass by the failure in their logs (the exception "
            "and the frame it came from), after the table; with --json, print the groups",
        )
        from .scope import add_scope_arguments

        add_scope_arguments(
            parser,
            job_help="Show the status of JOB (an ID prefix, a name, or a glob pattern); "
            "repeatable; - reads IDs from stdin, one per line",
            session_help="Show the status of the jobs in SESSION instead of each job's latest "
            '(a name, a unique prefix, or "latest"); with -j, of their runs there',
        )

    def execute(self, args: "argparse.Namespace") -> int:
        """Load workspace results and print the status table or JSON output, returning 0."""
        from rich.console import Console

        from .. import config
        from .. import tui
        from ..stop import StopExecution
        from ..util.pager import page_rich
        from ..workspace.workspace import NotAWorkspaceError
        from ..workspace.workspace import Workspace

        if getattr(args, "interactive", False):
            try:
                return tui.run(refresh_interval=2.0)
            except NotAWorkspaceError:
                raise StopExecution("canary status must be run inside a workspace", 1) from None

        from ..app.scope import JobScope
        from ..app.scope import SessionScope
        from ..app.scope import resolve_session
        from .scope import scope_from_namespace

        try:
            scope = scope_from_namespace(args, command="status")
        except ValueError as e:
            logger.error(str(e))
            return 2
        workspace = Workspace.load()
        db = workspace.db
        if isinstance(scope, (JobScope, SessionScope)):
            try:
                if isinstance(scope, JobScope):
                    found = job_rows(workspace, list(scope.jobs), scope.session)
                else:
                    session = resolve_session(workspace, scope.session)
                    found = {row["id"]: row for row in db.get_results_for_session(session)}
            except (LookupError, ValueError, FileNotFoundError) as e:
                logger.error(str(e.args[0] if e.args else e))
                return 1
            if getattr(args, "output_json", False):
                self.print_json(attach_options(db, found), args, scope)
                return 0
            results = attach_hosts(db, attach_options(db, found))
        elif getattr(args, "output_json", False):
            self.print_json(attach_options(db, db.get_results()), args, scope)
            return 0
        else:
            results = attach_hosts(db, attach_options(db, db.get_results(summary=True)))

        all_rows = sorted(results.values(), key=sortkey)
        total = len(all_rows)
        detail_rows = filter_by_outcome(all_rows, shown_outcomes(args, scope))
        # Inject the resolved column choice so get_status_table_from_rows picks it up.
        args.format_cols = args.format_cols or _DEFAULT_COLS

        console = Console()

        if total == 0:
            console.print("[dim]No results found in workspace.[/dim]")
            return 0

        summary_line = _build_summary_line(all_rows)
        if not detail_rows:
            # All jobs passed (or nothing matched the filter) — nothing more to print.
            console.print(summary_line)
            return 0

        table = self.get_status_table_from_rows(detail_rows, args)
        page_rich(console, table, table.row_count, no_pager=config.get("no_pager"))
        console.print(summary_line)

        if getattr(args, "group", False):
            from ..app.failure_analysis import collect_failure_groups
            from ..app.failure_analysis import needs_triage

            if triage := [r for r in all_rows if needs_triage(r)]:
                summary = _build_failure_summary(collect_failure_groups(workspace, triage))
                console.print("\n" + summary, highlight=False)

        if args.durations:
            console.print(format_durations(results, args.durations))
        return 0

    def print_json(
        self, results: dict[str, Any], args: "argparse.Namespace", scope: "Scope" = None
    ) -> None:
        """Emit the matching jobs' records (see ``row_to_job_entry``) as a JSON array, or
        with ``--group`` the groups of the jobs that did not pass."""
        from ..app.failure_analysis import collect_failure_groups
        from ..app.failure_analysis import needs_triage
        from ..app.query_helpers import row_to_job_entry
        from ..workspace.workspace import Workspace

        rows = sorted(results.values(), key=sortkey)
        if getattr(args, "group", False):
            triage = [row for row in rows if needs_triage(row)]
            json.dump(collect_failure_groups(Workspace.load(), triage), sys.stdout, indent=2)
            sys.stdout.write("\n")
            return
        rows = filter_by_outcome(rows, shown_outcomes(args, scope))
        workspace = Workspace.load()
        cache: dict = {}  # the job that launched each session, read once per session
        out = [row_to_job_entry(workspace, row, cache) for row in rows]
        for record, row in zip(out, rows):
            record["options"] = row.get("options")
        if not getattr(args, "full_ids", False):
            for record in out:
                record["id"] = short_id(record["id"])
        json.dump(out, sys.stdout, indent=2)
        sys.stdout.write("\n")

    def get_status_table_from_rows(self, rows: list[dict], args: "argparse.Namespace") -> "Table":
        """Build a Rich ``Table`` from a pre-filtered list of result rows."""
        from rich import box
        from rich.table import Table

        cols = args.format_cols.split(",")

        table = Table(expand=True, box=box.SQUARE)
        for col in cols:
            table.add_column(col)

        col_map: dict[str, str] = {
            "ID": "id",
            "Name": "name",
            "FullName": "fullname",
            "FilePath": "file_path",
            "Session": "session",
            "Exit Code": "returncode",
            "Duration": "duration",
            "Status": "status_name",
            "Details": "status_reason",
        }
        for row in rows:
            r: list[str] = []
            for col in cols:
                key = col_map[col]
                value = get_attribute(row, key, full_ids=getattr(args, "full_ids", False))
                r.append(value)
            table.add_row(*r)
        return table


def job_rows(
    workspace: "Workspace", ids: list[str], session: str | None
) -> dict[str, dict[str, Any]]:
    """The latest result of each job *ids* names, or with *session* its result there.

    Raises:
        ValueError: If an item names no job, or a job has no result (in *session*).
    """
    from ..app.query_helpers import resolve_job_id
    from ..app.scope import resolve_session

    db = workspace.db
    only = resolve_session(workspace, session) if session is not None else None
    found: dict[str, dict[str, Any]] = {}
    for arg in ids:
        spec_id = resolve_job_id(workspace, arg)
        if only is None:
            row = db.get_results(ids=[spec_id]).get(spec_id)
        else:
            row = db.get_result(spec_id, only)
        if row is None:
            where = "" if only is None else f" in session {only}"
            raise ValueError(f"job {short_id(spec_id)} has no result{where}")
        found[spec_id] = row
    return found


def shown_outcomes(args: "argparse.Namespace", scope: "Scope" = None) -> list[str] | None:
    """The ``--outcome`` names of the jobs to list: those given, else every job named with
    ``-j`` (``["all"]``), else ``None``: the jobs that did not pass."""
    from ..app.scope import JobScope

    if args.outcomes is not None:
        return args.outcomes
    return ["all"] if isinstance(scope, JobScope) else None


def sortkey(row: dict) -> tuple:
    """Return a sort tuple for a result row: ``(category_rank, outcome, duration)``."""
    c = 1
    if row["status"].is_success():
        c = 0
    if row["status"].is_failure():
        c = 2
    return (c, row["status"].outcome, row["timekeeper"].duration())


def _build_summary_line(rows: list[dict]) -> str:
    """Return a Rich-markup summary string for *rows*, e.g. ``"5 jobs: 3 passed, 2 failed"``.

    Always non-empty. When everything passes the line is green; when there are
    failures it names each non-pass category.
    """
    from ..core.status import Outcome

    total = len(rows)
    counts: dict[str, int] = {}
    for row in rows:
        status: _Status = row["status"]
        state: JobState = row["state"]
        if status.is_success():
            key = "passed"
        elif status.is_skipped():
            key = "skipped"
        elif status.is_diffed():
            key = "diffed"
        elif status.is_timeout():
            key = "timeout"
        elif status.outcome in (Outcome.FAILED, Outcome.ERROR, Outcome.BROKEN):
            key = "failed"
        elif state.is_running():
            key = "running"
        elif not state.is_done():
            key = "not run"
        elif status.is_cancelled():
            key = "cancelled"
        else:
            key = "other"
        counts[key] = counts.get(key, 0) + 1

    job_word = "job" if total == 1 else "jobs"
    passed = counts.get("passed", 0)

    if passed == total:
        return f"[green]{total} {job_word}: {total} passed[/green]"

    parts: list[str] = []
    if passed:
        parts.append(f"[green]{passed} passed[/green]")
    for key in (
        "failed",
        "diffed",
        "timeout",
        "running",
        "skipped",
        "not run",
        "cancelled",
        "other",
    ):
        n = counts.get(key, 0)
        if n:
            color = (
                "red"
                if key in ("failed",)
                else "yellow"
                if key in ("diffed", "timeout")
                else "cyan"
                if key in ("running",)
                else "dim"
            )
            parts.append(f"[{color}]{n} {key}[/{color}]")
    detail = ", ".join(parts)
    return f"[bold]{total} {job_word}:[/bold] {detail}"


def attach_options(db: Any, results: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Give each of *results*' rows the ``-o`` options its spec was generated with."""
    options = db.spec_options(list(results)) if results else {}
    for id, row in results.items():
        row["options"] = options.get(id)
    return results


def attach_hosts(db: Any, results: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Give each of *results*' running rows the ``host`` its session runs on, if another."""
    running = [row for row in results.values() if row["state"].is_running()]
    if running:
        hosts = db.session_hosts({row["session"] for row in running})
        for row in running:
            row["host"] = other_host(hosts.get(row["session"]))
    return results


def display_name(row: dict[str, Any]) -> str:
    """The job's name, followed by the options it was generated with: ``check +big``.

    A test added with and without ``-o`` options is two jobs of one name.
    """
    from ..core.jobspec import options_dirname

    if variant := options_dirname(row.get("options")):
        return f"{row['spec_name']} {variant}"
    return row["spec_name"]


def get_attribute(row: dict[str, Any], attr: str, *, full_ids: bool = False) -> str:
    """Extract a display string for column *attr* from a result *row*.

    Args:
        row: A workspace result dict containing job metadata.
        attr: The column key (e.g. ``"id"``, ``"name"``, ``"duration"``).
        full_ids: When ``True``, return the full 64-character ID rather than a 7-char prefix.

    Returns:
        A formatted string suitable for display in a status table cell.

    Raises:
        AttributeError: If *attr* is not a recognised column key.
    """
    if attr == "id":
        return row["id"] if full_ids else short_id(row["id"])
    elif attr == "name":
        return display_name(row)
    elif attr == "fullname":
        return row["spec_fullname"]
    elif attr == "file_path":
        return row.get("file_path", "")
    elif attr == "session":
        return row["session"]
    elif attr == "returncode":
        return str(row["status"].code)
    elif attr == "duration":
        return dformat(row["timekeeper"].duration())
    elif attr == "status_name":
        state: JobState = row["state"]
        status: _Status = row["status"]
        if state.is_running() and status.is_unset():
            # Only on its host can a job be seen to have stopped.
            where = f" on {host}" if (host := row.get("host")) else ""
            return f"[cyan]RUNNING{where}[/cyan]"
        return status.display_name(style="rich")
    elif attr == "status_reason":
        return row["status"].reason or ""
    raise AttributeError(attr)


def _build_failure_summary(groups: list[dict]) -> str:
    """Return a Rich-markup failure-summary block for *groups*, the failure groups of
    ``failure_analysis``, with the job names in each and hint lines for the next actions
    an analyst should take.
    """
    from rich.markup import escape

    total = sum(group["count"] for group in groups)
    noun = "job" if total == 1 else "jobs"

    lines: list[str] = [f"[bold]Failure summary[/bold] ({total} {noun}):"]
    for group in groups:
        count = group["count"]
        names = ", ".join(job["name"] for job in group["jobs"][:4])
        if count > 4:
            names += f", … (+{count - 4} more)"
        outcomes = ", ".join(f"{name}:{value}" for name, value in sorted(group["outcomes"].items()))
        # Names, reasons and outcomes are text, not markup: "[FAIL:2]" or a "[...]" in an
        # error message would otherwise be read as a style.
        text = escape(f"{group['signature_normalized']} [{outcomes}] {names}")
        lines.append(f"  [red]{count}[/red] {text}")

    hints = [
        ("To view a job's output:", "[bold]canary log -j[/bold] [dim]<ID>[/dim]"),
        ("To rerun failures:", "[bold]canary run --only failed[/bold]"),
    ]
    width = max(len(label) for label, _ in hints)
    lines.append("")
    lines.extend(f"  {label:<{width}}  {command}" for label, command in hints)
    return "\n".join(lines)


#: What ``--outcome`` takes besides the outcome and category names.
OUTCOME_WORDS = ("all", "RUNNING")


class OutcomeAction(argparse.Action):
    """Validate and store ``--outcome``: comma-separated outcome or category names (any case)."""

    def __call__(self, parser, namespace, values, option_string=None):
        from ..core.status import Category
        from ..core.status import Outcome

        known = list(
            dict.fromkeys([*OUTCOME_WORDS, *(c.name for c in Category), *(o.name for o in Outcome)])
        )
        names = []
        for value in str(values).split(","):
            if not (name := match_case_insensitive(value.strip(), known)):
                parser.error(f"--outcome: unknown name {value!r}, choose from {', '.join(known)}")
            names.append(name)
        setattr(namespace, self.dest, names)


class StatusFormatAction(argparse.Action):
    """Validate and normalise the ``-o`` comma-separated column list (case-insensitive)."""

    _choices: list[str] = [
        "ID",
        "FullName",
        "Name",
        "FilePath",
        "Session",
        "Exit Code",
        "Duration",
        "Status",
        "Details",
    ]

    def __call__(self, parser, namespace, values, option_string=None):
        assert isinstance(values, str)
        items = values.split(",")
        for i, item in enumerate(items):
            if choice := match_case_insensitive(item, self._choices):
                items[i] = choice
            else:
                choices = ",".join(self._choices)
                parser.error(f"Invalid status format {item!r}, choose from {choices}")
        values = ",".join(items)
        setattr(namespace, self.dest, values)


def match_case_insensitive(s: str, choices: list[str]) -> str | None:
    """Return the matching choice for *s* (case-insensitive), or ``None`` if not found."""
    for choice in choices:
        if s.lower() == choice.lower():
            return choice
    return None


def filter_by_outcome(rows: list[dict], names: list[str] | None) -> list[dict]:
    """The *rows* of a job whose outcome, its category, ``RUNNING`` (a job running that has
    no outcome yet) or ``NOTRUN`` (one waiting to) is one of *names*; ``all`` keeps every row, and ``None`` the rows of
    the jobs that did not pass."""
    from ..core.status import Category

    if names is None:
        return [row for row in rows if row["status"].category != Category.PASS]
    if "all" in names:
        return rows
    wanted = set(names)

    def names_of(row: dict) -> set[str]:
        status: _Status = row["status"]
        state: JobState = row["state"]
        found = {status.outcome.name, status.category.name}
        if status.is_unset():
            found.add("RUNNING" if state.is_running() else "NOTRUN")
        return found

    return [row for row in rows if wanted & names_of(row)]


def format_durations(results: dict[str, Any], N: int) -> str:
    """Return a formatted string listing the *N* slowest test durations."""
    rows = sorted(results.values(), key=lambda x: x["timekeeper"].duration())
    ix = list(range(len(rows)))
    if N > 0:
        ix = ix[-N:]
    kwds = {"t": glyphs.turtle, "N": N}
    fp = io.StringIO()
    fp.write("%(t)s%(t)s Slowest %(N)d durations %(t)s%(t)s\n" % kwds)
    for i in ix:
        duration = rows[i]["timekeeper"].duration()
        if duration < 0:
            continue
        name = display_name(rows[i])
        id = short_id(rows[i]["id"])
        fp.write("  %6.2f   %s %s\n" % (duration, id, name))
    return fp.getvalue().strip()


def dformat(arg: float) -> str:
    """Format a duration *arg* as ``"%.2f"`` or ``"NA"`` if negative."""
    return "NA" if arg < 0 else f"{arg:.02f}"
