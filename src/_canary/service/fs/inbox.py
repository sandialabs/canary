# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""The file binding: requests arrive as ``inbox/<id>.json`` and answer in ``requests/<id>/``.

A caller writes ``inbox/<id>.json.tmp`` and renames it to ``inbox/<id>.json``.  Each tick
the server takes the inbox oldest first: it opens the file (never following a symbolic
link, never blocking), renames it into its private ``accepting/`` directory, calls
:func:`~_canary.api.dispatch.accept` with the file's owner as the user, and deletes it.
The owner is read from the open file, not its name, and the file must be one regular
file of at most :data:`MAX_ENVELOPE_BYTES` with a single link: so a caller cannot pose as
another user (a symbolic or hard link to their file, or a swap mid-accept) or stall the
server (a FIFO, a device, an endless file).  If the server dies between the rename and
the delete, :func:`recover` settles the leftover at the next start.  A file refused for
any of these reasons, or whose name is not a valid id, or whose id is taken, or whose
owner is not admitted (:mod:`~_canary.api.auth`), moves to ``rejected/<name>`` with
``rejected/<name>.reason`` next to it: the status code, a space and the reason.

The server's directory is its user's alone (``0700``) unless ``server:principals``
admits others: then callers may traverse it, write ``inbox/`` and read ``rejected/``.
"""

import errno
import os
import shutil
import stat
import time
from pathlib import Path
from typing import Callable

from _canary.util import logging
from _canary.util.filesystem import atomic_write

from ...api import requests
from ...api.auth import Principal
from ...api.auth import peer_principal
from ...api.dispatch import REQUEST_ID
from ...api.dispatch import EndpointRegistry
from ...api.dispatch import ReadLane
from ...api.dispatch import Unclaimed
from ...api.dispatch import accept
from ...api.requests import server_dir

logger = logging.get_logger(__name__)

#: Modes of the server's directory, ``inbox/`` and ``rejected/``: for its user alone, and
#: when ``server:principals`` admits others (then a caller's group needs them).
PRIVATE_MODES = {".": 0o700, "inbox": 0o700, "rejected": 0o700, "requests": 0o700}
#: The shared inbox is sticky: a caller cannot rename or delete another's file in it.
#: Set-group-id: what the server creates belongs to the group of its directory, which the
#: operator chooses (``chgrp``): every member reads every request's status and result.
SHARED_MODES = {".": 0o2750, "inbox": 0o1770, "rejected": 0o2750, "requests": 0o2750}
#: The largest envelope the server reads; a larger file is rejected unread.
MAX_ENVELOPE_BYTES = 1 << 20


class Refused(Exception):
    """An inbox file the server will not read (see the module's docstring)."""


def make_dirs(workspace_root: Path, *, shared: bool = False) -> None:
    """Create ``inbox/``, ``rejected/`` and ``accepting/``, and set the modes callers see.

    *shared*: ``server:principals`` admits users besides the server's own
    (:data:`SHARED_MODES`); otherwise only the server's user may enter (:data:`PRIVATE_MODES`).
    """
    sdir = server_dir(workspace_root)
    for name, mode in (SHARED_MODES if shared else PRIVATE_MODES).items():
        (sdir / name).mkdir(parents=True, exist_ok=True)
        os.chmod(sdir / name, mode)  # mkdir's mode is masked by the umask
    (sdir / "accepting").mkdir(mode=0o700, exist_ok=True)
    os.chmod(sdir / "accepting", 0o700)


def accept_inbox(
    workspace_root: Path,
    reads: ReadLane | None = None,
    registry: EndpointRegistry | None = None,
    stop_server: Callable[[], None] | None = None,
) -> int:
    """Accept every ``inbox/*.json``, oldest first; return how many were taken.

    *stop_server* is how a ``/server/stop`` request stops the server.
    """
    inbox = server_dir(workspace_root) / "inbox"
    found: list[tuple[int, str]] = []
    try:
        entries = list(os.scandir(inbox))
    except FileNotFoundError:
        return 0
    for entry in entries:
        if entry.name.endswith(".json"):  # *.json.tmp is still being written
            try:
                found.append((entry.stat(follow_symlinks=False).st_mtime_ns, entry.name))
            except FileNotFoundError:
                continue
    for _, name in sorted(found):
        take(workspace_root, inbox / name, reads, registry, stop_server)
    return len(found)


def take(
    workspace_root: Path,
    file: Path,
    reads: ReadLane | None = None,
    registry: EndpointRegistry | None = None,
    stop_server: Callable[[], None] | None = None,
) -> None:
    """Accept one inbox file."""
    sdir = server_dir(workspace_root)
    request_id = file.name.removesuffix(".json")
    if not REQUEST_ID.match(request_id):
        _reject(
            sdir,
            file,
            f"{file.name!r}: the file name must be <id>.json, with id matching {REQUEST_ID.pattern}",
        )
        return
    claimed = sdir / "accepting" / file.name
    try:
        fd = open_envelope(file)
    except FileNotFoundError:
        return  # taken away by the caller
    except Refused as exc:
        _reject(sdir, file, str(exc))
        return
    try:
        try:
            os.rename(file, claimed)
        except FileNotFoundError:
            return  # taken away by the caller
        try:
            if not os.path.samestat(os.fstat(fd), os.lstat(claimed)):
                raise Refused("the file was replaced while the server was accepting it")
            body = read_envelope(fd)
        except FileNotFoundError:
            return
        except Refused as exc:
            _reject(sdir, claimed, str(exc))
            return
        principal = _principal(fd)
    finally:
        os.close(fd)
    _accept_claimed(workspace_root, claimed, body, principal, reads, registry, stop_server)


def recover(
    workspace_root: Path, reads: ReadLane | None = None, registry: EndpointRegistry | None = None
) -> None:
    """Settle files a dead server left in ``accepting/``.

    If the request's directory exists, ``accept`` had claimed it, so the file is a
    leftover and is deleted.  Otherwise it never got that far and is accepted now --
    except that a ``/server/stop`` meant for the dead server does not stop this one.
    """
    accepting = server_dir(workspace_root) / "accepting"
    if not accepting.is_dir():
        return
    for claimed in sorted(accepting.glob("*.json")):
        request_id = claimed.name.removesuffix(".json")
        if requests.request_dir(workspace_root, request_id).exists():
            logger.debug(f"Removing accepted leftover {claimed}")
            claimed.unlink(missing_ok=True)
            continue
        try:
            fd = open_envelope(claimed)
        except FileNotFoundError:
            continue
        except Refused as exc:
            _reject(server_dir(workspace_root), claimed, str(exc))
            continue
        try:
            body = read_envelope(fd)
            principal = _principal(fd)
        except Refused as exc:
            _reject(server_dir(workspace_root), claimed, str(exc))
            continue
        finally:
            os.close(fd)
        _accept_claimed(workspace_root, claimed, body, principal, reads, registry)


def prune(workspace_root: Path, retain_days: float) -> None:
    """Remove finished requests, and ``rejected/`` entries, older than *retain_days*."""
    sdir = server_dir(workspace_root)
    cutoff = time.time() - retain_days * 86400
    root = sdir / "requests"
    for directory in root.iterdir() if root.is_dir() else []:
        try:
            if (directory / "result.json").stat().st_mtime < cutoff:
                shutil.rmtree(directory, ignore_errors=True)
        except OSError:
            continue  # unfinished (no result yet)
    rejected = sdir / "rejected"
    for path in rejected.iterdir() if rejected.is_dir() else []:
        try:
            if path.lstat().st_mtime < cutoff:
                path.unlink()
        except OSError:
            continue


def open_envelope(path: Path) -> int:
    """Open the inbox file *path* for reading; raise :class:`Refused` if it may not be read.

    The file is opened without following a symbolic link and without blocking (a FIFO
    with no writer), then checked through the descriptor: one regular file, one link, at
    most :data:`MAX_ENVELOPE_BYTES`.  Raises ``FileNotFoundError`` if it is gone.
    """
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise Refused("a symbolic link: the request must be a regular file") from None
        if exc.errno == errno.ENOENT:
            raise FileNotFoundError(path) from None
        raise Refused(f"cannot be opened: {exc.strerror}") from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise Refused("not a regular file")
        if st.st_nlink != 1:
            raise Refused(f"has {st.st_nlink} links: the request must be a file of its own")
        if st.st_size > MAX_ENVELOPE_BYTES:
            raise Refused(f"{st.st_size} bytes: an envelope is at most {MAX_ENVELOPE_BYTES}")
    except BaseException:
        os.close(fd)
        raise
    return fd


def read_envelope(fd: int) -> bytes:
    """The envelope open on *fd*; :class:`Refused` if it grew past :data:`MAX_ENVELOPE_BYTES`."""
    os.lseek(fd, 0, os.SEEK_SET)
    chunks: list[bytes] = []
    size = 0
    while chunk := os.read(fd, 65536):
        size += len(chunk)
        if size > MAX_ENVELOPE_BYTES:
            raise Refused(f"more than {MAX_ENVELOPE_BYTES} bytes")
        chunks.append(chunk)
    return b"".join(chunks)


def _accept_claimed(
    workspace_root: Path,
    claimed: Path,
    body: bytes,
    principal: Principal,
    reads: ReadLane | None,
    registry: EndpointRegistry | None = None,
    stop_server: Callable[[], None] | None = None,
) -> None:
    sdir = server_dir(workspace_root)
    request_id = claimed.name.removesuffix(".json")
    try:
        result = accept(
            request_id,
            body,
            principal=principal,
            workspace_root=workspace_root,
            registry=registry,
            reads=reads,
            stop_server=stop_server,
        )
    except Unclaimed as exc:
        _reject(sdir, claimed, str(exc), status_code=exc.status_code)
        return
    claimed.unlink(missing_ok=True)
    if result is None:
        logger.info(f"[bold]Queued[/] request {request_id} from {principal.name}")


def _reject(sdir: Path, file: Path, reason: str, *, status_code: int = 400) -> None:
    """Move *file* to ``rejected/`` and write why next to it (``CODE reason``)."""
    logger.warning(f"Rejected {file.name}: {status_code} {reason}")
    rejected = sdir / "rejected"
    try:
        os.replace(file, rejected / file.name)
    except FileNotFoundError:
        return
    # Replaced, never written through: a planted symbolic link is not followed.
    reason_file = rejected / f"{file.name}.reason"
    atomic_write(reason_file, f"{status_code} {reason}\n")
    os.chmod(reason_file, 0o640)  # a caller admitted to rejected/ reads it (shared mode)


def _principal(fd: int) -> Principal:
    """The principal owning the file open on *fd* (the kernel vouches for its uid)."""
    return peer_principal(os.fstat(fd).st_uid)
