# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Tags: name a set of the workspace's specs; rename and delete the name."""

import datetime
import os
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any

from ..core.job import default_author
from ..core.rules import case_matches
from ..engine.engine import Engine
from ..engine.rerun import compute_rerun_closure
from ..generation.scanpaths import split_case_selector
from ..persistence.database import NotASelection
from ..util import logging
from ..util.string import check_tag_name
from ..workspace.workspace import Workspace
from .add import AddOptions
from .add import SelectionFilters
from .options import field
from .options import request_record
from .pathspec import RequestNode
from .pathspec import ScanPathsRequest
from .pathspec import resolve_pathspec
from .pathspec import resolve_scanpaths

if TYPE_CHECKING:
    from ..core.jobspec import JobSpec

logger = logging.get_logger(__name__)


class SelectionExists(ValueError):
    """The selection to create, or to rename to, already exists."""


@dataclass
class TagOptions(SelectionFilters):
    """The tag *tag*: the workspace's tests that *pathspec* names and the filters keep."""

    tag: str = field(default="", description="Name the matching tests 'tag' (required)")
    pathspec: list[str] = field(
        default_factory=list,
        description="The workspace's tests to tag: paths, tests, tags or results directories, "
        "as for canary run (see 'canary help --pathspec')",
    )
    paths_file: str | None = field(
        default=None,
        description="Read test paths from a json or yaml file. "
        "See 'canary help --pathfile' for help on the file schema",
    )
    force: bool = field(
        default=False, description="Replace the tag if it exists (a tag is otherwise fixed)"
    )
    message: str | None = field(
        default=None,
        description="Give the tag this message; with no tests named, replace an existing tag's",
    )


def tag(options: TagOptions, workspace: Workspace | None = None) -> list["JobSpec"]:
    """Tag the workspace's tests that *options* names, with those the tests in a path depend on.
    With only a message, replace that of an existing tag.

    Raises:
        SelectionExists: If ``options.tag`` exists, unless ``options.force``.
        ValueError: If *options* names no tests, or an item of the pathspec matches none.
    """
    name = check_tag_name(options.tag)
    workspace = workspace or Workspace.load()
    record = request_record(options)
    message = None
    if options.message:
        date = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
        message = {"author": default_author(), "date": date, "text": options.message}
    exists = workspace.is_tag(name)
    if exists and record.keys() == {"tag", "message"}:
        specs = workspace.db.load_specs_by_tagname(name)
        meta = workspace.db.get_selection_metadata(name)
        meta["message"] = message
        with workspace.operation("tag", {"action": "message", **record}):
            workspace.db.put_selection(specs=specs, **meta)
        return specs
    if exists and not options.force:
        raise SelectionExists(f"tag {name!r} exists: replace it with --force, or delete it first")
    if not record.keys() - {"tag", "force", "message"}:
        raise ValueError(
            f"name the tests to tag, as in 'canary tag {name} .', or give a filter such as -k"
        )
    request = resolve_pathspec(options.pathspec, options.paths_file)
    with workspace.operation("tag", {"action": "create", **record}):
        engine = Engine(workspace)
        ids = named_ids(request, workspace)
        filters = options.engine_filters()
        closure = compute_rerun_closure(workspace.db, ids, downstream=False)
        # Masked: dependencies of the tests named, and tests whose file is gone.
        kept = [s.id for s in engine.select_from_specs(closure, **filters) if not s.mask]
        # As in canary run, only paths bring what their tests depend on.
        specs = workspace.db.load_specs(
            kept, include_upstreams=isinstance(request, ScanPathsRequest)
        )
        if specs:
            engine.selector.save_selection(
                name,
                specs,
                pathspec=options.pathspec,
                paths_file=options.paths_file,
                message=message,
                **filters,
            )
    return specs


def named_ids(request: RequestNode | None, workspace: Workspace) -> list[str]:
    """The IDs of the workspace's tests that *request* names (``None``: all of them)."""
    if request is None:
        return [id for id, *_ in workspace.db.spec_sources()]
    if request.kind == "tag":
        return list(workspace.db.tag_spec_ids(request.value))
    if request.kind == "viewpaths":
        return [id for id, _ in request.value]
    if request.kind == "specids":
        return list(workspace.db.jobs_below(request.value))
    return ids_in_paths(workspace.db.load_specs(), request.value)


def ids_in_paths(specs: list["JobSpec"], scanpaths: dict[str, list[str]]) -> list[str]:
    """The IDs of the *specs* whose files are in *scanpaths*.

    Raises ``ValueError`` listing each path, or ``file::case``, with none.
    """
    # One lookup per path: a file of paths may list thousands.
    below: dict[str, list["JobSpec"]] = defaultdict(list)
    for spec in specs:
        file = Path(os.path.normpath(spec.file))
        for place in (file, *file.parents):
            below[str(place)].append(spec)
    ids: set[str] = set()
    missing: list[str] = []
    for root, paths in scanpaths.items():
        for entry in paths or ["."]:
            path, case = split_case_selector(entry)
            found = below.get(os.path.normpath(os.path.join(root, path)), [])
            if case is not None:
                found = [spec for spec in found if case_matches(spec, case)]
            if not found:
                missing.append(os.path.normpath(os.path.join(root, entry)))
            ids.update(spec.id for spec in found)
    if missing:
        raise ValueError(
            "no tests in the workspace (add them with canary add): " + ", ".join(missing)
        )
    return list(ids)


@dataclass(kw_only=True)
class SelectOptions(AddOptions):
    """Deprecated (see :class:`TagOptions`): the selection *tag*, from *pathspec* or the
    workspace."""

    tag: str | None = field(default=None, description="Name this selection 'tag' (required)")
    from_tag: str | None = field(default=None, description="Select from this selection's tests")
    from_root: list[str] = field(
        default_factory=list,
        description="Restrict selection to tests whose source files are located under root",
    )

    def __post_init__(self) -> None:
        if not self.tag:
            raise ValueError("a selection needs a tag")
        if (self.pathspec or self.paths_file) and (self.from_tag or self.from_root):
            raise ValueError("select from a pathspec, or with --from/--from-root, not both")


def select(options: SelectOptions, workspace: Workspace | None = None) -> list["JobSpec"]:
    """Save the specs *options* selects as the new selection ``options.tag`` (deprecated: use
    :func:`~_canary.app.add.add` and :func:`tag`).

    The candidates are the specs added from ``options.pathspec`` if given, else the
    specs of ``options.from_tag``, else every spec in the workspace.  ``from_root`` paths
    are relative to the current directory or absolute.

    Raises:
        SelectionExists: If ``options.tag`` exists.
        ~_canary.persistence.database.NotASelection: If ``options.from_tag`` does not.
    """
    tag = options.tag
    if not tag:
        raise ValueError("a selection needs a tag")
    check_tag_name(tag)
    workspace = workspace or Workspace.load()
    if workspace.is_tag(tag):
        raise SelectionExists(f"selection {tag!r} already exists")
    request: dict[str, Any] = {"action": "create", **request_record(options)}
    scanpaths = None
    if options.pathspec or options.paths_file:
        scanpaths = request["scanpaths"] = resolve_scanpaths(options.pathspec, options.paths_file)
    if options.from_root:
        request["from_root"] = [os.path.abspath(p) for p in options.from_root]
    with workspace.operation("select", request):
        engine = Engine(workspace)
        filters = options.engine_filters()
        if scanpaths is not None:
            logger.trace(f"tag {tag!r}: choosing among {len(scanpaths)} scanned root(s)")
            return engine.create_selection(
                tag, scanpaths, options.on_options, options.parsing_policy, **filters
            )
        prefixes = [os.path.abspath(p) for p in options.from_root] or None
        if options.from_tag is None:
            logger.trace(f"tag {tag!r}: choosing among all specs, prefixes={prefixes}")
            return engine.select(tag, prefixes, **filters)
        if not workspace.is_tag(options.from_tag):
            raise NotASelection(options.from_tag)
        logger.trace(f"tag {tag!r}: choosing within tag {options.from_tag!r}, prefixes={prefixes}")
        return engine.select_from_tag(tag, options.from_tag, prefixes, **filters)


def delete_selection(tag: str, workspace: Workspace | None = None, *, command: str = "tag") -> None:
    """Delete the selection *tag* (``NotASelection`` if there is none)."""
    workspace = workspace or Workspace.load()
    if not workspace.is_tag(tag):
        raise NotASelection(tag)
    with workspace.operation(command, {"action": "delete", "tag": tag}):
        workspace.db.delete_selection(tag)


def rename_selection(
    old: str, new: str, workspace: Workspace | None = None, *, command: str = "tag"
) -> None:
    """Rename the selection *old* to *new*, which must not exist."""
    check_tag_name(new)
    workspace = workspace or Workspace.load()
    if not workspace.is_tag(old):
        raise NotASelection(old)
    if workspace.is_tag(new):
        raise SelectionExists(f"selection {new!r} already exists")
    with workspace.operation(command, {"action": "rename", "tag": old, "new": new}):
        workspace.db.rename_selection(old, new)
