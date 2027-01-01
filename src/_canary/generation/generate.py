# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""
Canary Generate Pipeline
========================

This module implements the generateion lifecycle for converting generator output into fully resolved
test specs. The central orchestrator is the ``Generator`` object, which progresses through
validation, resolution, and finally hook-driven post-processing.

The ``canary_generate(generator)`` function coordinates the entire process using Pluggy hooks.  Plugins
may observe or modify the generate at specific stages.

Flow Diagram
------------

The following diagram illustrates the full lifecycle::

  Generator(s)
    Produces [Un]resolved test specs
                      ↓
  Generator(generators)
    Generate JobSpecIR from generator outputs
                      ↓
  canary_generate(generators)
  • pluginmanager.hook.canary_generate_start()
  • generator.run()
    • validate(...)
    • resolve(...)
  • pluginmanager.hook.canary_generate_modifiyitems()
  • pluginmanager.hook.canary_generate_report()
  → generator.resolved_specs()

"""

import sys
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Callable
from typing import Iterable

if TYPE_CHECKING:
    pass

from .. import config
from ..core.jobspec import JobSpec
from ..core.jobspec import Mask
from ..core.resolve_dependency import UnresolvedDependenciesErrors
from ..core.resolve_dependency import resolve
from ..plugins.hookspec import hookimpl
from ..util import logging
from ..util.multiprocessing import starmap
from ..util.string import pluralize
from .collect import prelocked_specs
from .generator import worker_init

if TYPE_CHECKING:
    from ..core.jobspec_ir import JobSpecIR
    from .generator import AbstractTestGenerator


logger = logging.get_logger(__name__)


class Generator:
    def __init__(
        self,
        generators: list["AbstractTestGenerator"],
        workspace: Path,
        on_options: Iterable[str] = (),
        stored_specs: Callable[[], list["JobSpec"]] | None = None,
        stored_files: Callable[[list[str]], dict[str, tuple[Path, Path]]] | None = None,
    ) -> None:
        self.generators = generators
        self.workspace = workspace
        self.on_options = list(on_options)
        # Specs already known from files outside this scan; tried when a dependency
        # does not resolve among the generated specs.
        self.stored_specs = stored_specs
        self.stored_files = stored_files
        self.borrowed: set[str] = set()
        self.specs: list["JobSpec"] = []
        self.ready: bool = False

    def run(self) -> list["JobSpec"]:
        pm = logger.progress_monitor("[bold]Generating[/] test specs from generators")
        config.pluginmanager.hook.canary_generate_start(generator=self)
        irs: list["JobSpecIR | JobSpec"] = generate_jobspecs(self.generators, self.on_options)
        pm.done()
        if self.stored_files is not None:
            irs = keep_stored_files(irs, self.stored_files([ir.id for ir in irs]))
        self.validate(irs)
        pm = logger.progress_monitor("[bold]Resolving[/] test spec dependencies")
        self.specs = self.resolve(irs)
        self.ready = True
        pm.done()
        config.pluginmanager.hook.canary_generate_modifyitems(generator=self)
        config.pluginmanager.hook.canary_generate_report(generator=self)
        return self.specs

    def validate(self, specs: list["JobSpecIR | JobSpec"]) -> None:

        # Detect duplicate tests and exec paths
        pm = logger.progress_monitor("[bold]Searching[/] for duplicated tests")
        counts: dict[str, int] = {}
        for spec in specs:
            counts[spec.id] = counts.get(spec.id, 0) + 1

        duplicate_ids = {id for id, count in counts.items() if count > 1}
        if duplicate_ids:
            duplicates: dict[str, list["JobSpecIR | JobSpec"]] = {}
            for id in duplicate_ids:
                duplicates.setdefault(id, []).extend([_ for _ in specs if _.id == id])
            logger.error("Duplicate test IDs generated for the following test cases")
            for id, dspecs in duplicates.items():
                logger.error(f"{id}:")
                for spec in dspecs:
                    logger.log(
                        logging.EMIT,
                        f"  - {spec.display_name()}: {spec.file_path}",
                        extra={"prefix": ""},
                    )
            raise ValueError("Duplicate test IDs in test suite")

        pm.done()
        return None

    def resolve(self, arg_specs: list["JobSpecIR | JobSpec"]) -> list["JobSpec"]:
        try:
            specs = resolve(arg_specs)
        except UnresolvedDependenciesErrors:
            stored = self.stored_specs() if self.stored_specs else []
            if not stored:
                raise
            specs = self.resolve_against_stored(arg_specs, stored)
        counts: dict[str, int] = {}
        for spec in specs:
            counts[str(spec.exec_dir)] = counts.get(str(spec.exec_dir), 0) + 1
        dup_exec_paths = {ep for ep, count in counts.items() if count > 1}
        if dup_exec_paths:
            duplicates: dict[str, list["JobSpecIR | JobSpec"]] = {}
            for exec_path in dup_exec_paths:
                duplicates.setdefault(exec_path, []).extend(
                    [_ for _ in specs if str(_.exec_dir) == exec_path]
                )
            logger.error("Duplicate test exec paths generated for the following test cases")
            for exec_path, dspecs in duplicates.items():
                logger.error(f"{exec_path}:")
                for spec in dspecs:
                    logger.log(
                        logging.EMIT,
                        f"  - {spec.display_name()}: {spec.file_path}",
                        extra={"prefix": ""},
                    )
            raise ValueError("Duplicate test exec paths in test suite")
        return specs

    def resolve_against_stored(
        self, arg_specs: list["JobSpecIR | JobSpec"], stored: list["JobSpec"]
    ) -> list["JobSpec"]:
        """Resolve *arg_specs* with *stored* as extra dependency targets.

        Only the stored specs the generated ones depend on (transitively) are kept.  They
        are masked: like the upstreams of a rerun, they supply their existing results.
        """
        own = {spec.id for spec in arg_specs}
        # A stored copy of a job generated here (its file since moved) is not a second job.
        specs = resolve([*arg_specs, *(spec for spec in stored if spec.id not in own)])
        by_id = {spec.id: spec for spec in specs}
        stack = [by_id[id] for id in own]
        while stack:
            for dep in stack.pop().dependencies:
                if dep.spec.id not in own and dep.spec.id not in self.borrowed:
                    self.borrowed.add(dep.spec.id)
                    stack.append(dep.spec)
        for id in self.borrowed:
            by_id[id].mask = Mask.upstream()
        logger.debug(f"Resolved dependencies on {len(self.borrowed)} spec(s) from other files")
        return [spec for spec in specs if spec.id in own or spec.id in self.borrowed]


def keep_stored_files(
    specs: list["JobSpecIR | JobSpec"], stored: dict[str, tuple[Path, Path]]
) -> list["JobSpecIR | JobSpec"]:
    """Give each already-collected spec the ``file_root`` and ``file_path`` it was stored with.

    The first collection of a job fixes them, and with them its default exec and view
    paths, so naming the file through a narrower or wider directory later does not move
    the job.  A stored root that no longer leads to the same file (the tree moved) is
    dropped for the new one.
    """
    kept: list["JobSpecIR | JobSpec"] = []
    for spec in specs:
        found = stored.get(spec.id)
        if found is None or found == (spec.file_root, spec.file_path):
            kept.append(spec)
            continue
        root, path = found
        if not _same_file(root / path, spec.file_root / spec.file_path):
            kept.append(spec)
        elif isinstance(spec, JobSpec):
            kept.append(spec.with_file(root, path))
        else:
            spec.file_root, spec.file_path = root, path
            kept.append(spec)
    return kept


def _same_file(a: Path, b: Path) -> bool:
    try:
        return a.samefile(b)
    except OSError:
        return False


@hookimpl
def canary_generate_report(generator: Generator) -> None:
    nc, ng = len(generator.specs), len(generator.generators)
    logger.info("[bold]Generated[/] %d test specs from %d generators" % (nc, ng))
    excluded = [spec for spec in generator.specs if spec.mask]
    if excluded:
        import rich.box
        from rich.console import Console
        from rich.table import Table

        from ..util.rich import markup

        n = len(excluded)
        logger.info("[bold]Excluded[/] %d test %s during generation" % (n, pluralize("spec", n)))
        table = Table(show_header=True, header_style="bold", box=rich.box.SIMPLE_HEAD)
        table.add_column("Reason", no_wrap=False)
        table.add_column("Count", justify="right")
        reasons: dict[str | None, list["JobSpec"]] = {}
        for spec in excluded:
            reasons.setdefault(spec.mask.reason, []).append(spec)
        keys = sorted(reasons, key=lambda x: len(reasons[x]))
        for key in reversed(keys):
            reason = key if key is None else key.lstrip()
            table.add_row(markup(reason or ""), str(len(reasons[key])))
        console = Console(file=sys.stderr, emoji=False)
        console.print(table)


def generate_from_one(
    file: "AbstractTestGenerator", on_options: list[str] | None
) -> list["JobSpecIR | JobSpec"]:
    return list(file.lock(on_options=on_options))


def generate_jobspecs(
    generators: list["AbstractTestGenerator"], on_options: list[str]
) -> list["JobSpecIR | JobSpec"]:
    """Lock *generators*, in order, reusing the specs collection already locked."""
    prelocked = [prelocked_specs(g, on_options) for g in generators]
    pending = [g for g, group in zip(generators, prelocked) if group is None]
    # Measured on 96 cores: the pool's startup outweighs the work below ~1000 generators.
    parallel = not config.get("debug") and len(pending) >= 1000
    fill = iter(lock_each(pending, on_options, parallel) if pending else [])
    specs: list["JobSpecIR | JobSpec"] = []
    for group in prelocked:
        specs.extend(next(fill) if group is None else group)
    return specs


def lock_each(
    generators: list["AbstractTestGenerator"], on_options: list[str], parallel: bool
) -> list[list["JobSpecIR | JobSpec"]]:
    """The specs of each generator, in a worker pool if *parallel*."""
    if not parallel:
        return [generate_from_one(g, on_options) for g in generators]
    return starmap(
        generate_from_one,
        [(g, on_options) for g in generators],
        initializer=worker_init,
        initargs=(config.snapshot(),),
        inherit=True,
    )


def generate_jobspecs_parallel(
    generators: list["AbstractTestGenerator"], on_options: list[str]
) -> list["JobSpecIR | JobSpec"]:
    return [spec for group in lock_each(generators, on_options, True) for spec in group]


def generate_jobspecs_serial(
    generators: list["AbstractTestGenerator"], on_options: list[str]
) -> list["JobSpecIR | JobSpec"]:
    return [spec for group in lock_each(generators, on_options, False) for spec in group]
