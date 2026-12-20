# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""``canary reindex --ids``: give the jobs of a workspace the IDs this canary computes.

A job's ID hashes its file's path from an anchor: the outermost checkout around it, or now,
with none, the workspace around it.  A canary that anchored such a file at ``/`` hashed the
mount point in, so the same file had other IDs on hosts that mount the workspace elsewhere.

:func:`plan` computes each job's ID again from its file as recorded, placed in the
workspace as it is here: under the root the workspace had where the file was recorded
(``session.created``'s ``root``), or by the ``paths:remap`` rules.  Jobs whose files sat at
one place relative to the workspace on two hosts get one ID: they *merge*, and their runs
become one job's runs.  :func:`apply` rewrites the journal with the new IDs, keeps the old
journal beside it, journals each old ID as an alias of its new one (``spec.alias``), and
rebuilds what is made from the journal: the index, the seals, the lock files, the timing
cache and the results view.
"""

import contextlib
import dataclasses
import datetime
import hashlib
import os
import re
import shutil
from pathlib import Path
from typing import Any

from .. import config
from ..core import jobjournal
from ..core import jobrecords
from ..core.jobspec import JobSpec
from ..core.jobspec import _GlobalSpecCache
from ..core.jobspec import build_spec_id
from ..core.jobspec import short_id
from ..util import journal
from ..util import json_helper
from ..util import layout
from ..util import logging
from ..workspace import inuse
from ..workspace.session import lock_from_index
from ..workspace.workspace import Workspace

logger = logging.get_logger(__name__)

_ID = re.compile(r"\b[0-9a-f]{64}\b")


@dataclasses.dataclass
class Run:
    session: str
    outcome: str | None
    removed: bool


@dataclasses.dataclass
class Plan:
    """What :func:`apply` would do: ``moves``, each changed ID to its new one; ``names``,
    each job's name by old ID; ``merged``, each new ID that more than one old ID gets, with
    them; ``runs``, the runs of each old ID of a merge, oldest first; ``latest``, the old
    ID and session of the run that is a merged job's latest after; ``collisions``, the runs two old IDs both
    have, which stop :func:`apply`."""

    moves: dict[str, str]
    names: dict[str, str]
    merged: dict[str, list[str]]
    runs: dict[str, list[Run]]
    latest: dict[str, tuple[str, str] | None]
    collisions: list[tuple[str, str, int]]


def plan(workspace: Workspace) -> Plan:
    """The new ID of each of *workspace*'s jobs, and which of them merge."""
    records = list(_records(workspace))
    specs: dict[str, JobSpec] = {}
    for record in records:
        if record["kind"] == jobrecords.SPEC:
            specs[record["payload"]["id"]] = json_helper.loads(record["payload"]["data"])
    rules = [(rule["from"], rule["to"]) for rule in config.get("paths:remap") or []]
    place = workspace.db.placer(workspace.root.parent, rules)
    _GlobalSpecCache.clear()
    new = {
        old: build_spec_id(spec.family, place(spec.file), **spec.id_parameters())
        for old, spec in specs.items()
    }
    moves = {old: n for old, n in new.items() if n != old}
    groups: dict[str, list[str]] = {}
    for old, n in new.items():
        groups.setdefault(n, []).append(old)
    merged = {n: sorted(olds) for n, olds in groups.items() if len(olds) > 1}
    runs, latest = _histories(workspace, merged)
    created: dict[tuple[str, str, int], str] = {}
    collisions = []
    for record in records:
        if record["kind"] != jobrecords.JOB_CREATED:
            continue
        old = record["job"]
        key = (new.get(old, old), record["session"], record["attempt"])
        if created.setdefault(key, old) != old:
            collisions.append(key)
    names = {old: spec.display_name() for old, spec in specs.items()}
    return Plan(moves, names, merged, runs, latest, sorted(set(collisions)))


def _records(workspace: Workspace):
    for path in journal.segments(workspace.journal_dir):
        yield from journal.read_segment(path).records


def _histories(
    workspace: Workspace, merged: dict[str, list[str]]
) -> tuple[dict[str, list[Run]], dict[str, tuple[str, str] | None]]:
    db = workspace.db
    removed = db.removed_sessions()
    runs: dict[str, list[Run]] = {}
    latest: dict[str, tuple[str, str] | None] = {}
    for n, olds in merged.items():
        best: tuple[int, float, str, str] | None = None
        for old in olds:
            runs[old] = [
                Run(row["session"], row["status"].outcome.name, row["session"] in removed)
                for row in db.get_result_history(old)
            ]
            for session, attempt, t in db.run_order(old):
                if best is None or (attempt, t, old, session) > best:
                    best = (attempt, t, old, session)
        latest[n] = (best[2], best[3]) if best else None
    return runs, latest


def apply(workspace: Workspace, migration: Plan) -> Path:
    """Rewrite *workspace*'s journal with the new IDs of *migration*, and rebuild what is
    made from it.  Returns where the old journal was kept.

    Raises:
        ValueError: If two old IDs have a run in one session and attempt, or a canary is
            writing the journal.
    """
    if migration.collisions:
        n, session, attempt = migration.collisions[0]
        raise ValueError(
            f"jobs merging into {short_id(n)} both ran in session {session} (attempt "
            f"{attempt}); delete that session first (canary rm -s {session} --hard)"
        )
    journal_dir = Path(workspace.journal_dir)
    with inuse.removing(workspace.root, what="give the workspace's jobs new IDs"):
        if journal.sessions(journal_dir, journal.INFLIGHT):
            raise ValueError("a canary is writing the journal; wait for it to end")
        stamp = datetime.datetime.now().strftime("%Y-%m-%dT%H-%M-%S")
        kept = journal_dir.with_name(f"{journal_dir.name}.before-ids-{stamp}")
        # The live journal is never written: a copy is rewritten, then the two are swapped
        # by renaming, and undone the same way.  Nothing is deleted, so a file this process
        # holds open (on NFS a removed open file stays, as .nfsXXXX) cannot stop it.
        jobjournal.close()
        staged = journal_dir.with_name(f"{journal_dir.name}.ids-{stamp}")
        try:
            shutil.copytree(journal_dir, staged, symlinks=True)
            ids = _rewrite_journal(staged, migration.moves)
        except BaseException:
            shutil.rmtree(staged, ignore_errors=True)
            raise
        os.rename(journal_dir, kept)
        try:
            os.rename(staged, journal_dir)
        except BaseException:
            os.rename(kept, journal_dir)
            shutil.rmtree(staged, ignore_errors=True)
            raise
        try:
            with workspace.operation("reindex") as outcome:
                current = jobjournal.OPERATION.get()
                if current is None or current[1] is None:
                    raise RuntimeError("reindex --ids must run inside an operation")
                op = current[1]
                moves = migration.moves.items()
                aliases = [jobrecords.spec_alias(o, n, op=op) for o, n in moves]
                jobjournal.append(jobjournal.writer(workspace.journal_dir), aliases)
                outcome["ids"] = len(migration.moves)
            workspace.db.reindex()
            sessions = [s["name"] for s in workspace.db.get_sessions()]
            workspace.seal(sessions)
        except BaseException as e:
            logger.error(f"giving the jobs new IDs failed: {e.__class__.__name__}: {e}")
            _restore(workspace, kept, stamp)
            raise
        _render_locks(workspace, sessions, ids)
        # The cache may be deleted, so a failure moving it leaves nothing to undo.
        _move_cache(workspace, migration.moves)
    if workspace.latest_view() is not None:
        workspace.rebuild_view()
    return kept


def _restore(workspace: Workspace, kept: Path, stamp: str) -> None:
    """Put back the journal kept at *kept* after a migration failed part way, keeping the
    failed one beside it, and rebuild the index from it: a run of ``--ids`` again then
    starts from the old IDs.  Only renames: nothing is deleted."""
    journal_dir = Path(workspace.journal_dir)
    failed = journal_dir.with_name(f"{journal_dir.name}.failed-ids-{stamp}")
    try:
        # This process's open files move to completed/ in the failed journal.
        jobjournal.close()
        os.rename(journal_dir, failed)
        os.rename(kept, journal_dir)
        workspace.db.reindex()
    except BaseException:
        if kept.is_dir():
            failed_one = journal_dir if journal_dir.is_dir() else failed
            where = f"the failed one is {failed_one.name}"
            logger.error(
                f"could not put back the journal: the one before is {kept} and {where}; "
                f"move the failed one aside, move {kept.name} to {journal_dir.name} and run "
                "canary reindex"
            )
        else:
            logger.error(
                f"the journal before is back in {journal_dir} (the failed one is {failed}), "
                "but the index could not be rebuilt from it: run canary reindex"
            )
        raise
    logger.error(f"gave no job a new ID: the journal is as it was (the failed one is in {failed})")


def _rewrite_journal(journal_dir: Path, moves: dict[str, str]) -> set[str]:
    """Rewrite every completed file of the journal with *moves* applied; return the new
    IDs.  A definition's id is the hash of its spec, so a definition of a moved job gets a
    new one, and the runs that name it are rewritten to it."""
    paths = journal.segments(journal_dir)
    definitions: dict[str, str] = {}
    for path in paths:
        for record in journal.read_segment(path).records:
            if record["kind"] == jobrecords.DEFINITION:
                spec = _mapped(record["payload"]["spec"], moves)
                if (sha := jobrecords.definition_sha(spec)) != record["id"]:
                    definitions[record["id"]] = sha
    mapping = moves | definitions
    for path in paths:
        records = [_rewritten(r, mapping, moves) for r in journal.read_segment(path).records]
        text = "".join(journal.dumps(r) + "\n" for r in records)
        target = path
        if journal.pack_sha(path) is not None:
            session = path.name.partition(journal.SEP)[0]
            sha = hashlib.sha256(text.encode()).hexdigest()
            target = path.with_name(journal.pack_name(session, sha))
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(text)
        os.replace(tmp, target)
        if target != path:
            path.unlink()
    return set(moves.values())


def _mapped(value: Any, mapping: dict[str, str]) -> Any:
    if isinstance(value, str):
        return mapping.get(value, value)
    if isinstance(value, list):
        return [_mapped(v, mapping) for v in value]
    if isinstance(value, dict):
        return {k: _mapped(v, mapping) for k, v in value.items()}
    return value


def _rewritten(record: dict[str, Any], mapping: dict[str, str], moves: dict[str, str]):
    record = _mapped(record, mapping)
    if record["kind"] == jobrecords.SPEC:
        # The spec's own text names it and its dependencies.
        data = record["payload"]["data"]
        record["payload"]["data"] = _ID.sub(lambda m: moves.get(m.group(0), m.group(0)), data)
    return record


def _render_locks(workspace: Workspace, sessions: list[str], ids: set[str]) -> None:
    """Write again the lock files that name a job of *ids*: its runs' and their sessions'.
    A lock that cannot be written is warned of and left: canary reads state from the
    journal, which is migrated, not from the locks."""
    db = workspace.db
    for session in sessions:
        jobs = [row["id"] for row in db.get_results_for_session(session)]
        if ids.isdisjoint(jobs):
            continue
        for id in jobs:
            try:
                job = jobjournal.job_from_journal(
                    workspace.journal_dir, workspace.sessions_dir, session, id
                )
                if job is not None and Path(job.lockfile).parent.is_dir():
                    json_helper.safesave(job.lockfile, job)
            except Exception as e:
                logger.warning(
                    f"could not write the lock of {short_id(id)} in session {session} "
                    f"again: {e.__class__.__name__}: {e}"
                )
        try:
            if (data := lock_from_index(db, session)) is not None:
                prefix = workspace.sessions_dir / session
                if prefix.is_dir():
                    json_helper.safesave(prefix / "session.lock", data, indent=2)
        except Exception as e:
            logger.warning(f"could not write session.lock of {session} again: {e}")


def _move_cache(workspace: Workspace, moves: dict[str, str]) -> None:
    """Move each job's timing history to its new ID, merging those of jobs that merge."""
    cache = workspace.root / layout.CACHE / "jobs"
    for old, new in moves.items():
        src = cache / old[:2] / f"{old[2:]}.jsonl"
        if not src.exists():
            continue
        dest = cache / new[:2] / f"{new[2:]}.jsonl"
        dest.parent.mkdir(parents=True, exist_ok=True)
        lines = [line.replace(old, new) for line in src.read_text().splitlines(keepends=True)]
        if dest.exists():
            lines = [line for line in lines if '"what":"meta"' not in line.replace(" ", "")]
            with open(dest, "a") as fh:
                fh.writelines(lines)
        else:
            dest.write_text("".join(lines))
        src.unlink()
        with contextlib.suppress(OSError):
            src.parent.rmdir()
