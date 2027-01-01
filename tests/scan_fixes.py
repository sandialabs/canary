# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Regressions found by the scan ahead of the 2027 compatibility release."""

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

import canary
from _canary.core import rules
from _canary.core.execspace import ExecutionSpace
from _canary.core.expression import ParameterExpression
from _canary.core.job import expand_placeholders
from _canary.core.when import When
from _canary.core.when import check_keyword_expression
from _canary.core.when import check_parameter_expression
from _canary.resource_pool.rpool import Outcome
from _canary.util import procutil
from _canary.util.rich import markup
from _canary.util.shell import source_rcfile
from canary import Executable


def run_canary(cwd, *args, **env):
    return subprocess.run(
        [sys.executable, "-m", "canary", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        env={**os.environ, "COLUMNS": "200", **env},
    )


# ---- expressions


@pytest.mark.parametrize(
    "expr,parameters,expected",
    [
        ("(n=1)", {"n": 1}, True),
        ("(n=1 or n=2)", {"n": 1}, True),
        ("(n=1 or n=2)", {"n": 2}, True),
        ("(n=1 or n=2) and m=3", {"n": 1, "m": 4}, False),
        ("m=3 and (n=1 or n=2)", {"n": 1, "m": 3}, True),
        ("((n=1) or (n=2))", {"n": 1}, True),
        ("not (n=1)", {"n": 2}, True),
        ("(name=foo or name=bar)", {"name": "foo"}, True),
        ("name in (foo, bar)", {"name": "foo"}, True),
        ("(name in (foo, bar))", {"name": "bar"}, True),
        ("name = (foo)", {"name": "foo"}, True),
        ("n=*", {"n": 0}, True),
        ("n=*", {"m": 0}, False),
        ("!n", {"n": 0}, False),
    ],
)
def test_parameter_expression(expr, parameters, expected):
    parsed = ParameterExpression(expr)
    assert parsed.error is None
    assert parsed.evaluate(parameters) is expected


@pytest.mark.parametrize("expr", ["n=", "cpus>", "(n=1", "n=1 and", "n=9**9"])
def test_a_malformed_parameter_expression_is_an_error(expr):
    with pytest.raises(ValueError, match="invalid parameter expression"):
        check_parameter_expression(expr)


def test_a_malformed_keyword_expression_is_an_error():
    with pytest.raises(ValueError, match="invalid keyword expression"):
        check_keyword_expression("and and")
    for good in ("fast", "fast and not slow", ":all:", "'fast'", "a*"):
        assert check_keyword_expression(good) == good


def test_malformed_filters_are_usage_errors(tmp_path):
    for args in (["-p", "cpus>"], ["-k", "and and"]):
        run = run_canary(tmp_path, "find", *args, ".")
        assert run.returncode == 5 and "invalid" in run.stderr, run.stderr


@pytest.mark.parametrize("var", ["CANARY_PLATFORMS", "CANARY_PLATFORM"])
def test_either_platform_variable_adds_names(var, monkeypatch):
    monkeypatch.setenv(var, "foo,bar")
    assert When.from_string("platforms=bar").evaluate().value


def test_a_prefix_matches_whole_components():
    class Spec:
        file = Path("/a/foobar/t.pyt")

    assert not rules.PrefixRule(["/a/foo"])(Spec())
    for prefix in ("/a/foobar", "/a/foobar/", "/a/foobar/t.pyt", "/"):
        assert rules.PrefixRule([prefix])(Spec())


# ---- configuration


def test_a_missing_f_file_is_an_error(tmp_path):
    run = run_canary(tmp_path, "-f", "nope.yaml", "config", "show")
    assert run.returncode == 5 and "nope.yaml does not exist" in run.stderr


def test_config_set_global_creates_its_directory(tmp_path):
    env = {"HOME": str(tmp_path), "XDG_CONFIG_HOME": "", "CANARY_GLOBAL_CONFIG": ""}
    run = run_canary(tmp_path, "config", "set", "--global", "timeout:default:10", **env)
    assert run.returncode == 0, run.stderr
    assert "10" in (tmp_path / ".config" / "canary.yaml").read_text()


# ---- processes and environment


def test_a_zombie_does_not_exist():
    child = subprocess.Popen([sys.executable, "-c", ""])
    try:
        deadline = time.time() + 30
        while procutil.pid_exists(child.pid):  # not reaped: nothing has waited on it
            assert time.time() < deadline
            time.sleep(0.05)
    finally:
        child.wait()
    assert procutil.pid_exists(os.getpid())


def test_placeholders_leave_other_percents():
    ids = {"cpu_ids": "0,1", "gpu_ids": ""}
    assert expand_placeholders("%(cpu_ids)s", ids) == "0,1"
    assert expand_placeholders("[%(gpu_ids)s]", ids) == "[]"
    assert expand_placeholders("%(cpu_ids)s at 100%", ids) == "0,1 at 100%"
    assert expand_placeholders("%(cpu_ids)s at 100%%", ids) == "0,1 at 100%"
    for text in ("date +%s", "50%%", "%(other)s", "%20b"):
        assert expand_placeholders(text, ids) == text


def test_an_rcfile_can_unset_a_variable(tmp_path, monkeypatch):
    monkeypatch.setenv("ZAP", "1")
    monkeypatch.setenv("KEEP", "1")
    rc = tmp_path / "rc.sh"
    rc.write_text("unset ZAP\nNEW=2\n")
    source_rcfile(str(rc))
    assert "ZAP" not in os.environ
    assert os.environ["KEEP"] == "1" and os.environ["NEW"] == "2"


@pytest.mark.parametrize("code,rc", [("None", 0), ("4", 4), ("'plugin needs FOO'", 1)])
def test_system_exit_codes(code, rc):
    script = f"import sys; from _canary.main import run_entry_point as r; sys.exit(r(lambda: sys.exit({code})))"
    run = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True)
    assert run.returncode == rc
    assert ("plugin needs FOO" in run.stderr) is (rc == 1)


def test_executable_expected_returncode_and_equality():
    exe = Executable(sys.executable)
    assert exe("-c", "raise SystemExit(3)", expected_returncode=-1).returncode == 3
    assert exe != None
    assert exe == Executable(sys.executable)


def test_timestamps_name_the_zone_of_their_date(monkeypatch):
    monkeypatch.setenv("TZ", "America/Denver")
    time.tzset()
    try:
        assert canary.time.strftimestamp(1766430000).endswith(" MST")
        assert canary.time.strftimestamp(1782000000).endswith(" MDT")
    finally:
        monkeypatch.undo()
        time.tzset()


# ---- execution space, resources, text


def test_destinations_keep_their_directories(tmp_path):
    src = tmp_path / "x.txt"
    src.write_text("x")
    space = ExecutionSpace(root=tmp_path / "root", path=Path("job"))
    space.create()
    space.copy(src, "sub/dir/a.txt")
    space.link(src, "sub/b.txt")
    space.copy(src)
    assert (space.dir / "sub/dir/a.txt").read_text() == "x"
    assert (space.dir / "sub/b.txt").is_symlink()
    assert (space.dir / "x.txt").is_file()
    for bad in ("../a", "/tmp/a", "sub/../../a"):
        with pytest.raises(ValueError, match="inside the job's directory"):
            space.copy(src, bad)
    outside = tmp_path / "outside"
    outside.mkdir()
    space.link(outside)
    with pytest.raises(ValueError, match="resolves outside"):
        space.copy(src, "outside/a.txt")


def test_a_failed_outcome_needs_a_reason():
    with pytest.raises(ValueError):
        Outcome(False)
    assert Outcome() and Outcome(True)
    assert not Outcome(False, reason="x") and not Outcome(reason="x")


def test_markup_keeps_brackets_that_are_not_styles():
    assert markup("[bold]a[/] [/tmp/x] [abc]").plain == "a [/tmp/x] [abc]"


# ---- a session


JOBS = {
    "skipx.pyt": """\
import canary, canary_pyt
canary_pyt.directives.xfail()
if __name__ == "__main__":
    raise canary.TestSkipped("no license")
""",
    "xf.pyt": """\
import canary_pyt
canary_pyt.directives.xfail(code=3)
if __name__ == "__main__":
    raise SystemExit(4)
""",
    "raw.pyt": """\
import sys, canary
if __name__ == "__main__":
    sys.stdout.buffer.write(b"\\xff raw\\n")
    sys.stdout.flush()
    assert "raw" in canary.get_instance().output()
""",
    "loud.pyt": """\
if __name__ == "__main__":
    print("see [/tmp/p] and [abc]")
    raise SystemExit(1)
""",
}


def test_statuses_and_captured_output(tmp_path):
    for name, text in JOBS.items():
        (tmp_path / name).write_text(text)
    run = run_canary(tmp_path, "run", "--show-capture=o", ".")
    assert "see [/tmp/p] and [abc]" in run.stdout, run.stdout + run.stderr
    status = run_canary(tmp_path, "status", "--json", "--outcome", "all")
    found = {job["name"]: job["status"] for job in json.loads(status.stdout)}
    assert found["skipx"]["outcome"] == "SKIPPED"
    assert found["skipx"]["reason"] == "no license"
    assert "exit with code=3, not 4" in found["xf"]["reason"]
    assert found["raw"]["outcome"] == "SUCCESS", found["raw"]
    excluded = run_canary(tmp_path, "find", "-k", "nope", ".").stderr
    assert "keyword expression 'nope' did not match" in excluded


def test_a_job_that_reported_before_it_exited_did_not_die(monkeypatch):
    """The worker may be descheduled between reading the queue and finding the job gone."""
    from queue import Empty

    from _canary.execution import queue_executor

    class Process:
        exitcode = 0

        def __init__(self):
            self.alive = True

        def is_alive(self):
            return self.alive

    class Queue:
        def __init__(self, process):
            self.process, self.items, self.read = process, [], False

        def get(self, timeout=None):
            if not self.read:
                self.read, self.process.alive = True, False
                self.items.append({"event": "job_finished", "timestamp": 1.0})
                raise Empty
            if not self.items:
                raise Empty
            return self.items.pop(0)

    class AJob:
        id = "x"

    monkeypatch.setattr(queue_executor, "watchdog_limits", lambda job: (100.0, 100.0))
    worker = object.__new__(queue_executor._MainWorker)
    worker.worker_id, worker.poll_sleep, worker._proc = 0, 0, Process()
    worker.local_q = Queue(worker._proc)
    sent = []
    worker.send = sent.append
    worker.monitor_job(AJob())
    assert [payload["event"] for payload in sent] == ["job_finished"]


# ---- mail and environment variables


def test_mail_goes_through_the_servers_named(monkeypatch):
    from _canary.util import sendmail

    monkeypatch.delenv("CANARY_SMTP_HOSTS", raising=False)
    assert sendmail.smtp_hosts() == ["localhost"]
    monkeypatch.setenv("CANARY_SMTP_HOSTS", "one.example, two.example:2525,")
    tried = []

    class SMTP:
        def __init__(self, host):
            tried.append(host)
            if host == "one.example":
                raise OSError("down")

        def sendmail(self, *args): ...

        def quit(self): ...

    monkeypatch.setattr(sendmail.smtplib, "SMTP", SMTP)
    monkeypatch.setattr(sendmail, "getuser", lambda: "root")
    sendmail.sendmail("me@example", "you@example", "subject", "text")
    assert tried == ["one.example", "two.example:2525"]
    monkeypatch.setenv("CANARY_SMTP_HOSTS", "one.example")
    with pytest.raises(sendmail.SendMailError, match="down"):
        sendmail.sendmail("me@example", "you@example", "subject", "text")


def test_every_variable_is_documented():
    root = Path(__file__).parent.parent
    page = root / "docs/source/reference/environment-variables.rst"
    if not page.is_file():
        pytest.skip("no documentation sources")
    text = page.read_text()
    found = set()
    for file in (root / "src").rglob("*.py"):
        if {"tests", "examples", "third_party"} & set(file.relative_to(root).parts):
            continue
        found.update(re.findall(r"""["'](CANARY(?:_|CFG)[A-Z0-9_]+)["']""", file.read_text()))
    missing = sorted(name for name in found if f"``{name}``" not in text)
    assert not missing, f"add to {page.name}: {missing}"


# ---- logs and baselines


@pytest.mark.parametrize("chunk", [128, 200, 257, 10**6])
def test_log_scanned_in_chunks_is_scanned_as_a_whole(tmp_path, monkeypatch, chunk):
    from _canary.core import logscan

    monkeypatch.setattr(logscan, "_CHUNK_CHARS", chunk)
    trace = 'Traceback (most recent call last):\n  File "a.py", line 3, in f\nValueError: no\n'
    noise = "".join(f"step {i}\r\n" for i in range(50))
    log = tmp_path / "log"
    for text in (
        noise,
        noise + "Segmentation fault (core dumped)\n" + noise,
        noise + "Segmentation fault\n" + noise + trace + noise,
        noise + trace + noise + trace.replace("no", "yes"),
        "x" * 500 + "\n" + trace,
    ):
        log.write_bytes(text.encode())
        assert logscan.scan_log_file(log) == logscan.scan_log_text(log.read_text())


def test_rebaseline_fails_if_a_baseline_script_does(tmp_path):
    for name, code in (("bad", 3), ("good", 0)):
        (tmp_path / f"{name}.pyt").write_text(
            "import sys, canary, canary_pyt\n"
            "canary_pyt.directives.baseline(flag='--bl')\n"
            "if __name__ == '__main__':\n"
            f"    if '--bl' in sys.argv: open('ran', 'w').close(); sys.exit({code})\n"
            "    raise canary.TestDiffed\n"
        )
    run_canary(tmp_path, "run", ".")
    cp = run_canary(tmp_path, "rebaseline", ".")
    output = cp.stdout + cp.stderr
    assert cp.returncode == 1, output
    assert "Rebaselined 1 job(s)" in output
    assert "1 of 2 job(s) not rebaselined: bad" in output
    assert len(list(tmp_path.glob(".canary/sessions/**/ran"))) == 2  # the failure stopped neither


def test_rebaseline_of_no_jobs_changes_no_baseline(tmp_path):
    for name in "xy":
        (tmp_path / name).mkdir()
        (tmp_path / name / "base").write_text("old")
        (tmp_path / name / f"{name}.pyt").write_text(
            "import canary, canary_pyt\n"
            "canary_pyt.directives.baseline(src='out', dst='base')\n"
            "if __name__ == '__main__':\n"
            "    open('out', 'w').write('new')\n"
            "    raise canary.TestDiffed\n"
        )
    (tmp_path / "empty").mkdir()
    run_canary(tmp_path, "run", ".")
    for args in (["empty"], ["-k", "nomatch", "x"], ["-k", "nomatch", "TestResults/x"]):
        assert "No jobs selected" in run_canary(tmp_path, "rebaseline", *args).stderr
        assert [(tmp_path / n / "base").read_text() for n in "xy"] == ["old", "old"], args
    run_canary(tmp_path, "rebaseline", "x")
    assert [(tmp_path / n / "base").read_text() for n in "xy"] == ["new", "old"]


def test_the_whole_view_names_every_job_in_it(tmp_path):
    (tmp_path / "d").mkdir()
    for file in ("a.pyt", "d/b.pyt"):
        (tmp_path / file).write_text("import canary\n")
    run_canary(tmp_path, "run", ".")
    for path, count in (("TestResults", 2), ("TestResults/d", 1)):
        cp = run_canary(tmp_path, "run", path)
        assert cp.returncode == 0 and f"{count} total: {count} pass" in cp.stdout + cp.stderr, path


# ---- what JSON cannot hold


def strict_json(text):
    def refuse(name):
        raise ValueError(f"{name} is not JSON")

    return json.loads(text, parse_constant=refuse)


MEASURE = """\
import canary

if __name__ == "__main__":
    with canary.get_instance().open() as f:
        f.add_measurement("good", 1)
        f.add_measurement("bad", {"nan": float("nan"), "inf": [float("inf"), 2.5]})
        f.add_measurement("text", "caf\\udce9")
"""


@pytest.fixture(scope="module")
def measured(tmp_path_factory):
    root = tmp_path_factory.mktemp("measured")
    (root / "job.pyt").write_text(MEASURE)
    env = {**os.environb, b"LATIN": b"caf\xe9"}
    run = subprocess.run([sys.executable, "-m", "canary", "run", "."], cwd=root, env=env)
    assert run.returncode == 0
    return root


@pytest.mark.parametrize(
    "command",
    [
        ("status", "--json", "--outcome", "all"),
        ("query", "job"),
        ("query", "job", "env"),
        ("info", "job", "--json"),
        ("report", "json", "create", "-o", "report.json"),
    ],
    ids=" ".join,
)
def test_json_output_is_json(measured, command):
    cp = run_canary(measured, *command)
    assert cp.returncode == 0, cp.stderr
    text = (measured / "report.json").read_text() if "report" in command else cp.stdout
    strict_json(text)


def test_a_value_json_or_utf8_cannot_hold_loses_no_other(measured):
    found = strict_json(run_canary(measured, "query", "job", "measurements").stdout)
    assert found["good"] == 1
    assert found["bad"] == {"nan": None, "inf": [None, 2.5]}
    assert found["text"] == "caf\ufffd"


def test_the_index_holds_only_strict_json(measured):
    import sqlite3

    conn = sqlite3.connect(measured / ".canary/var/lib/workspace.sqlite3")
    for table, column in (("job_measurements", "value"), ("job_events", "payload")):
        for (text,) in conn.execute(f"SELECT {column} FROM {table} WHERE {column} IS NOT NULL"):
            strict_json(text)
    conn.close()


def test_a_result_that_cannot_be_written_is_answered_as_an_error(tmp_path):
    from _canary.api import requests
    from _canary.api.models import Result

    def write(name, data):
        (tmp_path / name).mkdir()
        fields = dict(id=name, path="/x", cwd=".", user="u", submitted=0.0, finished=1.0)
        requests.write_result(
            tmp_path / name, Result(status_code=200, state="done", data=data, **fields)
        )
        return strict_json((tmp_path / name / "result.json").read_text())

    assert write("latin", {"LATIN": "caf\udce9", "x": float("nan")})["data"] == {
        "LATIN": "caf\udce9",
        "x": None,
    }
    failed = write("object", {"x": object()})
    assert (failed["status_code"], failed["state"], failed["data"]) == (500, "failed", None)


# ---- ctest and vvtest


def ctest_jobs(root):
    cp = run_canary(root, "run", "--only", "all", "CTestTestfile.cmake")
    records = json.loads(run_canary(root, "status", "--json", "--outcome", "all").stdout)
    return {(r["file_path"], r["name"]): r["status"]["outcome"] for r in records}, cp


needs_ctest = pytest.mark.skipif(shutil.which("ctest") is None, reason="needs ctest")


@needs_ctest
def test_ctest_tests_of_one_name_are_all_run(tmp_path):
    for name, command in (("s1", "true"), ("s2", "false")):
        (tmp_path / name).mkdir()
        (tmp_path / name / "CTestTestfile.cmake").write_text(
            f'add_test(unit "{shutil.which(command)}")\n'
        )
    true, false = shutil.which("true"), shutil.which("false")
    (tmp_path / "CTestTestfile.cmake").write_text(
        f'subdirs("s1")\nsubdirs("s2")\nadd_test("a/b" "{true}")\nadd_test(a_b "{false}")\n'
        'set_tests_properties(a_b PROPERTIES DEPENDS "a/b;unit")\n'
    )
    jobs, cp = ctest_jobs(tmp_path)
    assert len(jobs) == 4, cp.stderr
    assert jobs[("s1/CTestTestfile.cmake", "unit")] == "SUCCESS"
    assert jobs[("s2/CTestTestfile.cmake", "unit")] == "FAILED"
    assert jobs[("CTestTestfile.cmake", "a_b")] == "FAILED"  # its name is its own
    (renamed,) = [name for file, name in jobs if name.startswith("a_b-")]
    assert jobs[("CTestTestfile.cmake", renamed)] == "SUCCESS"


@needs_ctest
def test_ctest_timeout_of_zero_is_no_limit(tmp_path):
    (tmp_path / "CTestTestfile.cmake").write_text(
        f'add_test(z "{shutil.which("sleep")}" "0.3")\nset_tests_properties(z PROPERTIES TIMEOUT "0")\n'
    )
    jobs, cp = ctest_jobs(tmp_path)
    assert list(jobs.values()) == ["SUCCESS"], cp.stderr


@needs_ctest
def test_ctest_exit_codes_have_no_canary_meaning(tmp_path):
    tests = {
        "diff": ("exit 64", ""),
        "timeout": ("exit 68", ""),
        "skip": ("exit 80", ""),
        "skip_code": ("exit 68", "SKIP_RETURN_CODE 68"),
        "pass_regex": ("echo ok; exit 80", "PASS_REGULAR_EXPRESSION ok"),
        "will_fail": ("exit 80", "WILL_FAIL 1"),
        "really_times_out": ("sleep 9", "TIMEOUT 1"),
    }
    with open(tmp_path / "CTestTestfile.cmake", "w") as fh:
        for name, (script, properties) in tests.items():
            fh.write(f'add_test({name} "{shutil.which("sh")}" "-c" "{script}")\n')
            if properties:
                fh.write(f"set_tests_properties({name} PROPERTIES {properties})\n")
    jobs, cp = ctest_jobs(tmp_path)
    assert {name: outcome for (_, name), outcome in jobs.items()} == {
        "diff": "FAILED",
        "timeout": "FAILED",
        "skip": "FAILED",
        "skip_code": "SKIPPED",
        "pass_regex": "SUCCESS",
        "will_fail": "SUCCESS",
        "really_times_out": "TIMEOUT",
    }, cp.stderr


@needs_ctest
def test_a_ctest_test_that_times_out_when_repeated_is_a_timeout(tmp_path):
    script = f"test -e {tmp_path}/ran && sleep 9; touch {tmp_path}/ran; exit 68"
    (tmp_path / "CTestTestfile.cmake").write_text(
        f'add_test(t "{shutil.which("sh")}" "-c" "{script}")\n'
        "set_tests_properties(t PROPERTIES TIMEOUT 1)\n"
    )
    cp = run_canary(tmp_path, "run", "--repeat-after-timeout=1", "CTestTestfile.cmake")
    assert "Test exceeded timeout of 1.0 s" in cp.stdout + cp.stderr


@needs_ctest
def test_ctest_required_files(tmp_path):
    (tmp_path / "wd").mkdir()
    (tmp_path / "wd" / "here").touch()
    (tmp_path / "CTestTestfile.cmake").write_text(
        f'add_test(found "{shutil.which("true")}")\n'
        "set_tests_properties(found PROPERTIES"
        f' REQUIRED_FILES "here" WORKING_DIRECTORY "{tmp_path}/wd")\n'
        f'add_test(missing "{shutil.which("false")}")\n'
        f'set_tests_properties(missing PROPERTIES REQUIRED_FILES "{tmp_path}/wd/here;gone"'
        " WILL_FAIL 1)\n"
    )
    jobs, cp = ctest_jobs(tmp_path)
    assert {name: outcome for (_, name), outcome in jobs.items()} == {
        "found": "SUCCESS",
        "missing": "BROKEN",
    }
    assert "gone: required file not found" in cp.stdout + cp.stderr


@pytest.mark.skipif(shutil.which("cmake") is None, reason="needs cmake")
def test_a_ctest_test_added_by_a_script_loads(tmp_path):
    (tmp_path / "CMakeLists.txt").write_text(
        "cmake_minimum_required(VERSION 3.21)\nproject(p NONE)\nenable_testing()\n"
        f"add_test(NAME normal COMMAND {shutil.which('true')})\n"
        f'file(WRITE ${{CMAKE_BINARY_DIR}}/found.cmake "add_test(found {shutil.which("true")})\\n")\n'
        "set_property(DIRECTORY APPEND PROPERTY"
        " TEST_INCLUDE_FILES ${CMAKE_BINARY_DIR}/found.cmake)\n"
    )
    subprocess.run(["cmake", "-S", ".", "-B", "b"], cwd=tmp_path, check=True, capture_output=True)
    jobs, cp = ctest_jobs(tmp_path / "b")
    assert {name for _, name in jobs} == {"found", "normal"}, cp.stderr


@pytest.mark.parametrize(
    "outer,inner,when,expected",
    [
        ("options='a or b'", "options='c or d'", {"on_options": ["b", "c"]}, True),
        ("options='a or b'", "options='c or d'", {"on_options": ["a"]}, False),
        ("options='a or b'", "options='c or d'", {"on_options": ["d"]}, False),
        ("options=a", "options=c", {"on_options": ["a", "c"]}, True),
        ("options=a", "options=c", {"on_options": ["c"]}, False),
        ("parameters='n>1'", "parameters='n<4 or m=1'", {"parameters": {"n": 2}}, True),
        ("parameters='n>1'", "parameters='n<4 or n=9'", {"parameters": {"n": 5}}, False),
        ("testname='t* or u'", "testname='*x'", {"testname": "tx"}, True),
        ("testname='t* or u'", "testname='*x'", {"testname": "ty"}, False),
        ("platforms='p or q'", "platforms='not r'", {}, False),
    ],
)
def test_vvt_include_filters_combine(tmp_path, outer, inner, when, expected):
    from canary_vvtest.vvt import p_VVT

    (tmp_path / "inc").write_text(f"#VVT: keywords ({inner}) : k\n")
    (tmp_path / "t.vvt").write_text(f"#VVT: include ({outer}) : inc\n")
    (directive,) = p_VVT(tmp_path / "t.vvt")
    assert bool(When.factory(directive.when).evaluate(**when).value) is expected


SOLVER = """\
import argparse
import os
import canary
import canary_pyt
canary_pyt.directives.copy("deck.i")

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--restart", action="store_true")
    step = int(open("restart.dat").read()) if p.parse_args().restart else 0
    print("deck", open("deck.i").read().strip(), "from step", step)
    step += 3
    with open("restart.dat", "w") as file:
        file.write(str(step))
    if step < 6:
        raise canary.TestFailed(f"stopped at {step}")

if __name__ == "__main__":
    main()
"""


@pytest.fixture
def solver(tmp_path):
    """A job that needs two runs to finish, a job that depends on it, and one run of each."""
    (tmp_path / "sim.pyt").write_text(SOLVER)
    (tmp_path / "deck.i").write_text("v1")
    (tmp_path / "post.pyt").write_text(
        'import canary_pyt\ncanary_pyt.directives.depends_on("sim")\n'
    )
    (tmp_path / "canaryconf.py").write_text(
        "import canary\n"
        "@canary.hookimpl\n"
        "def canary_runtest_start(case):\n"
        "    open('started', 'a').write('x')\n"
        "    case.variables['HOOK_RAN'] = 'yes'\n"
    )
    assert "stopped at 3" in run_canary(tmp_path, "run", ".").stdout
    return tmp_path


def job_dirs(root, name):
    """Where job *name* ran, oldest first.  (A session links to the upstream jobs it reused.)"""
    dirs = (root / ".canary" / "sessions").glob(f"*/{name}")
    return sorted(d for d in dirs if not d.is_symlink())


def measure(root, measurements, job="sim"):
    cp = run_canary(root, "measurement", f"job:{query(root, 'spec.id', job)}", measurements)
    assert cp.returncode == 0, cp.stderr


def query(root, what, job="sim"):
    return json.loads(run_canary(root, "query", job, what).stdout)


def stale(root):
    rows = json.loads(run_canary(root, "status", "--json", "--outcome", "all").stdout)
    return {row["name"] for row in rows if row["stale"]}


@pytest.mark.parametrize("how", ["view", "in-job", "session"])
def test_a_run_in_place_continues_in_the_directory_as_it_is(solver, how):
    (where,) = job_dirs(solver, "sim")
    (where / "deck.i").write_text("edited")
    (where / "sim.pyt").unlink()
    (where / "mine.txt").write_text("kept")
    (solver / "deck.i").write_text("v2")
    cwd, path = {
        "view": (solver, "TestResults/sim"),
        "in-job": (solver / "TestResults" / "sim", "."),
        "session": (solver, str(where)),
    }[how]
    cp = run_canary(cwd, "run", path, "--", "--restart")
    assert cp.returncode == 0 and "1 total: 1 pass" in cp.stdout + cp.stderr, cp.stderr
    assert job_dirs(solver, "sim") == [where]
    assert (where / "mine.txt").read_text() == "kept"
    assert (where / "sim.pyt").read_text() == SOLVER  # it was missing
    assert "deck v1 from step 0" in (where / "canary-out.txt.1").read_text()
    assert "deck edited from step 3" in (where / "canary-out.txt").read_text()
    assert (where / "started").read_text() == "xx"
    assert "HOOK_RAN" in (where / "env.json").read_text()


def test_a_run_in_place_adds_to_the_measurements(solver):
    measure(solver, '{"reviewer": "tim", "step": 3}')
    assert "failure" in query(solver, "measurements")
    (solver / "TestResults" / "sim" / "sim.pyt").write_text(
        SOLVER.replace(
            "    if step < 6:",
            "    with canary.get_instance().open() as f:\n"
            "        f.add_measurement('step', step)\n"
            "    if step < 6:",
        )
    )
    cp = run_canary(solver, "run", "TestResults/sim", "--", "--restart")
    assert cp.returncode == 0 and "recorded" not in cp.stderr, cp.stderr
    measurements = query(solver, "measurements")
    assert measurements["step"] == 6 and measurements["reviewer"] == "tim"
    assert "failure" not in measurements  # it passed
    assert {item["dest"] for item in measurements["inputs"]} == {"sim.pyt", "deck.i"}
    run_canary(solver, "run", "TestResults/sim", "--", "--restart")
    notes = run_canary(solver, "annotate", f"job:{query(solver, 'spec.id')}").stdout
    assert 'added measurements: reviewer = "tim", step = 3' in notes
    assert "no problem" in run_canary(solver, "verify").stdout


def test_a_run_in_place_uses_the_directives_of_the_last_run(solver):
    (solver / "sim.pyt").write_text(
        SOLVER.replace("canary_pyt.directives.copy", "canary_pyt.directives.keywords('new')\n#")
    )
    # Collected again, with other directives, but not run
    assert run_canary(solver, "run", "-k", "nosuch", "--empty-ok", ".").returncode == 0
    (solver / "TestResults" / "sim" / "deck.i").unlink()
    cp = run_canary(solver, "run", "TestResults/sim", "--", "--restart")
    assert cp.returncode == 0, cp.stderr + cp.stdout  # deck.i was copied again


def test_jobs_downstream_of_a_run_in_place_are_stale_until_they_run(solver):
    assert stale(solver) == set()  # post was blocked: it has no result to be stale
    run_canary(solver, "run", "TestResults/sim", "--", "--restart")
    assert run_canary(solver, "run", "post").returncode == 0 and stale(solver) == set()
    run_canary(solver, "run", "TestResults/sim", "--", "--restart")
    assert stale(solver) == {"post"}
    out = run_canary(solver, "status").stdout
    assert "(1 stale)" in out and "stale: an upstream job" in " ".join(out.split())
    assert run_canary(solver, "run", "post").returncode == 0 and stale(solver) == set()


@pytest.fixture
def chain(tmp_path):
    """Jobs a, b and c that passed: c depends on b, and b on a, which fails if ``fail`` exists."""
    (tmp_path / "a.pyt").write_text(
        "import os\n"
        "if __name__ == '__main__':\n"
        f"    raise SystemExit(os.path.exists({str(tmp_path / 'fail')!r}))\n"
    )
    for name, on in (("b", "a"), ("c", "b")):
        (tmp_path / f"{name}.pyt").write_text(
            f"import canary_pyt\ncanary_pyt.directives.depends_on({on!r})\n"
        )
    assert run_canary(tmp_path, "run", ".").returncode == 0
    return tmp_path


def would_run(root, *args):
    cp = run_canary(root, "run", "--dry-run", *args)
    return [line.split()[1] for line in cp.stdout.splitlines()]


@pytest.mark.parametrize("job", ["a", "TestResults/a"])
def test_a_job_named_runs_alone_unless_downstream_is_included(chain, job):
    assert would_run(chain, job) == ["a"]
    assert would_run(chain, "--include-downstream", job) == ["a", "b", "c"]
    assert run_canary(chain, "run", "--include-downstream", job).returncode == 0
    assert stale(chain) == set()


def test_only_stale_runs_the_jobs_status_calls_stale(chain):
    assert would_run(chain, "--only", "stale") == []
    run_canary(chain, "run", "a")
    assert would_run(chain, "--only", "stale") == ["b", "c"] == sorted(stale(chain))
    assert would_run(chain, "--only", "stale", "c") == ["c"]
    assert run_canary(chain, "run", "--only", "stale").returncode == 0
    assert stale(chain) == set()


def test_blocked_jobs_run_with_what_did_not_pass_and_not_with_stale(chain):
    (chain / "fail").touch()
    run_canary(chain, "run", "--include-downstream", "a")
    (chain / "fail").unlink()
    assert would_run(chain, "--only", "failed", ".") == ["a", "b", "c"]
    run_canary(chain, "run", "a")
    assert would_run(chain, "--only", "stale") == [] and would_run(chain, ".") == ["b", "c"]


def test_a_result_names_the_jobs_that_have_it(chain):
    (chain / "fail").touch()
    run_canary(chain, "run", "--include-downstream", "a")
    assert would_run(chain, "FAILED") == ["a"]
    assert would_run(chain, "--include-downstream", "FAILED") == ["a", "b", "c"]
    assert would_run(chain, "FAILED", "or", "BLOCKED") == ["a", "b", "c"]
    run_canary(chain, "tag", "-k", "a or b", "mine")
    assert would_run(chain, "mine and BLOCKED") == ["b"]
    assert "no such file, job or tag" in run_canary(chain, "run", "failed").stderr


def test_stale_names_jobs_that_passed_and_a_run_says_it_skips_them(chain):
    run_canary(chain, "run", "a")
    cp = run_canary(chain, "run", "--dry-run", ".")
    assert cp.stdout == "" and "2 stale jobs not run" in cp.stderr
    assert would_run(chain, "STALE") == ["b", "c"]


def test_a_tag_runs_only_its_jobs(chain):
    run_canary(chain, "tag", "-k", "a or b", "mine")
    assert would_run(chain, "--only", "all", "mine") == ["a", "b"]
    assert would_run(chain, "--only", "all", "--include-downstream", "mine") == ["a", "b", "c"]


def test_include_downstream_needs_jobs_named(chain):
    cp = run_canary(chain, "run", "--include-downstream", ".")
    assert cp.returncode != 0 and "name jobs by ID" in cp.stderr


def test_what_depends_on_a_stale_job_is_stale(chain):
    run_canary(chain, "run", "a")
    assert stale(chain) == {"b", "c"}
    tui = run_canary(chain, "tui", "--once").stderr
    assert "✓ a" in tui and "↻ b" in tui and "↻ c" in tui
    run_canary(chain, "run", "c")  # it used the stale b
    assert stale(chain) == {"b", "c"}
    run_canary(chain, "run", "b")
    assert stale(chain) == {"c"}


def test_an_error_from_an_earlier_run_in_the_log_is_not_this_ones(solver):
    (where,) = job_dirs(solver, "sim")
    with (where / "canary-out.txt").open("a") as file:
        file.write("Segmentation fault (core dumped)\n")
    (where / "sim.pyt").write_text("raise SystemExit(3)\n")
    cp = run_canary(solver, "run", "TestResults/sim")
    assert cp.returncode != 0 and "Segmentation" not in cp.stdout + cp.stderr, cp.stdout
    cp = run_canary(solver, "status", "--group")
    assert cp.returncode == 0 and "sim" in cp.stdout, cp.stderr
    assert "Segmentation" not in cp.stdout and "stopped at 3" not in cp.stdout, cp.stdout
    assert "stopped at 3" in (where / "canary-out.txt.1").read_text()


def test_repeating_a_job_in_place_keeps_its_directory(solver):
    (where,) = job_dirs(solver, "sim")
    (where / "mine.txt").write_text("kept")
    run_canary(solver, "run", "--repeat-until-pass", "1", "TestResults/sim")
    assert (where / "mine.txt").exists()


def test_a_job_blocked_in_place_keeps_its_measurements(solver):
    run_canary(solver, "run", "TestResults/sim", "--", "--restart")
    run_canary(solver, "run", "post")
    measure(solver, '{"reviewer": "tim"}', "post")
    run_canary(solver, "run", "TestResults/sim")  # fails
    run_canary(solver, "run", "TestResults/post")
    assert query(solver, "status.outcome", "post") == "BLOCKED"
    assert query(solver, "measurements", "post")["reviewer"] == "tim"


def test_an_earlier_run_is_not_run_in_place(solver):
    (first,) = job_dirs(solver, "sim")
    run_canary(solver, "run", "sim")
    before = {p.name: p.read_bytes() for p in first.iterdir()}
    cp = run_canary(solver, "run", str(first))
    assert cp.returncode != 0 and "does not hold its last run" in " ".join(cp.stderr.split())
    assert {p.name: p.read_bytes() for p in first.iterdir()} == before


def test_the_view_runs_in_place_with_a_job_blocked_since_it_ran(solver):
    run_canary(solver, "run", "TestResults/sim", "--", "--restart")
    assert run_canary(solver, "run", "post").returncode == 0
    run_canary(solver, "run", "sim")  # fails, and blocks post
    cp = run_canary(solver / "TestResults", "run", ".", "--", "--restart")
    assert cp.returncode == 0 and "2 total: 2 pass" in cp.stdout + cp.stderr, cp.stderr


def test_a_run_in_place_is_not_batched(solver):
    cp = run_canary(solver, "run", "-b", "scheduler=shell", "TestResults/sim")
    assert cp.returncode != 0 and "cannot run in place" in " ".join(cp.stderr.split())


def test_rebaseline_refuses_a_job_file_that_differs_from_its_source(tmp_path):
    body = (
        "import canary_pyt\n"
        "canary_pyt.directives.baseline(src='out.txt', dst='base.txt')\n"
        "open('out.txt', 'w').write('new')\n"
    )
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
        (tmp_path / name / f"{name}.pyt").write_text(body)
        (tmp_path / name / "base.txt").write_text("old")
    assert run_canary(tmp_path, "run", ".").returncode == 0
    copy = tmp_path / "TestResults" / "a" / "a" / "a.pyt"
    copy.write_text(body.replace("new", "edited"))
    assert run_canary(copy.parent, "run", ".").returncode == 0
    bases = [tmp_path / name / "base.txt" for name in ("a", "b")]
    cp = run_canary(tmp_path / "TestResults", "rebaseline", ".")
    assert cp.returncode != 0 and "nothing rebaselined" in " ".join(cp.stderr.split())
    assert [b.read_text() for b in bases] == ["old", "old"]
    (tmp_path / "a" / "a.pyt").write_text(copy.read_text())  # the source is now what ran
    assert run_canary(tmp_path / "TestResults", "rebaseline", ".").returncode == 0
    assert [b.read_text() for b in bases] == ["edited", "new"]
