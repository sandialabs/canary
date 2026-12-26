# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Make, change and annotate epics, and report how their jobs stand."""

import datetime
import re
import uuid
from collections import Counter
from typing import Any
from typing import Collection

from ..core.epic import Epic
from ..core.epic import Member
from ..core.job import default_author
from ..core.job import make_record
from ..core.status import Category
from ..workspace.workspace import Workspace
from .annotate import AnnotationRecord


def create(workspace: Workspace, title: str, description: str = "") -> Epic:
    """Store a new epic, with an ID that never changes."""
    with workspace.operation("epic"), workspace.db.tags_and_epics_lock():
        while workspace.db.epic_id_used(id := f"e-{uuid.uuid4().hex[:7]}"):
            pass
        epic = Epic(id, check_title(title), description, [], created=now())
        workspace.db.put_epic(epic)
    return epic


def edit(
    workspace: Workspace, id: str, *, title: str | None = None, description: str | None = None
) -> Epic:
    """Change the title, the description or both, with a comment that keeps the text replaced."""
    if title is None and description is None:
        raise ValueError("nothing to change: give a title or a description")
    with workspace.operation("epic"), workspace.db.tags_and_epics_lock():
        epic = find_epic(workspace, id)
        title = epic.title if title is None else check_title(title)
        description = epic.description if description is None else description
        replaced = {}
        if title != epic.title:
            replaced["title"] = epic.title
        if epic.description and description != epic.description:
            replaced["description"] = epic.description
        epic.title, epic.description = title, description
        comments = [make_record("edited", replaced, author=default_author())] if replaced else []
        workspace.db.put_epic(epic, comments)
    return epic


def delete(workspace: Workspace, id: str) -> Epic:
    """Delete the epic, not its jobs.  An epic that holds it shows it as gone."""
    with workspace.operation("epic"), workspace.db.tags_and_epics_lock():
        epic = find_epic(workspace, id)
        workspace.db.put_epic(epic, deleted=True)
    return epic


def add(workspace: Workspace, id: str, items: list[str]) -> Epic:
    """Add *items* to the epic, with a comment that lists those it did not have."""
    with workspace.operation("epic"), workspace.db.tags_and_epics_lock():
        epic = find_epic(workspace, id)
        epics = workspace.db.epics()
        added = []
        for item in items:
            member = resolve_member(workspace, item)
            if member[0] == "epic" and leads_to(epics, member[1], epic.id):
                raise ValueError(f"{item} holds {epic.id}, so {epic.id} cannot hold it")
            if member not in epic.members:
                epic.members.append(member)
                added.append(member)
        if added:
            workspace.db.put_epic(epic, [members_comment(workspace, "added", added)])
    return epic


def remove(workspace: Workspace, id: str, items: list[str]) -> Epic:
    """Remove *items* from the epic, with a comment that lists them."""
    with workspace.operation("epic"), workspace.db.tags_and_epics_lock():
        epic = find_epic(workspace, id)
        removed = []
        for item in items:
            # A deleted tag or epic no longer resolves, so look among the members first
            named = [member for member in epic.members if member[1] == item]
            member = named[0] if named else resolve_member(workspace, item)
            if member not in epic.members:
                raise ValueError(f"{item} is not in {epic.id}")
            epic.members.remove(member)
            removed.append(member)
        workspace.db.put_epic(epic, [members_comment(workspace, "removed", removed)])
    return epic


def members_comment(workspace: Workspace, kind: str, members: list[Member]) -> dict[str, Any]:
    """The comment that *members* were *kind* (``added`` or ``removed``)."""
    jobs = workspace.db.load_specs([name for kind, name in members if kind == "job"])
    labels = {job.id: f"{job.display_name()} ({job.short_id})" for job in jobs}
    text = ", ".join(labels.get(name, name) for _, name in members)
    return make_record(kind, {"text": text}, author=default_author())


def annotate(
    workspace: Workspace, id: str, records: list[AnnotationRecord], author: str | None = None
) -> Epic:
    """Add each of *records* to the epic as a comment."""
    with workspace.operation("epic"), workspace.db.tags_and_epics_lock():
        epic = find_epic(workspace, id)
        author = author or default_author()
        comments = [make_record(r.kind, r.record, author=author) for r in records]
        workspace.db.add_epic_comments(epic.id, comments)
    return epic


def jobs(workspace: Workspace, id: str) -> list[dict[str, Any]]:
    """The epic's jobs by name, each once: how it stands (:func:`job_facts`) and ``via``, each
    path of tags and epics that leads to it."""
    epic = find_epic(workspace, id)
    paths = paths_to_jobs(workspace, workspace.db.epics(), epic.members)
    facts = job_facts(workspace, paths).values()
    return [
        fact | {"via": [[f"{kind}={name}" for kind, name in path] for path in paths[fact["id"]]]}
        for fact in sorted(facts, key=lambda fact: (fact["name"], fact["id"]))
    ]


def overview(workspace: Workspace) -> list[dict[str, Any]]:
    """Every epic's ``id`` and ``title`` with the :func:`tally` of its jobs, oldest first."""
    epics = workspace.db.epics()
    ids = {epic.id: list(paths_to_jobs(workspace, epics, epic.members)) for epic in epics.values()}
    facts = job_facts(workspace, {job for found in ids.values() for job in found})
    return [
        {"id": epic.id, "title": epic.title, **tally([facts[job] for job in ids[epic.id]])}
        for epic in epics.values()
    ]


def show(workspace: Workspace, id: str) -> dict[str, Any]:
    """The epic's fields and the :func:`tally` of its jobs, with its ``comments`` and
    ``members``: a job as in :func:`job_facts`, a tag or an epic with its own tally."""
    epic = find_epic(workspace, id)
    epics = workspace.db.epics()
    # Resolve each member only once: a tag may change between two reads
    member_jobs = [list(paths_to_jobs(workspace, epics, [member])) for member in epic.members]
    facts = job_facts(workspace, {job for found in member_jobs for job in found})
    return {
        "id": epic.id,
        "title": epic.title,
        "description": epic.description,
        "created": epic.created,
        **tally(facts.values()),
        "members": [
            member_row(workspace, epics, member, [facts[job] for job in found])
            for member, found in zip(epic.members, member_jobs)
        ],
        "comments": workspace.db.epic_comments(epic.id),
    }


def member_row(
    workspace: Workspace, epics: dict[str, Epic], member: Member, facts: list[dict[str, Any]]
) -> dict[str, Any]:
    """How :func:`show` lists *member*, given the *facts* of its jobs."""
    kind, name = member
    if kind == "job":
        return {"kind": kind, **facts[0]}
    if kind == "tag":
        return {"kind": kind, "name": name, "gone": not workspace.is_tag(name), **tally(facts)}
    title = epics[name].title if name in epics else None
    return {"kind": kind, "id": name, "title": title, "gone": title is None, **tally(facts)}


class NoSuchEpic(ValueError):
    """No epic's ID starts with the text given."""


def find_epic(workspace: Workspace, id: str) -> Epic:
    """The epic whose ID starts with *id*.

    Raises:
        NoSuchEpic: If there is none.
        ValueError: If there are several.
    """
    epics = workspace.db.epics()
    is_id = re.fullmatch("e-[0-9a-f]+", id) is not None
    found = [epic for epic in epics.values() if is_id and epic.id.startswith(id)]
    if not found:
        raise NoSuchEpic(f"{id}: no such epic")
    if len(found) > 1:
        raise ValueError(f"{id}: ambiguous epic ID")
    return found[0]


def check_title(title: str) -> str:
    """*title* without surrounding blanks; an error if it is empty or more than one line."""
    title = title.strip()
    if len(title.splitlines()) != 1:
        raise ValueError("an epic's title is one line, and not empty")
    return title


def now() -> str:
    return datetime.datetime.now().astimezone().isoformat()


def resolve_member(workspace: Workspace, item: str) -> Member:
    """The member *item* names: a tag, else an epic by ID, else a job by name or ID."""
    if workspace.is_tag(item):
        return ("tag", item)
    try:
        return ("epic", find_epic(workspace, item).id)
    except NoSuchEpic:
        return ("job", workspace.find_jobspec(item).id)


def leads_to(epics: dict[str, Epic], start: str, target: str) -> bool:
    """Whether the epic *start* is *target* or holds it, directly or not."""
    seen: set[str] = set()
    unseen = [start]
    while unseen:
        id = unseen.pop()
        if id not in seen and id in epics:
            seen.add(id)
            unseen.extend(name for kind, name in epics[id].members if kind == "epic")
    return target in seen


def paths_to_jobs(
    workspace: Workspace, epics: dict[str, Epic], members: list[Member]
) -> dict[str, list[list[Member]]]:
    """The ID of each job *members* lead to, with every path of tags and epics to it.  A deleted
    tag or epic leads to none."""
    paths: dict[str, list[list[Member]]] = {}

    def walk(members: list[Member], path: list[Member]) -> None:
        for member in members:
            kind, name = member
            if kind == "job":
                paths.setdefault(name, []).append(path)
            elif kind == "tag":
                for job in workspace.db.tag_members(name):
                    paths.setdefault(job, []).append([*path, member])
            elif name in epics and member not in path:
                walk(epics[name].members, [*path, member])

    walk(members, [])
    return paths


def job_facts(workspace: Workspace, ids: Collection[str]) -> dict[str, dict[str, Any]]:
    """How each job of *ids* stands.  ``outcome`` is ``RUNNING`` while a job runs and ``None`` if
    it has no result, ``ran`` is false for a job that is running, blocked or skipped, and
    ``masked_reason`` is why a job cannot run, or ``None``."""
    db = workspace.db
    results = db.get_results(list(ids), summary=True)
    stale = {id for id, _ in db.stale_runs()}
    facts = {}
    for spec in db.load_specs(list(ids)):
        row = results.get(spec.id)
        status = row["status"] if row and row["state"].is_done() else None
        outcome = status.outcome.name if status else None
        if row and row["state"].is_running():
            outcome = "RUNNING"
        facts[spec.id] = {
            "id": spec.id,
            "name": spec.display_name(),
            "ran": status is not None and status.category is not Category.NOTRUN,
            "outcome": outcome,
            "session": row["session"] if row else None,
            "stale": spec.id in stale,
            "masked_reason": spec.mask.reason,
        }
    return facts


def tally(facts: Collection[dict[str, Any]]) -> dict[str, Any]:
    """Counts over *facts* (:func:`job_facts`): ``jobs``, ``ran``, ``outcomes`` (most common
    first), ``stale`` and ``masked``."""
    outcomes = Counter(fact["outcome"] for fact in facts if fact["outcome"])
    return {
        "jobs": len(facts),
        "ran": sum(fact["ran"] for fact in facts),
        "outcomes": dict(sorted(outcomes.items(), key=lambda item: (-item[1], item[0]))),
        "stale": sum(fact["stale"] for fact in facts),
        "masked": sum(fact["masked_reason"] is not None for fact in facts),
    }
