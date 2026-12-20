# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Endpoints, and the one path every request takes.

Endpoints register through the ``canary_addendpoint`` hook, core and plugin alike (as
commands do through ``canary_addcommand``)::

    @hookimpl(specname="canary_addendpoint")
    def query_endpoints(registry: EndpointRegistry) -> None:
        registry.register("/canary/status", status)
        registry.register("/canary/tag", tag, lane="work")

The request model comes from the handler's ``request`` annotation: a pydantic model, or
an app options dataclass, whose model :func:`~_canary.api.options.request_model` derives
(the handler then gets the dataclass).  A route may hold
parameters, as FastAPI routes do: ``{name}`` matches one segment and ``{name:path}`` (last)
the rest of the path.  Each fills the model's field of that name, so
``/files/{name}`` takes ``name`` from the route and nothing from the body.  A *read* handler runs
in the server (:class:`ReadLane`); a *work* handler runs in a worker child, one at a time
(:mod:`_canary.service.fs.worker`); a *control* handler (cancel, stop: :mod:`.control`)
runs in the server at once, and authorizes the caller itself.  Either returns the result's ``data``.  Handlers are
plain synchronous functions of a validated model and a :class:`Context`, and never know
which server (files now, HTTP later) received the request.

:func:`accept` takes a request by id from any transport (the inbox today, HTTP later):
it validates the envelope, routes it, and either queues it (work) or executes it (read).
"""

import concurrent.futures
import dataclasses
import functools
import json
import os
import re
import threading
import time
import typing
from pathlib import Path
from pathlib import PurePosixPath
from typing import Any
from typing import Callable
from typing import Literal

from pydantic import BaseModel
from pydantic import ValidationError

from ..util import logging
from ..util.filesystem import atomic_write
from . import requests
from .auth import Principal
from .models import Envelope
from .models import Result
from .models import State
from .options import from_request
from .options import request_model

if typing.TYPE_CHECKING:
    from ..workspace.workspace import Workspace

logger = logging.get_logger(__name__)

Lane = Literal["work", "read", "control"]
LANES = ("work", "read", "control")

#: A request id: chosen by the caller, safe as a file name.  A caller who is not an
#: admin must start it with their namespace and ``~`` (:attr:`.auth.Principal.namespace`).
REQUEST_ID = re.compile(r"^(?:[a-z][A-Za-z0-9-]*~)?[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


class RequestError(Exception):
    """Raised by a handler to answer with a 4xx (the caller's mistake) instead of a 500."""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code


class Unclaimed(RequestError):
    """Raised by :func:`accept` for a rejection that never claimed the id, so has no result.

    A caller who is not admitted (``401``), an id outside the caller's namespace
    (``403``), a duplicate id (``409``: the directory is the earlier request's).  The
    transport answers it itself: the file binding in ``rejected/``.
    """


@dataclasses.dataclass
class Context:
    """What a handler knows about the request besides its body."""

    workspace_root: Path
    id: str
    principal: Principal
    #: Working directory, relative to the anchor.
    cwd: str
    submitted: float
    #: The endpoints of the server that received the request.
    registry: "EndpointRegistry | None" = None
    #: The route requested (an endpoint's path with its parameters filled in).
    path: str = ""
    #: Asks the server that received the request to stop (``None``: it cannot be).
    stop_server: Callable[[], None] | None = None

    @property
    def user(self) -> str:
        """How results name the caller."""
        return self.principal.name

    @property
    def anchor(self) -> Path:
        """The directory holding the workspace root; public paths are relative to it."""
        return self.workspace_root.parent

    @functools.cached_property
    def workspace(self) -> "Workspace":
        """The workspace, loaded on first use (in the thread that runs the handler)."""
        from ..workspace.workspace import Workspace

        return Workspace.load(self.workspace_root)

    def interrupt(self) -> None:
        """Abort the handler's database statement, if it has one running."""
        workspace = self.__dict__.get("workspace")
        if workspace is not None:
            workspace.db.interrupt()

    def close(self) -> None:
        workspace = self.__dict__.pop("workspace", None)
        if workspace is not None:
            workspace.db.close()


@dataclasses.dataclass(frozen=True)
class Endpoint:
    path: str
    lane: Lane
    model: type[BaseModel]
    func: Callable[[Any, Context], Any]
    #: Matches the routes of a path with parameters; ``None`` for a fixed path.
    pattern: "re.Pattern[str] | None" = dataclasses.field(default=None, compare=False)
    #: The options dataclass the handler takes, built from the validated body.
    options: type | None = None

    def validate(self, data: dict[str, Any]) -> BaseModel:
        """The request body *data* validated; the options dataclass's own checks run too."""
        body = self.model.model_validate(data)
        if self.options is not None:
            try:
                from_request(self.options, body)
            except ValueError as exc:
                raise RequestError(400, str(exc)) from None
        return body

    def __call__(self, body: BaseModel, ctx: "Context") -> Any:
        if self.options is None:
            return self.func(body, ctx)
        return self.func(from_request(self.options, body), ctx)


#: A route parameter: ``{name}`` (one segment) or ``{name:path}`` (the rest).
ROUTE_PARAM = re.compile(r"\{(\w+)(:path)?\}")


def _route_pattern(path: str, model: type[BaseModel]) -> "re.Pattern[str] | None":
    """The regular expression matching *path*'s routes, or ``None`` if it has no parameters."""
    params = list(ROUTE_PARAM.finditer(path))
    if not params:
        return None
    regex, end = "", 0
    for m in params:
        name, rest = m.group(1), m.group(2)
        if name not in model.model_fields:
            raise ValueError(f"{path}: {{{name}}} is not a field of {model.__name__}")
        if rest and m.end() != len(path):
            raise ValueError(f"{path}: {{{name}:path}} must end the route")
        regex += re.escape(path[end : m.start()])
        regex += f"(?P<{name}>.+)" if rest else f"(?P<{name}>[^/]+)"
        end = m.end()
    return re.compile(regex + re.escape(path[end:]))


class EndpointRegistry:
    """Routes to handlers.  Filled by the ``canary_addendpoint`` hook (:func:`build_registry`)."""

    def __init__(self) -> None:
        self._endpoints: dict[str, Endpoint] = {}

    def register(self, path: str, func: Callable, *, lane: Lane = "read") -> None:
        """Route *path* to *func*; its ``request`` annotation is the body's model."""
        model = typing.get_type_hints(func).get("request")
        options = None
        if isinstance(model, type) and dataclasses.is_dataclass(model):
            options, model = model, request_model(model)
        if not (isinstance(model, type) and issubclass(model, BaseModel)):
            raise TypeError(
                f"{func!r}: 'request' must be annotated with a pydantic model or a dataclass"
            )
        if lane not in LANES:
            raise ValueError(f"{path}: lane must be one of {', '.join(LANES)}, not {lane!r}")
        if (other := self._endpoints.get(path)) is not None:
            raise ValueError(
                f"endpoint {path} is already registered "
                f"(by {other.func.__module__}; again by {func.__module__})"
            )
        pattern = _route_pattern(path, model)
        self._endpoints[path] = Endpoint(path, lane, model, func, pattern, options)

    def get(self, path: str) -> Endpoint | None:
        """The endpoint registered as *path* (a route with parameters stays unfilled)."""
        return self._endpoints.get(path)

    def match(self, route: str) -> tuple[Endpoint, dict[str, str]] | None:
        """The endpoint serving *route*, and the route parameters it fills.

        A fixed path wins, then a route of single-segment parameters, then one ending in
        ``{name:path}``: ``/files/{name}/log`` before ``/files/{name}/{path:path}``.
        """
        if (endpoint := self._endpoints.get(route)) is not None and endpoint.pattern is None:
            return endpoint, {}
        templates = [e for e in self._endpoints.values() if e.pattern is not None]
        templates.sort(key=lambda e: ":path}" in e.path)
        for endpoint in templates:
            if endpoint.pattern is not None and (m := endpoint.pattern.fullmatch(route)):
                return endpoint, m.groupdict()
        return None

    def __iter__(self) -> typing.Iterator[Endpoint]:
        return iter(sorted(self._endpoints.values(), key=lambda e: e.path))


def build_registry() -> EndpointRegistry:
    """Every endpoint core and the plugins register (``canary_addendpoint``)."""
    from .. import config

    registry = EndpointRegistry()
    config.pluginmanager.hook.canary_addendpoint(registry=registry)
    return registry


def accept(
    request_id: str,
    envelope: Any,
    *,
    principal: Principal,
    workspace_root: Path,
    registry: EndpointRegistry | None = None,
    reads: "ReadLane | None" = None,
    stop_server: Callable[[], None] | None = None,
) -> Result | None:
    """Take request *request_id* from *principal*: queue it (work) or execute it (read, control).

    *envelope* is the parsed envelope, or its JSON text.  *principal* is the caller, as
    the transport authenticated it; this is where it is authorized (a control handler
    authorizes it itself).  *stop_server* is how ``/server/stop`` stops the server.

    Returns the result if the request is finished (rejected, or a read run here), or
    ``None`` if it was queued: work for the server's child, a read on *reads*.  A
    finished request's ``result.json`` is written.  Raises :class:`Unclaimed` for a
    rejection that claims no id, and ``ValueError`` if *request_id* is not a valid id
    (there is nowhere to answer).
    """
    if not isinstance(request_id, str) or not REQUEST_ID.match(request_id):
        raise ValueError(f"invalid request id {request_id!r}")
    registry = build_registry() if registry is None else registry
    workspace_root = Path(workspace_root)
    submitted = time.time()
    ctx = Context(
        workspace_root, request_id, principal, ".", submitted, registry, stop_server=stop_server
    )
    bad_json: str | None = None
    if isinstance(envelope, (str, bytes)):
        try:
            envelope = json.loads(envelope)
        except (ValueError, RecursionError) as exc:
            bad_json = f"invalid JSON: {exc}"
    path = envelope.get("path", "") if isinstance(envelope, dict) else ""
    path = path if isinstance(path, str) else ""
    ctx.path = path

    if not principal.admitted:
        raise Unclaimed(
            401,
            f"{principal.name} is not admitted to this server; "
            "its operator can add it to server:principals",
        )
    if not principal.may("admin") and not request_id.startswith(principal.namespace + "~"):
        raise Unclaimed(403, f"{principal.name}'s request ids start with {principal.namespace}~")

    directory = requests.request_dir(workspace_root, request_id)
    directory.parent.mkdir(parents=True, exist_ok=True)
    try:
        directory.mkdir()  # claims the id: exclusive, so a request never runs twice
    except FileExistsError:
        raise Unclaimed(409, f"request {request_id} already exists") from None
    os.chmod(directory, requests.dir_mode())
    requests.write_status(directory, owner=principal.key)  # who may cancel it

    def reject(status_code: int, message: str) -> Result:
        result = _rejected(ctx, path, status_code, message)
        requests.write_result(directory, result)
        return result

    # Once the id is claimed, the caller waits for its result.json: every failure from here
    # on must end in one.
    def admit() -> Result | None:
        if bad_json is not None:
            return reject(400, bad_json)
        try:
            env = Envelope.model_validate(envelope)
        except ValidationError as exc:
            return reject(400, f"invalid envelope: {_errors(exc)}")
        found = registry.match(env.path)
        if found is None:
            return reject(404, f"no endpoint {env.path} (/canary/help lists every route)")
        endpoint, params = found
        if endpoint.lane != "control" and not principal.may(endpoint.lane):
            return reject(
                403,
                f"{principal.name} may not {endpoint.lane} on this server (no {endpoint.lane!r} scope)",
            )
        if env.method == "GET" and endpoint.lane != "read":
            return reject(405, f"{env.path} is {endpoint.lane}: submit it with POST")
        if given := sorted(set(params) & set(env.request)):
            return reject(
                400, f"{env.path}: {', '.join(given)} is given by the route, not the body"
            )
        try:
            ctx.cwd = _check_cwd(env.cwd, ctx.anchor)
            body = endpoint.validate({**env.request, **params})
        except RequestError as exc:
            return reject(exc.status_code, str(exc))
        except ValidationError as exc:
            return reject(400, f"invalid request for {env.path}: {_errors(exc)}")

        if endpoint.lane in ("read", "control"):
            if reads is not None and endpoint.lane == "read":
                requests.write_status(directory, state="queued", submitted=submitted)
                reads.submit(endpoint, body, ctx, directory)
                return None
            requests.write_status(
                directory, state="running", submitted=submitted, started=time.time()
            )
            try:
                result = execute(endpoint, body, ctx)
            finally:
                ctx.close()
            requests.write_result(directory, result)
            requests.write_status(directory, state=result.state, finished=result.finished)
            return result

        record = {
            "id": request_id,
            "path": env.path,
            "request": body.model_dump(mode="json"),
            "cwd": ctx.cwd,
            "env": env.env,
            "user": principal.name,
            "principal": principal.to_dict(),
            "submitted": submitted,
        }
        atomic_write(directory / "request.json", json.dumps(record, indent=2))
        requests.write_status(directory, state="queued", submitted=submitted)
        requests.work_queue(workspace_root).put({"id": request_id})
        return None

    try:
        return admit()
    except Exception as exc:
        logger.exception(f"accepting request {request_id} failed")
        return reject(500, f"{type(exc).__name__}: {exc}")


def execute(endpoint: Endpoint, body: BaseModel, ctx: Context) -> Result:
    """Run a read handler: the one place that times requests and turns errors into codes."""
    started = time.time()
    data: Any = None
    error: str | None = None
    try:
        data = endpoint(body, ctx)
        status_code, state = 200, "done"
    except RequestError as exc:
        status_code, state, error = exc.status_code, "rejected", str(exc)
    except Exception as exc:
        logger.exception(f"{ctx.path or endpoint.path} failed for request {ctx.id}")
        status_code, state, error = 500, "failed", f"{type(exc).__name__}: {exc}"
    return Result(
        id=ctx.id,
        path=ctx.path or endpoint.path,
        status_code=status_code,
        state=state,
        data=data,
        error=error,
        cwd=ctx.cwd,
        user=ctx.user,
        submitted=ctx.submitted,
        started=started,
        finished=time.time(),
    )


class ReadLane:
    """Reads in up to *workers* threads, each limited to *timeout* seconds once started.

    A thread cannot be killed: a read past its time limit, or cancelled with the
    request's ``cancel`` sentinel, gets its result at once, its database statement is
    interrupted, and whatever the thread returns later is dropped.  :meth:`check` (on
    every server tick) enforces both.
    """

    def __init__(self, workers: int, timeout: float) -> None:
        self.timeout = timeout
        self._pool = concurrent.futures.ThreadPoolExecutor(workers, thread_name_prefix="read")
        self._lock = threading.Lock()
        self._reads: dict[str, _Read] = {}

    def submit(self, endpoint: Endpoint, body: BaseModel, ctx: Context, directory: Path) -> None:
        read = _Read(endpoint, body, ctx, directory)
        with self._lock:
            self._reads[ctx.id] = read
        read.future = self._pool.submit(self._run, read)

    def check(self) -> None:
        """Settle reads that were cancelled or ran past the time limit."""
        now = time.time()
        with self._lock:
            reads = list(self._reads.values())
        for read in reads:
            if (read.directory / "cancel").exists():
                self._stop(read, "cancelled", 499, "cancelled")
            elif read.started is not None and now - read.started > self.timeout:
                self._stop(read, "failed", 500, f"exceeded the read time limit of {self.timeout} s")

    def shutdown(self, *, record: bool = True) -> None:
        """Fail every unfinished read; with ``record=False`` (no workspace), only settle it."""
        with self._lock:
            reads = list(self._reads.values())
        for read in reads:
            if record:
                self._stop(read, "failed", 500, "server stopped")
            else:
                read.settled = True
                read.ctx.interrupt()
        self._pool.shutdown(wait=False, cancel_futures=True)

    def _run(self, read: "_Read") -> None:
        with read.lock:
            if read.settled:
                return
            read.started = time.time()
            requests.write_status(read.directory, state="running", started=read.started)
        try:
            result = execute(read.endpoint, read.body, read.ctx)
        finally:
            read.ctx.close()
        self._settle(read, result)

    def _stop(self, read: "_Read", state: State, status_code: int, reason: str) -> None:
        if read.future is not None:
            read.future.cancel()  # not started yet: it never will
        read.ctx.interrupt()
        result = Result(
            id=read.ctx.id,
            path=read.ctx.path or read.endpoint.path,
            status_code=status_code,
            state=state,
            error=reason,
            cwd=read.ctx.cwd,
            user=read.ctx.user,
            submitted=read.ctx.submitted,
            started=read.started,
            finished=time.time(),
        )
        self._settle(read, result)

    def _settle(self, read: "_Read", result: Result) -> bool:
        """Write *read*'s result unless it already has one; True if this call wrote it."""
        with read.lock:
            if read.settled:
                return False
            read.settled = True
            requests.write_result(read.directory, result)
            requests.write_status(read.directory, state=result.state, finished=result.finished)
        with self._lock:
            self._reads.pop(read.ctx.id, None)
        return True


@dataclasses.dataclass
class _Read:
    endpoint: Endpoint
    body: BaseModel
    ctx: Context
    directory: Path
    future: concurrent.futures.Future | None = None
    started: float | None = None
    settled: bool = False
    lock: threading.Lock = dataclasses.field(default_factory=threading.Lock)


def _rejected(ctx: Context, path: str, status_code: int, message: str) -> Result:
    return Result(
        id=ctx.id,
        path=path,
        status_code=status_code,
        state="rejected",
        error=message,
        cwd=ctx.cwd,
        user=ctx.user,
        submitted=ctx.submitted,
        finished=time.time(),
    )


def _check_cwd(cwd: str, anchor: Path) -> str:
    """*cwd* normalized, if it is a directory inside *anchor* (symlinks resolved)."""
    parts = PurePosixPath(cwd)
    if parts.is_absolute() or ".." in parts.parts:
        raise RequestError(400, f"cwd must be relative to the anchor, without '..': {cwd!r}")
    root = os.path.realpath(anchor)
    try:
        real = os.path.realpath(os.path.join(root, cwd))
    except (ValueError, OSError) as exc:  # a NUL byte, a name too long
        raise RequestError(400, f"cwd {cwd!r} is not a valid path: {exc}") from None
    if real != root and not real.startswith(root + os.sep):
        raise RequestError(400, f"cwd {cwd!r} leads outside the anchor")
    if not os.path.isdir(real):
        raise RequestError(400, f"cwd {cwd!r} is not a directory")
    return os.path.normpath(cwd)


def _errors(exc: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(p) for p in e['loc']) or 'body'}: {e['msg']}" for e in exc.errors()
    )
