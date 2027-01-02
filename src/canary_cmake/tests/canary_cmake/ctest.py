# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import json
import os
import subprocess
from pathlib import Path

import pytest

import canary
from _canary.core.execspace import ExecutionSpace
from _canary.core.job import Job
from _canary.resource_pool import ResourcePool
from _canary.testing import CanaryCommand
from _canary.util.executable import Executable
from _canary.util.filesystem import mkdirp
from _canary.util.filesystem import set_executable
from _canary.util.filesystem import touchp
from _canary.util.filesystem import which
from _canary.util.filesystem import working_dir
from _canary.workspace.workspace import Workspace
from canary_cmake.ctest import CTestTestGenerator
from canary_cmake.ctest import matches
from canary_cmake.ctest import setup_ctest


class JobRunner:
    """Class for running ``BaseJob``."""

    def __call__(self, job):
        try:
            canary.config.pluginmanager.hook.canary_runtest_start(case=job)
            canary.config.pluginmanager.hook.canary_runtest(case=job)
        finally:
            canary.config.pluginmanager.hook.canary_runtest_finish(case=job)


@pytest.mark.skipif(which("cmake") is None, reason="cmake not on PATH")
def test_parse_ctesttestfile(tmpdir):
    with working_dir(tmpdir.strpath, create=True):
        touchp("mpiexec")
        touchp("script.sh")
        touchp("some-exe")
        set_executable("script.sh")
        set_executable("some-exe")
        set_executable("mpiexec")
        with open("CTestTestfile.cmake", "w") as fh:
            fh.write(
                """\
add_test(test1 "script.sh" "some-exe")
set_tests_properties(test1 PROPERTIES  ENVIRONMENT "CTEST_NUM_RANKS=5;SPAM=BAZ" LABELS "foo;baz" PROCESSORS "5" RESOURCE_GROUPS "5,gpus:1" _BACKTRACE_TRIPLES "CMakeLists.txt;0;")
add_test(test2 "mpiexec" "-n" "4" "some-exe")
set_tests_properties(test2 PROPERTIES  ENVIRONMENT "CTEST_NUM_RANKS=5;EGGS=SPAM" LABELS "foo;spam" _BACKTRACE_TRIPLES "CMakeLists.txt;0;")
"""
            )
        mkdirp("CMakeFiles")
        with open("CMakeCache.txt", "w") as fh:
            fh.write(f"PROJECT_SOURCE_DIR:INTERNAL={os.getcwd()}")
        file = CTestTestGenerator(os.getcwd(), "CTestTestfile.cmake")
        specs = file.lock()
        assert len(specs) == 2

        spec = specs[0]
        assert spec.parameters["cpus"] == 5
        assert spec.parameters["gpus"] == 5
        assert "foo" in spec.keywords
        assert "baz" in spec.keywords
        command = spec.attributes["ctest_command"]
        command[0] = os.path.basename(command[0])
        assert command == ["script.sh", "some-exe"]
        assert spec.environment["CTEST_NUM_RANKS"] == "5"
        assert spec.environment["SPAM"] == "BAZ"

        spec = specs[1]
        command = spec.attributes["ctest_command"]
        command[0] = os.path.basename(command[0])
        assert command == ["mpiexec", "-n", "4", "some-exe"]
        assert spec.parameters["cpus"] == 4
        assert "foo" in spec.keywords
        assert "spam" in spec.keywords
        assert spec.environment["CTEST_NUM_RANKS"] == "5"
        assert spec.environment["EGGS"] == "SPAM"


@pytest.mark.skipif(which("cmake") is None, reason="cmake not on PATH")
def test_parse_ctesttestfile_1(tmpdir):
    with working_dir(tmpdir.strpath, create=True):
        with open("foo.c", "w") as fh:
            fh.write("int main() { return 0; }\n")
        with open("CMakeLists.txt", "w") as fh:
            fh.write("cmake_minimum_required(VERSION 3.1...3.28)\n")
            fh.write("project(Foo VERSION 1.0 LANGUAGES C)\n")
            fh.write("enable_testing()\n")
            fh.write("add_executable(foo foo.c)\n")
            fh.write("add_test(NAME foo COMMAND foo)\n")
            fh.write('set_tests_properties(foo PROPERTIES LABELS "foo;baz" PROCESSORS 4)\n')
        with working_dir("build", create=True):
            cmake = Executable("cmake")
            cmake("..")
            make = Executable("make")
            make()
            file = CTestTestGenerator(os.getcwd(), "CTestTestfile.cmake")
            specs = file.lock()
            assert len(specs) == 1
            spec = specs[0]
            assert spec.parameters["cpus"] == 4
            assert "foo" in spec.keywords
            assert "baz" in spec.keywords


@pytest.mark.skipif(which("cmake") is None, reason="cmake not on PATH")
def test_fail_regular_expression(tmpdir):
    with working_dir(tmpdir.strpath, create=True):
        with open("CTestTestfile.cmake", "w") as fh:
            fh.write(
                """\
add_test(test1 "echo" "This test should fail")
set_tests_properties(test1 PROPERTIES  FAIL_REGULAR_EXPRESSION "^This test should fail")
"""
            )
        file = CTestTestGenerator(os.getcwd(), "CTestTestfile.cmake")
        [spec] = file.lock()
        mkdirp("./foo")
        runner = JobRunner()
        with canary.config.override():
            workspace = ExecutionSpace(Path.cwd(), Path("foo"))
            job = Job(spec=spec, workspace=workspace)
            runner(job)
            assert job.status.is_failure()
            assert job.status.has_code(65)


@pytest.mark.skipif(which("cmake") is None, reason="cmake not on PATH")
def test_skip_regular_expression(tmpdir):
    with working_dir(tmpdir.strpath, create=True):
        with open("script.sh", "w") as fh:
            fh.write("#!/usr/bin/env bash\necho 'This test should be skipped'\nexit 1")
        set_executable("script.sh")
        with open("CTestTestfile.cmake", "w") as fh:
            fh.write(
                """\
add_test(test1 "./script.sh")
set_tests_properties(test1 PROPERTIES  SKIP_REGULAR_EXPRESSION "^This test should be skipped")
"""
            )
        file = CTestTestGenerator(os.getcwd(), "CTestTestfile.cmake")
        [spec] = file.lock()
        mkdirp("./foo")
        runner = JobRunner()
        with canary.config.override():
            workspace = ExecutionSpace(Path.cwd(), Path("foo"))
            job = Job(spec=spec, workspace=workspace)
            runner(job)
            assert job.status.is_skipped()


@pytest.mark.skipif(which("cmake") is None, reason="cmake not on PATH")
def test_pass_regular_expression(tmpdir):
    with working_dir(tmpdir.strpath, create=True):
        with open("script.sh", "w") as fh:
            fh.write("#!/usr/bin/env bash\necho 'This test should pass'\nexit 1")
        set_executable("script.sh")
        with open("CTestTestfile.cmake", "w") as fh:
            fh.write(
                """\
add_test(test1 "./script.sh")
set_tests_properties(test1 PROPERTIES  PASS_REGULAR_EXPRESSION "^This test should pass")
"""
            )
        file = CTestTestGenerator(os.getcwd(), "CTestTestfile.cmake")
        [spec] = file.lock()
        mkdirp("./foo")
        runner = JobRunner()
        with canary.config.override():
            workspace = ExecutionSpace(Path.cwd(), Path("foo"))
            job = Job(spec=spec, workspace=workspace)
            runner(job)
        assert job.status.is_success()
        assert job.status.code == 0


@pytest.mark.skipif(which("cmake") is None, reason="cmake not on PATH")
def test_regular_expressions_do_not_match_canary_log_lines(tmpdir):
    """Canary writes the test's name to the log before the test starts."""
    with working_dir(tmpdir.strpath, create=True):
        with open("CTestTestfile.cmake", "w") as fh:
            fh.write(
                """\
add_test(pass_name "false")
set_tests_properties(pass_name PROPERTIES PASS_REGULAR_EXPRESSION "pass_name")
add_test(fail_name "true")
set_tests_properties(fail_name PROPERTIES FAIL_REGULAR_EXPRESSION "fail_name")
add_test(skip_name "true")
set_tests_properties(skip_name PROPERTIES SKIP_REGULAR_EXPRESSION "skip_name")
"""
            )
        specs = CTestTestGenerator(os.getcwd(), "CTestTestfile.cmake").lock()
        runner = JobRunner()
        codes = {}
        with canary.config.override():
            for spec in specs:
                mkdirp(spec.name)
                job = Job(spec=spec, workspace=ExecutionSpace(Path.cwd(), Path(spec.name)))
                runner(job)
                assert spec.name in job.read_output()
                codes[spec.name] = job.status.code
    assert codes == {"pass_name": 65, "fail_name": 0, "skip_name": 0}


@pytest.mark.skipif(which("cmake") is None, reason="cmake not on PATH")
def test_a_test_without_its_working_directory_is_not_run(tmp_path):
    """No property can turn it into a pass or a skip, as in ctest."""
    properties = {
        "plain": "",
        "will_fail": "WILL_FAIL TRUE",
        "pass_regex": 'PASS_REGULAR_EXPRESSION "missing"',
        "skip_regex": 'SKIP_REGULAR_EXPRESSION "missing"',
        "skip_code": "SKIP_RETURN_CODE 2",
        "fixture": "WILL_FAIL TRUE FIXTURES_SETUP F",
    }
    lines = [
        f'add_test({name} "true")\n'
        f"set_tests_properties({name} PROPERTIES WORKING_DIRECTORY missing {prop})\n"
        for name, prop in properties.items()
    ]
    lines.append('add_test(needs_fixture "true")\n')
    lines.append("set_tests_properties(needs_fixture PROPERTIES FIXTURES_REQUIRED F)\n")
    (tmp_path / "CTestTestfile.cmake").write_text("".join(lines))
    with working_dir(tmp_path):
        assert CanaryCommand("run")(".").returncode != 0
        outcomes = {j.name: j.status.outcome.name for j in Workspace.load(tmp_path).load_jobs()}
    assert outcomes == {**dict.fromkeys(properties, "BROKEN"), "needs_fixture": "BLOCKED"}


def run_ctest_suite(directory: Path, text: str, *options: str) -> dict[str, str]:
    """The outcome of each test of a CTestTestfile.cmake with this *text*."""
    (directory / "CTestTestfile.cmake").write_text(text)
    with working_dir(directory):
        CanaryCommand("run")(*options, ".")
        jobs = Workspace.load(directory).load_jobs()
    return {job.spec.attributes["ctest_name"]: job.status.outcome.name for job in jobs}


@pytest.mark.skipif(which("cmake") is None, reason="cmake not on PATH")
def test_a_test_killed_by_a_signal_fails_whatever_its_properties(tmp_path):
    properties = {
        "will_fail": "WILL_FAIL TRUE",
        "pass": "PASS_REGULAR_EXPRESSION seen",
        "skip": "SKIP_REGULAR_EXPRESSION seen",
    }
    lines = [
        f'add_test({name} "sh" "-c" "echo seen; kill -SEGV $$")\n'
        f"set_tests_properties({name} PROPERTIES {prop})\n"
        for name, prop in properties.items()
    ]
    assert run_ctest_suite(tmp_path, "".join(lines)) == dict.fromkeys(properties, "FAILED")


@pytest.mark.skipif(which("cmake") is None, reason="cmake not on PATH")
def test_a_test_ctest_does_not_run_is_not_run(tmp_path):
    (tmp_path / "data.txt").touch()
    outcomes = run_ctest_suite(
        tmp_path,
        """\
add_test(not_executable "./data.txt")
set_tests_properties(not_executable PROPERTIES WILL_FAIL TRUE)
add_test(bad_operation "true")
set_tests_properties(bad_operation PROPERTIES ENVIRONMENT_MODIFICATION "A=bogus:1")
add_test(not_available NOT_AVAILABLE)
add_test(disabled "true")
set_tests_properties(disabled PROPERTIES DISABLED TRUE)
add_test(disabled_not_available NOT_AVAILABLE)
set_tests_properties(disabled_not_available PROPERTIES DISABLED TRUE)
add_test(good "true")
""",
    )
    assert outcomes == {
        "not_executable": "BROKEN",
        "bad_operation": "BROKEN",
        "not_available": "INVALID",
        "good": "SUCCESS",
    }


@pytest.mark.skipif(which("cmake") is None, reason="cmake not on PATH")
def test_a_resource_type_the_spec_file_does_not_have(tmp_path):
    (tmp_path / "spec.json").write_text('{"local": [{"gpus": [{"id": "0"}]}]}')
    suite = 'add_test(a "true")\nset_tests_properties(a PROPERTIES RESOURCE_GROUPS "fpgas:1")\n'
    options = ("--ctest-resource-spec-file", "spec.json")
    assert run_ctest_suite(tmp_path, suite, *options) == {"a": "BROKEN"}


@pytest.mark.skipif(which("cmake") is None, reason="cmake not on PATH")
@pytest.mark.parametrize("prop", ["SKIP_RETURN_CODE 1", "DISABLED TRUE"])
def test_a_skipped_or_disabled_setup_does_not_stop_the_fixture(tmp_path, prop):
    outcomes = run_ctest_suite(
        tmp_path,
        f"""\
add_test(setup "false")
set_tests_properties(setup PROPERTIES FIXTURES_SETUP f {prop})
add_test(use "true")
set_tests_properties(use PROPERTIES FIXTURES_REQUIRED f)
add_test(use_disabled "true")
set_tests_properties(use_disabled PROPERTIES FIXTURES_REQUIRED f DISABLED TRUE)
add_test(cleanup "true")
set_tests_properties(cleanup PROPERTIES FIXTURES_CLEANUP f)
""",
    )
    assert outcomes["use"] == outcomes["cleanup"] == "SUCCESS"


@pytest.mark.skipif(which("cmake") is None, reason="cmake not on PATH")
def test_the_fixtures_a_disabled_test_requires_are_ignored(tmp_path):
    outcomes = run_ctest_suite(
        tmp_path,
        """\
add_test(a "true")
set_tests_properties(a PROPERTIES FIXTURES_REQUIRED f FIXTURES_SETUP g)
add_test(b "true")
set_tests_properties(b PROPERTIES FIXTURES_SETUP f FIXTURES_REQUIRED g DISABLED TRUE)
""",
    )
    assert outcomes == {"a": "SUCCESS"}


@pytest.mark.skipif(which("cmake") is None, reason="cmake not on PATH")
def test_a_test_runs_after_what_its_disabled_dependency_depends_on(tmp_path):
    outcomes = run_ctest_suite(
        tmp_path,
        """\
add_test(last "test" "-e" "made")
set_tests_properties(last PROPERTIES DEPENDS middle)
add_test(middle "true")
set_tests_properties(middle PROPERTIES DEPENDS first DISABLED TRUE)
add_test(first "sh" "-c" "sleep 1; touch made; exit 1")
""",
    )
    assert outcomes == {"first": "FAILED", "last": "SUCCESS"}


@pytest.mark.skipif(which("cmake") is None, reason="cmake not on PATH")
def test_a_skip_expression_wins_over_a_fail_expression(tmp_path):
    suite = """\
add_test(a "echo" "skip bad")
set_tests_properties(a PROPERTIES SKIP_REGULAR_EXPRESSION skip FAIL_REGULAR_EXPRESSION bad)
"""
    assert run_ctest_suite(tmp_path, suite) == {"a": "SKIPPED"}


@pytest.mark.skipif(which("cmake") is None, reason="cmake not on PATH")
def test_a_relative_working_directory_is_from_the_top_directory(tmp_path):
    """As in ctest, whatever directory the test is added in and canary is run from."""
    test = 'add_test({0} "true")\nset_tests_properties({0} PROPERTIES WORKING_DIRECTORY rel)\n'
    for directory in ("build/rel", "build/sub", "elsewhere"):
        (tmp_path / directory).mkdir(parents=True)
    (tmp_path / "build/CTestTestfile.cmake").write_text(test.format("a") + "subdirs(sub)\n")
    (tmp_path / "build/sub/CTestTestfile.cmake").write_text(test.format("b"))
    with working_dir(tmp_path / "elsewhere"):
        assert CanaryCommand("run")("../build").returncode == 0
        jobs = Workspace.load(tmp_path / "elsewhere").load_jobs()
    assert len(jobs) == 2
    assert {job.spec.attributes["ctest_exec_dir"] for job in jobs} == {str(tmp_path / "build/rel")}


@pytest.mark.skipif(which("cmake") is None, reason="cmake not on PATH")
def test_an_earlier_test_can_make_the_working_directory(tmp_path):
    (tmp_path / "CTestTestfile.cmake").write_text(
        f"""\
add_test(make "mkdir" "{tmp_path}/made")
add_test(use "true")
set_tests_properties(use PROPERTIES WORKING_DIRECTORY "{tmp_path}/made" DEPENDS make)
"""
    )
    with working_dir(tmp_path):
        assert CanaryCommand("run")(".").returncode == 0


@pytest.mark.skipif(which("cmake") is None, reason="cmake not on PATH")
@pytest.mark.parametrize("prop", ["WILL_FAIL TRUE", 'PASS_REGULAR_EXPRESSION "Traceback"'])
def test_a_test_that_cannot_be_launched_is_an_error(tmpdir, prop):
    with working_dir(tmpdir.strpath, create=True):
        too_long = "x" * 3_000_000  # over the limit on Linux and macOS
        with open("CTestTestfile.cmake", "w") as fh:
            fh.write(f'add_test(test1 "echo" "{too_long}")\n')
            fh.write(f"set_tests_properties(test1 PROPERTIES {prop})\n")
        [spec] = CTestTestGenerator(os.getcwd(), "CTestTestfile.cmake").lock()
        mkdirp("./foo")
        with canary.config.override():
            job = Job(spec=spec, workspace=ExecutionSpace(Path.cwd(), Path("foo")))
            JobRunner()(job)
        assert job.status.is_error()


@pytest.mark.skipif(which("cmake") is None, reason="cmake not on PATH")
def test_fixtures(tmpdir):
    with working_dir(tmpdir.strpath, create=True):
        for f in (
            "emailResults",
            "testFoo",
            "testDb",
            "testDbWithFoo",
            "initDB",
            "userCreation",
            "deleteDB",
            "removeFoos",
        ):
            touchp(f)
            set_executable(f)
        with open("CTestTestfile.cmake", "w") as fh:
            fh.write(
                """\
# Example from https://cmake.org/cmake/help/latest/prop_test/FIXTURES_REQUIRED.html
add_test(testsDone   ./emailResults)
add_test(fooOnly     ./testFoo)
add_test(dbOnly      ./testDb)
add_test(dbWithFoo   ./testDbWithFoo)
add_test(createDB    ./initDB)
add_test(setupUsers  ./userCreation)
add_test(cleanupDB   ./deleteDB)
add_test(cleanupFoo  ./removeFoos)
set_tests_properties(setupUsers PROPERTIES DEPENDS createDB)
set_tests_properties(createDB   PROPERTIES FIXTURES_SETUP    DB)
set_tests_properties(setupUsers PROPERTIES FIXTURES_SETUP    DB)
set_tests_properties(cleanupDB  PROPERTIES FIXTURES_CLEANUP  DB)
set_tests_properties(cleanupFoo PROPERTIES FIXTURES_CLEANUP  Foo)
set_tests_properties(testsDone  PROPERTIES FIXTURES_CLEANUP  "DB;Foo")
set_tests_properties(fooOnly    PROPERTIES FIXTURES_REQUIRED Foo)
set_tests_properties(dbOnly     PROPERTIES FIXTURES_REQUIRED DB)
set_tests_properties(dbWithFoo  PROPERTIES FIXTURES_REQUIRED "DB;Foo")
set_tests_properties(dbOnly dbWithFoo createDB setupUsers cleanupDB PROPERTIES RESOURCE_LOCK DbAccess)
"""
            )
        file = CTestTestGenerator(os.getcwd(), "CTestTestfile.cmake")
        specs = file.lock()
        spec_map = {spec.name: spec for spec in specs}

        tests_done = spec_map["testsDone"]
        foo_only = spec_map["fooOnly"]
        db_only = spec_map["dbOnly"]
        db_with_foo = spec_map["dbWithFoo"]
        create_db = spec_map["createDB"]
        setup_users = spec_map["setupUsers"]
        cleanup_db = spec_map["cleanupDB"]
        cleanup_foo = spec_map["cleanupFoo"]

        assert set([_.spec.id for _ in setup_users.dependencies]) == {create_db.id}
        assert set([_.spec.id for _ in tests_done.dependencies]) == {
            create_db.id,
            foo_only.id,
            db_with_foo.id,
            db_only.id,
            setup_users.id,
        }
        assert foo_only.dependencies == []
        assert set([_.spec.id for _ in db_only.dependencies]) == {create_db.id, setup_users.id}
        assert set([_.spec.id for _ in db_with_foo.dependencies]) == {setup_users.id, create_db.id}
        assert set([_.spec.id for _ in cleanup_db.dependencies]) == {
            db_only.id,
            db_with_foo.id,
            create_db.id,
            setup_users.id,
        }
        assert set([_.spec.id for _ in cleanup_foo.dependencies]) == {foo_only.id, db_with_foo.id}

        for spec in specs:
            ids = [_.spec.id for _ in spec.dependencies]
            assert len(ids) == len(set(ids)), f"{spec.name} has duplicate dependencies"
        for cleanup in (tests_done, cleanup_db, cleanup_foo):
            assert {_.when for _ in cleanup.dependencies} == {"always"}, cleanup.name
        assert {_.when for _ in db_only.dependencies} == {"pass or skipped"}


@pytest.mark.skipif(which("cmake") is None, reason="cmake not on PATH")
@pytest.mark.parametrize(
    "setup,use,expected",
    [
        ("true", "false", {"fx_setup": "PASS", "fx_use": "FAIL", "fx_clean": "PASS"}),
        ("false", "true", {"fx_setup": "FAIL", "fx_use": "NOTRUN", "fx_clean": "PASS"}),
    ],
    ids=["requirer-fails", "setup-fails"],
)
def test_fixture_cleanup_runs_whatever_its_upstreams_do(tmpdir, setup, use, expected):
    with working_dir(tmpdir.strpath, create=True):
        with open("CMakeLists.txt", "w") as fh:
            fh.write(
                f"""\
cmake_minimum_required(VERSION 3.18)
project(fx NONE)
enable_testing()
add_test(NAME fx_setup COMMAND {setup})
add_test(NAME fx_use COMMAND {use})
add_test(NAME fx_clean COMMAND true)
set_tests_properties(fx_setup PROPERTIES FIXTURES_SETUP F)
set_tests_properties(fx_use PROPERTIES FIXTURES_REQUIRED F)
set_tests_properties(fx_clean PROPERTIES FIXTURES_CLEANUP F)
"""
            )
        with working_dir("build", create=True):
            subprocess.run(["cmake", ".."], check=True, capture_output=True)
        with working_dir("work", create=True):
            assert CanaryCommand("init")(".").returncode == 0
            cp = CanaryCommand("run")("../build", check=False)
            assert cp.returncode != 0
            rows = Workspace.load().db.connection.execute(
                "SELECT spec_name, status_category FROM results"
            )
            outcomes = dict(rows.fetchall())
        assert outcomes == expected


class Hook:
    def __init__(self, pool):
        self.pool = pool

    @canary.hookimpl(tryfirst=True)
    def canary_resource_pool_fill(self, config):
        return self.pool.getstate()


@pytest.mark.skipif(which("cmake") is None, reason="cmake not on PATH")
def test_parse_ctest_resource_env(tmpdir):
    """Example taken from https://cmake.org/cmake/help/latest/manual/ctest.1.html#id41"""
    with working_dir(tmpdir.strpath, create=True):
        touchp("script.py")
        set_executable("script.py")
        with open("CTestTestfile.cmake", "w") as fh:
            fh.write(
                """\
add_test(test1 "script.py")
set_tests_properties(test1 PROPERTIES RESOURCE_GROUPS "2,gpus:2;gpus:4,gpus:1,crypto_chips:2" _BACKTRACE_TRIPLES "CMakeLists.txt;0;")
"""
            )
        mkdirp("CMakeFiles")
        with open("CMakeCache.txt", "w") as fh:
            fh.write(f"PROJECT_SOURCE_DIR:INTERNAL={os.getcwd()}")

        pool = {
            "cpus": [
                {"id": "0", "slots": 1},
                {"id": "1", "slots": 1},
                {"id": "2", "slots": 1},
                {"id": "3", "slots": 1},
                {"id": "4", "slots": 1},
            ],
            "gpus": [
                {"id": "0", "slots": 2},
                {"id": "1", "slots": 4},
                {"id": "2", "slots": 2},
                {"id": "3", "slots": 1},
            ],
            "crypto_chips": [{"id": "card0", "slots": 4}],
        }
        with canary.config.override():
            mkdirp("./foo")
            pool = ResourcePool(
                {
                    "additional_properties": {},
                    "nodes": [{"id": os.uname().nodename, "resources": pool}],
                }
            )
            canary.config.pluginmanager.register(Hook(pool), "myhook")
            file = CTestTestGenerator(os.getcwd(), "CTestTestfile.cmake")
            [spec] = file.lock()
            workspace = ExecutionSpace(Path.cwd(), Path("foo"))
            job = Job(spec=spec, workspace=workspace)
            check = pool.accommodates(job.required_resources())
            if not check:
                raise ValueError(check.reason)
            resources = pool.checkout(job.required_resources())
            job.assign_resources(resources)
            setup_ctest(job)
            assert job.variables["CTEST_RESOURCE_GROUP_COUNT"] == "3"
            assert job.variables["CTEST_RESOURCE_GROUP_0"] == "gpus"
            assert job.variables["CTEST_RESOURCE_GROUP_1"] == "gpus"
            assert job.variables["CTEST_RESOURCE_GROUP_2"] == "crypto_chips,gpus"
            assert job.variables["CTEST_RESOURCE_GROUP_0_GPUS"] == "id:0,slots:2"
            assert job.variables["CTEST_RESOURCE_GROUP_1_GPUS"] == "id:2,slots:2"
            assert job.variables["CTEST_RESOURCE_GROUP_2_GPUS"] == "id:1,slots:4;id:3,slots:1"
            assert job.variables["CTEST_RESOURCE_GROUP_2_CRYPTO_CHIPS"] == "id:card0,slots:2"


def test_resource_group_vars_report_each_groups_slots():
    from types import SimpleNamespace

    from canary_cmake.ctest import resource_groups_vars

    groups = [[{"type": "gpus", "slots": 2}], [{"type": "gpus", "slots": 2}]]
    job = SimpleNamespace(
        spec=SimpleNamespace(attributes={"resource_groups": groups}),
        resources={"gpus": [{"id": "0", "slots": 4}]},
    )
    variables = resource_groups_vars(job)  # ty: ignore[invalid-argument-type]
    assert variables["CTEST_RESOURCE_GROUP_0_GPUS"] == "id:0,slots:2"
    assert variables["CTEST_RESOURCE_GROUP_1_GPUS"] == "id:0,slots:2"


@pytest.mark.skipif(which("cmake") is None, reason="cmake not on PATH")
def test_ctest_tests_run_and_report_as_in_ctest(tmpdir):
    with working_dir(tmpdir.strpath, create=True):
        with open("CMakeLists.txt", "w") as fh:
            fh.write(
                """\
cmake_minimum_required(VERSION 3.18)
project(p NONE)
enable_testing()
add_test(NAME ok COMMAND true)
add_test(NAME no_exe COMMAND /nonexistent/exe)
add_test(NAME dep_on_undefined COMMAND true)
set_tests_properties(dep_on_undefined PROPERTIES DEPENDS no_such_test)
add_test(NAME sub/dir COMMAND true)
add_test(NAME after_sub COMMAND true)
set_tests_properties(after_sub PROPERTIES DEPENDS sub/dir)
add_test(NAME skip_and_pass COMMAND sh -c "echo GOOD; exit 77")
set_tests_properties(skip_and_pass PROPERTIES SKIP_RETURN_CODE 77 PASS_REGULAR_EXPRESSION GOOD)
add_test(NAME fails COMMAND false)
add_test(NAME after_fails COMMAND true)
set_tests_properties(after_fails PROPERTIES DEPENDS fails)
"""
            )
        with working_dir("build", create=True):
            subprocess.run(["cmake", ".."], check=True, capture_output=True)
        with working_dir("work", create=True):
            assert CanaryCommand("init")(".").returncode == 0
            cp = CanaryCommand("run")("../build", check=False)
            rows = Workspace.load().db.connection.execute(
                "SELECT spec_name, status_outcome FROM results"
            )
            outcomes = dict(rows.fetchall())
    assert cp.returncode != 0
    assert outcomes == {
        "ok": "SUCCESS",
        "no_exe": "INVALID",
        "dep_on_undefined": "SUCCESS",
        "sub_dir": "SUCCESS",
        "after_sub": "SUCCESS",
        "skip_and_pass": "SKIPPED",
        "fails": "FAILED",
        "after_fails": "SUCCESS",
    }


@pytest.mark.skipif(which("cmake") is None, reason="cmake not on PATH")
def test_a_test_ctest_cannot_read_does_not_stop_the_others(tmp_path):
    outcomes = run_ctest_suite(
        tmp_path,
        """\
add_test(pass "true")
set_tests_properties(pass PROPERTIES PASS_REGULAR_EXPRESSION "(unclosed")
add_test(fail "true")
set_tests_properties(fail PROPERTIES FAIL_REGULAR_EXPRESSION "a**")
add_test(skip "true")
set_tests_properties(skip PROPERTIES SKIP_REGULAR_EXPRESSION "[z-a]")
add_test(no_directory "true")
set_tests_properties(no_directory PROPERTIES WORKING_DIRECTORY "")
add_test(other "true")
""",
    )
    assert outcomes == {
        "pass": "FAILED",
        "fail": "SUCCESS",
        "skip": "SUCCESS",
        "no_directory": "BROKEN",
        "other": "SUCCESS",
    }


@pytest.mark.parametrize(
    "pattern,output,expected",
    [
        ("^b", "a\nb\n", False),
        ("a$", "a\nb\n", False),
        ("^a\nb\n$", "a\nb", True),
        ("a.b", "a\nb", True),
        ("^..\n$", "\xc3\xa9", True),
        ("A.B", "A\xffB", True),
        ("a\rb\n", "a\rb\r\n", True),
        ("[a-c-e]", "d", True),
        ("[a-z-_]", "a", False),
        (r"\d", "5", False),
        (r"\d", "d", True),
        (r"1\.5", "1x5", False),
        ("a{3}", "aaa", False),
        ("a{3}", "a{3}", True),
        (r"[\]", "\\", True),
        ("[]a]", "]", True),
        ("[^]a]", "]a", True),
        ("[a-c]+[.]", "xbc.", True),
        ("(a|b)?c", "c", True),
        ("x*", "", True),
        ("*", "*", False),
        ("a+?", "a", False),
        ("^*", "a", False),
        ("(", "(", False),
        ("[", "[", False),
        ("a\\", "a\\", False),
    ],
)
def test_regular_expressions_match_as_in_ctest(pattern, output, expected):
    assert matches(pattern, output.encode("latin-1")) is expected


@pytest.mark.skipif(which("cmake") is None, reason="cmake not on PATH")
def test_list_operations_add_no_empty_entry(tmp_path, monkeypatch):
    """An empty entry in PATH or LD_LIBRARY_PATH is the current directory."""
    monkeypatch.delenv("UNSET", raising=False)
    monkeypatch.setenv("EMPTY", "")
    monkeypatch.setenv("FULL", "x")
    cases = {
        "UNSET": ("/a:/b", "/b:/a", "a;b"),
        "EMPTY": ("/a:/b", "/b:/a", "a;b"),
        "FULL": ("x:/a:/b", "/b:/a:x", "x;a;b"),
    }
    lines = []
    for name, expected in cases.items():
        operations = (
            f"{name}=path_list_append:/a;{name}=path_list_append:/b",
            f"{name}=path_list_prepend:/a;{name}=path_list_prepend:/b",
            f"{name}=cmake_list_append:a;{name}=cmake_list_append:b",
        )
        for i, (mods, value) in enumerate(zip(operations, expected)):
            lines.append(
                f'add_test({name}_{i} "sh" "-c" [==[test "${name}" = "{value}"]==])\n'
                f'set_tests_properties({name}_{i} PROPERTIES ENVIRONMENT_MODIFICATION "{mods}")\n'
            )
    outcomes = run_ctest_suite(tmp_path, "".join(lines))
    assert len(outcomes) == 9 and set(outcomes.values()) == {"SUCCESS"}


@pytest.mark.skipif(which("cmake") is None, reason="cmake not on PATH")
def test_the_slots_of_a_resource_group_come_from_one_gpu(tmp_path):
    spec_file = tmp_path / "gpus.json"
    gpus = [{"id": "0", "slots": 2}, {"id": "1", "slots": 4}]
    spec_file.write_text(json.dumps({"local": [{"gpus": gpus}]}))
    groups = {
        "three": "gpus:3",
        "mixed": "2,gpus:1;gpus:4",
        "two": "3,gpus:2",
        "none": "gpus:0,gpus:3",
    }
    lines = [
        f'add_test({name} "true")\n'
        f'set_tests_properties({name} PROPERTIES RESOURCE_GROUPS "{value}")\n'
        for name, value in groups.items()
    ]
    outcomes = run_ctest_suite(tmp_path, "".join(lines), f"--ctest-resource-spec-file={spec_file}")
    assert outcomes == dict.fromkeys(groups, "SUCCESS")
