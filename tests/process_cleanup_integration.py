# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""No test process may outlive canary, however the session ends.

Each scenario starts ``canary run`` on a test that spawns long-lived
grandchildren (tests run in their own session, so terminal signals never reach
them directly), ends the session abnormally, and asserts that no process
carrying the test's unique marker survives.
"""

import json
import os
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path

import psutil
import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups required"),
]


def _write_test(root: Path, marker: str, extra: str = "") -> None:
    (root / "tests").mkdir(parents=True)
    (root / "tests" / "t.pyt").write_text(
        # canary is imported only while directives are read, so the job's own startup is
        # quick and its grandchildren start well inside a short timeout.
        f"""import subprocess, sys, time
if __name__ != "__main__":
    import canary
    {extra}
if __name__ == "__main__":
    py = sys.executable
    subprocess.Popen([py, "-c", "import time; time.sleep(300)", "{marker}"])
    subprocess.Popen(["sh", "-c", py + " -c 'import time; time.sleep(300)' {marker} & wait"])
    time.sleep(300)
"""
    )


def _marked(marker: str) -> list[psutil.Process]:
    found = []
    me = os.getpid()
    for p in psutil.process_iter(["cmdline"]):
        try:
            if p.pid != me and any(marker in a for a in (p.info["cmdline"] or [])):
                found.append(p)
        except psutil.Error:
            pass
    return found


def _reap(marker: str) -> None:
    for p in _marked(marker):
        try:
            p.kill()
        except psutil.Error:
            pass


def _wait_until(pred, timeout: float) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.2)
    return pred()


def _run_scenario(tmp_path: Path, action: str, extra_args=(), extra="") -> tuple[int, Path]:
    marker = f"canarymark{uuid.uuid4().hex}"
    _write_test(tmp_path, marker, extra)
    env = dict(os.environ, CANARY_LIVE="0", CANARY_KILL_GRACE="1", CANARY_DISABLE_KB="1")
    out = open(tmp_path / "out.txt", "w")
    proc = subprocess.Popen(
        [sys.executable, "-m", "canary", "run", *extra_args, "tests"],
        cwd=tmp_path,
        env=env,
        stdout=out,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    try:
        assert _wait_until(lambda: len(_marked(marker)) >= 2, 90), (
            "test never started:\n" + (tmp_path / "out.txt").read_text()[-2000:]
        )
        if action == "SIGINT":
            os.killpg(proc.pid, signal.SIGINT)  # like Ctrl-C on the terminal
        elif action == "repeated SIGINT":
            for _ in range(4):
                proc.send_signal(signal.SIGINT)
                time.sleep(0.1)
        elif action == "repeated Ctrl-C":
            for _ in range(2):
                os.killpg(proc.pid, signal.SIGINT)
                time.sleep(0.1)
        elif action in ("SIGTERM", "SIGKILL"):
            os.kill(proc.pid, getattr(signal, action))
        elif action == "kill-file":
            session = sorted((tmp_path / ".canary" / "sessions").iterdir())[-1]
            (session / "canary.kill").touch()
        rc = proc.wait(timeout=90)
        assert _wait_until(lambda: not _marked(marker), 10), (
            f"{len(_marked(marker))} test process(es) survived canary ({action})"
        )
        return rc, tmp_path
    finally:
        if proc.poll() is None:
            proc.kill()
        _reap(marker)
        out.close()


def _job_status(root: Path) -> dict:
    locks = list((root / ".canary" / "sessions").glob("*/**/testcase.lock"))
    assert locks, "no testcase.lock written"
    return json.loads(locks[0].read_text())


def test_sigint_reaps_test_processes(tmp_path):
    rc, root = _run_scenario(tmp_path, "SIGINT")
    assert rc == 128 + signal.SIGINT
    assert _job_status(root)["status"]["category"] == "ABORTED"


def test_repeated_sigints_leave_a_session_that_verifies(tmp_path):
    rc, root = _run_scenario(tmp_path, "repeated SIGINT", extra=IGNORE_SIGTERM)
    assert rc == 128 + signal.SIGINT
    verify = subprocess.run([sys.executable, "-m", "canary", "verify"], cwd=root)
    assert verify.returncode == 0


IGNORE_SIGTERM = """pass
else:
    import signal
    signal.signal(signal.SIGTERM, signal.SIG_IGN)"""


def test_a_second_ctrl_c_reaps_test_processes_that_ignore_sigterm(tmp_path):
    _run_scenario(tmp_path, "repeated Ctrl-C", extra=IGNORE_SIGTERM)


def test_ctrl_c_reaps_a_batch_whose_test_processes_ignore_sigterm(tmp_path):
    _, root = _run_scenario(tmp_path, "SIGINT", ["-b", "scheduler=shell"], extra=IGNORE_SIGTERM)
    (lock,) = (root / ".canary" / "sessions").glob("**/t/testcase.lock")
    assert json.loads(lock.read_text())["status"]["outcome"] == "INTERRUPTED"


def test_sigterm_reaps_test_processes(tmp_path):
    rc, root = _run_scenario(tmp_path, "SIGTERM")
    assert rc == 128 + signal.SIGTERM.value
    data = _job_status(root)
    assert data["state"]["phase"] == "DONE"
    assert data["status"]["category"] == "ABORTED"


@pytest.mark.skipif(os.getenv("CI") is not None, reason="Fails in CI container")
def test_sigkill_of_canary_reaps_test_processes(tmp_path):
    rc, _ = _run_scenario(tmp_path, "SIGKILL")
    assert rc == -signal.SIGKILL.value


def test_a_killed_broker_takes_its_job_with_it_and_the_next_job_gets_another(tmp_path):
    marker = f"canarymark{uuid.uuid4().hex}"
    _write_test(tmp_path, marker)
    first = tmp_path / "tests" / "t.pyt"
    for name in ("t2.pyt", "t3.pyt"):
        first.with_name(name).write_text(first.read_text())
    args = [sys.executable, "-m", "canary", "run", "--workers=1", "tests"]
    proc = subprocess.Popen(args, cwd=tmp_path, start_new_session=True)
    brokers = set()
    try:
        for _ in range(3):
            assert _wait_until(lambda: len(_marked(marker)) >= 2, 60), "test never started"
            (broker,) = [p for p in psutil.Process(proc.pid).children() if p.children()]
            brokers.add(broker.pid)
            tests = _marked(marker)
            broker.kill()
            assert _wait_until(lambda: not any(p in tests for p in _marked(marker)), 15)
        proc.wait(timeout=60)
    finally:
        proc.kill()
        _reap(marker)
    assert len(brokers) == 3
    locks = [
        json.loads(p.read_text()) for p in tmp_path.glob(".canary/sessions/*/**/testcase.lock")
    ]
    assert [lock["status"]["outcome"] for lock in locks] == ["INTERRUPTED"] * 3
    verify = subprocess.run([sys.executable, "-m", "canary", "verify"], cwd=tmp_path)
    assert verify.returncode == 0


def test_kill_file_reaps_test_processes(tmp_path):
    _run_scenario(tmp_path, "kill-file")


def test_session_timeout_reaps_test_processes(tmp_path):
    # ``a`` (3 s) then ``b`` (marked, long-running); each fits the 6 s session
    # budget on its own so neither is filtered out, but the session expires
    # while ``b`` is still running -- well before b's own 5 s timeout.
    marker = f"canarymark{uuid.uuid4().hex}"
    (tmp_path / "tests").mkdir(parents=True)
    (tmp_path / "tests" / "a.pyt").write_text(
        "import time, canary\ncanary.directives.timeout(5)\n"
        "if __name__ == '__main__':\n    time.sleep(3)\n"
    )
    (tmp_path / "tests" / "b.pyt").write_text(
        f"""import subprocess, sys, time, canary
canary.directives.timeout(5)
canary.directives.depends_on("a")
if __name__ == "__main__":
    subprocess.Popen(["sh", "-c", sys.executable + " -c 'import time; time.sleep(300)' {marker} & wait"])
    time.sleep(300)
"""
    )
    env = dict(os.environ, CANARY_LIVE="0", CANARY_KILL_GRACE="1", CANARY_DISABLE_KB="1")
    try:
        start = time.time()
        cp = subprocess.run(
            [sys.executable, "-m", "canary", "run", "--timeout", "session=6s", "tests"],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert cp.returncode != 0
        assert "Session timed out" in cp.stdout + cp.stderr
        assert time.time() - start < 30
        assert _wait_until(lambda: not _marked(marker), 10), "test process survived session timeout"
    finally:
        _reap(marker)


def test_session_timeout_cancels_the_jobs_that_never_started(tmp_path):
    """Regression: at a session timeout every job still running or queued was reported
    FAIL (ERROR) 'Job terminated with signal 12', though no signal was sent."""
    # Each job's 4 s timeout is under the 5 s session (so none is filtered out); with one
    # worker the session expires while a job runs and another waits.
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "s.pyt").write_text(
        "import time, canary\n"
        'canary.directives.parameterize("n", [0, 1, 2])\n'
        "canary.directives.timeout(4)\n"
        "if __name__ == '__main__':\n    time.sleep(60)\n"
    )
    env = dict(os.environ, CANARY_LIVE="0", CANARY_KILL_GRACE="1", CANARY_DISABLE_KB="1")
    cp = subprocess.run(
        [sys.executable, "-m", "canary", "run", "--workers", "1", "--timeout", "session=5s"]
        + ["tests"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    statuses = [json.loads(lock.read_text())["status"] for lock in tmp_path.rglob("testcase.lock")]
    assert len(statuses) == 3, cp.stdout + cp.stderr
    assert {s["outcome"] for s in statuses} <= {"TIMEOUT", "CANCELLED"}, statuses
    cancelled = [s for s in statuses if s["outcome"] == "CANCELLED"]
    assert cancelled and all(s["reason"].startswith("Not started") for s in cancelled), statuses
    assert cp.returncode & 16 and not cp.returncode & 8  # cancelled, and none failed


def test_test_timeout_reaps_grandchildren(tmp_path):
    rc, root = _run_scenario(tmp_path, "none", extra="canary.directives.timeout(2)")
    assert _job_status(root)["status"]["outcome"] == "TIMEOUT"
