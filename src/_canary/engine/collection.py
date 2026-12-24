# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Test collection: scan paths -> generators -> resolved JobSpecs, cached in the database."""

import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Callable
from typing import Literal

from .. import config
from ..core.jobspec import Mask
from ..core.jobspec import build_spec_id
from ..core.jobspec import short_id
from ..core.meta_job import MetaJob
from ..generation.collect import Collector
from ..generation.generate import Generator
from ..util import logging

if TYPE_CHECKING:
    from ..core.jobspec import JobSpec
    from ..persistence.database import WorkspaceDatabase

logger = logging.get_logger(__name__)


def collect_specs(
    root: Path,
    db: "WorkspaceDatabase",
    scanpaths: dict[str, list[str]],
    on_options: list[str] | None = None,
    parsing_policy: Literal["pedantic", "permissive"] | None = None,
    choose: Callable[[list["JobSpec"]], list["JobSpec"]] | None = None,
) -> list["JobSpec"]:
    """Find test generators in *scanpaths*, resolve their specs, and store them in *db*.

    With *choose*, only the specs it returns are stored and returned: it is given every
    spec resolved (a selection, whose kept specs include what they depend on).

    Args:
        root: Workspace root (generators resolve paths against it).
        db: Workspace database the specs are cached in.
        scanpaths: Dictionary of root paths to scan.
        on_options: Options used to filter tests by option.
        parsing_policy: How to handle parsing errors.
        choose: Which of the resolved specs to keep.

    Returns:
        A list of resolved JobSpecs.
    """
    collector = Collector()
    collector.add_scanpaths(scanpaths)
    collector.parsing_policy = parsing_policy
    collector.lock_options = list(on_options or [])
    generators = collector.run()
    scanned = {Path(g.file).resolve() for g in generators}

    def stored_specs() -> list["JobSpec"]:
        return [
            spec
            for spec in db.load_specs()
            if not isinstance(spec, MetaJob) and Path(spec.file).resolve() not in scanned
        ]

    generator = Generator(
        generators,
        workspace=root,
        on_options=on_options or [],
        stored_specs=stored_specs,
        stored_files=db.spec_files,
    )
    resolved = generator.run()
    check_stored_exec_paths(resolved, db, root)
    if generator.borrowed:
        # A borrowed upstream with no result has nothing to supply, so it runs too.
        never_run = {
            p.id for p in db.get_partial_specs() if p.id in generator.borrowed and p.started_at <= 0
        }
        for spec in resolved:
            if spec.id in never_run:
                spec.mask = Mask.unmasked()
    logger.trace(
        f"collect_specs: {len(generators)} generator(s) -> {len(resolved)} spec(s), "
        f"on_options={on_options} policy={parsing_policy}"
    )
    if choose is not None:
        resolved = choose(resolved)
    pm = logger.progress_monitor("[bold]Caching[/] test specs")
    db.put_specs([spec for spec in resolved if spec.id not in generator.borrowed])
    pm.done()
    mask_stale_specs(db, scanpaths, found=scanned)
    return resolved


def check_stored_exec_paths(
    specs: list["JobSpec"], db: "WorkspaceDatabase", workspace: Path | str
) -> None:
    """Fail if a spec would run in the directory of a different stored spec.

    The generator only compares the specs it generated; a job collected earlier through
    another root can hold the same default directory (``A/spam.pyt`` named from ``A``
    and ``A/B/C/spam.pyt`` named from ``A/B/C``).  Stored specs regenerated here, or
    whose file is gone, do not count.

    A stored spec whose file is the spec's own, recorded at another path (*workspace*, the
    ``.canary`` directory, mounted elsewhere by a canary whose IDs depended on it), and
    that ``canary reindex --ids`` would give the spec's ID, is the same job under another
    ID: collecting it would leave its name naming both.
    """
    ids = {spec.id for spec in specs}
    stored = db.spec_exec_paths()
    rules = [(rule["from"], rule["to"]) for rule in config.get("paths:remap") or []]
    place = db.placer(Path(workspace).parent, rules)
    clashes: list[tuple["JobSpec", Path]] = []
    others: list[tuple["JobSpec", str, Path]] = []
    for spec in specs:
        for id, source in stored.get(str(spec.exec_dir), []):
            if id in ids:
                continue
            if place(source) == Path(spec.file) or _same_file(source, Path(spec.file)):
                if _migrates_to(db, id, place) == spec.id:
                    others.append((spec, id, source))
                    continue
            if source.exists():
                clashes.append((spec, source))
    if others:
        logger.error("Test files already collected under other IDs, from another path")
        for spec, id, source in others:
            logger.log(
                logging.EMIT,
                f"  - {spec.display_name()} ({short_id(spec.id)}): {spec.file}\n"
                f"    was {short_id(id)}: {source}",
                extra={"prefix": ""},
            )
        raise ValueError(
            "the workspace's job IDs depended on where it was mounted; give them one ID with "
            "`canary reindex --ids` (see --dry-run first), then run again"
        )
    if not clashes:
        return
    logger.error("Test exec paths already used by previously collected tests")
    for spec, other in clashes:
        logger.error(f"{spec.exec_dir}:")
        logger.log(logging.EMIT, f"  - {spec.display_name()}: {spec.file}", extra={"prefix": ""})
        logger.log(logging.EMIT, f"  - {other}", extra={"prefix": ""})
    raise ValueError("Duplicate test exec paths in test suite")


def _migrates_to(db: "WorkspaceDatabase", id: str, place: Callable[[Path], Path]) -> str | None:
    """The ID ``canary reindex --ids`` would give the stored spec *id*."""
    specs = db.load_specs([id])
    if not specs:
        return None
    spec = specs[0]
    return build_spec_id(spec.family, place(Path(spec.file)), **spec.id_parameters())


def _same_file(a: Path, b: Path) -> bool:
    try:
        return a.samefile(b)
    except OSError:
        return False


#: The start of a stale spec's mask reason.
STALE_REASON = "stale"


def mask_stale_specs(
    db: "WorkspaceDatabase", scanpaths: dict[str, list[str]], found: set[Path] | None = None
) -> list[str]:
    """Mask the stored specs under *scanpaths* whose test file no longer exists.

    A spec whose file exists is left alone: that a collect did not generate it says
    nothing, since what a file generates depends on the ``-o`` and plugin options.
    *found*, the (resolved) files this collect generated from, are not looked for again.
    Returns the IDs masked (see :func:`mask_missing`).
    """
    prefixes: set[Path] = set()
    for root, paths in scanpaths.items():
        if not os.path.isdir(root):  # git@ROOT and the like name no directory
            continue
        base = Path(root).resolve()
        prefixes.update([base / p.partition("::")[0] for p in paths] if paths else [base])
    if not prefixes:
        return []
    found = found or set()
    real_roots: dict[Path, Path] = {}
    candidates: dict[str, Path] = {}
    for id, file_root, file_path in db.spec_sources():
        if (real_root := real_roots.get(file_root)) is None:
            real_root = real_roots[file_root] = file_root.resolve()
        file = real_root / file_path
        if file not in found and (file in prefixes or not prefixes.isdisjoint(file.parents)):
            candidates[id] = file
    gone = missing_files(set(candidates.values()))
    ids = [id for id, file in candidates.items() if file in gone]
    if not ids:
        return []
    return mask_missing(db, db.load_specs(ids))


def mask_missing(db: "WorkspaceDatabase", specs: list["JobSpec"]) -> list[str]:
    """Mask, in *specs* and in *db*, the specs whose test file no longer exists.

    Such a spec keeps its results and is shown, with the reason, but never runs; if its
    file comes back, collecting it stores the same ID unmasked.  Returns the IDs masked.
    """
    specs = [spec for spec in specs if not isinstance(spec, MetaJob)]
    gone = missing_files({Path(spec.file) for spec in specs if not _is_stale(spec)})
    stale = [spec for spec in specs if Path(spec.file) in gone and not _is_stale(spec)]
    for spec in stale:
        spec.mask = Mask.masked(f"{STALE_REASON}: {spec.file_path} no longer exists")
    if stale:
        db.put_specs(stale)
        logger.info(f"[bold]Masked[/] {len(stale)} test(s) whose file no longer exists")
    return [spec.id for spec in stale]


def missing_files(files: set[Path]) -> set[Path]:
    """The *files* that do not exist, looked for in parallel (a stat apiece is seconds on
    a network filesystem for a large suite)."""
    if len(files) < 64:
        return {f for f in files if not f.exists()}
    ordered = list(files)
    with ThreadPoolExecutor(max_workers=8) as executor:
        exists = list(executor.map(os.path.exists, ordered, chunksize=256))
    return {f for f, e in zip(ordered, exists) if not e}


def _is_stale(spec: "JobSpec") -> bool:
    return bool(spec.mask and (spec.mask.reason or "").startswith(STALE_REASON + ":"))
