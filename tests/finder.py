# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import os
from pathlib import Path

import pytest

import _canary.config as config
import canary
from _canary.core import execspace
from _canary.core import job as cj
from _canary.core import rules
from _canary.engine import selector as select
from _canary.generation import collect
from _canary.generation import generate
from _canary.generation.generate import Generator
from _canary.plugins.hookspec import hookimpl
from _canary.resource_pool.rpool import Outcome
from _canary.util.filesystem import mkdirp
from _canary.util.filesystem import working_dir
from _canary.util.rich import cstrip


def select_specs(
    specs,
    *,
    keyword_exprs=None,
    parameter_expr=None,
    owners=None,
    regex=None,
    ids=None,
    prefixes=None,
):
    selector = select.Selector(specs, workspace=Path.cwd())
    if keyword_exprs:
        selector.add_rule(rules.KeywordRule(keyword_exprs))
    if parameter_expr:
        selector.add_rule(rules.ParameterRule(parameter_expr))
    if owners:
        selector.add_rule(rules.OwnersRule(owners))
    if regex:
        selector.add_rule(rules.RegexRule(regex))
    if ids:
        selector.add_rule(rules.IDsRule(ids))
    if prefixes:
        selector.add_rule(rules.PrefixRule(prefixes))
    selector.run()
    return [spec for spec in selector.specs if not spec.mask]


def generate_specs(generators, on_options=None):
    g = Generator(generators=generators, workspace=Path.cwd(), on_options=on_options or [])
    specs = g.run()
    return specs


def filter_cases(jobs):
    f = select.RuntimeSelector(jobs, workspace=Path.cwd())
    f.add_rule(rules.ResourceCapacityRule())
    f.run()


def test_skipif(tmpdir):
    workdir = tmpdir.strpath
    with working_dir(workdir):
        with open("a.pyt", "w") as fh:
            fh.write("import canary_pyt\ncanary_pyt.directives.skipif(True, reason='Because')")
        with open("b.pyt", "w") as fh:
            fh.write("import canary_pyt\ncanary_pyt.directives.skipif(False, reason='Because')")
    generators = collect.find_generators_in_path(workdir)
    specs = generate_specs(generators)
    assert len(specs) == 2
    assert len([spec for spec in specs if not spec.mask]) == 1


def test_keywords(tmpdir):
    workdir = tmpdir.strpath
    with working_dir(workdir):
        with open("a.pyt", "w") as fh:
            fh.write("import canary_pyt\ncanary_pyt.directives.keywords('a', 'b', 'c', 'd', 'e')")
        with open("b.pyt", "w") as fh:
            fh.write("import canary_pyt\ncanary_pyt.directives.keywords('e', 'f', 'g', 'h', 'i')")
    generators = collect.find_generators_in_path(workdir)
    specs = generate_specs(generators)
    final = select_specs(specs, keyword_exprs=["a and i"])
    assert len(final) == 0

    specs = generate_specs(generators)
    final = select_specs(specs, keyword_exprs=["a and e"])
    assert len(final) == 1

    specs = generate_specs(generators)
    final = select_specs(specs, keyword_exprs=["a or i"])
    assert len(final) == 2


def test_regex_matches_asset_contents(tmpdir):
    workdir = tmpdir.strpath
    with working_dir(workdir):
        Path("match.txt").write_text("ASSET_ONLY_TOKEN_83\n", encoding="utf-8")
        Path("miss.txt").write_text("no match here\n", encoding="utf-8")
        Path("a.pyt").write_text(
            "import canary_pyt\ncanary_pyt.directives.copy('match.txt')\n", encoding="utf-8"
        )
        Path("b.pyt").write_text(
            "import canary_pyt\ncanary_pyt.directives.copy('miss.txt')\n", encoding="utf-8"
        )
    generators = collect.find_generators_in_path(workdir)
    specs = generate_specs(generators)

    final = select_specs(specs, regex="ASSET_ONLY_TOKEN_83")

    assert [spec.name for spec in final] == ["a"]


def test_parameterize_1(tmpdir):
    workdir = tmpdir.strpath
    with working_dir(workdir):
        with open("a.pyt", "w") as fh:
            fh.write("import canary_pyt\n")
            fh.write("canary_pyt.directives.parameterize('a,b', [(0,1),(2,3),(4,5)])\n")
    generators = collect.find_generators_in_path(workdir)
    specs = generate_specs(generators)
    assert len([spec for spec in specs if not spec.mask]) == 3
    a, b = 0, 1
    for spec in specs:
        assert spec.parameters == {"a": a, "b": b}
        a += 2
        b += 2


def test_parameterize_2(tmpdir):
    workdir = tmpdir.strpath
    with working_dir(workdir):
        with open("a.pyt", "w") as fh:
            fh.write("import canary_pyt\n")
            fh.write("canary_pyt.directives.parameterize('a,b', [(0,1),(2,3),(4,5)])\n")
            fh.write("canary_pyt.directives.parameterize('n', [10,11,12])\n")
    generators = collect.find_generators_in_path(workdir)
    specs = generate_specs(generators)
    assert len([spec for spec in specs if not spec.mask]) == 9
    i = 0
    for a, b in [(0, 1), (2, 3), (4, 5)]:
        for n in (10, 11, 12):
            assert specs[i].parameters == {"a": a, "b": b, "n": n}
            i += 1


def test_parameterize_3(tmpdir):
    workdir = tmpdir.strpath
    with working_dir(workdir):
        with open("a.pyt", "w") as fh:
            fh.write("import canary_pyt\n")
            fh.write(
                "canary_pyt.directives.parameterize('a,b', [(0,1),(2,3)], when='options=xxx')\n"
            )
    generators = collect.find_generators_in_path(workdir)
    specs = generate_specs(generators, on_options=["xxx"])
    assert len([spec for spec in specs if not spec.mask]) == 2
    specs = generate_specs(generators)
    assert len([spec for spec in specs if not spec.mask]) == 1


class Hook:
    def __init__(self, cpus):
        self.cpus = cpus

    @hookimpl
    def canary_resource_pool_accommodates(self, case):
        if case.rparameters["cpus"] > self.cpus:
            return Outcome(False, reason="Not enough cpus")
        return Outcome(True)


def test_cpu_count(tmpdir):
    workdir = tmpdir.strpath
    with working_dir(workdir):
        with open("a.pyt", "w") as fh:
            fh.write("import canary_pyt\n")
            fh.write("canary_pyt.directives.parameterize('cpus', [1, 4, 8, 32])\n")
    with canary.config.override():
        canary.config.pluginmanager.register(Hook(42), "myhook")
        generators = collect.find_generators_in_path(workdir)
        resolved = generate_specs(generators)
        specs = select_specs(resolved)
        jobs: list[canary.Job] = []
        for spec in specs:
            space = execspace.ExecutionSpace(root=Path(workdir), path=Path("."))
            job = cj.Job(spec=spec, workspace=space)
            jobs.append(job)
        filter_cases(jobs)
        assert len(specs) == 4
        assert len([job for job in jobs if job.is_ready()]) == 4
        canary.config.pluginmanager.unregister(name="myhook")

    with canary.config.override():
        canary.config.pluginmanager.register(Hook(2), "myhook")
        generators = collect.find_generators_in_path(workdir)
        resolved = generate_specs(generators)
        specs = select_specs(resolved)
        jobs = []
        for spec in specs:
            space = execspace.ExecutionSpace(root=Path(workdir), path=Path("."))
            job = cj.Job(spec=spec, workspace=space)
            jobs.append(job)
        filter_cases(jobs)
        assert len(specs) == 4
        assert len([job for job in jobs if not job.mask]) == 1
        canary.config.pluginmanager.unregister(name="myhook")


def test_dep_specs(tmpdir):
    workdir = tmpdir.strpath
    with working_dir(workdir):
        mkdirp("a")
        with open("a/f.pyt", "w") as fh:
            fh.write("import canary_pyt\n")
            fh.write("canary_pyt.directives.depends_on('b/g.n=1')\n")
        mkdirp("b")
        with open("b/g.pyt", "w") as fh:
            fh.write("import canary_pyt\n")
            fh.write("canary_pyt.directives.parameterize('n', [1, 2, 3])\n")
    generators = collect.find_generators_in_path(workdir)
    specs = generate_specs(generators)
    assert len([spec for spec in specs if not spec.mask]) == 4
    for spec in specs:
        if spec.name == "f":
            assert len(spec.dependencies) == 1
            assert spec.dependencies[0].spec.name == "g.n=1"


def test_analyze(tmpdir):
    workdir = tmpdir.strpath
    with working_dir(workdir):
        mkdirp("a")
        with open("a/f.pyt", "w") as fh:
            fh.write("import canary_pyt\n")
            fh.write("canary_pyt.directives.parameterize('a,b', [(0,1),(2,3),(4,5)])\n")
            fh.write("canary_pyt.directives.parameterize('n', [10,11,12])\n")
            fh.write("canary_pyt.directives.aggregate()\n")
    generators = collect.find_generators_in_path(workdir)
    specs = generate_specs(generators)
    assert len([spec for spec in specs if not spec.mask]) == 10
    deps = [d.spec for d in specs[-1].dependencies]
    assert all(spec in deps for spec in specs[:-1])


def test_enable(tmpdir):
    workdir = tmpdir.strpath
    with working_dir(workdir):
        mkdirp("a")
        with open("a/f.pyt", "w") as fh:
            fh.write("import canary_pyt\n")
            fh.write("canary_pyt.directives.enable(True, when=\"options='baz and spam'\")\n")
    generators = collect.find_generators_in_path(workdir)
    specs = generate_specs(generators, on_options=["baz"])
    assert len([spec for spec in specs if not spec.mask]) == 0
    specs = generate_specs(generators, on_options=["baz", "spam", "foo"])
    assert len([spec for spec in specs if not spec.mask]) == 1


def test_enable_names(tmpdir):
    workdir = tmpdir.strpath
    with working_dir(workdir):
        mkdirp("a")
        with open("a/f.pyt", "w") as fh:
            fh.write("import canary_pyt\n")
            fh.write("canary_pyt.directives.name('foo')\n")
            fh.write("canary_pyt.directives.name('baz')\n")
            fh.write("canary_pyt.directives.name('spam')\n")
            fh.write('canary_pyt.directives.enable(False, when="testname=foo")\n')
    generators = collect.find_generators_in_path(workdir)
    specs = generate_specs(generators)
    assert len([spec for spec in specs if not spec.mask]) == 2


def test_pyt_generator(tmpdir):
    with working_dir(tmpdir.strpath, create=True):
        with open("test.pyt", "w") as fh:
            fh.write(
                """
import canary_pyt
canary_pyt.directives.name('baz')
canary_pyt.directives.aggregate()
canary_pyt.directives.owner('me')
canary_pyt.directives.keywords('test', 'unit')
canary_pyt.directives.parameterize('cpus', (1, 2), when="options='baz'")
canary_pyt.directives.parameterize('a,b,c', [(1, 11, 111), (2, 22, 222), (3, 33, 333)])
"""
            )
        with config.override():
            generators = collect.find_generators_in_path(".")
            specs = generate_specs(generators, on_options=["baz"])
            final = select_specs(specs, keyword_exprs=["test and unit"], owners=["me"])
            assert len(specs) == 7
            assert specs[-1].attributes.get("multicase") is not None
            assert len(final) == 7

            # without the baz option, the `cpus` parameter will not be expanded so we will be left with
            # three test jobs and one analyze.  The analyze will not be masked because the `cpus`
            # parameter is never expanded
            specs = generate_specs(generators)
            assert specs[-1].attributes.get("multicase") is not None
            assert len(specs) == 4
            final = select_specs(specs, keyword_exprs=["test and unit"], owners=["me"])
            assert len(final) == 4

            # with cpus<2, some of the jobs will be filtered
            specs = generate_specs(generators, on_options=["baz"])
            final = select_specs(
                specs, keyword_exprs=["test and unit"], parameter_expr="cpus < 2", owners=["me"]
            )
            assert len(specs) == 7
            assert specs[-1].attributes.get("multicase") is not None
            assert len(final) == 3


def test_many_composite(tmpdir):
    names = "abcdefghij"
    workdir = tmpdir.strpath
    with working_dir(workdir, create=True):
        for name in names:
            with open(f"{name}.pyt", "w") as fh:
                fh.write("import canary_pyt\n")
                fh.write("canary_pyt.directives.keywords('long')\n")
                fh.write(f"canary_pyt.directives.parameterize({name!r}, list(range(4)))\n")
                fh.write("canary_pyt.directives.aggregate()\n")
    generators = collect.find_generators_in_path(workdir)
    specs = generate_specs(generators)
    assert len(specs) == len(names) * 5


def test_generate_rejects_duplicate_ids(tmpdir):
    workdir = tmpdir.strpath
    with working_dir(workdir):
        with open("a.pyt", "w") as fh:
            fh.write("import canary_pyt\ncanary_pyt.directives.set_id('spam_1234')")
        with open("b.pyt", "w") as fh:
            fh.write("import canary_pyt\ncanary_pyt.directives.set_id('spam_1234')")


def test_custom_view_name_is_skipped_during_collection(tmpdir):
    with working_dir(tmpdir.strpath, create=True), config.override():
        config.set("workspace:view:name", "CustomResults")

        with open("test.pyt", "w") as fh:
            fh.write("import canary_pyt\n")

        os.mkdir("CustomResults")
        with open("CustomResults/copied.pyt", "w") as fh:
            fh.write("import canary_pyt\n")

        generators = collect.find_generators_in_path(".")

        assert len(generators) == 1


def test_resource_capacity_rule_tolerates_empty_exception_args(tmpdir, monkeypatch):
    from _canary.core.execspace import ExecutionSpace
    from _canary.core.job import Job
    from _canary.core.jobspec import JobSpec

    workdir = tmpdir.strpath
    with working_dir(workdir, create=True):
        Path("x.pyt").write_text("import canary_pyt\n")
        spec = JobSpec(file_root=Path(workdir), file_path=Path("x.pyt"), family="x", id="x" * 64)
        workspace = ExecutionSpace(
            root=Path(workdir) / "sessions" / "s1", path=Path("x"), session="s1"
        )
        job = Job(spec=spec, workspace=workspace)

        class Boom:
            def canary_resource_pool_accommodates(self, case=None):
                raise AssertionError()

        monkeypatch.setattr(config, "pluginmanager", type("P", (), {"hook": Boom()})())
        rule = rules.ResourceCapacityRule()
        outcome = rule(job)

        assert not outcome.ok
        assert "AssertionError" in (outcome.reason or "")


def test_generate_rejects_duplicate_exec_paths(tmpdir):
    workdir = tmpdir.strpath
    with working_dir(workdir):
        with open("a.pyt", "w") as fh:
            fh.write("import canary_pyt\ncanary_pyt.directives.execution_path('spam_1234')")
        with open("b.pyt", "w") as fh:
            fh.write("import canary_pyt\ncanary_pyt.directives.execution_path('spam_1234')")
    generators = collect.find_generators_in_path(workdir)
    with pytest.raises(ValueError, match="Duplicate test exec paths in test suite"):
        generate_specs(generators)


def test_lock_serial_and_pool_agree(tmpdir):
    # Above multiprocess_threshold so starmap really uses its pool.
    workdir = tmpdir.strpath
    with working_dir(workdir, create=True):
        for i in range(120):
            with open(f"t{i}.pyt", "w") as fh:
                fh.write("import canary_pyt\n")
                fh.write("canary_pyt.directives.keywords('fast')\n")
                if i % 3:
                    fh.write(f"canary_pyt.directives.parameterize('cpus', [1, {i % 4 + 2}])\n")
                    if i % 5 == 0:
                        fh.write("canary_pyt.directives.aggregate()\n")
    with config.override():
        generators = collect.find_generators_in_path(workdir)
        serial = generate.generate_jobspecs_serial(generators, [])
        pooled = generate.generate_jobspecs_parallel(generators, [])
    # 40 plain + 80 files x 2 cpus + 16 aggregates
    assert len(serial) == 216
    assert sorted(s.id for s in serial) == sorted(s.id for s in pooled)


def test_display_name_resolve_keeps_directory(tmpdir):
    workdir = tmpdir.strpath
    with working_dir(workdir, create=True):
        mkdirp("sub")
        with open("sub/plain.pyt", "w") as fh:
            fh.write("import canary_pyt\n")
        with open("sub/param.pyt", "w") as fh:
            fh.write("import canary_pyt\n")
            fh.write("canary_pyt.directives.parameterize('a,b', [(1, 2)])\n")
    generators = collect.find_generators_in_path(workdir)
    specs = {spec.family: spec for spec in generate_specs(generators)}
    for spec in specs.values():
        for style in ("rich", "legacy-color", "ansi"):
            assert spec.display_name(style=style, resolve=True).startswith("sub/")
    ansi = specs["param"].display_name(style="ansi", resolve=True)
    assert cstrip(ansi) == specs["param"].fullname == "sub/param.a=1.b=2"


def test_collect_name_matcher_asks_types_that_override_matches():
    class Globbed(canary.AbstractTestGenerator):
        file_patterns = ("*.foo", "bar_*.txt")

    class Custom(canary.AbstractTestGenerator):
        @classmethod
        def matches(cls, path):
            return path if path.startswith("custom") else None

    collector = collect.Collector()
    collector.types = {Globbed, Custom}
    matches = collector._name_matcher()
    for name in ("x.foo", "bar_1.txt", "custom.anything"):
        assert matches(name) and collector.matches(name)
    for name in ("x.foo.bak", "bar.txt", "foo", "notcustom"):
        assert not matches(name) and not collector.matches(name)


def test_collect_many_files_instantiates_in_parallel_in_order(tmpdir):
    with working_dir(tmpdir.strpath, create=True):
        for i in range(1000):
            with open(f"t{i:04d}.pyt", "w") as fh:
                fh.write("import canary_pyt\ncanary_pyt.directives.keywords('k')\n")
        with open("t0500.pyt", "w") as fh:
            fh.write("import canary_pyt\ncanary_pyt.directives.no_such_directive(\n")
        with config.override():
            collector = collect.Collector()
            collector.parsing_policy = "permissive"
            collector.add_scanpath(".", [])
            generators = collector.run()
    assert [g.path for g in generators] == [f"t{i:04d}.pyt" for i in range(1000)]
    failed = [g for g in generators if isinstance(g, collect.ParseFailureGenerator)]
    assert [g.path for g in failed] == ["t0500.pyt"]


def test_collection_given_lock_options_locks_in_the_same_pool(tmpdir):
    with working_dir(tmpdir.strpath, create=True):
        for i in range(1000):
            with open(f"t{i:04d}.pyt", "w") as fh:
                fh.write("import canary_pyt\ncanary_pyt.directives.parameterize('a', (1, 2))\n")
        with config.override():
            collector = collect.Collector()
            collector.lock_options = []
            collector.add_scanpath(".", [])
            generators = collector.run()
            assert all(collect._PRELOCKED in g.__dict__ for g in generators)
            expected = [ir.id for g in generators for ir in g.lock([])]
            # Locked with other options: not used, so generation locks it again.
            assert collect.prelocked_specs(generators[0], ["dbg"]) is None
            locked = generate.generate_jobspecs(generators, [])
    assert len(expected) == 2000
    assert [ir.id for ir in locked] == expected
    assert not any(collect._PRELOCKED in g.__dict__ for g in generators)


def test_parsing_policy_comes_from_the_collector_then_the_configuration(tmp_path):
    with config.override():
        collector = collect.Collector()
        assert collector.effective_parsing_policy() == "pedantic"  # unset
        config.set("parsing_policy", "permissive")
        assert collector.effective_parsing_policy() == "permissive"
        collector.parsing_policy = "pedantic"  # -P on the command line
        assert collector.effective_parsing_policy() == "pedantic"
    with config.override(), pytest.raises(Exception):
        config.set("parsing_policy", "lenient")


def test_parse_failure_is_masked_only_under_the_permissive_policy(tmp_path):
    class Broken(canary.AbstractTestGenerator):
        file_patterns = ("*.broken",)

        def __init__(self, root, path=None):
            raise ValueError("unparsable")

        def lock(self, on_options=None):
            return []

    (tmp_path / "a.broken").write_text("")
    ok, gen = collect.generate_one([Broken], str(tmp_path), "a.broken", "permissive")
    assert ok and isinstance(gen, collect.ParseFailureGenerator)
    assert gen.error == "unparsable"
    assert collect.generate_one([Broken], str(tmp_path), "a.broken", "pedantic") == (False, None)


def test_walk_tree_prunes_skipped_dirs_skips_dangling_links_and_does_not_follow_dir_symlinks(
    tmp_path,
):
    for d in ("a/b/c", "a/skip_me/x", "d"):
        (tmp_path / d).mkdir(parents=True)
    for f in ("top.pyt", "a/b/c/deep.pyt", "a/skip_me/x/hidden.pyt", "d/other.txt"):
        (tmp_path / f).write_text("")
    (tmp_path / "link").symlink_to(tmp_path / "a", target_is_directory=True)
    (tmp_path / "dangling").symlink_to(tmp_path / "missing")

    def skip(dirname):
        return os.path.basename(dirname) == "skip_me"

    walked = {
        os.path.relpath(d, tmp_path): sorted(files)
        for d, files in collect.walk_tree(str(tmp_path), skip)
    }
    assert walked == {
        ".": ["top.pyt"],  # the dangling link is not a file
        "a": [],
        "a/b": [],
        "a/b/c": ["deep.pyt"],
        "d": ["other.txt"],
    }
    assert list(collect.walk_tree(str(tmp_path / "a" / "skip_me"), skip)) == []


def test_a_generator_resolves_the_links_in_its_root(tmp_path):
    """A tree named through a link is one test root, whatever generator reads its files:
    ``./examples -> src/canary/examples`` must not record both."""

    class Plain(canary.AbstractTestGenerator):
        file_patterns = ("*.plain",)

        def lock(self, on_options=None):
            return []

    real = tmp_path / "src" / "examples"
    real.mkdir(parents=True)
    (real / "a.plain").write_text("")
    (tmp_path / "examples").symlink_to(real)
    gen = Plain(str(tmp_path / "examples"), "a.plain")
    assert gen.root == str(real.resolve())
    assert gen.file == real.resolve() / "a.plain"
