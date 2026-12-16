# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Implements the ``canary log`` subcommand for viewing session or job log files."""

import argparse
import datetime
import io
import json
import shlex
import shutil
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any

from ..core.job import EVENTS_FILE
from ..core.jobspec import short_id
from ..plugins.hookspec import hookimpl
from ..util.filesystem import other_host
from .base import CanarySubcommand

if TYPE_CHECKING:
    from ..core.job import Job
    from ..workspace.workspace import Workspace
    from .argparsing import Parser


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(Log())


class Log(CanarySubcommand):
    """Display the operation history, the events canary logged, or a job's stdout, stderr, or
    workspace file."""

    name = "log"
    group = "results"
    description = "Show the operation history or a job's log file"

    def setup_parser(self, parser: "Parser") -> None:
        """Register ``testspec``, ``-e/--error``, ``-l/--lock``, ``-f/--file``, ``--tail``,
        ``--events``, ``--raw``, ``--json``, ``--list``, ``--grep`` and ``--context``."""
        group = parser.add_mutually_exclusive_group()
        group.add_argument(
            "-e",
            "--error",
            default=False,
            action="store_true",
            help="Display test stderr if it exists",
        )
        group.add_argument(
            "-l",
            "--lock",
            dest="workspace_file",
            action="store_const",
            const="testcase.lock",
            default=None,
            help="Display test lockfile if it exists; equivalent to -f testcase.lock",
        )
        group.add_argument(
            "-f",
            "--file",
            dest="workspace_file",
            metavar="PATH",
            help="Display PATH from the test's workspace",
        )
        parser.add_argument(
            "--tail",
            metavar="N",
            type=int,
            default=None,
            help="Show only the last N lines of the log file (useful for finding errors quickly)",
        )
        parser.add_argument(
            "--events",
            dest="events",
            default=False,
            action="store_true",
            help="Show the events canary logged (the workspace's JSONL event log, or with a "
            "job that ran a canary of its own, such as a batch, that canary's) instead of the "
            "operation history",
        )
        parser.add_argument(
            "--raw",
            default=False,
            action="store_true",
            help="Show raw log file contents (applicable only to the event log, with --events)",
        )
        parser.add_argument(
            "--stat",
            default=False,
            action="store_true",
            help="Show each run of the job: its session, the job that launched that session "
            "(a batch), outcome, duration and exit code",
        )
        parser.add_argument("--json", action="store_true", default=False, help="Emit JSON output")
        parser.add_argument(
            "--list",
            dest="list_logs",
            action="store_true",
            default=False,
            help="List known log-like files in the job workspace",
        )
        parser.add_argument(
            "--grep",
            metavar="REGEX",
            default=None,
            help=(
                "Print the lines of the jobs' logs (or of -f PATH, or stderr with -e) that match "
                "REGEX, as JOB:FILE:LINE:TEXT; with no job given, search every job's latest run. "
                "Exits 1 if nothing matched"
            ),
        )
        parser.add_argument(
            "--context",
            metavar="N",
            type=int,
            default=0,
            help="With --grep, also print N lines before and after each match",
        )
        parser.add_argument(
            "testspec",
            nargs="*",
            help="Test name or TEST_ID.  If not given, the operation history is shown",
        )

    def get_file_from_workspace(self, job: "Job", args: argparse.Namespace) -> Path | None:
        """Resolve which workspace file to display for *job* based on the parsed flags.

        Args:
            job: The job whose workspace is inspected.
            args: Parsed namespace; checks ``args.error`` and ``args.workspace_file``.

        Returns:
            Absolute path to the file to display, or ``None`` if not applicable.
        """
        if args.error:
            if job.stderr is None:
                return None
            return job.workspace.joinpath(job.stderr)
        if args.workspace_file:
            return job.workspace.joinpath(args.workspace_file)
        return job.workspace.joinpath(job.stdout)

    def execute(self, args: argparse.Namespace) -> int:
        """Display the operation history, the logged events, or job log files, paging if needed."""
        from ..app.failure_analysis import list_existing_logs
        from ..app.failure_analysis import tail_lines
        from ..workspace.workspace import Workspace

        workspace = Workspace.load()

        if getattr(args, "grep", None) is not None:
            if getattr(args, "list_logs", False):
                raise ValueError("canary log: --grep and --list cannot be combined")
            return grep(workspace, args)

        if getattr(args, "events", False):
            named = args.testspec if isinstance(args.testspec, list) else [args.testspec]
            named = [name for name in named if name]
            if len(named) > 1:
                raise ValueError("canary log: --events takes at most one job")
            if named:
                # A job that ran a canary of its own (a batch) keeps its events beside it.
                job = workspace.find(job=named[0])
                file = job.workspace.joinpath(EVENTS_FILE)
                if not file.exists():
                    raise ValueError(f"{named[0]}: the job ran no canary of its own ({file})")
            else:
                file = workspace.logs_dir / "canary.0.log"
            if file.exists():
                text: str
                if args.raw:
                    text = open(file).read()
                else:
                    text = reconstruct_log(file)
                if args.tail is not None:
                    text = tail_text(text, args.tail)
                page_text(text)
                return 0
            raise ValueError(f"no log file found in {workspace.root}")

        if not args.testspec:
            return print_operation_history(workspace, args)

        results = []
        testspecs = args.testspec if isinstance(args.testspec, list) else [args.testspec]
        if getattr(args, "stat", False):
            return print_job_history(workspace, testspecs, args)
        for testspec in testspecs:
            job = workspace.find(job=testspec)
            if getattr(args, "list_logs", False):
                logs = list_existing_logs(job)
                results.append({"id": job.id, "logs": logs})
                if not getattr(args, "json", False):
                    for log in logs:
                        print(log["path"])
                continue
            f = self.get_file_from_workspace(job, args)
            if f is None:
                continue
            if getattr(args, "json", False):
                item = {"id": job.id, "file": str(f)}
                if args.tail is not None:
                    item["tail"] = tail_lines(f, args.tail)
                results.append(item)
            else:
                display_file(f, tail=args.tail)
        if getattr(args, "json", False):
            print(json.dumps(results, indent=2))
        return 0


def print_operation_history(workspace: "Workspace", args: argparse.Namespace) -> int:
    """``canary log`` without a job: every operation in the order it started, the last *N*
    with ``--tail N``."""
    from ..app.queries import operation_history

    history = operation_history(workspace)
    if args.tail is not None:
        history = history[-args.tail :] if args.tail > 0 else []
    if getattr(args, "json", False):
        print(json.dumps(history, indent=2))
        return 0
    if not history:
        print(f"No operations in {workspace.root}")
        return 0
    page_text(format_operation_history(history, workspace.root.parent, width=terminal_width()))
    return 0


def print_job_history(
    workspace: "Workspace", testspecs: list[str], args: argparse.Namespace
) -> int:
    """``canary log JOB --stat``: each run of each job, oldest first, with the job that
    launched its session."""
    from ..app.queries import job_history

    histories: dict[str, list[dict[str, Any]]] = {}
    parent = workspace.db.session_parent
    for testspec in testspecs:
        runs = job_history(testspec, start=workspace.root)
        histories[testspec] = [run | {"parent": parent(run["session"])} for run in runs]
    if getattr(args, "json", False):
        print(json.dumps(histories, indent=2, default=str))
        return 0
    header = ("SESSION", "LAUNCHED BY", "OUTCOME", "DURATION", "RC", "REASON")
    for testspec, runs in histories.items():
        rows = [header]
        for run in runs:
            launcher = run["parent"]
            reason = (run["status"]["reason"] or "").splitlines()
            rows.append(
                (
                    run["session"],
                    f"{short_id(launcher['job'])} in {launcher['session']}" if launcher else "-",
                    run["status"]["outcome"],
                    "-" if run["duration"] is None else f"{run['duration']:.2f}",
                    "-" if run["exit_code"] is None else str(run["exit_code"]),
                    reason[0] if reason else "",
                )
            )
        print(f"{runs[0]['name']} ({short_id(runs[0]['id'])})" if runs else testspec)
        print(format_table(rows, width=terminal_width(), cut=(5, 1)))
    return 0


def format_table(
    rows: Sequence[Sequence[str]], *, width: int | None = None, cut: Sequence[int] = ()
) -> str:
    """*rows* in columns, the first a header, one line a row.  Where they do not fit
    *width*, the columns *cut* names are narrowed in that order, each down to its header,
    their cells ending in ``…``; the other columns are kept whole."""
    from rich.console import Console
    from rich.table import Table
    from rich.text import Text

    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    excess = sum(widths) + 2 * (len(widths) - 1) - (width or sys.maxsize)
    for i in cut:
        if excess <= 0:
            break
        narrower = max(len(rows[0][i]), widths[i] - excess)
        excess -= widths[i] - narrower
        widths[i] = narrower
    table = Table(box=None, show_header=False, pad_edge=False, padding=(0, 2, 0, 0))
    for w in widths:
        table.add_column(width=w, no_wrap=True, overflow="ellipsis")
    for row in rows:
        table.add_row(*(Text(value) for value in row))
    out = io.StringIO()
    Console(file=out, width=sum(widths) + 2 * len(widths), color_system=None).print(table)
    return "\n".join(line.rstrip() for line in out.getvalue().splitlines())


def terminal_width() -> int | None:
    """The terminal's width, or ``None`` when the output is not a terminal: piped output
    keeps a row to a line."""
    return shutil.get_terminal_size().columns if sys.stdout.isatty() else None


def format_command(argv: list[str], *workspace_dirs: str | None) -> str:
    """*argv* shortened for reading: this environment's ``bin/`` dropped and the workspace's
    directory, where it is now or was when the session ran, written ``<workspace>``."""
    text = shlex.join(arg.removeprefix(f"{sys.prefix}/bin/") for arg in argv) or "-"
    for where in sorted(filter(None, workspace_dirs), key=len, reverse=True):
        text = text.replace(where, "<workspace>")
    return text


def running_on(state: str, host: str | None) -> str:
    """*state*, naming the host when it is ``running`` on another: only there can it be seen
    to have stopped."""
    if state == "running" and (elsewhere := other_host(host)):
        return f"running on {elsewhere}"
    return state


HISTORY_HEADER = (
    "STARTED",
    "DURATION",
    "OPERATION",
    "STATE",
    "RC",
    "USER",
    "SESSION",
    "JOBS",
    "OUTCOMES",
    "COMMAND",
)


def format_operation_history(
    history: list[dict[str, Any]], workspace_dir: Path, *, width: int | None = None
) -> str:
    """One row per operation, then one per session its batches launched, indented under
    the session that ran the batch, fitted to *width* (:func:`format_table`)."""
    rows = [HISTORY_HEADER]
    for entry in history:
        sessions = entry["sessions"]
        rows.append(_history_row(entry, entry.get("command") or "-", sessions, workspace_dir))
        for session in sessions:
            rows.extend(_launched_rows(session, "", workspace_dir))
    cut = [HISTORY_HEADER.index(c) for c in ("COMMAND", "OUTCOMES", "USER", "SESSION")]
    return format_table(rows, width=width, cut=cut)


def _launched_rows(session: dict[str, Any], indent: str, workspace_dir: Path) -> list[tuple]:
    rows = []
    children = session["children"]
    for i, child in enumerate(children):
        last = i == len(children) - 1
        operation = f"{indent}{'└─' if last else '├─'} {short_id(child['parent']['job'])}"
        rows.append(_history_row(child, operation, [child], workspace_dir))
        rows.extend(_launched_rows(child, indent + ("   " if last else "│  "), workspace_dir))
    return rows


def _history_row(
    entry: dict[str, Any], operation: str, sessions: list[dict[str, Any]], workspace_dir: Path
) -> tuple[str, ...]:
    """The row of *entry*, an operation or a session, that ran *sessions*."""
    started = entry.get("started_on")
    duration = entry.get("duration")
    returncode = entry.get("returncode")
    who = entry.get("environment") or {}
    outcomes: Counter[str] = Counter()
    for session in sessions:
        outcomes.update(session.get("outcomes") or {})
    roots = [session.get("root_at_creation") for session in sessions]
    return (
        started.replace("T", " ").split(".")[0] if started else "-",
        str(datetime.timedelta(seconds=round(duration))) if duration is not None else "-",
        operation,
        running_on(entry["state"], who.get("host")),
        "-" if returncode is None else str(returncode),
        who.get("user") or "-",
        ", ".join(session["name"] for session in sessions) or "-",
        str(sum(session.get("job_count", 0) for session in sessions))
        if sessions
        else str(entry.get("jobs", "-")),
        ", ".join(f"{n} {name}" for name, n in sorted(outcomes.items())) or "-",
        format_command(entry.get("argv") or [], str(workspace_dir), *roots),
    )


def grep(workspace: "Workspace", args: argparse.Namespace) -> int:
    """``canary log --grep``: matching log lines of the named jobs, or of every job."""
    import re

    from ..app.failure_analysis import grep_logs
    from ..app.failure_analysis import job_from_result_row

    pattern = re.compile(args.grep)
    jobs: list[Any]
    if args.testspec:
        jobs = [workspace.find(job=testspec) for testspec in args.testspec]
    else:
        rows = sorted(workspace.db.get_results().values(), key=lambda row: row["spec_name"])
        jobs = [job_from_result_row(workspace, row) for row in rows]
    matches: list[dict[str, Any]] = []
    for job in jobs:
        names: list[str] | None = None
        if args.workspace_file:
            names = [args.workspace_file]
        elif args.error:
            if not getattr(job, "stderr", None):
                continue
            names = [job.stderr]
        matches.extend(grep_logs(job, pattern, names=names, context=max(args.context, 0)))
    if getattr(args, "json", False):
        print(json.dumps(matches, indent=2))
    else:
        print_matches(matches, context=args.context > 0)
    return 0 if matches else 1


def print_matches(matches: list[dict[str, Any]], *, context: bool) -> None:
    """Print *matches* as grep does: ``JOB:FILE:LINE:TEXT``, context lines as
    ``JOB:FILE-LINE-TEXT``, overlapping context merged and runs separated by ``--``."""
    files: dict[tuple[str, str], dict[int, tuple[str, str]]] = {}
    for match in matches:
        lines = files.setdefault((f"{match['name']}:{match['file']}", match["path"]), {})
        first = match["line"] - len(match["before"])
        for number, line in enumerate(match["before"], first):
            lines.setdefault(number, ("-", line))
        lines[match["line"]] = (":", match["text"])
        for number, line in enumerate(match["after"], match["line"] + 1):
            lines.setdefault(number, ("-", line))
    started = False
    for (where, _), lines in files.items():
        previous: int | None = None
        for number in sorted(lines):
            if context and started and (previous is None or number != previous + 1):
                print("--")
            sep, line = lines[number]
            print(f"{where}{sep}{number}{sep}{line}")
            previous, started = number, True


def reconstruct_log(file: str | Path) -> str:
    """Read a JSONL log file and return its records reformatted chronologically."""
    file = Path(file)
    fp = io.StringIO()
    if not file.is_file():
        raise ValueError(f"{file}: no such file")
    fmt = "[%(time)s] %(level)s: %(message)s\n"
    records: list[dict[str, str]] = []
    for line in open(file):
        record = json.loads(line)
        records.append(record)
    for record in sorted(records, key=lambda x: datetime.datetime.fromisoformat(x["time"])):
        fp.write(fmt % record)
    return fp.getvalue()


def tail_text(text: str, n: int) -> str:
    """Return the last *n* lines of *text*, preserving the trailing newline."""
    lines = text.splitlines()
    tail = lines[-n:] if n > 0 and len(lines) > n else lines
    skipped = len(lines) - len(tail)
    result = "\n".join(tail)
    if skipped > 0:
        result = (
            f"[... {skipped} lines omitted — use canary log without --tail to see all ...]\n"
            + result
        )
    return result


def display_file(file: Path, *, tail: int | None = None) -> None:
    """Print *file*'s path header and page its contents, raising if the file is missing."""
    if not file.exists():
        raise FileNotFoundError(file)
    text = file.read_text(encoding="utf-8", errors="replace").rstrip()
    if tail is not None:
        text = tail_text(text, tail)
    print(f"{file}:")
    page_text(text)


def page_text(text: str) -> None:
    """Page *text* through a pager when appropriate, otherwise write directly."""
    from .. import config
    from ..util.pager import page

    page(text, no_pager=config.get("no_pager"))
