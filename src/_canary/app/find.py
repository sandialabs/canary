# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Find: the specs a pathspec generates and the filters select, without a workspace."""

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from ..core.rules import CaseRule
from ..engine.selection import filter_rules
from ..engine.selector import Selector
from ..generation.collect import Collector
from ..generation.generate import Generator
from ..generation.scanpaths import case_selectors
from ..util import logging
from ..util.misc import paused_gc
from .add import AddOptions
from .pathspec import resolve_scanpaths

if TYPE_CHECKING:
    from ..core.jobspec import JobSpec

logger = logging.get_logger(__name__)


@dataclass
class FindOptions(AddOptions):
    """Which test files to search (the current directory if neither paths nor a paths file
    is given), and which specs to keep."""


def find(options: FindOptions) -> list["JobSpec"]:
    """The specs *options* finds, by name: collected, generated and selected, not stored."""
    collector = Collector()
    collector.parsing_policy = options.parsing_policy
    collector.lock_options = list(options.on_options)
    default = [] if options.paths_file else ["."]
    scanpaths = resolve_scanpaths(options.pathspec or default, options.paths_file)
    logger.trace(f"find: {len(scanpaths)} root(s), specs not stored")
    collector.add_scanpaths(scanpaths)
    with paused_gc():
        generator = Generator(collector.run(), workspace=Path.cwd(), on_options=options.on_options)
        specs = generator.run()
        selector = Selector(specs, Path.cwd())
        for rule in filter_rules(**options.engine_filters()):
            selector.add_rule(rule)
        if cases := case_selectors(scanpaths):
            selector.add_rule(CaseRule.from_specs(specs, cases))
        selector.run()
    return sorted((spec for spec in specs if not spec.mask), key=lambda spec: spec.name)
