# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""The resources on each node of an hpc_connect backend."""

from typing import TYPE_CHECKING

import canary

if TYPE_CHECKING:
    import hpc_connect

logger = canary.get_logger(__name__)


def resources_per_node(backend: "hpc_connect.Backend") -> dict[str, int]:
    """The fewest of each resource type on any node: the scheduler chooses the nodes, so a job
    must fit on every one."""
    rtypes = {"cpu", "gpu", *backend.resource_types()} - {"node"}
    return {
        rtype if rtype.endswith("s") else f"{rtype}s": backend.min_per_node(rtype)
        for rtype in sorted(rtypes)
    }


def warn_if_nodes_differ(backend: "hpc_connect.Backend") -> None:
    if not backend.is_homogeneous():
        counts = ", ".join(f"{n} {rtype}" for rtype, n in resources_per_node(backend).items())
        logger.warning(
            f"The nodes of {backend.name} differ: each is taken to have the fewest of any, {counts}"
        )
