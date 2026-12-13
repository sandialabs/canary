# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

import collections
import dataclasses
import re
from pathlib import Path
from typing import Any

from ..core.execspace import ExecutionSpace
from ..core.logscan import FAILURE_MEASUREMENT
from ..core.logscan import job_log_candidates
from ..core.logscan import scan_job_log_files
from ..core.logscan import scan_log_text
from ..core.status import Outcome
from ..workspace.workspace import Workspace

_DEFAULT_FRAME_FILTER = re.compile(r"(site-packages|src)")
_PATH_RE = re.compile(r"(?P<path>(?:/[\w.\-]+)+)")
_HEX_RE = re.compile(r"0x[0-9a-fA-F]+")
_FLOAT_RE = re.compile(r"(?<![\w.])-?(?:\d+\.\d*|\d*\.\d+)(?:[eE][+-]?\d+)?")
_INT_RE = re.compile(r"(?<![\w.])-?\d+(?![\w.])")


@dataclasses.dataclass(slots=True)
class JobLogView:
    id: str
    name: str
    stdout: str
    workspace: ExecutionSpace


def list_existing_logs(job: Any) -> list[dict[str, Any]]:
    logs: list[dict[str, Any]] = []
    for name in job_log_candidates(job):
        path = job.workspace.joinpath(name)
        if not path.exists() or not path.is_file():
            continue
        stat = path.stat()
        logs.append({"name": name, "path": str(path), "size": stat.st_size, "mtime": stat.st_mtime})
    return logs


def grep_logs(
    job: Any, pattern: re.Pattern[str], *, names: list[str] | None = None, context: int = 0
) -> list[dict[str, Any]]:
    """The lines of *job*'s logs (or of its files *names*) that *pattern* matches.

    Each match gives the job, the file's name and path, the line number and text, and up to
    *context* lines ``before`` and ``after`` it.
    """
    matches: list[dict[str, Any]] = []
    for name in names or [log["name"] for log in list_existing_logs(job)]:
        path = job.workspace.joinpath(name)
        if not path.is_file():
            continue
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        for index, line in enumerate(lines):
            if pattern.search(line):
                matches.append(
                    {
                        "id": job.id,
                        "name": job.name,
                        "file": name,
                        "path": str(path),
                        "line": index + 1,
                        "text": line,
                        "before": lines[max(0, index - context) : index],
                        "after": lines[index + 1 : index + 1 + context],
                    }
                )
    return matches


def tail_lines(path: Path, n: int | None = None) -> list[str]:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    if n is None or n <= 0 or len(lines) <= n:
        return lines
    return lines[-n:]


UNATTRIBUTED = "unattributed"
BLOCKED_UNATTRIBUTED = "blocked: no failing upstream"


def needs_triage(row: dict[str, Any]) -> bool:
    """Whether the job of result *row* did not pass: a FAIL, a BLOCKED, or PASS_WITH_ERRORS."""
    status = row["status"]
    return status.category.value == "FAIL" or status.outcome in (
        Outcome.BLOCKED,
        Outcome.PASS_WITH_ERRORS,
    )


def collect_failure_groups(
    workspace: Workspace,
    rows: list[dict[str, Any]],
    *,
    group_by: str = "signature",
    frame_filter: str | None = None,
    include_pass_with_errors: bool = False,
    log_names: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Every job of *rows* that needs triage (see :func:`needs_triage`), in exactly one group.

    A job with no signature goes to the ``unattributed`` group, a BLOCKED job none of whose
    upstreams failed to ``blocked: no failing upstream``.  With *include_pass_with_errors*,
    other PASS jobs whose logs hold a traceback or error line are grouped too.
    """
    from .query_helpers import row_exec_dir

    matcher = re.compile(frame_filter) if frame_filter else _DEFAULT_FRAME_FILTER
    groups: dict[str, dict[str, Any]] = {}
    memo: dict[str, Any] = {}
    stored = {} if log_names else stored_failures(workspace, rows)

    for row in rows:
        status = row["status"]
        if status.outcome == Outcome.BLOCKED:
            analysis = blocked_root_signature(workspace, row, memo) or unattributed(
                BLOCKED_UNATTRIBUTED
            )
            job_entry = {
                "id": row["id"],
                "name": row["spec_name"],
                "exec_dir": str(row_exec_dir(workspace, row)),
                "log": "dependency",
                "log_line": None,
            }
        else:
            job = job_from_result_row(workspace, row)
            if needs_triage(row):
                analysis = analyze_job_failure(
                    workspace,
                    job,
                    row,
                    frame_filter=matcher,
                    log_names=log_names,
                    stored=stored.get((row["id"], row["session"])),
                ) or unattributed(UNATTRIBUTED)
            elif include_pass_with_errors and status.category.value == "PASS":
                analysis = scan_job_logs(workspace, job, frame_filter=matcher, log_names=log_names)
                if analysis is None:
                    continue
            else:
                continue
            job_entry = {
                "id": job.id,
                "name": job.name,
                "exec_dir": str(job.workspace.dir),
                "log": analysis.get("log"),
                "log_line": analysis.get("log_line"),
            }

        key = group_key(analysis, group_by, reason=status.reason)
        bucket = groups.setdefault(
            key,
            {
                "signature": analysis["signature"],
                "signature_normalized": analysis["signature_normalized"],
                "exception_type": analysis.get("exception_type"),
                "frame": analysis.get("frame"),
                "count": 0,
                "outcomes": {},
                "jobs": [],
                "secondary_errors": [],
            },
        )
        if group_by == "reason":
            bucket["reason"] = key
        outcome = status.outcome.name
        bucket["count"] += 1
        bucket["outcomes"][outcome] = bucket["outcomes"].get(outcome, 0) + 1
        bucket["jobs"].append(job_entry)
        for secondary in analysis.get("secondary_errors", []):
            if secondary not in bucket["secondary_errors"]:
                bucket["secondary_errors"].append(secondary)

    return sorted(groups.values(), key=lambda item: (-item["count"], item["signature_normalized"]))


def group_failures_by_reason(
    workspace: Workspace, rows: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Every job of *rows* that needs triage (see :func:`needs_triage`) in one group, by
    the reason its status gives, normalized: the summary ``canary status`` prints.

    Reads the database only, never a job's lock or logs: the reason was found when the job
    finished.  A BLOCKED job joins the group of its failed upstreams' most common reason
    (``blocked: no failing upstream`` if none failed); a job with no reason is
    ``unattributed``.
    """
    groups: dict[str, dict[str, Any]] = {}
    memo: dict[str, str | None] = {}
    for row in rows:
        if not needs_triage(row):
            continue
        status = row["status"]
        if status.outcome == Outcome.BLOCKED:
            label = blocked_root_reason(workspace, row, memo) or BLOCKED_UNATTRIBUTED
        else:
            label = reason_label(status.reason, workspace) or UNATTRIBUTED
        group = groups.setdefault(
            label, {"signature_normalized": label, "count": 0, "outcomes": {}, "jobs": []}
        )
        group["count"] += 1
        outcome = status.outcome.name
        group["outcomes"][outcome] = group["outcomes"].get(outcome, 0) + 1
        group["jobs"].append({"id": row["id"], "name": row["spec_name"]})
    return sorted(groups.values(), key=lambda item: (-item["count"], item["signature_normalized"]))


def reason_label(reason: str | None, workspace: Workspace) -> str | None:
    """Status *reason* as one normalized line: a traceback's last line (its exception),
    else the first."""
    lines = [line.strip() for line in (reason or "").splitlines() if line.strip()]
    if not lines:
        return None
    line = lines[-1] if lines[0].startswith("Traceback") else lines[0]
    return normalize_signature(line, workspace)


def blocked_root_reason(
    workspace: Workspace, row: dict[str, Any], memo: dict[str, str | None]
) -> str | None:
    """The most common reason among the failed upstreams of blocked *row*, from the
    database.  *memo* (kept for one listing) holds each upstream's reason."""
    upstream_ids = workspace.db.get_upstream_ids({row["id"]})
    if unread := [id for id in upstream_ids if id not in memo]:
        for id, result in workspace.db.get_results(unread, summary=True).items():
            failed = result["status"].category.value == "FAIL"
            memo[id] = reason_label(result["status"].reason, workspace) if failed else None
    counts = collections.Counter(label for id in upstream_ids if (label := memo.get(id)))
    return counts.most_common(1)[0][0] if counts else None


def unattributed(signature: str) -> dict[str, Any]:
    return {
        "signature": signature,
        "signature_normalized": signature,
        "exception_type": None,
        "frame": None,
        "secondary_errors": [],
        "log": None,
        "log_line": None,
    }


def failure_signature_for_row(
    workspace: Workspace,
    row: dict[str, Any],
    *,
    frame_filter: str | None = None,
    log_names: list[str] | None = None,
) -> dict[str, Any] | None:
    matcher = re.compile(frame_filter) if frame_filter else _DEFAULT_FRAME_FILTER
    job = job_from_result_row(workspace, row)
    stored = (
        None if log_names else stored_failures(workspace, [row]).get((row["id"], row["session"]))
    )
    return analyze_job_failure(
        workspace, job, row, frame_filter=matcher, log_names=log_names, stored=stored
    )


def stored_failures(
    workspace: Workspace, rows: list[dict[str, Any]]
) -> dict[tuple[str, str], dict[str, Any]]:
    """The :data:`FAILURE_MEASUREMENT` recorded when each job of *rows* that needs triage
    finished, by ``(id, session)``: from the row if it carries its measurements, else from
    the database."""
    found: dict[tuple[str, str], dict[str, Any]] = {}
    missing: list[tuple[str, str]] = []
    for row in rows:
        if not needs_triage(row) or row["status"].outcome == Outcome.BLOCKED:
            continue
        key = (row["id"], row["session"])
        if "measurements" not in row:
            missing.append(key)
        elif failure := _measurements(row["measurements"]).get(FAILURE_MEASUREMENT):
            found[key] = failure
    if missing:
        found.update(workspace.db.get_result_measurement(FAILURE_MEASUREMENT, missing))
    return found


def _measurements(measurements: Any) -> dict[str, Any]:
    data = getattr(measurements, "data", measurements)
    return data if isinstance(data, dict) else {}


def blocked_root_signature(
    workspace: Workspace, row: dict[str, Any], memo: dict[str, Any] | None = None
) -> dict[str, Any] | None:
    """The most common failure signature among the failed upstreams of blocked *row*.

    *memo* (kept for one listing) saves re-analyzing an upstream shared by many jobs.
    """
    memo = {} if memo is None else memo
    upstream_ids = workspace.db.get_upstream_ids({row["id"]})
    if not upstream_ids:
        return None
    rows = {
        result["id"]: result for result in workspace.db.get_results(list(upstream_ids)).values()
    }
    failing = [result for result in rows.values() if result["status"].category.value == "FAIL"]
    if not failing:
        return None
    for result in failing:
        if result["id"] not in memo:
            memo[result["id"]] = failure_signature_for_row(workspace, result)
    signatures = [memo[result["id"]] for result in failing]
    signatures = [item for item in signatures if item is not None]
    if not signatures:
        return None
    counts: dict[str, tuple[int, dict[str, Any]]] = {}
    for signature in signatures:
        key = signature["signature_normalized"]
        count, _ = counts.get(key, (0, signature))
        counts[key] = (count + 1, signature)
    _, best = max(counts.values(), key=lambda item: item[0])
    return best


def job_from_result_row(workspace: Workspace, row: dict[str, Any]) -> JobLogView:
    """Where the job of result *row* wrote its output, from the row (no spec is loaded)."""
    from .query_helpers import row_exec_dir

    exec_dir = row_exec_dir(workspace, row)
    return JobLogView(
        id=row["id"],
        name=row.get("spec_name") or "",
        stdout=workspace.db.spec_stdout(row["id"]) or "canary-out.txt",
        workspace=ExecutionSpace(
            root=exec_dir.parent, path=Path(exec_dir.name), session=row["session"]
        ),
    )


def analyze_job_failure(
    workspace: Workspace,
    job: Any,
    row: dict[str, Any],
    *,
    frame_filter: re.Pattern[str],
    log_names: list[str] | None = None,
    stored: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """The signature of *job*'s failure: from what its logs held when it finished (*stored*,
    its :data:`FAILURE_MEASUREMENT`), else from its logs, else its status reason, else None.

    Its logs are read only for a job recorded without the measurement, or for *log_names*.
    """
    if stored is not None and not log_names:
        return _analysis(stored, workspace, frame_filter)
    if analysis := scan_job_logs(workspace, job, frame_filter=frame_filter, log_names=log_names):
        return analysis
    reason = row["status"].reason
    if not reason:
        return None
    return {
        "signature": reason,
        "signature_normalized": normalize_signature(reason, workspace),
        "exception_type": row["status"].outcome.name,
        "frame": None,
        "secondary_errors": [],
        "log": getattr(job, "stdout", "canary-out.txt"),
        "log_line": None,
    }


def scan_job_logs(
    workspace: Workspace,
    job: Any,
    *,
    frame_filter: re.Pattern[str],
    log_names: list[str] | None = None,
) -> dict[str, Any] | None:
    """The first traceback or error line in *job*'s logs, normalized for grouping."""
    if found := scan_job_log_files(job, log_names):
        return _analysis(found, workspace, frame_filter)
    return None


def _analysis(
    found: dict[str, Any], workspace: Workspace, frame_filter: re.Pattern[str]
) -> dict[str, Any]:
    """What :func:`~_canary.core.logscan.scan_job_log_files` *found*, normalized for grouping:
    its frames reduced to the one *frame_filter* picks."""
    analysis = {key: value for key, value in found.items() if key != "frames"}
    analysis["signature_normalized"] = normalize_signature(found["signature"], workspace)
    analysis["frame"] = pick_frame(found.get("frames") or [], frame_filter, workspace)
    return analysis


def analyze_failure_log(
    workspace: Workspace, path: Path, *, frame_filter: re.Pattern[str], status_reason: str
) -> dict[str, Any] | None:
    found = scan_log_text(path.read_text(encoding="utf-8", errors="replace"))
    if found is not None:
        frame = pick_frame(found.pop("frames"), frame_filter, workspace)
        return {
            **found,
            "signature_normalized": normalize_signature(found["signature"], workspace),
            "frame": frame,
        }
    if status_reason:
        return {
            "signature": status_reason,
            "signature_normalized": normalize_signature(status_reason, workspace),
            "exception_type": None,
            "frame": None,
            "secondary_errors": [],
            "log_line": None,
        }
    return None


def pick_frame(
    frames: list[dict[str, Any]], frame_filter: re.Pattern[str], workspace: Workspace
) -> dict[str, Any] | None:
    for frame in reversed(frames):
        if frame_filter.search(frame["file"]):
            return normalize_frame(frame, workspace)
    if not frames:
        return None
    return normalize_frame(frames[-1], workspace)


def normalize_frame(frame: dict[str, Any], workspace: Workspace) -> dict[str, Any]:
    file = frame["file"]
    try:
        file = str(Path(file).resolve().relative_to(workspace.root.parent))
    except Exception:
        file = str(file)
    return {"file": file, "line": frame["line"], "function": frame["function"]}


def normalize_signature(signature: str, workspace: Workspace) -> str:
    normalized = signature
    for prefix in (str(workspace.root.parent), str(workspace.root)):
        normalized = normalized.replace(prefix, "<workspace>")
    normalized = _PATH_RE.sub("<path>", normalized)
    normalized = _HEX_RE.sub("<hex>", normalized)
    normalized = _FLOAT_RE.sub("<float>", normalized)
    normalized = _INT_RE.sub("<int>", normalized)
    return normalized.strip()


def group_key(analysis: dict[str, Any], group_by: str, *, reason: str | None = None) -> str:
    if group_by == "signature":
        return analysis["signature_normalized"]
    if group_by == "exception":
        return analysis.get("exception_type") or analysis["signature_normalized"]
    if group_by == "frame":
        frame = analysis.get("frame")
        return (
            analysis["signature_normalized"]
            if frame is None
            else f"{frame['file']}:{frame['line']}"
        )
    if group_by == "reason":
        return reason or analysis["signature"]
    if group_by == "file_path":
        frame = analysis.get("frame")
        return analysis["signature_normalized"] if frame is None else frame["file"]
    raise ValueError(f"Unsupported failure group key: {group_by}")
