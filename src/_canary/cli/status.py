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
from ..util.json_helper import finite
from ..util.returncode import USAGE_ERROR
from .base import CanarySubcommand

if TYPE_CHECKING:
    from rich.table import Table

    from ..app.scope import Scope
    from ..workspace.workspace import Workspace
    from .argparsing import Parser

logger = logging.get_logger(__name__)

#: The columns of the table, unless -o names others.
_DEFAULT_COLS = "ID,Name,Status,Duration,Details"

#: How many of the jobs that passed are listed, unless --outcome or -j says which jobs to:
#: as many as canary run's table does (``console.MAX_PER_CATEGORY``, not imported here for
#: what it would add to every command's start).
MAX_PASSED = 10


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
            "RUNNING), or all [default: the first "
            f"{MAX_PASSED} jobs that passed and every one that did not; with -j, the jobs named; with --json, the jobs that "
            "did not pass]",
        )
        # Kept, undocumented, for backward compatibility through 2027: spells --outcome.
        parser.add_argument(
            "-r",
            dest="outcomes",
            action=ReportCharAction,
            default=None,
            metavar="CHARS",
            help=argparse.SUPPRESS,
        )
        parser.add_argument(
            "--sort-by",
            default="name",
            choices=("duration", "name"),
            help="Sort the jobs of each category (PASS, ..., FAIL) by this field "
            "[default: %(default)s]",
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
            '(a name, a unique prefix, or "LATEST"); with -j, of their runs there',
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

        from ..app.meta import meta_row
        from ..app.scope import JobScope
        from ..app.scope import SessionScope
        from ..app.scope import resolve_session
        from ..app.status import attach_stale
        from ..app.status import job_rows as status_job_rows
        from .scope import scope_from_namespace

        try:
            scope = scope_from_namespace(args, command="status")
        except ValueError as e:
            logger.error(str(e))
            return USAGE_ERROR
        workspace = Workspace.load()
        db = workspace.db
        if getattr(args, "output_json", False):
            return print_json(workspace, args, scope)
        if isinstance(scope, (JobScope, SessionScope)):
            try:
                if isinstance(scope, JobScope):
                    found = status_job_rows(workspace, list(scope.jobs), scope.session)
                else:
                    session = resolve_session(workspace, scope.session)
                    found = {row["id"]: row for row in db.get_results_for_session(session)}
            except (LookupError, ValueError, FileNotFoundError) as e:
                logger.error(str(e.args[0] if e.args else e))
                return 1
            results = attach_hosts(db, attach_options(db, found))
        else:
            results = attach_hosts(db, attach_options(db, db.get_results(summary=True)))
        attach_stale(db, results)

        from ..app.status import filter_by_outcome

        all_rows = sort_rows(list(results.values()), args.sort_by)
        total = len(all_rows)
        outcomes = shown_outcomes(args, scope)
        omitted = 0
        if outcomes is None:
            detail_rows, omitted = limit_passed(all_rows)
        else:
            detail_rows = filter_by_outcome(all_rows, outcomes)
        if scope is None:
            meta = [meta_row(workspace, id) for id in db.meta_ids() if db.jobs_below([id])]
            detail_rows += filter_by_outcome(sort_rows(meta, "name"), outcomes or ["all"])
        all_rows = [row for row in all_rows if not row.get("meta")]
        # Inject the resolved column choice so get_status_table_from_rows picks it up.
        args.format_cols = args.format_cols or _DEFAULT_COLS

        console = Console()

        if total == 0 and not detail_rows:
            console.print("[dim]No results found in workspace.[/dim]")
            return 0

        if detail_rows:
            session = scope.session if scope is not None else None
            table = self.get_status_table_from_rows(
                detail_rows, args, omitted=omitted, session=session
            )
            page_rich(console, table, table.row_count, no_pager=config.get("no_pager"))
        if all_rows:
            console.print(_build_summary_line(all_rows))

        if getattr(args, "group", False):
            from ..app.failure_analysis import collect_failure_groups
            from ..app.failure_analysis import needs_triage

            if triage := [r for r in all_rows if needs_triage(r)]:
                summary = _build_failure_summary(collect_failure_groups(workspace, triage))
                console.print("\n" + summary, highlight=False)

        if args.durations:
            console.print(format_durations(results, args.durations), markup=False)
        return 0

    def get_status_table_from_rows(
        self,
        rows: list[dict],
        args: "argparse.Namespace",
        *,
        omitted: int = 0,
        session: str | None = None,
    ) -> "Table":
        """Build a Rich ``Table`` from a pre-filtered list of result rows, those of the jobs
        that passed first.  After them a row says that *omitted* more passed (in *session*)."""
        from rich import box
        from rich.table import Table
        from rich.text import Text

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
            if omitted and not row["status"].is_success():
                add_omitted_row(table, omitted, session=session)
                omitted = 0
            r: list[str | Text] = []
            for col in cols:
                key = col_map[col]
                value = get_attribute(row, key, full_ids=getattr(args, "full_ids", False))
                # Names, paths and reasons are text: a "[...]" in one is not a style.
                r.append(value if key == "status_name" else Text(value))
            table.add_row(*r)
        if omitted:
            add_omitted_row(table, omitted, session=session)
        return table


def print_json(workspace: "Workspace", args: "argparse.Namespace", scope: "Scope") -> int:
    """Emit :func:`~_canary.app.status.status_records` of the jobs *scope* names, as
    ``/canary/status`` answers them."""
    from ..app.scope import JobScope
    from ..app.status import status_records

    jobs = list(scope.jobs) if isinstance(scope, JobScope) else None
    try:
        records = status_records(
            workspace,
            jobs=jobs,
            session=scope.session if scope is not None else None,
            outcomes=args.outcomes,
            group=getattr(args, "group", False),
            full_ids=getattr(args, "full_ids", False),
        )
    except (LookupError, ValueError, FileNotFoundError) as e:
        logger.error(str(e.args[0] if e.args else e))
        return 1
    json.dump(finite(records), sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


def shown_outcomes(args: "argparse.Namespace", scope: "Scope" = None) -> list[str] | None:
    """The ``--outcome`` names of the jobs to list: those given, else every job named with
    ``-j`` (``["all"]``), else ``None``: every job, as :func:`limit_passed` limits them."""
    from ..app.scope import JobScope

    if args.outcomes is not None:
        return args.outcomes
    return ["all"] if isinstance(scope, JobScope) else None


def sort_rows(rows: list[dict[str, Any]], by: str) -> list[dict[str, Any]]:
    """*rows* by category, passes first and failures last, where they are nearest the prompt,
    and within each by name or, longest first, by ``duration``."""
    from ..execution.console import CATEGORY_ORDER

    rank = {category: i for i, category in enumerate(reversed(CATEGORY_ORDER))}

    def key(row: dict[str, Any]) -> tuple:
        name = (display_name(row), row["id"])
        order = (-row["timekeeper"].duration(), *name) if by == "duration" else name
        return (rank[row["status"].category], *order)

    return sorted(rows, key=key)


def limit_passed(
    rows: list[dict[str, Any]], limit: int = MAX_PASSED
) -> tuple[list[dict[str, Any]], int]:
    """*rows* without those of the jobs that passed after the first *limit*, and how many
    that leaves out.  A stale one is always kept."""
    from ..core.status import Category

    shown, passed = [], 0
    for row in rows:
        if row["status"].category is Category.PASS and not row.get("stale"):
            passed += 1
            if passed > limit:
                continue
        shown.append(row)
    return shown, len(rows) - len(shown)


def add_omitted_row(table: "Table", n: int, *, session: str | None = None) -> None:
    """Add to *table* a row saying that *n* more jobs passed and how to list them."""
    from ..core.status import Category
    from ..execution.console import omitted_note

    command = "canary status"
    if session is not None:
        command += f" -s {session}"
    note = omitted_note(n, Category.PASS, f"{command} --outcome all")
    names = [str(column.header) for column in table.columns]
    cells = ["..."] + [""] * (len(names) - 1)
    # -o may leave Details out; the note must not go with it.
    where = names.index("Details") if "Details" in names else -1
    cells[where] = note
    table.add_row(*cells)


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
    n_stale = sum(bool(row.get("stale")) for row in rows)
    stale = f" [yellow]({n_stale} stale)[/yellow]" if n_stale else ""

    if passed == total:
        return f"[green]{total} {job_word}: {total} passed[/green]{stale}"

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
    return f"[bold]{total} {job_word}:[/bold] {detail}{stale}"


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
    from ..app.meta import status_label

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
        if row.get("meta") and not state.is_done():
            return status_label(row)
        if state.is_running() and status.is_unset():
            # Only on its host can a job be seen to have stopped.
            where = f" on {host}" if (host := row.get("host")) else ""
            return f"[cyan]RUNNING{where}[/cyan]"
        return status.display_name(style="rich")
    elif attr == "status_reason":
        reason = row["status"].reason or ""
        if row.get("stale"):
            return "; ".join(filter(None, ["stale: an upstream job ran again", reason]))
        return reason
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


class OutcomeAction(argparse.Action):
    """Validate and store ``--outcome``: comma-separated outcome or category names (any case)."""

    def __call__(self, parser, namespace, values, option_string=None):
        from ..app.status import check_outcomes

        try:
            names = check_outcomes(str(values).split(","))
        except ValueError as e:
            parser.error(f"--outcome: {e}")
        setattr(namespace, self.dest, names)


class ReportCharAction(argparse.Action):
    """Store the deprecated ``-r CHARS`` as the ``--outcome`` names it stands for."""

    names: dict[str, tuple[str, ...]] = {
        "p": ("PASS",),
        "f": ("FAILED", "ERROR", "BROKEN", "INVALID"),
        "t": ("TIMEOUT",),
        "d": ("DIFFED",),
        "r": ("RUNNING",),
        "n": ("NOTRUN", "ABORTED"),
        "s": ("SKIPPED", "BLOCKED"),
        "x": ("XFAIL", "XDIFF"),
        "a": ("FAIL", "ABORTED", "NOTRUN", "RUNNING"),
        "A": ("all",),
    }

    def __call__(self, parser, namespace, values, option_string=None):
        from ..util.deprecation import deprecated

        chars = str(values)
        if not chars:
            parser.error("-r: expected at least one report char")
        for char in chars:
            if char not in self.names:
                choices = "".join(self.names)
                parser.error(f"-r: invalid report char {char!r}, choose any from {choices!r}")
        # A lists every job, and a every one that did not pass, whatever else is given.
        chars = next((c for c in "Aa" if c in chars), chars)
        outcomes = list(dict.fromkeys(name for char in chars for name in self.names[char]))
        deprecated(
            f"canary status -r{values}", f"use --outcome {','.join(outcomes)}", removed="after 2027"
        )
        setattr(namespace, self.dest, outcomes)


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
