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
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .. import config
from ..core import jobjournal
from ..core.jobspec import JobSpec
from ..core.jobspec import Mask
from ..core.jobspec import short_id
from ..engine import rerun
from ..engine.collection import mask_missing
from ..engine.engine import Engine
from ..engine.engine import RunRequest
from ..engine.rerun import StrategyType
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
        + "\n\n  [default: not_pass; all when given spec ids or view paths]",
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
    only = resolve_only(options.only, kind)
    with workspace.db.dry_run(), paused_gc():
        # --tag would save a selection, and say so; a dry run saves nothing.
        specs = _resolve_specs(workspace, request, dataclasses.replace(options, tag=None))
        jobs = Engine(workspace).preview(specs, only=only)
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


def runs_in_place(workspace: Workspace, options: RunOptions, request: RequestNode | None) -> bool:
    """Whether *options* name the jobs by the directories they ran in, in the results view or
    in a session: they then run there again.

    Raises:
        ValueError: If *options* name jobs both that way and another.
    """
    if request is None or request.kind not in ("specids", "viewpaths"):
        return False
    named = [bool(_results_path(workspace, item)) for item in options.pathspec]
    if any(named) and not all(named):
        raise ValueError(
            "directories of results run in place, and jobs named by ID or name in a new "
            "session: run them separately"
        )
    return any(named)


def _results_path(workspace: Workspace, item: str) -> Path | None:
    """*item* as an absolute path if it is in the results view or in a session."""
    path = Path(os.path.abspath(item))
    if workspace.relative_to_view(path) or workspace.is_session_dir(path):
        return path
    return None


def _resolve_in_place(
    workspace: Workspace, request: RequestNode, options: RunOptions
) -> list[JobSpec]:
    """The specs of the jobs that ran at or below the directories *options* name, each as its
    last run had it, whatever its file says now.  Jobs downstream do not run: a message says
    which they are.

    Raises:
        ValueError: If a directory holds an earlier run of one of them, or none ran there.
    """
    db = workspace.db
    if request.kind == "viewpaths":
        ids = sorted(db.select_from_view(list(request.value)))
    else:
        ids = list(request.value)
    latest = db.get_results(ids, summary=True)
    ids = [id for id in ids if id in latest]
    if not ids:
        raise ValueError(f"{' '.join(options.pathspec)}: no job ran there")
    for path in filter(None, (_results_path(workspace, item) for item in options.pathspec)):
        _refuse_earlier_run(workspace, path, latest)
    logger.info(f"[bold]Running[/] {len(ids)} {pluralize('job', len(ids))} in place")
    if down := sorted(db.get_downstream_ids(ids) - set(ids)):
        named = " ".join(short_id(id) for id in down[:5]) + (" ..." if len(down) > 5 else "")
        logger.info(
            f"{len(down)} {pluralize('job', len(down))} downstream will be stale; "
            f"to run them after: canary run {named}"
        )
    specs = rerun.compute_rerun_closure(db, roots=ids, downstream=False)
    sessions: dict[str, Any] = {}
    return [
        _spec_of_last_run(workspace, spec, latest[spec.id]["session"], sessions)
        if spec.id in latest
        else spec
        for spec in specs
    ]


def _refuse_earlier_run(
    workspace: Workspace, path: Path, latest: dict[str, dict[str, Any]]
) -> None:
    """Raise if *path*, in the view or a session, shows a run of a job of *latest* that is not
    its last."""
    sessions = workspace.sessions_dir.resolve()
    if view := workspace.relative_to_view(path):
        top = path.parents[len(Path(view).parts) - 1] if view != "." else path
    else:
        top = workspace.sessions_dir / path.relative_to(workspace.sessions_dir).parts[0]
    for row in latest.values():
        # A job's directory in the view is a link to the one in its session
        shown = top / row["workspace"]
        if not (shown.is_relative_to(path) or path.is_relative_to(shown)):
            continue
        real = shown.resolve()
        if not real.is_relative_to(sessions):
            continue
        session = real.relative_to(sessions).parts[0]
        if session == row["session"]:
            continue
        if row["status"].outcome.name == "BLOCKED" and path != shown and shown.is_relative_to(path):
            continue  # blocked since: it starts afresh, with the jobs beside it
        raise ValueError(
            f"{path}: this is not the last run of {row['spec_name']}, which is in session "
            f"{row['session']}; only a job's last run can be run in place.  To run it in a new "
            f"session: canary run {short_id(row['id'])}"
        )


def _spec_of_last_run(
    workspace: Workspace, spec: JobSpec, session: str, sessions: dict[str, Any]
) -> JobSpec:
    """*spec* as the job's run in *session* had it, from the journal.  *sessions*, kept from
    call to call, saves reading a session again."""
    ran = jobjournal.job_from_journal(
        workspace.db.journal_dir, workspace.sessions_dir, session, spec.id, sessions
    )
    if ran is None:
        return spec
    return dataclasses.replace(ran.spec, dependencies=spec.dependencies, mask=spec.mask)


def resolve_only(requested: str | None, kind: str | None) -> str:
    """Return the effective rerun strategy for a request of *kind*.

    An explicit strategy always wins.  Otherwise re-running specific tests by ID
    or view path defaults to ``all`` (run exactly what was named, even if it
    already passed); every other request defaults to ``not_pass``.  The ID/view
    default is logged so the choice is visible rather than silent.
    """
    if requested is not None:
        return requested
    if kind in ("specids", "viewpaths"):
        logger.info(
            "Re-running the requested tests with [bold]--only all[/] (pass --only to change)"
        )
        return "all"
    return "not_pass"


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
    request = resolve_pathspec(options.pathspec, options.paths_file)
    if request is None or (isinstance(request, TagRequest) and not request.value):
        logger.trace("no pathspec; running the workspace's tests")
        return None
    return request


def _resolve_specs(workspace: Workspace, request: RequestNode | None, options: RunOptions):
    """Resolve a request into the spec set to run, applying selection filters.

    No request means every test in the workspace.
    """
    filters = options.engine_filters()
    if request is None:
        logger.info("[bold]Running[/] tests in the workspace")
        specs = rerun.get_specs(workspace.db)
        mask_missing(workspace.db, specs)
        Engine(workspace).apply_selection_rules(specs, **filters)
        logger.trace(f"workspace request resolved to {len(specs)} spec(s)")
        return specs
    if runs_in_place(workspace, options, request):
        specs = _resolve_in_place(workspace, request, options)
        mask_missing(workspace.db, specs)
        Engine(workspace).apply_selection_rules(specs, **filters)
        return specs
    kind, value = request.kind, request.value
    if kind == "scanpaths":
        logger.trace(f"scanning {len(value)} root(s) for a new selection")
        return Engine(workspace).create_selection(
            options.tag, value, options.on_options, options.parsing_policy, **filters
        )
    elif kind == "specids":
        workspace.db.resolve_spec_ids(value)
        sids = [short_id(id) for id in value]
        if len(sids) > 3:
            sids = [*sids[:2], "…", sids[-1]]
        logger.info(f"[bold]Running[/] {pluralize('spec', len(sids))} {', '.join(sids)}")
        specs = rerun.compute_rerun_closure(workspace.db, roots=value)
    elif kind == "tag":
        logger.info(f"[bold]Running[/] tests in tag {value}")
        specs = rerun.get_specs(workspace.db, tag=value)
    else:
        raise ValueError(f"Unknown run request kind: {kind!r}")

    mask_missing(workspace.db, specs)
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

    only = resolve_only(options.only, kind)
    inplace = runs_in_place(workspace, options, request)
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
            specs, inplace=inplace, only=only, view_t=options.view, request=run_request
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
