# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""The process that starts a session's jobs.

Canary's own process has threads, so it cannot fork safely.  The broker has none: it loads
canary and the session's configuration once, and forks a process for each job, which shares
that memory.

A job's process runs the job and journals it.  Its events, and the broker's when the process
exits, come back on one pipe that they all write to; they say that something happened, and the
journal says what.
"""

import contextlib
import dataclasses
import gc
import os
import pickle  # nosec B403
import select
import signal
import time
from multiprocessing.connection import Connection
from multiprocessing.connection import Pipe
from multiprocessing.connection import wait
from multiprocessing.process import BaseProcess
from typing import Any
from typing import Callable

from .. import config
from ..core import jobjournal
from ..core import jobrecords
from ..core.job import BaseJob
from ..core.job import Job
from ..util import logging
from ..util import multiprocessing as mp
from ..util import procutil

logger = logging.get_logger(__name__)


class Broker:
    """Canary's side of the broker process."""

    def __init__(self, executor: Callable, logging_queue: Any, config_snapshot: dict[str, Any]):
        self.events, events = Pipe(duplex=False)
        requests, self._requests = Pipe(duplex=False)
        self.process = mp.get_context("spawn").Process(  # type: ignore[attr-defined]
            target=_serve,
            args=(requests, events, executor, logging_queue, config_snapshot, os.getpid()),
        )
        self.process.start()
        requests.close()
        events.close()

    def start_job(self, job: BaseJob, kwargs: dict[str, Any], *, kill_after: float) -> None:
        """Start *job*, to be killed if its process is still there after *kill_after* seconds."""
        with contextlib.suppress(BrokenPipeError):  # it died, which the executor will see
            self._requests.send((job.id, kill_after, pickle.dumps((job, kwargs))))

    def stop(self) -> None:
        """Stop the running jobs and the broker."""
        self._requests.close()
        deadline = time.monotonic() + 2 * procutil.kill_grace_period() + 10.0
        while self.process.is_alive() and time.monotonic() < deadline:
            wait([self.events, self.process.sentinel], timeout=1.0)
            self._discard_events()
        if self.process.is_alive():
            procutil.kill_process_tree(self.process.pid, sig=signal.SIGKILL, grace=0.5)
        self.process.join()
        self.events.close()

    def _discard_events(self) -> None:
        try:
            while self.events.poll():
                self.events.recv()
        except (EOFError, OSError):
            self.process.join(timeout=1.0)


class JobEvents:
    """The queue a job's process reports on."""

    def __init__(self, conn: Connection, job_id: str) -> None:
        self.conn = conn
        self.job_id = job_id

    def put(self, event: dict[str, Any]) -> None:
        data = pickle.dumps({**event, "job_id": self.job_id})
        # Writes up to PIPE_BUF bytes, with the 4 of the length, do not mix with others'.
        if len(data) + 4 > select.PIPE_BUF:
            logger.warning(f"Event {event.get('event')!r} is too large to report")
            return
        with contextlib.suppress(BrokenPipeError):  # canary died; the journal has the job
            self.conn.send_bytes(data)


@dataclasses.dataclass(eq=False)
class _Running:
    proc: BaseProcess
    events: JobEvents
    payload: bytes
    deadline: float
    overdue: bool = False


def _serve(
    requests: Connection,
    events: Connection,
    executor: Callable,
    logging_queue: Any,
    config_snapshot: dict[str, Any],
    canary_pid: int,
) -> None:
    # Canary stops the broker by closing its end of *requests*, as its death does.
    signals = [signal.SIGINT, *procutil.termination_signals()]
    procutil.install_termination_handlers(signals, lambda *_: None)
    config.load_snapshot(config_snapshot)
    import psutil  # noqa: F401 - slow to import, and each job uses it

    gc.freeze()  # a collection in a job's process would copy the memory it shares
    fork = mp.get_context("fork")
    running: list[_Running] = []
    while True:
        wait([requests, *(r.proc.sentinel for r in running)], timeout=1.0)
        for r in [r for r in running if not r.proc.is_alive()]:
            running.remove(r)
            exited = {"event": "job_exited", "timestamp": time.time()}
            r.events.put({**exited, "exitcode": r.proc.exitcode, "overdue": r.overdue})
            r.proc.close()
        for r in [r for r in running if time.monotonic() > r.deadline]:
            if not r.overdue:
                r.proc.terminate()  # it stops its test and records that it did
            elif r.proc.pid is not None:
                procutil.kill_process_tree(r.proc.pid, sig=signal.SIGKILL, grace=0.5)
            r.overdue, r.deadline = True, time.monotonic() + 30.0
        if requests.poll():
            try:
                job_id, kill_after, payload = requests.recv()
            except EOFError:
                break
            job_events = JobEvents(events, job_id)
            proc = fork.Process(  # type: ignore[attr-defined]
                target=_run_job, args=(executor, payload, job_events, logging_queue, os.getpid())
            )
            proc.start()
            running.append(_Running(proc, job_events, payload, time.monotonic() + kill_after))
    _stop_jobs([r.proc for r in running])
    if os.getppid() != canary_pid:  # no one is left to read the journals of these jobs
        for r in running:
            job, _ = pickle.loads(r.payload)  # nosec B301
            if isinstance(job, Job):
                jobjournal.complete_job(job)


def _stop_jobs(procs: list[BaseProcess]) -> None:
    """Interrupt the job processes, and kill those that do not end."""
    for proc in procs:
        proc.terminate()
    # Each gives its test the grace period, then records the job.
    deadline = time.monotonic() + procutil.kill_grace_period() + 2.0
    while (alive := [p for p in procs if p.is_alive()]) and time.monotonic() < deadline:
        wait([p.sentinel for p in alive], timeout=deadline - time.monotonic())
    for proc in alive:
        if proc.pid is not None:
            procutil.kill_process_tree(proc.pid, sig=signal.SIGKILL, grace=0.5)


def _run_job(
    executor: Callable, payload: bytes, events: JobEvents, logging_queue: Any, broker_pid: int
) -> None:
    """Run one job, in a process of its own."""
    procutil.install_termination_handlers(
        [signal.SIGINT, *procutil.termination_signals()], _interrupt_once
    )
    procutil.set_parent_death_signal(signal.SIGTERM)
    if os.getppid() != broker_pid:
        raise SystemExit(1)
    jobjournal.set_authority(jobrecords.RUNNER)
    logging.clear_handlers()
    handler = logging.QueueHandler(logging_queue)
    logging.add_handler(handler)
    job, kwargs = pickle.loads(payload)  # nosec B301
    runner = jobjournal.running(job) if isinstance(job, Job) else contextlib.nullcontext()
    try:
        with runner:
            try:
                executor(job, queue=events, **kwargs)
            except Exception as e:
                logger.exception(f"Job {job}: exception occurred while running it")
                job.set_status(outcome="ERROR", reason=repr(e))
                job.save()
    finally:
        events.put({"event": "job_finished", "timestamp": time.time()})
        logging.clear_handlers()
        handler.close()
        # A thread the job's hooks left would keep the process, and its resources.
        signal.signal(signal.SIGALRM, signal.SIG_DFL)
        signal.alarm(5)


def _interrupt_once(signum: int, frame: Any) -> None:
    # A second signal would cut short the cleanup that kills the test.
    signals = [signal.SIGINT, *procutil.termination_signals()]
    procutil.install_termination_handlers(signals, lambda *_: None)
    raise KeyboardInterrupt(f"Received signal {signum}")
