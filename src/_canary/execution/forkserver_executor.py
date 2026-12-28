# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Experimental: run each job in one process forked from a preloaded fork server.

:class:`~_canary.execution.queue_executor.ResourceQueueExecutor` keeps a long-lived
spawned worker per concurrent job, and each worker forks a job process: two Python
processes per running job.  Here each session starts a fork server that loads its
configuration and plugins (:mod:`~_canary.execution.forkserver_preload`) and runs no job.
Each job is a fresh process forked from it that reports to the parent directly, so a
running job costs one Python process.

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
import pickle  # nosec B403
import signal
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from multiprocessing import forkserver
from multiprocessing.connection import Connection
from multiprocessing.connection import Pipe
from typing import Any
from typing import cast

from ..core.job import BaseJob
from ..core.jobspec import short_id
from ..util import logging
from ..util import procutil
from . import forkserver_preload
from . import queue_executor
from .queue_executor import JobFunctor
from .queue_executor import ResourceQueueExecutor
from .queue_executor import watchdog_limits

logger = logging.get_logger(__name__)


def available() -> bool:
    return "forkserver" in multiprocessing.get_all_start_methods()


def _stop_server() -> None:
    """Stop this process's fork server without waiting for the processes forked from it."""
    server: Any = forkserver._forkserver  # type: ignore[attr-defined]
    if server._forkserver_pid is not None:
        os.kill(server._forkserver_pid, signal.SIGKILL)
    server._stop()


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


def _run_job(
    executor: Any,
    job: BaseJob,
    conn: Connection,
    wid: int,
    alive: Connection,
    logging_queue: Any,
    config_snapshot: dict[str, Any],
    **kwargs: Any,
) -> None:
    _watch_canary(alive)
    events = cast(Any, _SlotEvents(conn, job.id, wid))
    # Python restarts a fork server that died, without the configuration; the job loads it.
    snapshot = queue_executor._LOADED_SNAPSHOT or config_snapshot
    JobFunctor()(executor, job, events, logging_queue, snapshot, **kwargs)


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
        self._start_server()
        self._child_conns: dict[int, Connection] = {}
        self._deadlines: dict[int, tuple[float, float]] = {}
        # Nothing is ever sent; the write end closing is the message.
        self._alive_r, self._alive_w = Pipe(duplex=False)
        return self

    def __exit__(self, *args: Any) -> None:
        super().__exit__(*args)
        for conn in self._child_conns.values():
            conn.close()
        self._child_conns.clear()
        self._alive_r.close()
        self._alive_w.close()
        _stop_server()

    def _start_server(self) -> None:
        """Replace the process's fork server with one that loads this session's configuration."""
        with tempfile.NamedTemporaryFile(prefix="canary-", delete=False) as file:
            pickle.dump(self._store["config_snapshot"], file)
        _stop_server()
        # Each job imports __main__ again, unless the server did; Python before 3.13 leaves
        # it out, so what canary's own __main__ imports is named too.
        forkserver.set_forkserver_preload(
            ["__main__", forkserver_preload.__name__, "_canary.main"]
        )
        os.environ[forkserver_preload.SNAPSHOT_ENV] = file.name
        try:
            forkserver.ensure_running()
        finally:
            del os.environ[forkserver_preload.SNAPSHOT_ENV]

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
                job,
                self._child_conns[wid],
                wid,
                self._alive_r,
                self._store["logging_queue"],
                self._store["config_snapshot"],
            ),
            kwargs=kwargs,
        )
        proc.start()
        self.workers[wid]["proc"] = proc
        budget, grace = watchdog_limits(job)
        self._deadlines[wid] = (time.time() + budget + grace, budget)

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
