# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
import copy
import dataclasses
import datetime
import time
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any
from typing import Sequence
from typing import cast

import _canary.util.json_helper as json
import canary
from _canary.core.execspace import ExecutionSpace
from _canary.core.job import BaseJob
from _canary.core.job import JobPhase
from _canary.core.job import JobState
from _canary.core.status import Status
from _canary.history import estimate_runtime
from _canary.util.multiprocessing import SimpleQueue
from _canary.util.serialize import serialize

from .status import BatchStatus
from .walltime import pinned_wall_seconds

if TYPE_CHECKING:
    import hpc_connect

    from _canary.resource_pool.rpool import NodeRequest

    from .batchexec import HPCConnectRunner

logger = canary.get_logger(__name__)

#: Safety penalty applied to the batch makespan upper bound when sizing the
#: scheduler wall limit.  Covers per-batch overhead the bound does not model
#: (environment setup, job startup, result collection, filesystem latency).
BATCH_WALL_PENALTY: float = 1.25

#: Floor, in seconds, on every automatic scheduler wall limit.  A batch also pays for
#: allocation, environment setup and starting ``canary_hpc.exec`` -- seconds to minutes on
#: a network filesystem -- so a batch of fast jobs (whose history estimates are near zero)
#: would otherwise get a wall limit, and a 2x backstop, shorter than its own startup.
MIN_BATCH_WALL: float = 300.0


def automatic_wall_limit(jobs: "Sequence[canary.Job]", *, upper_bound: float | None) -> float:
    """Return the scheduler wall limit canary requests for ``jobs`` when none is pinned.

    See :meth:`TestBatch.wall_limit`.  ``upper_bound`` is the packer's makespan
    upper bound; when it is unknown, the jobs are assumed to run one after another.  The
    result is never less than ``MIN_BATCH_WALL``.
    """
    multiplier = canary.config.timeout_multiplier()
    if len(jobs) == 1:
        wall = multiplier * float(jobs[0].timeout)
    else:
        serial_ceiling = multiplier * float(sum(job.timeout for job in jobs))
        if upper_bound is None:
            upper_bound = float(sum(estimate_runtime(job) for job in jobs))
        wall = min(BATCH_WALL_PENALTY * float(upper_bound), serial_ceiling)
    return max(wall, MIN_BATCH_WALL)


@dataclasses.dataclass
class BatchSpec:
    layout: str
    jobs: list[canary.Job]
    dependencies: list["BatchSpec"] = dataclasses.field(default_factory=list)
    #: Packing estimate of the batch makespan (a lower bound, used to balance batches).
    estimated_runtime: float | None = None
    #: Non-optimistic upper bound on the batch makespan, used to size the
    #: scheduler wall limit.
    runtime_upper_bound: float | None = None
    schedule_metadata: dict[str, Any] = dataclasses.field(default_factory=dict)
    id: str = dataclasses.field(init=False)
    session: str = dataclasses.field(init=False)
    rparameters: dict[str, int] = dataclasses.field(init=False)
    exclusive: bool = dataclasses.field(init=False, default=False)

    def __post_init__(self) -> None:
        import uuid

        self.id = str(uuid.uuid4())
        self.session = cast(str, self.jobs[0].workspace.session)
        # 1 CPU and not GPUs needed to submit this batch and wait for scheduler
        self.rparameters = {"cpus": 1, "gpus": 0}

    def __len__(self) -> int:
        return len(self.jobs)

    def required_resources(self) -> list["NodeRequest"]:
        from _canary.resource_pool.rpool import NodeRequest

        node_request = NodeRequest()
        node_request.add("cpus", 1)
        return [node_request]


def launch_in_sessions(batches: "Sequence[TestBatch]", sessions_dir: Path) -> None:
    """Give each batch a new session to run its jobs in, and move the jobs there.

    The jobs' directories, and so their lock files, are then where the batch's session
    puts them, for this process to read when the batch ends.
    """
    from _canary.engine.engine import move_to_session
    from _canary.workspace.session import new_session_name

    taken: set[str] = set()
    for batch in batches:
        while (name := new_session_name()) in taken:
            pass
        taken.add(name)
        batch.child_session = name
        for job in batch.jobs:
            move_to_session(job, sessions_dir / name)


def close_sessions(batches: "Sequence[TestBatch]") -> None:
    """End the ``session.lock`` of each batch session its batch did not end: one it never
    started (it was not submitted, or failed before canary ran), whose jobs this process gave
    a status, or one whose canary was killed with the batch."""
    from _canary.workspace.session import Session

    now = datetime.datetime.now()
    for batch in batches:
        if not batch.child_session or not batch.jobs:
            continue
        prefix = batch.jobs[0].workspace.root
        lockfile = prefix / "session.lock"
        try:
            if lockfile.exists():
                data = json.loads(lockfile.read_text())
                if data.get("finished_on") is None:
                    data.update(state="crashed", error="its batch ended before it did")
                    data["finished_on"] = now.isoformat()
                    json.safesave(lockfile, data, indent=2)
                continue
            session = Session(
                name=batch.child_session,
                jobs=list(batch.jobs),
                prefix=prefix,
                parent={"session": batch.session, "job": batch.id},
            )
            session.started_on = session.finished_on = now
            session.error = "its batch did not start it"
            session.returncode = 1
            session.save()
        except Exception:
            logger.exception("Failed to end the session of batch %s", batch.id[:7])


def pack_session(batch: "TestBatch") -> None:
    """Pack the journal of *batch*'s session.  Called once the scheduler has reported the
    batch's job ended, so every process that wrote the session, on any host, has exited."""
    from _canary.core import jobjournal
    from _canary.persistence.journal_index import JournalIndex

    if not batch.child_session or not batch.jobs:
        return
    try:
        directory = jobjournal.journal_dir(batch.jobs[0])
        if directory is not None:
            index = JournalIndex(directory.parent / "workspace.sqlite3", directory)
            index.finish_session(batch.child_session, other_hosts=True)
    except Exception:
        logger.exception("Failed to pack the session of batch %s", batch.id[:7])


class TestBatch(BaseJob):
    """A batch of jobs

    Args:
      jobs: The list of jobs in this batch

    """

    def __init__(
        self,
        spec: BatchSpec,
        workspace: ExecutionSpace,
        dependencies: list["TestBatch"] | None = None,
        backend_supports_dependencies: bool = False,
    ) -> None:
        super().__init__()
        self.spec = spec
        self.jobs = spec.jobs
        self.status: BatchStatus = BatchStatus(self.jobs)  # type: ignore[assignment]
        self.session = self.spec.session
        self.workspace = workspace
        self.lockfile = self.workspace.joinpath("batch.lock")
        self.script = "submit.sh"
        self.stdout = "canary-out.txt"
        self.runtime: float = self.find_approximate_runtime()
        self.state = JobState()
        self._allocation: dict[str, Any] = {"metadata": {}, "resources": {}, "state": "inactive"}
        self.jobid: str | None = None
        self.variables = {"CANARY_BATCH_ID": str(self.spec.id)}
        self.dependencies: list["TestBatch"] = dependencies or []
        self.backend_supports_dependencies = backend_supports_dependencies
        #: When the scheduler (not canary) ended the allocation for a knowable
        #: reason -- e.g. it hit the Slurm ``--time`` wall (state ``TIMEOUT``) --
        #: this holds a short human-readable explanation.  It is used to give
        #: jobs that did not finish an actionable status reason instead of the
        #: generic "batch finished before job produced a final result".
        self.scheduler_termination: str | None = None
        #: Raw scheduler submit options attached to this batch by
        #: ``canary_hpc_batch_setup`` plugins.  Combined with the global submit
        #: arguments at submission time (the global/command-line options take
        #: precedence on conflicting flags).
        self.submit_options: list[str] = []
        #: Name of the hpc_connect backend the batch was submitted with.
        self.backend_name: str | None = None
        #: The session the batch runs its jobs in (:func:`launch_in_sessions`).
        self.child_session: str | None = None

    def add_submit_option(self, *args: str) -> None:
        """Append raw scheduler submit option(s) for this batch.

        The strings are passed through to the scheduler unmodified (e.g.
        ``batch.add_submit_option("--time=5m", "--partition=short,batch")``).
        """
        self.submit_options.extend(args)

    def __iter__(self):
        return iter(self.jobs)

    def __len__(self) -> int:
        return len(self.jobs)

    def __str__(self) -> str:
        p = [f"id={self.id[:7]}"]
        if self.jobid:
            p.append(f"jobid={self.jobid}")
        return f"TestBatch({','.join(p)})"

    def __repr__(self) -> str:
        job_repr: str
        if len(self.jobs) <= 3:
            job_repr = ",".join(repr(job) for job in self.jobs)
        else:
            job_repr = f"{self.jobs[0]!r},{self.jobs[1]!r},...,{self.jobs[-1]!r}"
        return f"TestBatch({job_repr})"

    @property
    def id(self) -> str:
        return self.spec.id

    def display_name(self, **kwargs: Any) -> str:
        name = str(self)
        if not kwargs.get("status"):
            return name
        if self.state.is_running() or self.state.is_pending():
            return f"{name} ({len(self)} {self.state.phase.value})"
        else:
            combined_stat = self._combined_status()
            return f"{name} ({combined_stat})"

    def identity_label(self) -> str:
        return "batch"

    def result_label(self) -> str:
        return self.status.display_name()

    @property
    def cpus(self) -> int:
        return self.spec.rparameters["cpus"]

    @property
    def gpus(self) -> int:
        return self.spec.rparameters["gpus"]

    @property
    def cpu_ids(self) -> list[str]:
        return [str(_["id"]) for _ in self.resources.get("cpus", [])]

    @property
    def gpu_ids(self) -> list[str]:
        return [str(_["id"]) for _ in self.resources.get("gpus", [])]

    def nodes_required(self) -> int:
        """Return number of scheduler nodes required to run jobs in this batch.

        With the NodeRequest layout, node count is explicit:

            len(job.required_resources())

        """
        node_count = 1
        for job in self:
            node_count = max(node_count, len(job.required_resources()))
        return node_count

    def on_finish(self, at: float | None = None) -> None:
        super().on_finish(at=at)

    def find_approximate_runtime(self) -> float:
        """Return the packing estimate of the batch runtime (used for display and balance)."""
        if self.spec.estimated_runtime is not None:
            return float(self.spec.estimated_runtime)

        if len(self.jobs) == 1:
            return estimate_runtime(self.jobs[0])

        # Fallback for BatchSpec objects not produced by the schedule packer.
        # Serial time is conservative
        return float(sum(estimate_runtime(job) for job in self.jobs))

    def runtime_upper_bound(self) -> float:
        """Return a non-optimistic upper bound on the time needed to run every job.

        Computed by the packer (see ``schedulepack.makespan_upper_bound``).  For
        a batch that was not produced by the packer, fall back to running the
        jobs one after another, which can never be exceeded.
        """
        if self.spec.runtime_upper_bound is not None:
            return float(self.spec.runtime_upper_bound)
        return float(sum(estimate_runtime(job) for job in self.jobs))

    @property
    def timeout(self) -> float:
        return self.wall_limit()

    @property
    def queue_timeout(self) -> float:
        return canary.config.get_timeout("queue") or (4.0 * 60.0 * 60.0)

    def total_timeout(self) -> float:
        return self.queue_timeout + self.wall_limit()

    def watchdog_timeout(self) -> float | None:
        """Worst-case lifetime: scheduler queue wait plus canary's 2x-wall backstop.

        The batch runner enforces both the queue timeout and the run timeout
        itself (and cancels the scheduler job when they expire); the worker
        watchdog must not fire before those do, in particular while the batch
        is still waiting in the scheduler queue.
        """
        try:
            submit_args = self._watchdog_submit_args()
            wall = float(self.wall_limit(submit_args))
        except Exception:
            wall = float(self.wall_limit())
        return float(self.queue_timeout) + 2.0 * wall

    def _watchdog_submit_args(self) -> "list[str] | None":
        args: list[str] = list(self.submit_options)
        if extra := canary.config.getoption("hpc_submit_args"):
            args.extend(extra)
        return args or None

    def pinned_wall_limit(self, submit_args: "Sequence[str] | None" = None) -> float | None:
        """Return a wall limit pinned by the user with ``--time``/``--time-limit``, if any.

        ``submit_args`` lets the caller supply the fully-merged scheduler options
        (per-batch options + global command-line options) so that a per-batch
        ``--time`` is honored.  When not provided, fall back to the global
        command-line submit args only.
        """
        if submit_args is None:
            submit_args = canary.config.getoption("hpc_submit_args")
        # Shared with batchexec diagnostics so the two can never disagree.  An
        # invalid value raises WallTimeError rather than being misread (e.g.
        # ``30:00`` was previously parsed as 2e-6 s).
        return pinned_wall_seconds(submit_args)

    def wall_limit(self, submit_args: "Sequence[str] | None" = None) -> float:
        """Return the scheduler wall limit, in seconds, to request for this batch.

        A wall limit pinned with ``--time`` always wins.  Otherwise:

        * A single-job batch gets the job's own hard limit, its timeout times the
          timeout multiplier: the job is killed at that point, so the batch can never
          need longer.
        * A multi-job batch gets ``BATCH_WALL_PENALTY`` times the packer's
          upper bound on its makespan.  The per-job runtime estimates feeding
          that bound are already conservative, so the timeout multiplier is not
          applied here.  The result is capped at the time it would take to run
          every job to its hard limit, one after another.

        Either way the automatic limit is at least ``MIN_BATCH_WALL`` (5 minutes): the
        batch's own startup must fit too.
        """
        if (pinned := self.pinned_wall_limit(submit_args)) is not None:
            return pinned
        return automatic_wall_limit(self.jobs, upper_bound=self.runtime_upper_bound())

    def estimated_runtime(self, submit_args: "Sequence[str] | None" = None) -> float:
        """Deprecated alias of :meth:`wall_limit`."""
        return self.wall_limit(submit_args)

    @property
    def resources(self) -> dict[str, list[dict]]:
        """resources is of the form::

          resources[type] = [{"id": str, "slots": int}]

        If the test required 2 cpus and 2 gpus, resources would look like::

          resources = {
              "cpus": [{"id": "1", "slots": 1}, {"id": "2", "slots": 1}],
              "gpus": [{"id": "1", "slots": 1}, {"id": "2", "slots": 1}],
          }

        """
        return {} if self._allocation["state"] == "inactive" else self._allocation["resources"]

    @property
    def allocation(self) -> dict[str, dict]:
        return self._allocation

    def assign_resources(self, arg: dict[str, dict]) -> None:
        self._allocation.clear()
        self._allocation.update(copy.deepcopy(arg))
        self._allocation.setdefault("metadata", {})
        self._allocation.setdefault("resources", {})
        self._allocation["state"] = "active" if self._allocation["resources"] else "inactive"

    def free_resources(self) -> dict[str, dict]:
        if self._allocation.get("state") != "active":
            return {"metadata": {}, "resources": {}}
        freed = copy.deepcopy(self._allocation)
        freed.pop("state")
        self._allocation["state"] = "inactive"
        return freed

    def required_resources(self) -> list["NodeRequest"]:
        return self.spec.required_resources()

    def dependency_batches_submitted(self) -> bool:
        return all(d.jobid is not None for d in self.dependencies)

    def dependency_batches_complete(self) -> bool:
        return all(d.state.is_done() for d in self.dependencies)

    def dependency_jobs_complete(self) -> bool:
        return all(all(c.state.is_done() for c in d.jobs) for d in self.dependencies)

    def refresh_readiness(self) -> None:
        # If we're already done/running, nothing to do.
        if self.state.is_done() or self.state.is_running():
            return
        # If backend supports deps, batch becomes "ready" once deps are submitted (or complete).
        # Otherwise must wait for deps complete.
        if not self.dependencies:
            return  # ready immediately
        if self.backend_supports_dependencies:
            # ready to submit when dependencies have jobids OR are complete
            if self.dependency_batches_submitted() or self.dependency_batches_complete():
                return
        else:
            # no backend deps => must wait for complete
            if self.dependency_batches_complete():
                return
        # not ready yet; remain pending
        return

    def is_runnable(self) -> bool:
        if self.state.is_done():
            return False
        if self.status.is_skipped():
            return False
        # Nothing else makes a batch permanently unrunnable today
        return True

    def is_ready(self) -> bool:
        if self.state.is_done() or self.state.is_running():
            return False
        if not self.is_runnable():
            return False
        if not self.dependencies:
            return True
        if self.backend_supports_dependencies:
            return self.dependency_batches_submitted() or self.dependency_batches_complete()
        else:
            return self.dependency_batches_complete()

    def run(self, backend: "hpc_connect.Backend", queue: SimpleQueue) -> None:
        logger.debug(
            "Running batch %s  jobs=%d  workspace=%s",
            self.id[:7],
            len(self.jobs),
            self.workspace.dir,
        )
        runner: "HPCConnectRunner" = canary.config.pluginmanager.hook.canary_hpc_batch_runner(
            backend=backend, batch=self
        )
        rc: int | None = -1
        failure_reason: str | None = None
        self.backend_name = getattr(backend, "name", None)

        try:
            import hpc_connect

            hpc_connect.config.export()
            logger.debug(
                "Submitting batch %s  est_runtime=%.1fs  deps=%d",
                self.id[:7],
                self.runtime,
                len(self.dependencies),
            )

            now = time.time()
            self.on_submit(at=now)
            queue.put({"event": "job_submitted", "timestamp": now})

            rc = runner.execute(self, queue=queue)
            pack_session(self)

        except Exception as e:
            logger.exception(f"Failed to run batch {self}")
            failure_reason = f"Batch execution failed: {e}"
            self.fail_preflight(failure_reason)
            rc = 1

        finally:
            if rc is None:
                rc = 1

            now = time.time()
            self.timekeeper.maybe_close(at=now)

            self.refresh()
            self.finalize_status_from_child_jobs()
            self.state.phase = JobPhase.DONE

            # Log completion with timing breakdown
            total = self.timekeeper.total()
            submitted = self.timekeeper._submitted
            started = self.timekeeper._started
            queue_wait = (started - submitted) if submitted > 0 and started > 0 else None
            running = (now - started) if started > 0 else None
            n_success = sum(1 for j in self.jobs if j.status.is_success())
            n_fail = len(self.jobs) - n_success
            logger.debug(
                "Batch %s done: rc=%s  jobs=%d (pass=%d fail=%d)"
                "  total=%.1fs  queue_wait=%s  running=%s",
                self.id[:7],
                rc,
                len(self.jobs),
                n_success,
                n_fail,
                total,
                f"{queue_wait:.1f}s" if queue_wait is not None else "?",
                f"{running:.1f}s" if running is not None else "?",
            )

            # Mark allocation as released before the final save so that
            # batch.lock reflects the correct state.  free_resources() will
            # also be called by the ResourceQueue after run() returns, but
            # that write happens outside this subprocess — ensuring we record
            # "inactive" here prevents a stuck "active" state if that later
            # write doesn't reach disk (e.g. worker process dies after return).
            self._allocation["state"] = "inactive"

            try:
                self.save()
            except Exception:
                logger.exception(f"Failed to save batch {self}")

    def getstate(self) -> dict[str, Any]:
        data: dict[str, Any] = {}
        data[self.id] = {
            "status": self.status.base,
            "timekeeper": self.timekeeper,
            "state": self.state,
        }
        for job in self.jobs:
            if job.state.is_pending():
                job.status = Status.BROKEN(reason=f"{job.state=} after execution of batch")
            elif job.state.is_running():
                job.status = Status.CANCELLED(reason=f"{job.state=} after execution of batch")
            elif job.state.is_finishing():
                job.status = Status.CANCELLED(reason=f"{job.state=} after execution of batch")
            data[job.id] = {"status": job.status, "timekeeper": job.timekeeper, "state": job.state}
        return data

    def setstate(self, data: dict[str, Any]):
        """Update my state.

        Called by the resource queue executor with the results put into the multiprocessing queue
        after a run

        """
        if mydata := data.pop(self.id, None):
            if stat := mydata.get("status"):
                self.status.set_base(
                    category=stat.category, outcome=stat.outcome, reason=stat.reason, code=stat.code
                )
            if st := mydata.get("state"):
                self.state.phase = st.phase
            if timekeeper := mydata.get("timekeeper"):
                self.timekeeper.sync(timekeeper)
        for job in self.jobs:
            if d := data.get(job.id):
                job.setstate(d)
        self.save()

    def fail_preflight(self, reason: str, *, child_reasons: dict[str, str] | None = None) -> None:
        now = time.time()
        self.timekeeper.close(at=now)
        self.state.phase = JobPhase.DONE
        self.status.set_base(outcome="FAILED", reason=reason)
        child_reasons = child_reasons or {}
        for job in self.jobs:
            if job.state.is_done() and not job.status.is_unset():
                continue
            job_reason = child_reasons.get(job.id)
            if job_reason is None:
                job_reason = f"Batch was not submitted because preflight failed: {reason}"
            job.state.phase = JobPhase.DONE
            job.set_status(outcome="BROKEN", reason=job_reason)
            job.timekeeper.close(at=now)
            try:
                job.save()
            except Exception:
                logger.exception(f"Failed to save preflight-failed job {job.id[:7]}")
        try:
            self.save()
        except Exception:
            logger.exception(f"Failed to save preflight-failed batch {self.id[:7]}")

    def finish(self) -> None:
        pass

    def refresh(self) -> None:
        deadline = time.monotonic() + 1.0
        while True:
            for job in self:
                job.refresh()
            unfinished = [
                job for job in self.jobs if not job.state.is_done() or job.status.is_unset()
            ]
            if not unfinished or time.monotonic() >= deadline:
                break
            time.sleep(0.25)

    def finalize_status_from_child_jobs(self) -> None:
        now = time.time()

        # Cross-batch dependencies may have been finalized by another batch. Refresh
        # dependency lockfiles before deciding whether this job is dependency-blocked.
        for job in self.jobs:
            for dep in job.dependencies:
                try:
                    dep.job.refresh()
                except Exception:
                    logger.debug(
                        "Failed to refresh dependency %s for job %s",
                        dep.job.id[:7],
                        job.id[:7],
                        exc_info=True,
                    )

        for job in self.jobs:
            try:
                job.refresh_readiness()
            except Exception:
                logger.debug("Failed to refresh readiness for %s", job.id[:7], exc_info=True)

        unfinished = [job for job in self.jobs if not job.state.is_done() or job.status.is_unset()]

        if unfinished:
            if self.scheduler_termination:
                unfinished_reason = (
                    f"Did not complete: {self.scheduler_termination}. "
                    f"{len(unfinished)} of {len(self.jobs)} jobs in the batch did not finish."
                )
            else:
                unfinished_reason = "Batch finished before job produced a final result"
            for job in unfinished:
                # refresh_readiness may have marked some jobs BLOCKED.
                if job.state.is_done() and not job.status.is_unset():
                    continue

                job.state.phase = JobPhase.DONE
                job.set_status(outcome="BROKEN", reason=unfinished_reason)

                batch_submitted = self.timekeeper._submitted
                job.timekeeper.maybe_open(at=batch_submitted if batch_submitted > 0 else now)
                job.timekeeper.maybe_start(at=now)
                job.timekeeper.maybe_close(at=now)

                try:
                    job.save()
                except Exception:
                    logger.debug("Failed to save finalized child job %s", job.id[:7], exc_info=True)

        base = self.status.base
        if base.is_failure() and base.reason:
            return

        if any(not job.state.is_done() or job.status.is_unset() for job in self.jobs):
            if self.scheduler_termination:
                reason = f"One or more jobs did not complete: {self.scheduler_termination}"
            else:
                reason = "One or more jobs in batch did not produce a final result"
            self.status.set_base(outcome="FAILED", reason=reason)
        elif all(job.status.is_success() for job in self.jobs):
            self.status.set_base(outcome="SUCCESS")
        else:
            self.status.set_base(outcome="FAILED", reason="One or more jobs did not pass")

    def _combined_status(self) -> str:
        """Return a string like

        1 success, 2 fail, 3 timeout

        """
        stat: dict[str, int] = {}
        for job in self.jobs:
            stat[job.status.category] = stat.get(job.status.category, 0) + 1
        parts: list[str] = []
        for name, n in stat.items():
            parts.append("%d %s" % (n, name))
        return ", ".join(parts)

    def times(self) -> tuple[float | None, float | None, float | None]:
        """Return total, running, and time in queue"""

        def started(job):
            t = job.timekeeper._started
            return None if t < 0 else datetime.datetime.fromtimestamp(t)

        def finished(job):
            t = job.timekeeper._finished
            return None if t < 0 else datetime.datetime.fromtimestamp(t)

        total_duration = self.timekeeper.total()
        duration: float | None = total_duration if total_duration > 0 else None
        running: float | None = None
        time_in_queue: float | None = None
        started_on = [started(job) for job in self.jobs]
        finished_on = [finished(job) for job in self.jobs]
        if any(started_on) and any(finished_on):
            ti = min(dt for dt in started_on if dt)
            tf = max(dt for dt in finished_on if dt)
            running = (tf - ti).total_seconds()
            if duration is not None and running is not None:
                time_in_queue = max(duration - running, 0)
        return duration, running, time_in_queue

    def report(self) -> dict[str, Any]:
        """How the batch is doing: the ``batch.lock`` fields recomputed on every save."""
        tk = self.timekeeper

        def iso(t: float) -> str | None:
            return None if t < 0 else datetime.datetime.fromtimestamp(t).isoformat()

        if tk._finished >= 0:
            state = "finished"
        elif tk._started >= 0:
            state = "running"
        elif tk._submitted >= 0:
            state = "queued"
        else:
            state = "pending"
        total, running, queued = self.times()
        report: dict[str, Any] = {
            "state": state,
            "scheduler": {
                "backend": self.backend_name,
                "jobid": self.jobid,
                "termination": self.scheduler_termination,
            },
            "times": {
                "submitted_on": iso(tk._submitted),
                "started_on": iso(tk._started),
                "finished_on": iso(tk._finished),
                "queued": queued,
                "running": running,
                "total": total,
            },
            "summary": None,
        }
        if state == "finished":
            report["summary"] = {
                "total": len(self.jobs),
                "outcomes": dict(sorted(Counter(j.status.outcome.name for j in self.jobs).items())),
                "not_passed": [
                    {
                        "id": job.id,
                        "name": job.name,
                        "outcome": job.status.outcome.name,
                        "reason": job.status.reason,
                        "exec_path": str(job.workspace.path),
                    }
                    for job in self.jobs
                    if not job.status.is_success()
                ],
            }
        return report

    @staticmethod
    def loadconfig(workspace: str) -> dict[str, Any]:
        file = Path(workspace) / "batch.lock"
        return json.loads(file.read_text())

    def setup(self) -> None:
        self.lockfile.parent.mkdir(parents=True, exist_ok=True)
        config = {
            "id": self.id,
            "session": self.session,
            "child_session": self.child_session,
            "jobs": [{"id": job.id, "name": job.name} for job in self],
            "files": {"script": str(self.script), "stdout": str(self.stdout)},
            "estimated_runtime": self.runtime,
            "schedule_metadata": self.spec.schedule_metadata,
            "status": serialize(self.status)["base"],
            "timekeeper": serialize(self.timekeeper),
            "measurements": serialize(self.measurements),
            "allocation": serialize(self.allocation),
            **self.report(),
        }
        self.lockfile.write_text(json.dumps(config, indent=2))
        return

    def save(self, children: bool = True):
        # The batch subprocess finalizes concurrently with the parent session.
        # If the parent removed this batch's directory (e.g. a workspace wipe),
        # there is nothing to persist to; skip rather than crash on the write.
        if not self.lockfile.parent.exists():
            logger.debug("Skipping save for %s: batch directory no longer exists", self)
            return
        try:
            cfg = json.loads(self.lockfile.read_text())
        except FileNotFoundError:
            logger.debug("Skipping save for %s: batch lockfile no longer exists", self)
            return
        cfg["status"] = serialize(self.status)["base"]
        cfg["timekeeper"] = serialize(self.timekeeper)
        cfg["measurements"] = serialize(self.measurements)
        cfg["allocation"] = serialize(self.allocation)
        cfg.update(self.report())
        try:
            json.safesave(self.lockfile, cfg)
        except FileNotFoundError:
            # The batch directory was removed between the checks above and the
            # atomic replace.  Nothing left to persist to.
            logger.debug("Skipping save for %s: batch directory vanished mid-write", self)
            return
        if children:
            for job in self:
                job.save()

    def set_status(
        self,
        category: str | None = None,
        outcome: str | None = None,
        reason: str | None = None,
        code: int = -1,
    ) -> None:
        # apply to the batch's base status
        self.status.set_base(category=category, outcome=outcome, reason=reason, code=code)
