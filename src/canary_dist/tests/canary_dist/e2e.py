# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""``canary dist run`` against a real server, its batches run on this host over ssh.

Needs ``canary-dist-server`` (on ``PATH`` or named by ``CANARY_DIST_SERVER``) and an
``ssh localhost`` that logs in without a prompt; skipped otherwise.
"""

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request

import pytest

SERVER = os.getenv("CANARY_DIST_SERVER") or shutil.which("canary-dist-server")


def ssh_works() -> bool:
    ssh = shutil.which("ssh")
    if ssh is None:
        return False
    cmd = [ssh, "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "localhost", "true"]
    return subprocess.run(cmd, capture_output=True).returncode == 0


pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(SERVER is None, reason="canary-dist-server not found"),
    pytest.mark.skipif(not ssh_works(), reason="ssh localhost needs a prompt or fails"),
]

SUITE = {
    "a.pyt": "import sys\n\nif __name__ == '__main__':\n    sys.exit(0)\n",
    "b.pyt": """\
import sys

import canary
import canary_pyt

canary_pyt.directives.depends_on("a")

if __name__ == "__main__":
    assert canary.get_instance().dependencies[0].name == "a"
""",
    "env.pyt": """\
import os
import sys

import canary_pyt

canary_pyt.directives.parameterize("cpus,gpus", [(1, 0), (2, 1)])

if __name__ == "__main__":
    assert os.environ["DIST_E2E"] == "exported"
    assert os.environ["CANARY_CPU_IDS"]
""",
    "fail.pyt": "import sys\n\nif __name__ == '__main__':\n    sys.exit(1)\n",
}


def get(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=5) as response:  # nosec B310 - a local http URL
        return json.load(response)


def free_slots(url: str) -> dict[str, int]:
    (machine,) = get(f"{url}/status")["database"]["machines"]
    return {t: sum(i["slots"] for i in v) for t, v in machine["resources"].items()}


@pytest.fixture
def server(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    state = tmp_path / "server"
    state.mkdir()
    assert SERVER is not None
    cmd = [SERVER, "start", "--state-dir", str(state), "--host", "127.0.0.1", "--port", str(port)]
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 30
        while True:
            try:
                get(f"{url}/status")
                break
            except OSError:
                if time.monotonic() > deadline or proc.poll() is not None:
                    pytest.fail("canary-dist-server did not start")
                time.sleep(0.2)
        host = os.uname().nodename
        add = [SERVER, "add-host", "--server-url", url, "--host", host, "cpus=4", "gpus=1"]
        subprocess.run(add, check=True, capture_output=True)
        yield url
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def test_dist_run_runs_batches_on_checked_out_hosts_and_returns_them(tmp_path, server):
    suite = tmp_path / "suite"
    suite.mkdir()
    for name, text in SUITE.items():
        (suite / name).write_text(text)
    work = tmp_path / "work"
    work.mkdir()
    env = {**os.environ, "DIST_E2E": "exported"}

    def canary(*args: str) -> subprocess.CompletedProcess:
        cmd = [sys.executable, "-m", "canary", *args]
        return subprocess.run(cmd, cwd=work, env=env, capture_output=True, text=True, timeout=300)

    run = ["dist", "run", "--server-url", server, "--batch-width", "4", "--batch-count", "2"]
    p = canary(*run, "-E", "DIST_E2E", str(suite))
    assert p.returncode != 0, p.stdout + p.stderr
    assert "dist-" in p.stderr

    p = canary("status", "--json")
    statuses = {job["name"]: job["status"]["category"] for job in json.loads(p.stdout)}
    assert statuses == {
        "a": "PASS",
        "b": "PASS",
        "env.cpus=1.gpus=0": "PASS",
        "env.cpus=2.gpus=1": "PASS",
        "fail": "FAIL",
    }, p.stdout
    assert free_slots(server) == {"cpus": 4, "gpus": 1}
    assert canary("verify").returncode == 0

    # A batch runs again from its directory, as submit.sh runs it: the one holding
    # ``fail`` fails again.
    failed = []
    for script in sorted(work.glob(".canary/sessions/*/dist-*/submit.sh")):
        rerun = [sys.executable, "-m", "canary_dist.exec", str(script.parent)]
        p = subprocess.run(rerun, env=env, capture_output=True, timeout=120)
        failed.append(p.returncode != 0)
    assert sorted(failed) == [False, True]
