# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Pydantic models for canary server request and response validation.

All endpoints use structured request schemas with Pydantic validation.
"""

import fnmatch
import re
from typing import Any
from typing import Literal

from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field
from pydantic import field_validator

# ==============================================================================
# Request models: one route per command, its fields named as the command's long options
#
# /canary/run, /canary/add and /canary/rebaseline take their app options dataclass; the
# models in api/work.py, api/note.py and api/epic.py are beside their handlers.
# A route that names jobs or a session has ``job`` (a list) and ``session``: ``-j`` and
# ``-s``.  Paths are relative to the request's cwd.
# ==============================================================================


class ScopeRequest(BaseModel):
    """A request that names jobs (``job``), a session (``session``), or jobs' runs in one.

    An item of ``job`` is an ID prefix, a name, or a glob pattern (``rod.*``).  With
    ``session``, the request is about the jobs' runs in it, and without ``job`` about the
    session.
    """

    model_config = ConfigDict(extra="forbid")

    job: list[str] | None = Field(
        default=None,
        min_length=1,
        description="Act on these jobs (each an ID prefix, a name, or a glob pattern)",
    )
    session: str | None = Field(
        default=None,
        min_length=1,
        description="With job, the jobs' runs in this session; alone, this session "
        "(a name, a unique prefix, or 'LATEST')",
    )


class StatusRequest(ScopeRequest):
    """Request for /canary/status: job records, or failure groups (as ``canary status --json``)."""

    outcome: str | list[str] | None = Field(
        default=None,
        description="Only jobs of these outcomes or categories (SUCCESS, FAILED, DIFFED, "
        "TIMEOUT, SKIPPED, ...; PASS, FAIL, ABORTED, NOTRUN; RUNNING), a list or a "
        "comma-separated string, or 'all' [default: the jobs that did not pass; with job, "
        "the jobs named]",
    )
    group: bool = Field(
        default=False,
        description="Group the jobs that did not pass by the failure in their logs, instead "
        "of listing them",
    )
    full_ids: bool = Field(
        default=False, description="Full 64-character job IDs instead of 7-character prefixes"
    )


class InfoRequest(ScopeRequest):
    """Request for /canary/info: the workspace, a tag, a session, or jobs and their runs."""

    tag: str | None = Field(
        default=None, description="The tag and the specs in it (not with job or session)"
    )


class LogRequest(ScopeRequest):
    """Request for /canary/log: the operation history, a session's log, or jobs' output."""

    error: bool = Field(
        default=False, description="With job, the job's stderr (when it is kept apart from stdout)"
    )
    tail: int | None = Field(
        default=None,
        ge=0,
        description="Only the last this many lines (with job), records (with session) or "
        "operations",
    )


class LocationRequest(ScopeRequest):
    """Request for /canary/location: where jobs' files are, or a session's directory."""

    selector: Literal["workdir", "log", "input", "source"] | None = Field(
        default=None,
        description="With job: the job's working directory (workdir, the default), log file "
        "(log), input file (input) or the directory holding it (source)",
    )
    remap: Literal["auto", "none"] = Field(
        default="auto",
        description="Where input and source point: auto applies the paths:remap rules and "
        "moves paths that moved with the workspace; none shows them as recorded",
    )


class QueryRequest(ScopeRequest):
    """Request for /canary/query: the record of jobs or a session, or part of it."""

    path: str = Field(
        default=".",
        description="The part of the record to return, e.g. status.outcome, measurements.flux, "
        "or for a job env.KEY (its env.json) [default: the whole record]",
    )
    clean: bool = Field(default=False, description="Strip __type__ wrappers")
    # Last: the name shadows the builtin for the annotations that follow it.
    list: bool = Field(default=False, description="List the keys under path instead of its value")


class LearnRequest(BaseModel):
    """Request for /canary/learn/capabilities and /canary/learn/skills."""

    model_config = ConfigDict(extra="forbid")

    topic: str = Field(
        default=".",
        description="Query path, as for canary learn: 'ext.pyt.parameters', "
        "'pyt.canary-pyt-authoring'; '.' for everything",
    )
    list_keys: bool = Field(default=False, description="The keys below topic, not its data")


# ==============================================================================
# Envelope and result
# ==============================================================================


#: Variables no request may set (``fnmatch`` patterns, case-sensitive): they change how the
#: worker, canary or a shell starts, or override the server's own.  A denylist is
#: hardening, not a boundary -- work runs tests, which are code -- so it stops a caller
#: from steering the server's processes, not from running code.  ``server:env_deny`` adds
#: patterns; ``server:env_allow`` re-admits names (it is checked first).
ENV_DENIED = (
    # loader and interpreter injection
    "LD_*", "DYLD_*", "GCONV_PATH", "PYTHON*", "PERL5LIB", "PERL5OPT", "PERLLIB",
    "RUBYOPT", "RUBYLIB", "NODE_OPTIONS", "NODE_PATH", "JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS",
    # shell start-up and parsing
    "BASH_ENV", "ENV", "SHELLOPTS", "BASHOPTS", "PS4", "PROMPT_COMMAND", "IFS", "BASH_FUNC_*",
    # search paths and home
    "PATH", "HOME", "TMPDIR", "XDG_CONFIG_HOME",
    # canary's own: plugins, workspace, configuration, the server's variables
    "CANARY_*",
)  # fmt: skip

#: A variable name a request may set at all (a POSIX shell name).
ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def env_refusal(name: str, value: str) -> str | None:
    """Why a request may not set *name* to *value*, or ``None`` if it may."""
    from .. import config

    if not ENV_NAME.match(name):
        return f"{name!r} is not a variable name"
    if "\0" in value:
        return f"{name}: the value holds a NUL character"
    if any(fnmatch.fnmatchcase(name, p) for p in config.get("server:env_allow") or []):
        return None
    denied = [*ENV_DENIED, *(config.get("server:env_deny") or [])]
    if pattern := next((p for p in denied if fnmatch.fnmatchcase(name, p)), None):
        return f"{name} may not be set by a request (matches {pattern})"
    return None


class Envelope(BaseModel):
    """What a caller submits: the route, its body, and where to run it."""

    model_config = ConfigDict(extra="forbid")

    version: Literal[1] = 1
    method: Literal["GET", "POST", "PUT"] = Field(
        default="POST", description="GET only reads: a work route refuses it (405)"
    )
    path: str = Field(..., description="Endpoint route, e.g. '/canary/run'")
    request: dict[str, Any] = Field(default_factory=dict, description="The endpoint's body")
    cwd: str = Field(default=".", description="Working directory, relative to the anchor")
    env: dict[str, str] = Field(
        default_factory=dict,
        description="Variables set on top of the server's environment; names that change "
        "how a process starts (PATH, LD_*, PYTHON*, CANARY_*, ...) are refused",
    )

    @field_validator("env")
    @classmethod
    def _allowed_env(cls, env: dict[str, str]) -> dict[str, str]:
        refused = [r for name, value in env.items() if (r := env_refusal(name, value))]
        if refused:
            raise ValueError("; ".join(refused))
        return env


State = Literal["done", "rejected", "cancelled", "failed"]


class Result(BaseModel):
    """A request's result document (``requests/<id>/result.json``), written once, last."""

    version: Literal[1] = 1
    id: str
    path: str
    status_code: int
    state: State
    data: Any = None
    error: str | None = None
    cwd: str
    user: str
    submitted: float
    started: float | None = None
    finished: float
