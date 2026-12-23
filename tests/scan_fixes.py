# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Regressions found by the scan ahead of the 2027 compatibility release."""

import json
import os
import re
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
        assert run.returncode == 2 and "invalid" in run.stderr, run.stderr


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
    assert run.returncode == 2 and "nope.yaml does not exist" in run.stderr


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
