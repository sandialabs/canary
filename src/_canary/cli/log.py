# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Implements the ``canary log`` subcommand for viewing session or job log files."""

import argparse
import datetime
import io
import json
import os
import shlex
import shutil
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any
from typing import BinaryIO

from ..core.jobspec import short_id
from ..plugins.hookspec import hookimpl
from ..util import logging
from ..util.filesystem import other_host
from .base import CanarySubcommand

if TYPE_CHECKING:
    from ..workspace.workspace import Workspace
    from .argparsing import Parser


logger = logging.get_logger(__name__)


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(Log())


class Log(CanarySubcommand):
    """Show the operation history, a job's output or runs, or what canary logged for a
    session."""

    name = "log"
    group = "results"
    description = "Show the operation history, a job's output, or a session's log"
    epilog = """\
examples:
  canary log                       the operation history (--tail N: the last N)
  canary log -j ID                 the job's output (-e: its stderr)
  canary log -j ID --tail 50       the last 50 lines of it
  canary log -j ID --history       every run of the job, across sessions
  canary log -s latest             what canary logged for the latest session
  canary log -j ID | grep REGEX    search the output; with several -j, lines start JOB:

Piped, the output is the file's bytes: no header, no pager.  --history is a job's runs;
canary run --history-mode is how the scheduler uses past durations, not this.
"""

    def setup_parser(self, parser: "Parser") -> None:
        """Register ``-j/-s`` (:func:`.scope.add_scope_arguments`), ``-e``, ``--history``,
        ``--tail``, ``--json``, and errors naming the replacement of each removed option."""
        from .options import add_removed_option
        from .scope import add_scope_arguments

        add_scope_arguments(
            parser,
            job_help="Show JOB's output (an ID prefix or a name); repeatable; - reads IDs from "
            "stdin, one per line",
            session_help="With -j, show the jobs' output from SESSION's run; alone, show what "
            'canary logged for SESSION (a name, a unique prefix, or "latest")',
        )
        parser.add_argument(
            "-e",
            "--error",
            default=False,
            action="store_true",
            help="With -j, show the job's stderr (when it is kept apart from stdout)",
        )
        parser.add_argument(
            "--history",
            default=False,
            action="store_true",
            help="With -j, show every run of the job across sessions: the session, the batch "
            "that ran it, outcome, duration and exit code (not canary run --history-mode, "
            "which is about scheduling)",
        )
        parser.add_argument(
            "--tail",
            metavar="N",
            type=int,
            default=None,
            help="Show only the last N lines (with -j), records (with -s) or operations",
        )
        parser.add_argument("--json", action="store_true", default=False, help="Emit JSON output")
        for flags, replacement, nargs in REMOVED_OPTIONS:
            add_removed_option(parser, *flags, replacement=replacement, nargs=nargs)

    def execute(self, args: argparse.Namespace) -> int:
        """Dispatch on the scope: none, ``-j`` or ``-s``."""
        from ..app.scope import SessionScope
        from ..workspace.workspace import Workspace
        from .scope import scope_from_namespace

        scope = scope_from_namespace(args, command="log")
        workspace = Workspace.load()
        if scope is None:
            if args.error or args.history:
                return usage_error("canary log: -e and --history need -j JOB")
            return print_operation_history(workspace, args)
        if isinstance(scope, SessionScope):
            if args.history:
                return usage_error(
                    "canary log -s SESSION --history: not applicable; --history lists a job's "
                    "runs (canary log -j JOB --history)"
                )
            if args.error:
                return usage_error(
                    "canary log -s SESSION -e: not applicable; -e shows a job's stderr "
                    "(canary log -j JOB -e)"
                )
            return print_session_log(workspace, scope.session, args)
        if args.history:
            if args.error:
                return usage_error("canary log: -e and --history cannot be combined")
            if scope.session is not None:
                return usage_error(
                    "canary log -j JOB -s SESSION --history: not applicable; --history lists "
                    "the job's runs in every session"
                )
            return print_job_history(workspace, list(scope.jobs), args)
        return print_job_output(workspace, list(scope.jobs), args, session=scope.session)


#: Options ``canary log`` no longer has, each with what to use instead.
REMOVED_OPTIONS: list[tuple[tuple[str, ...], str, int]] = [
    (("-l", "--lock"), "canary query -j ID (the lock's contents)", 0),
    (("-f", "--file"), 'cat "$(canary location -j ID)/PATH"', 1),
    (("--list",), "canary location -j ID --log", 0),
    (("--events",), "canary log -s SESSION", 0),
    (("--raw",), "canary log -s SESSION --json", 0),
    (("--stat",), "canary log -j ID --history", 0),
    (("--grep",), "canary log -j ID | grep REGEX", 1),
    (("--context",), "canary log -j ID | grep -C N REGEX", 1),
]


def usage_error(message: str) -> int:
    """Report *message*, a misuse of the options, and return the usage exit code."""
    logger.error(message)
    return 2


def is_terminal() -> bool:
    """Whether stdout is a terminal: only then is there a header, a pager, or markup."""
    return sys.stdout.isatty()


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
    """``canary log -j JOB --history``: each run of each job, oldest first, with the job that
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


def print_job_output(
    workspace: "Workspace",
    names: list[str],
    args: argparse.Namespace,
    *,
    session: str | None = None,
) -> int:
    """``canary log -j JOB ...``: each job's stdout (``-e``: stderr), streamed: of its latest
    run or, with *session*, of its run in that session.

    On a terminal each file gets a ``<path>:`` header and the whole is paged.  Otherwise
    the bytes are copied as they are, with each line prefixed ``JOB:`` when more than one
    job is named, as grep does for several files.  A job that cannot be shown is an error
    on stderr and makes the exit code 1, after the others are shown.
    """
    from ..app.failure_analysis import tail_lines
    from ..app.query_helpers import job_row
    from ..app.query_helpers import row_exec_dir

    files: list[tuple[str, Any, Path]] = []
    failed = False
    for name in names:
        try:
            job = workspace.find(job=name)
            # its message names the job: "ID: no matching test job ..."
            run_dir = (
                row_exec_dir(workspace, job_row(workspace, name, session)) if session else None
            )
        except ValueError as exc:
            logger.error(str(exc))
            failed = True
            continue
        if args.error and job.stderr is None:
            logger.error(
                f"{name}: has no separate stderr; it is in its output (canary log -j {name})"
            )
            failed = True
            continue
        file = job.stderr if args.error else job.stdout
        path = run_dir / file if run_dir is not None else job.workspace.joinpath(file)
        if not path.exists():
            logger.error(f"{name}: no {'stderr' if args.error else 'output'} yet ({path})")
            failed = True
            continue
        files.append((name, job, path))
    if args.json:
        items = []
        for _, job, path in files:
            item: dict[str, Any] = {"id": job.id, "name": job.name, "file": str(path)}
            if args.tail is not None:
                item["tail"] = tail_lines(path, args.tail)
            items.append(item)
        print(json.dumps(items, indent=2))
    elif is_terminal():
        page_text("\n".join(terminal_text(name, path, args.tail) for name, _, path in files))
    else:
        out = sys.stdout.buffer
        sys.stdout.flush()
        several = len(names) > 1
        for name, _, path in files:
            stream_file(
                path, out, tail=args.tail, prefix=f"{name}:" if several else None, name=name
            )
        out.flush()
    return 1 if failed else 0


CHUNK_SIZE = 1 << 16


def tail_start(fh: BinaryIO, n: int) -> int:
    """The offset in the binary file *fh* where its last *n* lines begin, found by reading
    backwards from the end a chunk at a time.  A final newline ends the last line."""
    end = fh.seek(0, os.SEEK_END)
    if n <= 0:
        return end
    pos = end
    if end:
        fh.seek(end - 1)
        if fh.read(1) == b"\n":
            pos = end - 1
    found = 0
    while pos > 0:
        size = min(CHUNK_SIZE, pos)
        pos -= size
        fh.seek(pos)
        block = fh.read(size)
        i = len(block)
        while (i := block.rfind(b"\n", 0, i)) >= 0:
            found += 1
            if found == n:
                return pos + i + 1
    return 0


def omitted_note(name: str) -> str:
    return f"[... earlier lines omitted; canary log -j {name} without --tail shows them all ...]"


def stream_file(
    path: Path, out: BinaryIO, *, tail: int | None, prefix: str | None, name: str
) -> None:
    """Copy *path* (its last *tail* lines) to *out* a chunk at a time, each line prefixed
    *prefix* if given.  Lines left out by *tail* are noted on stderr, not in the output."""
    with open(path, "rb") as fh:
        start = tail_start(fh, tail) if tail is not None else 0
        if start > 0:
            sys.stderr.write(omitted_note(name) + "\n")
            sys.stderr.flush()
        fh.seek(start)
        if prefix is None:
            shutil.copyfileobj(fh, out, CHUNK_SIZE)
            return
        head = prefix.encode()
        for line in fh:
            out.write(head + line if line.endswith(b"\n") else head + line + b"\n")


def terminal_text(name: str, path: Path, tail: int | None) -> str:
    """*path* (its last *tail* lines) for reading on a terminal: a ``<path>:`` header, then
    the text, a note first if lines were left out."""
    with open(path, "rb") as fh:
        start = tail_start(fh, tail) if tail is not None else 0
        fh.seek(start)
        text = fh.read().decode("utf-8", errors="replace").rstrip()
    note = omitted_note(name) + "\n" if start > 0 else ""
    return f"{path}:\n{note}{text}"


def print_session_log(workspace: "Workspace", session: str, args: argparse.Namespace) -> int:
    """``canary log -s SESSION``: what canary logged for the session
    (:func:`~_canary.app.logs.session_log`), one record a line, or as JSON."""
    from collections import deque

    from ..app.logs import format_record
    from ..app.logs import session_log

    log = session_log(session, workspace)
    for op in log.overlapping:
        logger.warning(
            f"{log.session}: operation {op} ran at the same time; its records in {log.path.name} "
            "cannot be told apart and are shown too"
        )
    records = log.records()
    omitted = False
    if args.tail is not None:
        kept: deque[dict[str, Any]] = deque(maxlen=max(args.tail, 0))
        seen = 0
        for record in records:
            kept.append(record)
            seen += 1
        omitted = seen > len(kept)
        records = iter(kept)
    note = (
        f"[... earlier records omitted; canary log -s {session} without --tail shows them all ...]"
    )
    if args.json:
        print(json.dumps(list(records), indent=2))
        return 0
    if is_terminal():
        lines = [format_record(record) for record in records]
        page_text("\n".join([f"{log.path}:", *([note] if omitted else []), *lines]))
        return 0
    if omitted:
        sys.stderr.write(note + "\n")
    for record in records:
        sys.stdout.write(format_record(record) + "\n")
    return 0


def page_text(text: str) -> None:
    """Page *text* through a pager when appropriate, otherwise write directly."""
    from .. import config
    from ..util.pager import page

    page(text, no_pager=config.get("no_pager"))
