# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Built-in selection hooks: the ``--show-excluded-tests`` option, the reports of what
selection excluded, and unblocking BLOCKED jobs whose dependencies will run again.

The selectors themselves are in :mod:`_canary.engine.selector`.
"""

import sys
from typing import TYPE_CHECKING

from .. import config
from ..core.jobspec import Mask
from ..util import logging
from ..util.string import pluralize
from .hookspec import hookimpl

if TYPE_CHECKING:
    from ..cli.argparsing import Parser
    from ..core.job import Job
    from ..core.jobspec import JobSpec
    from ..engine.selector import RuntimeSelector
    from ..engine.selector import Selector


logger = logging.get_logger(__name__)


@hookimpl
def canary_addoption(parser: "Parser") -> None:
    """Register Selection-related command-line options.

    This hook adds ``--show-excluded-tests`` to the output
    group for the ``canary run`` command.

    Args:
        parser: The argument parser used to register command-line flags.
    """
    parser.add_argument(
        "--show-excluded-tests",
        group="output",
        command=("run", "find", "select"),
        action="store_true",
        default=False,
        help="Show names of tests that are excluded from the test session %(default)s",
    )


@hookimpl
def canary_select_report(selector: "Selector") -> None:
    """Emit a report summarizing which specs were selected or excluded.

    Reporting includes the count of selected and excluded tests, grouped
    by mask reason. If ``--show-excluded-tests`` was provided, individual
    spec names are also emitted.

    Args:
        selector: The ``Selector`` instance whose results are being reported.
    """
    if not selector.masked:
        return
    excluded: list["JobSpec"] = []
    for spec in selector.specs:
        if spec.id in selector.masked:
            excluded.append(spec)
    logger.info("[bold]Selected[/] %d test specs" % (len(selector.specs) - len(selector.masked)))
    if excluded:
        import rich.box
        from rich.console import Console
        from rich.table import Table

        from ..util.rich import markup

        n = len(selector.masked)
        show_excluded_tests = config.getoption("show_excluded_tests") or config.get("debug")
        n = len(excluded)
        logger.info("[bold]Excluded[/] %d test %s during selection" % (n, pluralize("spec", n)))
        table = Table(show_header=True, header_style="bold", box=rich.box.SIMPLE_HEAD)
        table.add_column("Reason", no_wrap=False)
        table.add_column("Count", no_wrap=True, ratio=2, justify="right")
        reasons: dict[str | None, list["JobSpec"]] = {}
        for spec in excluded:
            reasons.setdefault(spec.mask.reason, []).append(spec)
        keys = sorted(reasons, key=lambda x: len(reasons[x]))
        for key in reversed(keys):
            reason = key if key is None else key.lstrip()
            table.add_row(markup(str(reason)), str(len(reasons[key])))
        console = Console(file=sys.stderr, emoji=False)
        console.print(table)
        if show_excluded_tests:
            for key in reversed(keys):
                reason = "Unspecified" if key is None else key.lstrip()
                console.print(markup(reason), style="bold")
                for spec in reasons[key]:
                    console.print(f"  • {spec.display_name(style='rich')}")


@hookimpl
def canary_rtselect_report(selector: "RuntimeSelector") -> None:
    if not selector.masked:
        return
    excluded: list["Job"] = [job for job in selector.jobs if job.id in selector.masked]
    n = len(selector.masked)
    if excluded:
        import rich.box
        from rich.console import Console
        from rich.table import Table

        from ..util.rich import markup

        n = len(excluded)
        reasons: dict[str | None, list["Job"]] = {}
        for job in excluded:
            reasons.setdefault(job.mask.reason, []).append(job)
        keys = sorted(reasons, key=lambda x: len(reasons[x]))
        logger.info("[bold]Excluded[/] %d test jobs" % n)
        table = Table(show_header=True, header_style="bold", box=rich.box.SIMPLE_HEAD)
        table.add_column("Reason", no_wrap=False)
        table.add_column("Count", no_wrap=True, ratio=2, justify="right")
        for key in reversed(keys):
            reason = "Unspecified" if key is None else key.lstrip()
            table.add_row(markup(str(reason)), str(len(reasons[key])))
        console = Console(file=sys.stderr, emoji=False)
        console.print(table)


@hookimpl(specname="canary_rtselect_modifyitems", tryfirst=True)
def unblock_blocked(selector) -> None:
    jobs = selector.jobs
    if not jobs:
        return
    changed = True
    while changed:
        changed = False
        unmasked_ids = {j.id for j in jobs if not j.mask}
        for j in jobs:
            if not j.mask:
                continue
            if not j.status.is_blocked():
                continue
            if any(dep.job.id in unmasked_ids for dep in j.dependencies):
                j.mask = Mask.unmasked()  # job-level override
                selector.masked.discard(j.id)
                changed = True
