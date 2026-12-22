# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""
Selection Phase for Canary Test Execution
=========================================

This module implements the election stage of the Canary test lifecycle.  Selection applies a
sequence of rules to mask (exclude) test specifications based on resource availability,
user-defined criteria, and dependency relationships. The result of selection is a stable, filtered
list of ``JobSpec`` instances ready for execution.

Overview
--------

The selection flow is:

    selector = Selector(specs, workspace, rules)
    final_specs = canary_select(selector)

Selection performs three primary actions:

1. **Rule Evaluation** — Each ``JobSpec`` is evaluated against each
   ``Rule``. If any rule fails, the spec receives a ``Mask`` with the reason.

2. **Mask Propagation** — If a spec is masked, all specs depending on it are also masked.

``JobSpec`` instances.

Caching and Snapshots
---------------------

Selection results can be cached using ``SelectorSnapshot``. A snapshot includes:

* The stable hash of the input spec set
* A mapping of masked spec IDs to their reasons
* The serialized rule set
* A timestamp

Snapshots allow callers to determine whether cached selections remain valid
after a workspace changes.

Plugin Integration
------------------

Plugins participate in the selection lifecycle via:

* ``canary_select_start`` — Mutate or inspect the ``Selector`` before execution.
* ``canary_select_modifyitems`` — Adjust masked/unmasked items after rules run.
* ``canary_select_report`` — Emit reporting data after selection.

The built-in implementations of these hooks are in :mod:`_canary.plugins.selection`.

This keeps the selection engine deterministic while allowing flexible
extensibility.

"""

import dataclasses
import datetime
import hashlib
from collections import deque
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any
from typing import ClassVar
from typing import Generator
from typing import Iterable

from .. import config
from ..core.job_graph import make_job_graph
from ..core.jobspec import Mask
from ..core.jobspec_graph import make_spec_graph
from ..core.rules import Rule
from ..core.rules import RuntimeRule
from ..util import json_helper as json
from ..util import logging
from ..util.schema import validate

if TYPE_CHECKING:
    from ..core.job import Job
    from ..core.jobspec import JobSpec


logger = logging.get_logger(__name__)


@dataclasses.dataclass(frozen=True)
class SelectorSnapshot:
    """Serializable snapshot of a completed selection run.

    ``SelectorSnapshot`` represents the minimal state required to determine whether a cached
    selection result is still valid and, if so, to reconstruct the selected tests without fully
    re-running all rules.

    """

    spec_set_id: str
    masked: dict[str, str]
    rules: list[str]
    created_on: str

    def serialize(self) -> str:
        return json.dumps_min(dataclasses.asdict(self))

    schema: ClassVar[dict[str, Any]] = {
        "type": "object",
        "properties": {
            "spec_set_id": {"type": "string"},
            "masked": {"type": "object", "additionalProperties": {"type": "string"}},
            "rules": {"type": "array", "items": {"type": "string"}},
            "created_on": {"type": "string"},
        },
        "required": ["spec_set_id", "masked", "rules", "created_on"],
        "additionalProperties": False,
    }

    @classmethod
    def reconstruct(cls, serialized: str) -> "SelectorSnapshot":
        data = json.loads(serialized)
        validate(data, SelectorSnapshot.schema)
        return cls(**data)

    def is_compatible_with_specs(self, specs: list["JobSpec"]) -> bool:
        """Return True if the snapshot matches the current spec set."""
        return self.spec_set_id == Selector.spec_set_id(specs)

    def apply(self, specs: list["JobSpec"]) -> None:
        for spec in specs:
            if mask := self.masked.get(spec.id):
                spec.mask = Mask.masked(mask)


class Selector:
    """Apply rule-based masking to a set of resolved specifications.

    ``Selector`` is responsible for evaluating rules against each ``JobSpec``, propagating
    masks through dependency graphs, and finalizing the resulting test specifications.

    Args:
        specs: The list of ``JobSpec`` objects to select from.
        rules: Optional iterable of ``Rule`` instances.

    Attributes:
        specs: The input list of resolved specs.
        rules: The rule sequence applied during selection.
    """

    def __init__(self, specs: list["JobSpec"], workspace: Path, rules: Iterable[Rule] = ()):
        self.specs = specs
        self.workspace = workspace
        self.rules: list[Rule] = list(rules)
        self.masked: set[str] = set()

    def add_rule(self, rule: Rule) -> None:
        assert isinstance(rule, Rule)
        self.rules.append(rule)

    def iter_rules(self) -> Generator["Rule", None, None]:
        for _, rule in sorted(enumerate(self.rules), key=lambda x: (-x[1].priority, x[0])):
            yield rule

    def run(self) -> list["JobSpec"]:
        config.pluginmanager.hook.canary_select_start(selector=self)
        self.masked.clear()
        if self.rules:
            logger.info(f"[bold]Selecting[/] specs based on {len(self.rules)} rules")
            for spec in self.specs:
                if spec.mask:
                    continue
                for rule in self.iter_rules():
                    outcome = rule(spec)
                    if not outcome:
                        spec.mask = Mask.masked(outcome.reason or rule.default_reason)
                        self.masked.add(spec.id)
                        break
        self.propagate()
        config.pluginmanager.hook.canary_select_modifyitems(selector=self)
        config.pluginmanager.hook.canary_select_report(selector=self)
        kept = [spec for spec in self.specs if spec.id not in self.masked]
        names = ", ".join(type(rule).__name__ for rule in self.rules) or "none"
        logger.trace(f"selected {len(kept)} of {len(self.specs)} spec(s); rules: {names}")
        return kept

    def propagate(self) -> None:
        # Propagate masks.  An upstream mask keeps the spec's results, so dependents still run.
        queue = deque([spec for spec in self.specs if spec.mask and not spec.mask.is_upstream])
        spec_map: dict[str, "JobSpec"] = {spec.id: spec for spec in self.specs}
        graph = make_spec_graph(self.specs)
        dependents = graph.dependents_by_id
        while queue:
            masked = queue.popleft()
            for child_id in dependents[masked.id]:
                child = spec_map[child_id]
                if not child.mask:
                    child.mask = Mask.masked("One or more dependencies masked")
                    self.masked.add(child.id)
                    queue.append(child)

    @staticmethod
    def spec_set_id(specs: list["JobSpec"]) -> str:
        json_str = json.dumps_min(sorted([spec.id for spec in specs]))
        return hashlib.sha256(json_str.encode("utf-8")).hexdigest()

    def snapshot(self) -> SelectorSnapshot:
        spec_set_id = self.spec_set_id(self.specs)
        return SelectorSnapshot(
            spec_set_id=spec_set_id,
            masked={spec.id: spec.mask.reason for spec in self.specs if spec.mask.reason},
            rules=[r.serialize() for r in self.rules],
            created_on=datetime.datetime.now().isoformat(),
        )

    @classmethod
    def from_snapshot(
        cls, specs: list["JobSpec"], workspace: Path, snapshot: SelectorSnapshot
    ) -> "Selector":
        self = cls(specs, workspace)
        for serialized_rule in snapshot.rules:
            rule = Rule.reconstruct(serialized_rule)
            self.rules.append(rule)
        return self


class RuntimeSelector:
    """Apply rule-based masking to a set of test jobs."""

    def __init__(
        self, jobs: list["Job"], workspace: Path, rules: Iterable[RuntimeRule] = ()
    ) -> None:
        self.jobs = jobs
        self.workspace = workspace
        self.rules: list[RuntimeRule] = list(rules)
        self.masked: set[str] = set()

    def add_rule(self, rule: RuntimeRule) -> None:
        assert isinstance(rule, RuntimeRule)
        self.rules.append(rule)

    def iter_rules(self) -> Generator["RuntimeRule", None, None]:
        for _, rule in sorted(enumerate(self.rules), key=lambda x: (-x[1].priority, x[0])):
            yield rule

    def run(self) -> None:
        self.masked.clear()
        pm = logger.progress_monitor("[bold]Selecting[/] test jobs based on runtime environment")
        config.pluginmanager.hook.canary_rtselect_start(selector=self)
        yielding: set[str] = set()
        for job in self.jobs:
            if job.mask:
                continue
            for rule in self.iter_rules():
                outcome = rule(job)
                if not outcome:
                    job.mask = Mask.masked(reason=outcome.reason or rule.default_reason)
                    self.masked.add(job.id)
                    if rule.yields_to_upstream:
                        yielding.add(job.id)
                    break
        self.unmask_dependents_of_running(yielding)
        self.propagate()
        config.pluginmanager.hook.canary_rtselect_modifyitems(selector=self)
        for job in self.jobs:
            if not job.mask:
                job.state.reset()
                job.status.reset()
                job.timekeeper.reset()
                job.measurements.reset()
                job.records.clear()
        pm.done()
        config.pluginmanager.hook.canary_rtselect_report(selector=self)
        return

    def unmask_dependents_of_running(self, yielding: set[str]) -> None:
        """Unmask the jobs in *yielding* that depend, transitively, on a job that runs."""
        if not yielding:
            return
        job_map: dict[str, "Job"] = {job.id: job for job in self.jobs}
        dependents = make_job_graph(self.jobs).dependents_by_id
        queue = deque(job for job in self.jobs if not job.mask)
        unmasked = 0
        while queue:
            running = queue.popleft()
            for child_id in dependents[running.id]:
                if child_id in yielding:
                    yielding.discard(child_id)
                    self.masked.discard(child_id)
                    child = job_map[child_id]
                    child.mask = Mask.unmasked()
                    queue.append(child)
                    unmasked += 1
        logger.trace(f"rerun: {unmasked} dependent job(s) run because an upstream runs")

    def propagate(self) -> None:
        # Propagate skipped/broken tests
        queue = deque([c for c in self.jobs if c.mask and c.is_runnable()])
        job_map: dict[str, "Job"] = {job.id: job for job in self.jobs}
        graph = make_job_graph(self.jobs)
        dependents = graph.dependents_by_id
        # Each job masked here is excluded for the excluded job its masking began from.
        cause: dict[str, "Job"] = {job.id: job for job in queue}
        while queue:
            excluded = queue.popleft()
            for child_id in dependents[excluded.id]:
                child = job_map[child_id]
                if not child.mask:
                    root = cause[child.id] = cause[excluded.id]
                    reason = root.mask.reason or "excluded"
                    child.mask = Mask.masked(
                        reason=f"dependency {root.display_name()} excluded: {reason}"
                    )
                    self.masked.add(child.id)
                    queue.append(child)
        return
