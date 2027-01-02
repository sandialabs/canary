# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
import dataclasses
import os
import signal
import sys
import time
from multiprocessing.connection import wait
from pathlib import Path
from typing import Any
from typing import Callable
from typing import Literal
from typing import NoReturn

from .. import config
from ..core import jobjournal
from ..core.job import BaseJob
from ..core.job import Job
from ..core.job import JobPhase
from ..core.jobspec import short_id
from ..events import Event
from ..events import EventBus
from ..events import project_job_event
from ..stop import SessionTerminated
from ..stop import StopExecution
from ..util import logging
from ..util import multiprocessing as mp
from ..util import procutil
from ..util.misc import boolean
from ..util.returncode import compute_returncode
from .broker import Broker
from .console import EventReporter
from .console import LiveReporter
from .queue import Busy
from .queue import Empty
from .queue import ResourceQueue

logger = logging.get_logger(__name__)

EventTypes = Literal["job_submitted", "job_staged", "job_started", "job_stopped", "job_finished"]


@dataclasses.dataclass(frozen=True)
class ExecutionEvent:
    name: str
    slot: "ExecutionSlot | None" = None
    payload: dict[str, Any] = dataclasses.field(default_factory=dict)


@dataclasses.dataclass(frozen=True)
class ProgressSnapshot:
    unit: str
    total: int
    submitted: int
    running: int
    finished: int
    queued: int


@dataclasses.dataclass
class ExecutionSlot:
    job: BaseJob
    qrank: int
    qsize: int
    #: When the job's process sent ``job_finished``; the slot is finished when the process exits.
    reported_at: float | None = None

    def on_submit(self, at: float | None = None) -> None:
        self.job.on_submit(at=at)

    def on_stage(self, at: float | None = None) -> None:
        self.job.on_stage(at=at)

    def on_start(self, at: float | None = None) -> None:
        self.job.on_start(at=at)

    def on_stop(self, at: float | None = None) -> None:
        self.job.on_stop(at=at)

    def on_finish(self, at: float | None = None) -> None:
        self.job.on_finish(at=at)


def watchdog_limits(job: BaseJob) -> tuple[float, float]:
    """The seconds *job* may run before the watchdog kills it, and the grace after that."""
    wall_limit = config.timeout_multiplier() * job.timeout
    # Jobs may declare a longer worst-case lifetime than their run timeout
    # (e.g. HPC batches: scheduler queue wait + 2x wall backstop) so the
    # watchdog never fires while they are legitimately waiting.
    budget = wall_limit
    try:
        if (declared := job.watchdog_timeout()) is not None:
            budget = max(wall_limit, float(declared))
    except Exception as e:
        logger.debug("watchdog_timeout() failed for %s: %s", short_id(job.id), e)
    grace = float(
        os.getenv("CANARY_WORKER_WATCHDOG_GRACE", str(max(300.0, min(1800.0, 0.10 * budget))))
    )
    return budget, grace


class ResourceQueueExecutor:
    """Runs the jobs of a queue, each in a process that the :class:`~.broker.Broker` starts."""

    def __init__(
        self,
        queue: ResourceQueue,
        executor: Callable,
        max_workers: int = -1,
        event_bus: EventBus | None = None,
        fail_fast: bool = False,
    ):
        self.max_workers = mp.max_workers(hint=max_workers)
        self.fail_fast = fail_fast
        self.queue: ResourceQueue = queue
        self.executor = executor
        self.event_bus = event_bus

        self.submitted: dict[str, ExecutionSlot] = {}
        self.running: dict[str, ExecutionSlot] = {}
        self.finished: dict[str, ExecutionSlot] = {}
        self.entered: bool = False
        self.started_on: float = -1.0
        self._store: dict[str, Any] = {}
        self.alogger = logging.AdaptiveDebugLogger(logger.name)
        self.listeners: list[Callable[[ExecutionEvent], None]] = []

        self.broker: Broker | None = None
        self.slots_by_id: dict[str, ExecutionSlot] = {}

    def live_reporting(self) -> bool:
        style = config.get("console_style") or {}
        live_reporting: bool = style.get("live", True)
        if config.get("debug"):
            live_reporting = False
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            live_reporting = False
        if "CANARY_LIVE" in os.environ and not boolean(os.environ["CANARY_LIVE"]):
            live_reporting = False
        elif os.getenv("CANARY_MAKE_DOCS"):
            live_reporting = False
        return live_reporting

    @property
    def inflight(self) -> dict[str, ExecutionSlot]:
        return self.submitted | self.running

    def progress_snapshot(self) -> ProgressSnapshot:
        unit = "job"
        if slot := next(iter(self.slots_by_id.values()), None):
            unit = slot.job.identity_label()
        total = len(self.queue.jobs())
        submitted = len(self.submitted)
        running = len(self.running)
        finished = len(self.finished)
        queued = max(0, total - submitted - running - finished)
        return ProgressSnapshot(
            unit=unit,
            total=total,
            submitted=submitted,
            running=running,
            finished=finished,
            queued=queued,
        )

    def add_listener(self, callback: Callable[[ExecutionEvent], None]) -> None:
        self.listeners.append(callback)

    def remove_listener(self, callback: Callable[[ExecutionEvent], None]) -> None:
        try:
            self.listeners.remove(callback)
        except ValueError:  # nosec B110
            pass

    def __enter__(self) -> "ResourceQueueExecutor":
        self._store.clear()
        self._start_mp_logging()
        self._store["config_snapshot"] = config.snapshot()
        self.entered = True
        self.started_on = time.time()
        return self

    def __exit__(self, *args):
        self.entered = False
        self.started_on = -1.0
        self._stop_broker()
        self._stop_mp_logging()

    def _stop_broker(self) -> None:
        if self.broker is not None:
            self.broker.stop()
            self.broker = None

    def _start_mp_logging(self) -> None:
        self._store["logging_queue"] = logging_queue = mp.Queue(-1, ctx=mp.get_context("spawn"))
        root = logging.get_logger("root")
        handlers: list[logging.builtin_logging.Handler] = []
        # The listener's stream handler must stay at INFO or above even when
        # -d is active.  The listener runs in the parent process in a daemon
        # thread that is *not* under LiveReporter's Rich console, so any
        # sub-INFO records it emits would write raw text directly to stderr
        # and corrupt the live table.  DEBUG records from job processes
        # are therefore routed only to the JSON log file (below), which is
        # the correct durable destination for per-job debug output.  -q still raises it.
        self._store["stream_level"] = level = logging.get_level()
        handlers.append(logging.stream_handler(max(logging.INFO, level)))
        for h in root.handlers:
            if isinstance(h, logging.FileHandler) and isinstance(
                h.formatter, logging.JsonFormatter
            ):
                f = Path(h.baseFilename).absolute()
                handlers.append(logging.json_file_handler(f, h.level))
                self._store.setdefault("json_file_handlers", []).append(f)
        listener = logging.QueueListener(logging_queue, *handlers, respect_handler_level=True)
        listener.start()
        self._store["logging_listener"] = listener
        root.handlers.clear()
        root.addHandler(logging.QueueHandler(logging_queue))

    def _stop_mp_logging(self) -> None:
        if listener := self._store.pop("logging_listener", None):
            listener.stop()
        logging.clear_handlers()
        logging.add_handler(logging.stream_handler(self._store.pop("stream_level", logging.INFO)))
        for file in self._store.pop("json_file_handlers", []):
            h = logging.json_file_handler(file)
            logging.add_handler(h)
        if logging_queue := self._store.pop("logging_queue", None):
            logging_queue.close()
            logging_queue.join_thread()

    def run(self, **kwargs: Any) -> int:
        if not self.entered:
            raise RuntimeError("ResourceQueueExecutor.run must be called in a context")

        logger.info(f"[bold]Starting[/] {len(self.queue)} jobs, at most {self.max_workers} at once")

        session_timeout = float(config.get("timeout:session", -1))
        qrank, qsize = 0, len(self.queue)
        start = time.time()

        def on_terminate(signum: int, frame: Any) -> None:
            raise SessionTerminated(signum)

        previous_handlers = procutil.install_termination_handlers(
            procutil.termination_signals(), on_terminate
        )
        try:
            return self._run(start, session_timeout, qrank, qsize, **kwargs)
        finally:
            procutil.restore_handlers(previous_handlers)

    def _run(
        self, start: float, session_timeout: float, qrank: int, qsize: int, **kwargs: Any
    ) -> int:
        reporter = LiveReporter(self) if self.live_reporting() else EventReporter(self)
        with reporter:
            drain = False
            while True:
                try:
                    if drain:
                        # Draining happens inside the ``try`` so that an interrupt,
                        # ``canary.kill`` or session timeout raised while waiting for
                        # the last jobs still goes through the cleanup handlers below.
                        self._wait_all(start, session_timeout, reporter=reporter)
                        break

                    if session_timeout >= 0.0 and time.time() - start > session_timeout:
                        self._time_out_session(session_timeout)

                    self._check_finished_processes()
                    self._check_for_leaks()
                    reporter.poll()

                    if len(self.inflight) >= self.max_workers:
                        self._wait_for_event()
                        continue

                    job = self.queue.get()
                    qrank += 1

                    slot = ExecutionSlot(job=job, qrank=qrank, qsize=qsize)
                    self.slots_by_id[job.id] = slot
                    self.submitted[job.id] = slot
                    self._start_job(job, kwargs)

                except Busy:
                    if not self.inflight:
                        pending = list(self.queue.pending())
                        reason = (
                            "Job could not be scheduled: no runnable job could acquire resources "
                            "or satisfy dependencies"
                        )
                        for job in pending:
                            if job.state.is_done():
                                continue
                            try:
                                job.set_status(outcome="BLOCKED", reason=reason)
                                job.state.phase = JobPhase.DONE
                                job.save()
                            except Exception:
                                logger.exception("Failed to mark blocked job %s", job.short_id)
                        break
                    self._wait_for_event()

                except Empty:
                    drain = True

                except CanaryKill:
                    self._interrupt_all()
                    self._check_for_leaks()
                    raise StopExecution("canary.kill found", signal.SIGTERM) from None

                except FailFast as e:
                    self._interrupt_all("Stopped by --fail-fast")
                    self._check_for_leaks()
                    code = compute_returncode(self.queue.jobs()) or 1
                    raise StopExecution(f"fail_fast: {e.job} did not pass", code) from None

                except KeyboardInterrupt as e:
                    reason = None
                    if isinstance(e, SessionTerminated):
                        reason = f"Session terminated by {e.signame}"
                    else:
                        logger.info("Stopping the jobs; Ctrl-C is ignored until this is done")
                    self._interrupt_all(reason)
                    self._check_for_leaks()
                    raise

        return compute_returncode(self.queue.jobs())

    def notify_listeners(self, event: ExecutionEvent) -> None:
        for cb in self.listeners:
            try:
                cb(event)
            except Exception:
                logger.exception("Execution listener failed for event %s", event.name)
        if self.event_bus is not None:
            self.event_bus.publish(Event(name=event.name, payload=self._event_payload(event)))

    @staticmethod
    def _event_payload(event: ExecutionEvent) -> dict[str, Any]:
        """Project the (slot,) notify args into a primitives-only bus payload.

        The internal listener path above still receives the live ``ExecutionSlot``;
        the bus gets a :class:`~_canary.events.JobEvent` so no runtime object
        crosses the interface boundary.  Returns an empty payload when there is
        no slot (e.g. session-level events).
        """
        payload: dict[str, Any] = dict(event.payload)
        slot = event.slot
        if slot is None:
            return payload
        job = getattr(slot, "job", None)
        if job is None:
            return payload
        job_event = project_job_event(
            job, qrank=getattr(slot, "qrank", -1), qsize=getattr(slot, "qsize", -1)
        )
        payload["job"] = job_event
        return payload

    def _start_job(self, job: BaseJob, kwargs: dict[str, Any]) -> None:
        if self.broker is None:
            self.broker = Broker(
                self.executor, self._store["logging_queue"], self._store["config_snapshot"]
            )
        self.broker.start_job(job, kwargs, stop_after=sum(watchdog_limits(job)))

    def _wait_for_event(self) -> None:
        """Wait up to 0.1 s for an event, so that the session timeout, the display and
        ``canary.kill`` are still checked."""
        if self.broker is not None:
            wait([self.broker.events, self.broker.process.sentinel], timeout=0.1)

    def _check_finished_processes(self) -> None:
        self._check_for_leaks()

        if Path("canary.kill").exists():
            Path("canary.kill").unlink()
            raise CanaryKill

        if (broker := self.broker) is None:
            return
        alive = broker.process.is_alive()  # checked first, so that all it sent is read
        while True:
            try:
                event = broker.events.recv() if broker.events.poll() else None
            except (EOFError, OSError):
                event, alive = None, False
            if event is None:
                break
            self._handle_event(event)
        if not alive:
            self._handle_dead_broker(broker)

    def _handle_dead_broker(self, broker: Broker) -> None:
        """Finish the running jobs, which end with the broker; the next job starts another."""
        logger.critical(f"The process that starts jobs died (exit code {broker.process.exitcode})")
        self.broker = None
        # The jobs' processes hold the pipe open until each has stopped its test and journaled.
        deadline = time.monotonic() + procutil.kill_grace_period() + 5.0
        while wait([broker.events], timeout=max(0.0, deadline - time.monotonic())):
            try:
                self._handle_event(broker.events.recv())
            except (EOFError, OSError):
                break
        for job_id in list(self.inflight):
            self._handle_event({"event": "job_exited", "job_id": job_id})
        broker.stop()

    def _handle_event(self, payload: dict[str, Any]) -> None:

        job_id: str = payload["job_id"]

        slot = self.inflight.get(job_id)
        if slot is None:
            return

        if event := payload.get("event"):
            if event == "job_submitted":
                slot.on_submit(float(payload["timestamp"]))
                self.notify_listeners(ExecutionEvent(name=event, slot=slot))
                return

            if event == "job_staged":
                slot.on_stage(float(payload["timestamp"]))
                self.notify_listeners(ExecutionEvent(name=event, slot=slot))
                return

            if event == "job_started":
                slot.on_start(float(payload["timestamp"]))
                self.running[job_id] = slot
                self.submitted.pop(job_id, None)
                self.notify_listeners(ExecutionEvent(name=event, slot=slot))
                return

            if event == "job_stopped":
                slot.on_stop(float(payload["timestamp"]))
                self.notify_listeners(ExecutionEvent(name=event, slot=slot))
                return

            if event == "job_updated":
                # This job, running in a different process, is passing updated attributes
                attrs = payload.get("attrs", {})
                if not isinstance(attrs, dict):
                    logger.warning(f"Malformed job_updated payload: {payload!r}")
                    return
                for name, value in attrs.items():
                    if isinstance(name, str) and not name.startswith("_"):
                        setattr(slot.job, name, value)
                detail = payload.get("detail")
                event_payload: dict[str, Any] = {"attrs": attrs}
                if isinstance(detail, str) and detail:
                    event_payload["detail"] = detail
                self.notify_listeners(ExecutionEvent(name=event, slot=slot, payload=event_payload))
                return

            if event == "job_finished":
                slot.reported_at = float(payload["timestamp"])
                return

            if event == "job_exited":
                self._finish_slot(slot, payload)
                self.finished[job_id] = slot
                self.running.pop(job_id, None)
                self.submitted.pop(job_id, None)
                self.queue.done(slot.job)
                self.notify_listeners(ExecutionEvent(name="job_finished", slot=slot))
                self._stop_if_failing_fast(slot)
                return

            logger.warning(f"Unexpected event for {short_id(job_id)}: {payload}")

    def _stop_if_failing_fast(self, slot: ExecutionSlot) -> None:
        """Raise :class:`FailFast` if ``--fail-fast`` is on and *slot*'s job did not pass."""
        if self.fail_fast and compute_returncode([slot.job], permissive=True):
            raise FailFast(slot.job)

    def _finish_slot(self, slot: ExecutionSlot, exited: dict[str, Any]) -> None:
        """Finish *slot*, whose process exited, with what the process journaled."""
        code = exited.get("exitcode")
        if exited.get("overdue"):
            budget = watchdog_limits(slot.job)[0]
            reason = f"Job timed out after {budget:.1f} s (watchdog)."
            self._finish_abnormal_slot(slot, outcome="TIMEOUT", reason=reason)
        elif slot.reported_at is None:
            reason = exited.get("error") or "The job's process died unexpectedly"
            if isinstance(code, int):
                reason += f" (signal {-code})" if code < 0 else f" (exitcode {code})"
            code = code if isinstance(code, int) else -1
            self._finish_abnormal_slot(slot, outcome="ERROR", reason=reason, code=code)
        else:
            try:
                slot.job.refresh()
            except Exception as e:
                logger.exception(f"Could not read the result of {slot.job}")
                slot.job.set_status(outcome="ERROR", reason=f"Could not read its result: {e!r}")
                slot.job.save()
            slot.on_finish(slot.reported_at)
        if isinstance(slot.job, Job):
            jobjournal.complete_job(slot.job)

    def _finish_abnormal_slot(
        self, slot: ExecutionSlot, *, outcome: str, reason: str, code: int = -1
    ) -> None:
        """Finish a slot whose process did not say that its job finished."""
        now = time.time()
        try:
            slot.job.refresh()
        except Exception as e:
            logger.debug("job.refresh failed during abnormal finish: %s", e)

        slot.on_finish(now)
        slot.job.set_status(outcome=outcome, reason=reason, code=code)
        try:
            slot.job.save()
        except Exception as e:
            logger.debug("job.save failed during abnormal finish: %s", e)

    def _check_for_leaks(self) -> None:
        # NOTE: still reads queue internals; ideally ResourceQueue should provide a safe accessor.
        busy_ids = set(self.queue._busy)
        inflight_ids = {slot.job.id for slot in self.inflight.values()}
        if busy_ids != inflight_ids:
            leaked = busy_ids - inflight_ids
            missing = inflight_ids - busy_ids
            logger.critical(f"Busy/inflight mismatch leaked={leaked}, missing={missing}")
            raise StuckQueueError("Busy/inflight mismatch")
        terminal_busy = {job.id for job in self.queue._busy.values() if job.state.is_done()}
        if terminal_busy:
            logger.critical(f"Terminal jobs still marked busy: {','.join(terminal_busy)}")
            raise StuckQueueError(f"Terminal jobs still busy: {terminal_busy}")

    def _wait_all(self, start: float, timeout: float, *, reporter: Any | None = None) -> None:
        while True:
            if not self.inflight:
                break
            if timeout >= 0.0 and time.time() - start > timeout:
                self._time_out_session(timeout)
            self._check_finished_processes()
            self._check_for_leaks()
            if reporter is not None:
                reporter.poll()
            self._wait_for_event()

    def _interrupt_all(self, reason: str | None = None) -> None:
        """Stop the session: running and queued jobs end ``INTERRUPTED``."""
        reason = reason or "Keyboard interrupt"
        self._stop_all("INTERRUPTED", reason, "INTERRUPTED", reason, code=int(signal.SIGINT))

    def _time_out_session(self, timeout: float) -> NoReturn:
        """Stop the session at ``timeout:session``: running jobs end ``TIMEOUT``, jobs that
        never started ``CANCELLED``.  Raises ``TimeoutError``."""
        message = f"Test session exceeded time out of {timeout} s"
        self._stop_all("TIMEOUT", message, "CANCELLED", f"Not started: {message.lower()}", code=-1)
        self._check_for_leaks()
        raise TimeoutError(f"{message}.")

    def _stop_all(
        self, outcome: str, reason: str, queued_outcome: str, queued_reason: str, *, code: int
    ) -> None:
        """End the running jobs with *outcome* and the queued ones with *queued_outcome*."""
        stopped = time.time()
        inflight_slots = list(self.inflight.values())
        self.running.clear()
        self.submitted.clear()
        # An interrupted job saves itself as interrupted; the slots are closed after it exits
        # so the status saved last is this one.
        self._stop_broker()

        for slot in inflight_slots:
            try:
                self._close_slot_abnormally(
                    slot, outcome=outcome, reason=reason, code=code, when=stopped
                )
            except Exception:
                logger.exception(f"Unexpected error terminating job {slot.job.short_id}")

            finally:
                self.finished[slot.job.id] = slot

                try:
                    self.queue.done(slot.job)
                except Exception as e:
                    logger.debug("queue.done failed: %s", e)

                self.notify_listeners(ExecutionEvent(name="job_finished", slot=slot))

        self.queue.clear(queued_outcome, reason=queued_reason, code=code)

    def _close_slot_abnormally(
        self,
        slot: ExecutionSlot,
        *,
        outcome: str,
        reason: str,
        code: int = -1,
        when: float | None = None,
    ) -> None:
        now = time.time() if when is None else float(when)

        try:
            slot.job.refresh()
        except Exception as e:
            logger.debug("job.refresh failed during abnormal close: %s", e)
        slot.on_finish(now)
        slot.job.set_status(outcome=outcome, reason=reason, code=code)
        try:
            slot.job.save()
        except Exception as e:
            logger.debug("job.save failed during abnormal close: %s", e)


class CanaryKill(Exception):
    pass


class FailFast(Exception):
    """A job did not pass and ``--fail-fast`` is on."""

    def __init__(self, job: BaseJob) -> None:
        super().__init__(str(job))
        self.job = job


class StuckQueueError(Exception):
    pass
