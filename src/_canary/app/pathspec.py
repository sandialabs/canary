# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Run-request model and ``canary run`` path-specification classification.

A *run request* is the typed description of what ``canary run`` (and future
interfaces) should run: a set of scan paths, a set of view paths, a set of spec
ids, or a selection tag.  The request types and the builder that assembles them
live here, in the application layer, because they are the contract
:func:`_canary.app.run.run` consumes -- not a CLI detail.

``canary run`` also accepts free-form "pathspec" items that must be classified
into one of those request kinds.  Deciding whether an item is a directory, a
file, a view path, a tag, or a spec id requires the current workspace, so the
classification is an application operation (:func:`classify_pathspec`) rather
than something an argparse action should do.  The CLI tokenises the raw
arguments (splitting the ``--`` script-argument separator) and calls this
module; resolution errors are returned as data so the CLI can surface them as a
usage error.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from dataclasses import field
from pathlib import Path
from typing import Any
from typing import Literal
from typing import Optional

from .. import config
from ..core.expression import ParseError
from ..core.expression import identifiers
from ..core.expression import is_compound
from ..core.meta_job import MetaJob
from ..core.status import RESULT_TAGS
from ..generation.scanpaths import merge_scanpaths
from ..generation.scanpaths import read_testpaths_file
from ..util import logging
from ..util.layout import IncompatibleWorkspaceError
from ..workspace.workspace import NotAWorkspaceError
from ..workspace.workspace import Workspace

ScanPathPayload = dict[str, list[str]]  # root -> [files]; empty list means "scan all"
ViewPathPayload = list[tuple[str, str]]  # (spec id, session)
SpecIdPayload = list[str]  # full spec ids

logger = logging.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class RequestNode:
    """Abstract base for a typed run-request carrying a payload value.

    Attributes:
        kind: One of ``"scanpaths"``, ``"viewpaths"``, ``"specids"``, or ``"tag"``.
        value: The request payload, whose type depends on ``kind``.
    """

    kind: Literal["scanpaths", "viewpaths", "specids", "tag"]
    value: Any

    def __serialize__(self) -> dict[str, Any]:
        return {"kind": self.kind, "value": self.value}

    @classmethod
    def __deserialize__(cls, d: dict) -> "RequestNode":
        return cls(**d)


@dataclass(frozen=True, slots=True)
class ScanPathsRequest(RequestNode):
    """Run request that scans directories/files for test generators."""

    kind: Literal["scanpaths"] = "scanpaths"
    value: ScanPathPayload = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ViewPathsRequest(RequestNode):
    """Jobs named by the directories they ran in: the ID and session of each."""

    kind: Literal["viewpaths"] = "viewpaths"
    value: ViewPathPayload = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class SpecIdsRequest(RequestNode):
    """Run request that re-runs specific tests by spec ID."""

    kind: Literal["specids"] = "specids"
    value: SpecIdPayload = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class TagRequest(RequestNode):
    """Run request that re-runs tests belonging to a named tag."""

    kind: Literal["tag"] = "tag"
    value: str = ""


_KIND_NAMES = {
    "scanpaths": "paths",
    "viewpaths": "results directories",
    "specids": "jobs",
    "tag": "tags",
}


@dataclass
class RequestBuilder:
    """Mutable accumulator that collects pathspec items and produces a :class:`RequestNode`.

    A single request *kind* is inferred across all items; attempting to mix
    kinds records a conflict in the caller-supplied error list rather than
    raising, so every problem in a pathspec can be reported at once.
    """

    kind: str | None = None
    first: str = ""  # the item that fixed the kind
    scanpaths: ScanPathPayload = field(default_factory=dict)
    viewpaths: ViewPathPayload = field(default_factory=list)
    specids: SpecIdPayload = field(default_factory=list)
    tag: Optional[str] = None
    errors: list[str] = field(default_factory=list)

    def __serialize__(self) -> dict[str, Any]:
        return vars(self)

    @classmethod
    def __deserialize__(cls, d: dict) -> "RequestBuilder":
        return cls(**d)

    def require_kind(self, k: str, what: str) -> None:
        """Fix the request kind to *k*, recording a conflict error if it differs."""
        if self.kind is None:
            self.kind = k
            self.first = what
        elif self.kind != k:
            self.errors.append(
                f"Cannot mix {_KIND_NAMES[self.kind]} ({self.first}) with {_KIND_NAMES[k]} "
                f"({what}): name only one kind"
            )

    def add(self, node: RequestNode, what: str) -> None:
        """Merge the request *node* (from the pathspec item *what*) into this one."""
        self.require_kind(node.kind, what)
        if node.kind != self.kind:
            return
        if isinstance(node, TagRequest):
            if self.tag is not None:
                self.errors.append(
                    f"Name one tag, or combine them: '{self.tag} or {node.value}' (either's "
                    f"tests), '{self.tag} and not {node.value}' ({self.tag}'s, less "
                    f"{node.value}'s)"
                )
                return
            self.tag = node.value
        elif isinstance(node, ScanPathsRequest):
            merge_scanpaths(self.scanpaths, node.value)
        elif isinstance(node, ViewPathsRequest):
            self.viewpaths.extend(node.value)
        elif isinstance(node, SpecIdsRequest):
            self.specids.extend(node.value)
        else:
            raise TypeError(f"Unknown request type: {type(node).__name__}")

    def finalize(self) -> RequestNode | None:
        """Convert the accumulated state into an immutable :class:`RequestNode`, or ``None``."""
        if self.kind is None:
            return None
        if self.kind == "tag":
            return TagRequest(value=self.tag or "")
        if self.kind == "scanpaths":
            return ScanPathsRequest(value=self.scanpaths)
        if self.kind == "viewpaths":
            return ViewPathsRequest(value=self.viewpaths)
        if self.kind == "specids":
            return SpecIdsRequest(value=self.specids)
        raise RuntimeError(f"Unknown request kind: {self.kind!r}")


def classify_pathspec(
    items: list[str], *, builder: RequestBuilder | None = None, paths_first: bool = False
) -> RequestBuilder:
    """Classify *items* into a single run-request kind against the current workspace.

    Opens the nearest workspace if one exists (its absence is not an error: new
    scan-path runs create one later).  Tags, view paths, and spec ids are only
    recognised when a workspace is available.  Classification problems are
    appended to the returned builder's ``errors`` rather than raised.

    Args:
        items: Already-tokenised pathspec items (the ``--`` script-argument
            separator must be stripped by the caller).
        builder: An existing builder to extend (so a request can be assembled
            from more than one source, e.g. a ``-f`` file plus positional
            items); a fresh one is created when omitted.
        paths_first: Whether an item that is both a name and a path is the path.

    Returns:
        The builder, carrying the inferred kind, payloads, and any errors.
    """
    builder = builder if builder is not None else RequestBuilder()
    workspace = _load_workspace_or_none()
    where = workspace.root if workspace else "no workspace"
    logger.trace(f"classifying {len(items)} pathspec item(s) against {where}")
    hook = config.pluginmanager.hook.canary_resolve_pathspec
    # One lookup of the workspace's tags for the whole pathspec.
    tags = {*workspace.db.tags, *RESULT_TAGS} if workspace is not None and items else set()
    if tags and _tag_expression(items, tags, builder):
        return builder
    unresolved: list[str] = []
    notes: list[str] = []
    for item in items:
        is_path = os.path.exists(item)
        try:
            node = None if is_path and paths_first else _named(item, is_path, tags, workspace)
            if node is None:
                node = hook(item=item, workspace=workspace)
            elif is_path:
                kind = "tag" if node.kind == "tag" else "job"
                notes.append(f"{item} is the {kind} of that name; ./{item} is the path")
        except ValueError as e:
            builder.errors.append(str(e))
            continue
        if node is not None:
            builder.add(node, item)
        elif os.path.isabs(item):  # no tag or test id starts with a separator: a missing path
            builder.errors.append(
                f"{item}: no such file or directory (an absolute path names a file on the "
                "machine running canary; through a server, give paths relative to the "
                "workspace)"
            )
        else:
            unresolved.append(item)
    _classify_specs(unresolved, workspace, builder)
    if builder.errors:
        builder.errors.extend(notes)
    else:
        for note in notes:
            logger.info(note)
    logger.trace(f"pathspec classified as {builder.kind}")
    return builder


def _named(
    item: str, is_path: bool, tags: set[str], workspace: Workspace | None
) -> RequestNode | None:
    """The request for the tag or job *item* names, if any.  A job is looked up only if *item*
    is also a path; :func:`_classify_specs` looks up the others together."""
    if item in tags:
        return TagRequest(value=item)
    if workspace is None or not is_path or os.sep in item:
        return None
    try:
        id = workspace.db.spec_id_for_name(item)
    except ValueError as e:
        raise ValueError(f"{e}; ./{item} is the path") from None
    if id is None:
        return None
    for spec in workspace.db.load_specs([id]):
        if isinstance(spec, MetaJob) or spec.file.exists():
            return SpecIdsRequest(value=[id])
    return None


def resolve_pathspec(
    items: list[str], paths_file: str | None = None, *, paths_first: bool = False
) -> RequestNode | None:
    """The request *items* (and the testpaths file *paths_file*) name, ``None`` for none.
    With *paths_first*, an item that is both a name and a path is the path.

    Raises ``ValueError`` listing every item that does not resolve, or that mixes kinds.
    """
    builder = RequestBuilder()
    if paths_file is not None:
        builder.require_kind("scanpaths", f"-f {paths_file}")
        builder.scanpaths.update(read_testpaths_file(paths_file))
    classify_pathspec(items, builder=builder, paths_first=paths_first)
    if builder.errors:
        raise ValueError("\n".join(builder.errors))
    return builder.finalize()


def resolve_scanpaths(items: list[str], paths_file: str | None = None) -> ScanPathPayload:
    """The filesystem paths *items* (and *paths_file*) name; ``ValueError`` for anything else."""
    request = resolve_pathspec(items, paths_file, paths_first=True)
    if request is None:
        raise ValueError("no paths given")
    if not isinstance(request, ScanPathsRequest):
        raise ValueError(f"only filesystem paths are accepted here, not a {request.kind} request")
    return request.value


def _load_workspace_or_none() -> Workspace | None:
    try:
        return Workspace.load()
    except IncompatibleWorkspaceError:
        # Only paths can be classified against it.  ``run -w`` replaces it; any other use
        # is refused when the workspace is opened to run.
        return None
    except NotAWorkspaceError:
        return None


def session_path_request(path: Path, workspace: Workspace) -> ViewPathsRequest:
    """The jobs that ran in *path*, a directory inside a session.

    A job directory holds a copy of the job's test file.  Scanned as an ordinary
    directory, that copy is a different test wanting the job's execution directory,
    so the path is mapped back to the jobs that ran there instead.

    Raises:
        ValueError: *path* is a session, not a job directory in it, or no job ran there.
    """
    rel = path.relative_to(workspace.sessions_dir)
    if not rel.parts:
        raise ValueError(f"{path}: name a job directory inside a session, or a job ID")
    session = rel.parts[0]
    session_root = workspace.sessions_dir / session
    rows = []
    for row in workspace.db.get_results_for_session(session):
        job_dir = (session_root / row["workspace"]).resolve()
        # A path below a job (its artifacts) names that job; one above names every job under it.
        if path.is_relative_to(job_dir) or job_dir.is_relative_to(path):
            rows.append(row)
    if not rows:
        raise ValueError(f"{path}: no job of session {session} ran in this directory")
    return ViewPathsRequest(value=[(row["id"], session) for row in rows])


def _tag_expression(items: list[str], tags: set[str], builder: RequestBuilder) -> bool:
    """Is *items*, joined, an expression of *tags* (``nightly or aria and not long``)?

    If so it is added to *builder* as one tag request (or the tags it names that do not
    exist are reported).  The words may come as separate items: ``canary run nightly or
    aria`` needs no quotes.
    """
    text = " ".join(items)
    if not is_compound(text):
        return False
    try:
        names = identifiers(text)
    except ParseError as e:
        if not any(word in tags for word in text.replace("(", " ").replace(")", " ").split()):
            return False
        builder.errors.append(f"{text}: {e}")
        return True
    if not any(name in tags for name in names):
        return False  # not about tags: paths, say
    if missing := [name for name in names if name not in tags]:
        builder.errors.append(
            f"{text}: no tag named {', '.join(missing)} (tags: {', '.join(sorted(tags))})"
        )
    else:
        builder.add(TagRequest(value=text), text)
    return True


def _classify_specs(items: list[str], workspace: Workspace | None, builder: RequestBuilder) -> None:
    """Resolve the items nothing recognized as spec IDs, with one lookup however many
    there are."""
    if not items:
        return
    if workspace is None:
        builder.errors.append("Spec IDs require an active workspace")
        return
    possible_specs = list(items)
    if not possible_specs:
        return
    try:
        found_ids = workspace.find_specids(possible_specs)
    except ValueError as e:
        builder.errors.append(str(e))
        return
    for item, found in zip(possible_specs, found_ids):
        if found is None:
            builder.errors.append(f"{item}: not a valid test identifier")
        else:
            builder.add(SpecIdsRequest(value=[found]), item)
