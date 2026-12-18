# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Tests for canary_hpc.batching.

The generate_files fixture + generate_jobs() originally wrote .pyt files and
ran them through the full generator/collect pipeline (~0.4s per test, ~7s total
for the 17 tests that used it).  Replaced with make_jobs() which builds Job
objects directly — the same structure (5 families × 4 leaf + 1 aggregate = 25
jobs) without any file I/O or subprocess overhead.
"""

import hashlib
import math
from pathlib import Path

import pytest

from canary_hpc import batching

num_cases = 25
num_base_cases = 5


# ---------------------------------------------------------------------------
# Job factory — no file I/O, no subprocess
# ---------------------------------------------------------------------------


def _job_id(name: str) -> str:
    return hashlib.sha256(name.encode()).hexdigest()


def make_jobs(tmp_path: Path, cpus: int = 1, nodes: int | None = None) -> list:
    """Build 25 Job objects (5 families × 4 leaf + 1 aggregate) directly.

    Structure mirrors the old generate_files/generate_jobs output:
      - 5 families named "a"–"e"
      - each has 4 leaf variants (param=0..3) with 'long' keyword
      - each family has 1 aggregate that depends on all 4 leafs
    Total: 25 jobs (20 leaf + 5 aggregates).
    """
    import _canary.core.execspace
    import _canary.core.job
    import _canary.core.jobspec

    Dependency = _canary.core.job.Dependency
    Job = _canary.core.job.Job
    JobSpec = _canary.core.jobspec.JobSpec
    ExecutionSpace = _canary.core.execspace.ExecutionSpace

    ws = ExecutionSpace(tmp_path, Path("session"))
    lookup: dict[str, Job] = {}  # type: ignore[valid-type]
    jobs: list[Job] = []  # type: ignore[valid-type]

    for family in "abcde":
        leaf_jobs: list[Job] = []  # type: ignore[valid-type]

        for param in range(4):
            name = f"{family}.{family}={param}"
            spec = JobSpec(
                file_root=tmp_path,
                file_path=tmp_path / f"{family}.pyt",
                family=family,
                id=_job_id(name),
                parameters={family: param, "cpus": cpus} | ({"nodes": nodes} if nodes else {}),
                keywords=["long"],
                timeout=300.0,
            )
            job = Job(spec=spec, workspace=ws)
            lookup[job.id] = job
            leaf_jobs.append(job)
            jobs.append(job)

        # Aggregate job that depends on all 4 leafs.
        agg_name = f"{family}.aggregate"
        agg_spec = JobSpec(
            file_root=tmp_path,
            file_path=tmp_path / f"{family}.pyt",
            family=f"{family}_aggregate",
            id=_job_id(agg_name),
            keywords=["long"],
            timeout=30.0,
        )
        deps = [Dependency(job=leaf, when="on_success") for leaf in leaf_jobs]
        agg_job = Job(spec=agg_spec, workspace=ws, dependencies=deps)
        lookup[agg_job.id] = agg_job
        jobs.append(agg_job)

    return jobs


def batching_spec(
    *,
    layout: str = "flat",
    nodes: str = "any",
    count: int | None = None,
    duration: float | None = None,
) -> batching.BatchingSpec:
    return batching.BatchingSpec.with_defaults(
        layout=layout,  # type: ignore[arg-type]
        nodes=nodes,  # type: ignore[arg-type]
        count=count,
        duration=duration,
    )


def test_with_defaults_count_implies_nodes_any() -> None:
    # When count is given without an explicit nodes value, nodes defaults to
    # "any" so the count is honoured as a global budget across mixed node counts.
    spec = batching.BatchingSpec.with_defaults(count=4)
    assert spec.node_policy == "any"
    assert spec.count == 4


def test_with_defaults_duration_implies_nodes_same() -> None:
    # When a duration target is given without an explicit nodes value, nodes
    # defaults to "same" (allocations sized exactly to their jobs).
    spec = batching.BatchingSpec.with_defaults(duration=1800.0)
    assert spec.node_policy == "same"


def test_with_defaults_explicit_nodes_same_with_count_respected() -> None:
    # An explicit nodes=same overrides the count-implies-any default.
    spec = batching.BatchingSpec.with_defaults(count=4, nodes="same")
    assert spec.node_policy == "same"
    assert spec.count == 4


def test_with_defaults_no_args_duration_nodes_same() -> None:
    # Default with no args: duration target, nodes=same.
    spec = batching.BatchingSpec.with_defaults()
    assert spec.node_policy == "same"
    assert spec.duration is not None


def test_batch_n(tmp_path):
    jobs = make_jobs(tmp_path)

    spec = batching_spec(layout="flat", nodes="any", count=5)
    batches = batching.batch_jobs(jobs=jobs, width=64, spec=spec)

    assert len(batches) <= 5
    assert sum(len(batch) for batch in batches) == num_cases
    assert all(hasattr(batch, "estimated_runtime") for batch in batches)

    spec = batching_spec(layout="flat", nodes="any", count=batching.MAX_COUNT)
    batches = batching.batch_jobs(jobs=jobs, width=64, spec=spec)

    assert len(batches) == num_cases
    assert sum(len(batch) for batch in batches) == num_cases


def test_batch_t(tmp_path):
    jobs = make_jobs(tmp_path)

    spec = batching_spec(layout="flat", nodes="any", duration=15 * 60)
    batches = batching.batch_jobs(jobs=jobs, width=64, spec=spec)

    assert sum(len(batch) for batch in batches) == num_cases
    assert all(batch.estimated_runtime <= 15 * 60 for batch in batches)

    spec = batching_spec(layout="flat", nodes="same", duration=15 * 60)
    batches = batching.batch_jobs(jobs=jobs, width=64, spec=spec)

    assert sum(len(batch) for batch in batches) == num_cases
    assert all(hasattr(batch, "estimated_runtime") for batch in batches)


def test_batching_packs_on_runtime_estimate(tmp_path, monkeypatch):
    """Packing durations and the stored bounds follow canary_hpc.estimate, not raw timeouts."""
    import _canary.history as his
    from _canary.util.schedulepack import simulate_makespan

    jobs = make_jobs(tmp_path)
    seen: list[str] = []

    def fake_estimate(job, store=None):
        seen.append(job.id)
        return 0.1 * float(job.timeout)

    monkeypatch.setattr(batching, "estimate_runtime", fake_estimate)
    spec = batching_spec(layout="atomic", nodes="any", count=1)
    (batch,) = batching.batch_jobs(jobs=jobs, width=64, spec=spec)

    assert set(seen) == {job.id for job in jobs}
    # 20 leafs at 30 s on 64 cpus, then 5 aggregates at 3 s: never the 300 s timeout.
    assert batch.estimated_runtime is not None and batch.estimated_runtime < 300.0
    assert batch.runtime_upper_bound is not None
    assert batch.runtime_upper_bound >= batch.estimated_runtime
    # runtime_upper_bound must never be below the exact simulated makespan;
    # batch_jobs takes max(bound, simulate_makespan).  Rebuild the tasks the
    # same way batch_jobs does so the simulation sees the same inputs.

    lookup = {job.id: job for job in batch.jobs}
    scale = max([job.timeout for job in batch.jobs])
    store = his.HistoryStore(None)
    sim_tasks = [
        batching._schedule_task_from_job(
            job,
            lookup,
            width=64,
            duration=his.COLD_RUNTIME_FRACTION * job.timeout,
            scale=scale,
            store=store,
        )
        for job in batch.jobs
    ]
    assert batch.runtime_upper_bound >= simulate_makespan(sim_tasks, width=64) - 1e-6
    assert batch.schedule_metadata["runtime_upper_bound"] == batch.runtime_upper_bound
    assert his.COLD_RUNTIME_FRACTION > 0.1


def test_batching_cold_jobs_use_cold_fraction_of_timeout(tmp_path):
    """With no timing history, every job is packed at cold_fraction * timeout."""
    import _canary.history as his

    jobs = make_jobs(tmp_path)
    spec = batching_spec(layout="flat", nodes="any", count=len(jobs))
    batches = batching.batch_jobs(jobs=jobs, width=64, spec=spec)

    fraction = his.COLD_RUNTIME_FRACTION
    for batch in batches:
        (job,) = batch.jobs
        assert batch.estimated_runtime == pytest.approx(math.ceil(fraction * job.timeout))


def test_exclusive_jobs_occupy_full_batch_width(tmp_path):
    import _canary.history as his

    jobs = make_jobs(tmp_path)
    leaf = jobs[0]
    leaf.spec.exclusive = True
    assert batching._job_batch_width(leaf, width=64) == 64
    assert batching._job_batch_width(jobs[1], width=64) == 1

    lookup = {job.id: job for job in jobs}
    scale = max([job.timeout for job in jobs])
    store = his.HistoryStore(None)
    task = batching._schedule_task_from_job(
        leaf,
        lookup,
        width=64,
        duration=his.COLD_RUNTIME_FRACTION * leaf.timeout,
        scale=scale,
        store=store,
    )
    assert task.width == 64


def test_partition_jobs_flat_nodes_any(tmp_path):
    jobs = make_jobs(tmp_path)

    partitions = batching.partition_jobs(jobs=jobs, layout="flat", nodes="any", cpus_per_node=64)

    assert partitions
    assert sum(len(partition.jobs) for partition in partitions) == num_cases
    assert all(partition.width == partition.node_count * 64 for partition in partitions)
    assert all(partition.key.startswith("layout=flat,nodes=any") for partition in partitions)


@pytest.mark.parametrize("layout, nodes", [("flat", "any"), ("flat", "same"), ("atomic", "any")])
def test_partition_jobs_ignores_dependencies_outside_the_batch(tmp_path, layout, nodes):
    """A rerun batches a failed aggregate whose (passed) upstreams are not rerun."""
    aggregates = [job for job in make_jobs(tmp_path) if job.dependencies]
    assert aggregates and all(
        dep.job not in aggregates for j in aggregates for dep in j.dependencies
    )

    partitions = batching.partition_jobs(
        jobs=aggregates, layout=layout, nodes=nodes, cpus_per_node=64
    )

    assert sorted(j.id for p in partitions for j in p.jobs) == sorted(j.id for j in aggregates)


def test_partition_jobs_flat_nodes_same(tmp_path):
    jobs = make_jobs(tmp_path)

    partitions = batching.partition_jobs(jobs=jobs, layout="flat", nodes="same", cpus_per_node=64)

    assert partitions
    assert sum(len(partition.jobs) for partition in partitions) == num_cases
    assert all(partition.width == partition.node_count * 64 for partition in partitions)
    assert all(partition.key.startswith("layout=flat,nodes=same") for partition in partitions)

    for partition in partitions:
        node_counts = {max(1, len(job.required_resources())) for job in partition.jobs}
        assert node_counts == {partition.node_count}


def test_partition_jobs_atomic_requires_nodes_any(tmp_path):
    jobs = make_jobs(tmp_path)

    with pytest.raises(ValueError, match="layout=atomic requires nodes=any"):
        batching.partition_jobs(jobs=jobs, layout="atomic", nodes="same", cpus_per_node=64)


def test_partition_jobs_atomic_nodes_any_single_partition(tmp_path):
    jobs = make_jobs(tmp_path)

    partitions = batching.partition_jobs(jobs=jobs, layout="atomic", nodes="any", cpus_per_node=64)

    assert len(partitions) == 1
    assert len(partitions[0].jobs) == num_cases
    assert partitions[0].width == partitions[0].node_count * 64


def test_allocate_partition_counts_none(tmp_path):
    jobs = make_jobs(tmp_path)
    partitions = batching.partition_jobs(jobs=jobs, layout="flat", nodes="any", cpus_per_node=64)

    counts = batching.allocate_partition_counts(None, partitions)

    assert counts == [None for _ in partitions]


def test_allocate_partition_counts_max(tmp_path):
    jobs = make_jobs(tmp_path)
    partitions = batching.partition_jobs(jobs=jobs, layout="flat", nodes="any", cpus_per_node=64)

    counts = batching.allocate_partition_counts(batching.MAX_COUNT, partitions)

    assert counts == [batching.MAX_COUNT for _ in partitions]


def test_allocate_partition_counts_integer(tmp_path):
    jobs = make_jobs(tmp_path)
    partitions = batching.partition_jobs(jobs=jobs, layout="flat", nodes="any", cpus_per_node=64)

    count = len(partitions) + 3
    counts = batching.allocate_partition_counts(count, partitions)

    assert len(counts) == len(partitions)
    assert all(isinstance(c, int) for c in counts)
    assert sum(c for c in counts if isinstance(c, int)) <= count
    assert all(c >= 1 for c in counts if isinstance(c, int))


def test_allocate_partition_counts_insufficient(tmp_path):
    jobs = make_jobs(tmp_path)
    partitions = batching.partition_jobs(jobs=jobs, layout="flat", nodes="any", cpus_per_node=64)

    if len(partitions) <= 1:
        pytest.skip("Need more than one partition to test insufficient count")

    with pytest.raises(ValueError, match="insufficient"):
        batching.allocate_partition_counts(len(partitions) - 1, partitions)


def test_set_batch_dependencies_global(tmp_path):
    jobs = make_jobs(tmp_path)

    partitions = batching.partition_jobs(jobs=jobs, layout="flat", nodes="any", cpus_per_node=64)
    counts = batching.allocate_partition_counts(None, partitions)

    specs = []
    for partition, count in zip(partitions, counts):
        if count is None:
            spec = batching_spec(layout="flat", nodes="any", duration=15 * 60)
        else:
            spec = batching_spec(layout="flat", nodes="any", count=count)

        specs.extend(batching.batch_jobs(jobs=partition.jobs, width=partition.width, spec=spec))

    batching.set_batch_dependencies(specs)

    assert sum(len(spec.jobs) for spec in specs) == num_cases

    # Ensure all dependency references point to known specs.
    spec_ids = {spec.id for spec in specs}
    for spec in specs:
        for dep in spec.dependencies:
            assert dep.id in spec_ids


def test_partition_jobs_uses_resources_per_node_for_capacity(tmp_path):
    jobs = make_jobs(tmp_path)

    partitions = batching.partition_jobs(
        jobs=jobs,
        layout="flat",
        nodes="any",
        cpus_per_node=64,
        resources_per_node={"cpus": 64, "gpus": 4},
    )

    assert partitions
    for partition in partitions:
        assert partition.resource_capacity["cpus"] == partition.width
        assert partition.resource_capacity["gpus"] == 4 * partition.node_count


def test_batch_jobs_exact_final_estimate_metadata(tmp_path):
    jobs = make_jobs(tmp_path)

    spec = batching_spec(layout="flat", nodes="any", count=2)
    batches = batching.batch_jobs(
        jobs=jobs, width=64, workers=None, spec=spec, exact_final_estimate=True
    )

    assert batches
    assert all(batch.schedule_metadata["exact_final_estimate"] is True for batch in batches)
    assert all(batch.schedule_metadata["simulated_runtime"] is not None for batch in batches)


def test_batch_jobs_preserves_schedule_metadata(tmp_path):
    jobs = make_jobs(tmp_path)

    spec = batching_spec(layout="flat", nodes="any", count=2)
    batches = batching.batch_jobs(
        jobs=jobs,
        width=64,
        workers=2,
        spec=spec,
        resource_capacity={"cpus": 64, "gpus": 4},
        node_count=1,
        exact_final_estimate=False,
    )

    assert batches

    for batch in batches:
        metadata = batch.schedule_metadata

        assert metadata["estimated_runtime"] == batch.estimated_runtime
        assert metadata["width"] == 64
        assert metadata["workers"] == 2
        assert metadata["resource_capacity"] == {"cpus": 64, "gpus": 4}
        assert metadata["node_count"] == 1
        assert metadata["exact_final_estimate"] is False
        assert "cheap_runtime" in metadata
        assert "simulated_runtime" in metadata


def test_batch_jobs_places_every_job_once(tmp_path):
    """batch_jobs uses the additive balance key (the only key): every job is
    placed exactly once and the result is non-empty."""
    jobs = make_jobs(tmp_path)
    spec = batching_spec(layout="flat", nodes="any", count=4)

    batches = batching.batch_jobs(jobs=jobs, width=64, workers=None, spec=spec)
    assert batches
    placed = sorted(j.id for b in batches for j in b.jobs)
    assert placed == sorted(j.id for j in jobs)


class _FakePartition:
    def __init__(self, njobs: int, weight: float, node_count: int = 1) -> None:
        self.jobs = list(range(njobs))
        self.weight = weight
        self.node_count = node_count


def test_allocate_partition_counts_balances_dominant_partition() -> None:
    # A large independent partition alongside several tiny (e.g. aggregate)
    # partitions must not be starved: the dominant partition should receive the
    # bulk of the count budget rather than losing batches to per-partition
    # minimums.  Regression test for the lopsided allocation that produced a
    # single enormous batch alongside many single-job batches.
    dominant = _FakePartition(5000, 5000 * 300.0 / 48)
    aggregates = [_FakePartition(2, 2 * 5.0 / 48) for _ in range(14)]
    partitions = [dominant, *aggregates]

    counts = batching.allocate_partition_counts(30, partitions)  # type: ignore[arg-type]

    assert sum(c for c in counts if c is not None) == 30
    # Every tiny aggregate partition keeps a home (min 1)...
    assert all(c >= 1 for c in counts if c is not None)
    # ...but the dominant partition claims the remaining budget.
    assert counts[0] == 30 - len(aggregates)
    assert all(c == 1 for c in counts[1:] if c is not None)


def test_allocate_partition_counts_proportional_across_large_partitions() -> None:
    partitions = [
        _FakePartition(2000, 2000 * 300.0 / 48),
        _FakePartition(1000, 1000 * 300.0 / 48),
        _FakePartition(500, 500 * 300.0 / 48),
    ]

    counts = batching.allocate_partition_counts(28, partitions)  # type: ignore[arg-type]

    assert sum(c for c in counts if c is not None) == 28
    # Allocation should be roughly proportional to load (2:1:0.5).
    assert counts[0] > counts[1] > counts[2]  # type: ignore[operator]
    assert counts == [16, 8, 4]


def test_allocate_partition_counts_equal_partitions_are_balanced() -> None:
    partitions = [_FakePartition(100, 100.0) for _ in range(7)]

    counts = batching.allocate_partition_counts(30, partitions)  # type: ignore[arg-type]

    assert sum(c for c in counts if c is not None) == 30
    # Equal partitions should differ by at most one batch.
    assert max(c for c in counts if c is not None) - min(c for c in counts if c is not None) <= 1


def test_gpu_bound_batch_upper_bound_accounts_for_gpus(tmp_path, monkeypatch):
    """8 x 60 s one-GPU jobs on a 1-GPU node serialize: the bound must cover 480 s."""
    import _canary.core.execspace
    import _canary.core.job
    import _canary.core.jobspec

    monkeypatch.setattr(batching, "estimate_runtime", lambda job, store=None: 60.0)
    ws = _canary.core.execspace.ExecutionSpace(tmp_path, Path("session"))
    jobs = []
    for i in range(8):
        spec = _canary.core.jobspec.JobSpec(
            file_root=tmp_path,
            file_path=tmp_path / "g.pyt",
            family="g",
            id=_job_id(f"g.{i}"),
            parameters={"i": i, "cpus": 1, "gpus": 1},
            timeout=600.0,
        )
        jobs.append(_canary.core.job.Job(spec=spec, workspace=ws))
    spec = batching_spec(layout="flat", nodes="any", count=1)
    (batch,) = batching.batch_jobs(
        jobs=jobs, width=16, spec=spec, resource_capacity={"cpus": 16, "gpus": 1}, node_count=1
    )
    assert batch.runtime_upper_bound is not None
    assert batch.runtime_upper_bound >= 480.0  # previously 90 s


def test_multi_node_batch_upper_bound_covers_per_node_placement(tmp_path, monkeypatch):
    """40 x 10 s 2-CPU jobs on 4 x 3 CPUs run one per node, so they need 100 s.

    Pooling the 12 CPUs would fit six at once, for an 83 s bound."""
    import _canary.core.execspace
    import _canary.core.job
    import _canary.core.jobspec

    monkeypatch.setattr(batching, "estimate_runtime", lambda job, store=None: 10.0)
    ws = _canary.core.execspace.ExecutionSpace(tmp_path, Path("session"))
    jobs = []
    for i in range(40):
        spec = _canary.core.jobspec.JobSpec(
            file_root=tmp_path,
            file_path=tmp_path / "c.pyt",
            family="c",
            id=_job_id(f"c.{i}"),
            parameters={"i": i, "cpus": 2},
            timeout=600.0,
        )
        jobs.append(_canary.core.job.Job(spec=spec, workspace=ws))
    spec = batching_spec(layout="flat", nodes="any", count=1)
    (batch,) = batching.batch_jobs(
        jobs=jobs, width=12, spec=spec, resource_capacity={"cpus": 12}, node_count=4
    )
    assert batch.runtime_upper_bound is not None
    assert batch.runtime_upper_bound >= 100.0
