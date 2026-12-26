# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Run: resolve a pathspec into the specs to run, select among them, and run a session.

:class:`RunOptions` declares what ``canary run`` takes, for every interface: the CLI
derives its arguments from it, the API its request, and the TUI builds one.
:func:`run` is the one implementation behind all of them.
"""

import dataclasses
import os
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any
from typing import Collection
from typing import cast

from .. import config
from ..core.job import Job
from ..core.jobspec import JobSpec
from ..core.jobspec import Mask
from ..core.jobspec import short_id
from ..core.status import RESULT_TAGS
from ..engine import rerun
from ..engine.collection import mask_missing
from ..engine.engine import Engine
from ..engine.engine import RunRequest
from ..engine.rerun import StrategyType
from ..util import json_helper as json
from ..util import logging
from ..util.misc import paused_gc
from ..util.rich import bold
from ..util.string import pluralize
from ..workspace.view import ViewSettings
from ..workspace.workspace import NotAWorkspaceError
from ..workspace.workspace import Workspace
from .add import AddOptions
from .add import open_workspace
from .options import field
from .options import request_record
from .pathspec import RequestNode
from .pathspec import SpecIdsRequest
from .pathspec import TagRequest
from .pathspec import resolve_pathspec

logger = logging.get_logger(__name__)

TIMEOUT_HELP = f"""Set the timeout for {bold("type")} (accepts Go's duration format, eg, 40s, 1h20m, 2h, 4h30m30s).\n
• type={bold("session")}, the timeout T is applied to the entire test session.\n
• type={bold("multiplier")}, the multiplier T is applied to each test's timeout.\n
• type={bold("all")}, the timeout T is applied to all jobs.\n
Otherwise, a timeout of T is applied to tests having keyword {bold("type")}.  Eg,
{bold("--timeout fast=2")} would apply a timeout of 2 seconds to all tests having
the 'fast' keyword; common types are fast, long, default, and ctest."""


@dataclass
class RunOptions(AddOptions):
    """What to run, and how.

    ``pathspec`` names the tests: paths to scan, a selection tag, spec ids, or paths in a
    results view (the workspace's tests if empty).
    """

    only: StrategyType | None = field(
        default=None,
        description=rerun.only_help()
        + "\n\n  [default: not_pass; all for jobs named by name or ID, view paths and results "
        "(FAILED, STALE)]",
    )
    include_downstream: bool = field(
        default=False,
        description="Also run the jobs that depend on those named by ID, name, tag or results "
        "directory",
    )
    fail_fast: bool = field(
        default=False, description="Stop after the first job that does not pass"
    )
    empty_ok: bool = field(
        default=False,
        description="Exit normally when the test set is empty.  "
        "By default, an empty test set is an error (exit code 7)",
    )
    copy_all_resources: bool = field(
        default=False, description="Do not link resources to the test directory, only copy"
    )
    view: ViewSettings | None = field(
        default=None,
        description="Configure the results view. Given as comma separated key=value pairs:\n\n"
        "• mode={symlink,hardlink,copy}[symlink]: how to create the view\n\n"
        "• only={all,failed,not_pass,passed}[all]: which tests to include\n\n"
        "• when={auto,live,always,on_success,on_failure,never}[auto]: when to update the view "
        "(auto: during the run, a few seconds at a time; live: at each change of a job; "
        "always: live)\n\n"
        "• name=NAME[TestResults]: the view's directory",
    )
    workers: int | None = field(
        default=None,
        description="Execute the test session asynchronously using a pool of at most N workers",
    )
    timeout: dict[str, float] = field(default_factory=dict, description=TIMEOUT_HELP)
    console_style: dict[str, Any] = field(
        default_factory=dict,
        description="Configure live console display style.  Given as key=value pairs:\n\n"
        "live={yes,no}[yes]: live console updating\n\n"
        "name={short,long}[short]: print short (default) names or long\n\n",
    )
    wipe: bool = field(
        default=False,
        description="Remove the workspace in the current directory, if it exists, before running",
    )
    script_args: list[str] = field(
        default_factory=list, description="Arguments passed to each test script's command line"
    )
    dry_run: bool = field(
        default=False,
        description="Print the jobs the run would run, and why the others are excluded, and "
        "stop: nothing runs or is stored, and no session is made",
    )


@dataclass
class Preview:
    """What a run would do (``canary run --dry-run``): ``jobs``, each it would run, with
    ``last``, its latest outcome (``None``: it never ran); ``excluded``, how many jobs
    each reason leaves out."""

    jobs: list[dict[str, Any]]
    excluded: dict[str, int]


def preview(options: RunOptions) -> Preview:
    """What ``canary run`` with *options* would run, in the workspace enclosing the current
    directory, as :class:`Preview`.  It collects and selects as the run would, and changes
    nothing: no spec, tag, operation or session is recorded.

    Raises:
        ValueError: With ``wipe`` (the run would remove the workspace first), or if there is
            no workspace here.
    """
    if options.wipe:
        raise ValueError(
            "--dry-run: -w would remove the workspace; `canary find PATH` lists the jobs under PATH"
        )
    apply_settings(options)
    request = resolve_request(options)
    kind = None if request is None else request.kind
    try:
        workspace = Workspace.load(start=os.getcwd())
    except NotAWorkspaceError:
        raise ValueError(
            "--dry-run: no workspace here; `canary find PATH` lists the jobs under PATH"
        ) from None
    meta_ids = workspace.db.meta_ids()
    only = resolve_only(options.only, request, meta_ids)
    always = named_jobs(options, request, meta_ids)
    with workspace.db.dry_run(), paused_gc():
        specs = _resolve_specs(workspace, request, options)
        jobs = Engine(workspace).preview(specs, only=only, always=always)
    latest = workspace.db.get_results([job.id for job in jobs])
    chosen = [
        {
            "id": job.id,
            "name": job.display_name(),
            "last": latest[job.id]["status"].outcome.name if job.id in latest else None,
        }
        for job in jobs
        if not job.mask
    ]
    excluded = Counter(job.mask.reason or "masked" for job in jobs if job.mask)
    return Preview(chosen, dict(excluded))


def print_preview(found: Preview) -> None:
    """The jobs of *found* on stdout, one a line (ID, name, latest outcome or ``-``), and
    how many on stderr."""
    for job in found.jobs:
        print(f"{short_id(job['id'])}  {job['name']}  {job['last'] or '-'}")
    n, m = len(found.jobs), sum(found.excluded.values())
    logger.info(f"[bold]Would run[/] {n} {pluralize('job', n)}; {m} excluded")


def _named_specs(workspace: Workspace, ids: list[str], include_downstream: bool) -> list[JobSpec]:
    """The specs *ids* names, with those downstream if asked, upstreams masked unless a
    job that runs needs one that has no result."""
    db = workspace.db
    if not include_downstream and (down := db.get_downstream_ids(ids) - set(ids)):
        logger.info(
            f"{len(down)} downstream {pluralize('job', len(down))} will not run "
            "(--include-downstream runs them)"
        )
    specs = rerun.compute_rerun_closure(db, roots=ids, downstream=include_downstream)
    upstream = [spec.id for spec in specs if spec.mask.is_upstream]
    # Their own masks: one that is skipped stays skipped
    never_run = {spec.id: spec.mask for spec in db.specs_without_results(upstream)}
    for spec in reversed(specs):  # dependents first
        for dep in spec.dependencies:
            if not spec.mask and dep.spec.id in never_run:
                dep.spec.mask = never_run[dep.spec.id]
    return specs


def _resolve_in_place(
    workspace: Workspace, named: list[tuple[str, str]], include_downstream: bool
) -> list[JobSpec]:
    """The specs of the jobs *named* (ID and session), as they last ran, upstreams masked.

    Raises:
        ValueError: If a session is not that of the job's last run, or *named* is empty.
    """
    db = workspace.db
    ids = [id for id, _ in named]
    latest = db.get_results(ids, summary=True)
    if not latest:
        raise ValueError("no job ran there")
    for id, session in named:
        last = latest[id]
        # A blocked job's entry in the view is an earlier run: run it with the others
        blocked = len(named) > 1 and last["status"].outcome.name == "BLOCKED"
        if last["session"] != session and not blocked:
            raise ValueError(
                f"{last['spec_name']}: session {session} does not hold its last run, "
                f"{last['session']} does; to run it in a new session: canary run {short_id(id)}"
            )
    specs = _named_specs(workspace, ids, include_downstream)
    latest = db.get_results([spec.id for spec in specs if not spec.mask], summary=True)
    logger.info(f"[bold]Running[/] {len(latest)} {pluralize('job', len(latest))} in place")
    return [_as_last_run(workspace, s, latest[s.id]) if s.id in latest else s for s in specs]


def _as_last_run(workspace: Workspace, spec: JobSpec, row: dict[str, Any]) -> JobSpec:
    """*spec* with the directives of the run *row*, from its lock file."""
    lock = workspace.sessions_dir / row["session"] / row["workspace"] / "testcase.lock"
    if not lock.exists():
        return spec
    ran = cast(Job, json.safeload(str(lock)))
    return dataclasses.replace(ran.spec, dependencies=spec.dependencies, mask=spec.mask)


def resolve_only(
    requested: str | None, request: RequestNode | None, meta_ids: Collection[str] = ()
) -> str:
    """The ``--only`` strategy: *requested*, else ``all`` if *request* names jobs by ID, view
    path or result, else ``not_pass``, as for a job of *meta_ids*."""
    if requested is not None:
        return requested
    kind = None if request is None else request.kind
    if isinstance(request, SpecIdsRequest) and any(id in meta_ids for id in request.value):
        return "not_pass"
    if kind in ("specids", "viewpaths") or (
        isinstance(request, TagRequest)
        and RESULT_TAGS.intersection(re.split(r"[\s()]+", request.value))
    ):
        logger.info(
            "Re-running the requested tests with [bold]--only all[/] (pass --only to change)"
        )
        return "all"
    return "not_pass"


def named_jobs(options: RunOptions, request: RequestNode | None, meta_ids: set[str]) -> set[str]:
    """The jobs *request* names itself, not through a meta job.  They run even if they passed,
    unless ``--only`` is given."""
    if options.only is None and isinstance(request, SpecIdsRequest):
        return set(request.value) - meta_ids
    return set()


def wipe_workspace(work_tree: str) -> Workspace:
    """A new workspace at *work_tree*, replacing the one there.

    An enclosing (ancestor) workspace is never wiped implicitly.
    """
    if Workspace.workspace_at(work_tree) is None:
        anchor = Workspace.find_anchor(start=work_tree)
        if anchor is not None:
            raise ValueError(
                f"-w: {work_tree} is inside the workspace at {anchor}, which will not be "
                f"wiped implicitly.  Run from {anchor} or use 'canary rm {anchor}' first."
            )
    logger.trace(f"-w: replacing the workspace at {work_tree}")
    Workspace.detach(work_tree)
    return Workspace.create(path=work_tree)


def resolve_request(options: RunOptions) -> RequestNode | None:
    """The request *options*' pathspec names: None (the workspace's tests) if none."""
    # -w takes only paths: the names go with the workspace
    request = resolve_pathspec(options.pathspec, options.paths_file, paths_first=options.wipe)
    if request is None or (isinstance(request, TagRequest) and not request.value):
        logger.trace("no pathspec; running the workspace's tests")
        return None
    return request


def _resolve_specs(workspace: Workspace, request: RequestNode | None, options: RunOptions):
    """Resolve a request into the spec set to run, applying selection filters.

    No request means every test in the workspace.
    """
    filters = options.engine_filters()
    kind = None if request is None else request.kind
    if options.include_downstream and kind not in ("specids", "viewpaths", "tag"):
        raise ValueError("--include-downstream: name jobs by ID, name, tag or results directory")
    if request is None:
        logger.info("[bold]Running[/] tests in the workspace")
        specs = rerun.get_specs(workspace.db)
        mask_missing(workspace.db, specs)
        Engine(workspace).apply_selection_rules(specs, **filters)
        logger.trace(f"workspace request resolved to {len(specs)} spec(s)")
        return specs
    value = request.value
    if kind == "scanpaths":
        logger.trace(f"scanning {len(value)} root(s) for a new selection")
        return Engine(workspace).create_selection(
            None, value, options.on_options, options.parsing_policy, **filters
        )
    elif kind == "specids":
        workspace.db.resolve_spec_ids(value)
        sids = [short_id(id) for id in value]
        if len(sids) > 3:
            sids = [*sids[:2], "…", sids[-1]]
        logger.info(f"[bold]Running[/] {pluralize('spec', len(sids))} {', '.join(sids)}")
        ids = list(workspace.db.jobs_below(value))
        specs = _named_specs(workspace, ids, options.include_downstream)
    elif kind == "viewpaths":
        specs = _resolve_in_place(workspace, value, options.include_downstream)
    elif kind == "tag":
        logger.info(f"[bold]Running[/] tests in tag {value}")
        ids = list(workspace.db.tag_spec_ids(value))
        specs = _named_specs(workspace, ids, options.include_downstream)
    else:
        raise ValueError(f"Unknown run request kind: {kind!r}")

    newly_masked = mask_missing(workspace.db, specs)
    if not newly_masked and (n := sum(spec.mask.is_stale for spec in specs)):
        logger.info(f"{n} {pluralize('job', n)} will not run: the test file no longer exists")
    Engine(workspace).apply_selection_rules(specs, **filters)
    logger.trace(f"{kind} request resolved to {len(specs)} spec(s)")
    return specs


def run(options: RunOptions, *, command: str = "run") -> int:
    """Run (or re-run) the tests *options* names and return the session's exit code.

    Opens the workspace enclosing the current directory, or creates one there.  The
    options that are settings (``--timeout``, ``--style``, ``--copy-all-resources``) set
    them for this run; *command* names the command for ``session.lock``.  With
    ``dry_run``, prints what it would run (:func:`preview`) and returns 0.
    """
    if options.dry_run:
        print_preview(preview(options))
        return 0
    apply_settings(options)
    request = resolve_request(options)
    kind = None if request is None else request.kind
    logger.trace(f"run: {kind or 'workspace'} request, wipe={options.wipe}")
    work_tree = os.getcwd()
    if options.wipe:
        if kind != "scanpaths":
            raise ValueError("-w: the workspace is wiped only for a pathspec of paths to scan")
        workspace = wipe_workspace(work_tree)
    else:
        workspace = open_workspace(work_tree)
    logging.add_handler(logging.json_file_handler(workspace.logs_dir / "canary.0.log"))

    meta_ids = workspace.db.meta_ids()
    only = resolve_only(options.only, request, meta_ids)
    always = named_jobs(options, request, meta_ids)
    inplace = kind == "viewpaths"
    logger.trace(f"run: only={only} inplace={inplace} view={options.view}")
    run_request = RunRequest(
        command=command,
        options=request_record(options),
        workers=options.workers,
        fail_fast=options.fail_fast,
        empty_ok=options.empty_ok,
        script_args=list(options.script_args),
    )
    journaled = dict(run_request.options)
    if request is not None:
        journaled[request.kind] = request.value
    # Adding a pathspec stores specs and a selection: part of the operation.
    with workspace.operation(command, journaled) as op:
        with paused_gc():
            specs = _resolve_specs(workspace, request, options)
        session = Engine(workspace).run(
            specs,
            inplace=inplace,
            only=only,
            always=always,
            view_t=options.view,
            request=run_request,
        )
        op["returncode"] = session.returncode
    return session.returncode


def run_batch(
    spec_ids: list[str],
    workspace: Workspace,
    *,
    parent: dict[str, str],
    name: str | None = None,
    workers: int | None = None,
) -> int:
    """Run exactly the specs *spec_ids* in a new session of *workspace* launched by *parent*.

    What a batch job runs (``canary_hpc.exec``), with at most *workers* jobs at a time.  The
    specs' upstreams load but are masked: they ran, or run, in other sessions, and are
    read from the index.  Every spec runs (``only="all"``).  The session is *name* unless a
    session of that name exists (the batch is run again by hand).  Returns its exit code.
    """
    batch = set(spec_ids)
    specs = workspace.db.load_specs(ids=spec_ids, include_upstreams=True)
    for spec in specs:
        if spec.id not in batch:
            spec.mask = Mask(True, reason="Job not in this batch")
    if name is not None and (workspace.sessions_dir / name / "session.lock").exists():
        name = None
    n = len(specs) - len(batch)
    logger.trace(f"run_batch: parent {parent}, {len(batch)} job(s), {n} masked upstream(s)")
    view_cfg = config.get("workspace:view")
    view = ViewSettings(**view_cfg) if view_cfg else ViewSettings.default()
    request = RunRequest(workers=workers)
    session = Engine(workspace).run(
        specs, view_t=view, only="all", request=request, name=name, parent=parent
    )
    return session.returncode


def apply_settings(options: RunOptions) -> None:
    """Set the settings *options* gives for this run."""
    if options.timeout:
        config.set("timeout", dict(options.timeout))
    if options.console_style:
        config.set("console_style", dict(options.console_style))
    if options.copy_all_resources:
        config.set("copy_all_resources", True)
