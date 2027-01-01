# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""The console reports at the end of a session: the results table, its footer, and the
slowest jobs.  The hooks that print them are in :mod:`_canary.plugins.hooks`."""

import io
import sys
from typing import TYPE_CHECKING

from .. import config
from ..util import glyphs
from ..util import logging
from ..util.time import hhmmss

if TYPE_CHECKING:
    from ..core.job import Job
    from ..workspace.session import Session

logger = logging.get_logger(__name__)


def print_session_summary(session: "Session") -> None:
    """Print the results table of the session's jobs.

    At most 10 rows per status category are shown; an ellipsis row notes any remainder and
    points to ``canary status``.  With ``--debug`` a one-line footer follows the table.
    """
    from rich.console import Console

    from ..execution.console import build_final_table

    duration = -1.0
    if session.started_on and session.finished_on:
        duration = (session.finished_on - session.started_on).total_seconds()
    jobs = session.ran or session.jobs
    footer = _build_footer_text(jobs, duration=duration, returncode=session.returncode)
    Console(emoji=False).print(build_final_table(jobs, footer_text=footer))
    if config.get("debug"):
        print_footer(jobs, "Session done", duration=duration)


def _build_footer_text(jobs: list["Job"], *, duration: float, returncode: int) -> str:
    """Return a Rich-markup summary line for the session: totals + elapsed time."""
    from ..core import status as _status

    def sortkey(x: tuple[_status.Category, _status.Outcome]) -> tuple[int, _status.Outcome]:
        n = 0 if x[0] == _status.Category.PASS else 2 if x[0] == _status.Category.FAIL else 1
        return (n, x[1])

    totals: dict[tuple[_status.Category, _status.Outcome], list["Job"]] = {}
    for job in jobs:
        key = (job.status.category, job.status.outcome)
        totals.setdefault(key, []).append(job)

    N = len(jobs)
    parts = []
    for category, outcome in sorted(totals, key=sortkey):
        n = len(totals[(category, outcome)])
        if n:
            color = category.rich_color()
            t = category if outcome == _status.Outcome.SUCCESS else outcome
            parts.append(f"[{color}]{n} {t.name.lower()}[/{color}]")
    elapsed = hhmmss(None if duration < 0 else duration)
    s = f"[bold blue]{N} total[/bold blue]: " + ", ".join(parts)
    return f"{s}\n[bold]Finished[/] session in {elapsed} with returncode {returncode}"


def print_footer(jobs: list["Job"], title: str, *, duration: float) -> None:
    """Return a short, high-level, summary of test results"""
    from ..core import status

    def sortkey(x: tuple[status.Category, status.Outcome]) -> tuple[int, status.Outcome]:
        n = 0 if x[0] == status.Category.PASS else 2 if x[0] == status.Category.FAIL else 1
        return (n, x[1])

    totals: dict[tuple[status.Category, status.Outcome], list["Job"]] = {}
    for job in jobs:
        key = (job.status.category, job.status.outcome)
        totals.setdefault(key, []).append(job)
    N = len(jobs)
    summary = [f"[bold blue]{N} total[/bold blue]:"]
    for category, outcome in sorted(totals, key=sortkey):
        n = len(totals[(category, outcome)])
        if n:
            color = category.rich_color()
            t = category if outcome == status.Outcome.SUCCESS else outcome
            summary.append(f"[{color}]{n} {t.name.lower()}[/{color}]")
    kwds = {
        "s": summary[0] + " " + ", ".join(summary[1:]),
        "t": hhmmss(None if duration < 0 else duration),
        "title": title,
    }
    logger.log(
        logging.EMIT,
        "[bold]%(title)s[/bold] -- %(s)s in [bold]%(t)s[/bold]" % kwds,
        extra={"prefix": f"{glyphs.sparkles}{glyphs.sparkles} "},
    )


def print_durations(jobs: list["Job"], N: int) -> None:
    from rich.console import Console

    jobs.sort(key=lambda x: x.timekeeper.duration())
    ix = list(range(len(jobs)))
    if N > 0:
        ix = ix[-N:]
    kwds = {"t": glyphs.turtle, "N": N}
    fp = io.StringIO()
    fp.write("%(t)s%(t)s Slowest %(N)d durations %(t)s%(t)s\n" % kwds)
    for i in ix:
        duration = jobs[i].timekeeper.duration()
        if duration < 0:
            continue
        name = jobs[i].display_name(style="rich")
        id = jobs[i].short_id
        fp.write("  %6.2f   %s %s\n" % (duration, id, name))
    Console(file=sys.stderr, emoji=False).print(fp.getvalue().strip())
