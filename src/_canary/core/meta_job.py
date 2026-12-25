# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

from pathlib import Path
from typing import Any
from typing import Collection
from typing import Sequence

from .job import JobPhase
from .jobspec import JobSpec
from .jobspec import Mask
from .jobspec import SpecDependency
from .status import Category
from .status import Status

#: The ``file_path`` of a meta job, which has no file.
META_PATH = Path("memory")

WORST_FIRST = (Category.FAIL, Category.ABORTED, Category.NOTRUN, Category.PASS)


class MetaJob(JobSpec):
    """A job that stands for its dependencies.

    It has an ID, records and measurements (its ``attributes``), and a status that is theirs,
    but no file, and it never runs.  Each dependency is labeled with what brought it:
    ``tag=TAG`` or ``job=NAME``.
    """

    @classmethod
    def create(cls, root: Path, name: str) -> "MetaJob":
        """A meta job with no dependencies, in the workspace at *root*."""
        return cls(
            file_root=root,
            file_path=META_PATH,
            family=name,
            mask=Mask.masked("meta job"),
            attributes={"records": [], "measurements": {}},
        )

    def add(self, label: str, specs: Sequence[JobSpec]) -> None:
        """Depend on *specs*, brought by *label*."""
        edges = {dep.spec.id: dep for dep in self.dependencies}
        for spec in specs:
            if (dep := edges.get(spec.id)) is None:
                self.dependencies.append(SpecDependency(spec, when="always", labels=[label]))
            elif label not in dep.labels:
                dep.labels.append(label)

    def remove(self, label: str, specs: Sequence[JobSpec]) -> None:
        """Take *label* off the dependencies on *specs*, and drop those with no other."""
        ids = {spec.id for spec in specs}
        for dep in self.dependencies:
            if dep.spec.id in ids and label in dep.labels:
                dep.labels.remove(label)
        self.dependencies = [dep for dep in self.dependencies if dep.labels]

    def brought_by(self, label: str) -> list[JobSpec]:
        return [dep.spec for dep in self.dependencies if label in dep.labels]


def meta_status(
    jobs: int, results: Collection[dict[str, Any]], gone: int = 0, stale: int = 0
) -> tuple[JobPhase, Status]:
    """The phase and status of a meta job, from the latest *results* of the *jobs* below it:
    running until all have run, then done with the status of the worst.  The reason also
    counts the jobs below it whose file is *gone*, which are not among *jobs*, and the jobs
    among *jobs* that are *stale*: an upstream job ran again after them."""
    done = [row["status"] for row in results if row["state"].is_done()]
    reason = f"{len(done)} of {jobs} jobs have run"
    if failed := sum(status.category is not Category.PASS for status in done):
        reason += f", {failed} did not pass"
    if gone:
        reason += f", {gone} gone"
    if stale:
        reason += f", {stale} stale"
    if not results:
        return JobPhase.PENDING, Status(reason=reason)
    if len(done) < jobs:
        return JobPhase.RUNNING, Status(reason=reason)
    worst = min(done, key=lambda status: WORST_FIRST.index(status.category))
    return JobPhase.DONE, Status(worst.category, worst.outcome, reason, worst.code)
