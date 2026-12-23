# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Find tracebacks and known error lines in a job's log files."""

from __future__ import annotations

import io
import re
from collections.abc import Iterable
from collections.abc import Iterator
from pathlib import Path
from typing import IO
from typing import Any
from typing import BinaryIO

_TRACEBACK_START_RE = re.compile(r"^Traceback \(most recent call last\):\s*$", re.MULTILINE)
_FRAME_RE = re.compile(
    r'^  File "(?P<file>.+?)", line (?P<line>\d+), in (?P<function>[^\n]+)\n(?:    .*\n)?',
    re.MULTILINE,
)
_EXCEPTION_LINE_RE = re.compile(
    r"^(?P<type>[\w.]+(?:Error|Exception)|(?:[\w.]+\.)?Test(?:Failed|Diffed|Skipped|TimedOut)"
    r"|SystemExit|KeyboardInterrupt)(?::\s*(?P<message>.*))?$"
)
_COMMAND_NOT_FOUND_RE = re.compile(r"(?P<message>/(?:bin/)?sh:\s+.+?: command not found)")
_SEGFAULT_RE = re.compile(r"(?P<message>Segmentation fault(?: \([^\)]*\))?)")
_MPI_ABORT_RE = re.compile(r"(?P<message>(?:MPI_ABORT|mpirun noticed that process rank).*)")
_EXODIFF_RE = re.compile(
    r"(?P<message>(?:exodiff: Files are different|Error: exodiff found that .*|vdiff found .*failed))"
)
#: The known errors other than a traceback, the most telling first.
_ERRORS = (
    (_COMMAND_NOT_FOUND_RE, "CommandError"),
    (_SEGFAULT_RE, "SignalError"),
    (_MPI_ABORT_RE, "MPIAbort"),
    (_EXODIFF_RE, "DiffError"),
)
_SECONDARY_TRACEBACK_MARKERS = (
    "During handling of the above exception",
    "The above exception was the direct cause of the following exception",
)
_DEFAULT_LOG_CANDIDATES = ("execute.log", "canary-out.txt")
_ERROR_LINE_RE = re.compile(r"^.*?\b(?:ERROR|error):\s*\S.*$", re.MULTILINE)
_REASON_LIMIT = 200
_TAIL_BYTES = 256 * 1024
_CHUNK_CHARS = 8 * 1024 * 1024
#: A traceback that starts this near the end of a chunk is left to the next one.
_CARRY_CHARS = 256 * 1024


def job_log_candidates(job: Any) -> list[str]:
    names: list[str] = []
    for candidate in (getattr(job, "stdout", None), *list(_DEFAULT_LOG_CANDIDATES)):
        if candidate and candidate not in names:
            names.append(str(candidate))
    return names


def scan_log_text(text: str) -> dict[str, Any] | None:
    """The primary traceback, else the first known error line, of log *text*; raw, not normalized.

    Returns ``signature``, ``exception_type``, ``frames``, ``secondary_errors`` and
    ``log_line``, or None when the log holds neither.
    """
    return _scan([(text, 0)])


def scan_log_file(path: Path, start: int = 0) -> dict[str, Any] | None:
    """What :func:`scan_log_text` finds in the log at *path*, read a chunk at a time: a log may
    be larger than memory.  With *start*, only what follows that many bytes is scanned, and
    ``log_line`` still counts from the top of the file."""
    with path.open("rb") as raw:
        before = sum(block.count(b"\n") for block in _blocks(raw, start))
        with io.TextIOWrapper(raw, encoding="utf-8", errors="replace") as fh:
            found = _scan(_chunks(fh))
    if found is not None:
        found["log_line"] += before
    return found


def _blocks(fh: BinaryIO, size: int) -> Iterator[bytes]:
    """The next *size* bytes of *fh*, a mebibyte at a time."""
    while size > 0 and (block := fh.read(min(size, 1 << 20))):
        size -= len(block)
        yield block


def _chunks(fh: IO[str]) -> Iterator[tuple[str, int]]:
    """The text of *fh* in chunks of whole lines, each with the number of lines before it."""
    lines, held = 0, ""
    while text := fh.read(_CHUNK_CHARS):
        chunk = held + text
        end = len(chunk)
        if len(text) == _CHUNK_CHARS:  # there may be more
            end = chunk.rfind("\n") + 1 or end
            start = chunk.rfind("\nTraceback (most recent call last):", 0, end) + 1
            if start and end - start < _CARRY_CHARS:
                end = start
        yield chunk[:end], lines
        lines += chunk.count("\n", 0, end)
        held = chunk[end:]
    if held:
        yield held, lines


def _scan(chunks: Iterable[tuple[str, int]]) -> dict[str, Any] | None:
    blocks: list[dict[str, Any]] = []
    errors: dict[str, dict[str, Any]] = {}  # the first of each type
    for text, before in chunks:
        for block in parse_tracebacks(text):
            block["line"] += before
            blocks.append(block)
        if blocks:
            continue
        for pattern, exception_type in _ERRORS:
            if exception_type not in errors and (match := pattern.search(text)):
                errors[exception_type] = {
                    "signature": match.group("message").strip(),
                    "exception_type": exception_type,
                    "frames": [],
                    "secondary_errors": [],
                    "log_line": before + text.count("\n", 0, match.start()) + 1,
                }
    if blocks:
        primary, secondary = choose_primary_traceback(blocks)
        return {
            "signature": primary["exception_line"],
            "exception_type": primary.get("exception_type"),
            "frames": primary["frames"],
            "secondary_errors": [block["exception_line"] for block in secondary],
            "log_line": primary["line"],
        }
    return next((errors[name] for _, name in _ERRORS if name in errors), None)


#: The measurement canary records on a job that failed, when its logs say why: what
#: :func:`scan_job_log_files` found (``signature``, ``exception_type``, ``frames``,
#: ``secondary_errors``, ``log``, ``log_line``).  ``canary status`` and ``canary query
#: failures`` group failures by it instead of reading the logs again.
FAILURE_MEASUREMENT = "failure"


def scan_job_log_files(
    job: Any, names: list[str] | None = None, *, start: dict[str, int]
) -> dict[str, Any] | None:
    """What :func:`scan_log_text` finds in the first of *job*'s logs (or of its files *names*)
    that holds a traceback or known error line, with that file's name as ``log``.  Each file is
    read from its byte *start*, where the job's run began (:attr:`Job.log_start`)."""
    for name in names or job_log_candidates(job):
        path = job.workspace.joinpath(name)
        if not path.is_file():
            continue
        if (found := scan_log_file(path, start.get(name, 0))) is not None:
            return {**found, "log": name}
    return None


def log_warning(job: Any) -> dict[str, Any] | None:
    """A ``warning`` record body for a passing *job* whose log holds a traceback or error line."""
    if found := scan_job_log_files(job, start=job.log_start):
        return {key: found[key] for key in ("signature", "exception_type", "log", "log_line")}
    return None


def parse_tracebacks(text: str) -> list[dict[str, Any]]:
    matches = list(_TRACEBACK_START_RE.finditer(text))
    blocks: list[dict[str, Any]] = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        segment = text[match.start() : end]
        lines = segment.splitlines()
        exception_line = ""
        exception_type = None
        for line in reversed(lines):
            stripped = line.strip()
            if not stripped:
                continue
            parsed = _EXCEPTION_LINE_RE.match(stripped)
            if parsed:
                exception_line = stripped
                exception_type = parsed.group("type")
                break
        if not exception_line:
            continue
        frames = []
        for frame_match in _FRAME_RE.finditer(segment):
            frames.append(
                {
                    "file": frame_match.group("file"),
                    "line": int(frame_match.group("line")),
                    "function": frame_match.group("function").strip(),
                }
            )
        blocks.append(
            {
                "exception_line": exception_line,
                "exception_type": exception_type,
                "frames": frames,
                "line": text.count("\n", 0, match.start()) + 1,
                "chained": any(marker in segment for marker in _SECONDARY_TRACEBACK_MARKERS),
            }
        )
    return blocks


def choose_primary_traceback(
    blocks: list[dict[str, Any]],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if len(blocks) == 1:
        return blocks[0], []
    for block in blocks:
        if block["chained"]:
            continue
        if block["exception_type"] == "UnboundLocalError":
            continue
        return block, [item for item in blocks if item is not block]
    return blocks[0], blocks[1:]


def read_log_tail(path: Path, start: int = 0) -> str:
    """The last 256 KiB of the log at *path*, from byte *start* on: enough for the traceback of a test that just exited."""
    with path.open("rb") as fh:
        size = fh.seek(0, 2)
        fh.seek(max(start, size - _TAIL_BYTES))
        return fh.read().decode("utf-8", errors="replace")


def raised_reason(text: str, exception: str) -> str | None:
    """The message of the last *exception* (a class name, e.g. ``TestDiffed``) in log *text*."""
    for block in reversed(parse_tracebacks(text)):
        if (block["exception_type"] or "").rpartition(".")[2] != exception:
            continue
        match = _EXCEPTION_LINE_RE.match(block["exception_line"])
        message = (match.group("message") if match else None) or ""
        return clip(message) or None
    return None


def error_reason(text: str) -> str | None:
    """One line saying why a job failed: its primary traceback, a known error, or an ``error:``
    line."""
    if found := scan_log_text(text):
        return clip(found["signature"])
    if match := _ERROR_LINE_RE.search(text):
        return clip(match.group(0))
    return None


def clip(line: str) -> str:
    line = line.strip()
    return line if len(line) <= _REASON_LIMIT else line[: _REASON_LIMIT - 1] + "…"
