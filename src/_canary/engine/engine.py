# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""
Session preparation and execution.

:class:`Engine` splits running a session into two phases:

* :meth:`Engine.prepare` -- specs -> Jobs, runtime selection, session-directory
  retargeting, and the :class:`~_canary.workspace.session.Session` manifest.
* :meth:`Engine.execute` -- live view, the run itself, and finalization (journal final
  state, reconcile, pack the session's journal, hooks).

``Engine.run()`` is ``execute(prepare(...))``.  The engine also collects and selects specs
(:mod:`~_canary.engine.collection`, :mod:`~_canary.engine.selection`).
"""

import dataclasses
import datetime
import functools
import os
import shutil
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any
from typing import Callable
from typing import Literal

from .. import config
from ..core import jobjournal
from ..core import rules
from ..core.job import JOB_ID_ENV
from ..core.job import Job
from ..execution.context import ExecutionContext
from ..execution.runtest import JobExecutor
from ..execution.runtest import Runner
from ..execution.runtest import canary_runtests
from ..persistence.journal_index import JournalIndex
from ..plugins.user_execspace import exec_prefix_redirect
from ..stop import StopExecution
from ..util import logging
from ..util.misc import paused_gc
from ..util.returncode import compute_returncode
from ..workspace import inuse
from ..workspace.session import Session
from ..workspace.session import new_session_name
from ..workspace.view import ViewManager
from ..workspace.view import ViewSettings
from ..workspace.workspace import current_operation
from . import rerun
from . import selector as select
from .collection import collect_specs
from .jobs import construct_jobs
from .jobs import expand_meta
from .jobs import refresh_masked_jobs
from .selection import SpecSelector

if TYPE_CHECKING:
    from ..core.jobspec import JobSpec
    from ..workspace.workspace import Workspace

logger = logging.get_logger(__name__)

#: Exit code used when a run selects no tests (distinct from any test outcome).
notests_exit_status = 7


def _in_use(method: Callable) -> Callable:
    """Hold the workspace's shared in-use lock while *method* runs (see :mod:`inuse`)."""

    @functools.wraps(method)
    def wrapper(self: "Engine", *args, **kwargs):
        with inuse.using(self.workspace.root):
            return method(self, *args, **kwargs)

    return wrapper


#: An observer receives each raw executor event dict, with the job under ``"job"``.
JobEventObserver = Callable[[dict], None]

_SESSION_DIR_VARIABLES = ("PYTHONPATH", "PATH")


#: How the session closes a job it leaves unfinished.
RECONCILED = {"outcome": "BROKEN", "reason": "Job did not finish before the session ended"}


@dataclasses.dataclass
class RunRequest:
    """What one invocation asks of a session run, besides the specs and the strategy."""

    #: The command that asked (``run``, ``hpc``, ...); ``session.lock`` records it.
    command: str | None = None
    #: The options it asked with, unset ones left out; ``session.lock`` records them.
    options: dict[str, Any] = dataclasses.field(default_factory=dict)
    #: Run at most this many jobs at a time; ``None`` for the backend's default.
    workers: int | None = None
    #: Stop after the first job that does not pass.
    fail_fast: bool = False
    #: Exit normally, not with an error, when no job is runnable.
    empty_ok: bool = False
    #: Arguments added to each job's command line; ``None`` keeps the jobs' own.
    script_args: list[str] | None = None


class Engine:
    """Prepare and execute test sessions for a :class:`Workspace`."""

    def __init__(self, workspace: "Workspace") -> None:
        self.workspace = workspace
        self.selector = SpecSelector(workspace.root, workspace.db)

    @_in_use
    def collect(
        self,
        scanpaths: dict[str, list[str]],
        on_options: list[str] | None = None,
        parsing_policy: Literal["pedantic", "permissive"] = "pedantic",
    ) -> list["JobSpec"]:
        """Collect specs from *scanpaths* into this workspace (see :func:`collect_specs`)."""
        return collect_specs(
            self.workspace.root, self.workspace.db, scanpaths, on_options, parsing_policy
        )

    @_in_use
    def select(
        self,
        tag: str,
        prefixes: list[str] | None = None,
        keyword_exprs: list[str] | None = None,
        parameter_expr: str | None = None,
        owners: list[str] | None = None,
        regex: str | None = None,
    ) -> list["JobSpec"]:
        """Select specs from the database, save as *tag* (see :meth:`SpecSelector.select`)."""
        return self.selector.select(tag, prefixes, keyword_exprs, parameter_expr, owners, regex)

    @_in_use
    def select_from_specs(
        self,
        resolved: list["JobSpec"],
        prefixes: list[str] | None = None,
        keyword_exprs: list[str] | None = None,
        parameter_expr: str | None = None,
        owners: list[str] | None = None,
        regex: str | None = None,
        extra_rules: list["rules.Rule"] | None = None,
    ) -> list["JobSpec"]:
        """Filter *resolved* specs (see :meth:`SpecSelector.select_from_specs`)."""
        return self.selector.select_from_specs(
            resolved, prefixes, keyword_exprs, parameter_expr, owners, regex, extra_rules
        )

    @_in_use
    def select_from_tag(
        self,
        tag: str,
        source_tag: str,
        prefixes: list[str] | None = None,
        keyword_exprs: list[str] | None = None,
        parameter_expr: str | None = None,
        owners: list[str] | None = None,
        regex: str | None = None,
    ) -> list["JobSpec"]:
        """Create *tag* by filtering *source_tag* (see :meth:`SpecSelector.select_from_tag`)."""
        return self.selector.select_from_tag(
            tag, source_tag, prefixes, keyword_exprs, parameter_expr, owners, regex
        )

    @_in_use
    def create_selection(
        self,
        tag: str | None,
        scanpaths: dict[str, list[str]],
        on_options: list[str] | None = None,
        parsing_policy: Literal["pedantic", "permissive"] = "pedantic",
        keyword_exprs: list[str] | None = None,
        parameter_expr: str | None = None,
        owners: list[str] | None = None,
        regex: str | None = None,
    ) -> list["JobSpec"]:
        """Collects generators from paths and creates a tagged selection.

        Args:
            tag: Tag name (randomly generated if None).
            scanpaths: Paths to scan for generators.
            on_options: Options to filter tests by.
            keyword_exprs: Filter by keywords.
            parameter_expr: Filter by parameters.
            owners: Filter by owners.
            regex: Filter by regex.

        Returns:
            The created selection of JobSpecs.
        """
        specs = self.collect(scanpaths, on_options=on_options, parsing_policy=parsing_policy)
        logger.trace(f"create_selection: {len(specs)} collected spec(s), tag={tag}")
        return self.selector.create_selection(
            tag,
            specs,
            scanpaths,
            on_options=on_options,
            keyword_exprs=keyword_exprs,
            parameter_expr=parameter_expr,
            owners=owners,
            regex=regex,
        )

    @_in_use
    def apply_selection_rules(
        self,
        specs: list["JobSpec"],
        keyword_exprs: list[str] | None = None,
        parameter_expr: str | None = None,
        owners: list[str] | None = None,
        regex: str | None = None,
        ids: list[str] | None = None,
    ) -> None:
        """Filter *specs* in place (see :meth:`SpecSelector.apply_selection_rules`)."""
        return self.selector.apply_selection_rules(
            specs, keyword_exprs, parameter_expr, owners, regex, ids
        )

    @_in_use
    def run(
        self,
        specs: list["JobSpec"],
        inplace: bool = False,
        view_t: ViewSettings | None = None,
        only: str = "not_pass",
        request: RunRequest | None = None,
        name: str | None = None,
        parent: dict[str, str] | None = None,
    ) -> Session:
        """Run *specs* in a new session: :meth:`prepare`, then :meth:`execute`.  Sessions an
        exited canary left running are closed first (:meth:`Workspace.close_dead_sessions`)."""
        request = request or RunRequest()
        self.workspace.close_dead_sessions()
        with paused_gc():
            s = self.prepare(
                specs, inplace=inplace, only=only, request=request, name=name, parent=parent
            )
        return self.execute(s, view_t=view_t, request=request)

    def job_for(self, spec_id: str, *, session: str | None = None) -> Job:
        """Build the job for *spec_id* (with its upstreams) in *session*, ready to run again.

        Args:
            spec_id: Spec ID, ID prefix, or matching pattern.
            session: Session directory name; a new timestamped name by default.
        """
        ws = self.workspace
        session_dir = ws.sessions_dir / (session or new_session_name())
        spec = ws.find_jobspec(spec_id)
        specs = ws.db.load_specs(ids=[spec.id], include_upstreams=True)
        job = next(j for j in construct_jobs(ws, specs, session_dir) if j.id == spec.id)
        job.status.reset()
        job.state.reset()
        return job

    @_in_use
    def exec_job(self, job: Job, *, observer: JobEventObserver | None = None) -> Job:
        """Run one job directly, outside the session scheduler, and record its result.

        The job runs through :class:`~_canary.execution.runtest.JobExecutor` (the same
        lifecycle as a scheduled job).  A job that is not ready has its readiness
        refreshed: if an upstream outcome blocks it, it is recorded as BLOCKED and
        returned without running.  The result is journaled; a nested process
        journals it with the authority that outranks the top level.

        Args:
            job: A job from :meth:`job_for`.
            observer: Called with each executor event (the event dict plus the job
                under ``"job"``), for live status rendering.

        Raises:
            RuntimeError: If the job is not ready and could still run later (an
                upstream has not finished).
        """
        with jobjournal.running(job):
            if job.is_ready():
                ws = self.workspace
                with exec_prefix_redirect(
                    [job],
                    workspace_root=ws.root,
                    session=Path(job.workspace.root).name,
                    cache_dir=ws.cache_dir,
                ):
                    JobExecutor()(job, _PhaseTrackingSink(job, observer))
            else:
                job.refresh_readiness()
                if not job.state.is_done():
                    raise RuntimeError(f"{job}: job is not ready to run")
                job.save()
            jobjournal.record_job(job)
        return job

    @_in_use
    def prepare(
        self,
        specs: list["JobSpec"],
        *,
        inplace: bool = False,
        only: str = "not_pass",
        request: RunRequest | None = None,
        name: str | None = None,
        parent: dict[str, str] | None = None,
    ) -> Session:
        """Build the jobs for *specs* in a new session and return it ready for :meth:`execute`.

        Nothing is executed and no listener or view is started.  ``session.lock`` is written,
        and for a root session (one with no *parent*) ``canary_sessionstart`` fires first.

        Args:
            specs: Job specs to run.
            inplace: If True, run jobs in their existing result directories.
            only: Rerun strategy (e.g. ``'not_pass'``).
            request: What the invocation asked of the run; ``session.lock`` records it.
            name: The new session's name; a timestamp by default.
            parent: The job of this workspace that launched the session.

        Raises:
            ValueError: If a session named *name* exists.
            RuntimeError: If *inplace* is requested but a job's results do not exist.
        """
        ws = self.workspace
        session_name = name or new_session_name()
        session_dir = ws.sessions_dir / session_name
        if (session_dir / "session.lock").exists():
            raise ValueError(f"Session {session_name} exists in {ws.sessions_dir}")
        jobs = construct_jobs(ws, specs, session_dir)
        if parent is not None:
            refresh_masked_jobs(jobs)
        self._select(jobs, only=only)
        ready = self._retarget(jobs, session_dir, inplace=inplace)
        for job in ready:
            job.workspace.parent = dict(parent) if parent else None
        if parent is None:
            pm = config.pluginmanager.hook
            if (runners := pm.canary_session_jobs(jobs=ready, session_dir=session_dir)) is not None:
                ready = runners
        logger.trace(
            f"prepare: session {session_name} parent={parent}: "
            f"{len(specs)} spec(s), {len(jobs)} job(s), {len(ready)} unmasked"
        )

        request = request or RunRequest()
        s = Session(
            name=session_dir.name,
            prefix=session_dir,
            jobs=ready,
            parent=parent,
            op=current_operation(ws.journal_dir) if parent is None else None,
            request={"command": request.command, **request.options},
        )
        s.excluded = dict(Counter(job.mask.reason or "masked" for job in jobs if job.mask))
        s.only = only
        if parent is None:
            config.pluginmanager.hook.canary_sessionstart(session=s)
        s.save()
        return s

    @_in_use
    def execute(
        self,
        session: Session,
        *,
        view_t: ViewSettings | None = None,
        request: RunRequest | None = None,
    ) -> Session:
        """Run a Session returned by :meth:`prepare` and finalize its results."""
        ws = self.workspace
        s = session

        # Job state goes to the journal, and the index is written by whoever reads it next;
        # closed so the forked workers do not inherit the connection.
        ws.db.close()
        journal_env = os.environ.get(jobjournal.JOURNAL_ENV)
        # Set by every session: a canary started by a job of another workspace must not write
        # into the journal of the canary that started it, nor as a process of that job.
        os.environ[jobjournal.JOURNAL_ENV] = str(ws.journal_dir)
        job_env = os.environ.pop(JOB_ID_ENV, None)
        if view_t is None:
            last = ws.latest_view()
            view_t = last.settings if last is not None else ViewSettings.default()
        logger.trace(f"execute: session {s.name} parent={s.parent} view={view_t}")
        view_manager = ViewManager(
            root=ws.root.parent,
            run_dir=ws.run_dir,
            settings=view_t,
            jobs=s.jobs,
            load_jobs=ws.load_jobs,
        )
        ended = discarded = False
        ran: list[Job] = s.jobs
        written: list[Job] = s.jobs
        try:
            if live_view := view_manager.start():
                ws.register_view(live_view)
            self._run_session(s, self._context(view_manager), request=request or RunRequest())
            ended = True
        except StopExecution:
            # Nothing ran: left behind, the session would be listed and counted as running
            # for ever.
            discarded = not s.ran
            raise
        finally:
            if not discarded:
                ran, written = self._reconcile(s)
            # A job writes under the session it runs in: an earlier one when a session reruns
            # jobs in place, or one a batch launched.  Each is sealed and packed again.
            touched = sorted({s.name} | {j.workspace.session or s.name for j in written})
            view = view_manager.finish()
            if view is not None:
                ws.register_view(view)
            if ended:
                # Before the journal is packed: the session's last record goes into the pack.
                self._finish(s, ran)
            if not discarded:
                # After the finish hooks, which may change measurements; into the pack too.
                ws.seal(touched)
            # The operation's file stays open: it ends after the session.
            jobjournal.close(keep=current_operation(ws.journal_dir))
            if discarded:
                try:
                    JournalIndex(ws.db.path, ws.journal_dir).remove_session(s.name)
                except Exception:
                    logger.exception("Failed to remove the journal of session %s", s.name)
                shutil.rmtree(s.prefix, ignore_errors=True)
            else:
                for name in touched:
                    try:
                        JournalIndex(ws.db.path, ws.journal_dir).finish_session(name)
                    except Exception:
                        logger.exception("Failed to index the journal of session %s", name)
            if journal_env is None:
                os.environ.pop(jobjournal.JOURNAL_ENV, None)
            else:
                os.environ[jobjournal.JOURNAL_ENV] = journal_env
            if job_env is not None:
                os.environ[JOB_ID_ENV] = job_env
        logger.trace(f"execute: session {s.name} returncode={s.returncode}")
        return s

    def _reconcile(self, s: Session) -> tuple[list[Job], list[Job]]:
        """Journal the final in-memory state of every job of *s*, then a failure for each run
        left unfinished (the run was killed, a job never reported), so none is shown running
        for ever.  Return the jobs it ran, a meta job as the runs it launched (read from the
        index, of which only those left unfinished are written), and the jobs written."""
        ws = self.workspace
        try:
            ran = expand_meta(ws, s.jobs)
        except Exception:
            logger.exception("Failed to load the jobs session %s ran", s.name)
            ran = s.jobs
        written = list(s.jobs)
        for job in s.jobs:
            jobjournal.record_job(job)
        for job in written + [j for j in ran if j.workspace.parent]:
            if not job.state.is_done():
                jobjournal.record_reconciled(job, **RECONCILED)
                written.append(job)
        try:
            ws.db.reconcile_running_jobs(s.name, **RECONCILED)
        except Exception:
            logger.exception("Failed to reconcile non-terminal jobs for session %s", s.name)
        return ran, written

    def _finish(self, s: Session, ran: list[Job]) -> None:
        """Show *s* as the jobs it ran (*ran*: a meta job as the jobs it launched), fire
        ``canary_sessionfinish`` for a root session, and save it."""
        if ran is not s.jobs:
            started = {job.id for job in s.ran}
            s.ran = [
                j
                for j in ran
                if j.id in started or (j.workspace.parent or {}).get("job") in started
            ]
            s.jobs = ran
            s.returncode = compute_returncode(ran) or (1 if s.error else 0)
        if s.parent is None:
            try:
                config.pluginmanager.hook.canary_sessionfinish(session=s)
            except Exception:
                logger.exception("canary_sessionfinish failed for session %s", s.name)
        try:
            s.save()
        except Exception:
            logger.exception("Failed to save session %s", s.name)

    def _select(self, jobs: list[Job], *, only: str) -> None:
        """Apply runtime selection rules; masks jobs in place and resets unmasked ones."""
        selector = select.RuntimeSelector(jobs, workspace=self.workspace.root)
        selector.add_rule(rules.ResourceCapacityRule())
        selector.add_rule(rerun.RerunRule(strategy=only))
        timeout = config.get_timeout("session")
        if timeout is not None and timeout >= 0.0:
            timeout *= config.timeout_multiplier()
            selector.add_rule(rules.SessionTimeoutRule(timeout=timeout))
        logger.trace(f"runtime selection: only={only} session timeout={timeout}")
        selector.run()

    def _retarget(self, jobs: list[Job], session_dir: Path, *, inplace: bool) -> list[Job]:
        """Return the unmasked jobs, moved into *session_dir* unless running in place.

        At this point jobs have been reconstructed and, if previous results exist,
        restored to their last ran state.  In place, a job is left where it is;
        otherwise its old session is swapped for the new one.
        """
        ready: list[Job] = []
        for job in jobs:
            if job.mask:
                continue
            elif inplace:
                if not job.workspace.dir.exists():
                    raise RuntimeError(f"{job}: requested to run in place but results do not exist")
            else:
                move_to_session(job, session_dir)
            ready.append(job)
        return ready

    def _run_session(
        self, session: Session, context: ExecutionContext, *, request: RunRequest
    ) -> None:
        """Run the runnable jobs of *session* through the ``canary_runtests`` hooks."""
        session.prefix.mkdir(parents=True, exist_ok=True)
        ready = [job for job in session.jobs if job.is_runnable()]
        if request.script_args is not None:
            for job in ready:
                job.script_args = list(request.script_args)
        runner = Runner(
            ready,
            session.name,
            context=context,
            workers=request.workers,
            fail_fast=request.fail_fast,
        )
        session.ran = ready
        logger.trace(f"{len(ready)} of {len(session.jobs)} job(s) runnable")

        if not ready:
            exit_code = 0 if request.empty_ok else notests_exit_status
            raise StopExecution("no jobs to run", exit_code=exit_code)

        starting_dir = os.getcwd()
        try:
            session.started_on = datetime.datetime.now()
            session.save()
            os.chdir(str(session.prefix))
            canary_runtests(runner=runner)
        except StopExecution as exc:
            # Asked for (--fail-fast, canary.kill), not a crash: the jobs' outcomes tell.
            logger.debug(f"session {session.name} stopped: {exc}")
        except Exception as exc:
            logger.exception("session run failed")
            session.error = f"{type(exc).__name__}: {exc}"
        finally:
            session.finished_on = datetime.datetime.now()
            os.chdir(starting_dir)
            # A crash leaves its jobs unfinished (their bits say so); it is never a pass.
            session.returncode = runner.returncode or (1 if session.error else 0)
            session.save()

    def _context(self, view_manager: ViewManager) -> ExecutionContext:
        """Return the context a backend runs a session with (see :class:`ExecutionContext`)."""
        ws = self.workspace

        def record(job: Job) -> None:
            jobjournal.record_job(job)
            try:
                if not job.spec.meta:
                    view_manager.sync(job)
                elif job.state.is_done():
                    for ran in expand_meta(ws, [job]):
                        view_manager.sync(ran)
            except Exception:
                logger.exception(f"Failed to update live view for job {job.id}")

        return ExecutionContext(
            root=ws.root, sessions_dir=ws.sessions_dir, cache_dir=ws.cache_dir, record=record
        )


def move_to_session(job: Job, session_dir: Path) -> None:
    """Put *job* in the session at *session_dir*, at the same path in it."""
    old_dir = job.workspace.dir
    job.workspace.root = session_dir
    job.workspace.session = session_dir.name
    replace_session_dir_variables(job, old=old_dir, new=job.workspace.dir)


def replace_session_dir_variables(job: Job, *, old: Path, new: Path) -> None:
    """Rewrite ``PYTHONPATH``/``PATH`` entries that point at the old session directory.

    Args:
        job: The job whose variables to update.
        old: Old session directory path.
        new: New session directory path.
    """
    variables = job.variables
    old_s, new_s = str(old), str(new)
    for key in _SESSION_DIR_VARIABLES:
        value = variables.get(key)
        if not isinstance(value, str):
            continue
        if value == old_s:
            variables[key] = new_s
        elif value.startswith(old_s + os.pathsep):
            variables[key] = new_s + value[len(old_s) :]


class _PhaseTrackingSink:
    """Advance a job's lifecycle from executor events, forwarding each to an observer.

    :class:`~_canary.execution.runtest.JobExecutor` drives a job by ``put``-ing event
    dicts onto a queue-like sink.  In the session scheduler that sink advances
    the job's phase via an :class:`ExecutionSlot`; ``exec`` has no slot, so this
    sink applies the same ``on_submit``/``on_stage``/``on_start``/``on_stop``
    transitions.  Each event is then forwarded to the caller's *observer* (if
    any), with the running job added under ``"job"``, so the observer can render
    without owning the transition logic or needing a separate job reference.
    """

    def __init__(self, job: "Job", observer: JobEventObserver | None) -> None:
        self._job = job
        self._observer = observer

    def put(self, event: dict) -> None:
        name = event.get("event")
        at = event.get("timestamp")
        if name == "job_submitted":
            self._job.on_submit(at=at)
        elif name == "job_staged":
            self._job.on_stage(at=at)
        elif name == "job_started":
            self._job.on_start(at=at)
        elif name == "job_stopped":
            self._job.on_stop(at=at)
        if self._observer is not None:
            self._observer({**event, "job": self._job})
