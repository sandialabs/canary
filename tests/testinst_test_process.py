# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""What a test's process gets from canary's configuration when ``canary.get_instance()``
reads its lock (``read_lock``), which does not load the configuration or its plugins.

Under canary, the snapshot the job inherits gives the test the parent's log level and
``sys.path``.  Run by hand, the test loads the configuration, environment section included.
"""

import os
import subprocess
import sys
from pathlib import Path

LOGS = """\
import canary
def test():
    canary.get_instance()
    log = canary.get_logger("logs.pyt")
    log.debug("DEBUG-FROM-TEST")
    log.info("INFO-FROM-TEST")
if __name__ == "__main__":
    test()
"""

HELPER = """\
import sys
def test():
    import canary
    canary.get_instance()
    import helper_from_plugin  # only on the parent's sys.path, which a -p plugin extended
if __name__ == "__main__":
    test()
"""

PLUGIN = """\
import sys
sys.path.insert(0, {helpers!r})
"""

BY_HAND = """\
import os
def test():
    import canary
    canary.get_instance()
    assert os.environ.get("FROM_LOCAL") == "local", os.environ.get("FROM_LOCAL")
if __name__ == "__main__":
    test()
"""


def _env(**extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CANARY", "CANARYCFG"))}
    env["CANARY_DISABLE_KB"] = "1"
    env.update(extra)
    return env


def _canary(cwd: Path, *args: str, **env: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "canary", *args],
        cwd=cwd,
        env=_env(**env),
        capture_output=True,
        text=True,
    )


def _output(root: Path, name: str) -> str:
    (out,) = sorted((root / ".canary" / "sessions").glob(f"*/{name}/canary-out.txt"))[-1:]
    return out.read_text()


def test_dash_d_and_dash_q_reach_a_tests_loggers(tmp_path):
    (tmp_path / "logs.pyt").write_text(LOGS)
    cp = _canary(tmp_path, "-d", "run", "-w", ".")
    assert cp.returncode == 0, cp.stdout + cp.stderr
    out = _output(tmp_path, "logs")
    assert "DEBUG-FROM-TEST" in out and "INFO-FROM-TEST" in out, out
    cp = _canary(tmp_path, "-q", "run", "-w", ".")
    assert cp.returncode == 0, cp.stdout + cp.stderr
    out = _output(tmp_path, "logs")
    assert "DEBUG-FROM-TEST" not in out and "INFO-FROM-TEST" not in out, out


def test_a_test_imports_what_a_plugin_put_on_the_parents_sys_path(tmp_path):
    helpers, plugins, suite = tmp_path / "helpers", tmp_path / "plugins", tmp_path / "suite"
    for d in (helpers, plugins, suite):
        d.mkdir()
    (helpers / "helper_from_plugin.py").write_text("")
    (plugins / "path_plugin.py").write_text(PLUGIN.format(helpers=str(helpers)))
    (suite / "helper.pyt").write_text(HELPER)
    path = os.pathsep.join(filter(None, [str(plugins), os.getenv("PYTHONPATH")]))
    cp = _canary(suite, "-p", "path_plugin", "run", "-w", ".", PYTHONPATH=path)
    assert cp.returncode == 0, cp.stdout + cp.stderr + _output(suite, "helper")


def test_a_test_run_by_hand_gets_the_configured_environment(tmp_path):
    (tmp_path / "by_hand.pyt").write_text(BY_HAND)
    assert _canary(tmp_path, "init", ".").returncode == 0
    cp = _canary(tmp_path, "config", "set", "--local", "environment:set:FROM_LOCAL", "local")
    assert cp.returncode == 0, cp.stderr
    cp = _canary(tmp_path, "run", ".")
    assert cp.returncode == 0, cp.stdout + cp.stderr
    (job_dir,) = [
        p.parent for p in (tmp_path / ".canary" / "sessions").glob("*/by_hand/testcase.lock")
    ]
    env = _env()
    env.pop("FROM_LOCAL", None)
    cp = subprocess.run(
        [sys.executable, "by_hand.pyt"], cwd=job_dir, env=env, capture_output=True, text=True
    )
    assert cp.returncode == 0, cp.stdout + cp.stderr
