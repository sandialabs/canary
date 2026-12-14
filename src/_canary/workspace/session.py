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
from typing import Any

from .. import config
from .. import version
from ..core.job import SESSION_CONFIG_FILE
from ..core.job import Job
from ..core.job import Measurements
from ..util import json_helper as json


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
    environment: dict[str, Any] = dataclasses.field(default_factory=lambda: _environment())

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

    def to_lock_data(self) -> dict[str, Any]:
        """Return the session.lock manifest.

        Written when the session is prepared and rewritten as it starts and ends, so it
        always says what was asked for and, once ``state`` is not ``running``, how it went.
        Jobs appear by ID and name; each job's full record is its ``testcase.lock`` and its
        row in the workspace database.  ``config`` names the session's configuration file,
        in its directory.
        """
        finished = self.state != "running"
        return {
            "name": self.name,
            "parent": self.parent,
            "state": self.state,
            "root_at_creation": str(self.prefix.parent.parent.parent),
            "returncode": self.returncode if finished else None,
            "error": self.error,
            "started_on": _iso(self.started_on),
            "finished_on": _iso(self.finished_on),
            "duration": (self.finished_on - self.started_on).total_seconds()
            if finished and self.started_on != datetime.datetime.min
            else None,
            "summary": self.summary() if finished else None,
            "excluded": dict(self.excluded),
            "jobs": [{"id": job.id, "name": job.name} for job in self.jobs],
            "request": {**self.request, **({"only": self.only} if self.only else {})},
            "environment": self.environment,
            "argv": command_line(),
            "config": SESSION_CONFIG_FILE,
            "measurements": dict(self.measurements.data),
        }

    def summary(self) -> dict[str, Any]:
        """Outcome counts, and every job that did not pass with why and where it ran (its
        ``exec_path`` in this session)."""
        counts = Counter(job.status.outcome.name for job in self.jobs)
        not_passed = [
            {
                "id": job.id,
                "name": job.name,
                "outcome": job.status.outcome.name,
                "reason": job.status.reason,
                "exec_path": str(job.workspace.path),
            }
            for job in self.jobs
            if not job.status.is_success()
        ]
        return {
            "total": len(self.jobs),
            "outcomes": dict(sorted(counts.items())),
            "not_passed": not_passed,
        }

    def save(self) -> None:
        """Write session.lock as plain JSON, and the session's configuration the first time."""
        self.prefix.mkdir(parents=True, exist_ok=True)
        if not self.config_file.exists():
            config.save(self.config_file)
        json.safesave(self.lockfile, self.to_lock_data(), indent=2)

    @staticmethod
    def load_lock_data(path: str | Path) -> dict[str, Any]:
        path = Path(path)
        lockfile = path / "session.lock" if path.is_dir() else path
        return json.loads(lockfile.read_text())

    @property
    def cases(self) -> list["Job"]:
        return self.jobs


def new_session_name() -> str:
    """A filesystem-safe name for a new session: the time, to the microsecond."""
    now = datetime.datetime.now()
    return now.isoformat(timespec="microseconds").replace(":", "-")


def _iso(when: datetime.datetime) -> str | None:
    return None if when == datetime.datetime.min else when.isoformat()


def _environment() -> dict[str, Any]:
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
