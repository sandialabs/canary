# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import copy
import dataclasses
import datetime
import getpass
import hashlib
import io
import math
import numbers
import os
import re
import traceback
import uuid
from abc import ABC
from abc import abstractmethod
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from shutil import copyfile
from typing import TYPE_CHECKING
from typing import Any
from typing import Generator
from typing import Literal
from typing import Mapping
from typing import MutableMapping
from typing import Sequence
from typing import TypeVar
from typing import cast

from .. import config
from ..plugins import canaryconf
from ..util import json_helper as json
from ..util import logging
from ..util.executable import Executable
from ..util.string import SimpleTemplate
from .error import TestDiffed
from .error import TestFailed
from .error import TestSkipped
from .error import TestTimedOut
from .expression import Expression
from .jobspec import BaselineCopyAction
from .jobspec import BaselineScriptAction
from .jobspec import short_id
from .logscan import FAILURE_MEASUREMENT
from .logscan import error_reason
from .logscan import raised_reason
from .logscan import read_log_tail
from .status import Status
from .timekeeper import Timekeeper

if TYPE_CHECKING:
    from ..execution.launcher import Launcher
    from ..resource_pool.rpool import NodeRequest
    from .execspace import ExecutionSpace
    from .jobspec import JobSpec
    from .jobspec import Mask

logger = logging.get_logger(__name__)


class BaselineError(Exception):
    """A job's baseline was not updated: its baseline script failed."""


class JobPhase(str, Enum):
    PENDING = "PENDING"
    STAGING = "STAGING"
    RUNNING = "RUNNING"
    FINISHING = "FINISHING"
    DONE = "DONE"

    def __serialize__(self) -> str:
        return self.value

    @classmethod
    def __deserialize__(cls, d: "dict[str, Any] | str") -> "JobPhase":
        if isinstance(d, str):
            return cls(d)
        return cls(d["value"])


@dataclass
class AnyMatcher:
    __slots__ = ("choices",)
    choices: set[str]

    def __post_init__(self) -> None:
        self.choices = {choice.lower() for choice in self.choices}

    def __call__(self, name: str) -> bool:
        return name.lower() in self.choices


@dataclass(frozen=True, slots=True)
class Dependency:
    job: "Job"
    when: str | None

    def __serialize__(self) -> dict[str, Any]:
        # The upstream job is stored once, in the ``upstream`` table of the job being
        # saved (Job.__serialize__): nested here, it was repeated on every path to it.
        return {"job": {"id": self.job.id}, "when": self.when}

    @classmethod
    def __deserialize__(cls, d: dict) -> "Dependency":
        return cls(**d)

    def is_satisfied(self) -> bool:
        from .status import Category

        if not self.job.is_done():
            return False
        when = self.when
        if when is None:
            return True
        assert isinstance(when, str)
        if when in ("*", "always"):
            return self.job.is_done()
        if when == "on_success":
            return self.job.status.category is Category.PASS
        elif when == "on_failure":
            return self.job.status.category is Category.FAIL
        if when.startswith("on_"):
            raise ValueError(f"Unknown dependency when={when!r}")
        expr = Expression.compile(when)
        choices = (self.job.status.category.name, self.job.status.outcome.name)
        return expr.evaluate(AnyMatcher(set(choices)))

    def is_done(self) -> bool:
        return self.job.is_done()


@dataclasses.dataclass(slots=True)
class JobState:
    phase: JobPhase = JobPhase.PENDING

    def __post_init__(self) -> None:
        if isinstance(self.phase, str):
            self.phase = JobPhase(self.phase)

    def __serialize__(self) -> dict[str, Any]:
        return {"phase": self.phase}

    @classmethod
    def __deserialize__(cls, d: dict) -> "JobState":
        d["phase"] = d.pop("phase", JobPhase.PENDING)
        if isinstance(d["phase"], str):
            d["phase"] = JobPhase(d["phase"])
        return cls(**d)

    def reset(self) -> None:
        self.phase = JobPhase.PENDING

    def is_pending(self) -> bool:
        return self.phase == JobPhase.PENDING

    def is_submitted(self) -> bool:
        return self.phase == JobPhase.PENDING

    def is_running(self) -> bool:
        return self.phase == JobPhase.RUNNING

    def is_finishing(self) -> bool:
        return self.phase == JobPhase.FINISHING

    def is_done(self) -> bool:
        return self.phase == JobPhase.DONE


def unnest_measurements(stored: dict[str, Any]) -> dict[str, Any]:
    """A job's measurements by name, from a lock file or result row of any canary version.

    Older versions stored them under ``data`` (``{"data": {...}}``); every version tags
    them with ``__type__``, which is dropped.
    """
    if set(stored) - {"__type__"} == {"data"} and isinstance(stored["data"], dict):
        stored = stored["data"]
    return {k: v for k, v in stored.items() if k != "__type__"}


@dataclasses.dataclass
class Measurements:
    data: dict[str, Any] = dataclasses.field(default_factory=dict)

    def __serialize__(self) -> dict[str, Any]:
        return dict(self.data)  # stored by name, as a session's are

    @classmethod
    def __deserialize__(cls, d: dict) -> "Measurements":
        return cls(data=unnest_measurements(d))

    def add_measurement(self, name: str, value: Any) -> None:
        self.data[name] = value

    def update(self, m: "dict | Measurements") -> None:
        if isinstance(m, Measurements):
            self.data.update(m.data)
        else:
            self.data.update(m)

    def reset(self) -> None:
        self.data.clear()

    def items(self) -> Generator[tuple[str, Any], None, None]:
        for item in self.data.items():
            yield item


#: Set in a job's environment: its lock file, id, session and run (``canary annotate`` and
#: ``TestInstance.open`` read them).
LOCKFILE_ENV = "CANARY_LOCKFILE"
SESSIONS_DIR_ENV = "CANARY_SESSIONS_DIR"
JOB_ID_ENV = "CANARY_JOB_ID"
SESSION_ENV = "CANARY_SESSION"
#: The event log of a canary a job runs (a batch's), in the job's directory.
EVENTS_FILE = "canary-events.log"
ATTEMPT_ENV = "CANARY_ATTEMPT"
#: A session's configuration, in its directory.
SESSION_CONFIG_FILE = "config.json"


def attempt_of(submitted: float) -> int:
    """The run a job's records belong to, from when it was submitted (``Timekeeper``'s
    ``_submitted``): that time in microseconds.

    Results are ordered by submission time today, so a rerun's records outrank the earlier
    run's.  A job not yet submitted is attempt 0.
    """
    return int(round(submitted * 1e6)) if submitted >= 0 else 0


def default_author() -> str:
    """Who adds a record when no author is given: the user running canary."""
    try:
        return getpass.getuser()
    except Exception:  # no USER/LOGNAME and no passwd entry (some containers)
        return "unknown"


#: The record kinds only canary adds: it reads them back (``dependency``: which run of each
#: upstream a job used).
CANARY_KINDS = frozenset({"dependency", "in_place"})


def make_record(kind: str, record: dict[str, Any], *, author: str) -> dict[str, Any]:
    """A record of how a run came to be, stamped with an id, the date and its author.

    Raises:
        ValueError: If *kind* is one of :data:`CANARY_KINDS` and *author* is not canary.
    """
    if not kind:
        raise ValueError("a record needs a kind")
    if kind in CANARY_KINDS and author != "canary":
        raise ValueError(
            f"record kind {kind!r} is canary's own (which run of each upstream job a job "
            "used); give yours another kind, such as 'inputs'"
        )
    if not author:
        raise ValueError("a record needs an author")
    if not isinstance(record, dict):
        raise TypeError(f"a record must be a dict, not {type(record).__name__}")
    return {
        "id": uuid.uuid4().hex,
        "author": author,
        "date": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "kind": kind,
        "record": dict(record),
    }


def dependency_record(dep: Dependency) -> dict[str, Any]:
    """Which run of an upstream job a job used: the session that produced it, and its outcome."""
    upstream = dep.job
    return {
        "id": upstream.id,
        "name": upstream.spec.fullname,
        "session": upstream.workspace.session,
        "exec_path": str(upstream.workspace.path),
        "outcome": upstream.status.outcome.name,
        "when": dep.when,
    }


@dataclasses.dataclass(frozen=True)
class LastRun:
    """What a run in place keeps of the job's last run.

    All but what canary itself concluded from that run: its ``failure`` measurement and its
    records (which upstream runs it used, a warning about its log).
    """

    measurements: dict[str, Any]
    records: list[dict[str, Any]]

    @classmethod
    def of(cls, job: "Job") -> "LastRun":
        measurements = {k: v for k, v in job.measurements.items() if k != FAILURE_MEASUREMENT}
        # A record's id is unique in the journal, so a copy needs one of its own.
        records = [
            {**record, "id": uuid.uuid4().hex}
            for record in job.records
            if record.get("author") != "canary"
        ]
        return cls(measurements, records)


class BaseJob(ABC):
    # ---- required data attributes (enforced by convention) ----

    def __init__(self) -> None:
        self.status = Status()
        self.state = JobState()
        self.measurements = Measurements()
        self.timekeeper = Timekeeper()

    def __serialize__(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "state": self.state,
            "measurements": self.measurements,
            "timekeeper": self.timekeeper,
        }

    def _apply_base_state(self, d: dict[str, Any]) -> None:
        if "status" in d:
            self.status = d["status"]
        if "state" in d:
            self.state = d["state"]
        if "measurements" in d:
            self.measurements = d["measurements"]
        if "timekeeper" in d:
            self.timekeeper = d["timekeeper"]

    @property
    @abstractmethod
    def id(self) -> str: ...

    @property
    def short_id(self) -> str:
        """The id as shown (:func:`~_canary.core.jobspec.short_id`)."""
        return short_id(self.id)

    # ---- scheduler sizing/resources ----
    @property
    def exclusive(self) -> bool:
        return False

    def watchdog_timeout(self) -> float | None:
        """Worst-case seconds this job may legitimately occupy a worker, or ``None``.

        The worker watchdog is a last-resort backstop for jobs whose own timeout
        enforcement failed.  By default it uses ``timeout_multiplier * timeout``.
        Jobs whose lifetime includes time not covered by :attr:`timeout` -- e.g.
        HPC batches waiting in a scheduler queue before their wall clock starts
        -- override this to return their full budget, so the watchdog never
        fires while the job is legitimately waiting.
        """
        return None

    def resource_checkout_timeout(self) -> float | None:
        """Seconds a pool that leases its resources (a pool server) is asked to hold them:
        the job's hard limit, past which it is killed.  Local pools ignore it."""
        return config.timeout_multiplier() * self.timeout

    @abstractmethod
    def required_resources(self) -> list["NodeRequest"]: ...

    @abstractmethod
    def assign_resources(self, arg: dict[str, dict]) -> None: ...

    @abstractmethod
    def free_resources(self) -> dict[str, dict]: ...

    # ---- dependency gating / dispatch readiness ----
    @abstractmethod
    def refresh_readiness(self) -> None:
        """Side-effecting: may mark job DONE + BLOCKED, etc."""

    @abstractmethod
    def is_runnable(self) -> bool:
        """True if it could still run in the future."""

    @abstractmethod
    def is_ready(self) -> bool:
        """True if it can be dispatched now."""

    def validate_enqueuable(self) -> None:
        # Keep the rule centralized; queue shouldn’t know phases.
        if self.state.phase not in (JobPhase.PENDING,):
            raise ValueError(f"not enqueuable: phase={self.state.phase}")

    # ---- lifecycle hooks (called by queue) ----
    def on_submit(self, at: float | None = None) -> None:
        self.timekeeper.maybe_open(at=at)
        self.state.phase = JobPhase.PENDING

    def on_stage(self, at: float | None = None) -> None:
        self.state.phase = JobPhase.STAGING
        self.timekeeper.maybe_stage(at=at)

    def on_start(self, at: float | None = None) -> None:
        self.state.phase = JobPhase.RUNNING
        self.timekeeper.maybe_start(at=at)

    def on_stop(self, at: float | None = None) -> None:
        self.state.phase = JobPhase.FINISHING
        self.timekeeper.maybe_stop(at=at)

    def on_finish(self, at: float | None = None) -> None:
        self.state.phase = JobPhase.DONE
        self.timekeeper.maybe_close(at=at)

    # ---- executor integration ----
    @property
    @abstractmethod
    def timeout(self) -> float: ...

    @abstractmethod
    def refresh(self) -> None: ...

    @abstractmethod
    def save(self) -> None: ...

    def set_status(
        self,
        category: str | None = None,
        outcome: str | None = None,
        reason: str | None = None,
        code: int = -1,
    ) -> None:
        self.status.set(category=category, outcome=outcome, reason=reason, code=code)

    # ---- presentation ----
    @abstractmethod
    def display_name(self, **kwargs: Any) -> str: ...

    def identity_label(self) -> str:
        return "job"

    def result_label(self) -> str:
        return self.status.outcome.label

    def add_measurement(self, name: str, value: Any, *, replace: bool = False) -> bool:
        """Record *value* as the job's measurement *name*; return whether it is now the
        job's value.

        Canary, its plugins and hooks all record through here, so the first value recorded
        under a name in a run is kept: a second is journaled and warned of, and loses,
        unless *replace* (to update one's own).  Plugins should prefix their names
        (``myplugin.name``) to stay out of the way.
        """
        from . import jobjournal

        taken = self.measurements.data
        if jobjournal.measurement_action(self.display_name(), name, taken, replace=replace) == (
            jobjournal.jobrecords.OVERRULED
        ):
            jobjournal.record_overruled(cast("Job", self), name, value)
            return False
        self.measurements.add_measurement(name, value)
        return True


T = TypeVar("T")


def as_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, numbers.Real):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


def same_parameter(actual: Any, wanted: Any) -> bool:
    """Whether a dependency's parameter value *actual* is *wanted*.

    vvtest parameters are strings (``ns="1"``, ``dt="1e-3"``) while callers often pass
    numbers, possibly computed with different rounding, so numeric values, including
    numeric strings, compare with :func:`math.isclose`.
    """
    if actual == wanted:
        return True
    a, w = as_number(actual), as_number(wanted)
    return a is not None and w is not None and math.isclose(a, w, rel_tol=1e-9, abs_tol=1e-12)


def find_dependency(
    owner: str,
    candidates: Sequence[tuple[T, tuple[str, ...], Mapping[str, Any]]],
    name: str | None,
    params: dict[str, Any],
) -> T | None:
    """The candidate whose names include *name* and whose parameters include *params*.

    *candidates* are ``(dependency, names, parameters)``.  Parameters not in *params*
    (``cpus``, ``runtime``, or any the caller does not vary) do not take part; values
    compare with :func:`same_parameter`.

    Raises:
        ValueError: if more than one candidate matches.
    """
    matches = [
        dep
        for dep, names, parameters in candidates
        if (name is None or name in names)
        and all(
            key in parameters and same_parameter(parameters[key], v) for key, v in params.items()
        )
    ]
    if len(matches) > 1:
        args = ([repr(name)] if name else []) + [f"{k}={v!r}" for k, v in params.items()]
        query = ", ".join(args)
        raise ValueError(f"{owner}: {len(matches)} dependencies match get_dependency({query})")
    return matches[0] if matches else None


class _UpstreamJob:
    """A job in its dependent's ``upstream`` table, stored without a table of its own."""

    __slots__ = ("job",)

    def __init__(self, job: "Job") -> None:
        self.job = job

    def __serialize__(self) -> dict[str, Any]:
        return self.job._fields()

    @classmethod
    def __deserialize__(cls, d: dict[str, Any]) -> "Job":
        return Job.__deserialize__(d)


def _resolve(dep: Dependency, table: Mapping[str, "Job"]) -> Dependency:
    """*dep* with its upstream taken from *table*, if it holds only the upstream's id.

    Lock files written before the ``upstream`` table nest the whole upstream job.
    """
    if isinstance(dep.job, Mapping):
        return Dependency(job=table[dep.job["id"]], when=dep.when)
    return dep


class Job(BaseJob):
    def __init__(
        self,
        spec: "JobSpec",
        workspace: "ExecutionSpace",
        dependencies: list[Dependency] | None = None,
        rparameters: dict[str, int] | None = None,
    ) -> None:
        super().__init__()
        self.spec = spec
        self.workspace = workspace
        # Resource parameters are computed once (from the spec) and thereafter
        # persisted with the job.  When re-hydrating a job from its lock file we
        # MUST honor the stored value instead of recomputing: recomputation
        # depends on the live resource pool (available slots per node), which is
        # transient during a run and would otherwise raise spuriously.
        self.rparameters = spec.rparameters if rparameters is None else rparameters
        canaryconf.load_for_spec(config.pluginmanager, spec)
        pm = config.pluginmanager.hook
        self.launcher: "Launcher" = pm.canary_runtest_launcher(case=self)
        self._mask: Mask | None = None

        # Resources assigned to this test during execution
        self._allocation: dict[str, Any] = {"metadata": {}, "resources": {}, "state": "inactive"}
        self.variables: dict[str, str | None] = self.get_environ_from_spec()

        self.dependencies: list[Dependency] = dependencies or []
        self.records: list[dict[str, Any]] = []
        #: Arguments the run adds to the job's command line (``canary run ... -- ARGS``).
        self.script_args: list[str] = []
        #: The run this one continues, in its directory: set for a job run in place.
        self.last_run: LastRun | None = None

    def __eq__(self, other) -> bool:
        if not isinstance(other, Job):
            return NotImplemented
        return self.id == other.id

    def __str__(self) -> str:
        return self.spec.display_name()

    def __repr__(self) -> str:
        return self.spec.display_name()

    def __serialize__(self) -> dict[str, Any]:
        upstream = {job.id: _UpstreamJob(job) for job in self.upstream_jobs()}
        return self._fields() | {"upstream": upstream}

    def _fields(self) -> dict[str, Any]:
        return super().__serialize__() | {
            "spec": self.spec,
            "workspace": self.workspace,
            "dependencies": self.dependencies,
            "variables": self.variables,
            # A done job holds nothing, whenever the executor gets round to freeing it.
            "allocation": self._allocation
            if not self.state.is_done()
            else {**self._allocation, "state": "inactive"},
            "rparameters": self.rparameters,
            "mask": self._mask,
            "records": self.records,
            "script_args": self.script_args,
        }

    @classmethod
    def __deserialize__(cls, d: dict[str, Any]) -> "Job":
        obj = cls(
            spec=d["spec"],
            workspace=d["workspace"],
            dependencies=d["dependencies"],
            rparameters=d.get("rparameters"),
        )
        obj._apply_base_state(d)
        if variables := d.get("variables"):
            obj.variables = variables
        if allocation := d.get("allocation"):
            obj._allocation = allocation
            obj._allocation.setdefault("metadata", {})
            obj._allocation.setdefault("resources", {})
            obj._allocation.setdefault("state", "inactive")
        if mask := d.get("mask"):
            obj._mask = mask
        obj.records = list(d.get("records") or [])
        obj.script_args = list(d.get("script_args") or [])
        if table := d.get("upstream"):
            for job in (*table.values(), obj):
                job.dependencies = [_resolve(dep, table) for dep in job.dependencies]
        return obj

    def add_record(self, kind: str, record: dict[str, Any], *, author: str) -> dict[str, Any]:
        """Append a record of how this run came to be; records are never replaced.

        *kind* is ``run``, ``description``, ``note``, ``software``, ``file`` or a plugin's
        own (``myplugin.kind``); ``dependency`` is canary's own (:data:`CANARY_KINDS`).
        *author* names who added it: a plugin, a person or an agent.
        """
        entry = make_record(kind, record, author=author)
        self.records.append(entry)
        return entry

    @property
    def in_place(self) -> bool:
        """Whether this run continues the last one, in its directory."""
        return self.last_run is not None

    @property
    def log_start(self) -> dict[str, int]:
        """Where this run's output starts in its logs (:func:`log_start`)."""
        return log_start(self.records)

    @property
    def id(self) -> str:
        return self.spec.id

    @property
    def short_id(self) -> str:
        return self.spec.short_id

    @property
    def exclusive(self) -> bool:
        return self.spec.exclusive

    def get_artifacts(self) -> list[str]:
        artifacts: list[str] = []
        for artifact in self.spec.artifacts:
            if artifact.active(self.status):
                matches = self.workspace.dir.rglob(artifact.pattern)
                artifacts.extend([str(match.relative_to(self.workspace.dir)) for match in matches])
        return artifacts

    @property
    def upstreams(self) -> list["Job"]:
        return [d.job for d in self.dependencies]

    def upstream_jobs(self) -> list["Job"]:
        """Every job this one depends on, directly or not, each once."""
        seen: dict[str, Job] = {}
        stack = list(self.upstreams)
        while stack:
            job = stack.pop()
            if job.id not in seen and job is not self:
                seen[job.id] = job
                stack.extend(job.upstreams)
        return list(seen.values())

    def get_dependency(self, name: str | None = None, /, **params: Any) -> "Job | None":
        """The dependency named *name* (name or family) whose parameters include *params*."""
        candidates = [
            (d.job, (d.job.name, d.job.family), d.job.spec.parameters | d.job.spec.meta_parameters)
            for d in self.dependencies
        ]
        return find_dependency(self.name, candidates, name, params)

    @property
    def stdout(self) -> str:
        return self.spec.stdout

    @property
    def stderr(self) -> str | None:
        return self.spec.stderr

    @property
    def file(self) -> Path:
        return self.spec.file

    @property
    def family(self) -> str:
        return self.spec.family

    @property
    def fullname(self) -> str:
        return self.spec.fullname

    @property
    def name(self) -> str:
        return self.spec.name

    @property
    def timeout(self) -> float:
        return self.spec.timeout

    @property
    def attributes(self) -> dict[str, Any]:
        return self.spec.attributes

    @property
    def mask(self) -> "Mask":
        if self._mask is None:
            return self.spec.mask
        return self._mask

    @mask.setter
    def mask(self, arg: "Mask") -> None:
        self._mask = arg

    @property
    def view_path(self) -> Path:
        return self.spec.view_dir

    def display_name(self, **kwargs) -> str:
        return self.spec.display_name(**kwargs)

    def set_status(
        self,
        category: str | None = None,
        outcome: str | None = None,
        reason: str | None = None,
        code: int = -1,
    ) -> None:
        self.status.set(category=category, outcome=outcome, reason=reason, code=code)

    def add_variables(self, **kwds: str) -> None:
        self.variables.update(kwds)

    def statline(self, style: Literal["none", "rich", "html"] = "none") -> str:
        status_name = self.status.display_name(style=style)
        name = self.display_name(style=style, resolve=True)
        return f"{status_name} {name}"

    def set_attribute(self, name: str, value: Any) -> None:
        self.spec.set_attribute(name, value)

    def set_attributes(self, **kwds: Any) -> None:
        self.spec.set_attributes(**kwds)

    def get_attribute(self, name: str, default: Any = None, /) -> None | Any:
        return self.spec.attributes.get(name, default)

    @property
    def cpus(self) -> int:
        return self.rparameters.get("cpus") or 1

    @property
    def gpus(self) -> int:
        return self.rparameters.get("gpus") or 0

    @property
    def nodes(self) -> int:
        return self.rparameters.get("nodes") or 1

    @property
    def cpu_ids(self) -> list[str]:
        return [str(_["id"]) for _ in self.resources.get("cpus", [])]

    @property
    def gpu_ids(self) -> list[str]:
        return [str(_["id"]) for _ in self.resources.get("gpus", [])]

    @property
    def node_ids(self) -> list[str]:
        """The IDs of the pool nodes the job was given, in allocation order."""
        return [node for node in self.resources_by_node if node]

    @property
    def resources_by_node(self) -> dict[str, dict[str, list[str]]]:
        """The IDs of the job's resource instances grouped by node:
        ``resources_by_node[node][type] = [id, ...]``.

        Node and instance IDs are the pool's labels; under a scheduler they need not match
        the hosts or devices the scheduler chose.  Instances recorded without a node are
        grouped under ``""``.
        """
        grouped: dict[str, dict[str, list[str]]] = {}
        for type, instances in self.resources.items():
            for instance in instances:
                node = grouped.setdefault(str(instance.get("node", "")), {})
                node.setdefault(type, []).append(str(instance["id"]))
        return grouped

    def size(self) -> float:
        vec: list[float | int] = [self.timeout]
        for name, value in self.rparameters.items():
            if name == "nodes":
                continue
            vec.append(value)
        return math.sqrt(sum(_**2 for _ in vec))

    @property
    def allocation(self) -> dict[str, Any]:
        """What the pool checked out for the job: its ``resources`` and the pool's
        ``metadata`` (a lease's host, for one)."""
        return self._allocation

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
        return self._allocation["resources"]

    def assign_resources(self, arg: dict[str, dict]) -> None:
        self._allocation.clear()
        self._allocation.update(copy.deepcopy(arg))
        self._allocation.setdefault("metadata", {})
        self._allocation.setdefault("resources", {})
        self._allocation["state"] = "active" if self._allocation["resources"] else "inactive"

        # Set resource-type variables.  A multi-node job's IDs are comma-separated on a
        # node and colon-separated between nodes, in the order of CANARY_NODE_IDS.
        # Instances recorded without a node come in one segment after the nodes', so the
        # first segments still line up with CANARY_NODE_IDS.
        vars: dict[str, str] = {}
        by_node = self.resources_by_node
        groups = [by_node[node] for node in self.node_ids]
        if "" in by_node:
            groups.append(by_node[""])
        for type, instances in self._allocation["resources"].items():
            varname = type[:-1] if type[-1] == "s" else type
            value = ""
            if instances:
                value = ":".join(",".join(group.get(type, [])) for group in groups)
            vars[f"{varname}_ids"] = self.variables[f"CANARY_{varname.upper()}_IDS"] = value
        if node_ids := self.node_ids:
            vars["node_ids"] = self.variables["CANARY_NODE_IDS"] = ",".join(node_ids)

        # Look for variables to expand
        for key, value in self.variables.items():
            if value is not None:
                self.variables[key] = expand_placeholders(value, vars)

    def free_resources(self) -> dict[str, dict]:
        if self._allocation.get("state") != "active":
            return {"metadata": {}, "resources": {}}
        freed = copy.deepcopy(self._allocation)
        freed.pop("state")
        self._allocation["state"] = "inactive"
        return freed

    def required_resources(self) -> list["NodeRequest"]:
        from ..resource_pool.rpool import NodeRequest

        nodes = int(self.rparameters.get("nodes") or 1)
        if nodes <= 0:
            nodes = 1

        requests = [NodeRequest() for _ in range(nodes)]

        for name, value in self.rparameters.items():
            if name == "nodes":
                continue

            total = int(value)
            if total <= 0:
                continue

            counts = split_count(total, nodes)
            for request, count in zip(requests, counts):
                request.add(name, count)

        return requests

    def is_done(self) -> bool:
        return self.state.is_done()

    def dropped(self) -> bool:
        return self.status.is_skipped()

    def is_runnable(self) -> bool:
        """True if this job could still run in the future."""
        if self.state.is_done():
            return False
        if self.status.is_skipped():
            return False
        self.refresh_readiness()
        if self.state.is_done():
            return False
        return True

    def refresh_readiness(self) -> None:
        if self.state.is_done() or not self.dependencies:
            return
        for dep in self.dependencies:
            if not dep.is_done():
                continue
            if not dep.is_satisfied():
                self.blocked_by_dependency(dep)
                return

    def blocked_by_dependency(self, dep: Dependency) -> None:
        """Mark this job terminal because a dependency did not satisfy its run condition."""
        if self.state.is_done() and not self.status.is_unset():
            return
        self.state.phase = JobPhase.DONE
        self.status = Status.BLOCKED(
            f"Dependency {dep.job.name} finished with {dep.job.status.outcome.name!r}; "
            f"needed {dep.when!r}"
        )
        self.timekeeper.maybe_close()
        self.save()

    def is_ready(self) -> bool:
        if not self.dependencies:
            return True
        if self.state.is_done() or self.state.is_running():
            return False
        self.refresh_readiness()
        if not self.is_runnable():
            return False
        all_satisfied = all(d.is_satisfied() for d in self.dependencies if d.is_done())
        all_done = all(d.is_done() for d in self.dependencies)
        return all_satisfied and all_done

    @property
    def lockfile(self) -> Path:
        return self.workspace.joinpath("testcase.lock")

    def create_workspace(self) -> None:
        """Make the job's directory with empty logs.  In place, it is kept and the log goes on."""
        self.workspace.create(exist_ok=True)
        with self.workspace.openfile(self.stdout, "a" if self.in_place else "w") as file:
            stamp = datetime.datetime.now().strftime("%Y-%m-%d-%H:%M:%S.%f")
            what = "Running again in place in" if self.in_place else "Creating workspace root at"
            file.write(f"[{stamp}] {what} {self.workspace}\n")
        if self.stderr is not None:
            if not self.in_place:
                self.workspace.unlink(self.stderr, missing_ok=True)
            self.workspace.touch(self.stderr)

    def restore_workspace(self) -> None:
        self.workspace.remove(missing_ok=True)
        self.create_workspace()

    def setup(self) -> None:
        """Prepare the job's directory: a new one, or in place the one its last run left, to
        which only the files missing from it are added."""
        self.timekeeper.stage()
        self.measurements.reset()  # in place, those of the last run return at the end
        self.records.clear()
        if self.last_run is not None:
            self.records.extend(self.last_run.records)
            self.add_record("in_place", {"log_start": self.log_sizes()}, author="canary")
        for dep in self.dependencies:
            self.add_record("dependency", dependency_record(dep), author="canary")
        if not self.in_place:
            self.workspace.remove(missing_ok=True)
        self.create_workspace()
        copy_all_resources = bool(config.get("copy_all_resources"))
        input_inventory: list[dict[str, Any]] = []
        prefix = datetime.datetime.now().strftime("%Y-%m-%d-%H:%M:%S.%f")
        with open(self.workspace.joinpath(self.stdout), "a") as file:
            file.write(f"[{prefix}] Preparing test: {self.name}\n")
            file.write(f"[{prefix}] Directory: {self.workspace.dir}\n")
            file.write(f"[{prefix}] Linking and copying working files...\n")
            # The test file is always copied, so the job keeps the version it ran.  Its
            # directory goes on PYTHONPATH (get_environ_from_spec) so a test can still import
            # modules beside it, as it could through a link.  A meta job's file is one its
            # backend writes into the job's directory.
            if not self.spec.meta and not self.has_input(self.spec.file.name):
                file.write(f"[{prefix}] Copying {self.spec.file} to {self.workspace}\n")
                self.workspace.copy(self.spec.file)
                input_inventory.append(_input_record(self.spec.file, self.spec.file.name, "copy"))
            for asset in self.spec.assets:
                if asset.action not in ("copy", "link"):
                    continue
                if self.has_input(asset.dst or asset.src.name):
                    continue
                if not asset.src.exists():
                    raise MissingSourceError(asset.src)
                if Path(os.path.normpath(asset.dst or asset.src.name)).parts[:1] in (
                    ("testcase.lock",),
                    (".canary",),
                ):
                    raise ValueError(
                        f"{asset.src} would be put at {asset.dst or asset.src.name}, "
                        "which canary keeps in the job's directory"
                    )
                try:
                    dest_name = asset.dst or asset.src.name
                    if asset.action == "copy" or copy_all_resources:
                        file.write(f"[{prefix}] Copying {asset.src} to {self.workspace}\n")
                        self.workspace.copy(asset.src, asset.dst)
                        input_inventory.append(_input_record(asset.src, dest_name, "copy"))
                    else:
                        file.write(f"[{prefix}] Linking {asset.src} to {self.workspace}\n")
                        self.workspace.link(asset.src, asset.dst)
                        input_inventory.append(_input_record(asset.src, dest_name, "link"))
                except Exception:
                    logger.exception("FAILED")
                    raise
        for b in self.spec.baseline:
            if isinstance(b, BaselineCopyAction):
                input_inventory.append(
                    _input_record(self.spec.file.parent / b.dst, str(b.src), "baseline")
                )
        if self.last_run is not None:
            # What was there already is what the last run's inventory says it is
            added = {item["dest"] for item in input_inventory}
            inputs = self.last_run.measurements.get("inputs") or []
            input_inventory[:0] = [item for item in inputs if item["dest"] not in added]
        self.add_measurement("inputs", input_inventory, replace=True)

    def has_input(self, dest: str | Path) -> bool:
        """Whether the job runs in place and *dest*, relative to its directory, is there."""
        return self.in_place and os.path.lexists(self.workspace.dir / dest)

    def log_sizes(self) -> dict[str, int]:
        """The size of each of the job's logs, in bytes, by name."""
        logs = {name: self.workspace.dir / name for name in (self.stdout, self.stderr) if name}
        return {name: log.stat().st_size for name, log in logs.items() if log.is_file()}

    def keep_last_measurements(self) -> None:
        """In place, once the run has ended: keep each measurement of the last run that this
        one did not record again.  (Added any earlier it would win: the first value recorded
        under a name is kept.)"""
        from . import jobjournal

        if self.last_run is None:
            return
        jobjournal.merge_job(self)  # what the job's own processes recorded
        for name, value in self.last_run.measurements.items():
            if name not in self.measurements.data:
                self.add_measurement(name, value)

    def run(self) -> None:
        from .status import Outcome

        code: int
        xstatus = self.spec.xstatus
        try:
            if self.is_runnable():
                self.timekeeper.start()
                with self.workspace.openfile(self.stdout, "a") as fh:
                    prefix = datetime.datetime.now().strftime("%Y-%m-%d-%H:%M:%S.%f")
                    fh.write(f"[{prefix}] Begin executing {self.spec.fullname}\n")
                with self.workspace.enter():
                    self.state.phase = JobPhase.RUNNING
                    self.save()
                    code = self.launcher.run(job=self)
                    self.update_status_from_exit_code(code=code)
                self.timekeeper.stop()
        except KeyboardInterrupt:
            self.status = Status.INTERRUPTED()
        except SystemExit as e:
            self.update_status_from_exit_code(code=e.code or 0)
        except TestDiffed as e:
            stat = "XDIFF" if xstatus == Outcome.DIFFED.value else "DIFFED"
            default_reason = None
            if stat == "DIFFED":
                default_reason = "Empty TestDiffed exception raised during execution"
            self.status.set(outcome=stat, reason=default_reason if not e.args else e.args[0])
        except TestFailed as e:
            f_status = Outcome.FAILED.value
            stat = "XFAIL" if (xstatus == f_status or xstatus < 0) else "FAILED"
            default_reason = None
            if stat == "FAILED":
                default_reason = "Empty TestFailed exception raised during execution"
            self.status.set(outcome=stat, reason=default_reason if not e.args else e.args[0])
        except TestSkipped as e:
            self.status.set(outcome="SKIPPED", reason=None if not e.args else e.args[0])
        except TestTimedOut as e:
            self.status.set(outcome="TIMEOUT", reason=None if not e.args else e.args[0])
        except BaseException as e:
            if config.get("debug"):
                logger.exception("Exception during test job execution")
            fh = io.StringIO()
            traceback.print_exc(file=fh, limit=2)
            reason = fh.getvalue()
            f = self.stderr or self.stdout
            with self.workspace.openfile(f, "a") as fp:
                fp.write(reason)
            self.status.set(outcome="ERROR", reason=reason)
        finally:
            self.state.phase = JobPhase.DONE
            logger.debug(f"Finished executing {self.spec.fullname}: status={self.status}")
            self.save()
        return

    def getstate(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "status": self.status,
            "timekeeper": self.timekeeper,
            "measurements": self.measurements,
            "records": self.records,
            "variables": self.variables,
            "rparameters": self.rparameters,
            "mask": self._mask,
            "script_args": self.script_args,
        }

    def setstate(self, data: dict[str, Any]) -> None:
        """The companion of getstate, save results from the test ran in a child process in the
        parent process"""
        if status := data.get("status"):
            self.status.set(
                category=status.category,
                outcome=status.outcome,
                reason=status.reason,
                code=status.code,
            )
        if timekeeper := data.get("timekeeper"):
            self.timekeeper.sync(timekeeper)
        if measurements := data.get("measurements"):
            self.measurements.update(measurements.data)
        if "records" in data:  # the child's, after its setup cleared any from an earlier run
            self.records = list(data["records"])
        if variables := data.get("variables"):
            self.variables = dict(variables)
        if "rparameters" in data:
            self.rparameters = dict(data["rparameters"])
        if "mask" in data:
            self._mask = data["mask"]
        if "script_args" in data:
            self.script_args = list(data["script_args"])
        if st := data.get("state"):
            self.state.phase = st.phase
        elif not self.status.is_unset():
            self.state.phase = JobPhase.DONE

    def do_baseline(self) -> None:
        """Apply this case's declared baseline actions.

        The default :func:`canary_runtest_rebaseline` implementation calls this,
        mirroring how the default ``canary_runtest`` calls :meth:`run`.  Raises
        :class:`BaselineError`, once every action has run, if a baseline script failed.
        """
        if not self.spec.baseline:
            return
        errors: list[str] = []
        with self.workspace.enter():
            for b in self.spec.baseline:
                if isinstance(b, BaselineScriptAction):
                    # Run the baseline script with the job's runtime environment
                    # (PYTHONPATH includes the execution directory) so generated
                    # helpers such as vvtest_util are importable, matching a run.
                    env = dict(os.environ)
                    self.set_runtime_env(env)
                    exe = Executable(b.script[0])
                    result = exe(*b.script[1:], env=env, fail_on_error=False)
                    if result.returncode != 0:
                        errors.append(
                            f"baseline script exited with code {result.returncode}: {result.cmd}"
                        )
                else:
                    src = self.workspace.dir / b.src
                    dst = self.spec.file.parent / b.dst
                    if src.exists():
                        logger.debug(f"    Replacing {dst} with {src}\n")
                        copyfile(src, dst)
        if errors:
            raise BaselineError("; ".join(errors))

    def update_status_from_exit_code(self, *, code: int | str) -> None:
        from .status import Outcome

        if isinstance(code, str):
            code = 1
        xcode = self.spec.xstatus

        if code == Outcome.SKIPPED.value and xcode != code:
            # A test that skips itself did not run: neither did its expected failure.
            reason = self.reason_from_log("TestSkipped")
            self.status = Status.SKIPPED(
                reason=reason or f"Test exited with skip exit code = {code}"
            )
        elif xcode == Outcome.DIFFED.value:
            if code != Outcome.DIFFED.value:
                self.status = Status.FAILED(
                    reason=f"{self.spec.display_name()}: expected test to diff", code=code
                )
            else:
                self.status = Status.XDIFF()
        elif xcode != 0:
            # Expected to fail
            if xcode > 0 and code != xcode:
                self.status = Status.FAILED(
                    f"{self.spec.display_name()}: expected to exit with code={xcode}, not {code}",
                    code=code,
                )
            elif code == 0:
                self.status = Status.FAILED(
                    f"{self.spec.display_name()}: expected to exit with code != 0", code=code
                )
            else:
                self.status = Status.XFAIL()
        elif code == 0:
            self.status = Status.SUCCESS()
        elif code == Outcome.DIFFED.value:
            reason = self.reason_from_log("TestDiffed")
            self.status = Status.DIFFED(
                reason=reason or f"Test exited with diff exit code = {code}"
            )
        elif code == Outcome.TIMEOUT.value:
            reason = self.reason_from_log("TestTimedOut")
            reason = reason or f"Test exited with timeout exit code = {code}"
            self.status = Status.TIMEOUT(reason=reason)
        else:
            exception = "TestFailed" if code == Outcome.FAILED.value else None
            reason = self.reason_from_log(exception) or f"Test exited with exit code = {code}"
            self.status = Status.FAILED(code=code, reason=reason)

    def reason_from_log(self, exception: str | None) -> str | None:
        """Why the test exited, from its log: the message of the *exception* it raised, or with
        no *exception*, its first error."""
        for name in (self.stderr, self.stdout):
            if not name or not (path := self.workspace.joinpath(name)).is_file():
                continue
            try:
                text = read_log_tail(path, self.log_start.get(name, 0))
            except OSError:
                continue
            if reason := raised_reason(text, exception) if exception else error_reason(text):
                return reason
        return None

    def refresh(self) -> None:
        """Bring this copy up to date with what the job's processes recorded: from the
        journal files they left (its run is ending, or its runner died), else from its lock,
        rendered when the run ended."""
        from . import jobjournal

        if jobjournal.merge_job(self, state=True):
            return
        obj: Job
        try:
            obj = cast(Job, json.safeload(str(self.workspace.joinpath("testcase.lock"))))
        except (json.JSONDecodeError, FileNotFoundError, json.FailedToLoadError):
            return
        self.measurements.update(obj.measurements)
        self.records = obj.records
        self.variables = obj.variables
        self.status = Status(
            category=obj.status.category,
            outcome=obj.status.outcome,
            reason=obj.status.reason,
            code=obj.status.code,
        )
        self.state.phase = obj.state.phase
        self.timekeeper.sync(obj.timekeeper)

    def set_runtime_env(self, env: MutableMapping[str, str]) -> None:
        if file := config.file:
            env[config.CONFIG_ENV_FILENAME] = file
            env.pop(config.CONFIG_ENV_CFG64, None)
        else:
            env.pop(config.CONFIG_ENV_FILENAME, None)
            env[config.CONFIG_ENV_CFG64] = config.serialize()
        env[LOCKFILE_ENV] = str(Path(self.lockfile).absolute())
        env[JOB_ID_ENV] = self.id
        env[SESSION_ENV] = str(self.workspace.session or "")
        env[ATTEMPT_ENV] = str(attempt_of(self.timekeeper._submitted))
        # The job runs in its directory; a PWD left from canary's own cwd misleads shells.
        env["PWD"] = str(self.workspace.dir)
        for key, val in self.variables.items():
            if val is None:
                env.pop(key, None)
            else:
                env[key] = val

    def get_environ_from_spec(self) -> dict[str, str | None]:
        # Environment variables needed by this test
        variables: dict[str, str | None] = {}
        variables.update(self.spec.environment)
        for key, value in variables.items():
            if value is not None:
                t = SimpleTemplate(value)
                variables[key] = t.substitute(os.environ, missing="")
        # Prepend the job workspace to PATH/PYTHONPATH, and the test file's own directory
        # to PYTHONPATH after it (the test file is a copy; see setup).  If the spec itself
        # sets either (e.g. via a CTest ENVIRONMENT_MODIFICATION path_list_prepend), build
        # on that value rather than discarding it.
        for name in ("PYTHONPATH", "PATH"):
            spec_value = variables.get(name)
            base = spec_value if spec_value is not None else os.environ.get(name, "")
            dirs = [str(self.workspace.dir)]
            if name == "PYTHONPATH":
                dirs.append(str(self.spec.file.parent))
            variables[name] = ":".join(dirs + ([base] if base else []))
        return variables

    def teardown(self) -> None:
        pass

    def finish(self) -> None:
        pass

    def save(self) -> None:
        """Journal what changed, and render the lock file when the job has none yet (it is
        being set up) or is done.

        Done, the job first takes in what its processes journaled (``TestInstance.open``,
        ``canary annotate``), so its lock shows them.
        """
        from . import jobjournal

        jobjournal.record_job(self)
        path = Path(self.lockfile)
        if self.state.is_done():
            jobjournal.merge_job(self)
        elif path.exists():
            return
        try:
            json.safesave(path, self)
        except FileNotFoundError:
            logger.debug(f"{self.display_name()}: no directory for its lock file")

    def read_output(self) -> str:
        """The output of this run: a log that an earlier run in the directory began is read
        from where this one started."""

        def read(name: str) -> str:
            data = self.workspace.joinpath(name).read_bytes()[self.log_start.get(name, 0) :]
            return data.decode("utf-8", errors="ignore").replace("\r\n", "\n")

        if self.status.is_skipped():
            return f"Test skipped.  Reason: {self.status.reason}"
        file = self.workspace.joinpath(self.stdout)
        if not file.exists():
            return "Log not found"
        out = io.StringIO()
        out.write(read(self.stdout))
        if self.stderr:
            file = self.workspace.joinpath(self.stderr)
            if file.exists():
                out.write("\nCaptured stderr:\n")
                out.write(read(self.stderr))
        return out.getvalue()


def log_start(records: list[dict[str, Any]]) -> dict[str, int]:
    """Where a run's output starts, in bytes, by the name of each log that an earlier run in
    the same directory began: from the ``in_place`` record of the run's *records*."""
    for entry in records:
        if entry["kind"] == "in_place":
            return entry["record"]["log_start"]
    return {}


def expand_placeholders(value: str, variables: Mapping[str, str]) -> str:
    """*value* with each ``%(name)s`` of *variables* replaced.

    Any other ``%`` is the value's own (``date +%s``).  In a value with a placeholder,
    ``%%`` is ``%``, as in ``%`` formatting.
    """
    names = "|".join(re.escape(name) for name in variables)
    if not names or not re.search(rf"%\((?:{names})\)s", value):
        return value
    return re.sub(
        rf"%%|%\(({names})\)s", lambda m: variables[m.group(1)] if m.group(1) else "%", value
    )


def split_count(total: int, parts: int) -> list[int]:
    assert parts > 0
    q, r = divmod(total, parts)
    return [q + 1 if i < r else q for i in range(parts)]


class MissingSourceError(Exception):
    pass


def _input_record(src: Path, dest: str, kind: str) -> dict[str, Any]:
    """An ``inputs`` item: *src* placed at *dest* (relative to the job's directory).

    Whether *src* still exists is asked when it matters (``canary info -j``), not here.
    """
    is_file = src.is_file()
    return {
        "source": str(src),
        "dest": dest,
        "kind": kind,
        "size": src.stat().st_size if is_file else _tree_size(src) if src.is_dir() else None,
        "sha256": _file_sha256(src) if is_file else None,
    }


def _file_sha256(path: Path) -> str:
    with open(path, "rb") as fh:  # in blocks: a mesh may be larger than memory
        return hashlib.file_digest(fh, "sha256").hexdigest()


def _tree_size(path: Path) -> int:
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())
