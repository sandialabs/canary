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
from ..core.job import JobPhase
from ..core.status import Status
from ..util import logging
from ..util.serialize import serialize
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


def expand_runs(workspace: "Workspace", jobs: list[Job]) -> list[Job]:
    """*jobs* with each job that ran others (``runs``) given as the runs it launched.

    A job that did not start all its runs is kept beside those it did, so its own status
    still counts.  The runs are rebuilt from the index without their dependencies: enough
    to report them, not to run them.
    """
    launchers = [job for job in jobs if job.spec.runs]
    if not launchers:
        return jobs
    # One launcher's runs, or all the runs its session launched.
    only = launchers[0].id if len(launchers) == 1 else None
    launched: dict[str, list[dict]] = {}
    for session in {cast(str, job.workspace.session) for job in launchers}:
        for result in workspace.db.get_launched_results(session, only):
            launched.setdefault(result["parent"]["job"], []).append(result)
    ids = [result["id"] for results in launched.values() for result in results]
    specs = {spec.id: spec for spec in workspace.db.load_specs(ids=ids)} if ids else {}
    expanded: list[Job] = []
    for job in jobs:
        if not job.spec.runs:
            expanded.append(job)
            continue
        ran = []
        for result in launched.get(job.id, []):
            if (spec := specs.get(result["id"])) is None:
                continue
            ran.append(job_from_result(workspace.sessions_dir, spec, [], result))
        expanded.extend(ran)
        if len(ran) < len(job.spec.runs):
            expanded.append(job)
    return expanded


def unstarted_runs(workspace: "Workspace", launcher: Job, started: set[str]) -> list[Job]:
    """The runs of *launcher* (a job with ``runs``) it did not start, as runs in its own
    session that it launched, with its outcome: a job left unrun by its batch is then the
    latest run of that job, as a job left unrun by its session is."""
    missing = [id for id in launcher.spec.runs if id not in started]
    if not missing:
        return []
    session = cast(str, launcher.workspace.session)
    parent = {"session": session, "job": launcher.id}
    reason = launcher.status.reason or "Its batch did not start it"
    runs = []
    for spec in workspace.db.load_specs(ids=missing):
        space = ExecutionSpace(
            root=launcher.workspace.root, path=spec.exec_dir, session=session, parent=parent
        )
        job = Job(spec=spec, workspace=space)
        job.status = Status.from_dict(serialize(launcher.status) | {"reason": reason})
        job.state.phase = JobPhase.DONE
        job.timekeeper._submitted = launcher.timekeeper._submitted
        runs.append(job)
    return runs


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
            logger.debug("Failed to refresh job %s from its lock file", job.id[:7], exc_info=True)
