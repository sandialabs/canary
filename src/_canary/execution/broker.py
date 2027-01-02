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
import queue
import select
import signal
import threading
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
        spawn: Any = mp.get_context("spawn")
        self.process = spawn.Process(
            target=_serve,
            args=(requests, events, executor, logging_queue, config_snapshot, os.getpid()),
        )
        self.process.start()
        requests.close()
        events.close()
        # Sent from a thread: if the broker waited for canary to read its events while canary
        # waited to send it a job, neither would go on.
        self._unsent: queue.SimpleQueue = queue.SimpleQueue()
        threading.Thread(target=self._send, daemon=True).start()

    def _send(self) -> None:
        with self._requests, contextlib.suppress(OSError):  # the executor will see that it died
            while request := self._unsent.get():
                self._requests.send(request)

    def start_job(self, job: BaseJob, kwargs: dict[str, Any], *, stop_after: float) -> None:
        """Start *job*; its process is stopped if it still runs after *stop_after* seconds."""
        self._unsent.put((job.id, stop_after, pickle.dumps((job, kwargs))))

    def stop(self) -> None:
        """Stop the running jobs and the broker."""
        self._unsent.put(None)
        deadline = time.monotonic() + 2 * procutil.kill_grace_period() + 10.0
        while self.process.is_alive() and time.monotonic() < deadline:
            wait([self.events, self.process.sentinel], timeout=1.0)
            self._discard_events()
        if self.process.is_alive():
            _kill(self.process)
        self.process.join()
        self.events.close()

    def _discard_events(self) -> None:
        try:
            while self.events.poll():
                self.events.recv()
        except (EOFError, OSError):
            self.process.join(timeout=1.0)


class JobEvents:
    """Sends a job's events to canary, from its process and from the broker."""

    def __init__(self, conn: Connection, job_id: str) -> None:
        self.conn = conn
        self.job_id = job_id

    def put(self, event: dict[str, Any]) -> None:
        data = pickle.dumps({**event, "job_id": self.job_id})
        # Several processes write to this pipe.  A write of up to PIPE_BUF bytes, 4 of them the
        # length, is atomic.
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
    # The broker stops when canary closes *requests* or dies, not by a signal.
    procutil.install_termination_handlers(_stop_signals(), lambda *_: None)
    config.load_snapshot(config_snapshot)
    import psutil  # noqa: F401 - slow to import, and each job uses it

    gc.freeze()  # a collection in a job's process would copy the memory it shares
    # Nothing is written to this pipe.  Only the broker keeps its write end, so a job's process
    # that reads it learns when the broker is gone.
    lifeline = Pipe(duplex=False)
    running: list[_Running] = []
    try:
        while True:
            wait([requests, *(r.proc.sentinel for r in running)], timeout=1.0)
            _check_jobs(running)
            if requests.poll():
                job_id, stop_after, payload = requests.recv()
                job_events = JobEvents(events, job_id)
                try:
                    proc = _fork(executor, payload, job_events, logging_queue, lifeline)
                except OSError as e:  # out of files, processes or memory
                    job_events.put({"event": "job_exited", "error": f"Could not start: {e}"})
                else:
                    deadline = time.monotonic() + stop_after
                    running.append(_Running(proc, job_events, payload, deadline))
    except (EOFError, OSError):
        pass  # canary closed *requests*, or died, perhaps while it wrote one
    finally:
        _stop_jobs([r.proc for r in running])
    if os.getppid() != canary_pid:  # canary died, so their journal files are moved here
        for r in running:
            job, _ = pickle.loads(r.payload)  # nosec B301
            if isinstance(job, Job):
                jobjournal.complete_job(job)


def _check_jobs(running: list[_Running]) -> None:
    """Report the jobs of *running* whose processes exited, and stop those that are overdue."""
    for r in [r for r in running if not r.proc.is_alive()]:
        running.remove(r)
        r.events.put({"event": "job_exited", "exitcode": r.proc.exitcode, "overdue": r.overdue})
        r.proc.close()
    for r in [r for r in running if time.monotonic() > r.deadline]:
        if r.overdue:
            _kill(r.proc)
        else:
            r.proc.terminate()  # it stops its test, and a batch cancels its scheduler job
        r.overdue, r.deadline = True, time.monotonic() + 30.0


def _fork(*args: Any) -> BaseProcess:
    """Start a process that runs ``_run_job(*args)``."""
    fork: Any = mp.get_context("fork")
    proc = fork.Process(target=_run_job, args=args)
    # A signal to the job waits until it has its handlers.
    unblocked = signal.pthread_sigmask(signal.SIG_BLOCK, _stop_signals())
    try:
        proc.start()
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, unblocked)
    return proc


def _kill(proc: BaseProcess) -> None:
    """Kill *proc* and the processes it started."""
    if proc.pid is not None:
        # Not *proc* itself: psutil would reap it, and multiprocessing not see that it ended.
        procutil.kill_process_tree(proc.pid, sig=signal.SIGKILL, grace=0.5, include_parent=False)
        proc.kill()


def _stop_jobs(procs: list[BaseProcess]) -> None:
    """Interrupt the job processes, and kill those that do not end."""
    for proc in procs:
        proc.terminate()
    # Each gives its test the grace period, then records the job.
    deadline = time.monotonic() + procutil.kill_grace_period() + 2.0
    while (alive := [p for p in procs if p.is_alive()]) and time.monotonic() < deadline:
        wait([p.sentinel for p in alive], timeout=deadline - time.monotonic())
    for proc in alive:
        _kill(proc)


def _run_job(
    executor: Callable,
    payload: bytes,
    events: JobEvents,
    logging_queue: Any,
    lifeline: tuple[Connection, Connection],
) -> None:
    """Run one job, in a process of its own."""
    procutil.install_termination_handlers(_stop_signals(), _interrupt_once)
    signal.pthread_sigmask(signal.SIG_UNBLOCK, _stop_signals())
    broker_gone, held_by_broker = lifeline
    held_by_broker.close()
    threading.Thread(target=_end_with_broker, args=(broker_gone,), daemon=True).start()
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
        # A thread left by a hook would keep the process, and the job's resources: end it in 5 s.
        signal.signal(signal.SIGALRM, signal.SIG_DFL)
        signal.alarm(5)


def _end_with_broker(broker_gone: Connection) -> None:
    wait([broker_gone])
    os.kill(os.getpid(), signal.SIGTERM)


def _stop_signals() -> list[int]:
    """The signals that end a job, without SIGINT where the shell had it ignored."""
    ignored = signal.getsignal(signal.SIGINT) == signal.SIG_IGN
    return [*procutil.termination_signals(), *([] if ignored else [signal.SIGINT])]


def _interrupt_once(signum: int, frame: Any) -> None:
    # A second signal would cut short the cleanup that kills the test.
    procutil.install_termination_handlers(_stop_signals(), lambda *_: None)
    raise KeyboardInterrupt(f"Received signal {signum}")
