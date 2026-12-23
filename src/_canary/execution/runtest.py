# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Test-session execution hooks and reporting.

This module contains Canary's default implementation of the test execution
phase.  A :class:`Runner` represents one session's runnable jobs and provides
session timing and return-code aggregation.  The public
:func:`canary_runtests` function drives the hook lifecycle for a session:

* ``canary_runtests_start``
* ``canary_runtests``
* ``canary_runtests_finish``

The default ``canary_runtests`` hook implementation, :func:`default_runtests`,
executes jobs through :class:`~_canary.execution.queue_executor.ResourceQueueExecutor`.
Jobs are placed into a :class:`~_canary.execution.queue.ResourceQueue` backed by the
resource pool owned by ``config.resource_manager``.  Completed jobs are reported
back to the workspace via the executor listener mechanism so result persistence
and live view updates remain centralized in the parent process.

Individual job execution is handled by :class:`JobExecutor`, which runs the
per-job hook sequence:

* ``canary_runtest_start``
* ``canary_runtest``
* ``canary_runtest_finish``

The module also provides the built-in per-job hook wrappers that call
``Job.setup()``, ``Job.run()``, and ``Job.finish()``.  The console reports at the end of
a session are in :mod:`_canary.plugins.reporting`.

Alternative execution backends, such as HPC or Flux integrations, may override
the ``canary_runtests`` hook.  The default implementation is registered with
``trylast=True`` so plugin-provided runners can take precedence.
"""

import dataclasses
import datetime
import functools
import inspect
import os
import sys
import threading
import time
import traceback
from contextlib import contextmanager
from contextlib import nullcontext
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any
from typing import Callable
from typing import Generator

from .. import config
from ..core.job import Job
from ..core.logscan import FAILURE_MEASUREMENT
from ..core.logscan import log_warning
from ..core.logscan import scan_job_log_files
from ..events import get_event_bus
from ..history import HistoryStore
from ..plugins import canaryconf
from ..plugins.hookspec import hookimpl
from ..util import logging
from ..util.returncode import compute_returncode
from .queue import ResourceQueue

if TYPE_CHECKING:
    from ..resource_pool.rpool import ResourcePool
    from .context import ExecutionContext
    from .queue_executor import ExecutionEvent


logger = logging.get_logger(__name__)
global_lock = threading.Lock()


@dataclasses.dataclass
class Runner:
    jobs: list["Job"]
    session: str
    context: "ExecutionContext"
    #: At most this many jobs at a time (``--workers``); ``None`` for the default.
    workers: int | None = None
    #: Stop after the first job that does not pass (``--fail-fast``).
    fail_fast: bool = False
    _returncode: int = -20
    start: float = dataclasses.field(default=-1.0, init=False)
    finish: float = dataclasses.field(default=-1.0, init=False)

    @property
    def returncode(self) -> int:
        if self._returncode == -20:
            self._returncode = compute_returncode(self.jobs)
        return self._returncode

    @contextmanager
    def timeit(self) -> Generator[None, None, None]:
        try:
            self.start = time.time()
            yield
        finally:
            self.finish = time.time()

    @property
    def cases(self) -> list["Job"]:
        return self.jobs


def user_hook_modules() -> list[tuple[str, str]]:
    """``(name, file)`` of the hook modules this run loaded from the user.

    ``canaryhooks.py``, ``-p``, ``CANARY_PLUGINS`` and ``canaryconf.py`` modules: every
    plugin module but canary's own, those installed as packages (entry points) and the
    checkout's ``dev/``.  Objects a plugin registers at run time (the HPC conductor, say)
    are not modules.
    """
    pm = config.pluginmanager
    installed = {id(plugin) for plugin, _ in pm.list_plugin_distinfo()}
    found: list[tuple[str, str]] = []
    for name, plugin in pm.list_name_plugin():
        if name.startswith(("builtin.", "command.")) or id(plugin) in installed:
            continue
        if name == pm.developer_plugin:
            continue
        if not inspect.ismodule(plugin) and not name.startswith(canaryconf.PLUGIN_PREFIX):
            continue
        found.append((name, getattr(plugin, "__file__", None) or name))
    return sorted(found)


def canary_runtests(runner: Runner, listeners: list[Callable[..., None]] | None = None) -> None:
    pm = config.pluginmanager.hook
    try:
        logger.info(f"[bold]Starting[/] session {runner.session}")
        for name, file in user_hook_modules():
            logger.debug(f"Using hooks from {file} ({name})")
        pm.canary_runtests_start(runner=runner)
        logger.trace(f"canary_runtests: {len(runner.jobs)} job(s)")
        with runner.timeit():
            pm.canary_runtests(runner=runner)
    except TimeoutError:
        logger.error(f"Session timed out after {(time.time() - runner.start):.2f} s.")
        raise
    except Exception:
        logger.exception("Unhandled exception in canary_runtests")
        raise
    finally:
        # If the session unwound before every job reached a terminal state
        # (e.g. a Ctrl-C left batches pending, or a backend returned early),
        # give those jobs a terminal status so the final report and return code
        # never show ``NONE (NONE)`` / phantom running jobs.
        interrupted = isinstance(sys.exc_info()[1], KeyboardInterrupt)
        reconcile_unfinished_jobs(runner, interrupted=interrupted)
        # Session-level teardown (e.g. migrating outputs from an alternate
        # execution prefix) must complete before any reporter reads job paths.
        try:
            pm.canary_runtests_finish(runner=runner)
        except Exception:
            logger.exception("Unhandled exception in canary_runtests_finish")


@hookimpl(trylast=True)
def canary_runtests_start(runner: Runner) -> None:
    link_upstreams_from_earlier_sessions(runner.jobs)


def link_upstreams_from_earlier_sessions(jobs: list["Job"]) -> list[Path]:
    """Link into this session the directories of *jobs*' upstreams that ran in earlier ones.

    A job rerun without its upstreams runs in a new session directory, while the upstreams'
    results stay in theirs.  Tests written for vvtest reach their upstreams as siblings
    (``../NAME.p=1/out.exo``, from a ``.vcomp`` file say), so each such upstream gets a
    relative symlink at its own path in this session.  A job generated with ``-o`` options
    runs under their directory (``+a+b``, see :attr:`~_canary.core.jobspec.JobSpec.exec_dir`), so its upstreams
    are linked under the job's directory, wherever they ran, even in this session.  Runs after
    ``--exec-prefix`` moved the jobs (the link goes where they run), skips paths a job of
    this session uses, and returns the links made.
    """
    from ..core.jobspec import options_dirname

    running = [job.workspace.path for job in jobs]
    made: list[Path] = []
    for job in jobs:
        variant = options_dirname(job.spec.options)
        for dep in job.dependencies:
            upstream = dep.job.workspace
            if upstream.session is None or not upstream.dir.is_dir():
                continue
            # Where the job looks for its upstream: at the upstream's exec_path, beside its own.
            path = Path(variant or "") / dep.job.spec.exec_path
            if upstream.session == job.workspace.session and path == upstream.path:
                continue  # already there
            if any(_overlaps(path, other) for other in running):
                continue
            link = job.workspace.root / path
            if link.is_symlink() or link.exists():
                continue
            link.parent.mkdir(parents=True, exist_ok=True)
            try:
                link.symlink_to(
                    os.path.relpath(upstream.dir, link.parent), target_is_directory=True
                )
            except FileExistsError:
                continue
            logger.debug(
                f"Linked upstream {dep.job.display_name()} from session {upstream.session}"
            )
            made.append(link)
    return made


def _overlaps(a: Path, b: Path) -> bool:
    return a == b or a.is_relative_to(b) or b.is_relative_to(a)


def reconcile_unfinished_jobs(runner: Runner, *, interrupted: bool = False) -> int:
    """Give any not-yet-terminal job in *runner* a terminal status.

    A job that never reached a terminal phase (still pending/staging/running/
    finishing, or carrying an unset status) is rewritten so it is ``DONE`` with
    a concrete outcome:

    * If the run was interrupted (Ctrl-C), every unfinished job is marked
      ``INTERRUPTED`` — the user aborted the run, which is not the job's fault.
    * Otherwise (a backend/batch ended early on its own), a job that genuinely
      started executing but never reported a result is marked ``BROKEN``, and a
      job that never started is marked ``CANCELLED``.

    Whether a job started is decided from the timekeeper's start timestamp
    rather than its phase.

    Returns the number of jobs that were reconciled.
    """
    from ..core.job import JobPhase

    n = 0
    for job in runner.jobs:
        if job.state.is_done() and not job.status.is_unset():
            continue
        if interrupted:
            outcome = "INTERRUPTED"
            reason = "Keyboard interrupt"
        elif getattr(job.timekeeper, "_started", -1.0) > 0:
            outcome = "BROKEN"
            reason = "Job did not report a result before the session ended"
        else:
            outcome = "CANCELLED"
            reason = "Job did not run before the session ended"
        now = time.time()
        job.timekeeper.maybe_open(at=now)
        job.timekeeper.maybe_close(at=now)
        job.set_status(outcome=outcome, reason=reason)
        job.state.phase = JobPhase.DONE
        try:
            job.save()
        except Exception:
            logger.debug("Failed to save reconciled job %s", job.short_id, exc_info=True)
        n += 1
    if n:
        logger.debug("Reconciled %d unfinished job(s) at session end", n)
    return n


@hookimpl(trylast=True, specname="canary_runtests")
def default_runtests(runner: Runner, rpool: "ResourcePool | None" = None) -> bool:
    """Run *runner*'s jobs, checking their resources out of *rpool*, by default the
    session's pool."""
    from . import forkserver_executor
    from .queue_executor import ResourceQueueExecutor

    executor_cls = ResourceQueueExecutor
    if os.getenv("CANARY_EXECUTOR") == "forkserver" and forkserver_executor.available():
        executor_cls = forkserver_executor.ForkServerExecutor

    try:
        if rpool is None:
            rpool = config.resource_manager.get_pool()
        store = HistoryStore.open(start=runner.context.root)
        queue = ResourceQueue(lock=global_lock, resource_pool=rpool, store=store)
        queue.put(*runner.jobs)  # type: ignore
    except Exception:
        logger.exception("Unable to create resource queue")
        raise
    executor = JobExecutor()
    max_workers = runner.workers or -1
    logger.trace(f"default_runtests: local process pool, max_workers={max_workers}")
    with executor_cls(
        queue,
        executor,
        max_workers=max_workers,
        event_bus=get_event_bus(),
        fail_fast=runner.fail_fast,
    ) as ex:
        ex.add_listener(functools.partial(record_job_event, runner.context))
        ex.run()
    return True


def record_job_event(context: "ExecutionContext", event: "ExecutionEvent") -> None:
    """Executor listener: record a job's result when it is submitted, starts, or finishes.

    Results are journaled not only when a job finishes but also when it is
    submitted or starts running, so that ``canary status`` reflects in-progress
    jobs mid-run.
    """
    if event.name not in ("job_submitted", "job_started", "job_finished"):
        return
    if event.slot is None:
        return
    job = event.slot.job
    if not isinstance(job, Job):
        return
    context.record(job)


class JobExecutor:
    """Class for running ``AbstractJob``."""

    def __call__(self, job: "Job", queue, **kwargs: Any) -> None:
        # A job pickled to a worker skips Job.__init__, where canaryconf.py files load.
        canaryconf_errors = canaryconf.load_for_spec(config.pluginmanager, job.spec, warn=False)
        pm = config.pluginmanager.hook

        def mark_broken(phase: str, exc: Exception) -> None:
            reason = f"{phase} failed: {exc.__class__.__name__}: {exc}"
            job.set_status(outcome="BROKEN", reason=reason)

        submitted_at = time.time()
        job.timekeeper.open(at=submitted_at)
        queue.put({"event": "job_submitted", "timestamp": submitted_at})

        started = False
        stopped = False

        try:
            # Staging/setup phase begins.
            staged_at = time.time()
            job.timekeeper.stage(at=staged_at)
            queue.put({"event": "job_staged", "timestamp": staged_at})

            # Prepare the job's directory by firing canary_runtest_start, unless the job runs
            # in place: then its directory is used as it is.  The builtin tryfirst impl
            # creates the workspace and calls case.setup(); it then chdirs into the
            # workspace so that all subsequent (user) hookimpls run with cwd
            # = case.workspace.dir.  JobExecutor restores the cwd afterwards.
            set_up = False
            _pre_start_cwd = Path.cwd()
            try:
                if job.in_place:
                    job.continue_in_place()
                    job.save()
                else:
                    logger.debug("canary_runtest_start: begin [%s]", job.short_id)
                    pm.canary_runtest_start(case=job)
                    logger.debug("canary_runtest_start: end   [%s]", job.short_id)
                os.chdir(job.workspace.dir)
                pm.canary_runtest_environment(case=job)
                set_up = True
            except Exception as e:
                mark_broken("Test setup", e)
            finally:
                os.chdir(_pre_start_cwd)

            if set_up:
                # Actual test runtime begins here.
                started_at = time.time()
                job.timekeeper.start(at=started_at)
                started = True
                queue.put({"event": "job_started", "timestamp": started_at})

                try:
                    logger.debug("canary_runtest: begin [%s]", job.short_id)
                    pm.canary_runtest(case=job)
                    logger.debug("canary_runtest: end   [%s]", job.short_id)
                except Exception as e:
                    # Job.run() normally catches user-test exceptions and sets status.
                    # If an exception escapes the hook layer, treat it as an execution
                    # infrastructure error unless the job already set a terminal status.
                    if job.status.is_unset():
                        job.set_status(
                            outcome="ERROR",
                            reason=f"Test execution failed: {e.__class__.__name__}: {e}",
                        )
                finally:
                    stopped_at = time.time()
                    job.timekeeper.stop(at=stopped_at)
                    stopped = True
                    queue.put({"event": "job_stopped", "timestamp": stopped_at})

            # Finish hooks run for every job whose setup was attempted, a broken or
            # errored one too: they may clean up after setup or take mitigation steps.
            try:
                logger.debug("canary_runtest_finish: begin [%s]", job.short_id)
                with job.workspace.enter() if job.workspace.exists() else nullcontext():
                    pm.canary_runtest_finish(case=job)
                logger.debug("canary_runtest_finish: end   [%s]", job.short_id)
            except Exception as e:
                # A finish/teardown hook failure is not the test's: a job that passed
                # still passes (PASS_WITH_ERRORS), and any other keeps its outcome.
                # Either way the reason says what failed (see _record_finish_failure).
                _record_finish_failure(job, e)

        finally:
            now = time.time()

            # Defensive fill-ins for paths that failed before start/stop.
            if started and not stopped:
                job.timekeeper.maybe_stop(at=now)
                queue.put({"event": "job_stopped", "timestamp": now})

            if job.status.is_terminal():
                for error in canaryconf_errors:
                    _add_post_run_failure(job, error)
            job.timekeeper.close(at=time.time())
            job.on_finish()
            _record_log_scan(job)

            try:
                job.save()
            except Exception:
                logger.exception("Failed to save job %s", job.short_id)


def _record_log_scan(job: "Job") -> None:
    """Record what the logs of a finished *job* say went wrong, read once, here.

    A SUCCESS job whose log holds a traceback or error line gets a ``warning`` record
    (XFAIL and XDIFF jobs are expected to log errors).  A job that failed, or passed with
    errors, gets the :data:`FAILURE_MEASUREMENT` measurement, by which failures are grouped
    later; its status already gives the reason.  A ``failure`` measurement a hook recorded
    is kept.
    """
    status = job.status
    try:
        if status.outcome.name == "SUCCESS":
            if warning := log_warning(job):
                job.add_record("warning", warning, author="canary")
        elif status.category.value == "FAIL" or status.outcome.name == "PASS_WITH_ERRORS":
            if FAILURE_MEASUREMENT in job.measurements.data:
                return
            if failure := scan_job_log_files(job, start=job.log_start):
                job.add_measurement(FAILURE_MEASUREMENT, failure)
    except Exception:
        logger.exception("Failed to scan the logs of job %s", job.short_id)


def _record_finish_failure(job: "Job", exc: Exception) -> None:
    """Record a ``canary_runtest_finish`` hook failure in the job's status and output file.

    The hook is not the test: a job that succeeded becomes ``PASS_WITH_ERRORS`` (still a
    pass) with the failure as its reason; any other outcome stays, and the failure is
    added to its reason.  The traceback is appended to the job's output file.
    """
    detail = f"{exc.__class__.__name__}: {exc}"
    logger.error(
        "canary_runtest_finish hook failed for %s: %s", job.short_id, detail, exc_info=True
    )
    _add_post_run_failure(job, f"canary_runtest_finish hook failed: {detail}")
    tb = traceback.format_exc()
    try:
        with job.workspace.openfile(job.stdout, "a") as fh:
            prefix = datetime.datetime.now().strftime("%Y-%m-%d-%H:%M:%S.%f")
            fh.write(f"[{prefix}] canary_runtest_finish hook failed: {detail}\n")
            fh.write(tb)
            if not tb.endswith("\n"):
                fh.write("\n")
    except Exception:
        logger.exception("Failed to record finish-hook failure for job %s", job.short_id)


def _add_post_run_failure(job: "Job", what: str) -> None:
    """Add *what* to the job's status reason; a job that succeeded becomes ``PASS_WITH_ERRORS``."""
    status = job.status
    if status.outcome.name == "SUCCESS":
        job.set_status(outcome="PASS_WITH_ERRORS", reason=what, code=status.code)
    else:
        reason = f"{status.reason}; {what}" if status.reason else what
        job.set_status(outcome=status.outcome.name, reason=reason, code=status.code)


@hookimpl(tryfirst=True)
def canary_runtest_start(case: "Job") -> None:
    case.workspace.create(exist_ok=True)
    case.setup()
    case.save()
    # Enter the workspace so that all subsequent (user) hookimpls run with
    # cwd = case.workspace.dir.  JobExecutor is responsible for restoring
    # the cwd after the full hook call returns.
    os.chdir(case.workspace.dir)


@hookimpl(trylast=True)
def canary_runtest(case: "Job") -> bool:
    """Default test runner.

    Registered ``trylast`` so plugin and built-in ``--repeat-*`` implementations
    (registered without an ordering hint) are attempted first and may claim the
    case by returning a non-``None`` value.  This is the fallback that actually
    executes the case exactly once.
    """
    run_once(case)
    return True


def run_once(case: "Job") -> None:
    """Execute *case* exactly once and persist its result.

    Shared by the default :func:`canary_runtest` runner and the built-in
    ``--repeat-*`` implementations (which call it in a loop).
    """
    case.run()
    case.save()


@hookimpl(tryfirst=True)
def canary_runtest_finish(case: "Job") -> None:
    case.finish()
    case.save()


@hookimpl(trylast=True)
def canary_runtest_rebaseline(case: "Job") -> None:
    """Default rebaseline: apply the case's declared baseline actions.

    Registered ``trylast`` so plugin implementations (e.g. the vvtest plugin
    refreshing ``vvtest_util.py``) run first and can prepare the working
    directory before any baseline script is executed.  Mirrors how the default
    ``canary_runtest`` delegates to :meth:`Job.run`.
    """
    case.do_baseline()
