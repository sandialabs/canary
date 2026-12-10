# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
import copy
import io
import math
import os
from collections import Counter
from typing import IO
from typing import TYPE_CHECKING
from typing import Any

from ..util import cpu_count
from ..util import logging
from ..util import yaml_helper as yaml
from ..util.string import pluralize
from .schemas import group_nodes
from .schemas import validate_resource_pool

if TYPE_CHECKING:
    from ..config import Config as CanaryConfig

logger = logging.get_logger(__name__)

ResourceSpec = list[dict[str, Any]]
ResourceRequest = list[dict[str, Any]]
ResourceAllocation = dict[str, dict]


class Outcome:
    __slots__ = ("ok", "reason")

    def __init__(self, ok: bool | None = None, reason: str | None = None) -> None:
        if not ok:
            ok = not bool(reason)
        if not ok and not reason:
            raise ValueError(f"{self.__class__.__name__}(False) requires a reason")
        self.ok: bool = ok
        self.reason: str | None = reason

    def __bool__(self) -> bool:
        return self.ok

    def __repr__(self) -> str:
        state = "ok" if self.ok else "fail"
        reason = f": {self.reason}" if self.reason else ""
        return f"<{self.__class__.__name__} {state}{reason}>"


class AllocationTransaction:
    __slots__ = ("inventory", "deltas")

    def __init__(self, inventory: "Inventory") -> None:
        self.inventory = inventory
        self.deltas: list[tuple[str, str, int]] = []

    def record(self, rtype: str, rid: str, slots: int) -> None:
        self.deltas.append((rtype, rid, slots))

    def rollback(self) -> None:
        for rtype, rid, slots in self.deltas:
            for inst in self.inventory.resources[rtype]:
                if inst["id"] == rid:
                    inst["slots"] += slots
                    break

    def __enter__(self) -> "AllocationTransaction":
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is not None:
            self.rollback()
        # propagate the exception
        return False


class Inventory:
    __slots__ = ("resources",)

    def __init__(self, resources: dict[str, ResourceSpec]) -> None:
        self.resources = resources

    def slots_available(self, rtype: str) -> int:
        return sum(int(inst["slots"]) for inst in self.resources.get(rtype, []))


#: Optional resource-instance property naming an *allocation group*.  Within a
#: single checkout from one node, at most one distinct instance of a given
#: resource type is taken from each allocation group.  The same instance may
#: still be taken more than once when it has spare (oversubscribed) slots.
#: Instances without the property are unconstrained.  Plugins use this to
#: describe devices that one process cannot use together, e.g. two MIG compute
#: instances belonging to the same MIG GPU instance (see ``canary_nvidia``).
ALLOCATION_GROUP_PROPERTY = "allocation_group"


def allocation_group(instance: dict[str, Any]) -> str | None:
    """Return the allocation group of a resource instance, if it declares one."""
    properties = instance.get("properties")
    if not isinstance(properties, dict):
        return None
    group = properties.get(ALLOCATION_GROUP_PROPERTY)
    if group is None or group == "":
        return None
    return str(group)


#: Optional resource-instance properties naming an *allocation class* and the
#: maximum number of distinct instances of that class one checkout from one
#: node may take (e.g. CUDA enumerates at most 64 MIG devices per process).
#: The limit caps a single job; every instance stays available to the pool.
ALLOCATION_CLASS_PROPERTY = "allocation_class"
ALLOCATION_CLASS_LIMIT_PROPERTY = "allocation_class_limit"


def allocation_class(instance: dict[str, Any]) -> tuple[str, int] | None:
    """Return ``(class, limit)`` if the instance declares a valid allocation class."""
    properties = instance.get("properties")
    if not isinstance(properties, dict):
        return None
    name = properties.get(ALLOCATION_CLASS_PROPERTY)
    limit = properties.get(ALLOCATION_CLASS_LIMIT_PROPERTY)
    if name is None or name == "" or isinstance(limit, bool) or not isinstance(limit, int):
        return None
    if limit < 1:
        return None
    return str(name), limit


def has_allocation_constraints(instance: dict[str, Any]) -> bool:
    return allocation_group(instance) is not None or allocation_class(instance) is not None


class Allocator:
    """Acquire resource slots for one checkout.

    An ``Allocator`` is created per checkout so that it can remember which
    instance was taken from each allocation group (see
    :data:`ALLOCATION_GROUP_PROPERTY`) and how many distinct instances of each
    allocation class were taken (see :data:`ALLOCATION_CLASS_PROPERTY`).
    """

    __slots__ = ("_group_owner", "_class_members")

    def __init__(self) -> None:
        self._group_owner: dict[tuple[str, str], str] = {}
        self._class_members: dict[tuple[str, str], set[str]] = {}

    def acquire(
        self, inventory: Inventory, rtype: str, slots: int, *, constrained: bool = True
    ) -> dict[str, Any]:
        acquired = self._take(inventory, rtype, slots, constrained=constrained, materialize=True)
        assert acquired is not None
        return acquired

    def simulate(self, inventory: Inventory, rtype: str, slots: int) -> None:
        """Consume slots in a private inventory without copying an acquired spec."""
        self._take(inventory, rtype, slots, constrained=True, materialize=False)

    def _take(
        self, inventory: Inventory, rtype: str, slots: int, *, constrained: bool, materialize: bool
    ) -> dict[str, Any] | None:
        instances = sorted(inventory.resources[rtype], key=lambda x: x["slots"])
        if not constrained:
            # Ordinary resource types have no group or class metadata to inspect.
            for instance in instances:
                if slots <= instance["slots"]:
                    return self._consume(instance, slots, materialize=materialize)
            raise ResourceUnavailable

        # Calculate membership and the freest member once for this acquire.
        # The stable sort and strict comparison preserve the old tie-breaking.
        grouped = [(instance, allocation_group(instance)) for instance in instances]
        best: dict[str, dict[str, Any]] = {}
        for instance, group in grouped:
            if group is not None and (
                group not in best or instance["slots"] > best[group]["slots"]
            ):
                best[group] = instance

        for instance, group in grouped:
            if slots > instance["slots"]:
                continue
            if group is not None:
                owner = self._group_owner.get((rtype, group))
                if owner is not None and owner != str(instance["id"]):
                    continue
                if owner is None:
                    # A group is claimed by its freest member, not the first fit.
                    instance = best[group]
            rid = str(instance["id"])
            cls = allocation_class(instance)
            if cls is not None:
                members = self._class_members.get((rtype, cls[0]))
                if members is not None and rid not in members and len(members) >= cls[1]:
                    continue
            acquired = self._consume(instance, slots, materialize=materialize)
            if group is not None:
                self._group_owner[(rtype, group)] = rid
            if cls is not None:
                self._class_members.setdefault((rtype, cls[0]), set()).add(rid)
            return acquired
        raise ResourceUnavailable

    @staticmethod
    def _consume(
        instance: dict[str, Any], slots: int, *, materialize: bool
    ) -> dict[str, Any] | None:
        # Only real checkouts need a detached result. Copy before mutating the
        # inventory, preserving rollback behaviour if copying raises.
        acquired = copy.deepcopy(instance) if materialize else None
        if acquired is not None:
            acquired["slots"] = slots
        instance["slots"] -= slots
        return acquired


class Node:
    """Single-node resource inventory.

    This is essentially the old flat ResourcePool behavior, scoped to one node.
    Resource IDs are node-local.
    """

    __slots__ = (
        "id",
        "resources",
        "slots_per_resource_type",
        "_capacity",
        "_constrained_types",
        "additional_properties",
    )

    def __init__(
        self,
        id: str,
        resources: dict[str, ResourceSpec] | None = None,
        *,
        additional_properties: dict[str, Any] | None = None,
    ) -> None:
        self.id = str(id)
        self.resources: dict[str, ResourceSpec] = resources or {}
        self.slots_per_resource_type: Counter[str] = Counter()
        # Total configured slot capacity per resource type.  Unlike
        # ``slots_per_resource_type`` (which tracks *currently available* slots
        # and shrinks as resources are checked out), this reflects the node's
        # static capacity and only changes when the resource *definition*
        # changes.  It is used to derive per-node topology (slots_per_node).
        self._capacity: Counter[str] = Counter()
        self._constrained_types: set[str] = set()
        self.additional_properties = dict(additional_properties or {})
        self._recompute_slots()
        self._recompute_capacity()

    def __repr__(self) -> str:
        return f"<{self.__class__.__name__} id={self.id!r}>"

    def __contains__(self, rtype: str) -> bool:
        return rtype in self.resources

    @property
    def types(self) -> list[str]:
        return sorted(self.resources.keys())

    def empty(self) -> bool:
        return not self.resources

    def _recompute_slots(self) -> None:
        self.slots_per_resource_type.clear()
        for rtype, instances in self.resources.items():
            self.slots_per_resource_type[rtype] = sum(int(inst["slots"]) for inst in instances)

    def _recompute_capacity(self) -> None:
        """Snapshot total configured slot capacity per resource type.

        Call this only when the resource *definition* changes (construction and
        the ``set_*``/``pop`` mutators), NOT on checkout/checkin, so that
        capacity is unaffected by transient allocation.
        """
        self._capacity.clear()
        self._constrained_types.clear()
        for rtype, instances in self.resources.items():
            self._capacity[rtype] = sum(int(inst["slots"]) for inst in instances)
            if any(has_allocation_constraints(inst) for inst in instances):
                self._constrained_types.add(rtype)

    def _resolve_type(self, rtype: str) -> str:
        if rtype in self.resources:
            return rtype
        plural = f"{rtype}s"
        if plural in self.resources:
            return plural
        raise ResourceUnavailable(rtype)

    def slots_available(self, rtype: str) -> int:
        rtype = self._resolve_type(rtype)
        return sum(int(inst["slots"]) for inst in self.resources.get(rtype, []))

    def slots_capacity(self, rtype: str) -> int:
        """Total configured slots for ``rtype`` (independent of allocation)."""
        try:
            rtype = self._resolve_type(rtype)
        except ResourceUnavailable:
            return 0
        return int(self._capacity.get(rtype, 0))

    def count(self, rtype: str) -> int:
        rtype = self._resolve_type(rtype)
        return len(self.resources[rtype])

    def accommodates(self, request: ResourceRequest) -> Outcome:
        """Determine if this node can accommodate a per-node resource request."""
        slots_needed: Counter[str] = Counter()
        missing: set[str] = set()

        for member in request:
            rtype = member["type"]
            if rtype in ("node", "nodes"):
                continue
            try:
                rtype = self._resolve_type(rtype)
            except ResourceUnavailable:
                missing.add(rtype)
                continue
            slots_needed[rtype] += int(member["slots"])

        if missing:
            types = "[bold]%s[/]" % ",".join(sorted(missing))
            key = pluralize("Resource", n=len(missing))
            return Outcome(False, reason=f"{key} unavailable on node {self.id}: {types}")

        wanting: dict[str, tuple[int, int]] = {}
        for rtype, slots in slots_needed.items():
            slots_avail = self.slots_available(rtype)
            if slots_avail < slots:
                wanting[rtype] = (slots, slots_avail)

        if wanting:
            reason: str
            levelno: int = logging.get_level()
            if levelno <= logging.DEBUG:
                t = "[bold]%s[/] (requested %d, available %d)"
                types = ", ".join(t % (k, *wanting[k]) for k in sorted(wanting))
                reason = f"insufficient slots on node {self.id} of {types}"
            else:
                types = ", ".join("[bold]%s[/]" % t for t in wanting)
                reason = f"insufficient slots on node {self.id} of {types}"
            return Outcome(False, reason=reason)

        grouped = [rtype for rtype in slots_needed if self._has_allocation_constraints(rtype)]
        if grouped:
            counts = Counter(
                self._resolve_type(item["type"])
                for item in request
                if item["type"] not in ("node", "nodes")
            )
            # A single unit request cannot violate a group or class limit.
            # A larger single item must fit on one instance, not merely in the
            # aggregate slot count. Neither case needs a simulated allocation.
            failed = [
                rtype
                for rtype in grouped
                if counts[rtype] == 1
                and slots_needed[rtype] != 1
                and not any(inst["slots"] >= slots_needed[rtype] for inst in self.resources[rtype])
            ]
            multiple = [rtype for rtype in grouped if counts[rtype] > 1]
            if multiple and not self._dry_run_checkout(request, multiple):
                failed.extend(multiple)
            if failed:
                types = ", ".join("[bold]%s[/]" % t for t in sorted(failed))
                return Outcome(
                    False,
                    reason=f"allocation-group/class constraints on node {self.id} cannot be met "
                    f"for {types}",
                )

        return Outcome(True)

    def _has_allocation_constraints(self, rtype: str) -> bool:
        return rtype in self._constrained_types

    def _dry_run_checkout(self, request: ResourceRequest, rtypes: list[str]) -> bool:
        """Simulate :meth:`checkout` for the grouped types in ``rtypes``.

        Uses the same :class:`Allocator` as a real checkout, on a shallow copy
        of each instance. Only the top-level ``slots`` field is mutated; all
        nested properties are read-only. No acquired specs are materialized.
        """
        wanted = set(rtypes)
        inventory = Inventory(
            {rtype: [inst.copy() for inst in self.resources[rtype]] for rtype in wanted}
        )
        allocator = Allocator()
        for item in request:
            rtype = item["type"]
            if rtype in ("node", "nodes"):
                continue
            rtype = self._resolve_type(rtype)
            if rtype not in wanted:
                continue
            try:
                allocator.simulate(inventory, rtype, int(item["slots"]))
            except ResourceUnavailable:
                return False
        return True

    def score(self, request: ResourceRequest) -> float:
        """Score this node after satisfying request.

        Higher score means more residual capacity. This borrows the idea from
        dpool.py, but computes the score without mutating the node.
        """
        if not self.accommodates(request):
            return -1.0

        slots_needed: Counter[str] = Counter()
        for member in request:
            rtype = member["type"]
            if rtype in ("node", "nodes"):
                continue
            rtype = self._resolve_type(rtype)
            slots_needed[rtype] += int(member["slots"])

        score = 0.0
        for rtype, slots in slots_needed.items():
            slots_free = self.slots_available(rtype)
            diff = max(0, slots_free - slots)
            score += diff**2
        return math.sqrt(score)

    def checkout(self, request: ResourceRequest) -> dict[str, list[dict]]:
        """Check resources out of this node.

        Returned resource specs include the node ID.
        """
        acquired: dict[str, list[dict]] = {}
        inventory = Inventory(self.resources)
        allocator = Allocator()

        with AllocationTransaction(inventory) as transaction:
            for item in request:
                rtype, slots = item["type"], int(item["slots"])
                if rtype in ("node", "nodes"):
                    continue

                rtype = self._resolve_type(rtype)
                rspec = allocator.acquire(
                    inventory, rtype, slots, constrained=self._has_allocation_constraints(rtype)
                )
                rspec["node"] = self.id

                acquired.setdefault(rtype, []).append(rspec)
                transaction.record(rtype, rspec["id"], slots)

        self._recompute_slots()
        return acquired

    def checkin(self, resources: dict[str, list[dict]]) -> None:
        for rtype, rspecs in resources.items():
            rtype = self._resolve_type(rtype)
            for rspec in rspecs:
                for inst in self.resources[rtype]:
                    if inst["id"] == rspec["id"]:
                        inst["slots"] += int(rspec["slots"])
                        break
                else:
                    raise ValueError(
                        f"Attempting to checkin a resource with unknown ID on node "
                        f"{self.id}: {rspec!r}"
                    )
        self._recompute_slots()

    def checkout_exclusive(self, request: list[dict[str, Any]]) -> dict[str, list[dict]]:
        outcome = self.accommodates(request)
        if not outcome:
            raise ResourceUnavailable(outcome.reason or f"Node {self.id} cannot satisfy request")

        # An exclusive checkout must take a whole node that is currently unused.
        # If any resource instance has already been partially consumed, granting
        # exclusivity here would silently share the node with existing work.
        for rtype in self.resources:
            if self.slots_available(rtype) != self.slots_capacity(rtype):
                raise ResourceUnavailable(
                    f"Node {self.id} is already partially occupied and cannot be checked out exclusively"
                )

        acquired: dict[str, list[dict]] = {}

        for rtype, instances in self.resources.items():
            for instance in instances:
                slots = int(instance.get("slots", 0))
                if slots <= 0:
                    continue

                item = copy.deepcopy(instance)
                item["slots"] = slots
                item["node"] = self.id

                acquired.setdefault(rtype, []).append(item)

                instance["slots"] = 0

        self._recompute_slots()
        return acquired

    def pop(self, rtype: str) -> ResourceSpec | None:
        if rtype in self.resources:
            del self.slots_per_resource_type[rtype]
            self._capacity.pop(rtype, None)
            self._constrained_types.discard(rtype)
            return self.resources.pop(rtype)
        return None

    def getstate(self) -> dict[str, Any]:
        state: dict[str, Any] = {"id": self.id, "resources": copy.deepcopy(self.resources)}
        if self.additional_properties:
            state["additional_properties"] = copy.deepcopy(self.additional_properties)
        return state

    def has_resource(self, rtype: str) -> bool:
        if rtype in self.resources:
            return True
        if f"{rtype}s" in self.resources:
            return True
        return False

    def get_resource(self, rtype: str, default: ResourceSpec | None = None) -> ResourceSpec | None:
        try:
            rtype = self._resolve_type(rtype)
        except ResourceUnavailable:
            return default
        return self.resources.get(rtype, default)

    def set_resource(self, rtype: str, specs: ResourceSpec) -> None:
        self.resources[rtype] = copy.deepcopy(specs)
        self._recompute_slots()
        self._recompute_capacity()

    def set_resources(self, resources: dict[str, ResourceSpec]) -> None:
        self.resources = copy.deepcopy(resources)
        self._recompute_slots()
        self._recompute_capacity()

    def set_resource_count(self, rtype: str, count: int) -> None:
        self.resources[rtype] = [{"id": str(j), "slots": 1} for j in range(count)]
        self._recompute_slots()
        self._recompute_capacity()

    def set_slots_per_resource(self, rtype: str, slots: int) -> None:
        rtype = self._resolve_type(rtype)
        for instance in self.resources[rtype]:
            instance["slots"] = slots
        self._recompute_slots()
        self._recompute_capacity()

    def multiply_slots_per_resource(self, rtype: str, factor: int) -> None:
        rtype = self._resolve_type(rtype)
        for instance in self.resources[rtype]:
            instance["slots"] *= factor
        self._recompute_slots()
        self._recompute_capacity()


class NodeRequest:
    __slots__ = ("resources", "exclusive")

    def __init__(self) -> None:
        self.resources: list[dict[str, Any]] = []
        self.exclusive: bool = False

    def add(self, type: str, count: int) -> None:
        if count <= 0:
            return
        self.resources.extend({"type": type, "slots": 1} for _ in range(count))

    def count(self, type: str) -> int:
        count = 0
        for item in self.resources:
            if item["type"] == type:
                count += int(item.get("slots", 1))
        return count

    def totals(self) -> dict[str, int]:
        """Slot counts for this node request, keyed by resource type."""
        totals: dict[str, int] = {}
        for item in self.resources:
            totals[item["type"]] = totals.get(item["type"], 0) + int(item.get("slots", 1))
        return totals

    def total_slots(self) -> int:
        return sum(int(item.get("slots", 1)) for item in self.resources)

    def freeze(self) -> tuple[bool, tuple[tuple[str, int], ...]]:
        return (
            self.exclusive,
            tuple(
                sorted((str(item["type"]), int(item.get("slots", 1))) for item in self.resources)
            ),
        )


class ResourcePool:
    """Topology-aware resource pool.

    Canonical resource-pool layout:

    .. code-block:: yaml

        resource_pool:
          allow_multinode: true
          additional_properties: {}
          nodes:
          - id: node-0
            resources:
              cpus:
              - id: "0"
                slots: 1
              gpus:
              - id: "0"
                slots: 1

    Resource IDs are node-local. Checked-out resources include the owning node:

    .. code-block:: python

        {
            "gpus": [
                {"node": "node-0", "id": "0", "slots": 1}
            ]
        }

    Multi-node semantics:

    - Without an explicit ``nodes`` request, checkout is single-node.
    - With ``{"type": "nodes", "slots": N}``, the remaining resource request
      is interpreted as per-node.
    """

    __slots__ = (
        "additional_properties",
        "nodes",
        "_node_index",
        "_allow_multinode",
        "_slot_capacity",
    )

    def __init__(self, pool: dict[str, Any] | None = None, allow_multinode: bool = True) -> None:
        self.additional_properties: dict[str, Any] = {}
        self.nodes: list[Node] = []
        self._node_index: dict[str, Node] = {}
        self._allow_multinode = allow_multinode
        self._slot_capacity: dict[tuple[str, str, str], int | float] = {}
        self._refresh_slot_capacity()
        if pool:
            self.fill(pool)

    def __repr__(self) -> str:
        file = io.StringIO()
        self.dump(file)
        return file.getvalue()

    def __contains__(self, rtype: str) -> bool:
        if rtype in ("node", "nodes"):
            return True
        return any(rtype in node.resources for node in self.nodes)

    @property
    def types(self) -> list[str]:
        types: set[str] = set()
        for node in self.nodes:
            types.update(node.types)
        return sorted(types)

    @property
    def resources(self) -> dict[str, ResourceSpec]:
        """Aggregate view of resources across all nodes.

        This is primarily a convenience view. Resource specs in this aggregate
        include the owning node ID.
        """
        resources: dict[str, ResourceSpec] = {}
        for node in self.nodes:
            for rtype, instances in node.resources.items():
                for instance in instances:
                    item = copy.deepcopy(instance)
                    item["node"] = node.id
                    resources.setdefault(rtype, []).append(item)
        return resources

    @property
    def slots_per_resource_type(self) -> Counter[str]:
        slots: Counter[str] = Counter()
        for node in self.nodes:
            slots.update(node.slots_per_resource_type)
        return slots

    def empty(self) -> bool:
        return len(self.nodes) == 0

    def clear(self) -> None:
        self.additional_properties.clear()
        self.nodes.clear()
        self._node_index.clear()

    def dump(self, file: IO[Any]) -> None:
        pool = self.getstate()
        yaml.dump({"resource_pool": pool}, file, default_flow_style=False)

    def getstate(self) -> dict[str, Any]:
        return {
            "allow_multinode": self._allow_multinode,
            "additional_properties": copy.deepcopy(self.additional_properties),
            "nodes": group_nodes([node.getstate() for node in self.nodes]),
        }

    def fill(self, pool: dict[str, Any]) -> None:
        given = "allow_multinode" in pool
        pool = validate_resource_pool(pool)
        self.clear()
        if given:
            self._allow_multinode = pool["allow_multinode"]

        self.additional_properties.update(pool.get("additional_properties", {}))

        for node_spec in pool["nodes"]:
            node = Node(
                id=str(node_spec["id"]),
                resources=copy.deepcopy(node_spec.get("resources", {})),
                additional_properties=node_spec.get("additional_properties", {}),
            )
            if node.id in self._node_index:
                raise ValueError(f"Duplicate node ID in resource pool: {node.id!r}")
            self.nodes.append(node)
            self._node_index[node.id] = node

    def populate(self, **kwds: int) -> None:
        if "cpus" not in kwds:
            kwds["cpus"] = cpu_count()
        if "gpus" not in kwds:
            kwds["gpus"] = 0

        resources: dict[str, ResourceSpec] = {}
        for rtype, count in kwds.items():
            resources[rtype] = [{"id": str(j), "slots": 1} for j in range(count)]

        pool = {
            "additional_properties": {},
            "nodes": [{"id": os.uname().nodename, "resources": resources}],
        }
        self.fill(pool)

    def node_ids(self) -> list[str]:
        return [node.id for node in self.nodes]

    def get_node(self, node_id: str) -> Node:
        try:
            return self._node_index[str(node_id)]
        except KeyError:
            raise ResourceUnavailable(f"Unknown node {node_id!r}") from None

    def get_property(self, name: str) -> Any:
        return self.additional_properties.get(name)

    def _place_node_requests(
        self, requests: list[NodeRequest]
    ) -> list[tuple[Node, NodeRequest]] | None:
        available = list(self.nodes)
        placements: list[tuple[Node, NodeRequest]] = []

        # Place largest node-local requests first.
        ordered = sorted(requests, key=lambda r: r.total_slots(), reverse=True)

        for request in ordered:
            candidates = [node for node in available if node.accommodates(request.resources)]

            if not candidates:
                return None

            selected = max(candidates, key=lambda node: node.score(request.resources))
            placements.append((selected, request))
            available.remove(selected)

        return placements

    def _resolve_type(self, rtype: str) -> str:
        if rtype in ("node", "nodes"):
            return "nodes"

        if any(rtype in node.resources for node in self.nodes):
            return rtype

        plural = f"{rtype}s"
        if any(plural in node.resources for node in self.nodes):
            return plural

        raise ResourceUnavailable(rtype)

    def count(self, rtype: str) -> int:
        if rtype in ("node", "nodes"):
            return len(self.nodes)

        rtype = self._resolve_type(rtype)
        return sum(len(node.resources.get(rtype, [])) for node in self.nodes)

    def count_by_node(self, rtype: str) -> dict[str, int]:
        rtype = self._resolve_type(rtype)
        if rtype == "nodes":
            return {node.id: 1 for node in self.nodes}
        return {node.id: len(node.resources.get(rtype, [])) for node in self.nodes}

    def slots_available(self, rtype: str) -> int:
        rtype = self._resolve_type(rtype)
        if rtype == "nodes":
            return len(self.nodes)
        return sum(node.slots_available(rtype) for node in self.nodes if rtype in node.resources)

    def slots_by_node(self, rtype: str) -> dict[str, int]:
        rtype = self._resolve_type(rtype)
        if rtype == "nodes":
            return {node.id: 1 for node in self.nodes}
        # Report each node's *total configured* slot capacity, not the currently
        # available (free) slots.  This is used to derive how many nodes a job
        # needs, which is a static property of the allocation.  Using free slots
        # would make the value fluctuate as jobs check resources in/out and could
        # spuriously look "heterogeneous" mid-run.
        return {node.id: node.slots_capacity(rtype) for node in self.nodes}

    def count_per_node(self, rtype: str) -> int:
        counts = self.count_by_node(rtype)
        values = set(counts.values())

        if len(values) == 1:
            return values.pop()

        details = ", ".join(f"{node}:{count}" for node, count in sorted(counts.items()))
        raise ResourceUnavailable(f"Resource {rtype!r} is not homogeneous across nodes: {details}")

    def pop(self, rtype: str) -> ResourceSpec | None:
        popped: ResourceSpec = []
        for node in self.nodes:
            rspec = node.pop(rtype)
            if rspec:
                for item in rspec:
                    item = copy.deepcopy(item)
                    item["node"] = node.id
                    popped.append(item)
        return popped or None

    def accommodates(self, request: list[NodeRequest]) -> Outcome:
        if self.empty():
            raise EmptyResourcePoolError
        if len(request) > 1 and not self.allow_multinode:
            return Outcome(
                False,
                reason="Multi-node allocation requested but this resource pool does not allow it",
            )
        placements = self._place_node_requests(request)
        if placements is None:
            if len(self.nodes) == 1 and len(request) == 1:
                # Surface the node's own reason (e.g. insufficient slots or
                # allocation-group constraints) instead of a generic message.
                outcome = self.nodes[0].accommodates(request[0].resources)
                if not outcome:
                    return outcome
            return Outcome(
                False,
                reason=f"Cannot accommodate request requiring {len(request)} node(s) "
                f"from resource pool with {len(self.nodes)} node(s)",
            )
        return Outcome(True)

    def checkout(self, request: list[NodeRequest], **kwds: Any) -> ResourceAllocation:
        """Returns resources available to the test.

        Returned resources have the form:

        .. code-block:: python

            {
                "metadata": {},
                "resources": {
                    "<type>": [
                        {"node": "<node-id>", "id": "<local-resource-id>", "slots": N},
                        ...
                    ],
                    ...
                }
            }

        For multi-node checkout, ``nodes=N`` means the non-node resource request
        is applied independently to each selected node.
        """
        if self.empty():
            raise EmptyResourcePoolError

        self._refresh_slot_capacity()

        if len(request) > 1 and not self.allow_multinode:
            raise ResourceUnavailable(
                "Multi-node allocation requested but this resource pool does not allow it"
            )

        placements = self._place_node_requests(request)
        if placements is None:
            raise ResourceUnavailable(
                f"Cannot checkout a request requiring {len(request)} node(s) "
                f"from resource pool with {len(self.nodes)} node(s)"
            )

        acquired: dict[str, list[dict]] = {}
        checked_out: list[tuple[Node, dict[str, list[dict]]]] = []

        try:
            for node, node_request in placements:
                if node_request.exclusive:
                    node_acquired = node.checkout_exclusive(node_request.resources)
                else:
                    node_acquired = node.checkout(node_request.resources)

                checked_out.append((node, node_acquired))

                for rtype, rspecs in node_acquired.items():
                    acquired.setdefault(rtype, []).extend(rspecs)

        except Exception:
            for node, node_acquired in checked_out:
                node.checkin(node_acquired)
            raise

        self._log_acquired(acquired)
        return {"metadata": {}, "resources": acquired}

    def checkin(self, allocation: dict[str, dict]) -> None:
        self._refresh_slot_capacity()

        resources = allocation.get("resources")
        if not isinstance(resources, dict):
            raise ValueError("allocation missing resources mapping")

        operations: list[tuple[dict[str, Any], int | float]] = []

        for rtype, returned in resources.items():
            if not isinstance(returned, list):
                raise ValueError(f"allocation resources for {rtype!r} must be a list")

            for item in returned:
                if not isinstance(item, dict):
                    raise ValueError(f"malformed allocation resource entry: {item!r}")

                if "node" not in item:
                    raise ValueError(f"allocation resource entry missing node: {item!r}")
                if "id" not in item:
                    raise ValueError(f"allocation resource entry missing id: {item!r}")
                if "slots" not in item:
                    raise ValueError(f"allocation resource entry missing slots: {item!r}")

                node_id = str(item["node"])
                rid = str(item["id"])
                slots = item["slots"]

                if not isinstance(slots, (int, float)):
                    raise TypeError(f"allocation resource slots must be numeric: {item!r}")
                if slots <= 0:
                    raise ValueError(f"allocation resource slots must be > 0: {item!r}")

                node, instance = self._find_resource_instance(node_id=node_id, rtype=rtype, rid=rid)

                key = self._capacity_key(node.id, rtype, rid)
                capacity = self._slot_capacity.get(key)

                if capacity is None:
                    raise ValueError(
                        f"missing slot capacity for resource {rtype!r}:{rid!r} on node {node_id!r}"
                    )

                current_slots = instance.get("slots", 0)

                if current_slots + slots > capacity:
                    raise ValueError(
                        f"checkin would overfill resource {rtype!r}:{rid!r} "
                        f"on node {node_id!r}: current={current_slots}, "
                        f"returning={slots}, capacity={capacity}"
                    )

                operations.append((instance, slots))

        # Mutate only after all entries validate.
        for instance, slots in operations:
            instance["slots"] = instance.get("slots", 0) + slots

        for node in self.nodes:
            node._recompute_slots()

    def _log_acquired(self, acquired: dict[str, list[dict]]) -> None:
        if logging.get_level() > logging.DEBUG:
            return

        totals: Counter[str] = Counter()
        for rtype, rspecs in acquired.items():
            totals[rtype] = sum(int(rspec["slots"]) for rspec in rspecs)

        for rtype, n in totals.items():
            key = rtype[:-1] if n == 1 and rtype.endswith("s") else rtype
            logger.debug(f"Acquiring {n} {key}")

    def first_node(self) -> Node:
        if not self.nodes:
            raise EmptyResourcePoolError
        return self.nodes[0]

    def ensure_node(self, node_id: str | None = None) -> Node:
        if node_id is None:
            if self.nodes:
                return self.nodes[0]
            node_id = os.uname().nodename

        node_id = str(node_id)

        if node_id in self._node_index:
            return self._node_index[node_id]

        node = Node(id=node_id, resources={})
        self.nodes.append(node)
        self._node_index[node.id] = node
        return node

    def add_node(self, node: Node) -> None:
        if node.id in self._node_index:
            raise ValueError(f"Duplicate node ID in resource pool: {node.id!r}")
        self.nodes.append(node)
        self._node_index[node.id] = node

    def rebuild_node_index(self) -> None:
        self._node_index.clear()
        for node in self.nodes:
            if node.id in self._node_index:
                raise ValueError(f"Duplicate node ID in resource pool: {node.id!r}")
            self._node_index[node.id] = node

    @property
    def allow_multinode(self) -> bool:
        return self._allow_multinode

    @allow_multinode.setter
    def allow_multinode(self, arg: bool) -> None:
        self._allow_multinode = bool(arg)

    def set_resource_count(self, rtype: str, count: int, *, node_id: str | None = None) -> None:
        if node_id is not None:
            self.get_node(node_id).set_resource_count(rtype, count)
            return

        for node in self.nodes:
            node.set_resource_count(rtype, count)

    def set_slots_per_resource(self, rtype: str, slots: int, *, node_id: str | None = None) -> None:
        if node_id is not None:
            self.get_node(node_id).set_slots_per_resource(rtype, slots)
            return

        for node in self.nodes:
            if node.has_resource(rtype):
                node.set_slots_per_resource(rtype, slots)

    def multiply_slots_per_resource(
        self, rtype: str, factor: int, *, node_id: str | None = None
    ) -> None:
        if node_id is not None:
            self.get_node(node_id).multiply_slots_per_resource(rtype, factor)
            return

        for node in self.nodes:
            if node.has_resource(rtype):
                node.multiply_slots_per_resource(rtype, factor)

    def _capacity_key(self, node_id: str, rtype: str, rid: str) -> tuple[str, str, str]:
        return (str(node_id), str(rtype), str(rid))

    def _refresh_slot_capacity(self) -> None:
        """
        Record the maximum configured slot capacity observed for each resource
        instance.

        This should be called before checkout/checkin validation. It is safe to
        call repeatedly; capacity only increases if the configured pool was updated.
        """
        for node in self.nodes:
            for rtype, instances in node.resources.items():
                for instance in instances:
                    rid = str(instance["id"])
                    slots = instance.get("slots", 1)
                    key = self._capacity_key(node.id, rtype, rid)
                    old = self._slot_capacity.get(key)
                    self._slot_capacity[key] = slots if old is None else max(old, slots)

    def _find_resource_instance(
        self, *, node_id: str, rtype: str, rid: str
    ) -> tuple[Any, dict[str, Any]]:
        node = self.get_node(node_id)

        if rtype not in node.resources:
            raise ValueError(f"unknown resource type {rtype!r} on node {node_id!r}")

        for instance in node.resources[rtype]:
            if str(instance["id"]) == str(rid):
                return node, instance

        raise ValueError(f"unknown resource id {rid!r} for resource {rtype!r} on node {node_id!r}")


def make_resource_pool(config: "CanaryConfig") -> ResourcePool:
    data = config.pluginmanager.hook.canary_resource_pool_fill(config=config)
    if data is None:
        raise EmptyResourcePoolError("No resource pool was created")
    pool = ResourcePool(validate_resource_pool(data))
    config.pluginmanager.hook.canary_resource_pool_update(config=config, pool=pool)
    return pool


class ResourceUnavailable(Exception):
    pass


class EmptyResourcePoolError(Exception):
    pass
