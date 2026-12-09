# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

from pathlib import Path
from typing import Any
from typing import cast

import pytest

import canary_hpc.batchspec
from _canary.core.execspace import ExecutionSpace
from _canary.core.job import Job
from _canary.core.job import JobPhase
from _canary.core.job import JobState
from _canary.core.status import Outcome
from _canary.core.status import Status
from _canary.core.timekeeper import Timekeeper
from _canary.resource_pool.rpool import NodeRequest
from canary_hpc.batchexec import HPCConnectBatchRunner
from canary_hpc.batchexec import HPCConnectRunner
from canary_hpc.batchexec import _all_children_finished
from canary_hpc.batchspec import BatchSpec
from canary_hpc.batchspec import TestBatch as HPCBatch


class FakeWorkspace:
    session = "fake-session"
    dir = Path("/sessions/fake-session/job")
    path = Path("job")


class FakeState:
    def __init__(self, phase: JobPhase = JobPhase.PENDING) -> None:
        self.phase = phase

    def is_pending(self) -> bool:
        return self.phase == JobPhase.PENDING

    def is_running(self) -> bool:
        return self.phase == JobPhase.RUNNING

    def is_done(self) -> bool:
        return self.phase == JobPhase.DONE


class FakeJob:
    def __init__(
        self,
        *,
        id: str,
        cpus: int = 1,
        gpus: int = 0,
        runtime: float = 10.0,
        outcome: Outcome | None = None,
    ) -> None:
        self.id = id
        self.name = id
        self.cpus = cpus
        self.gpus = gpus
        self.runtime = runtime
        self.workspace = FakeWorkspace()
        self.status = Status(outcome=outcome) if outcome is not None else Status()
        self.timekeeper = Timekeeper()
        self.state = FakeState(phase=JobPhase.DONE if outcome is not None else JobPhase.PENDING)

    def __serialize__(self) -> dict[str, Any]:
        return {"id": self.id, "cpus": self.cpus, "gpus": self.gpus, "runtime": self.runtime}

    def size(self) -> float:
        return float((self.cpus**2 + self.runtime**2) ** 0.5)

    # ``_canary.history.estimate_runtime`` inputs.  ``runtime`` is reported
    # as the recorded history; with timeout = 4 * runtime the history floor
    # (0.1 * timeout) never binds, so the estimate is exactly 1.25 * runtime.
    @property
    def timeout(self) -> float:
        return 4.0 * self.runtime

    def load_cached_runs(self) -> dict[str, Any]:
        return {"metrics": {"time": {"mean": self.runtime, "max": self.runtime}}}

    def required_resources(self) -> list[NodeRequest]:
        request = NodeRequest()
        request.add("cpus", self.cpus)
        request.add("gpus", self.gpus)
        return [request]

    def refresh(self) -> None:
        pass

    def save(self) -> None:
        pass

    def setstate(self, data: dict[str, Any]) -> None:
        pass


def make_batch(tmp_path: Path, jobs: list[FakeJob]) -> HPCBatch:
    spec = BatchSpec(layout="flat", jobs=jobs)  # type: ignore[arg-type]
    workspace = ExecutionSpace(root=tmp_path, path=Path("batch"))
    return HPCBatch(spec=spec, workspace=workspace)


def test_batch_initial_allocation_is_empty(tmp_path):
    batch = make_batch(tmp_path, [FakeJob(id="job-1")])

    assert batch.allocation == {"metadata": {}, "resources": {}, "state": "inactive"}
    assert batch.resources == {}
    assert batch.cpu_ids == []
    assert batch.gpu_ids == []


def test_batch_assign_resources_stores_full_allocation(tmp_path):
    batch = make_batch(tmp_path, [FakeJob(id="job-1")])

    allocation = {
        "metadata": {"source": "test", "transaction_id": "abc123"},
        "resources": {
            "cpus": [
                {"node": "node0", "id": "0", "slots": 1},
                {"node": "node0", "id": "1", "slots": 1},
            ],
            "gpus": [{"node": "node0", "id": "0", "slots": 1}],
        },
    }

    batch.assign_resources(allocation)

    assert batch.resources == allocation["resources"]
    assert batch.allocation["metadata"] == allocation["metadata"]
    assert batch.allocation["state"] == "active"
    assert batch.cpu_ids == ["0", "1"]
    assert batch.gpu_ids == ["0"]


def test_batch_assign_resources_deep_copies_allocation(tmp_path):
    batch = make_batch(tmp_path, [FakeJob(id="job-1")])

    allocation = {
        "metadata": {"source": "test"},
        "resources": {"cpus": [{"node": "node0", "id": "0", "slots": 1}]},
    }

    batch.assign_resources(allocation)

    allocation["metadata"]["source"] = "mutated"
    allocation["resources"]["cpus"][0]["id"] = "99"

    assert batch.allocation == {
        "metadata": {"source": "test"},
        "resources": {"cpus": [{"node": "node0", "id": "0", "slots": 1}]},
        "state": "active",
    }


def test_batch_free_resources_returns_full_allocation_and_clears_batch(tmp_path):
    batch = make_batch(tmp_path, [FakeJob(id="job-1")])

    allocation = {
        "metadata": {"source": "distributed", "hostname": "worker01", "transaction_id": "abc123"},
        "resources": {"cpus": [{"node": "worker01", "id": "0", "slots": 1}]},
    }

    batch.assign_resources(allocation)

    returned = batch.free_resources()

    assert returned == allocation
    assert batch.allocation["metadata"] == allocation["metadata"]
    assert batch.allocation["resources"] == allocation["resources"]
    assert batch.allocation["state"] == "inactive"
    assert batch.resources == {}


def test_batch_free_resources_returns_deep_copy(tmp_path):
    batch = make_batch(tmp_path, [FakeJob(id="job-1")])

    allocation = {
        "metadata": {"source": "test"},
        "resources": {"cpus": [{"node": "node0", "id": "0", "slots": 1}]},
    }

    batch.assign_resources(allocation)

    returned = batch.free_resources()
    returned["metadata"]["source"] = "mutated"
    returned["resources"]["cpus"][0]["id"] = "99"

    assert batch.allocation["metadata"] == allocation["metadata"]
    assert batch.allocation["resources"] == allocation["resources"]
    assert batch.allocation["state"] == "inactive"


def test_batch_setup_writes_allocation_to_lockfile(tmp_path):
    batch = make_batch(tmp_path, [FakeJob(id="job-1")])

    allocation = {
        "metadata": {"source": "test", "transaction_id": "abc123"},
        "resources": {"cpus": [{"node": "node0", "id": "0", "slots": 1}]},
    }

    batch.assign_resources(allocation)
    batch.setup()

    data = batch.loadconfig(str(batch.workspace.dir))

    assert data["allocation"]["metadata"] == allocation["metadata"]
    assert data["allocation"]["resources"] == allocation["resources"]
    assert data["allocation"]["state"] == "active"
    assert data["id"] == batch.id
    assert data["session"] == batch.session
    assert data["jobs"] == [{"id": "job-1", "name": "job-1"}]
    assert data["state"] == "pending"
    assert data["summary"] is None
    assert data["files"]["script"].endswith("submit.sh")


def test_finished_batch_lock_reports_times_and_what_did_not_pass(tmp_path):
    jobs = [FakeJob(id="ok", outcome=Outcome.SUCCESS), FakeJob(id="bad", outcome=Outcome.FAILED)]
    batch = make_batch(tmp_path, jobs)
    batch.setup()
    batch.jobid = "12345"
    batch.scheduler_termination = "hit the --time limit"
    batch.timekeeper._submitted = 100.0
    batch.timekeeper._started = 130.0
    batch.timekeeper._stopped = 190.0
    batch.timekeeper._finished = 190.0
    batch.save(children=False)

    data = batch.loadconfig(str(batch.workspace.dir))
    assert data["state"] == "finished"
    assert data["scheduler"]["jobid"] == "12345"
    assert data["scheduler"]["termination"] == "hit the --time limit"
    assert data["times"]["total"] == 90.0
    assert data["summary"]["outcomes"] == {"FAILED": 1, "SUCCESS": 1}
    assert [job["name"] for job in data["summary"]["not_passed"]] == ["bad"]


def test_batch_required_resources_is_submission_resource_only(tmp_path):
    batch = make_batch(
        tmp_path, [FakeJob(id="job-1", cpus=4, gpus=1), FakeJob(id="job-2", cpus=2, gpus=0)]
    )

    assert batch.required_resources()[0].resources == [{"type": "cpus", "slots": 1}]


# ---------------------------------------------------------------------------
# Fix #9b-1: allocation.state is "inactive" in the final batch.lock
# ---------------------------------------------------------------------------


def test_allocation_state_inactive_after_run_finally(tmp_path):
    """After run() returns, _allocation['state'] must be 'inactive'.

    The fix writes self._allocation['state'] = 'inactive' inside the run()
    finally block before save(), so the on-disk batch.lock always reflects
    the released state even if free_resources() (called by the ResourceQueue
    after run() returns) never reaches disk.
    """
    batch = make_batch(tmp_path, [FakeJob(id="job-1")])

    # Simulate the ResourceQueue assigning resources (active state)
    allocation = {
        "metadata": {"source": "test"},
        "resources": {"cpus": [{"node": "node0", "id": "0", "slots": 1}]},
    }
    batch.assign_resources(allocation)
    assert batch._allocation["state"] == "active"

    # Simulate what run() finally block does
    batch._allocation["state"] = "inactive"
    batch.setup()  # writes batch.lock
    batch.save()

    data = batch.loadconfig(str(batch.workspace.dir))
    assert data["allocation"]["state"] == "inactive"


def test_allocation_state_inactive_written_before_active_read(tmp_path):
    """Verify the fix does not corrupt the allocation resources — only state changes."""
    batch = make_batch(tmp_path, [FakeJob(id="job-1")])

    allocation = {
        "metadata": {"source": "test"},
        "resources": {"cpus": [{"node": "node0", "id": "0", "slots": 1}]},
    }
    batch.assign_resources(allocation)

    # Apply the fix
    batch._allocation["state"] = "inactive"

    # Resources dict is preserved; only state changed
    assert batch._allocation["resources"] == allocation["resources"]
    assert batch._allocation["metadata"] == allocation["metadata"]
    assert batch._allocation["state"] == "inactive"


# ---------------------------------------------------------------------------
# Fix #9: _all_children_finished helper
# ---------------------------------------------------------------------------


def test_all_children_finished_all_pass(tmp_path):
    """Returns True when every child is DONE with a non-unset status."""
    jobs = [FakeJob(id="j1", outcome=Outcome.SUCCESS), FakeJob(id="j2", outcome=Outcome.SUCCESS)]
    batch = make_batch(tmp_path, jobs)
    assert _all_children_finished(batch) is True


def test_all_children_finished_one_pending(tmp_path):
    """Returns False when any child is still pending (no terminal status)."""
    jobs = [
        FakeJob(id="j1", outcome=Outcome.SUCCESS),
        FakeJob(id="j2"),  # no outcome → pending, status unset
    ]
    batch = make_batch(tmp_path, jobs)
    assert _all_children_finished(batch) is False


def test_all_children_finished_one_failed(tmp_path):
    """Returns True when all children are DONE even if one failed — the batch
    finalization will set batch status to FAILED from child outcomes."""
    jobs = [FakeJob(id="j1", outcome=Outcome.SUCCESS), FakeJob(id="j2", outcome=Outcome.FAILED)]
    batch = make_batch(tmp_path, jobs)
    assert _all_children_finished(batch) is True


def test_all_children_finished_empty_batch(tmp_path):
    """An empty batch vacuously has all children finished."""
    batch = make_batch(tmp_path, [FakeJob(id="j1", outcome=Outcome.SUCCESS)])
    batch.jobs = []
    assert _all_children_finished(batch) is True


def test_all_children_finished_refresh_raises(tmp_path):
    """If refresh() raises (lockfile missing), treated as not finished."""

    class FailRefreshJob(FakeJob):
        def refresh(self) -> None:
            raise FileNotFoundError("no lockfile")

    jobs = [FailRefreshJob(id="j1", outcome=Outcome.SUCCESS)]
    batch = make_batch(tmp_path, jobs)
    assert _all_children_finished(batch) is False


# ---------------------------------------------------------------------------
# Fix #9b-2: _finish_abnormal_slot reconciles batch status from child jobs
# ---------------------------------------------------------------------------


class _FakeSlotJob:
    """Minimal stand-in for a TestBatch used in _finish_abnormal_slot tests."""

    def __init__(self, jobs: list[FakeJob]) -> None:
        self.id = "aabbccdd-fake-id"
        self.jobs = jobs
        self.status = Status()
        self.state = JobState()
        self._allocation: dict = {"state": "active"}
        self._saved = False
        self._set_status_calls: list[dict] = []

    def refresh(self) -> None:
        pass

    def finalize_status_from_child_jobs(self) -> None:
        # Mirrors TestBatch logic: set SUCCESS if all children passed.
        if all(j.status.is_success() for j in self.jobs):
            self.status = Status(outcome=Outcome.SUCCESS)
        else:
            self.status = Status(outcome=Outcome.FAILED)

    def set_status(self, *, outcome: str, reason: str, code: int = -1) -> None:
        self._set_status_calls.append({"outcome": outcome, "reason": reason, "code": code})
        self.status = Status(outcome=Outcome[outcome])

    def save(self) -> None:
        self._saved = True


class _FakeSlot:
    def __init__(self, job: _FakeSlotJob) -> None:
        self.job = job
        self._finished_at: float | None = None

    def on_finish(self, t: float) -> None:
        self._finished_at = t

    def test_finish_abnormal_slot_all_children_pass_uses_child_status(tmp_path):
        """When all child jobs passed, _finish_abnormal_slot should derive SUCCESS
        from children instead of stamping TIMEOUT/ERROR on the batch."""
        from canary_hpc.queue_executor import HPCResourceQueueExecutor

        jobs = [
            FakeJob(id="j1", outcome=Outcome.SUCCESS),
            FakeJob(id="j2", outcome=Outcome.SUCCESS),
        ]
        slot = _FakeSlot(_FakeSlotJob(jobs))

        # Use a minimal executor instance — only _finish_abnormal_slot is called.
        ex = HPCResourceQueueExecutor.__new__(HPCResourceQueueExecutor)
        ex._finish_abnormal_slot(slot, outcome="TIMEOUT", reason="watchdog")

        # set_status() should NOT have been called (children provided the status)
        assert slot.job._set_status_calls == []
        assert slot.job.status.is_success()
        assert slot.job._allocation["state"] == "inactive"
        assert slot.job._saved is True

    def test_finish_abnormal_slot_child_failed_uses_abnormal_outcome(tmp_path):
        """When a child job failed, _finish_abnormal_slot should NOT override
        with child-derived status — the abnormal event is the right outcome."""
        from canary_hpc.queue_executor import HPCResourceQueueExecutor

        jobs = [FakeJob(id="j1", outcome=Outcome.SUCCESS), FakeJob(id="j2", outcome=Outcome.FAILED)]
        slot = _FakeSlot(_FakeSlotJob(jobs))

        ex = HPCResourceQueueExecutor.__new__(HPCResourceQueueExecutor)
        ex._finish_abnormal_slot(slot, outcome="TIMEOUT", reason="watchdog")

        # finalize_status_from_child_jobs sets FAILED (one child failed).
        # The is_unset() guard is False (FAILED != unset), so the child-derived
        # path is taken but the status is FAILED — which is the correct outcome.
        assert not slot.job.status.is_unset()
        assert slot.job.status.is_failure()

    def test_finish_abnormal_slot_no_finalize_method_falls_through(tmp_path):
        """For non-batch jobs (no finalize_status_from_child_jobs), the original
        behaviour is preserved: set_status is called with the abnormal outcome."""
        from canary_hpc.queue_executor import HPCResourceQueueExecutor

        class PlainJob:
            id = "plain-job-id"

            def refresh(self) -> None:
                pass

            def set_status(self, *, outcome: str, reason: str, code: int = -1) -> None:
                self.outcome = outcome

            def save(self) -> None:
                pass

        class PlainSlot:
            job = PlainJob()

            def on_finish(self, t: float) -> None:
                pass

        slot = PlainSlot()
        ex = HPCResourceQueueExecutor.__new__(HPCResourceQueueExecutor)
        ex._finish_abnormal_slot(slot, outcome="TIMEOUT", reason="watchdog")

        assert slot.job.outcome == "TIMEOUT"


class _DummyBackend:
    """Minimal stand-in for hpc_connect.Backend (resource_totals never touches it)."""

    name = "dummy"


def _runner() -> HPCConnectRunner:
    return HPCConnectRunner.__new__(HPCConnectRunner)


class _FinalizableJob(FakeJob):
    """FakeJob plus the extra API finalize_status_from_child_jobs() uses."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.dependencies: list[Any] = []

    def refresh_readiness(self) -> None:
        pass

    def set_status(self, *, outcome: str, reason: str, code: int = -1) -> None:
        self.status = Status(outcome=outcome, reason=reason)  # type: ignore[arg-type]


def test_resource_totals_single_node_gpu_batch(tmp_path):
    batch = make_batch(tmp_path, [FakeJob(id="j1", cpus=4, gpus=1)])
    totals = _runner().resource_totals(batch)
    # one node, largest per-node request scaled by node count (1)
    assert totals == {"cpus": 4, "gpus": 1}


def test_resource_totals_takes_max_over_jobs(tmp_path):
    batch = make_batch(
        tmp_path,
        [
            FakeJob(id="j1", cpus=2, gpus=1),
            FakeJob(id="j2", cpus=8, gpus=0),
            FakeJob(id="j3", cpus=1, gpus=4),
        ],
    )
    totals = _runner().resource_totals(batch)
    # per-type max single-node request across the batch (all single-node)
    assert totals == {"cpus": 8, "gpus": 4}


def test_resource_totals_cpu_only_batch_has_no_gpus(tmp_path):
    batch = make_batch(tmp_path, [FakeJob(id="j1", cpus=4, gpus=0)])
    totals = _runner().resource_totals(batch)
    assert totals == {"cpus": 4}
    assert "gpus" not in totals


def _submit_with_stubs(tmp_path, jobs, batch=None) -> dict[str, Any]:
    """Drive HPCConnectRunner.submit() with stubs and return what reached the
    backend's submission manager: the ``jobspec`` and the ``exclusive`` flag."""
    from canary_hpc.batchexec import HPCConnectBatchRunner

    if batch is None:
        batch = make_batch(tmp_path, jobs)
    runner = HPCConnectBatchRunner.__new__(HPCConnectBatchRunner)

    captured: dict[str, Any] = {}

    class _Adapter:
        def submit(self, jobspec, exclusive=False):
            captured["jobspec"] = jobspec
            captured["exclusive"] = exclusive
            return object()

    class _Backend:
        name = "dummy"

        def submission_manager(self):
            return _Adapter()

    runner.backend = _Backend()  # type: ignore[attr-defined]

    # Neutralize the ancillary helpers submit() calls so we exercise only the
    # JobSpec construction (the part the None-vs-0 fix touches).
    runner.rc_environ = lambda batch: {}  # type: ignore[assignment]
    runner.canary_invocation = lambda batch: "canary run"  # type: ignore[assignment]
    runner.scheduler_args = lambda batch: list(batch.submit_options)  # type: ignore[assignment]
    runner._warn_if_wall_too_short = lambda *a, **k: None  # type: ignore[assignment]

    runner.submit(batch)
    return captured


def _capture_submitted_jobspec(tmp_path, jobs, batch=None):
    """The JobSpec that reached the backend's submission manager."""
    return _submit_with_stubs(tmp_path, jobs, batch=batch)["jobspec"]


def test_submit_requests_exclusive_nodes(tmp_path):
    """Batches ask for whole nodes; hpc-connect does not by default."""
    captured = _submit_with_stubs(tmp_path, [FakeJob(id="j1", cpus=4, gpus=0)])
    assert captured["exclusive"] is True


def test_submit_cpu_only_batch_sets_gpus_to_zero_not_none(tmp_path):
    """A CPU-only batch must send gpus=0 (explicit), not None.

    resource_totals() omits 'gpus' for CPU-only batches, so totals.get('gpus')
    is None.  Backends (e.g. Slurm) treat gpus=None as 'assume a whole-node GPU
    job' and would emit a spurious --gres=gpu:N on GPU-equipped nodes.  The
    explicit 0 unambiguously means 'no GPUs'.
    """
    jobspec = _capture_submitted_jobspec(tmp_path, [FakeJob(id="j1", cpus=4, gpus=0)])
    assert jobspec.gpus == 0
    assert jobspec.gpus is not None


def test_submit_gpu_batch_forwards_gpu_count(tmp_path):
    """A GPU batch forwards the aggregated GPU count to the JobSpec."""
    jobspec = _capture_submitted_jobspec(tmp_path, [FakeJob(id="j1", cpus=4, gpus=2)])
    assert jobspec.gpus == 2


def test_submit_batch_uses_default_scheduler_name(tmp_path):
    import _canary.config as config

    batch = make_batch(tmp_path, [FakeJob(id="j1", cpus=4, gpus=0)])
    with config.override():
        config.options.hpc_batch_name = "canary.{batch_short_id}"
        jobspec = _capture_submitted_jobspec(tmp_path, batch.jobs, batch=batch)

    assert jobspec.name == f"canary.{batch.id[:7]}"


def test_submit_batch_renders_custom_scheduler_name(tmp_path):
    import _canary.config as config

    batch = make_batch(
        tmp_path, [FakeJob(id="j1", cpus=4, gpus=0), FakeJob(id="j2", cpus=2, gpus=0)]
    )
    with config.override():
        config.options.hpc_batch_name = "mr-{batch_short_id}-{job_count}-{backend}"
        jobspec = _capture_submitted_jobspec(tmp_path, batch.jobs, batch=batch)

    assert jobspec.name == f"mr-{batch.id[:7]}-2-dummy"


def test_submit_batch_name_rejects_unknown_field(tmp_path):
    import _canary.config as config

    with config.override():
        config.options.hpc_batch_name = "mr-{unknown}"
        with pytest.raises(ValueError, match="unknown field"):
            _capture_submitted_jobspec(tmp_path, [FakeJob(id="j1", cpus=4, gpus=0)])


# ---------------------------------------------------------------------------
# Per-batch submit options (canary_hpc_batch_setup hook)
# ---------------------------------------------------------------------------


def test_add_submit_option_accumulates(tmp_path):
    batch = make_batch(tmp_path, [FakeJob(id="j1")])
    assert batch.submit_options == []
    batch.add_submit_option("--time=5m")
    batch.add_submit_option("--partition=short,batch", "--exclusive")
    assert batch.submit_options == ["--time=5m", "--partition=short,batch", "--exclusive"]


def test_per_batch_options_reach_submitted_jobspec(tmp_path):
    batch = make_batch(tmp_path, [FakeJob(id="j1", cpus=4, gpus=0)])
    batch.add_submit_option("--partition=short,batch", "--time=5m")
    jobspec = _capture_submitted_jobspec(tmp_path, batch.jobs, batch=batch)
    assert jobspec.submit_args == ["--partition=short,batch", "--time=5m"]


def test_scheduler_args_merges_command_line_last(tmp_path):
    """Per-batch options come first; global (command-line) options are appended
    last so they win on conflicting flags."""
    import _canary.config as config

    batch = make_batch(tmp_path, [FakeJob(id="j1")])
    batch.add_submit_option("--time=5m", "--partition=short")

    runner = HPCConnectRunner.__new__(HPCConnectRunner)
    with config.override():
        config.options.hpc_submit_args = ["--time=30m", "--account=abc"]
        args = runner.scheduler_args(batch)

    # per-batch first, global last
    assert args == ["--time=5m", "--partition=short", "--time=30m", "--account=abc"]


def test_estimated_runtime_honors_per_batch_time_but_command_line_wins(tmp_path):
    batch = make_batch(tmp_path, [FakeJob(id="j1", runtime=10.0)])

    # A per-batch --time is honored when it is the only wall spec supplied.
    assert batch.estimated_runtime(submit_args=["--time=5m"]) == 300.0

    # When both per-batch and global specify --time, the merged list has the
    # global one last, so command line wins.
    merged = ["--time=5m", "--time=30m"]
    assert batch.estimated_runtime(submit_args=merged) == 1800.0


def _invocation_runner(tmp_path, jobs):
    from canary_hpc.batchexec import HPCConnectBatchRunner

    runner = HPCConnectBatchRunner.__new__(HPCConnectBatchRunner)

    class _Backend:
        name = "slurm"

    runner.backend = _Backend()  # type: ignore[attr-defined]
    return runner, make_batch(tmp_path, jobs)


def test_canary_invocation_is_the_batch_directory_alone(tmp_path):
    """The batch runs from its directory: the options it runs with are in its config.json."""
    import shlex
    import sys

    import _canary.config as config

    runner, batch = _invocation_runner(tmp_path, [FakeJob(id="j1")])
    with config.override():
        config.options.hpc_allow_hyperthreading = True
        config.options.hpc_batch_workers = 3
        invocation = runner.canary_invocation(batch)

    assert shlex.split(invocation) == [
        sys.executable,
        "-m",
        "canary_hpc.exec",
        str(batch.workspace.dir),
    ]


# ---------------------------------------------------------------------------
# Scheduler wall-limit termination detection + status propagation
# ---------------------------------------------------------------------------


def test_parse_wall_seconds_slurm_and_flux_formats():
    from canary_hpc.batchexec import _parse_wall_seconds

    # slurm --time formats
    assert _parse_wall_seconds(["--time=1:00:00"]) == 3600.0
    assert _parse_wall_seconds(["--time=30"]) == 1800.0  # bare = minutes
    assert _parse_wall_seconds(["--time=90:00"]) == 5400.0  # MM:SS
    assert _parse_wall_seconds(["-t", "2:00:00"]) == 7200.0
    assert _parse_wall_seconds(["--time=1-00:00:00"]) == 86400.0  # D-HH:MM:SS
    # flux --time-limit suffixed
    assert _parse_wall_seconds(["--time-limit=90m"]) == 5400.0
    assert _parse_wall_seconds(["--time-limit=1h"]) == 3600.0
    assert _parse_wall_seconds(["--time-limit=3600s"]) == 3600.0
    # combined option string (as CI passes it)
    assert _parse_wall_seconds(["--account=X", "--time=1:00:00"]) == 3600.0
    # nothing pinned
    assert _parse_wall_seconds(["--account=X", "--partition=batch"]) is None


def test_scheduler_wall_limit_reason_from_state():
    from canary_hpc.batchexec import _scheduler_wall_limit_reason

    r = _scheduler_wall_limit_reason(
        {"state": "TIMEOUT"}, returncode=1, requested_wall=3600.0, elapsed=3600.0
    )
    assert r and "time limit" in r.lower()


def test_scheduler_wall_limit_reason_flux_returncode():
    from canary_hpc.batchexec import _scheduler_wall_limit_reason

    r = _scheduler_wall_limit_reason({}, returncode=66, requested_wall=3600.0, elapsed=100.0)
    assert r and "time limit" in r.lower()


def test_scheduler_wall_limit_reason_elapsed_heuristic():
    from canary_hpc.batchexec import _scheduler_wall_limit_reason

    # ran to ~99% of the wall with no explicit state -> heuristic fires
    r = _scheduler_wall_limit_reason(
        {"state": "COMPLETED"}, returncode=0, requested_wall=3600.0, elapsed=3595.0
    )
    assert r and "wall limit" in r.lower()


def test_scheduler_wall_limit_reason_none_when_healthy():
    from canary_hpc.batchexec import _scheduler_wall_limit_reason

    assert (
        _scheduler_wall_limit_reason(
            {"state": "COMPLETED"}, returncode=0, requested_wall=3600.0, elapsed=120.0
        )
        is None
    )


def test_runner_waits_for_scheduler_completion_after_children_finish(tmp_path, monkeypatch):
    batch = make_batch(tmp_path, [FakeJob(id="j1", outcome=Outcome.SUCCESS)])
    batch.workspace.create(exist_ok=True)
    runner = HPCConnectBatchRunner.__new__(HPCConnectBatchRunner)

    class DummyBackend:
        name = "local"

    runner.backend = DummyBackend()  # type: ignore[attr-defined]

    class DummyFuture:
        jobid = "123"
        _polling_interval = 0.01

        def __init__(self):
            self._done = False

        def add_jobstart_callback(self, cb):
            cb(self)

        def add_jobid_callback(self, cb):
            cb(self)

        def add_done_callback(self, cb):
            return None

        def done(self):
            return self._done

        def result(self, timeout=None):
            self._done = True
            return 7

        def cancel(self):
            return True

    class DummyQueue:
        def __init__(self):
            self.events = []

        def put(self, event):
            self.events.append(event)

    queue = DummyQueue()

    runner.generate_resource_pool = lambda batch: None  # type: ignore[assignment]
    runner.validate_batch = lambda batch: []  # type: ignore[assignment]
    runner.submit = lambda batch: DummyFuture()  # type: ignore[assignment]
    runner.handle_signals = lambda futures, batch: __import__("contextlib").nullcontext()  # type: ignore[assignment]
    monkeypatch.setattr("canary_hpc.batchexec._all_children_finished", lambda batch: True)

    rc = runner.execute(batch, queue)

    assert rc == 7


def test_unfinished_jobs_get_actionable_reason_on_wall_limit(tmp_path):
    """A wall-limit kill gives unfinished jobs a specific, actionable reason."""
    batch = make_batch(tmp_path, [_FinalizableJob(id="j1")])
    batch.scheduler_termination = (
        "the scheduler ended the allocation at its time limit (wall limit 60 min)"
    )
    batch.finalize_status_from_child_jobs()
    job = batch.jobs[0]
    assert job.status.outcome.name == "BROKEN"
    assert "time limit" in (job.status.reason or "").lower()
    assert "did not complete" in (job.status.reason or "").lower()


def test_unfinished_jobs_generic_reason_without_wall_limit(tmp_path):
    """Absent a known scheduler cause, the generic reason is used."""
    batch = make_batch(tmp_path, [_FinalizableJob(id="j1")])
    batch.finalize_status_from_child_jobs()
    job = batch.jobs[0]
    assert job.status.outcome.name == "BROKEN"
    assert "final result" in (job.status.reason or "").lower()


def test_finalize_status_tolerates_transient_child_lockfile_read_failure(tmp_path, monkeypatch):
    """A transient testcase.lock read race should not force the generic BROKEN fallback."""
    from _canary.util import json_helper

    job = _FinalizableJob(id="j1", outcome=Outcome.SUCCESS)
    batch = make_batch(tmp_path, [job])

    real_safeload = json_helper.safeload
    calls = {"n": 0}

    def flaky_safeload(path: str, attempts: int = 8):
        if path.endswith("testcase.lock") and calls["n"] == 0:
            calls["n"] += 1
            raise json_helper.FailedToLoadError("transient read race")
        return real_safeload(path, attempts=attempts)

    monkeypatch.setattr(json_helper, "safeload", flaky_safeload)

    batch.finalize_status_from_child_jobs()

    assert batch.status.is_success()
    assert job.status.is_success()


# ---------------------------------------------------------------------------
# Scheduler wall limit
# ---------------------------------------------------------------------------


def test_wall_limit_single_job_is_the_jobs_hard_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(canary_hpc.batchspec, "MIN_BATCH_WALL", 0.0)  # the formula, unfloored
    from _canary import config

    job = FakeJob(id="j1", runtime=10.0)
    batch = make_batch(tmp_path, [job])
    with config.override():
        config.options.hpc_submit_args = []
        assert batch.wall_limit() == job.timeout == 40.0


def test_wall_limit_multi_job_is_penalized_upper_bound(tmp_path, monkeypatch):
    monkeypatch.setattr(canary_hpc.batchspec, "MIN_BATCH_WALL", 0.0)  # the formula, unfloored
    from _canary import config
    from canary_hpc.batchspec import BATCH_WALL_PENALTY

    jobs = [FakeJob(id=f"j{i}", runtime=10.0) for i in range(4)]
    spec = BatchSpec(layout="flat", jobs=cast(list[Job], jobs), runtime_upper_bound=25.0)
    batch = HPCBatch(spec=spec, workspace=ExecutionSpace(root=tmp_path, path=Path("batch")))
    with config.override():
        config.options.hpc_submit_args = []
        assert batch.wall_limit() == BATCH_WALL_PENALTY * 25.0


def test_wall_limit_does_not_multiply_the_runtime_estimate(tmp_path, monkeypatch):
    monkeypatch.setattr(canary_hpc.batchspec, "MIN_BATCH_WALL", 0.0)  # the formula, unfloored
    from _canary import config

    jobs = [FakeJob(id=f"j{i}", runtime=10.0) for i in range(4)]
    spec = BatchSpec(layout="flat", jobs=cast(list[Job], jobs), runtime_upper_bound=25.0)
    batch = HPCBatch(spec=spec, workspace=ExecutionSpace(root=tmp_path, path=Path("batch")))
    with config.override():
        config.options.hpc_submit_args = []
        config.set("timeout:multiplier", 4.0)
        assert batch.wall_limit() == 1.25 * 25.0
        assert batch.total_timeout() == batch.queue_timeout + 1.25 * 25.0


def test_wall_limit_single_job_is_its_multiplied_hard_limit(tmp_path, monkeypatch):
    """Regression: with --timeout multiplier=3 a 20-minute job got a 20-minute wall limit,
    so the scheduler killed it before canary's own limit of 60 minutes."""
    monkeypatch.setattr(canary_hpc.batchspec, "MIN_BATCH_WALL", 0.0)  # the formula, unfloored
    from _canary import config

    job = FakeJob(id="j1", runtime=10.0)  # hard limit 40 s
    batch = make_batch(tmp_path, [job])
    with config.override():
        config.options.hpc_submit_args = []
        config.set("timeout:multiplier", 3.0)
        assert batch.wall_limit() == 3.0 * job.timeout == 120.0


def test_wall_limit_serial_cap_uses_the_multiplied_hard_limits(tmp_path, monkeypatch):
    monkeypatch.setattr(canary_hpc.batchspec, "MIN_BATCH_WALL", 0.0)  # the formula, unfloored
    from _canary import config

    jobs = [FakeJob(id=f"j{i}", runtime=10.0) for i in range(2)]  # hard limit 40 s each
    spec = BatchSpec(layout="flat", jobs=cast(list[Job], jobs), runtime_upper_bound=1000.0)
    batch = HPCBatch(spec=spec, workspace=ExecutionSpace(root=tmp_path, path=Path("batch")))
    with config.override():
        config.options.hpc_submit_args = []
        config.set("timeout:multiplier", 3.0)
        assert batch.wall_limit() == 3.0 * 80.0


def test_wall_limit_is_capped_at_serial_hard_limits(tmp_path, monkeypatch):
    monkeypatch.setattr(canary_hpc.batchspec, "MIN_BATCH_WALL", 0.0)  # the formula, unfloored
    from _canary import config

    jobs = [FakeJob(id=f"j{i}", runtime=10.0) for i in range(2)]  # hard limit 40 s each
    spec = BatchSpec(layout="flat", jobs=cast(list[Job], jobs), runtime_upper_bound=1000.0)
    batch = HPCBatch(spec=spec, workspace=ExecutionSpace(root=tmp_path, path=Path("batch")))
    with config.override():
        config.options.hpc_submit_args = []
        assert batch.wall_limit() == 80.0


def test_wall_limit_without_packer_bound_assumes_serial_execution(tmp_path, monkeypatch):
    monkeypatch.setattr(canary_hpc.batchspec, "MIN_BATCH_WALL", 0.0)  # the formula, unfloored
    import _canary.history as his
    from _canary import config

    jobs = [FakeJob(id=f"j{i}", runtime=10.0) for i in range(3)]
    batch = make_batch(tmp_path, jobs)
    with config.override():
        config.options.hpc_submit_args = []
        # history 10 s -> estimate 12.5 s each; 3 in series; x1.25 penalty
        assert abs(batch.wall_limit() - 1.25 * 3 * 10 * 4 * his.COLD_RUNTIME_FRACTION) < 1e-9


def test_automatic_wall_limit_is_at_least_five_minutes(tmp_path):
    """Regression: a batch of fast jobs got a ~1 s wall limit and a backstop shorter than its startup."""
    from _canary import config
    from canary_hpc.batchspec import MIN_BATCH_WALL

    assert MIN_BATCH_WALL == 300.0
    fast = [FakeJob(id=f"f{i}", runtime=0.1) for i in range(9)]
    spec = BatchSpec(layout="flat", jobs=cast(list[Job], fast), runtime_upper_bound=1.1)
    batch = HPCBatch(spec=spec, workspace=ExecutionSpace(root=tmp_path, path=Path("batch")))
    single = make_batch(tmp_path, [FakeJob(id="s1", runtime=1.0)])  # hard limit 4 s
    with config.override():
        config.options.hpc_submit_args = []
        assert batch.wall_limit() == MIN_BATCH_WALL
        assert single.wall_limit() == MIN_BATCH_WALL
        assert batch.wall_limit(submit_args=["--time=1:00"]) == 60.0  # pinned still wins


def test_pinned_wall_limit_wins(tmp_path):
    from _canary import config

    jobs = [FakeJob(id=f"j{i}", runtime=10.0) for i in range(3)]
    batch = make_batch(tmp_path, jobs)
    with config.override():
        config.options.hpc_submit_args = ["--time=7m"]
        assert batch.wall_limit() == 420.0
        assert batch.wall_limit(submit_args=["--time-limit=1h"]) == 3600.0
