# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Bringing a workspace an earlier canary made up to this one's layout.

This starts with the first release of 2027: workspaces from before it need no steps.

Three things in a workspace have versions, and each is brought up to date in its own way:

* the database (``persistence.database.SCHEMA_VERSION``) is rebuilt from the journal;
* the journal's records (``util.journal.RECORD_VERSION``) are upgraded as they are read, by
  ``util.journal.RECORD_UPGRADES``;
* the layout, which says where files are (``util.layout.VERSION``), is changed by the steps
  here, when the workspace is opened.
"""

from collections.abc import Callable
from pathlib import Path

from ..util import layout
from ..util import logging
from ..util.filesystem import atomic_write
from . import inuse

logger = logging.get_logger(__name__)

#: For each earlier major version, the function that makes a workspace of it, given its
#: ``.canary`` directory, one of the next.  A step may be run again after it was interrupted,
#: so it must pass over what it has already done.  A new major version needs a step here, and a
#: workspace made by the last release of the old one in ``tests/data``.
STEPS: dict[int, Callable[[Path], None]] = {}


def bring_up_to_date(root: Path) -> None:
    """Give the workspace at *root* this canary's layout.

    Raises:
        IncompatibleWorkspaceError: There are no steps from its layout to this one.
        WorkspaceInUseError: It needs steps, and another canary is using it.
    """
    current = layout.VERSION[0]
    major = layout.major_version(root)
    if major == current:
        return
    if major is None or major > current or any(v not in STEPS for v in range(major, current)):
        layout.check(root)  # raises
        return
    with inuse.removing(root, "update the workspace to this version of canary"):
        while (version := layout.major_version(root)) is not None and version < current:
            logger.info(f"[bold]Updating[/] the workspace from layout {version} to {version + 1}")
            STEPS[version](root)
            text = layout.VERSION if version + 1 == current else (version + 1, 0, 0)
            atomic_write(root / "VERSION", ".".join(map(str, text)))
