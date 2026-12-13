# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import dataclasses
import io
import os
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any
from typing import Generator
from typing import Literal
from typing import Type

from ..util import json_helper as json
from ..util.filesystem import file_lock
from ..util.paramview import MultiParameters
from ..util.paramview import Parameters
from . import jobjournal
from .job import LOCKFILE_ENV
from .job import SESSIONS_DIR_ENV
from .job import JobState
from .job import MeasurementExists
from .job import default_author
from .job import find_dependency
from .job import make_record
from .jobspec import BaselineAction
from .status import Status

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
    dependencies: list["TestInstance"]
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
            with open(os.path.join(self.working_directory, self.ofile)) as fh:
                fo.write(fh.read())
        if self.efile and os.path.exists(os.path.join(self.working_directory, self.efile)):
            fo.write("\nCaptured stderr:\n")
            with open(os.path.join(self.working_directory, self.efile)) as fh:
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
        """Add measurements and records to this job's lock file.

        What is added inside the block is written when it exits, even if it raises; a job
        killed inside the block loses it.  Canary keeps what is written when it saves the
        job after the run::

            with canary.get_instance().open() as f:
                f.add_measurement("max_stress", 412.5)
                f.add_record("software", {"name": "my_solver", "version": "2026.2"})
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


class LockWriter:
    """Buffers a job's measurements and records for :meth:`TestInstance.open`."""

    def __init__(self, instance: TestInstance) -> None:
        self.instance = instance
        self.measurements: dict[str, tuple[Any, bool]] = {}
        self.records: list[dict[str, Any]] = []

    def add_measurement(self, name: str, value: Any, *, replace: bool = False) -> None:
        """Record *value* as the job's measurement *name*, as ``Job.add_measurement`` does.

        Raises:
            MeasurementExists: on exit, if *name* was recorded already this run (and not
                *replace*).  The other measurements and records are written regardless.
        """
        if not replace and name in self.measurements:
            raise MeasurementExists(f"measurement {name!r} was already added in this block")
        self.measurements[name] = (value, replace)

    def add_record(
        self, kind: str, record: dict[str, Any], *, author: str | None = None
    ) -> dict[str, Any]:
        """Append a record, as ``Job.add_record`` does; *author* defaults to the user."""
        entry = make_record(kind, record, author=author or default_author())
        self.records.append(entry)
        return entry

    def flush(self) -> None:
        if not self.measurements and not self.records:
            return
        path = Path(self.instance.lockfile)
        exists: list[str] = []
        added: list[tuple[str, Any, bool]] = []
        with file_lock(path):
            job: "Job" = json.loads(path.read_text())
            job.records.extend(self.records)
            for name, (value, replace) in self.measurements.items():
                try:
                    job.add_measurement(name, value, replace=replace)
                except MeasurementExists:
                    exists.append(name)
                else:
                    added.append((name, value, replace))
            json.safesave(path, job)
        if session := job.workspace.session:
            jobjournal.record_additions(
                jobjournal.writer(jobjournal.journal_dir(job)),
                job.id,
                session,
                jobjournal.attempt_of(job.timekeeper._submitted),
                added,
                self.records,
            )
        self.measurements.clear()
        self.records.clear()
        if exists:
            raise MeasurementExists(
                f"{self.instance.name}: measurements {exists} were already recorded this run; "
                "give yours other names, or pass replace=True to update your own"
            )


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


def from_job(job: "Job", _made: dict[str, TestInstance] | None = None) -> TestInstance:
    made: dict[str, TestInstance] = {} if _made is None else _made
    if job.id in made:  # an upstream reached by more than one path
        return made[job.id]
    dependencies: list[TestInstance] = [from_job(dep.job, made) for dep in job.dependencies]

    parameters: Parameters
    cls: Type[TestInstance]
    if job.spec.attributes.get("multicase"):
        cls = TestMultiInstance
        columns: dict[str, list[Any]] = {}
        p = get_parameters(job.dependencies[0].job.spec)
        keys = set(p)
        for key in keys:
            col = columns.setdefault(key, [])
            for dep in job.dependencies:
                sp = dep.job.spec
                val = sp.parameters[key] if key in sp.parameters else sp.meta_parameters[key]
                col.append(val)
        parameters = MultiParameters(**columns)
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
        family=job.spec.family,
        attributes=job.spec.attributes,
        keywords=job.spec.keywords,
        parameters=parameters,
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
        dependencies=dependencies,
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
    job = json.loads(file.read_text())
    resolve_spaces(job, file)
    return from_job(job)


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
            if dep.job.id in seen:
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
