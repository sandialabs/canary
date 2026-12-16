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


@dataclass
class SelectionFilters:
    """Which specs a selection keeps: those matching every filter given."""

    keywords: list[str] = field(
        default_factory=list,
        description="Restrict selection to tests matching expression. "
        "For example: `-k 'key1 and not key2'`.  The keyword ``:all:`` matches all tests",
    )
    owners: list[str] = field(
        default_factory=list, description="Restrict selection to tests owned by 'owner'"
    )
    parameter: str | None = field(
        default=None,
        description="Restrict selection to tests matching the parameter expression. "
        "For example: '-p cpus=8' or '-p cpus<8'",
    )
    regex: str | None = field(
        default=None,
        description="Restrict selection to tests containing the regular expression regex in at "
        "least 1 of its file assets.  regex is a python regular expression, see "
        "https://docs.python.org/3/library/re.html",
    )

    def engine_filters(self) -> dict[str, Any]:
        """The filters as the engine's selection methods take them."""
        return dict(
            keyword_exprs=self.keywords or None,
            parameter_expr=self.parameter,
            owners=self.owners or None,
            regex=self.regex,
        )


@dataclass(kw_only=True)
class SelectOptions(SelectionFilters, CollectOptions):
    """The selection *tag*: specs collected from *pathspec*, or already in the workspace."""

    tag: str = field(description="Name this selection 'tag'")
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
    """Save the specs *options* selects as the new selection ``options.tag``.

    The candidates are the specs collected from ``options.pathspec`` if given, else the
    specs of ``options.from_tag``, else every spec in the workspace.  ``from_root`` paths
    are relative to the current directory or absolute.

    Raises:
        SelectionExists: If ``options.tag`` exists.
        ~_canary.persistence.database.NotASelection: If ``options.from_tag`` does not.
    """
    workspace = workspace or Workspace.load()
    if workspace.is_tag(options.tag):
        raise SelectionExists(f"selection {options.tag!r} already exists")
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
            logger.trace(f"tag {options.tag!r}: choosing among {len(scanpaths)} scanned root(s)")
            return engine.create_selection(
                options.tag, scanpaths, options.on_options, options.parsing_policy, **filters
            )
        prefixes = [os.path.abspath(p) for p in options.from_root] or None
        if options.from_tag is None:
            logger.trace(f"tag {options.tag!r}: choosing among all specs, prefixes={prefixes}")
            return engine.select(options.tag, prefixes, **filters)
        if not workspace.is_tag(options.from_tag):
            raise NotASelection(f"no selection {options.from_tag!r}")
        logger.trace(
            f"tag {options.tag!r}: choosing within tag {options.from_tag!r}, prefixes={prefixes}"
        )
        return engine.select_from_tag(options.tag, options.from_tag, prefixes, **filters)


def delete_selection(tag: str, workspace: Workspace | None = None) -> None:
    """Delete the selection *tag* (``NotASelection`` if there is none)."""
    workspace = workspace or Workspace.load()
    if not workspace.is_tag(tag):
        raise NotASelection(f"no selection {tag!r}")
    with workspace.operation("select", {"action": "delete", "tag": tag}):
        workspace.db.delete_selection(tag)


def rename_selection(old: str, new: str, workspace: Workspace | None = None) -> None:
    """Rename the selection *old* to *new*, which must not exist."""
    workspace = workspace or Workspace.load()
    if not workspace.is_tag(old):
        raise NotASelection(f"no selection {old!r}")
    if workspace.is_tag(new):
        raise SelectionExists(f"selection {new!r} already exists")
    with workspace.operation("select", {"action": "rename", "tag": old, "new": new}):
        workspace.db.rename_selection(old, new)
