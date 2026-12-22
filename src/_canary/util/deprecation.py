# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""One wording for every deprecated command, option and setting: what it is, that it goes
in :data:`REMOVED_IN`, and what to do instead."""

from . import logging

logger = logging.get_logger(__name__)

#: When the deprecated forms are removed: before canary's interfaces are frozen.
REMOVED_IN = "2027"


def deprecated(old: str, instead: str, *, removed: str = f"in {REMOVED_IN}") -> None:
    """Warn that *old* is deprecated and when it will be *removed* (by default in
    :data:`REMOVED_IN`), and say what to do *instead* (``use canary add``, ``it does nothing;
    remove it``)."""
    logger.warning(f"{old} is deprecated and will be removed {removed}: {instead}")
