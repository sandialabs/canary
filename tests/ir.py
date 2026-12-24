# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

from pathlib import Path

import pytest

import _canary.core.jobspec as js
from _canary.core import jobspec_ir as ir
from _canary.generation import generate
from _canary.util.filesystem import working_dir


def _dep_ids(r: "js.JobSpec") -> list[str]:
    return [d.spec.id for d in r.dependencies]


def test_depends_on_one(tmpdir):
    with working_dir(tmpdir.strpath, create=True):
        Path("f1.pyt").touch()
        Path("f2.pyt").touch()
        dep = ir.DependencySelector(pattern="f1")
        drafts = [
            ir.JobSpecIR(file_root=Path("."), file_path=Path("f1.pyt"), dependencies=[]),
            ir.JobSpecIR(file_root=Path("."), file_path=Path("f2.pyt"), dependencies=[dep]),
        ]
        resolved = generate.resolve(drafts)
        assert resolved[0].dependencies == []
        assert _dep_ids(resolved[1]) == [resolved[0].id]
        assert [d.when for d in resolved[1].dependencies] == ["on_success"]


def test_depends_on_one_to_many(tmpdir):
    with working_dir(tmpdir.strpath, create=True):
        root = Path(".")
        Path("f1.pyt").touch()
        b1 = ir.JobSpecIR(file_root=root, file_path=Path("f1.pyt"), dependencies=[])
        Path("f2.pyt").touch()

        dep = ir.DependencySelector(pattern="f1")
        b2 = ir.JobSpecIR(file_root=root, file_path=Path("f2.pyt"), dependencies=[dep])

        Path("f3.pyt").touch()
        dep = ir.DependencySelector(pattern="f1")
        b3 = ir.JobSpecIR(file_root=root, file_path=Path("f3.pyt"), dependencies=[dep])
        drafts = [b1, b2, b3]
        resolved = generate.resolve(drafts)
        assert resolved[0].dependencies == []
        assert _dep_ids(resolved[1]) == [resolved[0].id]
        assert _dep_ids(resolved[2]) == [resolved[0].id]
        assert [d.when for d in resolved[1].dependencies] == ["on_success"]
        assert [d.when for d in resolved[2].dependencies] == ["on_success"]


def test_depends_on_param(tmpdir):
    with working_dir(tmpdir.strpath, create=True):
        root = Path(".")
        Path("f1.pyt").touch()
        drafts = []
        for a in (1, 2, 3):
            b = ir.JobSpecIR(
                file_root=root, file_path=Path("f1.pyt"), dependencies=[], parameters={"a": a}
            )
            drafts.append(b)
        Path("f2.pyt").touch()
        dep = ir.DependencySelector(pattern="f1.a=2")
        b = ir.JobSpecIR(file_root=root, file_path=Path("f2.pyt"), dependencies=[dep])
        drafts.append(b)
        resolved = generate.resolve(drafts)
        assert resolved[0].dependencies == []
        assert resolved[1].dependencies == []
        assert resolved[2].dependencies == []
        assert _dep_ids(resolved[3]) == [resolved[1].id]
        assert [d.when for d in resolved[3].dependencies] == ["on_success"]


def test_depends_on_many_to_one(tmpdir):
    with working_dir(tmpdir.strpath, create=True):
        root = Path(".")
        f1 = Path("f1.pyt")
        f1.touch()
        drafts = []
        for a in (1, 2, 3, 4):
            b = ir.JobSpecIR(file_root=root, file_path=f1, dependencies=[], parameters={"a": a})
            drafts.append(b)
        f2 = Path("f2.pyt")
        f2.touch()
        deps = [
            ir.DependencySelector(pattern="f1.a=1"),
            ir.DependencySelector(pattern="f1.a=3"),
            ir.DependencySelector(pattern="f1.a=4"),
        ]
        b = ir.JobSpecIR(file_root=root, file_path=f1, dependencies=deps)
        drafts.append(b)
        resolved = generate.resolve(drafts)
        assert resolved[0].dependencies == []
        assert resolved[1].dependencies == []
        assert resolved[2].dependencies == []
        assert _dep_ids(resolved[4]) == [resolved[0].id, resolved[2].id, resolved[3].id]
        assert [d.when for d in resolved[4].dependencies] == [
            "on_success",
            "on_success",
            "on_success",
        ]


def test_depends_on_glob(tmpdir):
    with working_dir(tmpdir.strpath, create=True):
        root = Path(".")
        f1 = Path("f1.pyt")
        f1.touch()
        drafts = []
        for a in (1, 2, 3):
            b = ir.JobSpecIR(file_root=root, file_path=f1, dependencies=[], parameters={"a": a})
            drafts.append(b)
        Path("f2.pyt").touch()
        dep = ir.DependencySelector(pattern="f1.a=*")
        b = ir.JobSpecIR(file_root=root, file_path=Path("f2.pyt"), dependencies=[dep])
        drafts.append(b)
        resolved = generate.resolve(drafts)
        assert resolved[0].dependencies == []
        assert resolved[1].dependencies == []
        assert resolved[2].dependencies == []
        assert _dep_ids(resolved[3]) == [resolved[0].id, resolved[1].id, resolved[2].id]
        assert [d.when for d in resolved[3].dependencies] == [
            "on_success",
            "on_success",
            "on_success",
        ]


def test_depends_on_param_subs(tmpdir):
    with working_dir(tmpdir.strpath, create=True):
        root = Path(".")
        f1 = Path("f1.pyt")
        f1.touch()
        drafts = []
        b = ir.JobSpecIR(
            file_root=root,
            file_path=f1,
            family="abc_run",
            dependencies=[],
            parameters={"my_var": 0.1},
        )
        drafts.append(b)
        f2 = Path("f2.pyt")
        f2.touch()
        dep = ir.DependencySelector(pattern="abc_run.my_var=${my_var}")
        b = ir.JobSpecIR(
            file_root=root,
            file_path=f2,
            family="foobar",
            dependencies=[dep],
            parameters={"my_var": 0.1},
        )
        drafts.append(b)
        resolved = generate.resolve(drafts)
        assert _dep_ids(resolved[1]) == [resolved[0].id]
        assert [d.when for d in resolved[1].dependencies] == ["on_success"]


def test_depends_on_missing(tmpdir):
    from _canary.core.resolve_dependency import UnresolvedDependenciesErrors

    with working_dir(tmpdir.strpath, create=True):
        root = Path(".")
        Path("f1.pyt").touch()
        dep = ir.DependencySelector(pattern="f2")
        b = ir.JobSpecIR(file_root=root, file_path=Path("f1.pyt"), dependencies=[dep])
        with pytest.raises(UnresolvedDependenciesErrors):
            generate.resolve([b])


def test_depends_on_invalid_shlex_pattern_reports_source_spec(tmpdir):
    from _canary.core.resolve_dependency import UnresolvedDependenciesErrors

    with working_dir(tmpdir.strpath, create=True):
        root = Path(".")
        Path("f1.pyt").touch()
        dep = ir.DependencySelector(pattern="it's")
        b = ir.JobSpecIR(file_root=root, file_path=Path("f1.pyt"), family="f1", dependencies=[dep])
        with pytest.raises(UnresolvedDependenciesErrors, match="f1: invalid dependency pattern"):
            generate.resolve([b])


def test_dependency_cycle_reports_names_not_raw_ids(tmpdir):
    from _canary.core.resolve_dependency import UnresolvedDependenciesErrors

    with working_dir(tmpdir.strpath, create=True):
        root = Path(".")
        fa = Path("a.pyt")
        fb = Path("b.pyt")
        fa.touch()
        fb.touch()
        a = ir.JobSpecIR(
            file_root=root,
            file_path=fa,
            family="a",
            dependencies=[ir.DependencySelector(pattern="b")],
        )
        b = ir.JobSpecIR(
            file_root=root,
            file_path=fb,
            family="b",
            dependencies=[ir.DependencySelector(pattern="a")],
        )
        with pytest.raises(UnresolvedDependenciesErrors, match="Dependency cycle detected: a -> b"):
            generate.resolve([a, b])


def _base_and_down(*selectors: "ir.DependencySelector") -> list["ir.JobSpecIR"]:
    Path("base.pyt").touch()
    Path("down.pyt").touch()
    return [
        ir.JobSpecIR(file_root=Path("."), file_path=Path("base.pyt"), family="base"),
        ir.JobSpecIR(
            file_root=Path("."),
            file_path=Path("down.pyt"),
            family="down",
            dependencies=list(selectors),
        ),
    ]


@pytest.mark.parametrize(
    "selectors,when",
    [
        ((("base*", "on_success"), ("base", "on_success")), "on_success"),
        ((("base", "on_success"), ("base", "on_success")), "on_success"),
        ((("base*", "*"), ("base", "always")), "*"),
    ],
    ids=["glob-and-name", "repeated", "star-and-always"],
)
def test_selectors_matching_the_same_upstream_give_one_dependency(tmpdir, selectors, when):
    with working_dir(tmpdir.strpath, create=True):
        drafts = _base_and_down(*(ir.DependencySelector(pattern=p, when=w) for p, w in selectors))
        base, down = generate.resolve(drafts)
    assert _dep_ids(down) == [base.id]
    assert [d.when for d in down.dependencies] == [when]


def test_selectors_that_disagree_on_when_are_an_error(tmpdir):
    from _canary.core.resolve_dependency import UnresolvedDependenciesErrors

    with working_dir(tmpdir.strpath, create=True):
        drafts = _base_and_down(
            ir.DependencySelector(pattern="base*"),
            ir.DependencySelector(pattern="base", when="always"),
        )
        with pytest.raises(UnresolvedDependenciesErrors) as info:
            generate.resolve(drafts)
    assert info.value.errors == [
        "down: 'base*' (when=on_success) and 'base' (when=always) in down.pyt both match "
        "base; make them agree, or keep the upstream out of one of them"
    ]


def test_a_glob_and_a_name_for_the_same_upstream_run(tmp_path):
    from _canary.testing import CanaryCommand

    (tmp_path / "base.pyt").write_text(
        "import canary_pyt\ncanary_pyt.directives.parameterize('n', [1, 2])\n"
    )
    (tmp_path / "down.pyt").write_text(
        "import canary_pyt\n"
        "canary_pyt.directives.depends_on('base.n=*')\n"
        "canary_pyt.directives.depends_on('base.n=1')\n"
    )
    with working_dir(str(tmp_path)):
        cp = CanaryCommand("run")("-w", ".", check=False)
    assert cp.returncode == 0, cp.stderr


def test_generate_specs(tmpdir):
    with working_dir(tmpdir.strpath, create=True):
        root = Path(".")
        f1 = Path("f1.pyt")
        f1.touch()
        drafts = []
        for a in (1, 2, 3):
            b = ir.JobSpecIR(file_root=root, file_path=f1, dependencies=[], parameters={"a": a})
            drafts.append(b)
        Path("f2.pyt").touch()
        dep = ir.DependencySelector(pattern="f1.a=*")
        b = ir.JobSpecIR(file_root=root, file_path=Path("f2.pyt"), dependencies=[dep])
        drafts.append(b)
        resolved = generate.resolve(specs=drafts)
        assert len(resolved) == 4
        assert len(resolved[-1].dependencies) == 3
        assert [d.when for d in resolved[-1].dependencies] == [
            "on_success",
            "on_success",
            "on_success",
        ]


GLOBS = [
    "fam1*",
    "*a=2",
    "*.a=1",
    "fam?.a=1",
    "fam[12]",
    "fam[!1].a=*",
    "*m[23]",
    "*[ab]=1",
    "sub/*",
    "*/fam3.a=0",
    "f*m*a=?",
    "*",
    "*a=[0-1]",
    "fam1 *.a=2",
    "nothing*",
]


@pytest.mark.parametrize("pattern", GLOBS)
def test_a_glob_selects_what_it_matches_one_by_one(tmpdir, pattern):
    with working_dir(tmpdir.strpath, create=True):
        Path("sub").mkdir()
        upstreams = []
        for n in range(1, 4):
            path = Path(f"fam{n}.pyt") if n < 3 else Path(f"sub/fam{n}.pyt")
            path.touch()
            for a in range(3):
                upstreams.append(
                    ir.JobSpecIR(
                        file_root=Path("."), file_path=path, family=f"fam{n}", parameters={"a": a}
                    )
                )
        Path("down.pyt").touch()
        selector = ir.DependencySelector(pattern=pattern, expects="*")
        down = ir.JobSpecIR(
            file_root=Path("."), file_path=Path("down.pyt"), family="down", dependencies=[selector]
        )
        resolved = {
            spec.family + str(spec.parameters): spec
            for spec in generate.resolve([*upstreams, down])
        }
    expected = sorted(u.id for u in upstreams if selector.matches(u))
    assert sorted(_dep_ids(resolved["down{}"])) == expected


@pytest.mark.parametrize(
    "label, expected",
    [
        (None, ["glob=fam*", "glob=*.a=1"]),
        ("glob=x y", ["glob=x", "glob=y"]),
        ("job=up", ["job=up"]),
    ],
)
def test_a_label_says_what_brought_the_dependency(label, expected):
    up = ir.JobSpecIR(
        file_root=Path("."), file_path=Path("fam.pyt"), family="fam", parameters={"a": 1}
    )
    selector = ir.DependencySelector(pattern="fam* *.a=1", label=label)
    assert selector.labels_for(up) == expected


def test_a_label_names_its_kind():
    with pytest.raises(ValueError, match="must be KIND=VALUE"):
        ir.DependencySelector(pattern="fam", label="fam")
