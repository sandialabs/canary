# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Canary application layer: the use cases every interface shares.

Interfaces (CLI, TUI, the Python API) turn user input into a request; the
functions here decide what that request means -- which specs to run, the rerun
strategy, which jobs to rebaseline, how to project results for display -- and
drive the :class:`~_canary.engine.engine.Engine` or read the
:class:`~_canary.workspace.workspace.Workspace`.  A function belongs here only
if it decides or combines something; plain reads go straight to ``Workspace``.
"""

from .add import AddOptions
from .add import SelectionFilters
from .add import add
from .find import FindOptions
from .find import find
from .info import job_info
from .info import session_info
from .lifecycle import BootstrapOptions
from .lifecycle import Context
from .lifecycle import bootstrap
from .lifecycle import shutdown
from .lifecycle import start
from .pathspec import classify_pathspec
from .pathspec import resolve_pathspec
from .queries import JobRecord
from .queries import WorkspaceSummary
from .queries import job_history
from .queries import job_log
from .queries import list_jobs
from .queries import workspace_summary
from .rebaseline import RebaselineOptions
from .rebaseline import rebaseline
from .run import RunOptions
from .run import run
from .run_subprocess import RunHandle
from .run_subprocess import run_in_subprocess
from .runhook import RunHookOptions
from .runhook import run_finish_hook
from .runhook import run_sessionfinish_hook
from .selection import SelectionExists
from .selection import SelectOptions
from .selection import TagOptions
from .selection import delete_selection
from .selection import rename_selection
from .selection import select
from .selection import tag

__all__ = [
    "bootstrap",
    "BootstrapOptions",
    "Context",
    "start",
    "shutdown",
    "run",
    "RunOptions",
    "run_finish_hook",
    "run_sessionfinish_hook",
    "RunHookOptions",
    "run_in_subprocess",
    "RunHandle",
    "rebaseline",
    "RebaselineOptions",
    "find",
    "FindOptions",
    "classify_pathspec",
    "resolve_pathspec",
    "add",
    "AddOptions",
    "select",
    "SelectOptions",
    "tag",
    "TagOptions",
    "SelectionFilters",
    "SelectionExists",
    "delete_selection",
    "rename_selection",
    "list_jobs",
    "job_history",
    "job_info",
    "job_log",
    "session_info",
    "workspace_summary",
    "JobRecord",
    "WorkspaceSummary",
]
