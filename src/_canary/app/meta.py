# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Meta jobs in a workspace: how they are shown, made and changed."""

from typing import Any

from ..core.job import JobState
from ..core.job import default_author
from ..core.job import make_record
from ..core.jobspec import JobSpec
from ..core.meta_job import MetaJob
from ..core.meta_job import meta_status
from ..core.timekeeper import Timekeeper
from ..util.string import check_tag_name
from ..workspace.workspace import Workspace
from .query_helpers import resolve_job_id


def meta_row(workspace: Workspace, id: str) -> dict[str, Any]:
    """The meta job *id* as a result row (``get_results``).  Jobs below it whose file is gone
    do not count.

    ``basis`` is the latest run of each job below it that counts (no ``session`` for a job
    that has not run).  A record that was stamped
    with the basis of its time says whether it is ``out_of_date``: whether a job below has
    run since, or has been added or removed."""
    db = workspace.db
    specs = {spec.id: spec for spec in db.load_specs([id], include_upstreams=True)}
    spec = specs[id]
    below = db.jobs_below([id])
    gone = {job for job in below if specs[job].mask.is_stale}
    results = db.get_results(list(below - gone), summary=True)
    can_run = [job for job in below - gone if job in results or not specs[job].mask]
    phase, status = meta_status(len(can_run), results.values(), gone=len(gone))
    basis = sorted(
        (
            {
                "id": job,
                "name": specs[job].name,
                "session": results[job]["session"] if job in results else None,
                "outcome": results[job]["status"].outcome.name if job in results else None,
            }
            for job in can_run
        ),
        key=lambda run: (run["name"], run["id"]),
    )
    runs = {(run["id"], run["session"]) for run in basis}
    attributes = dict(spec.attributes)
    bases = attributes.pop("bases", {})
    records = []
    for record in attributes["records"]:
        if "basis" in record:
            then = bases[record["basis"]]
            out_of_date = {(b["id"], b["session"]) for b in then} != runs
            record = record | {"basis": then, "out_of_date": out_of_date}
        records.append(record)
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
        **attributes,
        "records": records,
        "basis": basis,
    }


def status_label(row: dict[str, Any]) -> str:
    """How a meta job's *row* shows its status."""
    if row["state"].is_done():
        return row["status"].display_name()
    return "IN PROGRESS" if row["state"].is_running() else "NOT RUN"


def create(workspace: Workspace, name: str, message: str | None, deps: list[str]) -> None:
    check_tag_name(name)
    if workspace.is_tag(name) or any(spec.name == name for spec in workspace.db.load_specs()):
        raise ValueError(f"a tag or job named {name!r} exists")
    job = MetaJob.create(workspace.root.parent, name)
    for dep in deps:
        job.add(*resolve_dep(workspace, dep))
    if message:
        record = make_record("description", {"text": message}, author=default_author())
        job.attributes["records"].append(record)
    workspace.db.put_specs([job])


def add(workspace: Workspace, name: str, deps: list[str]) -> None:
    with workspace.db.edit_meta_job(resolve_job_id(workspace, name)) as job:
        for dep in deps:
            label, specs = resolve_dep(workspace, dep)
            ids = {spec.id for spec in specs}
            if job.id in ids | workspace.db.get_upstream_ids(ids):
                raise ValueError(f"{name!r} cannot stand for itself")
            job.add(label, specs)


def remove(workspace: Workspace, name: str, deps: list[str]) -> None:
    with workspace.db.edit_meta_job(resolve_job_id(workspace, name)) as job:
        for dep in deps:
            label, specs = resolve_dep(workspace, dep)
            if not {s.id for s in specs} & {s.id for s in job.brought_by(label)}:
                raise ValueError(f"{dep!r} is not in {name!r}")
            job.remove(label, specs)


def resolve_dep(workspace: Workspace, dep: str) -> tuple[str, list[JobSpec]]:
    """The label and the jobs of *dep*: a tag, or a job's name or ID."""
    if workspace.is_tag(dep):
        return f"tag={dep}", workspace.db.load_specs_by_tagname(dep)
    spec = workspace.find_jobspec(dep)
    return f"job={spec.name}", [spec]
