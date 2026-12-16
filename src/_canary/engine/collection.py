# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Test collection: scan paths -> generators -> resolved JobSpecs, cached in the database."""

from pathlib import Path
from typing import TYPE_CHECKING
from typing import Callable
from typing import Literal

from ..core.jobspec import Mask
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
        return [spec for spec in db.load_specs() if Path(spec.file).resolve() not in scanned]

    generator = Generator(
        generators,
        workspace=root,
        on_options=on_options or [],
        stored_specs=stored_specs,
        stored_files=db.spec_files,
    )
    resolved = generator.run()
    check_stored_exec_paths(resolved, db)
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
    return resolved


def check_stored_exec_paths(specs: list["JobSpec"], db: "WorkspaceDatabase") -> None:
    """Fail if a spec would run in the directory of a different stored spec.

    The generator only compares the specs it generated; a job collected earlier through
    another root can hold the same default directory (``A/spam.pyt`` named from ``A``
    and ``A/B/C/spam.pyt`` named from ``A/B/C``).  Stored specs regenerated here, or
    whose file is gone, do not count.
    """
    ids = {spec.id for spec in specs}
    stored = db.spec_exec_paths()
    clashes: list[tuple["JobSpec", Path]] = []
    for spec in specs:
        hit = stored.get(str(spec.exec_dir))
        if hit is not None and hit[0] not in ids and hit[1].exists():
            clashes.append((spec, hit[1]))
    if not clashes:
        return
    logger.error("Test exec paths already used by previously collected tests")
    for spec, other in clashes:
        logger.error(f"{spec.exec_dir}:")
        logger.log(logging.EMIT, f"  - {spec.display_name()}: {spec.file}", extra={"prefix": ""})
        logger.log(logging.EMIT, f"  - {other}", extra={"prefix": ""})
    raise ValueError("Duplicate test exec paths in test suite")
