# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import time
from types import SimpleNamespace
from typing import Any
from typing import cast

import pytest

from _canary.core.job import BaseJob
from _canary.core.job import JobPhase
from _canary.core.job import JobState
from _canary.core.status import Status
from _canary.core.timekeeper import Timekeeper
from _canary.execution.queue_executor import ExecutionEvent
from _canary.execution.queue_executor import ExecutionSlot
from _canary.execution.queue_executor import ProgressSnapshot
from _canary.execution.queue_executor import ResourceQueueExecutor


class DummyJob(BaseJob):
    def __init__(self, id: str = "j" * 64) -> None:
        self._id = id
        self.name = id[:7]
        self.state = JobState()
        self.timekeeper = Timekeeper()
        self._status = Status()
        self.saved = False
        self.refreshed = False

    @property
    def id(self) -> str:
        return self._id

    @property
    def status(self) -> Status:
        return self._status

    def cost(self) -> float:
        return 1.0

    def required_resources(self):
        return []

    def assign_resources(self, arg):
        self._resources = arg

    def free_resources(self):
        return getattr(self, "_resources", {})

    def refresh_readiness(self) -> None:
        return

    def is_runnable(self) -> bool:
        return True

    def is_ready(self) -> bool:
        return True

    @property
    def timeout(self) -> float:
        return 12.0

    def refresh(self) -> None:
        self.refreshed = True

    def save(self) -> None:
        self.saved = True

    def display_name(self, **kwargs: Any) -> str:
        return self.name

    def set_status(
        self,
        category: str | None = None,
        outcome: str | None = None,
        reason: str | None = None,
        code: int = -1,
    ) -> None:
        self.status.set(category=category, outcome=outcome, reason=reason, code=code)


class ExclusiveDummyJob(DummyJob):
    @property
    def exclusive(self) -> bool:
        return True

    def required_resources(self):
        from _canary.resource_pool.rpool import NodeRequest

        req = NodeRequest()
        req.add("cpus", 1)
        return [req]


class DummyQueue:
    def __init__(self) -> None:
        self.done_jobs: list[BaseJob] = []
        self.cleared: str | None = None
        self.cleared_reason: str | None = None

    def done(self, job: BaseJob) -> None:
        self.done_jobs.append(job)

    def clear(self, status: str = "CANCELLED", reason: str | None = None, code: int = -1) -> None:
        self.cleared = status
        self.cleared_reason = reason

    def jobs(self) -> list[BaseJob]:
        return []

    def pending(self) -> list[BaseJob]:
        return []

    def status(self, start: float | None = None) -> str:
        return "dummy"


class BusyQueue(DummyQueue):
    def __init__(self, pending_jobs: list[BaseJob]) -> None:
        super().__init__()
        self.pending_jobs = pending_jobs
        self._busy: dict[str, BaseJob] = {}

    def get(self) -> BaseJob:
        from _canary.execution.queue import Busy

        raise Busy

    def pending(self) -> list[BaseJob]:
        return self.pending_jobs


def make_executor(queue: DummyQueue) -> ResourceQueueExecutor:
    return ResourceQueueExecutor(cast(Any, queue), executor=lambda *a, **k: None, max_workers=1)


def add_listener(executor: ResourceQueueExecutor) -> list[ExecutionEvent]:
    events: list[ExecutionEvent] = []

    def listener(event: ExecutionEvent) -> None:
        events.append(event)

    executor.add_listener(listener)
    return events


def test_handle_job_timeout_closes_slot_and_marks_timeout() -> None:
    queue = DummyQueue()
    executor = make_executor(queue)
    events = add_listener(executor)

    job = DummyJob()
    slot = ExecutionSlot(job=cast(BaseJob, job), qrank=1, qsize=1)

    executor.slots_by_id[job.id] = slot
    executor.running[job.id] = slot

    executor._handle_event({"job_id": job.id, "event": "job_exited", "overdue": True})

    assert job.state.is_done()
    assert job.status.outcome.name == "TIMEOUT"
    assert "timed out" in (job.status.reason or "")
    assert job.saved
    assert job.id in executor.finished
    assert job.id not in executor.running
    assert queue.done_jobs == [job]
    assert events[-1].name == "job_finished"
    assert job.timekeeper._finished > 0
    assert job.timekeeper.total(live=False) >= 0.0


def test_listener_exception_does_not_abort_terminal_cleanup() -> None:
    queue = DummyQueue()
    executor = make_executor(queue)
    seen: list[str] = []

    def boom(event: ExecutionEvent) -> None:
        raise RuntimeError("boom")

    def after(event: ExecutionEvent) -> None:
        seen.append(event.name)
        assert job.id not in executor.inflight

    executor.add_listener(boom)
    executor.add_listener(after)

    job = DummyJob()
    slot = ExecutionSlot(job=cast(BaseJob, job), qrank=1, qsize=1)

    executor.slots_by_id[job.id] = slot
    executor.running[job.id] = slot

    executor._handle_event({"job_id": job.id, "event": "job_exited", "overdue": True})

    assert seen == ["job_finished"]
    assert queue.done_jobs == [job]
    assert job.id not in executor.inflight


def test_event_bus_subscriber_exception_does_not_abort_later_delivery() -> None:
    from _canary.events import EventBus

    queue = DummyQueue()
    executor = make_executor(queue)
    executor.event_bus = EventBus()

    seen: list[str] = []

    def boom(event) -> None:
        raise RuntimeError("boom")

    executor.event_bus.subscribe(boom, name="job_finished")
    executor.event_bus.subscribe(lambda event: seen.append(event.name), name="job_finished")

    job = DummyJob()
    slot = ExecutionSlot(job=cast(BaseJob, job), qrank=1, qsize=1)

    executor.slots_by_id[job.id] = slot
    executor.running[job.id] = slot

    executor._handle_event({"job_id": job.id, "event": "job_exited", "overdue": True})

    assert seen == ["job_finished"]


def test_handle_job_died_with_signal_marks_error() -> None:
    queue = DummyQueue()
    executor = make_executor(queue)
    events = add_listener(executor)

    job = DummyJob()
    slot = ExecutionSlot(job=cast(BaseJob, job), qrank=1, qsize=1)

    executor.slots_by_id[job.id] = slot
    executor.running[job.id] = slot

    executor._handle_event({"job_id": job.id, "event": "job_exited", "exitcode": -9})

    assert job.state.is_done()
    assert job.status.outcome.name == "ERROR"
    assert "signal 9" in (job.status.reason or "")
    assert job.saved
    assert job.id in executor.finished
    assert job.id not in executor.running
    assert queue.done_jobs == [job]
    assert events[-1].name == "job_finished"
    assert job.timekeeper._finished > 0


def test_handle_job_died_with_exitcode_marks_error() -> None:
    queue = DummyQueue()
    executor = make_executor(queue)

    job = DummyJob()
    slot = ExecutionSlot(job=cast(BaseJob, job), qrank=1, qsize=1)

    executor.slots_by_id[job.id] = slot
    executor.submitted[job.id] = slot

    executor._handle_event({"job_id": job.id, "event": "job_exited", "exitcode": 17})

    assert job.status.outcome.name == "ERROR"
    assert "exitcode 17" in (job.status.reason or "")
    assert job.id in executor.finished
    assert job.id not in executor.submitted
    assert queue.done_jobs == [job]
    assert job.timekeeper._finished > 0


def test_interrupt_all_marks_inflight_jobs_interrupted() -> None:
    queue = DummyQueue()
    executor = make_executor(queue)
    events = add_listener(executor)

    job = DummyJob()
    slot = ExecutionSlot(job=cast(BaseJob, job), qrank=1, qsize=1)

    executor.running[job.id] = slot

    # There is no broker to stop.
    executor._stop_broker = lambda: None  # type: ignore[method-assign]

    executor._interrupt_all()

    assert job.state.is_done()
    # A Ctrl-C (SIGINT) is reported as INTERRUPTED (keyboard interrupt), not a
    # generic CANCELLED, so the results database and ``canary status`` reflect
    # that the user interrupted the run.
    assert job.status.outcome.name == "INTERRUPTED"
    assert "Keyboard interrupt" in (job.status.reason or "")
    assert job.id in executor.finished
    assert queue.done_jobs == [job]
    assert queue.cleared == "INTERRUPTED"
    assert events[-1].name == "job_finished"
    assert job.timekeeper._finished > 0


def test_session_timeout_times_out_running_jobs_and_cancels_queued_ones() -> None:
    """Regression: the session timeout reported every running and queued job as
    ERROR 'Job terminated with signal 12'."""
    queue = DummyQueue()
    executor = make_executor(queue)

    job = DummyJob()
    slot = ExecutionSlot(job=cast(BaseJob, job), qrank=1, qsize=1)

    executor.submitted[job.id] = slot
    executor._stop_broker = lambda: None  # type: ignore[method-assign]
    executor._check_for_leaks = lambda: None  # type: ignore[method-assign]

    with pytest.raises(TimeoutError, match="exceeded time out of 7.0 s"):
        executor._time_out_session(7.0)

    assert job.state.is_done()
    assert job.status.outcome.name == "TIMEOUT"
    assert "session exceeded time out of 7.0 s" in (job.status.reason or "")
    assert job.id in executor.finished
    assert queue.done_jobs == [job]
    assert queue.cleared == "CANCELLED"
    assert (queue.cleared_reason or "").startswith("Not started: test session exceeded")
    assert job.timekeeper._finished > 0


def test_stopping_ends_the_processes_before_closing_their_jobs() -> None:
    """An interrupted job saves itself as interrupted, so the executor's status must be saved
    after its process is gone."""
    queue = DummyQueue()
    executor = make_executor(queue)

    job = DummyJob()
    slot = ExecutionSlot(job=cast(BaseJob, job), qrank=1, qsize=1)
    executor.running[job.id] = slot
    done_at_shutdown = []
    executor._stop_broker = lambda: done_at_shutdown.append(job.state.is_done())  # type: ignore[method-assign]

    executor._interrupt_all()

    assert done_at_shutdown == [False]
    assert job.state.is_done()


def test_resource_queue_clear_cancels_pending_jobs_terminally() -> None:
    """A pending job cleared on interrupt must become terminal, not NONE (NONE).

    Regression test: previously ``ResourceQueue.clear`` set the status but left
    ``state.phase == PENDING`` and never saved the job, so a job that was still
    queued when the run was interrupted surfaced as ``NONE (NONE)``.
    """
    import heapq
    import threading

    from _canary.execution.queue import HeapSlot
    from _canary.execution.queue import ResourceQueue

    class FakePool:
        def accommodates(self, req):
            return True

    jobs = [DummyJob(id=str(i) * 64) for i in range(3)]
    q = ResourceQueue(lock=threading.Lock(), resource_pool=cast(Any, FakePool()), jobs=None)
    for j in jobs:
        heapq.heappush(q._heap, HeapSlot(job=cast(BaseJob, j)))

    q.clear("INTERRUPTED", reason="Keyboard interrupt")

    assert len(q._heap) == 0
    for j in jobs:
        assert j.state.is_done()
        assert j.status.outcome.name == "INTERRUPTED"
        assert j.status.category.value == "ABORTED"
        assert "Keyboard interrupt" in (j.status.reason or "")
        assert j.saved


def test_resource_queue_clear_default_cancelled() -> None:
    """Non-interrupt clears use CANCELLED with a sensible default reason."""
    import heapq
    import threading

    from _canary.execution.queue import HeapSlot
    from _canary.execution.queue import ResourceQueue

    class FakePool:
        def accommodates(self, req):
            return True

    job = DummyJob(id="c" * 64)
    q = ResourceQueue(lock=threading.Lock(), resource_pool=cast(Any, FakePool()), jobs=None)
    heapq.heappush(q._heap, HeapSlot(job=cast(BaseJob, job)))

    q.clear("CANCELLED")

    assert job.state.is_done()
    assert job.status.outcome.name == "CANCELLED"
    assert job.status.category.value == "ABORTED"
    assert (job.status.reason or "") == "Cancelled before the job started"
    assert job.saved


def test_progress_snapshot_uses_job_identity_label() -> None:
    queue = DummyQueue()
    executor = make_executor(queue)

    job = DummyJob()
    slot = ExecutionSlot(job=cast(BaseJob, job), qrank=1, qsize=1)
    executor.slots_by_id[job.id] = slot
    executor.submitted[job.id] = slot

    snapshot = executor.progress_snapshot()

    assert isinstance(snapshot, ProgressSnapshot)
    assert snapshot.unit == "job"
    assert snapshot.submitted == 1


def test_resource_queue_defers_exclusive_job_until_busy_set_is_empty() -> None:
    import threading

    from _canary.execution.queue import Busy
    from _canary.execution.queue import ResourceQueue

    class FakePool:
        def accommodates(self, req):
            return True

        def count(self, resource_type: str) -> int:
            assert resource_type == "cpus"
            return 4

        def checkout(self, resources, **kwds):
            return {"metadata": {}, "resources": {"cpus": [{"id": "0", "slots": 1, "node": "n0"}]}}

    waiting = ExclusiveDummyJob(id="e" * 64)
    running = DummyJob(id="r" * 64)

    q = ResourceQueue(lock=threading.Lock(), resource_pool=cast(Any, FakePool()), jobs=None)
    q.put(cast(BaseJob, waiting))
    q._busy[running.id] = running

    try:
        q.get()
    except Busy:
        pass
    else:
        raise AssertionError("expected Busy while an exclusive job waits behind a running job")

    assert len(q._heap) == 1
    assert q._heap[0].job is waiting

    q._busy.clear()
    selected = q.get()

    assert selected is waiting


def test_executor_marks_pending_jobs_blocked_when_busy_with_no_inflight() -> None:
    blocked = DummyJob(id="b" * 64)
    queue = BusyQueue([cast(BaseJob, blocked)])
    executor = make_executor(queue)

    class DummyReporter:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def poll(self) -> None:
            return None

    executor.live_reporting = lambda: False  # type: ignore[method-assign]
    executor._check_finished_processes = lambda: None  # type: ignore[method-assign]
    executor._check_for_leaks = lambda: None  # type: ignore[method-assign]

    from _canary.execution import queue_executor as qe

    original_event_reporter = qe.EventReporter
    qe.EventReporter = lambda _executor: DummyReporter()  # type: ignore[assignment]
    try:
        rc = executor._run(start=time.time(), session_timeout=-1.0, qrank=0, qsize=1)
    finally:
        qe.EventReporter = original_event_reporter  # type: ignore[assignment]

    assert rc == 0
    assert blocked.state.phase == JobPhase.DONE
    assert blocked.status.outcome.name == "BLOCKED"
    assert blocked.saved
    assert "could not be scheduled" in (blocked.status.reason or "")


def test_the_broker_starts_when_default_start_method_is_fork() -> None:
    # Python's default start method is fork on Linux before 3.14.  The server's work
    # process once ran with it, and every queued job was cancelled because the spawned
    # process could not receive its fork-context queue.
    import subprocess
    import sys

    code = """
import multiprocessing
from typing import Any, cast
from _canary.execution.queue_executor import ResourceQueueExecutor
multiprocessing.set_start_method("fork", force=True)
with ResourceQueueExecutor(cast(Any, None), executor=print, max_workers=1) as ex:
    from _canary.execution.broker import Broker
    ex.broker = Broker(ex.executor, ex._store["logging_queue"], ex._store["config_snapshot"])
"""
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


def test_a_result_that_cannot_be_read_fails_only_its_job() -> None:
    executor = make_executor(DummyQueue())
    job = DummyJob()
    job.refresh = lambda: (_ for _ in ()).throw(OSError("stale file handle"))  # type: ignore[method-assign]
    executor.running[job.id] = ExecutionSlot(job=cast(BaseJob, job), qrank=1, qsize=1)
    executor._handle_event({"job_id": job.id, "event": "job_finished", "timestamp": time.time()})
    executor._handle_event({"job_id": job.id, "event": "job_exited", "exitcode": 0})
    assert job.status.outcome.name == "ERROR"
    assert "stale file handle" in (job.status.reason or "")
    assert job.id in executor.finished


def test_the_watchdog_waits_for_the_lifetime_a_job_declares(monkeypatch) -> None:
    """A batch may wait in the scheduler's queue for longer than its timeout."""
    from _canary.execution.queue_executor import watchdog_limits

    monkeypatch.setenv("CANARY_WORKER_WATCHDOG_GRACE", "3")
    job = cast(Any, SimpleNamespace(id="a", timeout=10.0, watchdog_timeout=lambda: None))
    assert watchdog_limits(job) == (10.0, 3.0)
    job.watchdog_timeout = lambda: 500.0
    assert watchdog_limits(job) == (500.0, 3.0)
