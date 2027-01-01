# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Tests for PYT directive parsing, model building, and spec locking.

Exercises canary_pyt.pyt internals: PYTModel, PYTLoader, PYTAdapter,
PYTLockEmitter.  These are unit tests of the pyt generator layer, not of the
higher-level collection pipeline.
"""

import os
import sys

import pytest

import canary_pyt.pyt as pyt
from _canary.core.jobspec import BaselineCopyAction
from _canary.core.jobspec_ir import DependencySelector
from _canary.util.filesystem import working_dir


def write(path: str, text: str) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def make_model_and_apply(path: str = "test.pyt") -> pyt.PYTModel:
    m = pyt.PYTModel(".", path)
    calls = pyt.PYTLoader(file=m.file).parse()
    pyt.PYTAdapter(m).apply(calls)
    return m


def lock_file(path: str, *, on_options=None):
    m = make_model_and_apply(path)
    return pyt.PYTLockEmitter().lock(m, on_options=on_options or [])


def test_parameterize_with_analyze_expands_cases(tmpdir):
    """Parameterize + analyze: N×M leaf cases plus one multi-case analyze spec."""
    with working_dir(tmpdir.strpath, create=True):
        write(
            "test.pyt",
            """
import canary_pyt
canary_pyt.directives.name('baz')
canary_pyt.directives.analyze()
canary_pyt.directives.owner('me')
canary_pyt.directives.keywords('test', 'unit')
canary_pyt.directives.parameterize('cpus', (1, 2, 3), when="options='baz'")
canary_pyt.directives.parameterize('a,b,c', [(1, 11, 111), (2, 22, 222), (3, 33, 333)])
""",
        )

        specs = lock_file("test.pyt", on_options=["baz"])

        # 3 cpus * 3 abc = 9 + analyze parent = 10
        assert len(specs) == 10
        assert specs[-1].attributes.get("multicase") is True
        assert "paramsets" in specs[-1].attributes


def test_parameterize_type_legacy_aliases_match_strings(tmpdir):
    """``canary.*_parameter_space`` and ``canary_pyt.enums`` are the type strings."""
    with working_dir(tmpdir.strpath, create=True):
        write(
            "new.pyt",
            """
import canary_pyt
canary_pyt.directives.parameterize('a,b', [(0, 5, 1), (0, 1, 1)], type="centered")
canary_pyt.directives.parameterize('c,d', [(0, 1), (5, 6)], type="random", samples=2)
""",
        )
        write(
            "old.pyt",
            """
import canary
import canary_pyt
from canary_pyt import enums
canary_pyt.directives.parameterize(
    'a,b', [(0, 5, 1), (0, 1, 1)], type=canary.centered_parameter_space
)
canary_pyt.directives.parameterize(
    'c,d', [(0, 1), (5, 6)], type=enums.random_parameter_space, samples=2
)
""",
        )
        new = [s.parameters for s in lock_file("new.pyt")]
        old = [s.parameters for s in lock_file("old.pyt")]
        assert len(new) == 5 * 2
        assert old == new


def test_parameterize_unknown_type_raises(tmpdir):
    with working_dir(tmpdir.strpath, create=True):
        write(
            "test.pyt",
            """
import canary_pyt
canary_pyt.directives.parameterize('a', (1, 2), type="grid")
""",
        )
        with pytest.raises(ValueError, match="type must be one of 'list', 'centered', 'random'"):
            make_model_and_apply("test.pyt")


def test_keywords_when_options_filter(tmpdir):
    """keywords(when=...) conditionally adds keyword based on active options."""
    with working_dir(tmpdir.strpath, create=True):
        write(
            "test.pyt",
            """
import canary_pyt
canary_pyt.directives.keywords('always')
canary_pyt.directives.keywords('opt', when="options='x'")
canary_pyt.directives.keywords('p2', when={"parameters": "p=2"})
canary_pyt.directives.parameterize('p', (1, 2))
""",
        )

        specs = lock_file("test.pyt", on_options=["x"])
        assert len(specs) == 2

        k1 = [s.keywords for s in specs if s.parameters["p"] == 1][0]
        k2 = [s.keywords for s in specs if s.parameters["p"] == 2][0]

        assert "always" in k1 and "opt" in k1 and "p2" not in k1
        assert "always" in k2 and "opt" in k2 and "p2" in k2


def test_exclusive_and_skipif_mask_spec(tmpdir):
    """exclusive() and skipif(True) both produce masked specs."""
    with working_dir(tmpdir.strpath, create=True):
        write(
            "test.pyt",
            """
import canary_pyt
canary_pyt.directives.exclusive(when="options='x'")
canary_pyt.directives.enable(False, when="options='disable'")
canary_pyt.directives.skipif(True, reason="skip")
""",
        )

        s1 = lock_file("test.pyt", on_options=["x"])[0]
        assert s1.exclusive is True
        assert bool(s1.mask) is True  # skipif masks

        s2 = lock_file("test.pyt", on_options=["disable"])[0]
        assert bool(s2.mask) is True


def test_copy_baseline_artifact_parameter_substitution(tmpdir):
    """${P} / {p} substitution in copy/baseline/artifact paths uses parameter values."""
    with working_dir(tmpdir.strpath, create=True):
        write("in_2.txt", "data\n")
        write(
            "test.pyt",
            """
import canary_pyt
canary_pyt.directives.parameterize('p', (2,))
canary_pyt.directives.copy(src='in_${P}.txt', dst='out_{p}.txt')
canary_pyt.directives.baseline(src='a_{p}.exo', dst='b_${P}.exo')
canary_pyt.directives.artifact('art_{p}.txt', save_on='always')
""",
        )

        s = lock_file("test.pyt")[0]

        asset = s.assets[0]
        assert asset.src.name == "in_2.txt"
        assert asset.dst == "out_2.txt"

        b = s.baseline[0]
        assert isinstance(b, BaselineCopyAction)
        assert b.src.name == "a_2.exo"
        assert b.dst == "b_2.exo"

        assert any(a.pattern == "art_2.txt" for a in s.artifacts)


def test_depends_on_with_when_condition(tmpdir):
    """depends_on(when=...) only adds dependency to matching parameter variants."""
    with working_dir(tmpdir.strpath, create=True):
        write(
            "test.pyt",
            """
import canary_pyt
canary_pyt.directives.depends_on('foo_${x}', expect=1, result='success', when={'parameters': 'x=1'})
canary_pyt.directives.parameterize('x', (1, 2))
""",
        )

        specs = lock_file("test.pyt")

        s1 = [s for s in specs if s.parameters["x"] == 1][0]
        s2 = [s for s in specs if s.parameters["x"] == 2][0]

        assert len(s1.dependencies) == 1
        assert isinstance(s1.dependencies[0], DependencySelector)
        assert s1.dependencies[0].pattern == "foo_1"

        assert len(s2.dependencies) == 0


def test_load_module_prepends_modulepath(tmpdir, monkeypatch):
    """load_module(use=...) prepends the given path to MODULEPATH."""
    with working_dir(tmpdir.strpath, create=True):
        write(
            "test.pyt",
            """
import canary_pyt
canary_pyt.directives.load_module('gcc', use='/m')
""",
        )
        monkeypatch.setenv("MODULEPATH", "/a:/b")

        s = lock_file("test.pyt")[0]
        assert s.environment["MODULEPATH"].startswith("/m:")
        assert "gcc" in (s.modules or [])


def test_xfail_sets_xstatus_code(tmpdir):
    """xfail(code=N) stores the expected-failure exit code on the spec."""
    with working_dir(tmpdir.strpath, create=True):
        write(
            "test.pyt",
            """
import canary_pyt
canary_pyt.directives.xfail(code=7)
""",
        )
        s = lock_file("test.pyt")[0]
        assert s.xstatus == 7


def test_xdiff_sets_nonzero_xstatus(tmpdir):
    """xdiff() stores a nonzero expected-diff exit code on the spec."""
    with working_dir(tmpdir.strpath, create=True):
        write(
            "test2.pyt",
            """
import canary_pyt
canary_pyt.directives.xdiff()
""",
        )
        s2 = lock_file("test2.pyt")[0]
        assert s2.xstatus != 0


def test_preload_and_source_stored_on_spec(tmpdir):
    """preload() and source() populate the corresponding spec fields."""
    with working_dir(tmpdir.strpath, create=True):
        write(
            "test.pyt",
            """
import canary_pyt
canary_pyt.directives.preload('setup.sh')
canary_pyt.directives.source('rc.sh')
""",
        )

        s = lock_file("test.pyt")[0]
        assert s.preload == "setup.sh"
        # A relative rc file is resolved against the test file's directory.
        assert s.rcfiles == [os.path.join(os.getcwd(), "rc.sh")]


def test_execution_path_overrides_exec_path(tmpdir):
    """execution_path() sets the job's exec_path on the locked spec."""
    with working_dir(tmpdir.strpath, create=True):
        write(
            "test.pyt",
            """
import canary_pyt
canary_pyt.directives.execution_path('custom/exec/dir')
""",
        )

        s = lock_file("test.pyt")[0]
        assert s.exec_path == "custom/exec/dir"


def test_execution_path_when_gated(tmpdir):
    """A when-gated execution_path() that does not match leaves exec_path unset."""
    with working_dir(tmpdir.strpath, create=True):
        write(
            "test.pyt",
            """
import canary_pyt
canary_pyt.directives.execution_path('gated/dir', when="options='never'")
""",
        )

        s = lock_file("test.pyt")[0]
        assert s.exec_path is None


def test_execution_path_expands_parameters(tmpdir):
    """execution_path() supports parameter template substitution."""
    with working_dir(tmpdir.strpath, create=True):
        write(
            "test.pyt",
            """
import canary_pyt
canary_pyt.directives.parameterize('a', (1, 2))
canary_pyt.directives.execution_path('run_{a}')
""",
        )

        specs = lock_file("test.pyt")
        exec_paths = sorted(s.exec_path for s in specs)
        assert exec_paths == ["run_1", "run_2"]


def test_default_command_uses_python_and_basename(tmpdir):
    """A plain .pyt file with no command directive runs via the Python interpreter."""
    with working_dir(tmpdir.strpath, create=True):
        write("test.pyt", "import canary\n")
        s = lock_file("test.pyt")[0]
        assert s.command == [sys.executable, "test.pyt"]


AGGREGATE_REQUIRES = """\
import sys
import canary
import canary_pyt
canary_pyt.directives.parameterize("x", [1, 2])
canary_pyt.directives.aggregate(requires="always")
def test():
    self = canary.get_instance()
    if isinstance(self, canary.TestMultiInstance):
        assert len(self.dependencies) == 2
    elif self.parameters.x == 2:
        raise canary.TestFailed("x=2")
if __name__ == "__main__":
    sys.exit(test())
"""


def test_aggregate_requires_runs_the_composite_job_on_that_condition(tmpdir):
    """aggregate(requires="always") runs the composite job after a failed child."""
    from _canary.testing import CanaryCommand

    with working_dir(tmpdir.strpath, create=True):
        write("a.pyt", AGGREGATE_REQUIRES)
        (composite,) = [s for s in lock_file("a.pyt") if s.dependencies]
        assert {d.when for d in composite.dependencies} == {"always"}
        cp = CanaryCommand("run")(".", check=False, capture_output=True, text=True)
    assert "2 pass, 1 failed" in cp.stdout + cp.stderr, cp.stdout + cp.stderr


@pytest.mark.parametrize("requires", ['["x"]', '"sometimes"'])
def test_aggregate_rejects_an_invalid_requires_at_load_time(tmpdir, requires):
    with working_dir(tmpdir.strpath, create=True):
        write(
            "a.pyt",
            "import canary_pyt\n"
            'canary_pyt.directives.parameterize("x", [1, 2])\n'
            f"canary_pyt.directives.aggregate(requires={requires})\n",
        )
        with pytest.raises(TypeError, match=r"aggregate\(requires=\.\.\.\)"):
            lock_file("a.pyt")


@pytest.mark.parametrize(
    "directive,message",
    [
        ("parameterize('cpus', [1, 0])", "cpus must be >= 1, got 0"),
        ("parameterize('a,nodes', [(1, -4)])", "nodes must be >= 1, got -4"),
        ("parameterize('gpus', [-1])", "gpus must be >= 0, got -1"),
        ("timeout(0)", "timeout must be > 0, got 0"),
        ("timeout('-1')", "timeout must be > 0, got -1"),
    ],
)
def test_a_count_or_timeout_that_is_too_small_is_an_error(tmpdir, directive, message):
    with working_dir(tmpdir.strpath, create=True):
        write("a.pyt", f"import canary_pyt\ncanary_pyt.directives.{directive}\n")
        with pytest.raises(ValueError, match=message):
            lock_file("a.pyt")
