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

    from .argparsing import Parser

logger = logging.get_logger(__name__)

# Number of jobs below which the full table is always shown (unless --failed).
_AUTO_EXPAND_THRESHOLD = 20

# Default columns for the concise auto-expand view (small runs, ≤ threshold).
_DEFAULT_COLS_CONCISE = "ID,Name,Status,Duration,Details"
# Default columns for the full explicit table (--all or --failed).
_DEFAULT_COLS_FULL = "ID,Name,Session,Exit Code,Duration,Status,Details"


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(Status())


class Status(CanarySubcommand):
    """Print a tabular or JSON summary of test results from the current workspace."""

    name = "status"
    group = "results"
    description = "Print information about a test run"

    def setup_parser(self, parser: "Parser"):
        """Register ``--durations``, ``-o`` columns, ``-r`` report chars, ``--sort-by``, ``--json``, and ``--full-ids``."""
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
            f"[default for small runs: {_DEFAULT_COLS_CONCISE}; "
            f"default for large runs / --all / --failed: {_DEFAULT_COLS_FULL}]. "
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
            "-r",
            dest="report_chars",
            action=ReportCharAction,
            default="dftnrs",
            metavar="char",
            help="Show test summary info as specified by chars: "
            "(p)assed, "
            "(t)imeout "
            "(d)iffed, "
            "(f)ailed, "
            "(r)unning, "
            "(n)ot run, "
            "(s)kipped, "
            "(a)ll (except passed), "
            "(A)ll.  [default: dftnrs]",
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
        group = parser.add_mutually_exclusive_group()
        group.add_argument(
            "--all",
            "-a",
            dest="show_all",
            action="store_true",
            default=False,
            help="Show all jobs regardless of status (overrides default failures-only filter for large runs)",
        )
        group.add_argument(
            "--failed",
            dest="show_failed_only",
            action="store_true",
            default=False,
            help="Show only failed/not-pass jobs (always uses the failures filter, even for small runs)",
        )
        parser.add_argument(
            "--meta",
            action="store_true",
            default=False,
            help="Show the jobs canary made to run others (HPC batches) in place of the "
            "jobs they ran",
        )
        from .scope import add_scope_arguments

        add_scope_arguments(
            parser,
            job_help="Show the result history of JOB (an ID prefix or a name); repeatable; "
            "- reads IDs from stdin, one per line",
            session_help="With -j, show the jobs' results in SESSION only; alone, show the "
            'results of SESSION (a name, a unique prefix, or "latest") instead of each '
            "job's latest",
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

        scope = scope_from_namespace(args, command="status")
        if isinstance(scope, JobScope):
            self.print_spec_status_history(list(scope.jobs), args, session=scope.session)
            return 0
        workspace = Workspace.load()
        db = workspace.db
        if isinstance(scope, SessionScope):
            if args.meta:
                raise ValueError("canary status -s SESSION --meta: not applicable")
            session = resolve_session(workspace, scope.session)
            found = {row["id"]: row for row in db.get_results_for_session(session)}
            if getattr(args, "output_json", False):
                self.print_json(attach_options(db, found), args)
                return 0
            results = attach_hosts(db, attach_options(db, found))
        elif getattr(args, "output_json", False):
            self.print_json(attach_options(db, db.get_results(meta=args.meta)), args)
            return 0
        else:
            results = attach_hosts(
                db, attach_options(db, db.get_results(summary=True, meta=args.meta))
            )

        all_rows = sorted(results.values(), key=sortkey)
        total = len(all_rows)
        show_all: bool = getattr(args, "show_all", False)
        user_cols: str | None = args.format_cols  # None means "use smart default"
        shown = _shown_statuses(args, total)
        detail_rows = filter_by_status(all_rows, shown)
        if shown == "A":
            cols = user_cols or _DEFAULT_COLS_CONCISE
        else:
            cols = user_cols or _DEFAULT_COLS_FULL

        # Inject the resolved column choice so get_status_table_from_rows picks it up.
        args.format_cols = cols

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

        show_failure_summary = (
            getattr(args, "group", False) or (not show_all and total > _AUTO_EXPAND_THRESHOLD)
        ) and not getattr(args, "output_json", False)
        if show_failure_summary:
            from ..app.failure_analysis import collect_failure_groups
            from ..app.failure_analysis import group_failures_by_reason
            from ..app.failure_analysis import needs_triage

            if triage := [r for r in all_rows if needs_triage(r)]:
                # --group reads the logs; the summary a large run gets uses the reasons only.
                group = (
                    collect_failure_groups
                    if getattr(args, "group", False)
                    else group_failures_by_reason
                )
                summary = _build_failure_summary(
                    group(Workspace.load(), triage), triage_hint=group is not collect_failure_groups
                )
                console.print("\n" + summary, highlight=False)

        if args.durations:
            console.print(format_durations(results, args.durations))
        return 0

    def print_json(self, results: dict[str, Any], args: "argparse.Namespace") -> None:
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
        rows = filter_by_status(rows, _shown_statuses(args, len(rows)))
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

    def get_status_table(self, results: dict[str, Any], args: "argparse.Namespace") -> "Table":
        """Build a Rich ``Table`` of test results filtered and sorted per *args*."""
        rows = sorted(results.values(), key=sortkey)
        rows = filter_by_status(rows, args.report_chars)
        return self.get_status_table_from_rows(rows, args)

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

    def print_spec_status_history(
        self, ids: list[str], args: "argparse.Namespace", *, session: str | None = None
    ) -> None:
        """Print the history of results across sessions of each job *ids* names (an id
        prefix or a name, as for ``canary log -j``), or with *session* only its result
        there."""
        from rich import box
        from rich.console import Console
        from rich.table import Table

        from ..workspace.workspace import Workspace

        columns = {
            "Name": "name",
            "ID": "id",
            "Session": "session",
            "Exit Code": "returncode",
            "Duration": "duration",
            "Status": "status_name",
            "Details": "status_reason",
        }
        table = Table(expand=False, box=box.SQUARE)
        for col in columns:
            table.add_column(col)
        from ..app.query_helpers import resolve_job_id
        from ..app.scope import resolve_session

        workspace = Workspace.load()
        db = workspace.db
        only = resolve_session(workspace, session) if session is not None else None
        for arg in ids:
            # Every job an id prefix matches (``canary status -j slurm``: every Slurm batch),
            # else the job a name names.
            results = db.get_result_history(arg) or db.get_result_history(
                resolve_job_id(workspace, arg)
            )
            if only is not None:
                results = [entry for entry in results if entry["session"] == only]
                if not results:
                    raise ValueError(f"job {arg!r} has no result in session {only!r}")
            results.sort(key=lambda entry: (entry["spec_name"], entry["session"]))
            rows: list[tuple[dict[str, Any], str]] = []
            for entry in results:
                rows.append((entry, ""))
                if entry["meta"]:
                    launched = db.get_launched_results(entry["session"], entry["id"])
                    rows.extend((r, "  ") for r in sorted(launched, key=lambda r: r["spec_name"]))
            options = db.spec_options([entry["id"] for entry, _ in rows])
            for entry, indent in rows:
                entry = {**entry, "options": options.get(entry["id"])}
                cells = [
                    get_attribute(entry, key, full_ids=args.full_ids) for key in columns.values()
                ]
                table.add_row(indent + cells[0], *cells[1:])
        console = Console()
        console.print(table)


def _shown_statuses(args: "argparse.Namespace", total: int) -> str:
    """The ``-r`` characters of the jobs to list: those of ``-r`` if given or with
    ``--failed``, else every job with ``--all`` or in a small run, else the default's."""
    if getattr(args, "show_failed_only", False) or getattr(args, "report_chars_given", False):
        return args.report_chars
    if getattr(args, "show_all", False) or total <= _AUTO_EXPAND_THRESHOLD:
        return "A"
    return args.report_chars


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


def _build_failure_summary(groups: list[dict], *, triage_hint: bool = True) -> str:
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
        *([("Triage first:", "[bold]canary status --group[/bold]")] if triage_hint else []),
        ("To view a job's output:", "[bold]canary log -j[/bold] [dim]<ID>[/dim]"),
        ("To rerun failures:", "[bold]canary run --only failed[/bold]"),
    ]
    width = max(len(label) for label, _ in hints)
    lines.append("")
    lines.extend(f"  {label:<{width}}  {command}" for label, command in hints)
    return "\n".join(lines)


class ReportCharAction(argparse.Action):
    """Validate and store the ``-r`` report-character filter string."""

    chars = "pftdfnrsxaA"

    def __call__(self, parser, namespace, values, option_string=None):
        for value in values:
            if value not in self.chars:
                parser.error(f"Invalid report char {value!r}, choose any from {self.chars!r}")
        setattr(namespace, self.dest, values)
        namespace.report_chars_given = True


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


def filter_by_status(rows: list[dict], chars: str | None) -> list[dict]:
    """Return the subset of *rows* whose status matches the report-character filter *chars*."""
    from ..core.status import Outcome

    chars = chars or "dftnrs"
    if "A" in chars:
        return rows
    keep = [False] * len(rows)
    for i, row in enumerate(rows):
        status: _Status = row["status"]
        state: JobState = row["state"]
        if "a" in chars:
            keep[i] = not status.is_success()
        elif status.is_skipped():
            keep[i] = "s" in chars
        elif status.is_success():
            keep[i] = "p" in chars
        elif status.outcome in (Outcome.FAILED, Outcome.ERROR, Outcome.BROKEN):
            keep[i] = "f" in chars
        elif status.is_diffed():
            keep[i] = "d" in chars
        elif status.is_timeout():
            keep[i] = "t" in chars
        elif state.is_running():
            keep[i] = "r" in chars
        elif not state.is_done():
            keep[i] = "n" in chars
        elif status.is_cancelled():
            keep[i] = "n" in chars
        else:
            logger.warning(f"Unhandled status {status}")
    return [row for i, row in enumerate(rows) if keep[i]]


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
