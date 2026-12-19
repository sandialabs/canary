# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""
Session management for Canary test execution.

A Session represents a specific execution run of a set of jobs within a workspace.
"""

import dataclasses
import datetime
import getpass
import os
import socket
import sys
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any

from .. import config
from .. import version
from ..core import jobjournal
from ..core import jobrecords
from ..core.job import SESSION_CONFIG_FILE
from ..core.job import Job
from ..core.job import Measurements
from ..util import json_helper as json
from ..util import layout
from ..util import logging

if TYPE_CHECKING:
    from ..core.status import Status
    from ..persistence.database import WorkspaceDatabase

logger = logging.get_logger(__name__)


@dataclasses.dataclass
class Session:
    name: str
    jobs: list[Job]
    prefix: Path
    measurements: Measurements = dataclasses.field(default_factory=Measurements)
    job_ids: list[str] = dataclasses.field(default_factory=list)
    #: The job that launched this session (``{"session": ..., "job": ...}``), if a job of
    #: the same workspace did; a session without one is a root, the run a user started.
    parent: dict[str, str] | None = None
    #: The operation that prepared the session, for one no job launched.
    op: str | None = None

    returncode: int = dataclasses.field(init=False, default=-1)
    #: Why the session stopped before its jobs finished (an exception canary raised), if it did.
    error: str | None = dataclasses.field(init=False, default=None)
    started_on: datetime.datetime = dataclasses.field(init=False, default=datetime.datetime.min)
    finished_on: datetime.datetime = dataclasses.field(init=False, default=datetime.datetime.min)
    #: The jobs handed to the runner, a subset of ``jobs``.  Not persisted.
    ran: list[Job] = dataclasses.field(init=False, default_factory=list, repr=False)
    #: Jobs selected but not run, counted by the reason they were excluded.
    excluded: dict[str, int] = dataclasses.field(default_factory=dict)
    #: The rerun strategy (``--only``) the session's jobs were chosen with.
    only: str | None = None
    #: The command and the options the session was asked to run with.
    request: dict[str, Any] = dataclasses.field(default_factory=dict)
    environment: dict[str, Any] = dataclasses.field(default_factory=lambda: host_environment())
    #: The command that started the session (:func:`command_line`).
    argv: list[str] = dataclasses.field(default_factory=lambda: command_line())
    #: Whether its ``session.created`` record is written: once, the first time it is saved.
    created_journaled: bool = dataclasses.field(init=False, default=False, repr=False)

    def __post_init__(self) -> None:
        """Validates session jobs.

        Raises:
            ValueError: If any job in the session is unexpectedly masked.
        """
        if not self.job_ids:
            self.job_ids = [job.id for job in self.jobs]

        for job in self.jobs:
            if job.mask:
                raise ValueError(f"{job}: unexpectedly masked test job")

    @property
    def lockfile(self) -> Path:
        return self.prefix / "session.lock"

    @property
    def config_file(self) -> Path:
        """The configuration the session runs with, written when it is first saved."""
        return self.prefix / SESSION_CONFIG_FILE

    def add_measurement(self, name: str, value: Any) -> None:
        """Add or update a session-level measurement.

        This mirrors the user/plugin-facing job measurement API. Session hooks
        can call this to record workflow, environment, scheduler, agent, or
        reporting metadata.
        """
        self.measurements.add_measurement(name, value)

    @property
    def state(self) -> str:
        """``running`` until the session ends, then ``finished``, or ``crashed`` if canary
        raised an exception that stopped it."""
        if self.error:
            return "crashed"
        return "running" if self.finished_on == datetime.datetime.min else "finished"

    def created(self) -> dict[str, Any]:
        """The payload of the session's ``session.created`` record: what does not change."""
        return {
            "parent": self.parent,
            "op": self.op,
            "root": str(self.prefix.parent.parent.parent),
            "excluded": dict(self.excluded),
            "request": {**self.request, **({"only": self.only} if self.only else {})},
            "environment": self.environment,
            "argv": self.argv,
            "config": SESSION_CONFIG_FILE,
        }

    def current(self) -> dict[str, Any]:
        """The fields of the session's ``session.state`` record now."""
        return {
            "phase": self.state,
            "started_on": _iso(self.started_on),
            "finished_on": _iso(self.finished_on),
            "returncode": self.returncode if self.state != "running" else None,
            "error": self.error,
            "measurements": dict(self.measurements.data),
        }

    def to_lock_data(self, current: dict[str, Any] | None = None) -> dict[str, Any]:
        """Return the session.lock manifest (see :func:`render_lock`)."""
        current = current or self.current()
        jobs = _by_name([{"id": job.id, "name": job.name} for job in self.jobs])
        summary = self.summary() if current["phase"] != "running" else None
        return render_lock(self.name, self.created(), current, jobs, summary)

    def summary(self) -> dict[str, Any]:
        """Outcome counts, and every job that did not pass with why and where it ran (its
        ``exec_path`` in this session)."""
        return summarize([(j.id, j.name, j.status, str(j.workspace.path)) for j in self.jobs])

    def save(self) -> None:
        """Journal the session's state, and what it was asked the first time, then render
        ``session.lock`` from those records; the configuration is written the first time.

        The lock is rendered from what this process just journaled, not from the index,
        which another process may hold past the time a reader waits for it."""
        self.prefix.mkdir(parents=True, exist_ok=True)
        if not self.config_file.exists():
            config.save(self.config_file)
        current = self.current()
        records = [jobrecords.session_state(self.name, authority=jobrecords.OBSERVER, **current)]
        if not self.created_journaled:
            records.insert(0, jobrecords.session_created(self.name, **self.created()))
            self.created_journaled = True
        directory = self.prefix.parent.parent / layout.JOURNAL
        jobjournal.append(jobjournal.writer(directory), records)
        json.safesave(self.lockfile, self.to_lock_data(current), indent=2)

    @staticmethod
    def load_lock_data(path: str | Path) -> dict[str, Any]:
        path = Path(path)
        lockfile = path / "session.lock" if path.is_dir() else path
        return json.loads(lockfile.read_text())

    @property
    def cases(self) -> list["Job"]:
        return self.jobs


def render_lock(
    name: str,
    created: dict[str, Any],
    state: dict[str, Any],
    jobs: list[dict[str, str]],
    summary: dict[str, Any] | None,
) -> dict[str, Any]:
    """``session.lock`` of the session *name*, from the payloads of its ``session.created``
    and latest ``session.state`` records, its *jobs* (id and name) and their *summary*.

    It says what was asked for and, once ``state`` is not ``running``, how it went.  Jobs
    appear by ID and name; each job's full record is its ``testcase.lock`` and its row in the
    workspace database.  ``config`` names the session's configuration file, in its directory.
    """
    phase = state.get("phase") or "running"
    started, finished = state.get("started_on"), state.get("finished_on")
    ended = phase != "running"
    duration = None
    if ended and started and finished:
        then = datetime.datetime.fromisoformat(started)
        duration = (datetime.datetime.fromisoformat(finished) - then).total_seconds()
    return {
        "name": name,
        "parent": created.get("parent"),
        "state": phase,
        "root_at_creation": created.get("root"),
        "returncode": state.get("returncode") if ended else None,
        "error": state.get("error"),
        "started_on": started,
        "finished_on": finished,
        "duration": duration,
        "summary": summary if ended else None,
        "excluded": created.get("excluded") or {},
        "jobs": jobs,
        "request": created.get("request") or {},
        "environment": created.get("environment") or {},
        "argv": created.get("argv") or [],
        "config": created.get("config"),
        "measurements": state.get("measurements") or {},
    }


def summarize(jobs: list[tuple[str, str, "Status", str]]) -> dict[str, Any]:
    """The summary of *jobs*, each ``(id, name, status, exec_path)``, in ``session.lock``."""
    counts = Counter(status.outcome.name for _, _, status, _ in jobs)
    not_passed = [
        {
            "id": id,
            "name": name,
            "outcome": status.outcome.name,
            "reason": status.reason,
            "exec_path": exec_path,
        }
        for id, name, status, exec_path in jobs
        if not status.is_success()
    ]
    return {"total": len(jobs), "outcomes": dict(sorted(counts.items())), "not_passed": not_passed}


def crash(db: "WorkspaceDatabase", prefix: Path, reason: str) -> bool:
    """Journal that the session at *prefix*, which the index shows running, crashed for
    *reason*, and render its ``session.lock`` from the index; return whether it was running.

    Written with the reconciler's authority, so the session's own canary, if it was not dead
    after all, outranks it when it ends.  A lock left ``running`` by a session the index shows
    ended (its last write was lost) is rendered again too."""
    found = db.get_session(prefix.name)
    if found is None:
        return False
    if (found["state"].get("phase") or "running") != "running":
        if (read_lock(prefix) or {}).get("state") == "running":
            _write_lock(db, prefix)
        return False
    times: dict[str, Any] = {"started_on": None, "finished_on": None, "returncode": None}
    now = datetime.datetime.now().isoformat()
    state: dict[str, Any] = {**times, **found["state"], "phase": "crashed"}
    state.update(error=reason, finished_on=now)
    record = jobrecords.session_state(prefix.name, authority=jobrecords.RECONCILER, **state)
    jobjournal.append(jobjournal.writer(db.journal_dir), [record])
    _write_lock(db, prefix)
    return True


def lock_from_index(db: "WorkspaceDatabase", name: str) -> dict[str, Any] | None:
    """``session.lock`` of the session *name* as the index holds it, or ``None``."""
    found = db.get_session(name)
    if found is None:
        return None
    results = db.get_results_for_session(name)
    jobs = _by_name([{"id": r["id"], "name": r["spec_name"]} for r in results])
    summary = summarize([(r["id"], r["spec_name"], r["status"], r["workspace"]) for r in results])
    return render_lock(name, found["created"], found["state"], jobs, summary)


def _by_name(jobs: list[dict[str, str]]) -> list[dict[str, str]]:
    return sorted(jobs, key=lambda job: (job["name"], job["id"]))


def _write_lock(db: "WorkspaceDatabase", prefix: Path) -> None:
    if (data := lock_from_index(db, prefix.name)) is not None:
        json.safesave(prefix / "session.lock", data, indent=2)


def read_lock(prefix: Path) -> dict[str, Any] | None:
    """The ``session.lock`` of the session at *prefix*, or ``None`` if it cannot be read."""
    try:
        data = json.loads((prefix / "session.lock").read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


#: What canary logged while it ran a session, as JSON lines, in the session's directory
#: (``canary log -s``).  The same name as the log a batch's own canary keeps beside it.
LOG_FILE = "canary-events.log"


def new_session_name() -> str:
    """A filesystem-safe name for a new session: the time, to the microsecond."""
    now = datetime.datetime.now()
    return now.isoformat(timespec="microseconds").replace(":", "-")


def _iso(when: datetime.datetime) -> str | None:
    return None if when == datetime.datetime.min else when.isoformat()


def host_environment() -> dict[str, Any]:
    """Who ran the session, where, and with which canary: what differs between sessions."""
    try:
        user = getpass.getuser()
    except Exception:  # no login name in some containers
        user = None
    return {
        "canary_version": version.__version__,
        "host": socket.gethostname(),
        "user": user,
        "pid": os.getpid(),
        "cwd": os.getcwd(),
    }


def command_line() -> list[str]:
    """The command that started this process, as a user would type it.

    ``sys.argv[0]`` is the path of the script or, under ``python -m``, of the module's file,
    which a reader cannot run.  A module other than canary's own is named as such
    (``python3 -m canary_hpc.exec``); anything else is ``canary``.
    """
    main = sys.modules.get("__main__")
    spec = getattr(main, "__spec__", None)
    if spec is not None and getattr(main, "__file__", None) == sys.argv[0]:
        module = spec.name.removesuffix(".__main__")
        if module != "canary":
            return ["python3", "-m", module, *sys.argv[1:]]
    return ["canary", *sys.argv[1:]]
