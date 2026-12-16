# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Selections: save a filtered set of specs under a tag; rename and delete them."""

import os
from dataclasses import dataclass
from typing import TYPE_CHECKING
from typing import Any

from ..engine.engine import Engine
from ..persistence.database import NotASelection
from ..util import logging
from ..util.string import check_tag_name
from ..workspace.workspace import Workspace
from .collect import CollectOptions
from .options import field
from .options import request_record
from .pathspec import resolve_scanpaths

if TYPE_CHECKING:
    from ..core.jobspec import JobSpec

logger = logging.get_logger(__name__)


class SelectionExists(ValueError):
    """The selection to create, or to rename to, already exists."""


@dataclass(kw_only=True)
class SelectOptions(CollectOptions):
    """The selection *tag*: specs collected from *pathspec*, or already in the workspace."""

    tag: str | None = field(default=None, description="Name this selection 'tag' (required)")
    from_tag: str | None = field(default=None, description="Select from this selection's tests")
    from_root: list[str] = field(
        default_factory=list,
        description="Restrict selection to tests whose source files are located under root",
    )
    force: bool = field(
        default=False, description="Replace the tag if it exists (a tag is otherwise fixed)"
    )

    def __post_init__(self) -> None:
        if not self.tag:
            raise ValueError("a selection needs a tag")
        if (self.pathspec or self.paths_file) and (self.from_tag or self.from_root):
            raise ValueError("select from a pathspec, or with --from/--from-root, not both")


def select(
    options: SelectOptions, workspace: Workspace | None = None, *, command: str = "tag"
) -> list["JobSpec"]:
    """Save the specs *options* selects as the new selection ``options.tag``.

    The candidates are the specs collected from ``options.pathspec`` if given, else the
    specs of ``options.from_tag``, else every spec in the workspace.  ``from_root`` paths
    are relative to the current directory or absolute.  *command* names the operation in
    ``canary log``: ``tag``, or ``select`` for the deprecated command.

    Raises:
        SelectionExists: If ``options.tag`` exists.
        ~_canary.persistence.database.NotASelection: If ``options.from_tag`` does not.
    """
    tag = options.tag
    if not tag:
        raise ValueError("a selection needs a tag")
    check_tag_name(tag)
    workspace = workspace or Workspace.load()
    if workspace.is_tag(tag) and not options.force:
        raise SelectionExists(f"tag {tag!r} exists: replace it with --force, or delete it first")
    request: dict[str, Any] = {"action": "create", **request_record(options)}
    scanpaths = None
    if options.pathspec or options.paths_file:
        scanpaths = request["scanpaths"] = resolve_scanpaths(options.pathspec, options.paths_file)
    if options.from_root:
        request["from_root"] = [os.path.abspath(p) for p in options.from_root]
    with workspace.operation(command, request):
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
