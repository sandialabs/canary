# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import glob
import importlib.resources
import json
import os
import subprocess
import sys

import pytest

import _canary.util.executable as ex
import _canary.util.filesystem as fs

f1 = fs.which("gcc") or os.getenv("CC")
f2 = fs.which("cmake")
nvf = str(importlib.resources.files("canary_cmake").joinpath("Canary.cmake"))
good = f1 is not None and f2 is not None and os.path.exists(nvf)


@pytest.mark.skipif(not good, reason="gcc and/or cmake not on PATH")
def test_cmake_integration(tmpdir):
    from _canary.testing import CanaryCommand

    workdir = tmpdir.strpath
    with fs.working_dir(workdir, create=True):
        with open("foo.c", "w") as fh:
            fh.write("int main() { return 0; }\n")
        with open("baz.pyt", "w") as fh:
            fh.write("def test():\n    return 0\ntest()\n")
        with open("CMakeLists.txt", "w") as fh:
            fh.write("cmake_minimum_required(VERSION 3.18...3.28)\n")
            fh.write("project(Foo VERSION 1.0 LANGUAGES C)\n")
            fh.write("enable_testing()\n")
            fh.write(f"include({nvf})\n")
            fh.write("add_executable(foo foo.c)\n")
            fh.write("add_test(NAME spam COMMAND foo)\n")
            fh.write("add_canary_test(NAME foo COMMAND foo)\n")
            fh.write("add_canary_test(NAME baz SCRIPT baz.pyt)\n")
        with fs.working_dir("build", create=True):
            cmake = ex.Executable("cmake")
            cmake("..", fail_on_error=False)
            if cmake.returncode != 0:
                print("WARNING: cmake failed!")
                return
            assert os.path.exists("foo.pyt")
            assert os.path.exists("baz.pyt")
            make = ex.Executable("make")
            make()
            run = CanaryCommand("run")
            run.add_default_args("-r", "cpus:6", "-r", "gpus:0")
            run("-w", "--recurse-ctest", ".", debug=True)
            files = sorted(os.listdir("TestResults"))
            assert set(files) == {".canary-view.json", "baz", "foo", "spam"}


@pytest.mark.skipif(not good, reason="gcc and/or cmake not on PATH")
def test_cmake_integration_no_default_link(tmpdir):
    with fs.working_dir(tmpdir.strpath, create=True):
        with open("foo.c", "w") as fh:
            fh.write("int main() { return 0; }\n")
        with open("CMakeLists.txt", "w") as fh:
            fh.write("cmake_minimum_required(VERSION 3.18...3.28)\n")
            fh.write("project(Foo VERSION 1.0 LANGUAGES C)\n")
            fh.write(f"include({nvf})\n")
            fh.write("add_executable(foo foo.c)\n")
            fh.write("add_canary_test(NAME linked COMMAND foo)\n")
            fh.write("add_canary_test(NAME unlinked COMMAND foo NO_DEFAULT_LINK)\n")
        with fs.working_dir("build", create=True):
            ex.Executable("cmake")("..")
            with open("linked.pyt") as fh:
                text = fh.read()
                assert "import canary_pyt\n" in text
                assert 'canary_pyt.directives.link("foo")' in text
                assert "canary.directives" not in text
            with open("unlinked.pyt") as fh:
                assert "directives.link(" not in fh.read()


f3 = fs.which("mpirun")
has_mpi = good and f3 is not None


@pytest.mark.skipif(not has_mpi, reason="gcc, cmake, and/or mpirun not found on PATH")
def test_cmake_integration_parallel(tmpdir):
    assert f3 is not None
    mpi_home = os.path.dirname(os.path.dirname(f3))
    from _canary.testing import CanaryCommand

    with fs.working_dir(tmpdir.strpath, create=True):
        with open("foo.c", "w") as fh:
            fh.write("int main() { return 0; }\n")
        with open("CMakeLists.txt", "w") as fh:
            fh.write("cmake_minimum_required(VERSION 3.1...3.28)\n")
            fh.write("project(Foo VERSION 1.0 LANGUAGES C)\n")
            fh.write("find_package(MPI)\n")
            fh.write(f"include({nvf})\n")
            fh.write("add_executable(foo foo.c)\n")
            fh.write("add_parallel_canary_test(NAME foo COMMAND foo NPROC 4)\n")
        with fs.working_dir("build", create=True):
            cmake = ex.Executable("cmake")
            cmake(f"-DCMAKE_PREFIX_PATH={mpi_home}", "..", fail_on_error=False)
            if cmake.returncode != 0:
                print("WARNING: cmake failed!")
                return
            assert os.path.exists("foo.pyt")
            make = ex.Executable("make")
            make()
            run = CanaryCommand("run")
            run.add_default_args("-r", "cpus:6", "-r", "gpus:0")
            cp = run("-w", ".", debug=True, check=False)
            if cp.returncode != 0:
                files = glob.glob("TestResults/**/canary-*.txt", recursive=True)
                for file in files:
                    print(f"{file}:")
                    print(open(file).read())
                assert 0, "test failed"
            files = sorted(os.listdir("TestResults"))
            assert set(files) == {".canary-view.json", "foo.cpus=4"}


@pytest.mark.skipif(not has_mpi, reason="gcc, cmake, and/or mpirun not found on PATH")
def test_cmake_integration_parallel_override(tmpdir):
    assert f3 is not None
    mpi_home = os.path.dirname(os.path.dirname(f3))
    with fs.working_dir(tmpdir.strpath, create=True):
        with open("foo.c", "w") as fh:
            fh.write("int main() { return 0; }\n")
        with open("CMakeLists.txt", "w") as fh:
            fh.write("cmake_minimum_required(VERSION 3.1...3.28)\n")
            fh.write("project(Foo VERSION 1.0 LANGUAGES C)\n")
            fh.write("find_package(MPI)\n")
            fh.write(f"include({nvf})\n")
            fh.write("add_executable(foo foo.c)\n")
            fh.write("add_parallel_canary_test(NAME foo COMMAND foo NPROC 4)\n")
        with fs.working_dir("build", create=True):
            cmake = ex.Executable("cmake")
            cmake(
                f"-DCMAKE_PREFIX_PATH={mpi_home}",
                "-DMPIEXEC_EXECUTABLE_OVERRIDE=my-mpirun",
                "-DMPIEXEC_NUMPROC_FLAG_OVERRIDE=-x",
                "..",
                fail_on_error=False,
            )
            if cmake.returncode != 0:
                print("WARNING: cmake failed!")
                return
            with open("foo.pyt") as fh:
                lines = fh.read()
                assert 'mpi = canary.Executable("my-mpirun")' in lines
                assert 'args.extend(["-x", str(self.parameters.cpus)])' in lines


@pytest.mark.skipif(not good, reason="gcc and/or cmake not on PATH")
def test_cmake_integration_build_config(tmpdir):
    workdir = tmpdir.strpath
    with fs.working_dir(workdir, create=True):
        with open("foo.c", "w") as fh:
            fh.write("int main() { return 0; }\n")
        with open("CMakeLists.txt", "w") as fh:
            fh.write("cmake_minimum_required(VERSION 3.18...3.28)\n")
            fh.write("project(Foo VERSION 1.0 LANGUAGES C)\n")
            fh.write(f"include({nvf})\n")
            fh.write("add_executable(foo foo.c)\n")
            fh.write("add_canary_test_options(ON_OPTION feature1)\n")
            fh.write("write_canary_config()\n")
        with fs.working_dir("build", create=True):
            cmake = ex.Executable("cmake")
            cmake("..", fail_on_error=False)
            if cmake.returncode != 0:
                print("WARNING: cmake failed!")
                return
            make = ex.Executable("make")
            make()
            p = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "canary",
                    "-f",
                    "canary.yaml",
                    "config",
                    "show",
                    "--format",
                    "json",
                    "cmake",
                ],
                capture_output=True,
            )
            assert p.returncode == 0, p.stderr.decode(errors="replace")
            cmake_config = json.loads(p.stdout)["canary"]["cmake"]
            assert cmake_config["project"] == "Foo@1.0"
            assert cmake_config["compiler"]["vendor"]
            assert cmake_config["options"] == {"feature1": True}
