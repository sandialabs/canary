# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""
Job loading: the read side of the results database.

Loads jobs from the database with their results and dependencies resolved, and
finds jobs and specs by ID or pattern.  Building the jobs of a new session lives
in :mod:`_canary.engine.jobs`.
"""

from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any
from typing import Callable
from typing import TypeVar

from ..core import jobspec
from ..core.execspace import ExecutionSpace
from ..core.job import Dependency
from ..core.job import Job
from ..util import logging

if TYPE_CHECKING:
    from ..core.jobspec import JobSpec
    from ..persistence.database import WorkspaceDatabase

logger = logging.get_logger(__name__)


T = TypeVar("T")


class JobReconstructor:
    """Reconstructs Job objects from the database.

    This class handles:
    1. Loading jobs from database with latest results
    2. Job lookup/finding by ID or pattern
    """

    def __init__(self, workspace_root: Path, sessions_dir: Path, db: "WorkspaceDatabase"):
        """Initialize job reconstructor.

        Args:
            workspace_root: Root path of the workspace.
            sessions_dir: Path to sessions directory.
            db: Workspace database for loading specs and results.
        """
        self.root = workspace_root
        self.sessions_dir = sessions_dir
        self.db = db

    def load_jobs(self, ids: list[str] | None = None) -> list[Job]:
        """Load jobs from database with latest results.

        Args:
            ids: Job IDs to load.  ``None`` loads all jobs, and an empty list none.

        Returns:
            List of Job objects in static dependency order.
        """
        from ..core.jobspec_graph import make_spec_graph

        lookup: dict[str, Job] = {}
        # Upstreams with no result are still needed as dependencies; they are not jobs
        # with results, so not returned.
        unrun: dict[str, Job] = {}
        latest = self.db.get_results(ids, include_upstreams=True)
        specs = self.db.load_specs(ids, include_upstreams=True)
        graph = make_spec_graph(specs)
        for spec in graph.topo_order():
            deps = [
                Dependency(job=lookup.get(d.spec.id) or unrun[d.spec.id], when=d.when)
                for d in spec.dependencies
            ]
            if mine := latest.get(spec.id):
                lookup[spec.id] = job_from_result(self.sessions_dir, spec, deps, mine)
            else:
                space = ExecutionSpace(root=self.sessions_dir, path=spec.exec_dir)
                unrun[spec.id] = Job(spec=spec, workspace=space, dependencies=deps)
        if ids is not None:
            wanted = set(ids)
            return [job for job in lookup.values() if job.id in wanted]
        return list(lookup.values())

    def find(self, *, job: str | None = None, spec: str | None = None) -> Any:
        """Locate a Job or JobSpec in the workspace.

        Args:
            job: Identifier to find a Job.
            spec: Identifier to find a JobSpec.

        Returns:
            The found Job or JobSpec.
        """
        if (job is None) == (spec is None):
            raise TypeError("find() requires exactly one of job= or spec=")
        if job is not None:
            return self.find_job(job)
        assert spec is not None
        return self.find_jobspec(spec)

    def find_job(self, root: str) -> Job:
        """Locate Job by ID or matching pattern.

        Args:
            root: The ID or pattern to match.

        Returns:
            The matching Job object.

        Raises:
            ValueError: If no matching job is found.
        """
        # A name comes first: ``a`` is the job named ``a``, not one whose id begins with ``a``.
        id = self.db.spec_id_for_name(root.strip()) or self.db.resolve_spec_id(root)
        if id is not None:
            if self.db.has_spec(id):
                if jobs := self.load_jobs([id]):
                    return jobs[0]
            elif job := self._job_from_journal(id):
                return job
            raise ValueError(f"{id}: no matching test job found in {self.root}")
        jobs = self.load_jobs()
        return only_match(
            root, jobs, lambda job: job.spec, f"no matching test job found in {self.root}"
        )

    def _job_from_journal(self, id: str) -> Job | None:
        """The latest run of *id*, a job canary made (a batch) that was never collected."""
        from ..core import jobjournal

        if not (history := self.db.get_result_history(id)):
            return None
        session = history[-1]["session"]
        return jobjournal.job_from_journal(self.db.journal_dir, self.sessions_dir, session, id)

    def find_jobspec(self, root: str) -> "JobSpec":
        """Locate JobSpec by ID or matching pattern.

        Args:
            root: The ID or pattern to match.

        Returns:
            The matching JobSpec object.

        Raises:
            ValueError: If no matching spec is found.
        """
        id = self.db.spec_id_for_name(root.strip()) or self.db.resolve_spec_id(root)
        if id is not None:
            try:
                return self.db.load_specs([id])[0]
            except IndexError as exc:
                raise ValueError(f"{id}: no matching spec found in {self.root}") from exc
        specs = self.db.load_specs()
        return only_match(root, specs, lambda spec: spec, f"no matching spec found in {self.root}")

    def find_specids(self, ids: list[str]) -> list[str | None]:
        """Resolve names or partial IDs to full spec IDs.

        A name comes first: ``c`` is the job named ``c``, not one whose ID begins with
        ``c``.  An item that starts with the ID sigil (``/c``) is only an ID prefix.

        Args:
            ids: List of strings to resolve.

        Returns:
            List of resolved spec IDs, or None if not found.

        Raises:
            ValueError: If an item names more than one spec, or is an ambiguous ID prefix;
                the message lists every such item.
        """
        specs = self.db.load_specs()
        known_ids = {spec.id for spec in specs}
        found: list[str | None] = []
        errors: list[str] = []
        for id in ids:
            if id in known_ids:  # skips the scans of every spec below
                found.append(id)
                continue
            candidates: list["JobSpec"] = []
            if id.startswith(jobspec.select_sygil):
                id = id[1:]
            else:
                candidates = [s for s in specs if s.fullname == id] or [
                    s for s in specs if s.name == id
                ]
                candidates = [s for s in candidates if not s.mask.is_stale] or candidates
            if not candidates and id:
                candidates = [s for s in specs if s.id.startswith(id)]
                if len(candidates) > 1:
                    errors.append(f"{id}: ambiguous ID prefix; give more of it")
                    found.append(None)
                    continue
            if len(candidates) > 1:
                named = sorted(candidates, key=lambda s: (s.fullname, s.id))
                errors.append(jobspec.ambiguous(id, [(s.id, s.fullname, s.file) for s in named]))
                found.append(None)
                continue
            found.append(candidates[0].id if candidates else None)
        if errors:
            raise ValueError("\n".join(errors))
        return found


def only_match(root: str, items: list[T], spec_of: Callable[[T], "JobSpec"], missing: str) -> T:
    """The one of *items* whose spec *root* names: the spec *root* matches (its id, name or
    file), else the one named *root*, else the one whose family or file it matches.

    Raises:
        ValueError: If none matches, or more than one at the first of those that any do: a
            name or file that is not unique names no job (``-j 'rod.*'`` names them all).
    """
    name = root.strip()
    exact = [item for item in items if spec_of(item).matches(root)]
    named = [item for item in items if spec_of(item).name == name]
    fuzzy = [item for item in items if spec_of(item).matches(root, fuzzy=True)]
    for found in (exact, named, fuzzy):
        if len(found) == 1:
            return found[0]
        if found:
            specs = sorted(
                (spec_of(item) for item in found), key=lambda s: (s.display_name(), s.id)
            )
            raise ValueError(
                jobspec.ambiguous(root, [(s.id, s.display_name(), s.file) for s in specs])
            )
    raise ValueError(f"{root}: {missing}")


def job_from_result(
    sessions_dir: Path, spec: "JobSpec", deps: list[Dependency], result: dict[str, Any]
) -> Job:
    """Rebuild a Job in the session that produced *result*, restored to that state."""
    space = ExecutionSpace(
        root=sessions_dir / result["session"],
        path=Path(result["workspace"]),
        session=result["session"],
        parent=result.get("parent"),
    )
    job = Job(spec=spec, workspace=space, dependencies=deps)
    job.status = result["status"]
    job.state = result["state"]
    job.timekeeper = result["timekeeper"]
    job.measurements = result["measurements"]
    job.records = result["records"]
    return job
