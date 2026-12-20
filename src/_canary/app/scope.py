# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""What a command acts on: the jobs it names, their runs in one session, or a session.

The CLI builds one from ``-j/--job`` and ``-s/--session``
(:func:`_canary.cli.scope.add_scope_arguments`); ``None`` means the command's default.
"""

from dataclasses import dataclass

from ..workspace.workspace import Workspace
from .query_helpers import resolve_session_dir


@dataclass(frozen=True)
class JobScope:
    """The jobs named by ID (a unique prefix) or name, in the order given: their latest
    runs or, with *session* (a name, unique prefix, or ``latest``), their runs in it."""

    jobs: tuple[str, ...]
    session: str | None = None


@dataclass(frozen=True)
class SessionScope:
    """A session, by name, unique prefix, or ``latest``."""

    session: str


Scope = JobScope | SessionScope | None


def resolve_session(workspace: Workspace, session: str) -> str:
    """The full name of *session* (a name, unique prefix, or ``latest``) in *workspace*.

    Raises:
        ValueError: If no session, or more than one, matches.
        FileNotFoundError: For ``latest`` when no session has finished.
    """
    return resolve_session_dir(workspace, session).name
