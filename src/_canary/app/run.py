# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Run: resolve a pathspec into the specs to run, select among them, and run a session.

:class:`RunOptions` declares what ``canary run`` takes, for every interface: the CLI
derives its arguments from it, the API its request, and the TUI builds one.
:func:`run` is the one implementation behind all of them.
"""

import os
import re
import typing
from dataclasses import dataclass
from typing import Any

from .. import config
from ..core.jobspec import Mask
from ..engine import rerun
from ..engine.engine import Engine
from ..engine.rerun import StrategyType
from ..util import logging
from ..util.misc import paused_gc
from ..util.rich import bold
from ..util.string import pluralize
from ..util.time import time_in_seconds
from ..workspace.view import ViewMode
from ..workspace.view import ViewOnly
from ..workspace.view import ViewSettings
from ..workspace.view import ViewWhen
from ..workspace.workspace import NotAWorkspaceError
from ..workspace.workspace import Workspace
from .collect import CollectOptions
from .options import field
from .options import install
from .pathspec import RequestNode
from .pathspec import TagRequest
from .pathspec import resolve_pathspec
from .selection import GROUP as SELECTION
from .selection import SelectionFilters

logger = logging.get_logger(__name__)

RESOURCES = "resource control"


def parse_timeout(value: str) -> dict[str, float]:
    """``type=T`` (``T`` a duration such as ``40s`` or ``1h20m``) as ``{type: seconds}``."""
    if match := re.search(r"^(\*|[\w-]+)[:=](.*)$", value):
        key = match.group(1).lower().replace("-", "_")
        return {"*" if key == "all" else key: time_in_seconds(match.group(2))}
    raise ValueError(f"Incorrect timeout spec: {value}, expected 'type=value'")


TIMEOUT_HELP = f"""Set the timeout for {bold("type")} (accepts Go's duration format, eg, 40s, 1h20m, 2h, 4h30m30s).\n
• type={bold("session")}, the timeout T is applied to the entire test session.\n
• type={bold("multiplier")}, the multiplier T is applied to each test's timeout.\n
• type={bold("all")}, the timeout T is applied to all jobs.\n
Otherwise, a timeout of T is applied to tests having keyword {bold("type")}.  Eg,
{bold("--timeout fast=2")} would apply a timeout of 2 seconds to all tests having
the 'fast' keyword; common types are fast, long, default, and ctest."""


def _choices(value: str, choices: dict[str, tuple[str, ...] | None]) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in value.split(","):
        if not item.strip():
            continue
        key, sep, arg = item.partition("=")
        if not sep or not arg:
            raise ValueError(f"expected key=value, got {item!r}")
        if key not in choices:
            raise ValueError(f"unknown key {key!r}; choose from {', '.join(choices)}")
        allowed = choices[key]
        if allowed is not None and arg not in allowed:
            raise ValueError(f"unknown {key} {arg!r}; choose from {', '.join(allowed)}")
        out[key] = arg
    return out


def parse_view(value: str) -> dict[str, str]:
    """``key=value,...`` settings of the results view (see :class:`~_canary.workspace.view.ViewSettings`)."""
    return _choices(
        value,
        {
            "mode": typing.get_args(ViewMode),
            "only": typing.get_args(ViewOnly),
            "when": typing.get_args(ViewWhen),
            "name": None,
        },
    )


def parse_style(value: str) -> dict[str, Any]:
    """``key=value`` console style: ``live={yes,no}``, ``name={short,long}``."""
    style: dict[str, Any] = _choices(value, {"live": ("yes", "no"), "name": ("short", "long")})
    if "live" in style:
        style["live"] = style["live"] == "yes"
    return style


@dataclass
class RunOptions(SelectionFilters, CollectOptions):
    """What to run, and how.

    ``pathspec`` names the tests: paths to scan, a selection tag, spec ids, or paths in a
    results view (``run:default_tag`` if empty).
    """

    tag: str | None = field(
        default=None,
        flags=("--tag",),
        group=SELECTION,
        help="Name the selection a pathspec of paths creates (random if not given)",
    )
    only: StrategyType | None = field(
        default=None,
        flags=("--only",),
        help=rerun.only_help() + "\n\n  [default: not_pass; all when given spec ids or view paths]",
    )
    fail_fast: bool = field(
        default=False, flags=("--fail-fast",), help="Stop after the first job that does not pass"
    )
    empty_ok: bool = field(
        default=False,
        flags=("--empty-ok",),
        help="Exit normally when the test set is empty.  "
        "By default, an empty test set is an error (exit code 7)",
    )
    copy_all_resources: bool = field(
        default=False,
        flags=("--copy-all-resources",),
        help="Do not link resources to the test directory, only copy",
    )
    view: ViewSettings | None = field(
        default=None,
        flags=("--view",),
        metavar="key=value",
        parse=parse_view,
        help="Configure the results view. Given as comma separated key=value pairs:\n\n"
        "• mode={symlink,hardlink,copy}[symlink]: how to create the view\n\n"
        "• only={all,failed,not_pass,passed}[all]: which tests to include\n\n"
        "• when={on_success,on_failure,always,never}[always]: when to create the view\n\n"
        "• name=NAME[TestResults]: the view's directory",
    )
    workers: int | None = field(
        default=None,
        flags=("--workers",),
        metavar="N",
        group=RESOURCES,
        help="Execute the test session asynchronously using a pool of at most N workers",
    )
    timeout: dict[str, float] = field(
        default_factory=dict,
        flags=("--timeout",),
        metavar="type=T",
        parse=parse_timeout,
        group=RESOURCES,
        help=TIMEOUT_HELP,
    )
    console_style: dict[str, Any] = field(
        default_factory=lambda: {"name": "short", "live": True},
        flags=("-s", "--style"),
        metavar="key=value",
        parse=parse_style,
        api=False,
        help="Configure live console display style.  Given as key=value pairs:\n\n"
        "live={yes,no}[yes]: live console updating\n\n"
        "name={short,long}[short]: print short (default) names or long\n\n",
    )
    wipe: bool = field(
        default=False,
        flags=("-w",),
        api=False,
        help="Remove the workspace in the current directory, if it exists, before running",
    )
    script_args: list[str] = field(
        default_factory=list, api=False, help="Arguments passed to each test script's command line"
    )


def resolve_only(requested: str | None, kind: str) -> str:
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


def open_workspace(work_tree: str) -> Workspace:
    """The workspace at or enclosing *work_tree*, or a new one at *work_tree*."""
    try:
        workspace = Workspace.load(start=work_tree)
    except NotAWorkspaceError:
        logger.trace(f"no workspace at or above {work_tree}; creating one")
        return Workspace.create(path=work_tree)
    logger.trace(f"reusing workspace {workspace.root}")
    return workspace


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


def resolve_request(options: RunOptions) -> RequestNode:
    """The request *options*' pathspec names: ``run:default_tag`` if it names none."""
    request = resolve_pathspec(options.pathspec, options.paths_file)
    if request is None or (isinstance(request, TagRequest) and not request.value):
        request = TagRequest(value=config.get("run:default_tag"))
        logger.trace(f"no pathspec; running default tag {request.value!r}")
    return request


def _resolve_specs(workspace: Workspace, request: RequestNode, options: RunOptions):
    """Resolve a request into the spec set to run, applying selection filters."""
    kind, value = request.kind, request.value
    filters = options.engine_filters()
    if kind == "scanpaths":
        logger.trace(f"scanning {len(value)} root(s) for a new selection")
        return Engine(workspace).create_selection(
            options.tag, value, options.on_options, options.parsing_policy, **filters
        )

    if kind == "specids":
        workspace.db.resolve_spec_ids(value)
        sids = [id[:7] for id in value]
        if len(sids) > 3:
            sids = [*sids[:2], "…", sids[-1]]
        logger.info(f"[bold]Running[/] {pluralize('spec', len(sids))} {', '.join(sids)}")
        specs = rerun.compute_rerun_closure(workspace.db, roots=value)
    elif kind == "viewpaths":
        logger.info("[bold]Running[/] tests from view paths")
        specs = rerun.get_specs_from_view(workspace.db, prefixes=value)
    elif kind == "tag":
        logger.info(f"[bold]Running[/] tests in tag {value}")
        specs = rerun.get_specs(workspace.db, tag=value)
    else:
        raise ValueError(f"Unknown run request kind: {kind!r}")

    Engine(workspace).apply_selection_rules(specs, **filters)
    logger.trace(f"{kind} request resolved to {len(specs)} spec(s)")
    return specs


def run(options: RunOptions) -> int:
    """Run (or re-run) the tests *options* names and return the session's exit code.

    Opens the workspace enclosing the current directory, or creates one there.  The
    options also become ``config.options`` (what ``config.getoption`` answers), as the
    engine and plugins read them there.
    """
    install(options)
    if options.timeout:
        config.set("run:timeout", dict(options.timeout))
    request = resolve_request(options)
    logger.trace(f"run: {request.kind} request, wipe={options.wipe}")
    work_tree = os.getcwd()
    if options.wipe:
        if request.kind != "scanpaths":
            raise ValueError("-w: the workspace is wiped only for a pathspec of paths to scan")
        workspace = wipe_workspace(work_tree)
    else:
        workspace = open_workspace(work_tree)
    logging.add_handler(logging.json_file_handler(workspace.logs_dir / "canary.0.log"))

    with paused_gc():
        specs = _resolve_specs(workspace, request, options)
    only = resolve_only(options.only, request.kind)
    inplace = request.kind == "viewpaths"
    logger.trace(f"run: only={only} inplace={inplace} view={options.view}")
    session = Engine(workspace).run(specs, inplace=inplace, only=only, view_t=options.view)
    return session.returncode


def run_batch(spec_ids: list[str], session: str, workspace: Workspace) -> int:
    """Run exactly the specs *spec_ids* in *workspace*'s existing *session*.

    What ``canary hpc exec`` runs for one batch of a session.  The specs' upstreams load
    (they are in the session) but are masked: they ran, or run, elsewhere.  Every spec
    runs (``only="all"``).  Returns the session's exit code.
    """
    batch = set(spec_ids)
    specs = workspace.db.load_specs(ids=spec_ids, include_upstreams=True)
    for spec in specs:
        if spec.id not in batch:
            spec.mask = Mask(True, reason="Job not in this batch")
    n = len(specs) - len(batch)
    logger.trace(f"run_batch: session {session}, {len(batch)} job(s), {n} masked upstream(s)")
    view_cfg = config.get("workspace:view")
    view = ViewSettings(**view_cfg) if view_cfg else ViewSettings.default()
    return Engine(workspace).run(specs, session=session, view_t=view, only="all").returncode
