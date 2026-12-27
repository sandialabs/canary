# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from _canary.core.jobspec import short_id
from _canary.testing import CanaryCommand
from _canary.util.filesystem import working_dir


def batch_dirs():
    from canary_hpc.batchspec import read_batch

    locks = sorted(Path(".canary/sessions").glob("*/*/testcase.lock"))
    return [str(lock.parent) for lock in locks if read_batch(lock.parent)]


def glob_files_in_session(pattern):
    return [f for d in batch_dirs() for f in glob.glob(f"{d}/**/{pattern}", recursive=True)]


def assert_success(cp: subprocess.CompletedProcess) -> None:
    if cp.returncode == 0:
        return

    print(f"canary command failed with returncode={cp.returncode}")

    stdout = getattr(cp, "stdout", None)
    stderr = getattr(cp, "stderr", None)
    if stdout:
        print("\n--- stdout ---")
        print(stdout)
    if stderr:
        print("\n--- stderr ---")
        print(stderr)

    for file in glob_files_in_session("canary-out.txt"):
        print(f"\n--- {file} ---")
        try:
            print(open(file).read())
        except OSError as e:
            print(f"failed to read {file}: {e}")

    log = ".canary/var/log/canary.0.log"
    if os.path.exists(log):
        print(f"\n--- {log} ---")
        try:
            print(open(log).read())
        except OSError as e:
            print(f"failed to read {log}: {e}")

    assert cp.returncode == 0


def write_basic_tests(n: int = 12) -> None:
    for i in range(n):
        with open(f"test_{i}.pyt", "w") as fh:
            fh.write(
                """\
import sys
import canary_pyt
canary_pyt.directives.keywords('long')
def test():
    pass
if __name__ == '__main__':
    sys.exit(test())
"""
            )


def write_one_basic_test() -> None:
    with open("test_0.pyt", "w") as fh:
        fh.write(
            """\
import sys
def test():
    pass
if __name__ == '__main__':
    sys.exit(test())
"""
        )


def assert_testresults_contains_basic_tests(n: int = 12) -> None:
    dirs = os.listdir("TestResults")
    expected = [".canary-view.json"] + [f"test_{i}" for i in range(n)]
    assert sorted(expected) == sorted(dirs)


def assert_batch_files(expected_count: int) -> None:
    files = glob_files_in_session("*.sh")
    assert len(files) == expected_count

    files = glob_files_in_session("canary-out.txt")
    assert len(files) == expected_count


def assert_scheduler_args_written(file: str) -> None:
    found = 0
    for line in open(file):
        if re.search(r"#\s*BASH:? -l place=scatter:excl", line):
            found += 1
        elif re.search(r"#\s*BASH:? -q debug", line):
            found += 1
        elif re.search(r"#\s*BASH:? -A XYZ123", line):
            found += 1
    assert found == 3


def test_batched(tmpdir):
    # add long keyword so that batches have a length to minimize when partitioning
    with working_dir(tmpdir.strpath, create=True):
        write_basic_tests(12)

        hpc = CanaryCommand("hpc", in_process=True)
        cp = hpc("run", "-w", "--batch-spec=count=4", "--scheduler=shell", ".", debug=True)
        assert_success(cp)

        assert_testresults_contains_basic_tests(12)
        assert_batch_files(expected_count=4)


def test_batched_writes_meta(tmpdir):
    with working_dir(tmpdir.strpath, create=True):
        write_basic_tests(12)

        hpc = CanaryCommand("hpc", in_process=True)
        cp = hpc("run", "-w", "--batch-spec=count=4", "--scheduler=shell", ".", debug=True)
        assert_success(cp)

        (file,) = glob.glob(".canary/sessions/*/batches.json")
        meta = json.load(open(file))
        assert meta["batching"]["count"] == 4
        assert meta["batching"]["duration"] is None
        assert len(meta["batches"]) == 4
        assert sum(b["jobs"] for b in meta["batches"]) == 12
        for batch in meta["batches"]:
            assert os.path.isdir(os.path.join(os.path.dirname(file), batch["dir"]))


def test_batched_extra_args(tmpdir):
    # add long keyword so that batches have a length to minimize when partitioning
    with working_dir(tmpdir.strpath, create=True):
        write_basic_tests(12)

        hpc = CanaryCommand("hpc", in_process=True)
        args = ["run", "-w", "--batch-spec=count:4", "--scheduler=shell"]
        args.append("--scheduler-args='-l place=scatter:excl,-q debug,-A XYZ123'")
        args.append(".")
        cp = hpc(*args)
        assert_success(cp)

        assert_testresults_contains_basic_tests(12)

        files = glob_files_in_session("*.sh")
        assert len(files) == 4
        assert_scheduler_args_written(files[0])

        files = glob_files_in_session("canary-out.txt")
        assert len(files) == 4


def test_batched_legacy(tmpdir):
    # add long keyword so that batches have a length to minimize when partitioning
    with working_dir(tmpdir.strpath, create=True):
        write_basic_tests(12)

        run = CanaryCommand("run", in_process=True)
        cp = run("-w", "-b", "spec=count:4", "-b", "backend=shell", ".")
        assert_success(cp)

        assert_testresults_contains_basic_tests(12)
        assert_batch_files(expected_count=4)


def test_a_batch_configuration_is_its_pool_over_the_session_configuration(tmpdir):
    with working_dir(tmpdir.strpath, create=True):
        write_basic_tests(4)
        run = CanaryCommand("run", in_process=True)
        cp = run("-w", "-b", "spec=count:2", "-b", "backend=shell", ".")
        assert_success(cp)
        files = glob_files_in_session("config.json")
        assert len(files) == 2
        for file in files:
            layer = json.load(open(file))
            assert set(layer) == {"layer_of", "data"}
            pool = layer["data"]["resource_pool"]
            assert [node["id"] for node in pool["nodes"]] == ["0"]  # the batch's one node
            assert "modifiers" not in pool["additional_properties"]
            session_file = os.path.normpath(os.path.join(os.path.dirname(file), layer["layer_of"]))
            assert session_file == os.path.join(
                os.path.dirname(os.path.dirname(file)), "config.json"
            )
            assert json.load(open(session_file))["data"]["resource_pool"]["nodes"]
            assert (
                _batch_child_pool(file)
                == json.load(open(os.path.join(os.path.dirname(file), "resource_pool.json")))[
                    "resource_pool"
                ]["nodes"]
            )


def _batch_child_pool(config_file: str) -> list:
    """The pool nodes a batch child runs on, from its configuration file."""
    from _canary import config
    from _canary.config.config import read_snapshot_file

    with config.override():
        config._config._apply_snapshot(read_snapshot_file(config_file))  # ty: ignore[unresolved-attribute]
        return config.resource_manager.get_pool().getstate()["nodes"]


def test_batched_extra_args_legacy(tmpdir):
    # add long keyword so that batches have a length to minimize when partitioning
    with working_dir(tmpdir.strpath, create=True):
        write_basic_tests(12)

        run = CanaryCommand("run", in_process=True)
        args = ["-w", "-b", "spec=count:4", "-b", "scheduler=shell"]
        args.extend(["-b", "args='-l place=scatter:excl,-q debug,-A XYZ123'"])
        args.append(".")
        cp = run(*args)
        assert_success(cp)

        assert_testresults_contains_basic_tests(12)

        files = glob_files_in_session("*.sh")
        assert len(files) == 4
        assert_scheduler_args_written(files[0])

        files = glob_files_in_session("canary-out.txt")
        assert len(files) == 4


def test_the_backstop_keeps_the_results_of_jobs_that_finished(tmpdir):
    from _canary.workspace.workspace import Workspace

    with working_dir(tmpdir.strpath, create=True):
        write_one_basic_test()
        Path("slow.pyt").write_text("import time\nif __name__ == '__main__':\n    time.sleep(60)\n")
        # The shell backend does not enforce the wall limit: canary stops the batch at twice it.
        args = ["-w", "-b", "spec=count:1", "-b", "backend=shell", "-b", "option=--time=5s", "."]
        CanaryCommand("run")(*args, check=False)
        results = {r["spec_name"]: r for r in Workspace.load().db.get_results().values()}
        slow = results.pop("slow")["status"]
        assert not slow.is_success() and "not submitted" not in slow.reason
        assert [r["status"].outcome.name for r in results.values()] == ["SUCCESS"]


def write_mixed_tests(pass_names: list[str], fail_names: list[str], control_file: str) -> None:
    """Write passing tests and conditionally-failing tests governed by a control file."""
    for name in pass_names:
        with open(f"{name}.pyt", "w") as fh:
            fh.write(
                """\
import sys
import canary_pyt
canary_pyt.directives.keywords('long')
def test():
    pass
if __name__ == '__main__':
    sys.exit(test())
"""
            )
    for name in fail_names:
        with open(f"{name}.pyt", "w") as fh:
            fh.write(
                f"""\
import sys
import pathlib
import canary_pyt
canary_pyt.directives.keywords('long')
def test():
    if pathlib.Path({control_file!r}).read_text().strip() == "fail":
        sys.exit(1)
if __name__ == '__main__':
    sys.exit(test())
"""
            )


def test_hpc_rerun_not_pass_skips_passing_jobs(tmpdir):
    """Regression: --only=not_pass on a second HPC run must not re-execute passing jobs.

    First run:  4 passing tests + 4 failing tests in 2 batches.
    Second run (--only=not_pass, sentinel fixed): only the 4 previously-failing
    jobs should run.  The 4 passing jobs must keep their first-session results
    and must not acquire a new result row in the DB.
    """
    with working_dir(tmpdir.strpath, create=True):
        control = os.path.join(tmpdir.strpath, "control.txt")
        with open(control, "w") as fh:
            fh.write("fail")

        # 4 always-passing + 4 conditionally-failing tests → 2 batches of 4
        pass_names = [f"pass_{i}" for i in range(4)]
        fail_names = [f"fail_{i}" for i in range(4)]
        write_mixed_tests(pass_names, fail_names, control)

        hpc = CanaryCommand("hpc", in_process=True)

        # First run: all 8 tests run; 4 pass, 4 fail
        cp1 = hpc(
            "run",
            "-w",
            "--batch-spec=count=2",
            "--scheduler=shell",
            ".",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        # Don't assert returncode — we expect 4 failures

        session1_batches = [os.path.join(d, "canary-out.txt") for d in batch_dirs()]
        assert len(session1_batches) == 2, (
            f"Expected 2 batch output files after first run, got {len(session1_batches)}"
        )

        # Record the DB state: note the session for each spec after run 1
        import sqlite3

        db_path = os.path.join(".canary", "var", "lib", "workspace.sqlite3")
        conn = sqlite3.connect(db_path)
        rows_after_run1 = {
            row[0]: (row[1], row[2])  # spec_id → (session, category)
            for row in conn.execute(
                "SELECT spec_id, session, status_category FROM results"
            ).fetchall()
        }
        conn.close()

        assert sum(1 for _, (_, cat) in rows_after_run1.items() if cat == "PASS") == 4
        assert sum(1 for _, (_, cat) in rows_after_run1.items() if cat == "FAIL") == 4

        # Fix the failing tests
        with open(control, "w") as fh:
            fh.write("pass")

        # Second run: --only=not_pass — only the 4 failing jobs should re-run
        cp2 = hpc(
            "run",
            "--only=not_pass",
            "--batch-spec=count=2",
            "--scheduler=shell",
            ".",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        assert cp2.returncode == 0, (
            f"Second run failed (rc={cp2.returncode})\nstdout: {cp2.stdout}\nstderr: {cp2.stderr}"
        )

        # Check DB: passing jobs must still have session1 as their latest session.
        # If they were re-run, they'd have a new (later) session.
        conn = sqlite3.connect(db_path)
        rows_after_run2 = conn.execute(
            "SELECT spec_id, session, status_category FROM results"
        ).fetchall()
        conn.close()

        # Group by spec_id: keep only the latest session per spec
        latest: dict[str, tuple[str, str]] = {}
        for spec_id, session, category in rows_after_run2:
            if spec_id not in latest or session > latest[spec_id][0]:
                latest[spec_id] = (session, category)

        for spec_id, (sess, cat) in rows_after_run1.items():
            new_sess, new_cat = latest[spec_id]
            if cat == "PASS":
                # Passing job must not have been re-run: still in its first session
                assert new_sess == sess, (
                    f"Passing job {spec_id[:12]} was re-run: "
                    f"session changed from {sess} to {new_sess}"
                )
            else:
                # Failing job must have been re-run: new session, now PASS
                assert new_sess != sess, (
                    f"Failing job {spec_id[:12]} was NOT re-run: still in session {new_sess}"
                )
                assert new_cat == "PASS", (
                    f"Failing job {spec_id[:12]} re-ran but is still {new_cat}"
                )


def test_hpc_rejects_canary_resource_overrides(tmpdir):
    with working_dir(tmpdir.strpath, create=True):
        write_one_basic_test()

        hpc = CanaryCommand("hpc", in_process=True)
        hpc.add_default_args("-r", "cpus=6")
        cp = hpc(
            "run",
            "-w",
            "--batch-spec=count=1",
            "--scheduler=shell",
            ".",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
        )

        assert cp.returncode != 0
        assert "the resource pool was not built by the" in cp.stderr
        assert "(its source: -r)" in cp.stderr
        assert not os.path.exists("TestResults")


def test_hpc_rejects_canary_resource_overrides_legacy(tmpdir):
    with working_dir(tmpdir.strpath, create=True):
        write_one_basic_test()

        run = CanaryCommand("run", in_process=True)
        run.add_default_args("-r", "cpus=6")
        cp = run(
            "-w",
            "-b",
            "spec=count:1",
            "-b",
            "backend=shell",
            ".",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
        )

        assert cp.returncode != 0
        assert "the resource pool was not built by the" in cp.stderr
        assert "(its source: -r)" in cp.stderr
        assert not os.path.exists("TestResults")


def test_hpc_rejects_a_configured_pool(tmpdir):
    with working_dir(tmpdir.strpath, create=True):
        write_one_basic_test()
        with open("pool.yaml", "w") as fh:
            fh.write("canary:\n  resource_pool:\n    nodes:\n")
            fh.write("    - id: n0\n      resources: {cpus: [{id: '0'}]}\n")
        hpc = CanaryCommand("hpc", in_process=True)
        hpc.add_default_args("-f", "pool.yaml")
        cp = hpc(
            "run",
            "-w",
            "--batch-spec=count=1",
            "--scheduler=shell",
            ".",
            stderr=subprocess.PIPE,
            encoding="utf-8",
        )
        assert cp.returncode != 0
        assert "(its source: a configured resource_pool)" in cp.stderr


def test_hpc_runs_with_oversubscribe_and_its_batches_get_the_slots(tmpdir):
    with working_dir(tmpdir.strpath, create=True):
        write_basic_tests(2)
        hpc = CanaryCommand("hpc", in_process=True)
        cp = hpc(
            "run",
            "-w",
            "--batch-spec=count=2",
            "--scheduler=shell",
            "--oversubscribe",
            "cpus=2",
            ".",
        )
        assert cp.returncode == 0, cp.stdout
        files = glob_files_in_session("resource_pool.json")
        assert len(files) == 2
        for file in files:
            pool = json.load(open(file))["resource_pool"]
            assert pool["additional_properties"]["oversubscribe"] == {"cpus": 2}
            for node in pool["nodes"]:
                assert {cpu["slots"] for cpu in node["resources"]["cpus"]} == {2}
            config_file = os.path.join(os.path.dirname(file), "config.json")
            child = _batch_child_pool(config_file)
            assert {cpu["slots"] for node in child for cpu in node["resources"]["cpus"]} == {2}


def test_absolute_pythonpath_resolves_relative_entries(tmpdir, monkeypatch):
    """Relative PYTHONPATH entries resolve against the invocation dir.

    The batch child runs in the batch workspace, so a relative entry (the
    documented ``PYTHONPATH=src/hooks``) must be made absolute or command-line
    ``-p`` plugins loaded from it cannot be imported.
    """
    import _canary.config as c
    from canary_hpc.batchexec import HPCConnectRunner

    with c.override():
        c._config.invocation_dir = tmpdir.strpath
        abs_entry = os.path.join(tmpdir.strpath, "abs")
        monkeypatch.setenv("PYTHONPATH", os.pathsep.join(["rel/hooks", abs_entry, ""]))
        result = HPCConnectRunner._absolute_pythonpath()

    assert result is not None
    entries = result.split(os.pathsep)
    assert entries[0] == os.path.join(tmpdir.strpath, "rel", "hooks")
    assert entries[1] == abs_entry
    assert entries[2] == ""


def test_absolute_pythonpath_returns_none_when_unset(monkeypatch):
    from canary_hpc.batchexec import HPCConnectRunner

    monkeypatch.delenv("PYTHONPATH", raising=False)
    assert HPCConnectRunner._absolute_pythonpath() is None


def test_batched_hostile_environment_value_is_not_executed(tmpdir):
    """Batch env values with quotes/$/backticks must neither break nor inject into the script."""
    import os

    hostile = 'x"; touch INJECTED; echo "$(touch INJECTED2)`touch INJECTED3`'
    with working_dir(tmpdir.strpath, create=True):
        with open("t.pyt", "w") as fh:
            fh.write(
                "import os, sys\n"
                "if __name__ == '__main__':\n"
                "    v = os.environ.get('CANARY_TEST_HOSTILE')\n"
                f"    sys.exit(0 if v == {hostile!r} else 1)\n"
            )
        # A plugin that injects the hostile value into every batch's environment.
        with open("hostile_plugin.py", "w") as fh:
            fh.write(
                "import canary_hpc.batchexec as be\n"
                "_orig = be.HPCConnectRunner.rc_environ\n"
                "def rc_environ(self, batch):\n"
                "    env = _orig(self, batch)\n"
                f"    env['CANARY_TEST_HOSTILE'] = {hostile!r}\n"
                "    return env\n"
                "be.HPCConnectRunner.rc_environ = rc_environ\n"
            )
        hpc = CanaryCommand("hpc", in_process=True)
        hpc.add_default_args("-p", os.path.abspath("hostile_plugin.py"))
        cp = hpc("run", "-w", "--scheduler=shell", "t.pyt", debug=True)
        assert_success(cp)
        for name in ("INJECTED", "INJECTED2", "INJECTED3"):
            hits = glob_files_in_session(name) + ([name] if os.path.exists(name) else [])
            assert not hits, f"command injection via batch environment: {hits}"


OPTION_PLUGIN = """\
import os
import canary


@canary.hookimpl
def canary_addoption(parser):
    parser.add_argument(
        "--probe-count", dest="probe_count", type=int, command="run", group="probe", help="N"
    )


@canary.hookimpl
def canary_runtest_start(case):
    pool = canary.config.resource_manager.get_pool()
    with open(os.path.join(os.environ["PROBE_DIR"], case.name + ".probe"), "w") as fh:
        fh.write(f"{canary.config.getoption('probe_count')} {pool.get_property('source')}")
"""


def drop_probe_plugin(monkeypatch):
    """Keep another in-process test's probe plugin out of ``sys.modules``; setitem
    first so the undo also removes the one this test imports."""
    monkeypatch.setitem(sys.modules, "probe_plugin_hpc", None)
    monkeypatch.delitem(sys.modules, "probe_plugin_hpc")


def test_a_batch_job_reads_the_options_of_the_run(tmpdir, monkeypatch):
    """A plugin's run option reaches the jobs in a batch, as it reaches local jobs."""
    with working_dir(tmpdir.strpath, create=True):
        write_basic_tests(1)
        with open("probe_plugin_hpc.py", "w") as fh:
            fh.write(OPTION_PLUGIN)
        monkeypatch.setenv("PROBE_DIR", os.getcwd())
        drop_probe_plugin(monkeypatch)
        run = CanaryCommand("run", in_process=True)
        run.add_default_args("-p", os.path.abspath("probe_plugin_hpc.py"))
        cp = run("-w", "-b", "scheduler=shell", "--probe-count", "3", ".")
        assert_success(cp)
        # The batch's own job runs in this process, on the backend's pool.
        assert open("batch.probe").read() == "3 canary hpc"
        probes = set(glob.glob("*.probe")) - {"batch.probe"}
        assert probes
        for probe in probes:
            assert open(probe).read() == "3 hpc-batch"


def test_a_batch_runs_again_from_its_directory(tmpdir, monkeypatch):
    """``python3 -m canary_hpc.exec BATCH_DIR`` reruns a batch with what the batch recorded,
    in a new session whose parent is the batch."""
    with working_dir(tmpdir.strpath, create=True):
        write_basic_tests(1)
        with open("probe_plugin_hpc.py", "w") as fh:
            fh.write(OPTION_PLUGIN)
        monkeypatch.setenv("PROBE_DIR", os.getcwd())
        drop_probe_plugin(monkeypatch)
        run = CanaryCommand("run", in_process=True)
        run.add_default_args("-p", os.path.abspath("probe_plugin_hpc.py"))
        assert_success(run("-w", "-b", "scheduler=shell", "--probe-count", "3", "."))
        (batch_dir,) = batch_dirs()
        environment = json.load(open(os.path.join(batch_dir, "environment.json")))
        assert environment["CANARY_HPC_BATCH"].startswith(os.path.basename(batch_dir))
        for probe in glob.glob("*.probe"):
            os.remove(probe)
        env = {k: v for k, v in os.environ.items() if not k.startswith("CANARY")}
        relative = os.path.relpath(batch_dir)
        cp = subprocess.run(
            [sys.executable, "-m", "canary_hpc.exec", relative],
            env=env,
            capture_output=True,
            text=True,
        )
        assert cp.returncode == 0, cp.stdout + cp.stderr
        probes = glob.glob("*.probe")
        assert probes
        for probe in probes:
            assert open(probe).read() == "3 hpc-batch"
        locks = [json.load(open(f)) for f in glob.glob(".canary/sessions/*/session.lock")]
        launched = [lock for lock in locks if lock["parent"]]
        assert len(launched) == 2  # the run's and the rerun's
        assert {lock["parent"]["job"] for lock in launched} == {environment["CANARY_HPC_BATCH"]}
        for lock in launched:
            assert lock["argv"][:3] == ["python3", "-m", "canary_hpc.exec"]
            assert Path(lock["argv"][3]).name.startswith("local-")


def test_canary_hpc_exec_rejects_a_directory_that_is_not_a_batch(tmpdir):
    import sys

    cp = subprocess.run(
        [sys.executable, "-m", "canary_hpc.exec", tmpdir.strpath], capture_output=True, text=True
    )
    assert cp.returncode != 0
    assert "is not an HPC batch directory" in cp.stdout + cp.stderr


LEAF = """\
import sys
def test():
    return 0
if __name__ == "__main__":
    sys.exit(test())
"""

FAILING_AGGREGATE = """\
import sys
import canary
canary.directives.depends_on("leaf_a")
canary.directives.depends_on("leaf_b")
def test():
    return 1
if __name__ == "__main__":
    sys.exit(test())
"""


def test_rerun_batches_a_failed_aggregate_without_its_passed_upstreams(tmpdir):
    """Regression: the rerun raised "dependency ... is not present in graph"."""
    from _canary.workspace.workspace import Workspace

    with working_dir(tmpdir.strpath, create=True):
        for name in ("leaf_a", "leaf_b"):
            with open(f"{name}.pyt", "w") as fh:
                fh.write(LEAF)
        with open("agg.pyt", "w") as fh:
            fh.write(FAILING_AGGREGATE)

        hpc = CanaryCommand("hpc", in_process=True)
        hpc("run", "-w", "--batch-spec=count=2", "--scheduler=shell", ".", debug=True)
        first = {r["spec_name"]: r for r in Workspace.load().db.get_results().values()}
        assert first["agg"]["status"].outcome.name == "FAILED"

        cp = hpc(
            "run",
            "--batch-spec=count=2",
            "--scheduler=shell",
            ".",
            debug=True,
            capture_output=True,
            text=True,
        )
        output = cp.stdout + cp.stderr
        assert "not present in graph" not in output
        rerun = {r["spec_name"]: r for r in Workspace.load().db.get_results().values()}
        assert rerun["agg"]["status"].outcome.name == "FAILED"  # ran again, not CANCELLED
        assert rerun["agg"]["session"] != first["agg"]["session"]
        assert rerun["leaf_a"]["session"] == first["leaf_a"]["session"]  # not rerun


def test_a_batch_is_found_by_its_backend_and_id(tmpdir, monkeypatch):
    monkeypatch.setenv("COLUMNS", "200")
    with working_dir(tmpdir.strpath, create=True):
        write_basic_tests(4)
        hpc = CanaryCommand("hpc")
        assert_success(hpc("run", "-w", "--batch-spec=count=2", "--scheduler=shell", "."))
        locks = [json.loads(Path(d, "testcase.lock").read_text()) for d in batch_dirs()]
        assert len(locks) == 2
        for lock, d in zip(locks, batch_dirs()):
            spec = lock["spec"]
            digest = hashlib.sha256(
                "\n".join(sorted(spec["attributes"]["hpc"]["jobs"])).encode()
            ).hexdigest()
            assert spec["id"] == f"local-{digest}"
            assert Path(d).name == f"local-{digest[:7]}"

        status = CanaryCommand("status")
        cp = status("-j", "local", capture_output=True, text=True)
        assert cp.returncode == 1 and "ambiguous" in cp.stderr  # a prefix names one job
        cp = status("-j", "local-*", capture_output=True, text=True)
        assert_success(cp)
        names = {f"test_{i}" for i in range(4)}
        for lock in locks:
            assert lock["spec"]["id"][:13] in cp.stdout, cp.stdout

        log = CanaryCommand("log")
        (one, _) = sorted(lock["spec"]["id"] for lock in locks)
        cp = log("-j", one[:13], capture_output=True, text=True)
        assert_success(cp)
        info = CanaryCommand("info")
        cp = info("-j", one[:13], "--json", capture_output=True, text=True)
        assert_success(cp)
        (run,) = json.loads(cp.stdout)["runs"]
        assert run["id"] == one and len(run["jobs"]) == 2, run
        # The session the batch launched: what its canary logged is in canary-events.log.
        cp = log("--json", capture_output=True, text=True)
        (child, *_) = [
            child["name"]
            for operation in json.loads(cp.stdout)
            for session in operation["sessions"]
            for child in session.get("children", [])
        ]
        cp = log("-s", child, "--json", capture_output=True, text=True)
        assert_success(cp)
        records = json.loads(cp.stdout)
        assert records and all(record["message"] is not None for record in records), cp.stdout
        cp = log("-s", child, capture_output=True, text=True)
        assert_success(cp)
        assert len(cp.stdout.splitlines()) == len(records), cp.stdout

        query = CanaryCommand("query")
        cp = query("-j", one[:13], "measurements.batch.status", capture_output=True, text=True)
        assert_success(cp)
        assert "SUCCESS" in cp.stdout, cp.stdout

        cp = status("--json", "--outcome", "all", capture_output=True, text=True)
        assert {entry["name"] for entry in json.loads(cp.stdout)} == names

        cp = info("-s", "latest", "--json", capture_output=True, text=True)
        assert_success(cp)
        batches = json.loads(cp.stdout)["jobs"]
        assert sorted(batch["id"] for batch in batches) == sorted(
            lock["spec"]["id"] for lock in locks
        )
        assert {job["name"] for batch in batches for job in batch["jobs"]} == names
        cp = info("-s", "latest", capture_output=True, text=True)
        assert_success(cp)
        for lock in locks:
            assert lock["spec"]["id"][:13] in cp.stdout, cp.stdout

        # The same jobs make the same batches, so each batch has two runs; status -j 'BACKEND-*'
        # lists each batch's later one.
        # Without the first run's timings, so they are batched as the first run batched them.
        shutil.rmtree(".canary/var/cache/jobs", ignore_errors=True)
        first = {Path(d).parent.name for d in batch_dirs()}
        assert_success(hpc("run", "--only=all", "--batch-spec=count=2", "--scheduler=shell", "."))
        cp = status("-j", "local-*", "--json", capture_output=True, text=True)
        assert_success(cp)
        entries = json.loads(cp.stdout)
        assert sorted(entry["id"] for entry in entries) == sorted(
            short_id(lock["spec"]["id"]) for lock in locks
        )
        (second,) = {Path(d).parent.name for d in batch_dirs()} - first
        assert {entry["session"] for entry in entries} == {second}


UPSTREAM = """\
import sys
def test():
    open("out.txt", "w").write("from upstream")
if __name__ == "__main__":
    sys.exit(test())
"""

DOWNSTREAM = """\
import sys
import canary
canary.directives.depends_on("up")
def test():
    return 0 if open("../up/out.txt").read() == "from upstream" else 1
if __name__ == "__main__":
    sys.exit(test())
"""


def test_a_downstream_reaches_its_upstream_in_another_batch_by_relative_path(tmpdir):
    from _canary.util import journal

    with working_dir(tmpdir.strpath, create=True):
        Path("up.pyt").write_text(UPSTREAM)
        Path("down.pyt").write_text(DOWNSTREAM)
        run = CanaryCommand("run", in_process=True)
        assert_success(run("-w", "-b", "spec=count:2", "-b", "backend=shell", "."))
        assert len(batch_dirs()) == 2
        (up,) = [
            p
            for p in Path(".canary/sessions").glob("*/up/testcase.lock")
            if not p.parent.is_symlink()
        ]
        (down,) = Path(".canary/sessions").glob("*/down/testcase.lock")
        assert up.parent.parent != down.parent.parent  # each batch ran its own session
        assert (down.parent.parent / "up").is_symlink()
        for session in (up.parent.parent, down.parent.parent):
            parent = json.loads((session / "session.lock").read_text())["parent"]
            assert (Path(".canary/sessions") / parent["session"] / short_id(parent["job"])).is_dir()
            (pack,) = journal.files(".canary/var/lib/journal", journal.COMPLETED, session.name)
            assert pack.name.startswith(f"{session.name}~{journal.PACK_PREFIX}")


KILLS_ITS_BATCH = """\
import os
import signal

def parent_of(pid):
    return int(open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[1])

def batch_process():
    pid = os.getppid()
    while b"canary_hpc.exec" not in open(f"/proc/{pid}/cmdline", "rb").read():
        pid = parent_of(pid)
    return pid

def descendants(root):
    found = {root}
    for _ in range(8):
        for entry in os.listdir("/proc"):
            if entry.isdigit():
                try:
                    if parent_of(entry) in found:
                        found.add(int(entry))
                except OSError:
                    pass
    return found

if __name__ == "__main__":
    # As a node failure would: nothing of the batch writes another word.
    if os.getenv("LOSE_LOCK"):  # as if the node died before its lock reached the server
        os.remove("testcase.lock")
    for pid in sorted(descendants(batch_process()) - {os.getpid()}):
        os.kill(pid, signal.SIGKILL)
    os.kill(os.getpid(), signal.SIGKILL)
"""


@pytest.mark.skipif(not os.path.isdir("/proc"), reason="finds the batch process in /proc")
@pytest.mark.parametrize("lose_lock", [False, True], ids=["lock", "no-lock"])
def test_a_job_its_dead_batch_left_unfinished_gets_the_batchs_reason(
    tmpdir, monkeypatch, lose_lock
):
    from _canary.util import journal

    if lose_lock:
        monkeypatch.setenv("LOSE_LOCK", "1")
    with working_dir(tmpdir.strpath, create=True):
        Path("killer.pyt").write_text(KILLS_ITS_BATCH)
        run = CanaryCommand("run", in_process=True)
        run("-w", "-b", "spec=count:1", "-b", "backend=shell", ".")
        (killer,) = Path(".canary/sessions").glob("*/killer/killer.pyt")
        child = killer.parent.parent.name
        status = CanaryCommand("status", in_process=True)
        cp = status("--json", "--outcome", "all", "-s", child, stdout=subprocess.PIPE)
        (row,) = json.loads(cp.stdout)
        assert row["status"]["outcome"] == "BROKEN"
        assert "Batch finished before job produced a final result" in row["status"]["reason"]
        assert journal.sessions(".canary/var/lib/journal", "inflight") == []
        lock = json.loads((Path(".canary/sessions") / child / "session.lock").read_text())
        assert lock["state"] == "crashed" and lock["finished_on"]


FAILS = """\
import sys
if __name__ == "__main__":
    sys.exit(1)
"""


def test_fail_fast_with_batches_ends_every_session(tmpdir):
    with working_dir(tmpdir.strpath, create=True):
        for i in range(4):
            Path(f"fail_{i}.pyt").write_text(FAILS)
        run = CanaryCommand("run", in_process=True)
        cp = run(
            "-w", "--fail-fast", "--workers=1", "-b", "spec=count:4", "-b", "backend=shell", "."
        )
        assert cp.returncode != 0
        locks = [json.loads(p.read_text()) for p in Path(".canary/sessions").glob("*/session.lock")]
        assert all(lock["state"] != "running" for lock in locks)
        session_dirs = [p for p in Path(".canary/sessions").iterdir() if p.is_dir()]
        # The run's, and one for each batch that started: fail-fast cancels the rest.
        assert 2 <= len(locks) == len(session_dirs) < 5
        assert all(lock["error"] is None for lock in locks)


def test_a_session_lists_this_runs_of_its_batches_jobs_not_earlier_ones(tmpdir):
    with working_dir(tmpdir.strpath, create=True):
        for i in range(4):
            Path(f"fail_{i}.pyt").write_text(FAILS)
        run = CanaryCommand("run", in_process=True)
        args = ("-b", "spec=count:4", "-b", "backend=shell", ".")
        run("-w", *args)
        first = {p.name for p in Path(".canary/sessions").iterdir()}
        cp = run("--fail-fast", "--workers=1", "--only=all", *args)
        assert cp.returncode != 0
        status = CanaryCommand("status", in_process=True)
        cp = status("--json", "--outcome", "all", "-s", "latest", stdout=subprocess.PIPE)
        rows = json.loads(cp.stdout)
        assert len(rows) == 4
        # Fail-fast stopped batches before they launched their jobs: those jobs are
        # interrupted in this run, not shown as the failures of the first.
        assert not {row["session"] for row in rows} & first
        outcomes = sorted(row["status"]["outcome"] for row in rows)
        assert outcomes[0] == "FAILED" and outcomes[-1] == "INTERRUPTED"


def test_a_batch_whose_jobs_were_never_journaled_is_reported_as_itself(tmpdir, monkeypatch):
    import canary_hpc.batchspec

    def fails(batches):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(canary_hpc.batchspec, "record_unstarted", fails)
    with working_dir(tmpdir.strpath, create=True):
        for i in range(4):
            Path(f"fail_{i}.pyt").write_text(FAILS)
        run = CanaryCommand("run", in_process=True)
        cp = run(
            "-w", "--fail-fast", "--workers=1", "-b", "spec=count:4", "-b", "backend=shell", "."
        )
        assert cp.returncode != 0
        status = CanaryCommand("status", in_process=True)
        cp = status("--json", "--outcome", "all", "-s", "latest", stdout=subprocess.PIPE)
        rows = json.loads(cp.stdout)
        # The batches fail-fast stopped are shown, not lost with their jobs.
        assert {row["name"] for row in rows} & {"batch"}
        assert all(row["status"]["outcome"] != "SUCCESS" for row in rows)


def test_the_batches_are_the_session_jobs_before_any_is_submitted(tmpdir):
    import _canary.config as cfg
    from _canary.engine.engine import Engine
    from _canary.workspace.workspace import Workspace
    from canary_hpc.conductor import CanaryHPCConductor

    with working_dir(tmpdir.strpath, create=True):
        write_basic_tests(4)
        with cfg.override():
            cfg.options.hpc_backend = "shell"
            cfg.options.hpc_batchspec = {"count": 2, "layout": "flat", "nodes": "any"}
            cfg.pluginmanager.register(CanaryHPCConductor(backend="shell"), "hpc-conductor")
            workspace = Workspace.create(tmpdir.strpath, force=True)
            engine = Engine(workspace)
            session = engine.prepare(engine.create_selection("default", {tmpdir.strpath: []}))
        lock = json.loads(session.lockfile.read_text())
        assert [job["name"] for job in lock["jobs"]] == ["batch", "batch"]
        jobs = [i for job in session.jobs for i in job.spec.attributes["hpc"]["jobs"]]
        assert sorted(jobs) == sorted(spec.id for spec in workspace.db.load_specs())
        assert all(job.spec.attributes["hpc"]["child_session"] for job in session.jobs)
        assert not any(job.workspace.dir.exists() for job in session.jobs)


def test_an_hpc_dry_run_lists_the_jobs_and_submits_nothing(tmpdir):
    with working_dir(tmpdir.strpath, create=True):
        write_basic_tests(4)
        hpc = CanaryCommand("hpc", in_process=True)
        assert_success(hpc("run", "-w", "--batch-spec=count=2", "--scheduler=shell", "."))
        sessions = sorted(os.listdir(".canary/sessions"))
        argv = ["hpc", "run", "--dry-run", "--only", "all", "--scheduler=shell", "."]
        cp = subprocess.run([sys.executable, "-m", "canary", *argv], capture_output=True, text=True)
        assert cp.returncode == 0, cp.stderr
        assert sorted(line.split()[1] for line in cp.stdout.splitlines()) == [
            f"test_{i}" for i in range(4)
        ]
        assert sorted(os.listdir(".canary/sessions")) == sessions


def test_canaryconf_beside_the_workspace_applies_to_jobs_and_not_to_batches(tmpdir):
    """Regression: a batch's submit.sh is under the workspace, so its hooks ran for the batch."""
    from _canary.workspace.workspace import Workspace

    with working_dir(tmpdir.strpath, create=True):
        with open("solve.pyt", "w") as fh:
            fh.write(
                "import canary_pyt\n"
                "canary_pyt.directives.parameterize('n', [1, 2])\n"
                "if __name__ == '__main__':\n    pass\n"
            )
        with open("canaryconf.py", "w") as fh:
            fh.write(
                "import canary\n\n"
                "@canary.hookimpl\n"
                "def canary_runtest_start(case):\n"
                "    case.add_measurement('n', case.spec.parameters['n'])\n"
            )
        hpc = CanaryCommand("hpc")
        assert_success(hpc("run", "-w", "--batch-spec=count=1", "--scheduler=shell", "."))
        jobs = Workspace.load().load_jobs()
        assert {job.name: job.measurements.data["n"] for job in jobs} == {
            "solve.n=1": 1,
            "solve.n=2": 2,
        }
