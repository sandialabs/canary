# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Append-only journal files: one JSON record per line, one writer per file.

A journal is a directory laid out by state::

    <journal>/inflight/<session>/<host>~<pid>~<start_ns>.jsonl           a process is writing it
    <journal>/completed/<month>/<session>~<host>~<pid>~<start_ns>.jsonl  never written again
    <journal>/completed/<month>/<session>~pack-<sha256>.jsonl            completed files merged

so ``inflight/`` lists the sessions being written now.  ``completed/`` is flat within a
month (:func:`shard`, the first seven characters of a session named by when it started),
so that a reader lists one directory per month rather than one per session, and passes a
month whose directory has not changed without listing it.  Each process writes only to
files it created with ``O_EXCL`` and never reopens one, so lines from different writers
never interleave and a file needs no locking.  A writer moves its file to ``completed/``
when it closes, unless told to leave it; a reader keys what it has read by session and writer name
(:func:`key`), which the move keeps.  Readers keep a byte offset per file and read only complete lines: a final line
without its newline is either still being written or was torn by a crash, and is never
returned.

A process that one job runs, its test or a tool the test starts, names its files with the
job's tag (``<host>~<pid>~<start_ns>~<tag>.jsonl``) and leaves them in ``inflight/`` when it
closes: the job's runner reads them there when the job ends, which is cheap because
``inflight/`` holds only what is being written (:func:`job_files`).  The runner leaves its own
too, and the session's canary moves them all when it has exited.
"""

import dataclasses
import functools
import hashlib
import json
import os
import re
import time
import uuid
from collections.abc import Callable
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from typing import NamedTuple
from typing import TypeGuard

from . import logging
from .filesystem import gethost
from .procutil import pid_exists

logger = logging.get_logger(__name__)

#: Version of the record envelope.  Readers skip records with any other ``v`` that
#: :data:`RECORD_UPGRADES` does not bring to this one.
RECORD_VERSION = 1
#: For each earlier version, the function that turns a record of it into one of the next.
#: The journal itself is never rewritten: records are upgraded each time they are read.
RECORD_UPGRADES: dict[int, Callable[[dict[str, Any]], dict[str, Any]]] = {}

SUFFIX = ".jsonl"
INFLIGHT = "inflight"
COMPLETED = "completed"
PACK_PREFIX = "pack-"
#: Separates a session from the writer in the name of a completed file.
SEP = "~"


_SURROGATES = re.compile("[\ud800-\udfff]")


def dumps(obj: Any) -> str:
    """The canonical JSON text of *obj*: equal values give equal text.  A character that
    UTF-8 cannot encode, from a file name or output in another encoding, becomes U+FFFD."""
    text = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        text = _SURROGATES.sub("\ufffd", text)
    return text


def make_record(
    kind: str,
    payload: dict[str, Any],
    *,
    id: str | None = None,
    t: float | None = None,
    **fields: Any,
) -> dict[str, Any]:
    """A record envelope.  ``w`` (the writer) is filled in by :meth:`JournalWriter.append`."""
    return {
        "v": RECORD_VERSION,
        "id": id or uuid.uuid4().hex,
        "kind": kind,
        "t": time.time() if t is None else float(t),
        **fields,
        "payload": payload,
    }


#: Separates the time an operation started from its command in the operation's shard name
#: (``2026-12-14T10-00-00.123456@run``); a session's name, a time, never holds it.
OP_SEP = "@"


def is_operation(name: str) -> bool:
    """Whether the shard *name* is an operation's rather than a session's."""
    return OP_SEP in name


def valid_session(name: Any) -> TypeGuard[str]:
    """Whether *name* can name a session's directory and prefix a completed file's name."""
    return (
        isinstance(name, str)
        and bool(name)
        and "/" not in name
        and SEP not in name
        and name[0] != "."
    )


def shard(session: str) -> str:
    """The directory of ``completed/`` that holds *session*'s files: the month of a session
    named by when it started (``2026-12``)."""
    return session[:7]


def completed_dir(directory: str | os.PathLike, session: str) -> Path:
    return Path(directory) / COMPLETED / shard(session)


def completed_name(session: str, name: str) -> str:
    """The name in ``completed/`` of *session*'s file *name*."""
    return f"{session}{SEP}{name}"


def pack_name(session: str, sha: str) -> str:
    """The name in ``completed/`` of *session*'s pack whose content has the sha256 *sha*."""
    return completed_name(session, f"{PACK_PREFIX}{sha}{SUFFIX}")


def pack_sha(path: Path) -> str | None:
    """The sha256 the name of the pack at *path* gives its content, or ``None`` if *path*
    is not a pack."""
    name = path.name.partition(SEP)[2]
    if not name.startswith(PACK_PREFIX):
        return None
    return name[len(PACK_PREFIX) : -len(SUFFIX)]


def key(state: str, path: Path) -> str:
    """The name a reader keys the file at *path* by, the same in either state:
    ``<session>/<writer name>``."""
    if state == INFLIGHT:
        return f"{path.parent.name}/{path.name}"
    session, _, name = path.name.partition(SEP)
    return f"{session}/{name}"


class Span(NamedTuple):
    """Where a write put its records: bytes ``start`` to ``end`` of the file at ``path``,
    which hold ``data``."""

    path: Path
    start: int
    end: int
    data: bytes = b""


@dataclasses.dataclass
class _Open:
    fd: int
    path: Path
    unsynced: int = 0


class JournalWriter:
    """Appends records to this process's files in the journal at *directory*, one file per
    session, each created on the first record of its session.

    A forked child that inherits the writer starts its own files and leaves its parent's
    alone, since two processes must never write one file.
    """

    def __init__(
        self,
        directory: str | os.PathLike,
        *,
        fsync_every: int = 10,
        tag: str | None = None,
        leave: bool | str = False,
    ) -> None:
        """With *tag*, files are named with it; with *leave*, they stay in ``inflight/``
        when closed, for another process to move: all, or those of the session it names."""
        if tag is not None and not (tag.isalnum() and tag.isascii()):
            raise ValueError(f"a journal tag must be letters and digits, not {tag!r}")
        self.directory = Path(directory)
        self.fsync_every = fsync_every
        self.tag = tag
        self.leave = leave
        self._files: dict[str, _Open] = {}
        self._pid = os.getpid()

    def path(self, session: str) -> Path | None:
        """The file this process is writing for *session*, if it has one."""
        self._forget_if_forked()
        entry = self._files.get(session)
        return entry.path if entry else None

    def append(self, record: dict[str, Any], *, sync: bool = False) -> None:
        """Append *record* to the file of its session, or of its operation (an ``op``
        record); with *sync*, fsync before returning."""
        session = record.get("session") or record.get("op")
        if not valid_session(session):
            raise ValueError(f"a journal record needs a session or an op, not {session!r}")
        entry = self._open(session)
        record = {**record, "w": entry.path.name[: -len(SUFFIX)]}
        self._write(entry, (dumps(record) + "\n").encode("utf-8"), 1, sync)

    def extend(self, records: list[dict[str, Any]], *, sync: bool = True) -> list[Span]:
        """Append *records*, with one ``write()`` per file: a write is a round trip to the
        server on a network filesystem, and tens of thousands of them took seconds.
        Returns where each file's records went, in the order of their first record."""
        lines: dict[str, list[str]] = {}
        for record in records:
            session = record.get("session") or record.get("op")
            if not valid_session(session):
                raise ValueError(f"a journal record needs a session or an op, not {session!r}")
            writer = self._open(session).path.name[: -len(SUFFIX)]
            lines.setdefault(session, []).append(dumps({**record, "w": writer}))
        spans = []
        for session, text in lines.items():
            entry = self._files[session]
            data = ("\n".join(text) + "\n").encode("utf-8")
            start = os.lseek(entry.fd, 0, os.SEEK_END)
            self._write(entry, data, len(text), sync)
            spans.append(Span(entry.path, start, start + len(data), data))
        return spans

    def _write(self, entry: _Open, data: bytes, count: int, sync: bool) -> None:
        view = memoryview(data)
        while view:
            # A short write is possible only on errors such as a full disk; the rest of
            # the line still follows it, since no other process writes this file.
            view = view[os.write(entry.fd, view) :]
        entry.unsynced += count
        if sync or entry.unsynced >= self.fsync_every:
            os.fsync(entry.fd)
            entry.unsynced = 0

    def sync(self) -> None:
        self._forget_if_forked()
        for entry in self._files.values():
            if entry.unsynced:
                os.fsync(entry.fd)
                entry.unsynced = 0

    def close(self, session: str | None = None, *, keep: str | None = None) -> None:
        """Close this process's files, or its file of *session*, or all but its file of
        *keep*, and move them to ``completed/``.  A file that cannot be moved is logged and
        left in ``inflight/``, where readers still find it."""
        self._forget_if_forked()
        if session is None:
            files = {name: entry for name, entry in self._files.items() if name != keep}
            self._files = {name: entry for name, entry in self._files.items() if name == keep}
        else:
            files = {session: entry} if (entry := self._files.pop(session, None)) else {}
        for session, entry in files.items():
            try:
                try:
                    if entry.unsynced:
                        os.fsync(entry.fd)
                finally:
                    os.close(entry.fd)
                if self.leave not in (True, session):
                    _move_to_completed(self.directory, session, entry.path.name)
            except Exception:
                logger.warning("Failed to close journal file %s", entry.path, exc_info=True)

    def __enter__(self) -> "JournalWriter":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _forget_if_forked(self) -> None:
        if self._pid != os.getpid():
            # The parent's descriptors stay open: closing them here would not affect the
            # parent, and the child must neither write through them nor move their files.
            self._files = {}
            self._pid = os.getpid()

    def _open(self, session: str) -> _Open:
        self._forget_if_forked()
        if entry := self._files.get(session):
            return entry
        inflight = self.directory / INFLIGHT / session
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_APPEND | getattr(os, "O_CLOEXEC", 0)
        while True:
            tag = f"~{self.tag}" if self.tag else ""
            path = inflight / f"{host_id()}~{self._pid}~{time.time_ns()}{tag}{SUFFIX}"
            try:
                fd = os.open(path, flags, 0o644)
                break
            except FileExistsError:
                continue
            except FileNotFoundError:
                # Not made yet, or removed when emptied by another process: make it again.
                inflight.mkdir(parents=True, exist_ok=True)
        entry = self._files[session] = _Open(fd, path)
        return entry


def _move_to_completed(directory: Path, session: str, name: str) -> None:
    completed = completed_dir(directory, session)
    completed.mkdir(parents=True, exist_ok=True)
    os.replace(directory / INFLIGHT / session / name, completed / completed_name(session, name))
    try:
        (directory / INFLIGHT / session).rmdir()
    except OSError:
        pass  # another file of the session is still being written


def job_files(directory: str | os.PathLike, session: str, tag: str) -> list[Path]:
    """The files in ``inflight/`` of *session* that the processes of the job *tag* wrote."""
    end = f"~{tag}{SUFFIX}"
    return [path for path in files(directory, INFLIGHT, session) if path.name.endswith(end)]


def complete(directory: str | os.PathLike, session: str, paths: list[Path]) -> None:
    """Move *paths*, files of *session* whose writers have exited, to ``completed/``."""
    for path in paths:
        try:
            _move_to_completed(Path(directory), session, path.name)
        except FileNotFoundError:
            pass  # moved by another process


def sessions(directory: str | os.PathLike, state: str) -> list[str]:
    """The sessions with files in ``inflight`` or ``completed`` of the journal."""
    if state == INFLIGHT:
        return sorted(name for name in listdir(Path(directory) / INFLIGHT) if valid_session(name))
    found = {
        path.name.partition(SEP)[0]
        for month in listdir(Path(directory) / COMPLETED)
        for path in files_in(Path(directory) / COMPLETED / month)
    }
    return sorted(s for s in found if valid_session(s))


def files(directory: str | os.PathLike, state: str, session: str) -> list[Path]:
    """The journal files of *session* in ``inflight`` or ``completed``, by name."""
    if state == INFLIGHT:
        return files_in(Path(directory) / INFLIGHT / session)
    folder = completed_dir(directory, session)
    return _session_files(folder, listdir(folder), session)


def _session_files(folder: Path, names: list[str], session: str) -> list[Path]:
    prefix = completed_name(session, "")
    return [
        folder / n for n in sorted(n for n in names if n.startswith(prefix) and n.endswith(SUFFIX))
    ]


def listdir(folder: Path) -> list[str]:
    """The names in *folder*, none if it does not exist."""
    try:
        return os.listdir(folder)
    except (FileNotFoundError, NotADirectoryError):
        return []


def files_in(folder: Path) -> list[Path]:
    """The journal files in *folder*, by name."""
    return [folder / n for n in sorted(listdir(folder)) if n.endswith(SUFFIX) and n[0] != "."]


class Chunk(NamedTuple):
    """The complete lines of a file past an offset: the records, the offset just past the
    last complete line, and the complete lines that are not a JSON object."""

    records: list[dict[str, Any]]
    end: int
    invalid: list[str]


def read_segment(path: str | os.PathLike, offset: int = 0) -> Chunk:
    with open(path, "rb") as fh:
        fh.seek(offset)
        return parse_segment(fh.read(), offset)


def parse_segment(data: bytes, offset: int = 0) -> Chunk:
    """The :class:`Chunk` of *data*, the bytes of a file from *offset*."""
    last = data.rfind(b"\n")
    if last < 0:
        return Chunk([], offset, [])
    records: list[dict[str, Any]] = []
    invalid: list[str] = []
    for line in data[: last + 1].splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError:
            record = None
        if isinstance(record, dict):
            while RECORD_UPGRADES and record.get("v") in RECORD_UPGRADES:
                record = RECORD_UPGRADES[record["v"]](record)
            records.append(record)
        else:
            invalid.append(line.decode("utf-8", errors="replace"))
    return Chunk(records, offset + last + 1, invalid)


def segments(directory: str | os.PathLike) -> list[Path]:
    """Every journal file under *directory*, inflight and completed."""
    return sorted(
        path
        for state in (INFLIGHT, COMPLETED)
        for session in sessions(directory, state)
        for path in files(directory, state, session)
    )


def session_records(directory: str | os.PathLike, session: str) -> Iterator[dict[str, Any]]:
    """Every complete record of *session*, inflight and completed."""
    for state in (INFLIGHT, COMPLETED):
        for path in files(directory, state, session):
            yield from read_segment(path).records


def iter_records(directory: str | os.PathLike) -> Iterator[dict[str, Any]]:
    """Every complete record of the journal at *directory*."""
    for path in segments(directory):
        yield from read_segment(path).records


@functools.cache
def host_id() -> str:
    """This host's name, with its pid namespace where it has one: a pid names a process
    only within both, and containers may share a host name but not a pid namespace."""
    try:
        return f"{gethost()}+{os.stat('/proc/self/ns/pid').st_ino}"
    except OSError:
        return gethost()


def writer_gone(name: str, *, other_hosts: bool = False) -> bool:
    """Whether the process that named a file *name* (``<host>~<pid>~...``) has exited, as
    far as this process can tell, or is on another host and *other_hosts* says it has."""
    try:
        host, pid, _ = name.split("~", 2)
        if host != host_id():
            return other_hosts
        return not pid_exists(int(pid))
    except (OSError, ValueError):
        return False


def complete_inflight(directory: Path, session: str, *, other_hosts: bool = False) -> list[str]:
    """Move the files of *session* left in ``inflight/`` by writers that have exited.

    Only a writer on this host can be seen to have exited.  A file of another host is left
    for its writer to move, and is read where it is until then, unless *other_hosts* says
    its writer has exited (the scheduler reported the allocation it ran in ended).
    """
    moved = []
    for path in files(directory, INFLIGHT, session):
        if not writer_gone(path.name, other_hosts=other_hosts):
            continue
        try:
            _move_to_completed(directory, session, path.name)
        except FileNotFoundError:
            continue
        moved.append(path.name)
    return moved


class Pack(NamedTuple):
    name: str
    size: int
    #: The files merged into the pack, now removed, and how many of their bytes it holds.
    merged: dict[str, int]


def pack(directory: Path, session: str) -> Pack | None:
    """Merge the completed files of *session*, an earlier pack among them, into one pack.

    Records repeated across the files (the same id) are kept once.  The pack is written
    under a temporary name, synced and renamed before any merged file is removed, so a crash
    leaves either the files or the pack and files with the same records.
    """
    completed = completed_dir(directory, session)
    names = listdir(completed)
    paths = _session_files(completed, names, session)
    if not paths or (
        len(paths) == 1 and paths[0].name.startswith(completed_name(session, PACK_PREFIX))
    ):
        return None
    tmp_prefix = f".tmp-{completed_name(session, '')}"
    for stale in names:
        if stale.startswith(tmp_prefix) and writer_gone(stale[len(tmp_prefix) :]):
            (completed / stale).unlink(missing_ok=True)  # left by a pack that was killed
    seen: set[str] = set()
    merged: dict[str, int] = {}
    sha = hashlib.sha256()
    size = 0
    tmp = completed / f"{tmp_prefix}{host_id()}~{os.getpid()}~{time.time_ns()}{SUFFIX}"
    try:
        with open(tmp, "wb") as out:
            for path in paths:
                merged[path.name] = 0
                with open(path, "rb") as fh:
                    for line in fh:
                        if not line.endswith(b"\n"):
                            break
                        merged[path.name] += len(line)
                        try:
                            rid = json.loads(line).get("id")
                        except (ValueError, AttributeError):
                            rid = None
                        if rid is not None:
                            if rid in seen:
                                continue
                            seen.add(rid)
                        out.write(line)
                        sha.update(line)
                        size += len(line)
            out.flush()
            os.fsync(out.fileno())
        name = pack_name(session, sha.hexdigest())
        os.replace(tmp, completed / name)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    for path in paths:
        if path.name != name:
            path.unlink(missing_ok=True)
    return Pack(name=name, size=size, merged=merged)
