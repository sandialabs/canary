# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""``canary.get_instance()`` reads the lock with ``read_lock``, which builds each job in it as
a ``StoredJob``.

The instance it gives must be the one a full ``Job`` read of the same lock gives, for every
kind of job and for locks from before the ``upstream`` table, and in a process canary
started, reading it must not start the configuration or the plugins.
"""

import dataclasses
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from _canary.core import testinst
from _canary.core.job import StoredJob
from _canary.testing import run_in_process
from _canary.util import json_helper

UP = """\
import sys
import canary
canary.directives.parameterize("n", (1, 2))
canary.directives.copy("input.txt")
canary.directives.baseline(src="out.txt", dst="out.base.txt")
canary.directives.keywords("up")
canary.directives.aggregate()
def test():
    inst = canary.get_instance()
    open("out.txt", "w").write(str(inst.parameters))
if __name__ == "__main__":
    sys.exit(test())
"""

DOWN = """\
import sys
import canary
canary.directives.depends_on("up.n=1")
canary.directives.set_attribute(owner="me")
def test():
    assert [dep.name for dep in canary.get_instance().dependencies] == ["up.n=1"]
if __name__ == "__main__":
    sys.exit(test())
"""


@pytest.fixture(scope="module")
def locks(tmp_path_factory) -> list[Path]:
    root = tmp_path_factory.mktemp("read_lock")
    (root / "up.pyt").write_text(UP)
    (root / "down.pyt").write_text(DOWN)
    (root / "input.txt").write_text("input\n")
    cp = run_in_process(root, "run", "-w", ".")
    assert cp.returncode == 0, cp.stderr
    found = sorted((root / ".canary" / "sessions").glob("*/*/testcase.lock"))
    assert len(found) == 4  # up.n=1, up.n=2, their aggregate, down
    return found


def _full_instance(lock: Path, text: str | None = None) -> testinst.TestInstance:
    """The instance as ``load_instance`` built it before ``read_lock``: from a ``Job``."""
    job = json_helper.loads(lock.read_text() if text is None else text)
    testinst.resolve_spaces(job, lock)
    return testinst.from_job(job)


def _stored_instance(lock: Path, text: str | None = None) -> testinst.TestInstance:
    job = testinst.read_lock(lock.read_text() if text is None else text)
    testinst.resolve_spaces(job, lock)
    return testinst.from_job(job)


def _doc(instance: testinst.TestInstance) -> str:
    """*instance*, every field and every dependency's, as text to compare."""

    def plain(o: object) -> object:
        if hasattr(o, "__serialize__"):
            return o.__serialize__()  # ty: ignore[not-callable]
        if hasattr(o, "items"):
            return dict(o.items())  # ty: ignore[not-callable]
        return repr(o)

    return json.dumps(dataclasses.asdict(instance), sort_keys=True, default=plain)


def _nested(text: str) -> str:
    """*text*, a lock, in the form written before the ``upstream`` table: each dependency
    holds its whole upstream job."""
    doc = json.loads(text)
    table = doc.pop("upstream", {})

    def nest(job: dict) -> dict:
        for dep in job.get("dependencies", []):
            upstream = dict(table[dep["job"]["id"]])
            upstream["__type__"] = "_canary.core.job::Job"
            dep["job"] = nest(upstream)
        return job

    return json.dumps(nest(doc))


def test_every_kind_of_job_reads_the_same_as_a_full_job(locks):
    kinds = set()
    for lock in locks:
        full, stored = _full_instance(lock), _stored_instance(lock)
        assert _doc(stored) == _doc(full), lock.parent.name
        kinds.add(type(stored).__name__)
        kinds.update("dependencies" for _ in stored.dependencies[:1])
        kinds.update("baseline" for _ in stored.baseline[:1])
        kinds.update("sources" for _ in stored.sources)
    assert kinds >= {"TestInstance", "TestMultiInstance", "dependencies", "baseline", "sources"}


def test_a_lock_that_nests_its_upstream_jobs_reads_the_same(locks):
    nested = [lock for lock in locks if json.loads(lock.read_text()).get("upstream")]
    assert nested
    for lock in nested:
        text = _nested(lock.read_text())
        assert "upstream" not in json.loads(text)
        assert _doc(_stored_instance(lock, text)) == _doc(_full_instance(lock, text))


def test_the_job_and_its_upstreams_are_stored_jobs(locks):
    for lock in locks:
        job = testinst.read_lock(lock.read_text())
        assert isinstance(job, StoredJob)
        assert all(isinstance(dep.job, StoredJob) for dep in job.dependencies)


def test_get_instance_starts_neither_the_configuration_nor_the_plugins(locks):
    lock = next(lock for lock in locks if lock.parent.name == "down")
    code = (
        "import sys, canary\n"
        f"inst = canary.get_instance({str(lock)!r})\n"
        "import _canary.config\n"
        "plugins = ('canary_hpc', 'canary_vvtest', 'canary_cmake', 'jsonschema')\n"
        "print(inst.name, _canary.config.is_loaded(), sorted(m for m in sys.modules"
        " if m.split('.')[0] in plugins))\n"
    )
    env = os.environ.copy()
    env.pop("CANARY_LOCKFILE", None)
    env.pop("CANARYCFGFILE", None)
    # canary gives a job's process its configuration this way (Job.set_runtime_env)
    snapshot = "from _canary import config; config.ensure_loaded(); print(config.serialize())"
    env["CANARYCFG64"] = subprocess.run(
        [sys.executable, "-c", snapshot], capture_output=True, text=True, check=True, env=env
    ).stdout.strip()
    cp = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, env=env
    )
    assert cp.stdout.split() == ["down", "False", "[]"], cp.stdout + cp.stderr
