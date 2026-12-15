# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Experimental: run each job in one process forked from a preloaded fork server.

:class:`~_canary.execution.queue_executor.ResourceQueueExecutor` keeps a long-lived
spawned worker per concurrent job, and each worker forks a job process: two Python
processes per running job.  Here a job's process is forked from Python's ``forkserver``
(one clean interpreter with canary imported) and reports to the parent directly, so a
running job costs one Python process.  Each job still gets a fresh process.

The parent loop is the base class's.  What a worker did moves to the parent:

* A *slot* (the base class's worker id) is a pipe the parent keeps both ends of, so a
  job process exiting never reads as a dead worker.  Dispatching to a slot forks the job.
* The parent detects a job process that exited without ``job_finished`` (``job_died``)
  and enforces the watchdog deadline (``job_timeout``).

Selected with ``CANARY_EXECUTOR=forkserver`` where the ``forkserver`` start method exists
(Linux, macOS); elsewhere the base executor runs.

A job process's parent is the fork server, not canary, so neither
``set_parent_death_signal`` nor ``getppid`` tells it that canary died.  It reads instead
from a pipe whose only write end canary holds: when canary exits, even by SIGKILL, the
read returns end-of-file and the job SIGTERMs itself, which reaps its test as an
interrupt does.  This works the same on Linux and macOS.

On shutdown the parent kills each running job's process tree itself, as a worker did.
Signalling the job process alone would interrupt the cleanup it is already doing after a
Ctrl-C, and its test, in a session of its own, would survive.

Not the default: see :doc:`/developer/executor` for what it saves and what is left
before it could be.
"""

import multiprocessing
import os
import signal
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from multiprocessing.connection import Connection
from multiprocessing.connection import Pipe
from multiprocessing.reduction import ForkingPickler
from typing import Any
from typing import cast

from .. import config
from ..core.job import BaseJob
from ..core.jobspec import short_id
from ..util import logging
from ..util import procutil
from .queue_executor import JobFunctor
from .queue_executor import ResourceQueueExecutor

logger = logging.get_logger(__name__)

#: Imported once by the fork server, so every forked job starts with them loaded.
PRELOAD = ["_canary.execution.queue_executor", "_canary.execution.runtest", "canary"]


def available() -> bool:
    return "forkserver" in multiprocessing.get_all_start_methods()


class _SlotEvents:
    """The ``result_queue`` a job process is given: events go to its slot's pipe."""

    def __init__(self, conn: Connection, job_id: str, wid: int) -> None:
        self.conn, self.job_id, self.wid = conn, job_id, wid

    def put(self, payload: dict[str, Any]) -> None:
        self.conn.send({**payload, "job_id": self.job_id, "worker_id": self.wid})


def _watch_canary(alive: Connection) -> None:
    """SIGTERM this job process when canary, the only writer of *alive*, exits."""

    def watch() -> None:
        try:
            alive.recv()
        except (EOFError, OSError):
            pass
        os.kill(os.getpid(), signal.SIGTERM)

    threading.Thread(target=watch, name="canary-alive", daemon=True).start()


def _inherit(state: dict[str, Any]) -> None:
    """Take on the session's environment, cwd and ``sys.path``.

    A spawned worker inherits them when the session starts it.  The fork server is
    started once per process, so what a job forked from it inherits is whatever held
    when the first session of the process started it.
    """
    os.environ.clear()
    os.environ.update(state["env"])
    os.chdir(state["cwd"])
    sys.path[:] = state["sys_path"]


def _run_job(
    executor: Any,
    job_bytes: bytes,
    conn: Connection,
    wid: int,
    alive: Connection,
    inherit: dict[str, Any],
    logging_queue: Any,
    config_snapshot: dict[str, Any],
    **kwargs: Any,
) -> None:
    _inherit(inherit)
    _watch_canary(alive)
    # Unpickled only once the snapshot has loaded the plugins: a job may hold an object of
    # a plugin's class (its launcher), whose module is not imported before.
    config.load_snapshot(config_snapshot)
    job = ForkingPickler.loads(job_bytes)
    JobFunctor()(
        executor,
        job,
        cast(Any, _SlotEvents(conn, job.id, wid)),
        logging_queue,
        config_snapshot,
        **kwargs,
    )


class _Dispatch:
    """Stands in for a worker's ``task_q``: ``put((job, kwargs))`` forks the job."""

    def __init__(self, ex: "ForkServerExecutor", wid: int) -> None:
        self.ex, self.wid = ex, wid

    def put(self, msg: Any) -> None:
        if msg is not None:
            job, kwargs = msg
            self.ex._fork_job(self.wid, job, kwargs or {})

    def close(self) -> None:
        pass


class ForkServerExecutor(ResourceQueueExecutor):
    def __enter__(self) -> "ForkServerExecutor":
        super().__enter__()
        self._ctx = multiprocessing.get_context("forkserver")
        # Ignored when the fork server already runs (an earlier session in this process).
        self._ctx.set_forkserver_preload(PRELOAD)
        self._child_conns: dict[int, Connection] = {}
        self._deadlines: dict[int, tuple[float, float]] = {}
        # Nothing is ever sent; the write end closing is the message.
        self._alive_r, self._alive_w = Pipe(duplex=False)
        self._inherit = {"env": dict(os.environ), "cwd": os.getcwd(), "sys_path": list(sys.path)}
        return self

    def __exit__(self, *args: Any) -> None:
        super().__exit__(*args)
        for conn in self._child_conns.values():
            conn.close()
        self._child_conns.clear()
        self._alive_r.close()
        self._alive_w.close()

    def _shutdown_workers(self) -> None:
        busy = [self.workers[w]["proc"] for w in self.busy_workers if self.workers[w]["proc"]]
        if busy:
            with ThreadPoolExecutor(max_workers=len(busy)) as pool:
                for proc in busy:
                    pool.submit(procutil.kill_process_tree, proc.pid)
        for slot in self.workers:
            self._reap(slot["id"])
        self.idle_workers.clear()
        self.busy_workers.clear()

    def _start_worker(self, wid: int | None = None) -> int:
        """A new slot: a pipe and no process until a job is dispatched to it."""
        if wid is None:
            wid = len(self.workers)
        parent_conn, child_conn = Pipe(duplex=False)
        slot = {"id": wid, "task_q": _Dispatch(self, wid), "proc": None}
        if wid < len(self.workers):
            self.worker_connections[wid].close()
            self._child_conns[wid].close()
            self.worker_connections[wid] = parent_conn
            self.workers[wid] = slot
        else:
            self.worker_connections.append(parent_conn)
            self.workers.append(slot)
        self._child_conns[wid] = child_conn
        return wid

    def _fork_job(self, wid: int, job: BaseJob, kwargs: dict[str, Any]) -> None:
        self._reap(wid)
        proc = self._ctx.Process(
            target=_run_job,
            args=(
                self.executor,
                bytes(ForkingPickler.dumps(job)),
                self._child_conns[wid],
                wid,
                self._alive_r,
                self._inherit,
                self._store["logging_queue"],
                self._store["config_snapshot"],
            ),
            kwargs=kwargs,
        )
        proc.start()
        self.workers[wid]["proc"] = proc
        self._deadlines[wid] = _watchdog(job)

    def _reap(self, wid: int) -> None:
        proc = self.workers[wid]["proc"]
        if proc is None:
            return
        try:
            proc.join(timeout=1.0)
            if not proc.is_alive():
                proc.close()
        except ValueError:  # already closed
            pass
        self.workers[wid]["proc"] = None

    def _check_finished_processes(self) -> None:
        super()._check_finished_processes()
        now = time.time()
        for wid, job_id in list(self.busy_workers.items()):
            proc = self.workers[wid]["proc"]
            if proc is None:
                continue
            if not proc.is_alive():
                if self.worker_connections[wid].poll(0):
                    continue  # its last events are unread; read them on the next pass
                exitcode = proc.exitcode
                self._reap(wid)
                self._handle_worker_payload(
                    {"job_id": job_id, "worker_id": wid, "event": "job_died", "exitcode": exitcode}
                )
                continue
            deadline, budget = self._deadlines[wid]
            if now > deadline:
                logger.warning("Terminating job %s: watchdog deadline passed", short_id(job_id))
                procutil.kill_process_tree(proc.pid, grace=max(procutil.kill_grace_period(), 30))
                self._reap(wid)
                self._handle_worker_payload(
                    {"job_id": job_id, "worker_id": wid, "event": "job_timeout", "timeout": budget}
                )

    def _retire_and_restart_worker(self, wid: int) -> None:
        self._reap(wid)
        self._start_worker(wid)
        self.busy_workers.pop(wid, None)
        if wid not in self.idle_workers:
            self.idle_workers.append(wid)


def _watchdog(job: BaseJob) -> tuple[float, float]:
    """The deadline past which the parent kills *job*, and the timeout it reports.

    The same budget and grace as the base executor's worker watchdog.
    """
    import os

    budget = config.timeout_multiplier() * job.timeout
    try:
        if (declared := job.watchdog_timeout()) is not None:
            budget = max(budget, float(declared))
    except Exception as e:
        logger.debug("watchdog_timeout() failed for %s: %s", short_id(job.id), e)
    grace = float(
        os.getenv("CANARY_WORKER_WATCHDOG_GRACE", str(max(300.0, min(1800.0, 0.10 * budget))))
    )
    return time.time() + budget + grace, budget
