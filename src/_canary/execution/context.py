# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""What the executor and backends may touch while running a session."""

import dataclasses
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Callable

if TYPE_CHECKING:
    from ..core.job import Job


@dataclasses.dataclass(frozen=True)
class ExecutionContext:
    """Paths and the result sink a backend needs to run one session.

    Backends receive it as ``runner.context`` and never see the workspace.  The
    session name is ``runner.session``.
    """

    #: Workspace root (the ``.canary`` directory).
    root: Path
    #: Directory holding the session directories.
    sessions_dir: Path
    #: Workspace cache directory.
    cache_dir: Path
    #: Directory reporters write into.
    reports_dir: Path
    #: Spool the job's current result to the database and sync the live view.  Safe to
    #: call more than once per job: an older result never replaces a newer one.
    record: Callable[["Job"], None]
