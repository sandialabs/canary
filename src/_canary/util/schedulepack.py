# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Fast schedule-aware packing helpers for Canary HPC batching.

The packers in this module produce "good enough" batches quickly for large test
suites.  They use cheap incremental lower-bound makespan estimates for placement
decisions instead of repeatedly calling ``simulate_makespan`` on growing
candidate task lists.

``simulate_makespan`` remains available as the exact standalone simulator for
tests, diagnostics, and external callers.
"""

import bisect
import dataclasses
import heapq
import math
from collections.abc import Iterable
from collections.abc import Sequence
from graphlib import CycleError
from graphlib import TopologicalSorter
from typing import Callable


@dataclasses.dataclass(frozen=True)
class ResourceAmount:
    """A resource amount requested on one node."""

    type: str
    slots: int

    def __post_init__(self) -> None:
        if not self.type:
            raise ValueError("resource type must be non-empty")
        if self.slots <= 0:
            raise ValueError("resource slots must be > 0")


@dataclasses.dataclass(frozen=True)
class NodeDemand:
    """Resources requested on one node."""

    resources: tuple[ResourceAmount, ...] = dataclasses.field(default_factory=tuple)
    exclusive: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "resources", tuple(self.resources))

    def count(self, rtype: str) -> int:
        return sum(amount.slots for amount in self.resources if amount.type == rtype)

    def total_slots(self) -> int:
        return sum(amount.slots for amount in self.resources)


@dataclasses.dataclass(frozen=True)
class ScheduleTask:
    """A task to be placed in a scheduler batch."""

    id: str
    width: int = 1
    duration: float = 1.0
    dependencies: tuple[str, ...] = dataclasses.field(default_factory=tuple)
    priority: float | None = None
    payload: object | None = None
    demands: tuple[NodeDemand, ...] = dataclasses.field(default_factory=tuple)

    def __post_init__(self) -> None:
        if not self.id:
            raise ValueError("id must be non-empty")

        if self.width <= 0:
            raise ValueError("width must be > 0")

        if self.duration < 0:
            raise ValueError("duration must be >= 0")

        object.__setattr__(self, "dependencies", tuple(self.dependencies))
        object.__setattr__(self, "demands", tuple(self.demands))

    def default_priority(self) -> float:
        return math.sqrt(float(self.width) ** 2 + float(self.duration) ** 2)

    def scheduling_priority(self) -> float:
        return self.default_priority() if self.priority is None else float(self.priority)

    def work(self) -> float:
        return float(self.width) * float(self.duration)

    def node_count(self, exact: bool = False) -> int:
        """Return the number of requested nodes."""
        if not exact:
            return max(1, len(self.demands))
        # Return 0 for scalar-only tasks that do not carry generalized resource demands.
        return len(self.demands)

    def exclusive_node_count(self) -> int:
        """Return number of explicitly exclusive node demands."""
        return sum(1 for demand in self.demands if demand.exclusive)

    def resource_work(self) -> dict[str, float]:
        """Return resource-time work (slots * duration) by resource type.

        A demand typed ``"cpu"`` is accounted under ``"cpus"`` to match the
        capacity key the packers use; otherwise it would look up a capacity of 0
        and produce an infinite bound.
        """
        work: dict[str, float] = {}

        for demand in self.demands:
            for amount in demand.resources:
                rtype = "cpus" if amount.type == "cpu" else amount.type
                work[rtype] = work.get(rtype, 0.0) + amount.slots * self.duration

        if not work:
            work["cpus"] = self.work()

        return work


@dataclasses.dataclass
class ScheduledBatch:
    """A packed batch of schedule tasks."""

    tasks: list[ScheduleTask]
    estimated_runtime: float = 0.0
    metadata: dict[str, object] = dataclasses.field(default_factory=dict)

    def __len__(self) -> int:
        return len(self.tasks)

    def __bool__(self) -> bool:
        return bool(self.tasks)

    @property
    def ids(self) -> list[str]:
        return [task.id for task in self.tasks]

    @property
    def total_width(self) -> int:
        return sum(task.width for task in self.tasks)

    @property
    def total_duration(self) -> float:
        return sum(float(task.duration) for task in self.tasks)

    @property
    def total_work(self) -> float:
        return sum(task.work() for task in self.tasks)

    def recompute_runtime(self, estimator: Callable[[Sequence[ScheduleTask]], float]) -> None:
        self.estimated_runtime = float(estimator(self.tasks))


@dataclasses.dataclass(slots=True)
class CheapMakespanStats:
    """Incremental lower-bound makespan state.

    The estimate is::

        max(
            max task duration,
            total work / scheduler width,
            total duration / workers, if workers is set,
            critical path lower bound,
        )

    This is intentionally a cheap estimate, not an exact simulation.

    """

    total_work: float = 0.0
    total_duration: float = 0.0
    max_duration: float = 0.0
    max_width: int = 0
    critical_path: float = 0.0
    count: int = 0
    node_work: float = 0.0
    resource_work: dict[str, float] = dataclasses.field(default_factory=dict)

    def add(self, task: ScheduleTask) -> None:
        duration = float(task.duration)

        self.total_work += task.work()
        self.total_duration += duration
        self.max_duration = max(self.max_duration, duration)
        self.max_width = max(self.max_width, int(task.width))
        self.node_work += task.exclusive_node_count() * duration
        self.count += 1

        for rtype, work in task.resource_work().items():
            self.resource_work[rtype] = self.resource_work.get(rtype, 0.0) + work

    def add_many(self, tasks: Iterable[ScheduleTask], *, critical_path: float = 0.0) -> None:
        for task in tasks:
            self.add(task)

        self.critical_path = max(self.critical_path, float(critical_path))

    def estimate(
        self,
        *,
        width: int,
        workers: int | None = None,
        resource_capacity: dict[str, int] | None = None,
        node_count: int | None = None,
    ) -> float:
        if width <= 0:
            raise ValueError(f"width={width!r} must be > 0")

        if workers is not None and workers <= 0:
            raise ValueError(f"workers={workers!r} must be > 0")

        if self.count == 0:
            return 0.0

        if self.max_width > width:
            raise ValueError(
                f"Tasks exceed available width: max task width {self.max_width}, "
                f"available width is {width}"
            )

        bounds = [self.max_duration, self.total_work / float(width), self.critical_path]

        if workers is not None:
            bounds.append(self.total_duration / float(workers))

        bounds.extend(
            self._resource_bounds(resource_capacity=resource_capacity, node_count=node_count)
        )

        return max(bounds)

    def _resource_bounds(
        self,
        *,
        resource_capacity: dict[str, int] | None = None,
        node_count: int | None = None,
        resource_work: dict[str, float] | None = None,
        node_work: float | None = None,
    ) -> list[float]:
        bounds: list[float] = []

        if node_count is not None:
            if node_count <= 0:
                raise ValueError(f"node_count={node_count!r} must be > 0")
            work = self.node_work if node_work is None else node_work
            bounds.append(work / float(node_count))

        if resource_capacity is not None:
            work_by_type = self.resource_work if resource_work is None else resource_work

            for rtype, work in work_by_type.items():
                capacity = int(resource_capacity.get(rtype, 0))
                if capacity <= 0:
                    bounds.append(float("inf"))
                else:
                    bounds.append(work / float(capacity))

        return bounds


def makespan_upper_bound(
    tasks: Sequence[ScheduleTask],
    *,
    width: int,
    workers: int | None = None,
    resource_capacity: dict[str, int] | None = None,
) -> float:
    """Return a cheap, non-optimistic upper bound on the makespan of ``tasks``.

    ``cheap_makespan`` is a *lower* bound and is right for comparing candidate
    batches while packing, but it is the wrong quantity for a scheduler wall
    limit: a greedy executor with idle gaps, wide jobs, and exclusive jobs
    routinely runs past it.  This bound follows the classic list-scheduling
    argument: the executor is idle only while every pending job is too wide
    for the free CPUs, so

        makespan <= work / effective_width + longest critical path

    where ``effective_width`` excludes the CPUs that can be left stranded by the
    widest task (``width - (max_task_width - 1)``).  When concurrency is also
    capped at ``workers`` jobs, the same argument gives
    ``total_duration / workers + longest critical path``, and the larger of the
    two terms is used.  Tasks as wide as the whole batch (e.g. exclusive jobs)
    cannot share it with anything, so they are serialized and added on directly.

    Non-CPU resources (e.g. GPUs) are accounted for when ``resource_capacity``
    is given: for each resource type the same list-scheduling argument applies
    to the tasks that use it, with the capacity reduced by the largest single
    request minus one, i.e. ``work_r / (capacity_r - (max_request_r - 1))``.
    The returned value is never below :func:`cheap_makespan` (the lower bound).

    The cost is linear in the number of tasks plus the critical-path pass, so it
    is safe to call on very large batches.
    """
    if width <= 0:
        raise ValueError(f"width={width!r} must be > 0")
    if workers is not None and workers <= 0:
        raise ValueError(f"workers={workers!r} must be > 0")
    if not tasks:
        return 0.0

    serial = 0.0
    shared: list[ScheduleTask] = []
    shared_work = 0.0
    shared_duration = 0.0
    shared_max_width = 0
    shared_max_duration = 0.0
    for task in tasks:
        duration = float(task.duration)
        if task.width >= width:
            serial += duration
            continue
        shared.append(task)
        shared_work += task.width * duration
        shared_duration += duration
        shared_max_width = max(shared_max_width, int(task.width))
        shared_max_duration = max(shared_max_duration, duration)

    if not shared:
        return serial

    effective_width = max(1, width - (shared_max_width - 1))
    body = shared_work / float(effective_width)
    if workers is not None:
        body = max(body, shared_duration / float(workers))
    if resource_capacity:
        body = max(body, _resource_upper_body(shared, resource_capacity))
    # Full-width tasks are already counted in ``serial``; a dependency chain
    # through them only delays the shared tasks by time already accounted for.
    tail = max(shared_max_duration, _critical_path_lower_bound(shared))
    upper = serial + body + tail
    lower = cheap_makespan(
        tasks,
        width=width,
        workers=workers,
        validate=False,
        resource_capacity=_capacity_for(tasks, resource_capacity),
    )
    return max(upper, lower)


def _task_resource_requests(task: ScheduleTask) -> dict[str, int]:
    """Largest per-node request of each non-CPU resource type for *task*."""
    out: dict[str, int] = {}
    for demand in task.demands:
        for amount in demand.resources:
            rtype = "cpus" if amount.type == "cpu" else amount.type
            if rtype == "cpus":
                continue
            out[rtype] = max(out.get(rtype, 0), int(amount.slots))
    return out


def _capacity_for(
    tasks: Sequence[ScheduleTask], resource_capacity: dict[str, int] | None
) -> dict[str, int] | None:
    """Restrict *resource_capacity* to the types actually used by *tasks* (plus cpus)."""
    if not resource_capacity:
        return None
    used = {"cpus"}
    for task in tasks:
        used.update(task.resource_work())
    return {k: int(v) for k, v in resource_capacity.items() if k in used}


def _resource_upper_body(tasks: Sequence[ScheduleTask], capacity: dict[str, int]) -> float:
    """List-scheduling bound on time spent with each non-CPU resource type busy."""
    body = 0.0
    work: dict[str, float] = {}
    max_req: dict[str, int] = {}
    for task in tasks:
        for rtype, slots in _task_resource_requests(task).items():
            nodes = max(1, task.node_count())
            work[rtype] = work.get(rtype, 0.0) + slots * nodes * float(task.duration)
            max_req[rtype] = max(max_req.get(rtype, 0), slots)
    for rtype, w in work.items():
        cap = int(capacity.get(rtype, 0))
        if cap <= 0:
            continue  # unknown capacity: cannot bound (packer validates feasibility)
        effective = max(1, cap - (max_req[rtype] - 1))
        body = max(body, w / float(effective))
    return body


def cheap_makespan(
    tasks: Sequence[ScheduleTask],
    *,
    width: int,
    workers: int | None = None,
    critical_path: bool = True,
    validate: bool = True,
    resource_capacity: dict[str, int] | None = None,
    node_count: int | None = None,
) -> float:
    """Return a cheap lower-bound estimate of makespan.

    Dependencies outside ``tasks`` are ignored.

    This function is intended for packing decisions.  It is not an exact
    scheduler simulation.
    """
    if width <= 0:
        raise ValueError(f"width={width!r} must be > 0")

    if workers is not None and workers <= 0:
        raise ValueError(f"workers={workers!r} must be > 0")

    if not tasks:
        return 0.0

    if validate:
        _validate_tasks(tasks, width=width)

    stats = CheapMakespanStats()

    for task in tasks:
        stats.add(task)

    if critical_path:
        stats.critical_path = _critical_path_lower_bound(tasks)

    return stats.estimate(
        width=width, workers=workers, resource_capacity=resource_capacity, node_count=node_count
    )


def simulate_makespan(
    tasks: Sequence[ScheduleTask],
    *,
    width: int,
    workers: int | None = None,
    resource_capacity: dict[str, int] | None = None,
    node_count: int | None = None,
) -> float:
    """Simulate a simple resource-aware list scheduler and return its makespan.

    Tasks are started greedily in priority order whenever CPU width, the
    optional worker cap, and -- if ``resource_capacity`` is given -- every
    other requested resource type (e.g. GPUs) are available.  A task that does
    not fit is passed over for the next one that does, as the in-batch queue
    does.

    With ``node_count`` greater than one, ``width`` and ``resource_capacity`` are
    batch totals spread evenly over that many nodes, and each of a task's node
    demands must fit on its own node, placed as the resource pool places them:
    largest first, each on the node with the most capacity left over.  Free
    CPUs or GPUs on different nodes cannot be combined, so this can take longer
    than the single-node simulation.  If some task cannot be placed on the
    nodes at all, or ``node_count`` is not greater than one, the batch is one
    pool, and a task's requests are aggregated across its node demands.

    The ready list is kept sorted by insertion (``bisect``) and each scheduling
    pass is a single linear scan, so the cost is roughly
    ``O(n * r)`` per event with ``r`` ready tasks rather than re-sorting and
    restarting the scan after every start.
    """
    if width <= 0:
        raise ValueError(f"width={width!r} must be > 0")

    if workers is not None and workers <= 0:
        raise ValueError(f"workers={workers!r} must be > 0")

    if node_count is not None and node_count <= 0:
        raise ValueError(f"node_count={node_count!r} must be > 0")

    if not tasks:
        return 0.0

    _validate_tasks(tasks, width=width)

    task_by_id = {task.id: task for task in tasks}
    task_ids = set(task_by_id)
    pool: _PooledCapacity | _NodeCapacity | None = None
    if node_count is not None and node_count > 1:
        try:
            pool = _NodeCapacity(tasks, width=width, nodes=node_count, capacity=resource_capacity)
        except _Unplaceable:
            # Capacity that was inferred rather than read per node can be too small
            # for a job once split over the nodes; simulate it as one pool instead.
            pool = None
    if pool is None:
        pool = _PooledCapacity(tasks, width=width, capacity=resource_capacity)
    successors, indegree = _build_task_graph(tasks, task_ids)
    keys = {tid: _simulate_ready_key(task_by_id[tid]) for tid in task_by_id}
    ready = _initial_ready_queue(indegree, keys)

    now = 0.0
    running_workers = 0
    max_workers = workers if workers is not None else len(tasks)

    # Heap entries are: (finish_time, sequence_number, task_id)
    running: list[tuple[float, int, str]] = []
    sequence = 0
    completed = 0

    while completed < len(tasks):
        if ready and running_workers < max_workers:
            ready, running_workers, sequence = _start_ready_tasks(
                ready=ready,
                now=now,
                max_workers=max_workers,
                running_workers=running_workers,
                pool=pool,
                task_by_id=task_by_id,
                running=running,
                sequence=sequence,
            )

        if not running:
            if ready:
                raise RuntimeError(
                    "Scheduler made no progress despite ready tasks; "
                    "check width/workers/resource constraints"
                )

            raise ValueError("Dependency cycle detected")

        next_finish = running[0][0]
        now = max(now, next_finish)

        running_workers, completed_delta = _finish_completed_tasks(
            now=now,
            running=running,
            pool=pool,
            running_workers=running_workers,
            successors=successors,
            indegree=indegree,
            ready=ready,
            keys=keys,
        )
        completed += completed_delta

    return now


class _PooledCapacity:
    def __init__(
        self, tasks: Sequence[ScheduleTask], *, width: int, capacity: dict[str, int] | None
    ) -> None:
        self.width = width
        self.available, self.requests = _build_resource_requests(tasks, capacity)
        self.widths = {task.id: task.width for task in tasks}

    def take(self, task_id: str) -> bool:
        if self.widths[task_id] > self.width:
            return False
        requests = self.requests[task_id]
        if any(n > self.available[rtype] for rtype, n in requests.items()):
            return False
        self.width -= self.widths[task_id]
        for rtype, n in requests.items():
            self.available[rtype] -= n
        return True

    def release(self, task_id: str) -> None:
        self.width += self.widths[task_id]
        for rtype, n in self.requests[task_id].items():
            self.available[rtype] += n


class _Unplaceable(Exception):
    """A task's node requests do not fit on the batch's nodes even when all are free."""


class _NodeCapacity:
    """CPUs and other resources held per node, as the in-batch resource pool holds them."""

    def __init__(
        self,
        tasks: Sequence[ScheduleTask],
        *,
        width: int,
        nodes: int,
        capacity: dict[str, int] | None,
    ) -> None:
        totals = {"cpus": int(width)}
        for rtype, count in (capacity or {}).items():
            if rtype not in ("cpu", "cpus"):
                totals[rtype] = int(count)
        self.free: list[dict[str, int]] = [{} for _ in range(nodes)]
        for rtype, total in totals.items():
            for node, count in zip(self.free, _split_evenly(total, nodes)):
                node[rtype] = count
        self.requests = {
            task.id: self._node_requests(task, width=width, totals=totals) for task in tasks
        }
        self.cpus_needed = {
            tid: sum(r.get("cpus", 0) for r in requests) for tid, requests in self.requests.items()
        }
        self.cpus_free = int(width)
        self.placements: dict[str, list[tuple[int, dict[str, int]]]] = {}

    def _node_requests(
        self, task: ScheduleTask, *, width: int, totals: dict[str, int]
    ) -> list[dict[str, int]]:
        nodes = len(self.free)
        if task.width >= width:
            # As wide as the batch (e.g. exclusive): nothing else can run beside it.
            return [dict(node) for node in self.free]
        requests: list[dict[str, int]] = []
        for demand in task.demands:
            request: dict[str, int] = {}
            for amount in demand.resources:
                rtype = "cpus" if amount.type == "cpu" else amount.type
                if rtype in totals:
                    request[rtype] = request.get(rtype, 0) + int(amount.slots)
            requests.append(request)
        if not any(request.get("cpus") for request in requests):
            # No per-node CPU demands: spread the width over as few nodes as hold it.
            per_node = max(node["cpus"] for node in self.free)
            k = min(nodes, max(len(requests), math.ceil(task.width / per_node)))
            requests += [{} for _ in range(k - len(requests))]
            for request, cpus in zip(requests, _split_evenly(task.width, k)):
                request["cpus"] = cpus
        requests.sort(key=lambda request: sum(request.values()), reverse=True)
        if len(requests) > nodes or self._place(requests) is None:
            raise _Unplaceable(task.id)
        return requests

    def _place(self, requests: list[dict[str, int]]) -> list[tuple[int, dict[str, int]]] | None:
        used: set[int] = set()
        placement: list[tuple[int, dict[str, int]]] = []
        for request in requests:
            best, best_score = -1, -1.0
            for i, node in enumerate(self.free):
                if i in used or any(n > node[rtype] for rtype, n in request.items()):
                    continue
                score = sum((node[rtype] - n) ** 2 for rtype, n in request.items())
                if score > best_score:
                    best, best_score = i, score
            if best < 0:
                return None
            used.add(best)
            placement.append((best, request))
        return placement

    def take(self, task_id: str) -> bool:
        # Cheap rejection while the batch is saturated, before trying each node.
        if self.cpus_needed[task_id] > self.cpus_free:
            return False
        placement = self._place(self.requests[task_id])
        if placement is None:
            return False
        for i, request in placement:
            for rtype, n in request.items():
                self.free[i][rtype] -= n
        self.cpus_free -= self.cpus_needed[task_id]
        self.placements[task_id] = placement
        return True

    def release(self, task_id: str) -> None:
        for i, request in self.placements.pop(task_id):
            for rtype, n in request.items():
                self.free[i][rtype] += n
        self.cpus_free += self.cpus_needed[task_id]


def _split_evenly(total: int, parts: int) -> list[int]:
    q, r = divmod(int(total), parts)
    return [q + 1 if i < r else q for i in range(parts)]


def _build_resource_requests(
    tasks: Sequence[ScheduleTask], resource_capacity: dict[str, int] | None
) -> tuple[dict[str, int], dict[str, dict[str, int]]]:
    capacity: dict[str, int] = {}
    if resource_capacity:
        capacity = {k: int(v) for k, v in resource_capacity.items() if k not in ("cpus", "cpu")}

    requests: dict[str, dict[str, int]] = {}
    for task in tasks:
        req: dict[str, int] = {}
        if capacity:
            for demand in task.demands:
                for amount in demand.resources:
                    rtype = "cpus" if amount.type == "cpu" else amount.type
                    if rtype in capacity:
                        req[rtype] = req.get(rtype, 0) + int(amount.slots)
            for rtype, n in req.items():
                if n > capacity[rtype]:
                    raise ValueError(
                        f"Task {task.id!r} requests {n} {rtype}, but only {capacity[rtype]} are available"
                    )
        requests[task.id] = req

    return capacity, requests


def _build_task_graph(
    tasks: Sequence[ScheduleTask], task_ids: set[str]
) -> tuple[dict[str, list[str]], dict[str, int]]:
    successors: dict[str, list[str]] = {task.id: [] for task in tasks}
    indegree: dict[str, int] = {task.id: 0 for task in tasks}

    for task in tasks:
        for dep_id in task.dependencies:
            if dep_id not in task_ids:
                continue
            successors[dep_id].append(task.id)
            indegree[task.id] += 1

    return successors, indegree


def _simulate_ready_key(task: ScheduleTask) -> tuple[float, float, int, tuple[int, ...]]:
    # Negated so that ascending order == highest priority first.
    return (
        -task.scheduling_priority(),
        -float(task.duration),
        -int(task.width),
        _neg_str(str(task.id)),
    )


def _initial_ready_queue(
    indegree: dict[str, int], keys: dict[str, tuple[float, float, int, tuple[int, ...]]]
) -> list[tuple[tuple[float, float, int, tuple[int, ...]], str]]:
    return sorted((keys[tid], tid) for tid, degree in indegree.items() if degree == 0)


def _start_ready_tasks(
    *,
    ready: list[tuple[tuple[float, float, int, tuple[int, ...]], str]],
    now: float,
    max_workers: int,
    running_workers: int,
    pool: "_PooledCapacity | _NodeCapacity",
    task_by_id: dict[str, ScheduleTask],
    running: list[tuple[float, int, str]],
    sequence: int,
) -> tuple[list[tuple[tuple[float, float, int, tuple[int, ...]], str]], int, int]:
    keep: list[tuple[tuple[float, float, int, tuple[int, ...]], str]] = []
    for entry in ready:
        task_id = entry[1]
        if running_workers < max_workers and pool.take(task_id):
            running_workers += 1
            finish = now + float(task_by_id[task_id].duration)
            heapq.heappush(running, (finish, sequence, task_id))
            sequence += 1
        else:
            keep.append(entry)
    return keep, running_workers, sequence


def _finish_completed_tasks(
    *,
    now: float,
    running: list[tuple[float, int, str]],
    pool: "_PooledCapacity | _NodeCapacity",
    running_workers: int,
    successors: dict[str, list[str]],
    indegree: dict[str, int],
    ready: list[tuple[tuple[float, float, int, tuple[int, ...]], str]],
    keys: dict[str, tuple[float, float, int, tuple[int, ...]]],
) -> tuple[int, int]:
    completed = 0
    while running and running[0][0] <= now:
        _, _, task_id = heapq.heappop(running)
        pool.release(task_id)
        running_workers -= 1
        completed += 1

        for child_id in successors[task_id]:
            indegree[child_id] -= 1
            if indegree[child_id] == 0:
                bisect.insort(ready, (keys[child_id], child_id))

    return running_workers, completed


def _neg_str(text: str) -> tuple[int, ...]:
    """Sort key that orders strings in *descending* order when sorted ascending."""
    return tuple(-ord(c) for c in text) + (1,)


def pack_to_height_simulated(
    tasks: Sequence[ScheduleTask],
    *,
    width: int,
    height: float,
    workers: int | None = None,
    resource_capacity: dict[str, int] | None = None,
    node_count: int | None = None,
    exact_final_estimate: bool = False,
) -> list[ScheduledBatch]:
    """Pack flat batches using a cheap target-height estimate.

    Despite the historical name, this function does not repeatedly simulate
    candidate batches.  It computes an estimated number of batches per
    topological level and then uses fast heap-based count packing.
    """
    if width <= 0:
        raise ValueError(f"width={width!r} must be > 0")

    if height <= 0:
        raise ValueError(f"height={height!r} must be > 0")

    if workers is not None and workers <= 0:
        raise ValueError(f"workers={workers!r} must be > 0")

    if not tasks:
        return []

    _validate_tasks(tasks, width=width)
    resource_capacity, node_count = _normalize_capacity_inputs(
        tasks, width=width, resource_capacity=resource_capacity, node_count=node_count
    )

    result: list[ScheduledBatch] = []

    for level in _topological_levels(tasks):
        count = _estimate_count_for_height(
            level,
            width=width,
            height=height,
            workers=workers,
            resource_capacity=resource_capacity,
            node_count=node_count,
        )
        result.extend(
            _pack_independent_by_count_cheap(
                level,
                width=width,
                count=count,
                workers=workers,
                algorithm="pack_to_height_simulated",
                extra_metadata={
                    "layout": "flat",
                    "target_height": float(height),
                    "resource_capacity": dict(resource_capacity),
                    "node_count": node_count,
                },
                resource_capacity=resource_capacity,
                node_count=node_count,
                exact_final_estimate=exact_final_estimate,
            )
        )

    return result


def pack_by_count_simulated(
    tasks: Sequence[ScheduleTask],
    *,
    width: int,
    count: int,
    workers: int | None = None,
    resource_capacity: dict[str, int] | None = None,
    node_count: int | None = None,
    exact_final_estimate: bool = False,
) -> list[ScheduledBatch]:
    """Pack flat batches by count using cheap heap-based load balancing.

    Topological levels are kept separate, so dependencies inside a returned
    flat batch are avoided.
    """
    if width <= 0:
        raise ValueError(f"width={width!r} must be > 0")

    if count <= 0:
        raise ValueError(f"count={count!r} must be > 0")

    if workers is not None and workers <= 0:
        raise ValueError(f"workers={workers!r} must be > 0")

    if not tasks:
        return []

    _validate_tasks(tasks, width=width)
    resource_capacity, node_count = _normalize_capacity_inputs(
        tasks, width=width, resource_capacity=resource_capacity, node_count=node_count
    )
    levels = _topological_levels(tasks)

    if count < len(levels):
        raise ValueError(
            f"count={count} is insufficient for flat layout with {len(levels)} topological levels"
        )

    count = min(count, len(tasks))
    level_counts = _allocate_counts(
        count,
        levels,
        width=width,
        workers=workers,
        resource_capacity=resource_capacity,
        node_count=node_count,
    )

    result: list[ScheduledBatch] = []

    for level, level_count in zip(levels, level_counts):
        result.extend(
            _pack_independent_by_count_cheap(
                level,
                width=width,
                count=level_count,
                workers=workers,
                algorithm="pack_by_count_simulated",
                extra_metadata={
                    "layout": "flat",
                    "resource_capacity": dict(resource_capacity),
                    "node_count": node_count,
                },
                resource_capacity=resource_capacity,
                node_count=node_count,
                exact_final_estimate=exact_final_estimate,
            )
        )

    return result


def pack_by_count_atomic_simulated(
    tasks: Sequence[ScheduleTask],
    *,
    width: int,
    count: int,
    workers: int | None = None,
    resource_capacity: dict[str, int] | None = None,
    node_count: int | None = None,
    exact_final_estimate: bool = False,
) -> list[ScheduledBatch]:
    """Pack atomic batches by dependency-connected components.

    Dependency-connected components are kept intact. Components are assigned to
    batches with heap-based lower-bound load balancing.
    """
    if width <= 0:
        raise ValueError(f"width={width!r} must be > 0")

    if count <= 0:
        raise ValueError(f"count={count!r} must be > 0")

    if workers is not None and workers <= 0:
        raise ValueError(f"workers={workers!r} must be > 0")

    if not tasks:
        return []

    _validate_tasks(tasks, width=width)
    _assert_acyclic(tasks)
    resource_capacity, node_count = _normalize_capacity_inputs(
        tasks, width=width, resource_capacity=resource_capacity, node_count=node_count
    )

    components = _dependency_components(
        tasks,
        width=width,
        workers=workers,
        resource_capacity=resource_capacity,
        node_count=node_count,
    )
    if not components:
        return []

    count = min(count, len(components))
    component_infos: list[_ComponentInfo] = []

    for component in components:
        critical_path = _critical_path_lower_bound(component)

        component_infos.append(
            _ComponentInfo(
                tasks=component,
                estimated_runtime=cheap_makespan(
                    component,
                    width=width,
                    workers=workers,
                    critical_path=True,
                    validate=False,
                    resource_capacity=resource_capacity,
                    node_count=node_count,
                ),
                total_work=sum(task.work() for task in component),
                total_duration=sum(float(task.duration) for task in component),
                max_duration=max((float(task.duration) for task in component), default=0.0),
                critical_path=critical_path,
            )
        )

    component_infos.sort(
        key=lambda c: (
            c.estimated_runtime,
            c.total_work,
            c.total_duration,
            len(c.tasks),
            min((task.id for task in c.tasks), default=""),
        ),
        reverse=True,
    )

    accums = [_BatchAccum() for _ in range(count)]

    heap: list[tuple] = [
        accums[i].heap_key(
            width=width,
            workers=workers,
            index=i,
            resource_capacity=resource_capacity,
            node_count=node_count,
        )
        for i in range(count)
    ]
    heapq.heapify(heap)

    for comp_info in component_infos:
        *_, batch_index = heapq.heappop(heap)

        accum = accums[batch_index]
        accum.tasks.extend(comp_info.tasks)
        accum.stats.add_many(comp_info.tasks, critical_path=comp_info.critical_path)

        heapq.heappush(
            heap,
            accum.heap_key(
                width=width,
                workers=workers,
                index=batch_index,
                resource_capacity=resource_capacity,
                node_count=node_count,
            ),
        )

    result: list[ScheduledBatch] = []

    for accum in accums:
        if not accum.tasks:
            continue

        cheap_runtime = cheap_makespan(
            accum.tasks,
            width=width,
            workers=workers,
            critical_path=True,
            validate=False,
            resource_capacity=resource_capacity,
            node_count=node_count,
        )

        simulated_runtime: float | None = None

        if exact_final_estimate:
            simulated_runtime = simulate_makespan(accum.tasks, width=width, workers=workers)
            estimated_runtime = max(cheap_runtime, simulated_runtime)
        else:
            estimated_runtime = cheap_runtime

        result.append(
            ScheduledBatch(
                tasks=accum.tasks,
                estimated_runtime=estimated_runtime,
                metadata={
                    "algorithm": "pack_by_count_atomic_simulated",
                    "layout": "atomic",
                    "width": width,
                    "workers": workers,
                    "resource_capacity": dict(resource_capacity),
                    "node_count": node_count,
                    "cheap_runtime": cheap_runtime,
                    "simulated_runtime": simulated_runtime,
                    "exact_final_estimate": exact_final_estimate,
                },
            )
        )

    return result


@dataclasses.dataclass
class _BatchAccum:
    tasks: list[ScheduleTask] = dataclasses.field(default_factory=list)
    stats: CheapMakespanStats = dataclasses.field(default_factory=CheapMakespanStats)

    def heap_key(
        self,
        *,
        width: int,
        workers: int | None,
        index: int,
        resource_capacity: dict[str, int] | None = None,
        node_count: int | None = None,
    ) -> tuple:
        """Return a stable heap key for choosing the least-loaded batch.

        The key leads with the strictly-additive throughput load -- the maximum
        over the additive capacity bounds (cpu work/width, each resource
        work/capacity, exclusive node_work/node_count).  This term rises every
        time work is added, so it never goes flat, yet it still respects GPU /
        node / resource capacity (unlike a bare ``total_work/width``).  The full
        lower-bound ``estimate`` is the secondary term, so a batch that is
        genuinely makespan-bound is still correctly deprioritised.

        Leading with ``estimate()`` instead would be a ``max(...)`` term
        dominated by ``max_duration`` / ``critical_path``: it stays flat when
        adding parallel-fitting tasks, so a batch seeded with one long task is
        pinned at that duration and left nearly empty while others overfill.
        """
        estimate = self.stats.estimate(
            width=width, workers=workers, resource_capacity=resource_capacity, node_count=node_count
        )
        additive = self._additive_load(
            width=width, resource_capacity=resource_capacity, node_count=node_count
        )
        return (additive, estimate, self.stats.count, self.stats.total_duration, index)

    def _additive_load(
        self,
        *,
        width: int,
        resource_capacity: dict[str, int] | None = None,
        node_count: int | None = None,
    ) -> float:
        """Maximum over strictly-additive capacity bounds (no max_duration term).

        Unlike :meth:`CheapMakespanStats.estimate`, this never includes the flat
        ``max_duration`` or ``critical_path`` terms, so it is strictly monotone
        in the work added to the batch.
        """
        bounds = [self.stats.total_work / float(width)]

        if node_count:
            bounds.append(self.stats.node_work / float(node_count))

        if resource_capacity:
            for rtype, work in self.stats.resource_work.items():
                capacity = int(resource_capacity.get(rtype, 0))
                if capacity > 0:
                    bounds.append(work / float(capacity))

        return max(bounds)


@dataclasses.dataclass(frozen=True)
class _ComponentInfo:
    tasks: list[ScheduleTask]
    estimated_runtime: float
    total_work: float
    total_duration: float
    max_duration: float
    critical_path: float


def _pack_independent_by_count_cheap(
    tasks: Sequence[ScheduleTask],
    *,
    width: int,
    count: int,
    workers: int | None,
    algorithm: str,
    extra_metadata: dict[str, object] | None = None,
    resource_capacity: dict[str, int] | None = None,
    node_count: int | None = None,
    exact_final_estimate: bool = False,
) -> list[ScheduledBatch]:
    """Pack independent tasks into ``count`` batches using heap load balancing."""

    if not tasks:
        return []

    if count <= 0:
        raise ValueError(f"count={count!r} must be > 0")

    count = min(count, len(tasks))

    ordered = sorted(
        tasks,
        key=lambda task: (
            task.scheduling_priority(),
            task.work(),
            float(task.duration),
            int(task.width),
            str(task.id),
        ),
        reverse=True,
    )

    accums = [_BatchAccum() for _ in range(count)]

    heap: list[tuple] = [
        accums[i].heap_key(
            width=width,
            workers=workers,
            index=i,
            resource_capacity=resource_capacity,
            node_count=node_count,
        )
        for i in range(count)
    ]
    heapq.heapify(heap)

    for task in ordered:
        *_, batch_index = heapq.heappop(heap)

        accum = accums[batch_index]
        accum.tasks.append(task)
        accum.stats.add(task)

        heapq.heappush(
            heap,
            accum.heap_key(
                width=width,
                workers=workers,
                index=batch_index,
                resource_capacity=resource_capacity,
                node_count=node_count,
            ),
        )

    result: list[ScheduledBatch] = []

    for accum in accums:
        if not accum.tasks:
            continue

        cheap_runtime = accum.stats.estimate(
            width=width, workers=workers, resource_capacity=resource_capacity, node_count=node_count
        )

        simulated_runtime: float | None = None

        if exact_final_estimate:
            simulated_runtime = simulate_makespan(accum.tasks, width=width, workers=workers)
            estimated_runtime = max(cheap_runtime, simulated_runtime)
        else:
            estimated_runtime = cheap_runtime

        metadata: dict[str, object] = {
            "algorithm": algorithm,
            "width": width,
            "workers": workers,
            "cheap_runtime": cheap_runtime,
            "simulated_runtime": simulated_runtime,
            "exact_final_estimate": exact_final_estimate,
        }

        if extra_metadata:
            metadata.update(extra_metadata)

        result.append(
            ScheduledBatch(
                tasks=accum.tasks, estimated_runtime=estimated_runtime, metadata=metadata
            )
        )

    return result


def _estimate_count_for_height(
    tasks: Sequence[ScheduleTask],
    *,
    width: int,
    height: float,
    workers: int | None,
    resource_capacity: dict[str, int] | None = None,
    node_count: int | None = None,
) -> int:
    if not tasks:
        return 0

    total_work = sum(task.work() for task in tasks)
    total_duration = sum(float(task.duration) for task in tasks)
    max_task_height = max((float(task.duration) for task in tasks), default=0.0)

    # The ideal area term ``total_work / (width * height)`` assumes perfect
    # packing, but two wide tasks cannot share a slot, so it undershoots and the
    # resulting batches overshoot the target height.  Derate the width by the
    # average stranded capacity (roughly half of ``mean_task_width - 1``) to curb
    # overshoot without inflating the count on the common uniform-width case.
    # Mean width is work-weighted (simple mean when all durations are zero).
    if total_duration > 0:
        mean_width = (
            sum(float(task.width) * float(task.duration) for task in tasks) / total_duration
        )
    else:
        mean_width = sum(task.width for task in tasks) / len(tasks)
    effective_width = max(1.0, float(width) - (float(mean_width) - 1.0) / 2.0)

    count = max(1, math.ceil(total_work / (effective_width * float(height))))

    if workers is not None:
        count = max(count, math.ceil(total_duration / (float(workers) * float(height))))

    if resource_capacity is not None:
        resource_work: dict[str, float] = {}

        for task in tasks:
            for rtype, work in task.resource_work().items():
                resource_work[rtype] = resource_work.get(rtype, 0.0) + work

        for rtype, work in resource_work.items():
            capacity = int(resource_capacity.get(rtype, 0))
            if capacity <= 0:
                count = len(tasks)
                break
            count = max(count, math.ceil(work / (float(capacity) * float(height))))

    if node_count is not None:
        node_work = sum(task.exclusive_node_count() * float(task.duration) for task in tasks)
        count = max(count, math.ceil(node_work / (float(node_count) * float(height))))

    # A single over-target task is allowed and must live in one batch.
    if max_task_height > height:
        over_target = sum(1 for task in tasks if float(task.duration) > height)
        count = max(count, over_target)

    return min(max(count, 1), len(tasks))


def _allocate_counts(
    count: int,
    levels: Sequence[Sequence[ScheduleTask]],
    *,
    width: int,
    workers: int | None,
    resource_capacity: dict[str, int] | None = None,
    node_count: int | None = None,
) -> list[int]:
    """Allocate a global count across topological levels.

    Every non-empty level gets at least one batch. Remaining batches are
    distributed by cheap estimated level load.
    """
    nonempty = [list(level) for level in levels if level]

    if not nonempty:
        return []

    if count < len(nonempty):
        raise ValueError(f"count={count} is insufficient for {len(nonempty)} levels")

    capacities = [len(level) for level in nonempty]
    count = min(count, sum(capacities))

    allocations = [1 for _ in nonempty]
    room = [capacity - 1 for capacity in capacities]
    remaining = count - len(nonempty)

    if remaining <= 0:
        return allocations

    weights = [
        cheap_makespan(
            level,
            width=width,
            workers=workers,
            critical_path=False,
            validate=False,
            resource_capacity=resource_capacity,
            node_count=node_count,
        )
        for level in nonempty
    ]

    total_weight = sum(weights)

    if total_weight <= 0.0:
        weights = [float(len(level)) for level in nonempty]
        total_weight = sum(weights)

    if total_weight <= 0.0:
        return allocations

    quotas = [remaining * weight / total_weight for weight in weights]
    additions = [min(room[i], int(math.floor(quotas[i]))) for i in range(len(nonempty))]

    for i, addition in enumerate(additions):
        allocations[i] += addition
        room[i] -= addition
        remaining -= addition

    order = sorted(
        range(len(nonempty)),
        key=lambda i: (quotas[i] - math.floor(quotas[i]), weights[i]),
        reverse=True,
    )

    while remaining > 0:
        made_progress = False

        for i in order:
            if remaining <= 0:
                break

            if room[i] <= 0:
                continue

            allocations[i] += 1
            room[i] -= 1
            remaining -= 1
            made_progress = True

        if not made_progress:
            break

    return allocations


def _topological_levels(tasks: Sequence[ScheduleTask]) -> list[list[ScheduleTask]]:
    """Return topological ready levels for tasks.

    Dependencies outside ``tasks`` are ignored.
    """
    task_by_id = {task.id: task for task in tasks}
    task_ids = set(task_by_id)

    graph: dict[str, list[str]] = {}

    for task in tasks:
        graph[task.id] = [dep_id for dep_id in task.dependencies if dep_id in task_ids]

    sorter = TopologicalSorter(graph)

    try:
        sorter.prepare()
    except CycleError as e:
        raise ValueError("Dependency cycle detected") from e

    levels: list[list[ScheduleTask]] = []

    while sorter.is_active():
        ready_ids = list(sorter.get_ready())
        ready_tasks = [task_by_id[task_id] for task_id in ready_ids]

        ready_tasks.sort(
            key=lambda task: (
                task.scheduling_priority(),
                float(task.duration),
                int(task.width),
                str(task.id),
            ),
            reverse=True,
        )

        levels.append(ready_tasks)
        sorter.done(*ready_ids)

    return levels


def _dependency_components(
    tasks: Sequence[ScheduleTask],
    *,
    width: int,
    workers: int | None,
    resource_capacity: dict[str, int] | None = None,
    node_count: int | None = None,
) -> list[list[ScheduleTask]]:
    """Return undirected dependency-connected components.

    Dependencies outside ``tasks`` are ignored.

    Components are ordered by their cheap makespan under the caller's ``width``,
    ``workers``, ``resource_capacity`` and ``node_count``, so a resource-bound
    component is ranked by its binding resource rather than a CPU-only estimate.
    """
    task_by_id = {task.id: task for task in tasks}
    task_ids = set(task_by_id)

    adjacency: dict[str, set[str]] = {task.id: set() for task in tasks}

    for task in tasks:
        for dep_id in task.dependencies:
            if dep_id not in task_ids:
                continue

            adjacency[task.id].add(dep_id)
            adjacency[dep_id].add(task.id)

    visited: set[str] = set()
    components: list[list[ScheduleTask]] = []

    for task in tasks:
        if task.id in visited:
            continue

        stack = [task.id]
        visited.add(task.id)
        component_ids: list[str] = []

        while stack:
            task_id = stack.pop()
            component_ids.append(task_id)

            for neighbor in sorted(adjacency[task_id]):
                if neighbor in visited:
                    continue

                visited.add(neighbor)
                stack.append(neighbor)

        component = [task_by_id[task_id] for task_id in component_ids]
        component.sort(
            key=lambda t: (t.scheduling_priority(), float(t.duration), int(t.width), str(t.id)),
            reverse=True,
        )
        components.append(component)

    components.sort(
        key=lambda component: (
            cheap_makespan(
                component,
                width=width,
                workers=workers,
                critical_path=True,
                validate=False,
                resource_capacity=resource_capacity,
                node_count=node_count,
            ),
            sum(task.scheduling_priority() for task in component),
            len(component),
            min((task.id for task in component), default=""),
        ),
        reverse=True,
    )

    return components


def _critical_path_lower_bound(tasks: Sequence[ScheduleTask]) -> float:
    """Return internal dependency critical-path duration.

    Dependencies outside ``tasks`` are ignored.
    """
    if not tasks:
        return 0.0

    task_by_id = {task.id: task for task in tasks}
    task_ids = set(task_by_id)

    if len(task_by_id) != len(tasks):
        raise ValueError("task ids must be unique")

    successors: dict[str, list[str]] = {task.id: [] for task in tasks}
    indegree: dict[str, int] = {task.id: 0 for task in tasks}
    earliest_finish: dict[str, float] = {task.id: float(task.duration) for task in tasks}

    for task in tasks:
        for dep_id in task.dependencies:
            if dep_id not in task_ids:
                continue

            successors[dep_id].append(task.id)
            indegree[task.id] += 1

    ready = [task_id for task_id, degree in indegree.items() if degree == 0]
    visited = 0

    while ready:
        task_id = ready.pop()
        visited += 1
        finish_time = earliest_finish[task_id]

        for child_id in successors[task_id]:
            child = task_by_id[child_id]
            candidate_finish = finish_time + float(child.duration)

            if candidate_finish > earliest_finish[child_id]:
                earliest_finish[child_id] = candidate_finish

            indegree[child_id] -= 1

            if indegree[child_id] == 0:
                ready.append(child_id)

    if visited != len(tasks):
        raise ValueError("Dependency cycle detected")

    return max(earliest_finish.values(), default=0.0)


def _assert_acyclic(tasks: Sequence[ScheduleTask]) -> None:
    _critical_path_lower_bound(tasks)


def _validate_tasks(tasks: Sequence[ScheduleTask], *, width: int) -> None:
    if width <= 0:
        raise ValueError(f"width={width!r} must be > 0")

    ids = [task.id for task in tasks]

    if len(set(ids)) != len(ids):
        raise ValueError("task ids must be unique")

    too_wide = [task for task in tasks if task.width > width]

    if too_wide:
        task = max(too_wide, key=lambda t: t.width)
        raise ValueError(
            f"Tasks exceed available width: task {task.id!r} has width {task.width}, "
            f"available width is {width}"
        )


def node_demand_from_request(request: object) -> NodeDemand:
    """Convert a Canary NodeRequest-like object to a NodeDemand.

    The input is expected to have:

        request.resources
        request.exclusive

    where request.resources is a list of dictionaries containing ``type`` and
    ``slots``.
    """
    counts: dict[str, int] = {}

    for item in getattr(request, "resources"):
        rtype = str(item["type"])
        slots = int(item.get("slots", 1))
        if slots <= 0:
            continue
        counts[rtype] = counts.get(rtype, 0) + slots

    resources = tuple(
        ResourceAmount(type=rtype, slots=slots) for rtype, slots in sorted(counts.items())
    )

    return NodeDemand(resources=resources, exclusive=bool(getattr(request, "exclusive", False)))


def _infer_resource_capacity_from_tasks(
    tasks: Sequence[ScheduleTask], *, width: int
) -> dict[str, int]:
    """Infer a conservative resource-capacity vector for cheap estimates.

    This is a transition helper.

    - CPU capacity is always the scalar ``width``.
    - Other resource capacities are inferred as the maximum total request of
      that resource by any single task.

    This avoids assuming infinite GPUs/custom resources while preserving the
    current scalar API.  A future step should replace this with capacities
    derived from the actual ResourcePool or backend node description.
    """
    if width <= 0:
        raise ValueError(f"width={width!r} must be > 0")

    capacity: dict[str, int] = {"cpus": int(width)}

    for task in tasks:
        totals: dict[str, int] = {}

        for demand in task.demands:
            for amount in demand.resources:
                totals[amount.type] = totals.get(amount.type, 0) + amount.slots

        for rtype, slots in totals.items():
            if rtype in ("cpu", "cpus"):
                capacity["cpus"] = max(capacity["cpus"], int(width))
            else:
                capacity[rtype] = max(capacity.get(rtype, 0), int(slots))

    return capacity


def _infer_node_count_from_tasks(tasks: Sequence[ScheduleTask]) -> int:
    """Infer node capacity from the largest task node demand."""
    return max((task.node_count() for task in tasks), default=1)


def _normalize_capacity_inputs(
    tasks: Sequence[ScheduleTask],
    *,
    width: int,
    resource_capacity: dict[str, int] | None,
    node_count: int | None,
) -> tuple[dict[str, int], int]:
    if resource_capacity is None:
        capacity = _infer_resource_capacity_from_tasks(tasks, width=width)
    else:
        capacity = dict(resource_capacity)
        capacity.setdefault("cpus", int(width))

    if node_count is None:
        node_count = _infer_node_count_from_tasks(tasks)

    return capacity, node_count
