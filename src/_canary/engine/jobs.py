# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Build the jobs of a new session from specs and the workspace's latest results."""

from pathlib import Path
from typing import TYPE_CHECKING
from typing import cast

from ..core.execspace import ExecutionSpace
from ..core.job import Dependency
from ..core.job import Job
from ..util import logging
from ..workspace.reconstruction import job_from_result

if TYPE_CHECKING:
    from ..core.jobspec import JobSpec
    from ..workspace.workspace import Workspace

logger = logging.get_logger(__name__)


def construct_jobs(workspace: "Workspace", specs: list["JobSpec"], session: Path) -> list["Job"]:
    """Create Job objects from specs, link to latest results if available.

    Args:
        workspace: Workspace whose database holds the latest results.
        specs: List of JobSpecs to convert to Jobs.
        session: Session path for new job execution.

    Returns:
        List of Job objects in dependency order.
    """
    from ..core.jobspec_graph import make_spec_graph

    lookup: dict[str, Job] = {}
    jobs: list[Job] = []
    latest = workspace.db.get_results([spec.id for spec in specs])
    graph = make_spec_graph(specs)
    for spec in graph.topo_order():
        deps = [Dependency(job=lookup[d.spec.id], when=d.when) for d in spec.dependencies]
        job: Job
        if spec.id in latest:
            job = job_from_result(workspace.sessions_dir, spec, deps, latest[spec.id])
        else:
            space = ExecutionSpace(root=session, path=spec.exec_dir, session=session.name)
            job = Job(spec=spec, workspace=space, dependencies=deps)
        lookup[spec.id] = job
        jobs.append(job)
    return jobs


def expand_launching(workspace: "Workspace", jobs: list[Job]) -> list[Job]:
    """*jobs* with each launching job (:attr:`JobSpec.launches`) given as the latest runs of the jobs
    of the sessions it launched, or as itself if those hold none: its failure then still
    shows.  The runs are rebuilt from the index without their dependencies: enough to report
    them, not to run them."""
    launching = [job for job in jobs if job.spec.launches]
    if not launching:
        return jobs
    # One launching job's runs, or all the runs its session launched.
    only = launching[0].id if len(launching) == 1 else None
    launched: dict[str, list[dict]] = {}
    for session in {cast(str, job.workspace.session) for job in launching}:
        for result in workspace.db.get_launched_results(session, only):
            launched.setdefault(result["parent"]["job"], []).append(result)
    ids = [result["id"] for results in launched.values() for result in results]
    specs = {spec.id: spec for spec in workspace.db.load_specs(ids=ids)} if ids else {}
    expanded: list[Job] = []
    for job in jobs:
        if not job.spec.launches:
            expanded.append(job)
            continue
        ran = [
            job_from_result(workspace.sessions_dir, spec, [], result)
            for result in launched.get(job.id, [])
            if (spec := specs.get(result["id"])) is not None
        ]
        expanded.extend(ran or [job])
    return expanded


def refresh_masked_jobs(jobs: list[Job]) -> None:
    """Reload state of masked jobs from lock files.

    A session a batch launched reads its upstreams, which ran in other batches' sessions,
    from the index, but many batches start at once and a reader that cannot write the index
    in time reads it as it stands.  The lock file is written by whichever process ran the
    job, so it is the most current record of a job this session will not run.  Jobs without
    a lock file are left as constructed.

    Args:
        jobs: Jobs constructed for this run.  Only masked jobs are refreshed.
    """
    for job in jobs:
        if not job.mask or not job.lockfile.exists():
            continue
        try:
            job.refresh()
        except Exception:
            logger.debug("Failed to refresh job %s from its lock file", job.short_id, exc_info=True)
