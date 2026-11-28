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
any of these reasons, or whose name is not a valid id, or whose id is taken, moves to
``rejected/<name>`` with ``rejected/<name>.reason`` next to it.
"""

import errno
import os
import pwd
import shutil
import stat
import time
from pathlib import Path

from _canary.util import logging
from _canary.util.filesystem import atomic_write

from ...api import requests
from ...api.dispatch import REQUEST_ID
from ...api.dispatch import EndpointRegistry
from ...api.dispatch import ReadLane
from ...api.dispatch import accept
from ...api.requests import server_dir

logger = logging.get_logger(__name__)

#: Mode of the directories callers write to (``inbox/``) or read (``rejected/``).
SHARED_MODE = 0o775
#: The largest envelope the server reads; a larger file is rejected unread.
MAX_ENVELOPE_BYTES = 1 << 20


class Refused(Exception):
    """An inbox file the server will not read (see the module's docstring)."""


def make_dirs(workspace_root: Path) -> None:
    """Create ``inbox/``, ``rejected/`` and ``accepting/``."""
    sdir = server_dir(workspace_root)
    for name in ("inbox", "rejected"):
        (sdir / name).mkdir(parents=True, exist_ok=True)
        os.chmod(sdir / name, SHARED_MODE)  # mkdir's mode is masked by the umask
    (sdir / "accepting").mkdir(exist_ok=True)


def accept_inbox(
    workspace_root: Path, reads: ReadLane | None = None, registry: EndpointRegistry | None = None
) -> int:
    """Accept every ``inbox/*.json``, oldest first; return how many were taken."""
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
        take(workspace_root, inbox / name, reads, registry)
    return len(found)


def take(
    workspace_root: Path,
    file: Path,
    reads: ReadLane | None = None,
    registry: EndpointRegistry | None = None,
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
        user = _owner(fd)
    finally:
        os.close(fd)
    _accept_claimed(workspace_root, claimed, body, user, reads, registry)


def recover(
    workspace_root: Path, reads: ReadLane | None = None, registry: EndpointRegistry | None = None
) -> None:
    """Settle files a dead server left in ``accepting/``.

    If the request's directory exists, ``accept`` had claimed it, so the file is a
    leftover and is deleted.  Otherwise it never got that far and is accepted now.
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
            user = _owner(fd)
        except Refused as exc:
            _reject(server_dir(workspace_root), claimed, str(exc))
            continue
        finally:
            os.close(fd)
        _accept_claimed(workspace_root, claimed, body, user, reads, registry)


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
    user: str,
    reads: ReadLane | None,
    registry: EndpointRegistry | None = None,
) -> None:
    sdir = server_dir(workspace_root)
    request_id = claimed.name.removesuffix(".json")
    result = accept(
        request_id, body, user=user, workspace_root=workspace_root, registry=registry, reads=reads
    )
    if result is not None and result.status_code == 409:
        _reject(sdir, claimed, result.error or "duplicate id")
        return
    claimed.unlink(missing_ok=True)
    if result is None:
        logger.info(f"[bold]Queued[/] request {request_id} from {user}")


def _reject(sdir: Path, file: Path, reason: str) -> None:
    logger.warning(f"Rejected {file.name}: {reason}")
    rejected = sdir / "rejected"
    try:
        os.replace(file, rejected / file.name)
    except FileNotFoundError:
        return
    # Replaced, never written through: a planted symbolic link is not followed.
    atomic_write(rejected / f"{file.name}.reason", reason + "\n")


def _owner(fd: int) -> str:
    """The name of the user owning the file open on *fd* (its uid if it has no name)."""
    uid = os.fstat(fd).st_uid
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return str(uid)
