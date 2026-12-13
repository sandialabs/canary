# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Append-only journal segments: one JSON record per line, one writer per file.

A journal is a directory whose ``live/`` subdirectory holds segment files named
``<host>~<pid>~<start_ns>.jsonl``.  Each process writes only to a segment it created with
``O_EXCL`` and never reopens one, so lines from different writers never interleave and a
segment needs no locking.  Readers keep a byte offset per segment and read only complete
lines: a final line without its newline is either still being written or was torn by a
crash, and is never returned.
"""

import json
import os
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

#: Version of the record envelope.  Readers skip records with any other ``v``.
RECORD_VERSION = 1

SEGMENT_SUFFIX = ".jsonl"


def new_record_id() -> str:
    return uuid.uuid4().hex


def dumps(obj: Any) -> str:
    """The canonical JSON text of *obj*: equal values give equal text."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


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
        "id": id or new_record_id(),
        "kind": kind,
        "t": time.time() if t is None else float(t),
        **fields,
        "payload": payload,
    }


class JournalWriter:
    """Appends records to this process's segment of the journal at *directory*.

    The segment is created on the first append.  A forked child that inherits the writer
    starts its own segment on its first append, since two processes must never share one.
    """

    def __init__(self, directory: str | os.PathLike, *, fsync_every: int = 10) -> None:
        self.directory = Path(directory)
        self.fsync_every = fsync_every
        self._fd: int | None = None
        self._pid: int | None = None
        self._unsynced = 0
        self.segment: Path | None = None

    @property
    def writer_id(self) -> str:
        self._ensure_open()
        assert self.segment is not None
        return self.segment.name[: -len(SEGMENT_SUFFIX)]

    def append(self, record: dict[str, Any], *, sync: bool = False) -> None:
        """Append *record* as one line; with *sync*, fsync before returning."""
        fd = self._ensure_open()
        record = {**record, "w": self.writer_id}
        data = (dumps(record) + "\n").encode("utf-8")
        view = memoryview(data)
        while view:
            # A short write is possible only on errors such as a full disk; the rest of
            # the line still follows it, since no other process writes this file.
            view = view[os.write(fd, view) :]
        self._unsynced += 1
        if sync or self._unsynced >= self.fsync_every:
            self.sync()

    def sync(self) -> None:
        if self._fd is not None and self._pid == os.getpid() and self._unsynced:
            os.fsync(self._fd)
            self._unsynced = 0

    def close(self) -> None:
        if self._fd is None:
            return
        if self._pid == os.getpid():
            self.sync()
            os.close(self._fd)
        self._fd = None
        self._pid = None
        self.segment = None

    def __enter__(self) -> "JournalWriter":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _ensure_open(self) -> int:
        pid = os.getpid()
        if self._fd is not None and self._pid == pid:
            return self._fd
        # The descriptor of a parent process is left open: closing it here would not
        # affect the parent, and the child must not write through it.
        live = self.directory / "live"
        live.mkdir(parents=True, exist_ok=True)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_APPEND | getattr(os, "O_CLOEXEC", 0)
        while True:
            path = live / f"{os.uname().nodename}~{pid}~{time.time_ns()}{SEGMENT_SUFFIX}"
            try:
                self._fd = os.open(path, flags, 0o644)
                break
            except FileExistsError:
                continue
        self._pid = pid
        self._unsynced = 0
        self.segment = path
        return self._fd


def segments(directory: str | os.PathLike) -> list[Path]:
    """The live segments of the journal at *directory*, sorted by name."""
    live = Path(directory) / "live"
    try:
        entries = list(os.scandir(live))
    except FileNotFoundError:
        return []
    return sorted(Path(e.path) for e in entries if e.name.endswith(SEGMENT_SUFFIX) and e.is_file())


class SegmentChunk:
    """The complete lines of a segment past an offset, parsed."""

    def __init__(self, records: list[dict[str, Any]], end: int, invalid: list[str]) -> None:
        self.records = records
        #: Offset just past the last complete line, the next read's starting point.
        self.end = end
        #: Complete lines that are not a JSON object.
        self.invalid = invalid


def read_segment(path: str | os.PathLike, offset: int = 0) -> SegmentChunk:
    with open(path, "rb") as fh:
        fh.seek(offset)
        data = fh.read()
    last = data.rfind(b"\n")
    if last < 0:
        return SegmentChunk([], offset, [])
    records: list[dict[str, Any]] = []
    invalid: list[str] = []
    for line in data[: last + 1].splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError:
            invalid.append(line.decode("utf-8", errors="replace"))
            continue
        if isinstance(record, dict):
            records.append(record)
        else:
            invalid.append(line.decode("utf-8", errors="replace"))
    return SegmentChunk(records, offset + last + 1, invalid)


def iter_records(directory: str | os.PathLike) -> Iterator[dict[str, Any]]:
    """Every complete record of the journal at *directory*."""
    for path in segments(directory):
        yield from read_segment(path).records
