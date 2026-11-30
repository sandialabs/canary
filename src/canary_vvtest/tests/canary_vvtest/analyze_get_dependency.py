# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Tests for looking up an analyze job's dependencies by parameter.

Each dependency's parameters also carry meta parameters (``cpus`` from ``np``), so lookups
by the ``PARAM_*`` tables alone must match on the parameters given, not on all of them.
"""

from pathlib import Path

import pytest

import _canary.config
from _canary.core.job import same_parameter
from _canary.core.testinst import from_job
from _canary.engine.engine import Engine
from _canary.engine.jobs import construct_jobs
from _canary.workspace.workspace import Workspace

DEMO = """\
# VVT: parameterize : bc = a b
# VVT: parameterize : ns,np = 1,1 2,2
# VVT: analyze : --analyze
import vvtest_util as vvt
"""


@pytest.fixture(autouse=True)
def isolated_config(tmp_path, monkeypatch):
    monkeypatch.delenv("CANARYCFG64", raising=False)
    monkeypatch.delenv("CANARYCFGFILE", raising=False)
    monkeypatch.setenv("CANARY_DISABLE_KB", "1")
    monkeypatch.chdir(tmp_path)

    with _canary.config.override():
        _canary.config.pluginmanager.ensure_loaded("canary_vvtest")
        yield


def analyze_job(tmp_path: Path):
    file = tmp_path / "dtn.vvt"
    file.write_text(DEMO)
    workspace = Workspace.create(tmp_path)
    specs = [s for s in Engine(workspace).collect({str(tmp_path): [file.name]}) if not s.mask]
    jobs = construct_jobs(workspace, specs, tmp_path / "session")
    return next(job for job in jobs if job.spec.attributes.get("multicase"))


def test_get_dependency_ignores_meta_parameters(tmp_path):
    job = analyze_job(tmp_path)
    instance = from_job(job)
    assert len(instance.dependencies) == 4
    for bc in ("a", "b"):
        for ns, np in (("1", 1), ("2", 2)):
            dep = instance.get_dependency(bc=bc, ns=ns, np=np)
            assert dep is not None
            assert dep.parameters["bc", "np", "cpus"] == (bc, np, np)
            dep_job = job.get_dependency(bc=bc, ns=ns, np=np)
            assert dep_job is not None and dep_job.spec.id == dep.id
    assert instance.get_dependency(bc="c") is None
    assert job.get_dependency("dtn", bc="a", np=2) is not None
    assert job.get_dependency("other", bc="a", np=2) is None


def test_get_dependency_compares_numbers_by_value(tmp_path):
    instance = from_job(analyze_job(tmp_path))
    dep = instance.get_dependency(bc="a", ns=2, np=2.0)
    assert dep is not None and dep.parameters["ns", "np"] == ("2", 2)


@pytest.mark.parametrize(
    "actual,wanted,same",
    [
        ("1", 1, True),
        (".1", 0.1, True),
        ("0.1", ".1", True),
        ("0.3", 0.1 * 3, True),
        ("1e-3", 0.001, True),
        (2, 2.0, True),
        ("0.1", 0.10001, False),
        ("a", "a", True),
        ("a", "b", False),
        ("1", True, False),
        ("nan", float("nan"), False),
    ],
)
def test_same_parameter(actual, wanted, same):
    assert same_parameter(actual, wanted) is same


def test_get_dependency_ambiguous_raises(tmp_path):
    job = analyze_job(tmp_path)
    with pytest.raises(ValueError, match="2 dependencies match"):
        from_job(job).get_dependency(bc="a")
    with pytest.raises(ValueError, match="4 dependencies match"):
        job.get_dependency("dtn")
