# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""/canary/add, /canary/select and /canary/rebaseline: _canary.app in the worker child."""

import subprocess
import sys

import pytest

from _canary.app.lifecycle import BootstrapOptions
from _canary.service.fs.server import serve
from _canary.service.fs.testing import drop
from _canary.service.fs.testing import run
from _canary.service.fs.testing import start_server_process
from _canary.service.fs.testing import wait_for_server
from _canary.service.fs.testing import wait_result


def _do(root, request_id, path, cwd=".", **body):
    drop(root, request_id, {"path": path, "request": body, "cwd": cwd})
    return wait_result(root, request_id)


def _names(root, request_id):
    result = _do(root, request_id, "/canary/status")
    return sorted(v["name"] for v in result["data"])


def test_add_finds_tests_relative_to_the_requests_cwd(root, serving):
    result = _do(root, "c1", "/canary/add", pathspec=["ok", "failing"])
    assert (result["state"], result["data"]) == ("done", {"added": 2, "exit_code": 0})
    assert _names(root, "s1") == ["failing", "ok"]
    in_ok = _do(root, "c2", "/canary/add", cwd="ok", pathspec=["."])
    assert in_ok["data"]["added"] == 1


def test_deprecated_collect_route_still_adds(root, serving):
    result = _do(root, "c1", "/canary/collect", pathspec=["ok"])
    assert (result["state"], result["data"]) == ("done", {"collected": 1, "exit_code": 0})
    assert _names(root, "s1") == ["ok"]


def test_add_of_a_missing_path_is_rejected_by_the_worker(root, serving):
    result = _do(root, "c", "/canary/add", pathspec=["nowhere"])
    assert (result["state"], result["status_code"]) == ("rejected", 400)
    assert "nowhere" in result["error"] and result["data"] == {"exit_code": 2}


def test_select_creates_renames_and_deletes_a_selection(root, serving):
    _do(root, "c", "/canary/add", pathspec=["ok", "failing", "slow"])
    made = _do(root, "s1", "/canary/select", tag="mine", from_root=["ok"])
    assert (made["state"], made["data"]["selected"]) == ("done", 1)
    again = _do(root, "s2", "/canary/select", tag="mine")
    assert (again["state"], again["status_code"]) == ("rejected", 409)

    drop(root, "r", run(["mine"]))
    ran = wait_result(root, "r")
    assert ran["state"] == "done" and ran["data"]["exit_code"] == 0  # only ok/ ran

    renamed = _do(root, "s3", "/canary/selection/rename", old="mine", new="yours")
    assert renamed["data"]["renamed"] == "mine"
    assert _do(root, "s4", "/canary/selection/delete", tag="mine")["status_code"] == 404
    assert _do(root, "s5", "/canary/selection/delete", tag="yours")["state"] == "done"


def test_select_from_a_pathspec_adds_it(root, serving):
    made = _do(root, "s", "/canary/select", tag="fresh", pathspec=["ok"])
    assert (made["state"], made["data"]["selected"]) == ("done", 1)


def test_select_refuses_mixed_sources_before_queueing(root, serving):
    result = _do(root, "s", "/canary/select", tag="t", pathspec=["ok"], from_tag="all")
    assert (result["state"], result["status_code"]) == ("rejected", 400)
    assert result["started"] is None  # never reached the worker


def test_rebaseline_reports_how_many_jobs_it_rebaselined(root, serving):
    drop(root, "r", run(["ok"]))
    assert wait_result(root, "r")["data"]["exit_code"] == 0
    result = _do(root, "b", "/canary/rebaseline", targets=["ok"])
    assert (result["state"], result["data"]) == ("done", {"rebaselined": 1, "exit_code": 0})


#: A session plugin: its collect hook leaves a mark next to itself.
MARKER_PLUGIN = """\
from pathlib import Path

import canary


@canary.hookimpl
def canary_collectstart(collector):
    (Path(__file__).parent / "collect-saw-the-plugin").touch()
"""


def test_the_worker_starts_up_as_the_server_did(root, tmp_path_factory, monkeypatch):
    """A `-p` plugin given to `canary server start` is active in the worker."""
    plugins = tmp_path_factory.mktemp("plugins")
    (plugins / "marker_plugin.py").write_text(MARKER_PLUGIN)
    monkeypatch.setenv("PYTHONPATH", str(plugins))
    srv = start_server_process(root.parent, options=["-p", "marker_plugin"])
    try:
        result = _do(root, "c", "/canary/add", pathspec=["ok"])
        assert result["state"] == "done", result
    finally:
        stop = [sys.executable, "-m", "canary", "server", "stop"]
        assert subprocess.run(stop, cwd=root.parent).returncode == 0
        srv.wait(30)
    assert (plugins / "collect-saw-the-plugin").exists()
    assert not (root / "var" / "server" / "config.json").exists()  # removed at stop


#: Run the server from Python, with no command line: argv[1] is the directory to serve.
SERVE = """\
import sys

from _canary.app.lifecycle import BootstrapOptions
from _canary.service.fs.server import serve

serve(BootstrapOptions(cwd=sys.argv[1], plugins=["marker_plugin"]), accept_single_user=True)
"""


def test_serve_starts_the_server_from_python_as_the_command_line_does(
    root, tmp_path_factory, monkeypatch
):
    """serve() sets canary up from BootstrapOptions; its plugin is active in the worker."""
    plugins = tmp_path_factory.mktemp("plugins")
    (plugins / "marker_plugin.py").write_text(MARKER_PLUGIN)
    monkeypatch.setenv("PYTHONPATH", str(plugins))
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    proc = subprocess.Popen(
        [sys.executable, "-c", SERVE, str(root.parent)],
        cwd=elsewhere,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        wait_for_server(root, proc)
        result = _do(root, "c", "/canary/add", pathspec=["ok"])
        assert result["state"] == "done", result
    finally:
        stop = [sys.executable, "-m", "canary", "server", "stop"]
        assert subprocess.run(stop, cwd=root.parent).returncode == 0
        assert proc.wait(30) == 0
    assert (plugins / "collect-saw-the-plugin").exists()
    assert not (elsewhere / ".canary").exists()


def test_serve_requires_the_single_user_acknowledgement(tmp_path):
    with pytest.raises(ValueError, match="accept_single_user=True"):
        serve(BootstrapOptions(cwd=str(tmp_path)))
    assert not (tmp_path / ".canary").exists()


def test_run_reports_canarys_exit_codes(root, serving):
    """/canary/run goes through _canary.app (no command line), with canary's exit codes."""
    drop(root, "r1", run(["ok"]))
    assert wait_result(root, "r1")["data"] == {"exit_code": 0}
    drop(root, "r2", run(["ok"]))  # passed already: nothing to run
    second = wait_result(root, "r2")
    assert (second["state"], second["data"]) == ("done", {"exit_code": 7})
    drop(root, "r3", run(["failing"]))
    assert wait_result(root, "r3")["data"]["exit_code"] not in (0, 7)


CRASH_PLUGIN = """\
import canary


@canary.hookimpl
def canary_runtests_start(runner):
    raise RuntimeError("injected crash")
"""


def test_a_session_canary_crashed_in_says_why(root, tmp_path_factory, monkeypatch):
    """Not just cancelled jobs: the result's data, and the session, carry the exception."""
    plugins = tmp_path_factory.mktemp("plugins")
    (plugins / "crash_plugin.py").write_text(CRASH_PLUGIN)
    monkeypatch.setenv("PYTHONPATH", str(plugins))
    srv = start_server_process(root.parent, options=["-p", "crash_plugin"])
    try:
        drop(root, "r", run(["ok"]))
        result = wait_result(root, "r")
        session = _do(root, "q", "/canary/query/session/latest")
    finally:
        stop = [sys.executable, "-m", "canary", "server", "stop"]
        assert subprocess.run(stop, cwd=root.parent).returncode == 0
        srv.wait(30)
    assert result["state"] == "done", result
    assert result["data"]["session_error"] == "RuntimeError: injected crash"
    assert result["data"]["exit_code"] not in (0, 7)
    assert session["data"]["error"] == "RuntimeError: injected crash"
    stderr = (root / "var" / "server" / "requests" / "r" / "stderr").read_text()


SESSION_HOOKS = """\
from pathlib import Path

import canary


@canary.hookimpl
def canary_runtests_start(runner):
    (Path(__file__).parent / "session-hook-ran").touch()
"""


def test_run_loads_the_canaryhooks_of_its_cwd(root, serving):
    """Session hooks too (they run in the worker, not only in the jobs' processes)."""
    (root.parent / "ok" / "canaryhooks.py").write_text(SESSION_HOOKS)
    drop(root, "r", {**run(["."]), "cwd": "ok"})
    assert wait_result(root, "r")["data"]["exit_code"] == 0
    assert (root.parent / "ok" / "session-hook-ran").exists()
    stderr = (root / "var" / "server" / "requests" / "r" / "stderr").read_text()


def test_a_finish_hook_that_raises_shows_in_the_jobs_status(root, serving):
    """The job still passes (its test did), but not cleanly, and the reason says why."""
    hooks = "import canary\n\n\n@canary.hookimpl\ndef canary_runtest_finish(case):\n"
    hooks += "    raise RuntimeError('boom in my hook')\n"
    (root.parent / "ok" / "canaryhooks.py").write_text(hooks)
    drop(root, "r", {**run(["."]), "cwd": "ok"})
    assert wait_result(root, "r")["data"] == {"exit_code": 0, "pass_with_errors": 1}
    status = _do(root, "q", "/canary/query/job/ok/status")["data"]
    assert (status["category"], status["outcome"]) == ("PASS", "PASS_WITH_ERRORS")
    assert "RuntimeError: boom in my hook" in status["reason"]
    failures = _do(root, "f", "/canary/query/failures", log_tail=5)["data"]
    assert [f["name"] for f in failures] == ["ok"]  # it needs attention, though it passed


def test_a_canaryhooks_that_does_not_import_fails_the_run(root, serving):
    (root.parent / "ok" / "canaryhooks.py").write_text("import no_such_module\n")
    drop(root, "r", {**run(["."]), "cwd": "ok"})
    result = wait_result(root, "r")
    assert (result["state"], result["status_code"]) == ("failed", 500), result
    assert "canaryhooks" in result["error"] and "no_such_module" in result["error"]


def test_run_values_an_option_refuses_are_rejected(root, serving):
    drop(root, "bad", run(["ok"], timeout="session=not-a-time"))
    result = wait_result(root, "bad")
    assert (result["state"], result["status_code"]) == ("rejected", 400), result
    assert "timeout" in result["error"]


def test_plain_commands_never_load_the_api_models():
    """Endpoints register lazily: pydantic costs ~100 ms on canary's start-up."""
    probe = (
        "import sys\n"
        "from _canary import config\n"
        "config.pluginmanager.hook.canary_addcommand\n"
        "print('pydantic' in sys.modules)\n"
    )
    out = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True)
    assert out.stdout.strip() == "False", out.stderr


def test_hpc_run_goes_through_canary_hpcs_application_layer(root, serving):
    """/canary/hpc/run calls canary_hpc.app.run, as `canary hpc run` does (local backend)."""
    drop(
        root,
        "h1",
        {"path": "/canary/hpc/run", "request": {"pathspec": ["ok"], "hpc_backend": "local"}},
    )
    result = wait_result(root, "h1")
    assert (result["state"], result["data"]) == ("done", {"exit_code": 0}), result
    drop(
        root,
        "h2",
        {"path": "/canary/hpc/run", "request": {"pathspec": ["failing"], "hpc_backend": "local"}},
    )
    assert wait_result(root, "h2")["data"]["exit_code"] not in (0, 7)


def test_annotate_adds_to_a_finished_run(root, serving):
    drop(root, "r", run(["ok"]))
    assert wait_result(root, "r")["data"]["exit_code"] == 0
    (job,) = _do(root, "q", "/canary/query/jobs")["data"]

    result = _do(
        root, "a1", "/canary/annotate", job=job["name"], author="Claude",
        records=[{"kind": "note", "record": {"text": "accepted for review"}}],
        measurements={"verdict": "accepted"},
    )  # fmt: skip
    assert result["state"] == "done", result
    note, measured = result["data"]["records"]
    assert (note["kind"], note["author"], note["record"]) == (
        "note", "Claude", {"text": "accepted for review"}
    )  # fmt: skip
    assert measured["record"] == {"name": "verdict", "value": "accepted"}
    stored = _do(root, "q2", f"/canary/query/job/{job['id']}")["data"]
    assert stored["measurements"]["verdict"] == "accepted"
    assert stored["records"][-2:] == [note, measured]

    again = _do(root, "a2", "/canary/annotate", job=job["id"], measurements={"verdict": "no"})
    assert again["state"] == "done", again  # the recorded value is kept, with a warning
    stored = _do(root, "q3", f"/canary/query/job/{job['id']}")["data"]
    assert stored["measurements"]["verdict"] == "accepted"
    unknown = _do(root, "a3", "/canary/annotate", job="nope", measurements={"x": 1})
    assert (unknown["state"], unknown["status_code"]) == ("rejected", 404)
    no_job = _do(root, "a4", "/canary/annotate", measurements={"x": 1})
    assert (no_job["state"], no_job["status_code"]) == ("rejected", 400)
    no_session = _do(
        root, "a5", "/canary/annotate", job=job["id"], session="nope", measurements={"x": 1}
    )
    assert (no_session["state"], no_session["status_code"]) == ("rejected", 404)
    nothing = _do(root, "a6", "/canary/annotate", job=job["id"])
    assert (nothing["state"], nothing["status_code"]) == ("rejected", 400)
