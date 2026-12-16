# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Collect: find test files under a pathspec and generate their specs into the workspace."""

import os
from dataclasses import dataclass
from typing import TYPE_CHECKING
from typing import Any
from typing import Literal

from ..engine.engine import Engine
from ..util import logging
from ..workspace.workspace import NotAWorkspaceError
from ..workspace.workspace import Workspace
from ..workspace.workspace import note_enclosing_workspace
from .options import field
from .options import request_record
from .pathspec import resolve_scanpaths

if TYPE_CHECKING:
    from ..core.jobspec import JobSpec

logger = logging.get_logger(__name__)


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


@dataclass
class CollectOptions(SelectionFilters):
    """Which test files to collect, how to generate their specs, and which to keep."""

    pathspec: list[str] = field(
        default_factory=list,
        description="Files or directories to search, in canary's pathspec syntax "
        "(see 'canary help --pathspec')",
    )
    paths_file: str | None = field(
        default=None,
        description="Read test paths from a json or yaml file. "
        "See 'canary help --pathfile' for help on the file schema",
    )
    on_options: list[str] = field(
        default_factory=list, description="Turn option(s) on, such as '-o dbg' or '-o intel'"
    )
    parsing_policy: Literal["pedantic", "permissive"] | None = field(
        default=None,
        description="If pedantic, stop if file parsing errors occur; if permissive, keep each "
        "unparsable file as a masked job [default: the parsing_policy setting, else pedantic]",
    )
    tag: str | None = field(
        default=None,
        description="Also save the tests a pathspec of paths selects as the selection 'tag', "
        "replacing any selection of that name",
    )


def open_workspace(work_tree: str) -> Workspace:
    """The workspace at or enclosing *work_tree*, or a new one at *work_tree*."""
    try:
        workspace = Workspace.load(start=work_tree)
    except NotAWorkspaceError:
        logger.trace(f"no workspace at or above {work_tree}; creating one")
        return Workspace.create(path=work_tree)
    note_enclosing_workspace(workspace.root, work_tree)
    return workspace


def collect(options: CollectOptions, workspace: Workspace | None = None) -> list["JobSpec"]:
    """Collect the specs under *options*' pathspec that its filters keep into *workspace*.

    *workspace* defaults to the one enclosing the current directory, created there if
    there is none.  Only the specs the filters and ``file::case`` selectors keep (and
    what they depend on) are stored, so a bare ``canary run`` runs them.  With
    ``options.tag``, the kept specs are also saved as that selection.
    """
    scanpaths = resolve_scanpaths(options.pathspec, options.paths_file)
    workspace = workspace or open_workspace(os.getcwd())
    logger.trace(f"collect: {len(scanpaths)} root(s) into {workspace.root}")
    request = {**request_record(options), "scanpaths": scanpaths}
    with workspace.operation("collect", request) as op:
        specs = Engine(workspace).create_selection(
            options.tag,
            scanpaths,
            options.on_options,
            options.parsing_policy,
            **options.engine_filters(),
        )
        op["specs"] = len(specs)
    return specs
