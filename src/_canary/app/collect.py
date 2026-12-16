# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Collect: find test files under a pathspec and generate their specs into the workspace."""

from dataclasses import dataclass
from typing import TYPE_CHECKING
from typing import Literal

from ..engine.engine import Engine
from ..util import logging
from ..workspace.workspace import Workspace
from .options import field
from .options import request_record
from .pathspec import resolve_scanpaths

if TYPE_CHECKING:
    from ..core.jobspec import JobSpec

logger = logging.get_logger(__name__)


@dataclass
class CollectOptions:
    """Which test files to collect, and how to generate their specs."""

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


def collect(options: CollectOptions, workspace: Workspace | None = None) -> list["JobSpec"]:
    """Collect the specs under *options*' pathspec into *workspace* (the current one)."""
    scanpaths = resolve_scanpaths(options.pathspec, options.paths_file)
    workspace = workspace or Workspace.load()
    logger.trace(f"collect: {len(scanpaths)} root(s) into {workspace.root}")
    request = {**request_record(options), "scanpaths": scanpaths}
    with workspace.operation("collect", request) as op:
        specs = Engine(workspace).collect(scanpaths, options.on_options, options.parsing_policy)
        op["specs"] = len(specs)
    return specs
