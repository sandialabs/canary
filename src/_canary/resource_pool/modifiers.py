# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""The ``resource_pool`` configuration section, and the ``-r`` options that request a pool.

The section is a resource pool, in the shape :meth:`ResourcePool.fill` reads; when it
defines ``nodes``, that is the pool::

    resource_pool:
      nodes:
        - id: n0
          resources: {cpus: [{id: "0", slots: 1}, {id: "1", slots: 1}]}

``-r``/``--resource-pool`` (``TYPE=N``, ``nodes=N``, ``slots_per_TYPE=N`` or ``file=PATH``)
and ``--enable-hyperthreads`` are options of the resource-pool plugin, not settings: they
request the pool of the invocation that gives them, which the plugin builds in place of
the configured one (:mod:`_canary.resource_pool.hooks`).  ``--oversubscribe`` is
registered there too and multiplies the slots of the pool built
(:mod:`_canary.resource_pool.oversubscribe`).
"""

import copy
from typing import Any

from .. import config

#: Keys of the ``resource_pool`` section.
POOL_KEYS = ("nodes", "allow_multinode", "additional_properties")


def schema() -> dict[str, Any]:
    """The schema of the ``resource_pool`` section; :func:`normalize` converts its value."""
    from .schemas import NODE

    return {
        "type": "object",
        # Other keys are rejected by normalize, which says how to request a pool.
        "properties": {
            "nodes": {"type": "array", "items": NODE},
            "allow_multinode": {"type": "boolean"},
            "additional_properties": {"type": "object"},
        },
    }


def normalize(section: dict[str, Any]) -> dict[str, Any]:
    """A valid ``resource_pool`` section, with its nodes' ids strings and defaults filled in."""
    from .schemas import normalize_node

    if keys := [k for k in section if k not in POOL_KEYS]:
        names = ", ".join(repr(k) for k in keys)
        raise ValueError(f"{names} is not a setting of the pool; request a pool with -r TYPE=N")
    if "nodes" in section:
        section["nodes"] = [normalize_node(node) for node in section["nodes"]]
    return section


def configured_pool() -> dict[str, Any] | None:
    """The pool the configuration defines, or ``None``."""
    section: dict[str, Any] = config.get("resource_pool") or {}
    if "nodes" not in section:
        return None
    return copy.deepcopy(section)
