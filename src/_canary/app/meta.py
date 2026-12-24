# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Meta jobs in a workspace: how they are shown, made and changed."""

from typing import Any

from ..core.job import JobState
from ..core.meta_job import meta_status
from ..core.timekeeper import Timekeeper
from ..workspace.workspace import Workspace


def meta_row(workspace: Workspace, id: str) -> dict[str, Any]:
    """The meta job *id* as a result row (``get_results``)."""
    db = workspace.db
    specs = {spec.id: spec for spec in db.load_specs([id], include_upstreams=True)}
    spec = specs[id]
    below = db.jobs_below([id])
    results = db.get_results(list(below), summary=True)
    can_run = [job for job in below if job in results or not specs[job].mask]
    phase, status = meta_status(len(can_run), results.values())
    return {
        "id": id,
        "spec_name": spec.name,
        "spec_fullname": spec.fullname,
        "file_root": str(spec.file_root),
        "file_path": str(spec.file_path),
        "session": "-",
        "workspace": str(spec.exec_path),
        "state": JobState(phase=phase),
        "status": status,
        "timekeeper": Timekeeper(),
        "meta": True,
        **spec.attributes,
    }


def status_label(row: dict[str, Any]) -> str:
    """How a meta job's *row* shows its status."""
    if row["state"].is_done():
        return row["status"].display_name()
    return "IN PROGRESS" if row["state"].is_running() else "NOT RUN"
