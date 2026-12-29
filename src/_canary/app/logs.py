# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""What canary logged for a session (``canary log SESSION``).

Each session keeps its own log: canary writes every record of the run, its job processes'
included, to ``canary-events.log`` in the session's directory while it runs the session.

A session written by an older canary has none.  For one a batch launched, the batch's own
canary wrote ``canary-events.log`` in the batch's directory: that file is the log.  For any
other, the records are read from the workspace log, ``canary.0.log``, which all runs share:
those written from the start of the operation that made the session to the session's end.
The job processes write there under their own process ids, so the records cannot be told
apart by process: an operation that ran at the same time is named in
:attr:`SessionLog.overlapping`.
"""

import datetime
import io
import json
from collections import deque
from collections.abc import Iterable
from collections.abc import Iterator
from dataclasses import dataclass
from dataclasses import field
from pathlib import Path
from typing import Any

from ..core.job import EVENTS_FILE
from ..util.filesystem import tail_start
from ..util.time import parse_isotime
from ..workspace.session import LOG_FILE
from ..workspace.workspace import Workspace
from .scope import resolve_session

WORKSPACE_LOG = "canary.0.log"


@dataclass
class SessionLog:
    """The log records of one session: read them with :meth:`records`."""

    session: str
    path: Path
    #: Records outside [start, end] (local time) are another run's; ``None``: no bound.
    start: datetime.datetime | None = None
    end: datetime.datetime | None = None
    #: Operations, by ``op``, that ran while the session did and log to the same file.
    overlapping: list[str] = field(default_factory=list)

    def records(self) -> Iterator[dict[str, Any]]:
        """The session's records in the order they were written, read a line at a time."""
        with open(self.path, encoding="utf-8", errors="replace") as fh:
            yield from self._parse(fh)

    def tail(self, n: int) -> tuple[list[dict[str, Any]], bool]:
        """The last *n* records, and whether there were earlier ones.  A log of the session
        alone is read back from its end; one shared with other runs is read whole."""
        if self.start is not None or self.end is not None:
            kept: deque[dict[str, Any]] = deque(maxlen=max(n, 0))
            seen = 0
            for record in self.records():
                kept.append(record)
                seen += 1
            return list(kept), seen > len(kept)
        lines = max(n, 0)
        with open(self.path, "rb") as fh:
            while True:
                # A blank line or one cut short is no record: read further back for n.
                start = tail_start(fh, lines)
                fh.seek(start)
                text = fh.read().decode("utf-8", errors="replace")
                records = list(self._parse(io.StringIO(text)))
                if len(records) >= n or start == 0:
                    kept = records[-n:] if n > 0 else []
                    return kept, start > 0 or len(records) > len(kept)
                lines *= 2

    def _parse(self, fh: Iterable[str]) -> Iterator[dict[str, Any]]:
        """The records of *fh*'s lines that are this session's."""
        for line in fh:
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue  # a line cut short by a canary that was killed mid-write
            if self.start is None and self.end is None:
                yield record
                continue
            when = record_time(record)
            if when is None:
                continue
            if self.start is not None and when < self.start:
                continue
            if self.end is not None and when > self.end:
                continue
            yield record


def session_log(session: str, workspace: Workspace | None = None) -> SessionLog:
    """The log of *session* (a name, unique prefix, or ``LATEST``): see the module docs.

    Raises:
        ValueError: If no session matches, or its log file does not exist.
    """
    workspace = workspace or Workspace.load()
    name = resolve_session(workspace, session)
    info = next((s for s in workspace.db.get_sessions() if s["name"] == name), None)
    if info is None:
        raise ValueError(f"{session!r}: no such session in {workspace.root}")
    if (own := workspace.sessions_dir / name / LOG_FILE).exists():
        return SessionLog(name, own)
    if parent := info["parent"]:
        batch = workspace.find(job=parent["job"])
        path = batch.workspace.joinpath(EVENTS_FILE)
        if not path.exists():
            raise ValueError(f"{name}: its batch {batch.display_name()} left no {EVENTS_FILE}")
        return SessionLog(name, path)
    path = workspace.logs_dir / WORKSPACE_LOG
    if not path.exists():
        raise ValueError(f"{name}: no {WORKSPACE_LOG} in {workspace.logs_dir}")
    started = info["started_on"]
    if info["op"] and (ops := workspace.db.get_operations(info["op"])):
        started = ops[0].get("started_on") or started
    start = parse_time(started)
    if start is not None:
        start = start.replace(microsecond=start.microsecond // 1000 * 1000)  # records: ms
    end = parse_time(info["finished_on"])
    overlapping = [
        op["op"]
        for op in workspace.db.get_operations()
        if op["op"] != info["op"] and op.get("command") == "run" and overlaps(op, start, end)
    ]
    return SessionLog(name, path, start=start, end=end, overlapping=overlapping)


def format_record(record: dict[str, Any]) -> str:
    """*record* as text: ``[time] LEVEL: message``, then its traceback if it has one."""
    at = record_time(record)
    shown = at.replace(tzinfo=None).isoformat(" ", "milliseconds") if at else "?"
    text = f"[{shown}] {record.get('level', '?')}: {record.get('message', '')}"
    return f"{text}\n{record['exception']}" if "exception" in record else text


def record_time(record: dict[str, Any]) -> datetime.datetime | None:
    """When *record* was written.  Logs from before 27.1 have a comma before the milliseconds."""
    try:
        return parse_isotime(record["time"].replace(",", "."))
    except (KeyError, TypeError, ValueError):
        return None


def parse_time(value: str | None) -> datetime.datetime | None:
    try:
        return parse_isotime(value) if value else None
    except ValueError:
        return None


def overlaps(
    op: dict[str, Any], start: datetime.datetime | None, end: datetime.datetime | None
) -> bool:
    """Whether the operation *op* ran at some time in [*start*, *end*]."""
    op_start = parse_time(op.get("started_on"))
    op_end = parse_time(op.get("finished_on"))
    if op_start is None:
        return False
    if end is not None and op_start > end:
        return False
    if start is not None and op_end is not None and op_end < start:
        return False
    return True


def read_tail(path: Path, tail: int | None) -> tuple[str, bool]:
    """The text of *path*, or its last *tail* lines (found from the end of the file: a log
    may be gigabytes), and whether earlier lines were left out."""
    with open(path, "rb") as fh:
        start = tail_start(fh, tail) if tail is not None else 0
        fh.seek(start)
        return fh.read().decode("utf-8", errors="replace"), start > 0


def output_entry(id: str, name: str, path: Path, tail: int | None) -> dict[str, Any]:
    """A job's output as ``canary log JOB --json`` prints it: ``id``, ``name``, ``file``
    (its path), ``text`` (all of it, or its last *tail* lines) and ``omitted`` (whether
    *tail* left lines out)."""
    text, omitted = read_tail(path, tail)
    return {"id": id, "name": name, "file": str(path), "text": text, "omitted": omitted}
