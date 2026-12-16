# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Canary's own ``canary_resolve_pathspec`` implementations, one for each kind of item.

Tags (``^TAG``), view paths, and session directories are ``tryfirst``: the last two are
existing paths, but scanned as one, the copies of test files in them would be other
tests.  Filesystem paths are ``trylast``, so a plugin claims an item of its own before
Canary scans it.  The items none recognizes are looked up as spec IDs (or bare tag
names) by the caller, in one go.

Helpers are imported inside the implementations so that building the plugin manager
does not import the application and generation layers.
"""

import os
from typing import TYPE_CHECKING

from .hookspec import hookimpl

if TYPE_CHECKING:
    from ..app.pathspec import RequestNode
    from ..workspace.workspace import Workspace

_SPEC = "canary_resolve_pathspec"


@hookimpl(tryfirst=True, specname=_SPEC)
def lock_file(item: str, workspace: "Workspace | None") -> "RequestNode | None":
    if item.endswith("testcases.lock") and os.path.isfile(item):
        raise ValueError(f"{item}: lock file scanning not implemented")
    return None


@hookimpl(tryfirst=True, specname=_SPEC)
def tag(item: str, workspace: "Workspace | None") -> "RequestNode | None":
    """``^TAG``: the selection ``canary select TAG`` saved."""
    from ..app.pathspec import TagRequest
    from ..util.string import TAG_SIGIL

    if not item.startswith(TAG_SIGIL):
        return None
    name = item[len(TAG_SIGIL) :]
    if not name:
        raise ValueError(f"{item}: name a selection tag after {TAG_SIGIL!r}")
    if workspace is None:
        raise ValueError(f"{item}: selection tags require an active workspace")
    if not workspace.is_tag(name):
        tags = ", ".join(workspace.db.tags) or "none"
        raise ValueError(f"{item}: no selection is tagged {name!r} (tags: {tags})")
    return TagRequest(value=name)


@hookimpl(tryfirst=True, specname=_SPEC)
def view_path(item: str, workspace: "Workspace | None") -> "RequestNode | None":
    from ..app.pathspec import ViewPathsRequest

    if workspace is None:
        return None
    abspath = os.path.abspath(item)
    if rel_path := workspace.relative_to_view(abspath):
        p = rel_path if os.path.isfile(abspath) else rel_path.rstrip("/") + "/%"
        return ViewPathsRequest(value=[p])
    return None


@hookimpl(tryfirst=True, specname=_SPEC)
def session_directory(item: str, workspace: "Workspace | None") -> "RequestNode | None":
    from pathlib import Path

    from ..app.pathspec import session_path_request

    abspath = os.path.abspath(item)
    if workspace is None or not workspace.is_session_dir(abspath):
        return None
    return session_path_request(Path(abspath), workspace)


@hookimpl(specname=_SPEC)
def git_path(item: str, workspace: "Workspace | None") -> "RequestNode | None":
    """``git@ROOT``: the files git tracks in the checkout at ``ROOT``."""
    from ..app.pathspec import ScanPathsRequest

    if not item.startswith("git@"):
        return None
    path = item[len("git@") :]
    if not os.path.isdir(path):
        raise ValueError(f"{path}: no such directory")
    return ScanPathsRequest(value={item: []})


@hookimpl(trylast=True, specname=_SPEC)
def filesystem_path(item: str, workspace: "Workspace | None") -> "RequestNode | None":
    """Files, directories, globs, ``root:path``, and ``file::case`` selectors."""
    from ..app.pathspec import ScanPathsRequest
    from ..generation.scanpaths import scanpath_from_item

    scanpaths = scanpath_from_item(item)
    return ScanPathsRequest(value=scanpaths) if scanpaths else None
