# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import dataclasses
import functools
import io
import json as rawjson
import os
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any
from typing import Generator
from typing import Literal
from typing import Type

from ..util import json_helper as json
from ..util import logging
from ..util.paramview import MultiParameters
from ..util.paramview import Parameters
from . import jobjournal
from . import jobrecords
from .job import ATTEMPT_ENV
from .job import JOB_ID_ENV
from .job import LOCKFILE_ENV
from .job import SESSION_ENV
from .job import SESSIONS_DIR_ENV
from .job import JobState
from .job import UpstreamRef
from .job import find_dependency
from .jobjournal import JOURNAL_ENV
from .jobspec import BaselineAction
from .note import make_note
from .note import person
from .note import record_text
from .status import Status

logger = logging.get_logger(__name__)

if TYPE_CHECKING:
    from .job import Job
    from .jobspec import JobSpec


@dataclasses.dataclass(frozen=True)
class TestInstance:
    file_root: str
    file_path: str
    name: str
    file: str
    cpu_ids: list[str]
    gpu_ids: list[str]
    node_ids: list[str]
    resources_by_node: dict[str, dict[str, list[str]]]
    family: str
    keywords: list[str]
    parameters: Parameters
    timeout: float | int | None
    baseline: list[BaselineAction]
    sources: dict[str, list[tuple[str, str | None]]]
    work_tree: str
    working_directory: str
    state: JobState
    status: Status
    start: float
    stop: float
    id: str
    returncode: int
    variables: dict[str, str]
    dependencies: list["TestInstance"] = dataclasses.field(repr=False)
    ofile: str
    efile: str | None
    lockfile: str
    attributes: dict[str, Any] = dataclasses.field(default_factory=dict)

    @property
    def analyze(self) -> bool:
        # compatibility with vvtest
        return False

    @property
    def multicase(self) -> bool:
        # compatibility with vvtest
        return False

    def logfile(self, stage: str = "run") -> str:
        return os.path.join(self.working_directory, self.ofile)

    def output(self) -> str:
        fo = io.StringIO()
        if self.ofile and os.path.exists(os.path.join(self.working_directory, self.ofile)):
            fo.write("Captured stdout:\n")
            with open(os.path.join(self.working_directory, self.ofile), errors="replace") as fh:
                fo.write(fh.read())
        if self.efile and os.path.exists(os.path.join(self.working_directory, self.efile)):
            fo.write("\nCaptured stderr:\n")
            with open(os.path.join(self.working_directory, self.efile), errors="replace") as fh:
                fo.write(fh.read())
        return fo.getvalue()

    @property
    def processors(self) -> int:
        return self.cpus

    @property
    def cpus(self) -> int:
        return len(self.cpu_ids)

    @property
    def gpus(self) -> int:
        return len(self.gpu_ids)

    @contextmanager
    def open(self) -> Generator["LockWriter", None, None]:
        """Add measurements and notes to this job's run.

        What is added inside the block is journaled when it exits, even if it raises; a job
        killed inside the block loses it.  The job's lock file shows it once the run ends::

            with canary.get_instance().open() as f:
                f.add_measurement("max_stress", 412.5)
                f.add_note("solved with my_solver 2026.2")
        """
        writer = LockWriter(self)
        try:
            yield writer
        finally:
            writer.flush()

    def get_dependency(self, name: str | None = None, /, **params: Any) -> "TestInstance | None":
        """The dependency named *name* (name or family) whose parameters include *params*."""
        candidates = [(d, (d.name, d.family), d.parameters.asdict()) for d in self.dependencies]
        return find_dependency(self.name, candidates, name, params)


class _ReadFromLock:
    """A field that, if stored as ``None``, is read from the job's own lock file when first
    asked for.

    A lock holds only the job's direct dependencies, so an upstream's ``dependencies``, and the
    ``parameters`` an aggregate job takes from them, come from the upstream's lock.
    """

    def __init__(self, name: str) -> None:
        self.name = name

    def __get__(self, instance: TestInstance | None, owner: type) -> Any:
        if instance is None:
            return self
        if instance.__dict__[self.name] is None:
            instance.__dict__[self.name] = getattr(load_instance(instance.lockfile), self.name)
        return instance.__dict__[self.name]

    def __set__(self, instance: TestInstance, value: Any) -> None:
        instance.__dict__[self.name] = value


# Set after the class is made: in its body, @dataclass would take them as field defaults.
for _name in ("dependencies", "parameters"):
    setattr(TestInstance, _name, _ReadFromLock(_name))


class LockWriter:
    """Buffers a job's measurements and notes for :meth:`TestInstance.open`."""

    def __init__(self, instance: TestInstance) -> None:
        self.instance = instance
        self.measurements: list[tuple[str, Any, bool]] = []
        self.notes: list[tuple[str, str]] = []

    def add_measurement(self, name: str, value: Any, *, replace: bool = False) -> None:
        """Record *value* as the job's measurement *name* on exit, as ``Job.add_measurement``
        does: a second value of a name, in this block or before it, is warned of and loses
        unless *replace*."""
        self.measurements.append((name, value, replace))

    def add_note(self, text: str, *, author: str | None = None) -> None:
        """Add a note to the job's run on exit, by *author*, by default the user."""
        if not text.strip():
            raise ValueError("a note needs text")
        self.notes.append((text, person(author)))

    def add_record(self, kind: str, record: dict[str, Any], *, author: str | None = None) -> None:
        """Deprecated: add a note, ``KIND: {JSON}``, with :meth:`add_note`."""
        self.add_note(record_text(kind, record), author=author)

    def flush(self) -> None:
        if not self.measurements and not self.notes:
            return
        try:
            self._journal()
        except Exception:
            logger.warning("Failed to journal what %s added", self.instance.name, exc_info=True)
        finally:
            self.measurements.clear()
            self.notes.clear()

    def _journal(self) -> None:
        env = [os.getenv(k) for k in (JOURNAL_ENV, JOB_ID_ENV, SESSION_ENV, ATTEMPT_ENV)]
        directory, job_id, session, attempt = env
        if directory and session and attempt and job_id == self.instance.id:
            display, taken = self.instance.name, set()
        else:
            # Not under canary's runner: the lock, rendered at setup, says which run this is.
            lockfile = Path(self.instance.lockfile).absolute()
            job = read_lock(lockfile.read_text())
            if not (path := Path(job.workspace.path)).is_absolute():
                job.workspace.root = lockfile.parents[len(path.parts)]
            directory, job_id, session = jobjournal.journal_dir(job), job.id, job.workspace.session
            attempt = str(jobjournal.attempt_of(job.timekeeper._submitted))
            display, taken = job.display_name(), set(job.measurements.data)
        if not directory or not session:
            return
        folded = jobjournal.run_fold(directory, session, job_id, int(attempt))
        taken.update(row[3] for row in folded.rows(jobrecords.MEASUREMENTS))
        added: list[tuple[str, Any, str]] = []
        for name, value, replace in self.measurements:
            action = jobjournal.measurement_action(display, name, taken, replace=replace)
            taken.add(name)
            added.append((name, value, action))
        notes = [
            make_note("job", job_id, text, author, session=session, attempt=int(attempt))
            for text, author in self.notes
        ]
        out = jobjournal.writer(directory)
        jobjournal.record_additions(out, job_id, session, int(attempt), added)
        if notes and out is not None:
            jobjournal.extend(out, [jobrecords.note_record(note) for note in notes])


class TestMultiInstance(TestInstance):
    @property
    def analyze(self) -> bool:
        # compatibility with vvtest
        return True

    @property
    def multicase(self) -> bool:
        # compatibility with vvtest
        return True


def get_parameters(spec: "JobSpec") -> dict[str, Any]:
    params: dict[str, Any] = dict(spec.parameters)
    for key in ("cpus", "gpus", "nodes"):
        if key not in params and key in spec.meta_parameters:
            params[key] = spec.meta_parameters[key]
    return params


def _multi_parameters(job: "Job") -> MultiParameters:
    """The parameters of an aggregate job: for each name, its dependencies' values in order."""
    columns: dict[str, list[Any]] = {}
    for key in get_parameters(job.dependencies[0].job.spec):
        col = columns.setdefault(key, [])
        for dep in job.dependencies:
            sp = dep.job.spec
            col.append(sp.parameters[key] if key in sp.parameters else sp.meta_parameters[key])
    return MultiParameters(**columns)


def from_job(job: "Job", _made: dict[str, TestInstance] | None = None) -> TestInstance:
    made: dict[str, TestInstance] = {} if _made is None else _made
    if job.id in made:  # an upstream reached by more than one path
        return made[job.id]
    in_own_lock = any(isinstance(dep.job, UpstreamRef) for dep in job.dependencies)
    dependencies: list[TestInstance] | None = None
    if not in_own_lock:
        dependencies = [from_job(dep.job, made) for dep in job.dependencies]

    parameters: Parameters | None
    cls: Type[TestInstance]
    if job.spec.attributes.get("multicase"):
        cls = TestMultiInstance
        parameters = None if in_own_lock else _multi_parameters(job)
    else:
        cls = TestInstance
        parameters = Parameters(**get_parameters(job.spec))

    sources: dict[str, list[tuple[str, str | None]]] = {}
    for asset in job.spec.assets:
        sources.setdefault(asset.action, []).append((str(asset.src), asset.dst))
    start = job.timekeeper._started
    stop = job.timekeeper._stopped
    instance = cls(
        file_root=str(job.spec.file_root),
        file_path=str(job.spec.file_path),
        name=job.spec.name,
        file=os.path.join(str(job.spec.file_root), str(job.spec.file_path)),
        cpu_ids=job.cpu_ids,
        gpu_ids=job.gpu_ids,
        node_ids=job.node_ids,
        resources_by_node=job.resources_by_node,
        family=job.spec.family,
        attributes=job.spec.attributes,
        keywords=job.spec.keywords,
        parameters=parameters,  # ty: ignore[invalid-argument-type]
        timeout=job.spec.timeout,
        baseline=job.spec.baseline,
        sources=sources,
        work_tree=str(job.workspace.dir),  # type: ignore
        working_directory=str(job.workspace.dir),
        state=job.state,
        status=job.status,
        start=start,
        stop=stop,
        id=job.spec.id,
        returncode=job.status.code,
        variables={key: var for key, var in job.variables.items() if var is not None},
        dependencies=dependencies,  # ty: ignore[invalid-argument-type]
        ofile=job.stdout,
        efile=job.stderr,
        lockfile=str(job.workspace.dir / "testcase.lock"),
    )
    made[job.id] = instance
    return instance


def load_instance(
    arg: Path | str | None, lookup: dict[str, TestInstance] | None = None
) -> TestInstance:
    """The job whose lock is at *arg* (a lock file or its directory).

    Without *arg*, the job's lock in the current directory or, from a directory the job
    moved to, the one named by ``CANARY_LOCKFILE``.
    """
    lookup = lookup or {}
    path = Path(arg or ".").absolute()
    file = path / "testcase.lock" if path.is_dir() else path
    if arg is None and not file.exists() and (env := os.getenv(LOCKFILE_ENV)):
        file = Path(env)
    if not file.exists():
        raise LockFileNotFoundError(file.as_posix())
    _set_up_test_process()
    job = read_lock(file.read_text())
    resolve_spaces(job, file)
    return from_job(job)


@functools.cache
def _set_up_test_process() -> None:
    """Do in this process what loading the configuration did for a test before
    :func:`read_lock`, which does not load it.

    Under canary, the snapshot a job inherits gives the parent's ``sys.path`` and log level,
    without the plugins.  A test run by hand has no snapshot and loads the configuration,
    which also sets the environment its ``environment`` section names.
    """
    from .. import config
    from ..config.config import apply_snapshot_basics

    if not config.is_loaded() and not apply_snapshot_basics():
        config.ensure_loaded()


#: The ``__type__`` tags of a lock's job and of the upstream jobs in its ``upstream`` table.
_JOB_TYPES = ("_canary.core.job::Job", "_canary.core.job::_UpstreamJob")


def read_lock(text: str) -> "Job":
    """The job in a lock file's *text*, and the upstreams stored with it, as :class:`~.job.StoredJob`.

    Only the jobs are built differently: every other object in the lock is read as
    ``json_helper.loads`` reads it.  A ``Job`` would load the job's ``canaryconf.py`` and
    start the plugins to find its launcher, which in a test's process is most of the time
    ``canary.get_instance()`` takes.
    """
    from .job import StoredJob

    def object_hook(d: dict[str, Any]) -> Any:
        if d.get("__type__") in _JOB_TYPES:
            payload = dict(d)
            del payload["__type__"]
            return StoredJob.__deserialize__(payload)
        return json.object_hook(d)

    return rawjson.loads(text, object_hook=object_hook)


def resolve_spaces(job: "Job", lockfile: Path) -> None:
    """Point the execution spaces of *job*, loaded from *lockfile*, and its upstreams at
    where they are now.

    The job's own session directory is where its lock is, and so is that of upstreams run
    in the same session.  Other sessions are siblings of it, unless ``CANARY_SESSIONS_DIR``
    names the workspace's: below ``--exec-prefix`` a session's jobs run in the prefix while
    earlier sessions stay in the workspace.
    """
    session_dir = lockfile.absolute().parent
    for _ in job.workspace.path.parts:
        session_dir = session_dir.parent
    session = job.workspace.session
    sessions_dir = Path(os.getenv(SESSIONS_DIR_ENV) or session_dir.parent)
    seen: set[str] = set()

    def rebase_upstreams(job: "Job") -> None:
        for dep in job.dependencies:
            if isinstance(dep.job, UpstreamRef) or dep.job.id in seen:
                continue
            seen.add(dep.job.id)
            if dep.job.workspace.session == session:
                dep.job.workspace.root = session_dir
            else:
                dep.job.workspace.rebase(sessions_dir)
            rebase_upstreams(dep.job)

    if job.workspace.session is not None:
        job.workspace.root = session_dir
    rebase_upstreams(job)


class MissingTestInstanceError(RuntimeError):
    def __init__(self, file: str | Path | None, attr: str) -> None:
        self.file = str(file)
        self.attr = attr
        super().__init__(f"MissingTestInstance(file={self.file!r}) does not implement {attr!r}")


@dataclasses.dataclass(frozen=True, slots=True)
class MissingTestInstance:
    file: str | Path | None

    def __bool__(self) -> Literal[False]:
        # Literal[False] lets type checkers narrow ``instance = canary.get_instance();
        # assert instance`` to TestInstance.
        return False

    def _raise(self, attr: str) -> Any:
        raise MissingTestInstanceError(self.file, attr)

    @property
    def analyze(self) -> bool:
        return self._raise("analyze")

    @property
    def multicase(self) -> bool:
        return self._raise("multicase")

    def logfile(self, stage: str = "run") -> str:
        return self._raise("logfile")

    def output(self) -> str:
        return self._raise("output")

    @property
    def processors(self) -> int:
        return self._raise("processors")

    @property
    def cpus(self) -> int:
        return self._raise("cpus")

    @property
    def gpus(self) -> int:
        return self._raise("gpus")

    def open(self) -> Any:
        return self._raise("open")

    def get_dependency(self, name: str | None = None, /, **params: Any):
        return self._raise("get_dependency")

    @property
    def file_root(self):
        return self._raise("file_root")

    @property
    def file_path(self):
        return self._raise("file_path")

    @property
    def name(self):
        return self._raise("name")

    @property
    def cpu_ids(self):
        return self._raise("cpu_ids")

    @property
    def gpu_ids(self):
        return self._raise("gpu_ids")

    @property
    def node_ids(self):
        return self._raise("node_ids")

    @property
    def resources_by_node(self):
        return self._raise("resources_by_node")

    @property
    def family(self):
        return self._raise("family")

    @property
    def keywords(self):
        return self._raise("keywords")

    @property
    def parameters(self):
        return self._raise("parameters")

    @property
    def timeout(self):
        return self._raise("timeout")

    @property
    def baseline(self):
        return self._raise("baseline")

    @property
    def sources(self):
        return self._raise("sources")

    @property
    def work_tree(self):
        return self._raise("work_tree")

    @property
    def working_directory(self):
        return self._raise("working_directory")

    @property
    def state(self):
        return self._raise("state")

    @property
    def status(self):
        return self._raise("status")

    @property
    def start(self):
        return self._raise("start")

    @property
    def stop(self):
        return self._raise("stop")

    @property
    def id(self):
        return self._raise("id")

    @property
    def returncode(self):
        return self._raise("returncode")

    @property
    def variables(self):
        return self._raise("variables")

    @property
    def dependencies(self):
        return self._raise("dependencies")

    @property
    def ofile(self):
        return self._raise("ofile")

    @property
    def efile(self):
        return self._raise("efile")

    @property
    def lockfile(self):
        return self._raise("lockfile")

    @property
    def attributes(self):
        return self._raise("attributes")


class LockFileNotFoundError(FileNotFoundError):
    pass
